import logging
from typing import Any

from buska_core.bootstrap import (
    DEFAULT_CORS_ALLOW_HEADERS,
    configure_base,
    init_cors,
    register_health_routes,
    register_openapi_routes,
)
from buska_core.error_handlers import (
    register_api_error_handlers,
    register_error_handlers,
    register_jwt_handlers,
)
from buska_core.exceptions import AppError
from buska_core.firebase import init_firebase
from buska_core.logging import setup_logging, setup_request_id_middleware
from buska_core.push import FcmPushSender
from buska_core.routing import OsrmClient
from buska_core.scheduler import init_scheduler
from buska_core.security import check_production_security, setup_security_headers
from dotenv import load_dotenv
from flask import Flask
from flask_jwt_extended import JWTManager
from flask_restx import Api

from app.core.config import Settings
from app.core.sessao_cookie import CABECALHO_COOKIE
from app.extensions import limiter, scheduler, token_revogado
from app.tasks.jobs import registrar_jobs

from .api.controllers.aluno_controller import api as alunos_ns
from .api.controllers.auth_controller import api as auth_ns
from .api.controllers.cep_controller import api as cep_ns
from .api.controllers.convite_controller import api as convites_ns
from .api.controllers.dashboard_controller import api as dashboard_ns
from .api.controllers.feedback_controller import api as feedback_ns
from .api.controllers.instituicao_controller import api as inst_ns
from .api.controllers.notificacao_controller import api as notificacoes_ns
from .api.controllers.ocorrencia_controller import api as ocorrencias_ns
from .api.controllers.onibus_controller import api as onibus_ns
from .api.controllers.pontos_controller import api as pontos_ns
from .api.controllers.rotas_controller import api as rotas_ns
from .api.controllers.routing_controller import api as routing_ns
from .api.controllers.telemetria_controller import api as telemetria_ns
from .api.controllers.user_controller import api as user_ns
from .api.controllers.viagens_controller import api as viagem_ns
from .models import Ocorrencia  # noqa: F401 — registers table with SQLAlchemy
from .models.base import db

jwt = JWTManager()
logger = logging.getLogger(__name__)


def create_app() -> Flask:
    load_dotenv()
    settings = Settings.load()
    app = Flask(__name__)
    app.url_map.strict_slashes = False

    # A ordem das chamadas abaixo é a mesma da versão anterior desta função e
    # não deve ser alterada: o registro dos namespaces define o app.url_map.
    init_firebase(settings)
    app.extensions["push_sender"] = FcmPushSender(settings.PUSH_DATA_TTL_SECONDS)
    # O app manda o token no cabeçalho Authorization; o site recebe o mesmo token em
    # cookie httpOnly, com CSRF duplo e SameSite Strict.
    configure_base(app, settings, jwt_cookies=True)
    app.config["VIAGEM_DURACAO_PADRAO_MINUTOS"] = settings.VIAGEM_DURACAO_PADRAO_MINUTOS
    register_extensions(app, settings)
    init_scheduler(app, scheduler, settings=settings, register_jobs=registrar_jobs)
    configure_security(app, settings)
    app.extensions["osrm"] = OsrmClient(settings)

    api = register_blueprints(app)

    register_jwt_handlers(jwt, is_revoked=token_revogado)
    register_error_handlers(app, payload_hook=manter_aviso_de_servico_externo)
    # flask-restx responde sozinho as HTTPException dos Resources: o 429 por rota vai nele também.
    register_api_error_handlers(api)
    register_openapi_routes(app, api)
    register_health_routes(
        app, service_name="buska-backend", ready_check=db.session, environment=settings.ENV
    )

    return app


# ==========================================
# create_app() helpers (registration order above)
# ==========================================

API_DESCRIPTION = """
## Sistema de Gerenciamento de Transporte Escolar

API para gerenciamento de rotas, viagens e alunos do transporte escolar municipal.

### Autenticação
A maioria dos endpoints exige JWT. Inclua o header: `Authorization: Bearer <seu_token>`
(o site usa o mesmo token em cookie httpOnly).

Públicos (sem token): login, logout, forgot/reset password, cadastro de aluno
(`/alunos/signup`), consentimento do responsável, aceite e validação de convite
(link e código), consulta de CEP e `/instituicoes/public`.

### Roles
- **ALUNO**: Visualiza rotas, confirma presença em viagens
- **MOTORISTA**: Gerencia viagens atribuídas, inicia/finaliza trajetos
- **GESTOR**: Acesso completo à prefeitura (CRUD de rotas, motoristas, relatórios)
        """

AUTHORIZATIONS = {
    "Bearer": {
        "type": "apiKey",
        "in": "header",
        "name": "Authorization",
        "description": "JWT token. Format: Bearer <token>",
    }
}

# Ordem preservada da montagem original: qualquer mudança aqui altera o
# app.url_map, que é contrato público consumido pelo frontend.
NAMESPACES = (
    (auth_ns, "/v1/auth"),
    (user_ns, "/v1/users"),
    (notificacoes_ns, "/v1/notificacoes"),
    (onibus_ns, "/v1/onibus"),
    (rotas_ns, "/v1/rotas"),
    (pontos_ns, "/v1/pontos"),
    (routing_ns, "/v1/routing"),
    (viagem_ns, "/v1/viagens"),
    (inst_ns, "/v1/instituicoes"),
    (alunos_ns, "/v1/alunos"),
    (ocorrencias_ns, "/v1/ocorrencias"),
    (dashboard_ns, "/v1/dashboard"),
    (feedback_ns, "/v1/feedback"),
    (telemetria_ns, "/v1/telemetria"),
    (convites_ns, "/v1/convites"),
    (cep_ns, "/v1/cep"),
)


def register_extensions(app: Flask, settings: Settings) -> None:
    """Logging, CORS e as extensões Flask (SQLAlchemy, JWT)."""
    setup_logging(app)
    setup_request_id_middleware(app)
    logger.info(
        "Application starting", extra={"environment": settings.ENV, "debug": settings.DEBUG}
    )
    # Sessão por cookie exige origens explícitas em CORS_ORIGINS: com "*" o navegador recusa credenciais.
    init_cors(
        app,
        settings,
        allow_headers=[*DEFAULT_CORS_ALLOW_HEADERS, CABECALHO_COOKIE],
        expose_headers=[
            "Retry-After",
            "X-RateLimit-Limit",
            "X-RateLimit-Remaining",
            "X-RateLimit-Reset",
        ],
    )
    if settings.CORS_ORIGINS == "*":
        logger.warning(
            "CORS_ORIGINS vazio: o login do site por cookie não funciona. "
            "Liste a origem do site em CORS_ORIGINS (ex.: http://localhost:8081)."
        )
    db.init_app(app)
    jwt.init_app(app)
    limiter.init_app(app)


def configure_security(app: Flask, settings: Settings) -> None:
    """Headers de segurança e checagem de produção. O CSP é o mesmo de antes do buska-core."""
    setup_security_headers(
        app,
        csp_extra_sources={
            "script-src": ["https://unpkg.com"],
            "style-src": ["https://unpkg.com"],
            "img-src": ["https://tile.openstreetmap.org", "https:"],
            "connect-src": ["https:"],
        },
        allow_unsafe_inline_scripts=True,
        allow_unsafe_inline_styles=True,
        allow_unsafe_eval=True,
    )
    if not settings.DEBUG:
        security_warnings = check_production_security(app)
        if security_warnings:
            logger.warning("Security configuration warnings", extra={"warnings": security_warnings})


def register_blueprints(app: Flask) -> Api:
    """Cria a Api do flask-restx e registra os namespaces da v1."""
    api = Api(
        app,
        title="BusKá API",
        version="1.0.0",
        description=API_DESCRIPTION,
        doc="/docs",
        authorizations=AUTHORIZATIONS,
        security="Bearer",
        contact="BusKá Team",
    )

    # API v1 routes
    for namespace, path in NAMESPACES:
        api.add_namespace(namespace, path=path)

    return api


def manter_aviso_de_servico_externo(payload: dict[str, Any], err: Exception, status: int) -> Any:
    """CEP e roteamento fora do ar (502/503) mantêm a mensagem: é texto fixo nosso, sem detalhe interno,
    e diz ao usuário que pode tentar de novo ou digitar o endereço à mão."""
    if isinstance(err, AppError) and status in (502, 503):
        payload["error"]["message"] = err.message
    return payload
