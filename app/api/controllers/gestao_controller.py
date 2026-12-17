from typing import Any

from flask import Response, request
from flask_jwt_extended import get_jwt_identity, jwt_required
from flask_restx import Namespace, Resource

from app.core.exceptions import ValidationError
from app.schemas.dashboard_schema import PaginaQuerySchema
from app.schemas.gestao_schema import (
    AceitarConviteGestorSchema,
    AtividadesQuerySchema,
    ConfiguracoesSchema,
    ConvidarGestorSchema,
)
from app.services import gestao_service
from app.utils import validate_uuid

api = Namespace("gestao", description="Gestores, histórico e configurações da prefeitura")

pagina_query_schema = PaginaQuerySchema()
atividades_query_schema = AtividadesQuerySchema()
convidar_schema = ConvidarGestorSchema()
aceitar_schema = AceitarConviteGestorSchema()
configuracoes_schema = ConfiguracoesSchema()


@api.route("/gestores")
class GestoresResource(Resource):
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """(Master) Gestores da prefeitura, por página"""
        filtros = pagina_query_schema.load(request.args.to_dict())
        return gestao_service.gestores(get_jwt_identity(), filtros), 200


@api.route("/gestores/<string:gestor_id>/acesso")
class AcessoDoGestorResource(Resource):
    @jwt_required()
    def delete(self, gestor_id: str) -> tuple[dict[str, str], int]:
        """(Master) Remove o acesso e encerra as sessões do gestor"""
        gestao_service.remover_acesso(get_jwt_identity(), str(validate_uuid(gestor_id)))
        return {"message": "Acesso removido"}, 200

    @jwt_required()
    def put(self, gestor_id: str) -> tuple[dict[str, str], int]:
        """(Master) Restaura o acesso do gestor"""
        gestao_service.restaurar_acesso(get_jwt_identity(), str(validate_uuid(gestor_id)))
        return {"message": "Acesso restaurado"}, 200


@api.route("/convites")
class ConvitesDeGestorResource(Resource):
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """(Master) Convites em aberto, por página"""
        filtros = pagina_query_schema.load(request.args.to_dict())
        return gestao_service.convites(get_jwt_identity(), filtros), 200

    @jwt_required()
    def post(self) -> tuple[dict[str, str], int]:
        """(Master) Convida um gestor por e-mail"""
        dados = convidar_schema.load(request.get_json(silent=True) or {})
        gestao_service.convidar(get_jwt_identity(), dados)
        return {"message": "Convite enviado"}, 201


@api.route("/convites/<string:convite_id>")
class ConviteDeGestorResource(Resource):
    @jwt_required()
    def delete(self, convite_id: str) -> tuple[dict[str, str], int]:
        """(Master) Cancela um convite em aberto"""
        gestao_service.cancelar_convite(get_jwt_identity(), str(validate_uuid(convite_id)))
        return {"message": "Convite cancelado"}, 200


@api.route("/aceite/<string:token>")
class AceiteDoConviteResource(Resource):
    def get(self, token: str) -> tuple[dict[str, Any], int]:
        """(Público) Dados do convite para a tela de cadastro"""
        return gestao_service.ver_convite(token), 200

    def post(self, token: str) -> tuple[dict[str, str], int]:
        """(Público) Conclui o cadastro do gestor convidado"""
        dados = aceitar_schema.load(request.get_json(silent=True) or {})
        gestao_service.aceitar_convite(token, dados)
        return {"message": "Cadastro concluído"}, 201


@api.route("/atividades")
class AtividadesResource(Resource):
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """(Master) O que os gestores fizeram, do mais novo para o mais antigo"""
        filtros = atividades_query_schema.load(request.args.to_dict())
        return gestao_service.atividades(get_jwt_identity(), filtros), 200


@api.route("/configuracoes")
class ConfiguracoesResource(Resource):
    @jwt_required()
    def get(self) -> tuple[dict[str, Any], int]:
        """(Gestor) Parâmetros da prefeitura"""
        return gestao_service.configuracoes(get_jwt_identity()), 200

    @jwt_required()
    def put(self) -> tuple[dict[str, Any], int]:
        """(Master) Altera os parâmetros"""
        dados = configuracoes_schema.load(request.get_json(silent=True) or {})
        return gestao_service.salvar_configuracoes(get_jwt_identity(), dados), 200


@api.route("/logo")
class LogoResource(Resource):
    @jwt_required()
    def get(self) -> Response:
        """(Gestor) Imagem da logo"""
        imagem, tipo = gestao_service.logo(get_jwt_identity())
        # O endereço leva a versão da logo, então o navegador pode guardar.
        cabecalhos = {
            "Cache-Control": "private, max-age=86400",
            "X-Content-Type-Options": "nosniff",
        }
        return Response(imagem, mimetype=tipo, headers=cabecalhos)

    @jwt_required()
    def put(self) -> tuple[dict[str, Any], int]:
        """(Master) Envia a logo: o corpo do pedido é a própria imagem"""
        # Lê no máximo um byte além do limite: o bastante para recusar sem carregar o resto.
        imagem = request.stream.read(gestao_service.MAXIMO_DA_LOGO + 1)
        if not imagem:
            raise ValidationError("Envie uma imagem PNG ou JPG")
        return gestao_service.salvar_logo(get_jwt_identity(), imagem), 200

    @jwt_required()
    def delete(self) -> tuple[dict[str, Any], int]:
        """(Master) Remove a logo"""
        return gestao_service.salvar_logo(get_jwt_identity(), None), 200
