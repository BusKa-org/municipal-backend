"""Student (Aluno) service - registration, profile management."""

import logging
import secrets
from datetime import UTC, datetime, timedelta
from typing import Any, cast

from buska_core.auth import hash_password
from buska_core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from buska_core.notifications import send_email
from buska_core.transaction import transactional
from buska_core.validation import validate_cpf, validate_email, validate_password
from flask import current_app
from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError

from app.core.authz import get_gestor_or_403
from app.extensions import audit_logger
from app.models.base import db
from app.models.convite import ENVIADO as CONVITE_ENVIADO, PENDENTE as CONVITE_PENDENTE, Convite
from app.models.enum import UserRole, UserStatus
from app.models.geo import Endereco, Instituicao, Ponto
from app.models.user import Aluno, Gestor, User
from app.services.notificacao_service import NotificacaoService
from app.utils.email_template import LOGO_INLINE, montar_email_html

logger = logging.getLogger(__name__)


def enviar_email_consentimento_responsavel(aluno: Aluno) -> None:
    """Send a consent request email to the aluno's guardian."""
    frontend_url = current_app.config.get("FRONTEND_URL", "http://localhost:8081")
    link = f"{frontend_url.rstrip('/')}/guardian-consent?token={aluno.guardian_token}"

    subject = "Autorização necessária: BusKá"
    body_plain = (
        f"Olá!\n\n"
        f"O(A) estudante {aluno.nome} solicitou cadastro no BusKá, "
        f"aplicativo de transporte escolar.\n\n"
        f"Como responsável legal, você precisa autorizar o uso do app antes que o cadastro "
        f"seja enviado para análise do gestor municipal.\n\n"
        f"Clique no link abaixo para confirmar ou recusar:\n{link}\n\n"
        f"Este link é válido por 7 dias.\n\n"
        f"Atenciosamente,\nEquipe BusKá"
    )
    body_html = montar_email_html(
        titulo="Autorização de cadastro",
        preheader=f"{aluno.nome} pediu cadastro no BusKá e precisa da sua autorização.",
        saudacao="Olá!",
        paragrafos=[
            f"O(A) estudante {aluno.nome} solicitou cadastro no BusKá, "
            "aplicativo de transporte escolar municipal.",
            "Como responsável legal, sua autorização é necessária para que o cadastro "
            "seja encaminhado ao gestor municipal.",
        ],
        botao_texto="Clique aqui para responder",
        botao_url=link,
        validade="Este link expira em 7 dias.",
    )
    try:
        send_email(
            to=aluno.email_responsavel,
            subject=subject,
            body_plain=body_plain,
            body_html=body_html,
            inline_images=LOGO_INLINE,
        )
    except Exception:
        logger.exception("Failed to send guardian consent email for aluno %s", aluno.id)


def preparar_consentimento_responsavel(aluno: Aluno, email_responsavel: str | None) -> None:
    """Requires the guardian's e-mail and creates the minor's consent token."""
    if not email_responsavel:
        raise ValidationError(
            "E-mail do responsável é obrigatório para menores de 18 anos",
            details={"field": "email_responsavel"},
        )
    aluno.email_responsavel = email_responsavel.strip().lower()
    aluno.guardian_token = secrets.token_urlsafe(32)


def get_guardian_consent_info(token: str) -> Aluno:
    """Return public aluno info for the guardian consent screen (no auth)."""
    aluno = db.session.query(Aluno).filter_by(guardian_token=token).first()
    if not aluno:
        raise NotFoundError("Link de consentimento inválido ou já utilizado")
    return aluno


def record_guardian_consent(token: str) -> Aluno:
    """
    Record guardian consent and advance the aluno to PENDING_APPROVAL.

    Raises: NotFoundError, ValidationError, AppError
    """
    aluno = db.session.query(Aluno).filter_by(guardian_token=token).first()
    if not aluno:
        raise NotFoundError("Link de consentimento inválido ou já utilizado")

    if aluno.guardian_consented_at:
        raise ValidationError("Consentimento já registrado anteriormente")

    # The link is valid for 7 days from sign-up.
    if aluno.created_at:
        expires_at = aluno.created_at + timedelta(days=7)
        if datetime.now(UTC) > expires_at:
            raise ValidationError("Este link expirou. Peça ao estudante que refaça o cadastro.")

    with transactional(db.session):
        aluno.guardian_consented_at = db.func.now()
        aluno.guardian_token = None
        aluno.status = UserStatus.PENDING_APPROVAL
        db.session.flush()

        gestores = db.session.query(Gestor).filter_by(prefeitura_id=aluno.prefeitura_id).all()
        for gestor in gestores:
            NotificacaoService._criar_notificacao_interna(
                usuario_id=str(gestor.id),
                titulo="Novo cadastro aguardando aprovação",
                mensagem=(
                    f"O responsável do aluno {aluno.nome} autorizou o cadastro. "
                    "Acesse a tela Equipe para aprovar."
                ),
            )

    return aluno


def _tem_convite_aberto(email: str) -> bool:
    """A pending invite hasn't been sent yet; a sent one is valid until it expires."""
    from app.services.convite_service import convite_settings  # circular import at module level

    max_envios = convite_settings().INVITE_SEND_MAX_ATTEMPTS
    return (
        db.session.query(Convite.id)
        .filter(
            Convite.email == email,
            or_(
                # A pending invite out of send attempts never arrives: don't block standalone sign-up.
                and_(Convite.status == CONVITE_PENDENTE, Convite.envio_tentativas < max_envios),
                and_(Convite.status == CONVITE_ENVIADO, Convite.expira_em > datetime.now(UTC)),
            ),
        )
        .first()
        is not None
    )


def auto_cadastro(data: dict[str, Any]) -> Aluno:
    """
    Student signs up on their own.
    - If minor (age < 18), requires email_responsavel; sends guardian consent email.
    - The prefeitura is inferred from the chosen Instituição.

    Returns: Aluno object
    Raises: NotFoundError, ValidationError, AppError
    """
    inst_id = data.get("instituicao_id")
    instituicao = db.session.get(Instituicao, inst_id)
    if not instituicao:
        raise NotFoundError("Instituição não encontrada")

    prefeitura_id = instituicao.prefeitura_id
    if not prefeitura_id:
        raise NotFoundError("Prefeitura não encontrada")

    email = validate_email(data.get("email", ""))
    cpf_clean = validate_cpf(data.get("cpf", ""))

    if db.session.query(User).filter(User.email == email).first():
        raise ConflictError("Este e-mail já está cadastrado.", field="email")
    if _tem_convite_aberto(email):
        # Invited students finish through the invite: no standalone account and no invite stuck later.
        raise ConflictError(
            "Você tem um convite. Use o código que chegou no seu e-mail.", field="convite"
        )
    if db.session.query(User).filter(User.cpf == cpf_clean).first():
        raise ConflictError("Este CPF já está cadastrado.", field="cpf")

    with transactional(db.session):
        dados_endereco = data.get("endereco_casa")
        if not dados_endereco:
            raise ValidationError(
                "Endereço de casa é obrigatório", details={"field": "endereco_casa"}
            )

        password = validate_password(data.get("password", ""))

        ponto_casa = Ponto(
            prefeitura_id=prefeitura_id,
            latitude=dados_endereco.get("latitude"),
            longitude=dados_endereco.get("longitude"),
            apelido=f"Casa: {data.get('nome')}",
        )
        db.session.add(ponto_casa)
        db.session.flush()

        novo_end = Endereco(
            logradouro=dados_endereco.get("logradouro"),
            numero=dados_endereco.get("numero"),
            bairro=dados_endereco.get("bairro"),
            cidade=dados_endereco.get("cidade"),
            cep=dados_endereco.get("cep"),
            ponto_id=ponto_casa.id,
        )
        db.session.add(novo_end)

        novo_aluno = Aluno(
            prefeitura_id=prefeitura_id,
            nome=data.get("nome"),
            email=data.get("email"),
            senha_hash=hash_password(password),
            cpf=data.get("cpf"),
            telefone=data.get("telefone"),
            role=UserRole.ALUNO,
            status=UserStatus.PENDING_SIGNUP,
            matricula=data.get("matricula"),
            instituicao_id=instituicao.id,
            ponto_casa_id=ponto_casa.id,
            nome_responsavel=data.get("nome_responsavel"),
            cpf_responsavel=data.get("cpf_responsavel"),
            data_nascimento=data.get("data_nascimento"),
        )

        db.session.add(novo_aluno)
        db.session.flush()

        if novo_aluno.is_minor:
            preparar_consentimento_responsavel(novo_aluno, data.get("email_responsavel"))

    if novo_aluno.is_minor:
        enviar_email_consentimento_responsavel(novo_aluno)

    return novo_aluno


_CAMPOS_PERFIL = ("nome", "telefone", "matricula", "nome_responsavel", "cpf_responsavel")


def _campos_de_endereco(dados_endereco: dict[str, Any]) -> dict[str, Any]:
    """Maps the address payload to the `Endereco` columns.

    It used to be written twice inside `update_me`, once for the update path
    and once for the create path, with the same five fields.
    """
    return {
        "logradouro": dados_endereco.get("logradouro"),
        "numero": dados_endereco.get("numero"),
        "bairro": dados_endereco.get("bairro"),
        "cidade": dados_endereco.get("cidade"),
        "cep": dados_endereco.get("cep"),
    }


def gravar_endereco_de_moradia(aluno: Aluno, dados: dict[str, Any]) -> None:
    """Saves where the student lives, without coordinates and without creating a home point.

    shortcut: no geocoding, so invited students have no ponto_casa_id.
    When geocoding exists, create the Ponto here and fill aluno.ponto_casa_id.
    """
    campos = _campos_de_endereco(dados)
    campos["estado"] = dados["estado"].upper()
    campos["complemento"] = dados.get("complemento")
    db.session.add(Endereco(aluno_id=aluno.id, **campos))


def _atualizar_endereco_moradia(aluno: Aluno, dados: dict[str, Any]) -> None:
    """Updates the student's home address (Endereco.aluno_id), creating it if missing."""
    existente = Endereco.query.filter_by(aluno_id=aluno.id).first()
    if existente is None:
        gravar_endereco_de_moradia(aluno, dados)
        return

    campos = _campos_de_endereco(dados)
    campos["estado"] = dados["estado"].upper()
    campos["complemento"] = dados.get("complemento")
    for coluna, valor in campos.items():
        setattr(existente, coluna, valor)


def _atualizar_endereco_casa(aluno: Aluno, data: dict[str, Any]) -> None:
    """Updates the student's home point, creating it if missing."""
    dados_endereco = data["endereco_casa"]

    if not aluno.ponto_casa:
        novo_ponto = Ponto(
            prefeitura_id=aluno.prefeitura_id,
            latitude=dados_endereco.get("latitude"),
            longitude=dados_endereco.get("longitude"),
            apelido=f"Casa: {data.get('nome', aluno.nome)}",
        )
        db.session.add(novo_ponto)
        db.session.flush()
        db.session.add(Endereco(ponto_id=novo_ponto.id, **_campos_de_endereco(dados_endereco)))
        aluno.ponto_casa_id = novo_ponto.id
        return

    ponto_casa = cast(Ponto, aluno.ponto_casa)
    ponto_casa.latitude = dados_endereco.get("latitude")
    ponto_casa.longitude = dados_endereco.get("longitude")
    if "nome" in data:
        ponto_casa.apelido = f"Casa: {data['nome']}"

    endereco_bd = Endereco.query.filter_by(ponto_id=aluno.ponto_casa_id).first()
    if not endereco_bd:
        db.session.add(
            Endereco(ponto_id=aluno.ponto_casa_id, **_campos_de_endereco(dados_endereco))
        )
        return

    for coluna, valor in _campos_de_endereco(dados_endereco).items():
        setattr(endereco_bd, coluna, valor)


def _finalizar_cadastro_se_completo(aluno: Aluno, data: dict[str, Any], user_id: str) -> None:
    """Promotes the student to ACTIVE when sign-up has everything the app needs.

    Only for adults in PENDING_SIGNUP: a minor depends on the guardian's consent,
    handled in `record_guardian_consent`.
    """
    if aluno.status != UserStatus.PENDING_SIGNUP or aluno.is_minor:
        return

    faltando = []
    if not aluno.instituicao_id and not data.get("instituicao_id"):
        faltando.append("instituicao_id")

    dados_endereco = data.get("endereco_casa")
    if (
        not dados_endereco
        or dados_endereco.get("latitude") is None
        or dados_endereco.get("longitude") is None
    ):
        faltando.append("endereco_casa.latitude/longitude")

    if faltando:
        raise ValidationError(
            "Cadastro precisa ser finalizado antes de usar o app",
            details={"missing": faltando},
        )

    aluno.status = UserStatus.ACTIVE
    aluno.signup_completed_at = db.func.now()
    audit_logger.log_user_action(
        action="complete_signup",
        user_id=user_id,
        resource_type="aluno",
        resource_id=user_id,
    )


def get_me(user_id: str) -> Aluno:
    """The student's own profile.

    Raises: NotFoundError
    """
    aluno = db.session.get(Aluno, user_id)
    if not aluno:
        raise NotFoundError("Aluno não encontrado")
    return aluno


def _trocar_instituicao(aluno: Aluno, instituicao_id: Any) -> None:
    """Only an institution already registered in the student's prefeitura (which doesn't change)."""
    instituicao = db.session.get(Instituicao, instituicao_id)
    if instituicao is None or instituicao.prefeitura_id != aluno.prefeitura_id:
        raise ValidationError("Instituição não encontrada.", details={"field": "instituicao_id"})
    aluno.instituicao_id = instituicao.id


def _definir_instituicoes(aluno: Aluno, instituicao_ids: list[Any]) -> None:
    """The first in the list becomes the main one; the others are extras."""
    escolhidas: list[Instituicao] = []
    vistos: set[Any] = set()
    for inst_id in instituicao_ids:
        if inst_id in vistos:
            continue
        vistos.add(inst_id)
        instituicao = db.session.get(Instituicao, inst_id)
        if instituicao is None or instituicao.prefeitura_id != aluno.prefeitura_id:
            raise ValidationError(
                "Instituição não encontrada.", details={"field": "instituicao_ids"}
            )
        escolhidas.append(instituicao)
    aluno.instituicao_id = escolhidas[0].id
    aluno.instituicoes_extras = escolhidas[1:]  # type: ignore[assignment, unused-ignore]


def update_me(user_id: str, data: dict[str, Any]) -> Aluno:
    """
    Updates the student's profile.

    Returns: Aluno object
    Raises: NotFoundError, ValidationError, AppError
    """
    aluno = db.session.get(Aluno, user_id)
    if not aluno:
        raise NotFoundError("Aluno não encontrado")

    with transactional(db.session):
        for field in _CAMPOS_PERFIL:
            if field in data:
                setattr(aluno, field, data[field])

        if data.get("instituicao_ids"):
            _definir_instituicoes(aluno, data["instituicao_ids"])
        elif data.get("instituicao_id"):
            _trocar_instituicao(aluno, data["instituicao_id"])

        # The schema gives None when the field isn't in the payload: nothing to change.
        if data.get("endereco_casa"):
            _atualizar_endereco_casa(aluno, data)

        if data.get("endereco"):
            _atualizar_endereco_moradia(aluno, data["endereco"])

        _finalizar_cadastro_se_completo(aluno, data, user_id)

    return aluno


def delete_me(user_id: str) -> None:
    """
    Student deletes their own account.

    Raises: NotFoundError, AppError
    """
    aluno = db.session.get(Aluno, user_id)
    if not aluno:
        raise NotFoundError("Aluno não encontrado")

    ponto_casa = cast(Ponto | None, aluno.ponto_casa)
    ponto_casa_id = ponto_casa.id if ponto_casa else None

    try:
        # Delete the student before the point: `aluno.ponto_casa_id` is an FK without ON DELETE.
        db.session.delete(aluno)
        db.session.flush()

        if ponto_casa is not None:
            try:
                # A point reused as a stop (FK RESTRICT) stays; the account is deleted anyway.
                with db.session.begin_nested():
                    db.session.delete(ponto_casa)
            except IntegrityError:
                logger.warning(
                    "Ponto de casa %s mantido: ainda referenciado por outra entidade",
                    ponto_casa_id,
                )

        db.session.commit()

    except AppError:
        db.session.rollback()
        raise
    except Exception:
        db.session.rollback()
        logger.exception("Error deleting student account %s", user_id)
        raise AppError("Erro ao excluir conta", 500) from None


def _aluno_da_prefeitura(gestor: User, aluno_id: str) -> Aluno:
    aluno = db.session.get(Aluno, aluno_id)
    if not aluno:
        raise NotFoundError("Aluno não encontrado")
    if str(aluno.prefeitura_id) != str(gestor.prefeitura_id):
        raise ForbiddenError("Aluno não pertence à sua prefeitura")
    return aluno


def get_aluno_by_id(gestor_id: str, aluno_id: str) -> Aluno:
    """
    Gestor retrieves full details for a single aluno.

    Raises: ForbiddenError, NotFoundError
    """
    gestor = get_gestor_or_403(gestor_id, "Apenas gestores podem consultar alunos")
    return _aluno_da_prefeitura(gestor, aluno_id)


def list_alunos_gestor(gestor_id: str, status: str | None = None) -> list[Aluno]:
    """
    Lists the prefeitura's students (gestores only).
    Optionally filter by status (e.g. 'PENDING_APPROVAL').

    Returns: List of Aluno objects
    Raises: ForbiddenError, ValidationError
    """
    gestor = get_gestor_or_403(gestor_id, "Apenas gestores podem listar alunos")
    q = db.session.query(Aluno).filter_by(prefeitura_id=gestor.prefeitura_id)
    if status:
        try:
            status_enum = UserStatus[status]
        except KeyError:
            raise ValidationError(
                f"Status inválido. Valores válidos: {[s.value for s in UserStatus]}"
            ) from None
        q = q.filter(Aluno.status == status_enum)
    return q.all()


def aprovar_aluno(gestor_id: str, aluno_id: str) -> Aluno:
    """
    Gestor approves a student in PENDING_APPROVAL, activating their account.

    Returns: Aluno object
    Raises: ForbiddenError, NotFoundError, ValidationError
    """
    gestor = get_gestor_or_403(gestor_id, "Apenas gestores podem aprovar alunos")
    aluno = _aluno_da_prefeitura(gestor, aluno_id)
    if aluno.status != UserStatus.PENDING_APPROVAL:
        raise ValidationError("Aluno não está aguardando aprovação")

    with transactional(db.session):
        aluno.status = UserStatus.ACTIVE
        aluno.signup_completed_at = db.func.now()
        db.session.flush()

        NotificacaoService._criar_notificacao_interna(
            usuario_id=str(aluno.id),
            titulo="Cadastro Aprovado!",
            mensagem=(
                "Seu cadastro foi aprovado pelo gestor. "
                "Você já pode confirmar presença nas viagens."
            ),
        )

        db.session.commit()
        audit_logger.log_user_action(
            action="aprovar_aluno",
            user_id=gestor_id,
            resource_type="aluno",
            resource_id=aluno_id,
        )
    return aluno
