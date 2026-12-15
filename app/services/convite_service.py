"""Convites de cadastro de aluno: o gestor pré-cadastra, o aluno conclui pelo link e PIN."""

import hmac
import os
from copy import copy
from datetime import UTC, date, datetime
from functools import cache, partial
from typing import Any

from buska_core import invites
from buska_core.auth import hash_password
from buska_core.config import Settings
from buska_core.exceptions import ConflictError, NotFoundError, ValidationError
from buska_core.transaction import transactional
from buska_core.validation import validate_cpf, validate_email, validate_password, validate_uuid
from flask import current_app
from marshmallow.exceptions import ValidationError as MarshmallowValidationError

from app.core.authz import get_gestor_or_403
from app.extensions import audit_logger
from app.models.base import db
from app.models.convite import (
    ACEITO,
    CANCELADO,
    ENVIADO,
    EXPIRADO,
    PENDENTE,
    STATUS_DO_CONVITE,
    Convite,
)
from app.models.enum import UserRole, UserStatus
from app.models.geo import Instituicao
from app.models.rota import Rota, RotaAluno, RotaPonto
from app.models.user import Aluno, User
from app.schemas.validators import validate_phone
from app.services import aluno_service
from app.utils.email_template import LOGO_INLINE, montar_email_html

LIMITE_LOTE = 500

# Versão dos documentos publicados em /termos-de-uso e /politica-de-privacidade. O aceite grava
# esta versão no convite. Troque junto com o Anexo I (histórico) dos documentos.
TERMOS_DE_USO_VERSAO = "1.3"
TERMOS_DE_USO_TEXTO = (
    "Ao continuar, você declara que leu e concorda com os Termos de Serviço e com a Política de "
    "Privacidade do BusKá. Usamos seus dados (nome, e-mail, CPF, endereço e a localização durante "
    "as viagens) para organizar o transporte escolar do seu município. Esta é a versão de "
    "demonstração."
)

CODIGO_INVALIDO = (
    "E-mail ou código incorreto. Confira o e-mail do convite; depois de várias tentativas, "
    "peça o reenvio ao gestor."
)

ENDERECO_CAMPOS = {
    "obrigatorios": ["logradouro", "numero", "bairro", "cidade", "estado"],
    "opcionais": ["cep", "complemento"],
}


@cache
def _settings_base() -> Settings:
    # Uma leitura só do ambiente: Settings() loga avisos de config a cada instância.
    return Settings()


def convite_settings() -> Settings:
    """FRONTEND_URL, segredo do PIN e modo dev seguem o app.config e o ambiente, como antes."""
    settings = copy(_settings_base())
    settings.FRONTEND_URL = current_app.config.get("FRONTEND_URL") or ""
    settings.DEBUG = os.getenv("FLASK_ENV", "development") == "development"
    # Sem INVITE_PIN_SECRET o HMAC do PIN segue com JWT_SECRET_KEY: convites abertos valem.
    settings.INVITE_PIN_SECRET = (
        os.getenv("INVITE_PIN_SECRET") or current_app.config["JWT_SECRET_KEY"]
    )
    return settings


def _expirar_vencidos(prefeitura_id) -> None:
    invites.expire_overdue(db.session, Convite, Convite.prefeitura_id == prefeitura_id)


# ─── Gestor: criar em lote ─────────────────────────────────────────────────────


def _texto(item: dict[str, Any], campo: str) -> str | None:
    valor = item.get(campo)
    if valor is None:
        return None
    if not isinstance(valor, str):
        raise ValidationError(f"O campo {campo} deve ser texto")
    valor = valor.strip()
    if valor == "":
        return None
    return valor


def _ids_validos(modelo, itens: list[dict[str, Any]], campo: str, prefeitura_id) -> set[str]:
    """Ids citados no lote que existem na prefeitura, numa query só por tipo."""
    candidatos = []
    for item in itens:
        valor = item.get(campo)
        if not isinstance(valor, str):
            continue
        try:
            candidatos.append(validate_uuid(valor.strip(), campo))
        except ValidationError:
            continue
    ids: set[str] = set()
    if not candidatos:
        return ids
    linhas = (
        db.session.query(modelo.id)
        .filter(modelo.prefeitura_id == prefeitura_id, modelo.id.in_(candidatos))
        .all()
    )
    for linha in linhas:
        ids.add(str(linha[0]))
    return ids


def _id_opcional(item: dict[str, Any], campo: str, rotulo: str, validos: set[str]) -> str | None:
    valor = _texto(item, campo)
    if valor is None:
        return None
    valor = valor.lower()
    if valor not in validos:
        raise ValidationError(f"{rotulo} inválido")
    return valor


def _rotas_extras_ids(item: dict[str, Any], rota_id: str | None, validos: set[str]) -> list[str]:
    valor = item.get("rotas_extras_ids") or []
    if not isinstance(valor, list):
        raise ValidationError("Rota inválida")
    ids: list[str] = []
    for extra in valor:
        if not isinstance(extra, str) or extra.strip().lower() not in validos:
            raise ValidationError("Rota inválida")
        extra = extra.strip().lower()
        if extra != rota_id and extra not in ids:
            ids.append(extra)
    return ids


def _validar_item(item: dict[str, Any], validos: dict[str, set[str]]) -> dict[str, Any]:
    email = validate_email(_texto(item, "email") or "")

    nome = _texto(item, "nome")
    if nome is None:
        raise ValidationError("Nome é obrigatório")
    if len(nome) > 100:
        raise ValidationError("Nome deve ter no máximo 100 caracteres")

    telefone = _texto(item, "telefone")
    if telefone is not None:
        telefone = validate_phone(telefone)

    rota_id = _id_opcional(item, "rota_id", "Rota", validos["rota_id"])
    return {
        "email": email,
        "nome": nome,
        "telefone": telefone,
        "instituicao_id": _id_opcional(
            item, "instituicao_id", "Instituição", validos["instituicao_id"]
        ),
        "rota_id": rota_id,
        "rotas_extras_ids": _rotas_extras_ids(item, rota_id, validos["rota_id"]),
    }


def _linha(posicao: int, email: str, resultado: str, motivo: str = "", convite_id=None) -> dict:
    return {
        "linha": posicao,
        "email": email,
        "resultado": resultado,
        "motivo": motivo,
        "id": str(convite_id) if convite_id else None,
    }


def criar_convites(gestor_id: str, itens: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Grava convites PENDENTES em lote. Uma linha com problema não impede as outras."""
    gestor = get_gestor_or_403(gestor_id, "Apenas gestores podem convidar alunos")
    if len(itens) == 0:
        raise ValidationError("Envie ao menos um convite")
    if len(itens) > LIMITE_LOTE:
        raise ValidationError(f"O lote aceita no máximo {LIMITE_LOTE} convites")

    prefeitura_id = gestor.prefeitura_id
    gestor_uuid = gestor.id
    _expirar_vencidos(prefeitura_id)

    # Consultas em bloco: o custo em queries não cresce com o tamanho do lote.
    emails: list[str] = []
    for item in itens:
        if isinstance(item.get("email"), str):
            emails.append(item["email"].strip().lower())
    emails_com_conta: set[str] = set()
    for linha in db.session.query(User.email).filter(User.email.in_(emails)).all():
        emails_com_conta.add(linha[0])
    por_email: dict[str, Convite] = {}
    consulta = Convite.query.filter(
        Convite.prefeitura_id == prefeitura_id,
        Convite.email.in_(emails),
        Convite.status.in_([PENDENTE, ENVIADO, EXPIRADO]),
    )
    for existente in consulta.all():
        por_email[existente.email] = existente
    # As rotas extras entram na mesma conferência da principal, numa query só.
    rotas_citadas = list(itens)
    for item in itens:
        if isinstance(item.get("rotas_extras_ids"), list):
            rotas_citadas += [{"rota_id": extra} for extra in item["rotas_extras_ids"]]
    validos = {
        "instituicao_id": _ids_validos(Instituicao, itens, "instituicao_id", prefeitura_id),
        "rota_id": _ids_validos(Rota, rotas_citadas, "rota_id", prefeitura_id),
    }

    resultados: list[dict[str, Any]] = []
    gravados: dict[str, Convite] = {}
    with transactional(db.session):
        for posicao, item in enumerate(itens, start=1):
            email_informado = ""
            if isinstance(item.get("email"), str):
                email_informado = item["email"]
            try:
                dados = _validar_item(item, validos)
            except ValidationError as erro:
                resultados.append(_linha(posicao, email_informado, "INVALIDO", erro.message))
                continue
            except MarshmallowValidationError as erro:
                motivo = str(erro.messages[0])
                resultados.append(_linha(posicao, email_informado, "INVALIDO", motivo))
                continue

            email = dados["email"]
            if email in emails_com_conta:
                resultados.append(_linha(posicao, email, "PULADO", "E-mail já possui conta"))
                continue

            convite = por_email.get(email)
            if convite is not None and convite.status != EXPIRADO:
                resultados.append(
                    _linha(posicao, email, "PULADO", "Já existe convite em aberto", convite.id)
                )
                continue

            if convite is None:
                convite = Convite(prefeitura_id=prefeitura_id, email=email)
                resultado = "CRIADO"
            else:
                resultado = "RENOVADO"
            convite.criado_por_id = gestor_uuid
            convite.nome = dados["nome"]
            convite.telefone = dados["telefone"]
            convite.instituicao_id = dados["instituicao_id"]
            convite.rota_id = dados["rota_id"]
            convite.rotas_extras = (
                Rota.query.filter(Rota.id.in_(dados["rotas_extras_ids"])).all()
                if dados["rotas_extras_ids"]
                else []
            )
            invites.requeue(convite)
            db.session.add(convite)
            por_email[email] = convite
            gravados[email] = convite
            resultados.append(_linha(posicao, email, resultado))

        # O id do convite novo só existe depois do flush.
        db.session.flush()
        for linha in resultados:
            if linha["resultado"] in ("CRIADO", "RENOVADO"):
                linha["id"] = str(gravados[linha["email"]].id)

    audit_logger.log_user_action(
        action="criar_convites",
        user_id=gestor_id,
        resource_type="convite",
        details={"linhas": len(itens)},
    )
    return resultados


# ─── Gestor: listar, reenviar, cancelar ────────────────────────────────────────


def listar_convites(gestor_id: str, status: str | None = None) -> list[Convite]:
    gestor = get_gestor_or_403(gestor_id, "Apenas gestores podem listar convites")
    if status is not None and status not in STATUS_DO_CONVITE:
        raise ValidationError(f"Status inválido. Use: {', '.join(STATUS_DO_CONVITE)}")

    _expirar_vencidos(gestor.prefeitura_id)
    consulta = Convite.query.filter_by(prefeitura_id=gestor.prefeitura_id)
    if status is not None:
        consulta = consulta.filter_by(status=status)
    return consulta.order_by(Convite.created_at.desc()).all()


def _convite_da_prefeitura(gestor, convite_id: str) -> Convite:
    # Travado como no aceite do core: reenviar/cancelar não sobrescrevem um aceite simultâneo.
    convite = db.session.get(
        Convite,
        validate_uuid(convite_id, "Convite"),
        with_for_update=True,
        populate_existing=True,
    )
    if convite is None or convite.prefeitura_id != gestor.prefeitura_id:
        raise NotFoundError("Convite não encontrado")
    return convite


def reenviar_convite(gestor_id: str, convite_id: str) -> Convite:
    """Volta o convite para a fila. O job gera link e PIN novos, e os antigos deixam de valer."""
    gestor = get_gestor_or_403(gestor_id, "Apenas gestores podem reenviar convites")
    convite = _convite_da_prefeitura(gestor, convite_id)
    if User.query.filter_by(email=convite.email).first():
        # O aluno já se cadastrou por fora: um link novo nunca poderia ser aceito.
        db.session.rollback()
        raise ConflictError("E-mail já possui conta", field="email")
    with transactional(db.session):
        invites.requeue(convite)

    audit_logger.log_user_action(
        action="reenviar_convite",
        user_id=gestor_id,
        resource_type="convite",
        resource_id=str(convite.id),
    )
    return convite


def cancelar_convite(gestor_id: str, convite_id: str) -> None:
    gestor = get_gestor_or_403(gestor_id, "Apenas gestores podem cancelar convites")
    convite = _convite_da_prefeitura(gestor, convite_id)
    if convite.status in (ACEITO, CANCELADO):
        raise ConflictError("Este convite já foi aceito ou cancelado")

    with transactional(db.session):
        convite.status = CANCELADO

    audit_logger.log_user_action(
        action="cancelar_convite",
        user_id=gestor_id,
        resource_type="convite",
        resource_id=str(convite.id),
    )


# ─── Aluno convidado: PIN e aceite ─────────────────────────────────────────────


def _hash_pin_app(settings: Settings, convite: Convite, pin: str) -> str:
    # Amarrado ao token_hash: um reenvio troca o token e invalida também o PIN antigo no app.
    return invites.hash_pin(settings.INVITE_PIN_SECRET, convite.token_hash, pin)


def _convite_por_codigo(email: str, pin: str, settings: Settings) -> Convite:
    """Pelo app: o convite enviado deste e-mail, travado como no core, com o PIN conferido.

    E-mail sem convite, PIN errado e convite bloqueado dão o mesmo erro, para não revelar quem
    foi convidado.
    O mesmo e-mail pode ter convite aberto em mais de uma prefeitura: vale o do PIN certo.
    """
    candidatos = (
        Convite.query.filter(
            Convite.email == email.strip().lower(),
            Convite.status == ENVIADO,
            Convite.expira_em > datetime.now(UTC),
            Convite.pin_hash_app.isnot(None),
        )
        .order_by(Convite.id)  # ordem fixa das travas: requisições paralelas não se travam
        .with_for_update()
        .populate_existing()
        .all()
    )
    if not candidatos:
        db.session.rollback()
        raise ValidationError(CODIGO_INVALIDO)
    abertos = [c for c in candidatos if c.pin_tentativas_app < settings.INVITE_PIN_MAX_ATTEMPTS]
    if not abertos:
        db.session.rollback()
        raise ValidationError(CODIGO_INVALIDO)
    for convite in abertos:
        if hmac.compare_digest(convite.pin_hash_app, _hash_pin_app(settings, convite, pin)):
            return convite

    # A trava das linhas serializa as tentativas. Cada erro conferiu todos os convites, então
    # conta para cada um o total de PINs testados: o limite vale por e-mail, não por convite.
    with transactional(db.session):
        for convite in abertos:
            convite.pin_tentativas_app += len(abertos)
    raise ValidationError(CODIGO_INVALIDO)


def validar_pin(token: str, pin: str) -> dict[str, Any]:
    """Só depois do PIN correto devolve os dados do convite e os termos de uso."""
    convite = invites.verify_pin(db.session, Convite, token, pin, convite_settings())
    resposta = _dados_do_convite(convite)
    db.session.rollback()  # só leitura: solta a trava FOR UPDATE do verify_pin
    return resposta


def validar_codigo(email: str, pin: str) -> dict[str, Any]:
    """Pelo app: e-mail e PIN do convite no lugar do link."""
    convite = _convite_por_codigo(email, pin, convite_settings())
    resposta = _dados_do_convite(convite)
    db.session.rollback()  # só leitura: solta a trava FOR UPDATE
    return resposta


def _dados_do_convite(convite: Convite) -> dict[str, Any]:
    return {
        "nome": convite.nome,
        "email": convite.email,
        "telefone": convite.telefone,
        "instituicao_id": str(convite.instituicao_id) if convite.instituicao_id else None,
        "instituicao_nome": convite.instituicao.nome if convite.instituicao else None,
        "rota_id": str(convite.rota_id) if convite.rota_id else None,
        "rota_nome": " e ".join(rota.nome for rota in convite.rotas) or None,
        "endereco_campos": ENDERECO_CAMPOS,
        "termos_versao": TERMOS_DE_USO_VERSAO,
        "termos_texto": TERMOS_DE_USO_TEXTO,
        "instituicoes_opcoes": [
            {"id": str(i.id), "nome": i.nome} for i in _instituicoes_com_parada(convite)
        ],
    }


def _instituicoes_com_parada(convite: Convite) -> list[Instituicao]:
    """As que o aluno pode escolher: com parada nas rotas do convite (sem rota, as da prefeitura
    com parada). Sem ponto o aluno não consegue confirmar presença."""
    consulta = Instituicao.query.filter(
        Instituicao.prefeitura_id == convite.prefeitura_id, Instituicao.ponto_id.isnot(None)
    )
    if convite.rotas:
        pontos_da_rota = db.session.query(RotaPonto.ponto_id).filter(
            RotaPonto.rota_id.in_([rota.id for rota in convite.rotas])
        )
        consulta = consulta.filter(Instituicao.ponto_id.in_(pontos_da_rota))
    return consulta.order_by(Instituicao.nome).all()


def _instituicoes_escolhidas(convite: Convite, ids: list[str] | None) -> list[Instituicao]:
    """As marcadas no cadastro, na ordem e sem repetir. Vazia se o app não mandou nenhuma."""
    if not ids:
        return []
    validas = {str(i.id): i for i in _instituicoes_com_parada(convite)}
    escolhidas: list[Instituicao] = []
    for instituicao_id in ids:
        escolhida = validas.get(str(instituicao_id).strip().lower())
        if escolhida is None:
            raise ValidationError(
                "Escolha instituições da sua rota.", details={"field": "instituicao_ids"}
            )
        if escolhida not in escolhidas:
            escolhidas.append(escolhida)
    return escolhidas


def _criar_aluno(convite: Convite, dados: dict[str, Any]) -> tuple[Aluno, str]:
    """on_accept do core: roda na transação do aceite, com o convite travado."""
    if dados.get("aceite_termos") is not True:
        raise ValidationError("É preciso aceitar os termos de uso")
    senha = validate_password(dados["senha"])
    cpf = validate_cpf(dados["cpf"])
    nascimento: date = dados["data_nascimento"]
    if nascimento > date.today():
        raise ValidationError("Data de nascimento inválida")
    telefone = dados.get("telefone") or convite.telefone
    if telefone:
        telefone = validate_phone(telefone)

    if User.query.filter_by(email=convite.email).first():
        raise ConflictError("Este e-mail já está cadastrado.", field="email")
    if User.query.filter_by(cpf=cpf).first():
        raise ConflictError("Este CPF já está cadastrado.", field="cpf")
    escolhidas = _instituicoes_escolhidas(convite, dados.get("instituicao_ids"))

    aluno = Aluno(
        prefeitura_id=convite.prefeitura_id,
        nome=convite.nome,
        email=convite.email,
        senha_hash=hash_password(senha),
        cpf=cpf,
        telefone=telefone,
        role=UserRole.ALUNO,
        data_nascimento=nascimento,
        instituicao_id=convite.instituicao_id,
    )
    if aluno.is_minor:
        if not dados.get("nome_responsavel"):
            raise ValidationError(
                "Nome do responsável é obrigatório para menores de 18 anos",
                details={"field": "nome_responsavel"},
            )
        aluno.status = UserStatus.PENDING_SIGNUP
        aluno.nome_responsavel = dados["nome_responsavel"]
        aluno.cpf_responsavel = dados.get("cpf_responsavel")
        aluno_service.preparar_consentimento_responsavel(aluno, dados.get("email_responsavel"))
    else:
        aluno.status = UserStatus.ACTIVE
        aluno.signup_completed_at = datetime.now(UTC)
    db.session.add(aluno)
    db.session.flush()
    if escolhidas:
        aluno.instituicao_id = escolhidas[0].id
        aluno.instituicoes_extras = escolhidas[1:]  # type: ignore[assignment, unused-ignore]

    for rota in convite.rotas:
        db.session.add(RotaAluno(rota_id=rota.id, aluno_id=aluno.id))
    aluno_service.gravar_endereco_de_moradia(aluno, dados["endereco"])

    convite.termos_versao = TERMOS_DE_USO_VERSAO
    convite.aluno_id = aluno.id
    convite.pin_hash_app = None
    return aluno, str(convite.id)


def aceitar_convite(token: str, dados: dict[str, Any]) -> Aluno:
    """Cria o Aluno a partir do convite. Maior de idade entra ACTIVE, menor aguarda o responsável."""
    aluno, convite_id = invites.accept(
        db.session,
        Convite,
        token=token,
        pin=dados["pin"],
        settings=convite_settings(),
        on_accept=lambda convite: _criar_aluno(convite, dados),
    )
    return _depois_do_aceite(aluno, convite_id)


def aceitar_codigo(email: str, dados: dict[str, Any]) -> Aluno:
    """Pelo app: cria o Aluno com e-mail e PIN. Faz o que o accept do core faz, sem o token."""
    convite = _convite_por_codigo(email, dados["pin"], convite_settings())
    with transactional(db.session):
        aluno, convite_id = _criar_aluno(convite, dados)
        convite.status = ACEITO
        convite.aceito_em = datetime.now(UTC)
        convite.pin_hash = None
    return _depois_do_aceite(aluno, convite_id)


def _depois_do_aceite(aluno: Aluno, convite_id: str) -> Aluno:
    if aluno.is_minor:
        aluno_service.enviar_email_consentimento_responsavel(aluno)

    audit_logger.log_user_action(
        action="aceitar_convite",
        user_id=str(aluno.id),
        resource_type="convite",
        resource_id=convite_id,
    )
    return aluno


# ─── Envio do e-mail (chamado pelo job_convites) ───────────────────────────────


def _montar_email(settings: Settings, convite: Convite, link: str, pin: str) -> invites.InviteEmail:
    """Assunto, texto simples e HTML do convite. Grava também o PIN do app, que só existe aqui.

    shortcut: em desenvolvimento sem e-mail o core não chama o render, então o convite só vale
    pelo link; o certo é o core expor um gancho na emissão do PIN.
    """
    convite.pin_hash_app = _hash_pin_app(settings, convite, pin)
    convite.pin_tentativas_app = 0
    assunto = "Seu convite para o BusKá"
    url_web = settings.FRONTEND_URL.strip().rstrip("/")
    url_apk = f"{url_web}/buska.apk"
    texto = (
        f"Oi, {convite.nome}!\n\n"
        "Que bom ter você com a gente! Você foi convidado(a) para usar o BusKá, "
        "o app que ajuda a acompanhar o seu transporte escolar.\n"
        "Esta é uma versão de testes e a sua opinião vai ajudar muito a melhorar o app. "
        "Siga os passos abaixo, são rapidinhos.\n\n"
        "1. Conclua seu cadastro\n"
        "Abra o link e informe o código de acesso (PIN). O código é pessoal.\n"
        f"Link: {link}\n"
        f"Código de acesso (PIN): {pin}\n"
        "Já instalou o app? Toque em Recebi um convite e digite o seu e-mail e este código.\n"
        f"O convite vale por {settings.INVITE_TTL_DAYS} dias. "
        "Se você não esperava este e-mail, ignore esta mensagem.\n\n"
        "2. Instale o BusKá\n"
        "ANDROID (pelo app):\n"
        "Ainda não temos o registro oficial do app na Play Store. "
        "Por isso você instala o app por um arquivo, em poucos toques.\n"
        f"- Baixe o arquivo: {url_apk}\n"
        "- Abra o arquivo baixado. Se o Android avisar sobre fontes desconhecidas, "
        "toque em Configurações e permita a instalação.\n"
        "- Toque em Instalar e depois em Abrir.\n"
        "IPHONE (pelo navegador):\n"
        "Ainda não temos a conta da Apple necessária para publicar o app na App Store. "
        "Por isso, no iPhone, você usa o BusKá pelo navegador (Safari), sem instalar nada.\n"
        f"- Abra no navegador (Safari): {url_web}\n"
        "- Para ter um ícone na tela inicial, toque em Compartilhar e depois em "
        "Adicionar à Tela de Início.\n\n"
        "3. Abra o app e entre\n"
        "Entre com o e-mail e a senha que você criou no cadastro. "
        "Se o app pedir permissão para enviar notificações, aceite: "
        "é assim que você recebe os avisos do ônibus.\n\n"
        "Qualquer dúvida ou problema, escreva para contato.buska@gmail.com. "
        "Dentro do app, o botão Enviar feedback leva a sua opinião direto para a equipe.\n\n"
        "Bem-vindo(a) a bordo! Equipe BusKá"
    )
    pagina = montar_email_html(
        titulo="Bem-vindo(a) ao BusKá!",
        preheader="Conclua seu cadastro no BusKá com o link e o código de acesso.",
        saudacao=f"Oi, {convite.nome}! 👋",
        paragrafos=[
            "Que bom ter você com a gente! Você foi convidado(a) para usar o BusKá, "
            "o app que ajuda a acompanhar o seu transporte escolar.",
            "Esta é uma versão de testes e a sua opinião vai ajudar muito a melhorar o app. "
            "Siga os passos abaixo, são rapidinhos.",
        ],
        botao_texto="Concluir meu cadastro",
        botao_url=link,
        pin=pin,
        validade=(
            f"O convite vale por {settings.INVITE_TTL_DAYS} dias. "
            "Se você não esperava este e-mail, ignore esta mensagem."
        ),
        links_app=(url_apk, url_web),
    )
    return invites.InviteEmail(assunto, texto, pagina, LOGO_INLINE)


def processar_envios() -> int:
    """Envia os convites PENDENTES (job_convites). Devolve quantos saíram da fila."""
    settings = convite_settings()
    return invites.send_pending(
        db.session, Convite, render=partial(_montar_email, settings), settings=settings
    )
