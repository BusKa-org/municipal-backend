"""Login, password recovery and change. The mechanics come from buska_core.auth; this module
holds the municipal rules (disabled account, guardian consent) and the BusKá e-mails."""

import logging
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from buska_core.auth import (
    DEFAULT_COMMON_PASSWORDS,
    AuthSettings,
    change_password,
    login,
    request_password_reset as _pedir_link,
    reset_password as _redefinir,
)
from buska_core.exceptions import ForbiddenError, UnauthorizedError
from buska_core.notifications import send_email
from buska_core.transaction import transactional
from flask import current_app
from flask_jwt_extended import create_access_token

from app.extensions import audit_logger
from app.models.base import db
from app.models.enum import UserStatus
from app.models.login_tentativa import LoginTentativa
from app.models.password_reset import PasswordResetToken
from app.models.user import Aluno, User
from app.services.notificacao_service import NotificacaoService
from app.utils.email_template import LOGO_INLINE, montar_email_html

logger = logging.getLogger(__name__)

# Product and region terms buska-core doesn't know.
AUTH_SETTINGS = AuthSettings(
    common_passwords=DEFAULT_COMMON_PASSWORDS
    | {
        "buska123", "buska1234", "ufcg1234", "ufcg2024", "ufcg2025", "ufcg2026",
        "campinagrande", "paraiba123", "onibus123", "estudante", "estudante123",
    }  # fmt: skip
)

MSG_CONTA_DESATIVADA = "Sua conta está desativada. Entre em contato com o gestor municipal."


def _user_por_email(email: str) -> User | None:
    return User.query.filter_by(email=email).first()


def _claims(user: User) -> dict[str, Any]:
    return {"role": str(user.role)}


def _exigir_conta_ativa(user: User) -> None:
    if user.status == UserStatus.DISABLED:
        raise ForbiddenError(MSG_CONTA_DESATIVADA)


def _exigir_consentimento_do_responsavel(user: User) -> None:
    """A minor student can only log in after the legal guardian confirms by e-mail."""
    if (
        isinstance(user, Aluno)
        and user.status == UserStatus.PENDING_SIGNUP
        and user.email_responsavel
        and not user.guardian_consented_at
    ):
        raise ForbiddenError(
            f"Seu cadastro aguarda a confirmação do responsável legal. "
            f"Um e-mail foi enviado para {user.email_responsavel}."
        )


def login_user(data: dict[str, Any]) -> dict[str, Any]:
    """Checks e-mail and password and returns the token. Any credential failure gets the same 401."""
    resultado = login(
        db.session,
        email=data.get("email"),
        password=data.get("password"),
        user_loader=_user_por_email,
        attempt_model=LoginTentativa,
        claims=_claims,
        pre_login_checks=(_exigir_conta_ativa, _exigir_consentimento_do_responsavel),
        audit_logger=audit_logger.logger,
        settings=AUTH_SETTINGS,
    )
    user = resultado.user
    return {
        "message": "Login successful",
        "token": resultado.token,
        "user": {
            "id": str(user.id),
            "nome": user.nome,
            "email": user.email,
            "role": str(user.role),
        },
    }


# Each request deletes the previous link: with no interval, anyone who knows the e-mail
# could keep killing the victim's link.
INTERVALO_ENTRE_LINKS = timedelta(minutes=1)


def _user_sem_link_recente(email: str) -> User | None:
    """Silently ignores the request if a link went out for this account less than a minute ago."""
    user = _user_por_email(email)
    if user is None:
        return None
    emitido_depois = datetime.now(UTC) + AUTH_SETTINGS.reset_token_ttl - INTERVALO_ENTRE_LINKS
    recente = (
        db.session.query(PasswordResetToken.id)
        .filter(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.expires_at > emitido_depois,
        )
        .first()
    )
    return None if recente else user


def request_password_reset(email_raw: str, base_url: str) -> None:
    """Sends the recovery link if the e-mail exists. Says nothing for an unknown e-mail."""
    _pedir_link(
        db.session,
        email=email_raw.strip(),
        base_url=base_url,
        user_loader=_user_sem_link_recente,
        token_model=PasswordResetToken,
        send_email=_enviar_link_de_recuperacao,
        settings=AUTH_SETTINGS,
    )


def _enviar_link_de_recuperacao(user: User, link: str, expires_at: datetime) -> None:
    send_email(
        to=user.email,
        subject="Recuperação de senha - BusKá",
        body_plain=(
            f"Olá, {user.nome}.\n\n"
            "Você solicitou a recuperação de senha no BusKá.\n\n"
            f"Acesse o link abaixo para redefinir sua senha (válido por 1 hora):\n{link}\n\n"
            "Se não foi você, ignore este e-mail.\n\n"
            "Equipe BusKá"
        ),
        body_html=montar_email_html(
            titulo="Recuperação de senha",
            preheader="Use o link para redefinir sua senha do BusKá. Ele vale por 1 hora.",
            saudacao=f"Olá, {user.nome}.",
            paragrafos=["Você solicitou a recuperação de senha no BusKá."],
            botao_texto="Redefinir senha",
            botao_url=link,
            validade="O link é válido por 1 hora. Se não foi você, ignore este e-mail.",
        ),
        inline_images=LOGO_INLINE,
    )


def reset_password(token: str, new_password: str) -> None:
    """Resets the password with the e-mail token. The token works once; clears the login lockout."""
    _redefinir(
        db.session,
        token=token,
        new_password=new_password,
        user_model=User,
        token_model=PasswordResetToken,
        attempt_model=LoginTentativa,
        settings=AUTH_SETTINGS,
    )


def alterar_senha(
    user_id: str, senha_atual: str, nova_senha: str, confirmacao: str
) -> dict[str, Any]:
    """Changes the password of a logged-in user.

    Asks for the current password, locks after 5 errors in a row, applies the new-password rules,
    logs out the other sessions, deletes pending recovery links and warns the owner by notification
    and e-mail. Returns a new token so the device that changed the password stays logged in.
    """
    user = db.session.get(User, user_id)
    if not user:
        raise UnauthorizedError("Não autenticado")
    _exigir_conta_ativa(user)

    change_password(
        db.session,
        user=user,
        current_password=senha_atual,
        new_password=nova_senha,
        confirmation=confirmacao,
        token_model=PasswordResetToken,
        on_changed=_avisar_troca_de_senha,
        audit_logger=audit_logger.logger,
        settings=AUTH_SETTINGS,
    )
    token = create_access_token(identity=str(user.id), additional_claims=_claims(user))
    return {"message": "Senha alterada com sucesso.", "token": token}


def _avisar_troca_de_senha(user: User, quando: datetime) -> None:
    """The owner must know about a password change right away. A failure here doesn't undo it."""
    try:
        with transactional(db.session):
            NotificacaoService._criar_notificacao_interna(
                usuario_id=str(user.id),
                titulo="Senha alterada",
                mensagem="A senha da sua conta foi alterada. Se não foi você, recupere sua conta agora.",
            )
    except Exception:
        # Even without the notification, the security e-mail must still go out.
        logger.exception("Não foi possível criar a notificação de senha alterada para %s", user.id)
    _avisar_troca_de_senha_por_email(user, quando)


def _avisar_troca_de_senha_por_email(user: User, quando: datetime) -> None:
    hora = quando.astimezone(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m/%Y às %H:%M")
    try:
        send_email(
            to=user.email,
            subject="Sua senha do BusKá foi alterada",
            body_plain=(
                f"Olá, {user.nome}.\n\n"
                f"A senha da sua conta no BusKá foi alterada em {hora}.\n\n"
                'Se foi você, não precisa fazer nada. Se não foi, use "Esqueci a senha" na tela de '
                "entrada para criar uma nova e avise o gestor municipal.\n\n"
                "Equipe BusKá"
            ),
            body_html=montar_email_html(
                titulo="Sua senha foi alterada",
                preheader="A senha da sua conta do BusKá mudou.",
                saudacao=f"Olá, {user.nome}.",
                paragrafos=[
                    f"A senha da sua conta no BusKá foi alterada em {hora}.",
                    "Se foi você, não precisa fazer nada. Se não foi, use "
                    '"Esqueci a senha" na tela de entrada para criar uma nova e avise o gestor municipal.',
                ],
                botao_texto="Abrir o BusKá",
                botao_url=(
                    current_app.config.get("FRONTEND_URL") or "https://buska.lsd.ufcg.edu.br"
                ),
            ),
            inline_images=LOGO_INLINE,
        )
    except Exception:
        logger.exception("Não foi possível enviar o e-mail de senha alterada para %s", user.id)
