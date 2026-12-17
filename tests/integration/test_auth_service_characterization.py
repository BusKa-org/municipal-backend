"""Characterization tests for ``app/services/auth_service.py``.

Purpose: pin the CURRENT observable behaviour of every public function in the
module so the upcoming refactor can be proven behaviour-preserving. These are
deliberately NOT "should" tests: where the behaviour pinned here is a known
bug, the test name and comment say so. If one of these tests changes in
the SAME PR that changes the behaviour of
`auth_service.py`, the change was not a refactor.
"""

import re
from datetime import UTC, datetime, timedelta

import pytest
from buska_core.exceptions import ForbiddenError, UnauthorizedError, ValidationError

from app.models.enum import UserStatus
from app.models.password_reset import PasswordResetToken
from app.models.user import User
from app.services import auth_service
from app.services.auth_service import login_user, request_password_reset, reset_password

pytestmark = pytest.mark.integration

SENHA = "StrongPass123!"


# ─── helpers ────────────────────────────────────────────────────────────────


@pytest.fixture()
def emails_enviados(monkeypatch):
    """Captures `send_email` calls without leaving the machine."""
    capturados = []
    monkeypatch.setattr(
        auth_service,
        "send_email",
        lambda **kwargs: capturados.append(kwargs),
    )
    return capturados


def _token_de_reset(_db, user_id, horas=1):
    """Stores the hash, as buska-core does, and returns the token that would go in the link."""
    token = f"tok-{user_id}-{horas}"
    registro = PasswordResetToken(
        user_id=user_id,
        token_hash=PasswordResetToken.hash_token(token),
        expires_at=datetime.now(UTC) + timedelta(hours=horas),
    )
    _db.session.add(registro)
    _db.session.commit()
    return token


def _token_do_link(corpo):
    """The database only has the hash: the token comes from the e-mail link and must match it."""
    token = re.search(r"/redefinir-senha/([\w-]+)", corpo).group(1)
    assert PasswordResetToken.query.one().token_hash == PasswordResetToken.hash_token(token)
    return token


# ─── login_user: rejected credentials ────────────────────────────────────────


def test_login_sem_email_401(_db):
    with pytest.raises(UnauthorizedError) as exc:
        login_user({"password": SENHA})

    assert str(exc.value) == "Credenciais inválidas"
    assert exc.value.status_code == 401


def test_login_sem_senha_401(_db, aluno):
    with pytest.raises(UnauthorizedError) as exc:
        login_user({"email": aluno.user.email})

    assert str(exc.value) == "Credenciais inválidas"


def test_login_payload_vazio_401(_db):
    with pytest.raises(UnauthorizedError):
        login_user({})


def test_login_email_com_formato_invalido_401(_db):
    # An invalid format gets the same message as a wrong credential, without revealing
    # that the format was the problem.
    with pytest.raises(UnauthorizedError) as exc:
        login_user({"email": "isso-nao-e-email", "password": SENHA})

    assert str(exc.value) == "Credenciais inválidas"


def test_login_usuario_inexistente_401(_db):
    with pytest.raises(UnauthorizedError) as exc:
        login_user({"email": "ninguem@exemplo.com", "password": SENHA})

    assert str(exc.value) == "Credenciais inválidas"


def test_login_senha_errada_401(_db, aluno):
    with pytest.raises(UnauthorizedError) as exc:
        login_user({"email": aluno.user.email, "password": "SenhaErrada123!"})

    assert str(exc.value) == "Credenciais inválidas"


def test_login_usuario_inexistente_e_senha_errada_dao_a_mesma_resposta(_db, aluno):
    # Account enumeration stays closed: both paths answer the same.
    with pytest.raises(UnauthorizedError) as inexistente:
        login_user({"email": "ninguem@exemplo.com", "password": SENHA})
    with pytest.raises(UnauthorizedError) as senha_errada:
        login_user({"email": aluno.user.email, "password": "SenhaErrada123!"})

    assert str(inexistente.value) == str(senha_errada.value)
    assert inexistente.value.status_code == senha_errada.value.status_code


# ─── login_user: happy path ──────────────────────────────────────────────────


def test_login_devolve_token_e_dados_do_usuario(_db, aluno):
    resultado = login_user({"email": aluno.user.email, "password": SENHA})

    assert resultado["message"] == "Login successful"
    assert resultado["token"]
    assert resultado["user"] == {
        "id": str(aluno.user.id),
        "nome": aluno.user.nome,
        "email": aluno.user.email,
        "role": str(aluno.user.role),
    }


def test_login_nao_devolve_o_hash_da_senha(_db, aluno):
    resultado = login_user({"email": aluno.user.email, "password": SENHA})

    assert "senha_hash" not in resultado["user"]
    assert aluno.user.senha_hash not in str(resultado)


def test_login_aceita_email_com_espacos_em_volta(_db, gestor):
    resultado = login_user({"email": f"  {gestor.user.email}  ", "password": SENHA})

    assert resultado["user"]["id"] == str(gestor.user.id)


def test_login_funciona_para_gestor_e_motorista(_db, gestor, motorista):
    assert login_user({"email": gestor.user.email, "password": SENHA})["token"]
    assert login_user({"email": motorista.user.email, "password": SENHA})["token"]


# ─── login_user: blocked accounts ────────────────────────────────────────────


def test_login_conta_desativada_403(_db, aluno):
    aluno.user.status = UserStatus.DISABLED
    _db.session.commit()

    with pytest.raises(ForbiddenError) as exc:
        login_user({"email": aluno.user.email, "password": SENHA})

    assert str(exc.value) == ("Sua conta está desativada. Entre em contato com o gestor municipal.")
    assert exc.value.status_code == 403


def test_login_desativado_e_checado_depois_da_senha(_db, aluno):
    # A disabled account with a wrong password still returns 401, not 403: the block
    # doesn't become an account-existence oracle.
    aluno.user.status = UserStatus.DISABLED
    _db.session.commit()

    with pytest.raises(UnauthorizedError):
        login_user({"email": aluno.user.email, "password": "SenhaErrada123!"})


def test_login_menor_sem_consentimento_do_responsavel_403(_db, aluno):
    aluno.user.status = UserStatus.PENDING_SIGNUP
    aluno.user.email_responsavel = "responsavel@exemplo.com"
    aluno.user.guardian_consented_at = None
    _db.session.commit()

    with pytest.raises(ForbiddenError) as exc:
        login_user({"email": aluno.user.email, "password": SENHA})

    assert "aguarda a confirmação do responsável legal" in str(exc.value)
    assert "responsavel@exemplo.com" in str(exc.value)


def test_login_menor_com_consentimento_registrado_entra(_db, aluno):
    aluno.user.status = UserStatus.PENDING_SIGNUP
    aluno.user.email_responsavel = "responsavel@exemplo.com"
    aluno.user.guardian_consented_at = datetime.now(UTC)
    _db.session.commit()

    assert login_user({"email": aluno.user.email, "password": SENHA})["token"]


def test_login_pendente_sem_email_de_responsavel_entra(_db, aluno):
    # An adult in PENDING_SIGNUP has no `email_responsavel`, so the consent block
    # doesn't apply and login goes through.
    aluno.user.status = UserStatus.PENDING_SIGNUP
    aluno.user.email_responsavel = None
    _db.session.commit()

    assert login_user({"email": aluno.user.email, "password": SENHA})["token"]


def test_login_gestor_pendente_nao_e_barrado_pelo_guarda_do_aluno(_db, gestor):
    # The consent guard only looks at ALUNO.
    gestor.user.status = UserStatus.PENDING_SIGNUP
    _db.session.commit()

    assert login_user({"email": gestor.user.email, "password": SENHA})["token"]


# ─── request_password_reset ─────────────────────────────────────────────────


def test_reset_request_email_invalido_400(_db, emails_enviados):
    with pytest.raises(ValidationError) as exc:
        request_password_reset("nao-e-email", "https://app.buska")

    assert str(exc.value) == "Formato de email inválido"
    assert emails_enviados == []


def test_reset_request_email_desconhecido_nao_levanta_e_nao_envia(_db, emails_enviados):
    # Doesn't reveal whether the e-mail exists: returns without error and sends nothing.
    assert request_password_reset("ninguem@exemplo.com", "https://app.buska") is None
    assert emails_enviados == []
    assert PasswordResetToken.query.count() == 0


def test_reset_request_cria_token_e_envia_email(_db, aluno, emails_enviados):
    request_password_reset(aluno.user.email, "https://app.buska")

    registro = PasswordResetToken.query.one()
    assert registro.user_id == aluno.user.id
    assert len(emails_enviados) == 1
    assert emails_enviados[0]["to"] == aluno.user.email
    assert emails_enviados[0]["subject"] == "Recuperação de senha - BusKá"


def test_reset_request_token_expira_em_uma_hora(_db, aluno, emails_enviados):
    antes = datetime.now(UTC)

    request_password_reset(aluno.user.email, "https://app.buska")

    registro = PasswordResetToken.query.one()
    delta = registro.expires_at - antes
    # `antes` is taken before the call, so the margin covers the run time.
    assert timedelta(minutes=55) < delta < timedelta(hours=1, minutes=5)


def test_reset_request_monta_o_link_com_o_token(_db, aluno, emails_enviados):
    request_password_reset(aluno.user.email, "https://app.buska/")

    token = _token_do_link(emails_enviados[0]["body_plain"])
    esperado = f"https://app.buska/redefinir-senha/{token}"
    assert esperado in emails_enviados[0]["body_plain"]
    assert esperado in emails_enviados[0]["body_html"]


def test_reset_request_remove_a_barra_final_da_base_url(_db, aluno, emails_enviados):
    request_password_reset(aluno.user.email, "https://app.buska///")

    assert "https://app.buska/redefinir-senha/" in emails_enviados[0]["body_plain"]
    assert "buska///redefinir" not in emails_enviados[0]["body_plain"]


def test_reset_request_escapa_o_nome_no_html(_db, aluno, emails_enviados):
    aluno.user.nome = "<b>Ana</b>"
    _db.session.commit()

    request_password_reset(aluno.user.email, "https://app.buska")

    assert "&lt;b&gt;Ana&lt;/b&gt;" in emails_enviados[0]["body_html"]
    assert "<b>Ana</b>" not in emails_enviados[0]["body_html"]


def test_reset_request_novo_pedido_invalida_o_link_anterior(_db, aluno, emails_enviados):
    """Fixed with buska-core: an old leaked link no longer changes the password."""
    request_password_reset(aluno.user.email, "https://app.buska")
    antigo = PasswordResetToken.query.one()
    antigo.expires_at -= timedelta(minutes=2)  # request from two minutes ago
    _db.session.commit()
    antigo_id = antigo.id

    request_password_reset(aluno.user.email, "https://app.buska")

    assert PasswordResetToken.query.count() == 1
    assert len(emails_enviados) == 2
    assert PasswordResetToken.query.one().id != antigo_id


def test_reset_request_repetido_em_menos_de_um_minuto_e_ignorado(_db, aluno, emails_enviados):
    """Without this, anyone who knows the e-mail kills the victim's link on every request."""
    request_password_reset(aluno.user.email, "https://app.buska")
    primeiro = PasswordResetToken.query.one().id

    request_password_reset(aluno.user.email, "https://app.buska")

    assert PasswordResetToken.query.one().id == primeiro
    assert len(emails_enviados) == 1


# ─── reset_password ─────────────────────────────────────────────────────────


def test_reset_token_inexistente_400(_db):
    with pytest.raises(ValidationError) as exc:
        reset_password("token-que-nao-existe", "NovaSenha123!")

    assert str(exc.value) == "Link inválido ou expirado"


def test_reset_token_expirado_400_e_apaga_o_registro(_db, aluno):
    token = _token_de_reset(_db, aluno.user.id, horas=-1)

    with pytest.raises(ValidationError) as exc:
        reset_password(token, "NovaSenha123!")

    assert str(exc.value) == "Link expirado. Solicite uma nova recuperação de senha."
    assert PasswordResetToken.query.count() == 0


def test_reset_troca_a_senha_e_consome_o_token(_db, aluno):
    token = _token_de_reset(_db, aluno.user.id)
    hash_antigo = aluno.user.senha_hash

    reset_password(token, "NovaSenha123!")

    _db.session.expire_all()
    assert _db.session.get(User, aluno.user.id).senha_hash != hash_antigo
    assert PasswordResetToken.query.count() == 0


def test_reset_permite_login_com_a_senha_nova(_db, aluno):
    token = _token_de_reset(_db, aluno.user.id)
    email = aluno.user.email

    reset_password(token, "NovaSenha123!")

    assert login_user({"email": email, "password": "NovaSenha123!"})["token"]
    with pytest.raises(UnauthorizedError):
        login_user({"email": email, "password": SENHA})


def test_reset_token_e_de_uso_unico(_db, aluno):
    token = _token_de_reset(_db, aluno.user.id)

    reset_password(token, "NovaSenha123!")

    with pytest.raises(ValidationError) as exc:
        reset_password(token, "OutraSenha123!")

    assert str(exc.value) == "Link inválido ou expirado"


def test_reset_senha_fraca_400_e_mantem_o_token(_db, aluno):
    token = _token_de_reset(_db, aluno.user.id)

    with pytest.raises(ValidationError):
        reset_password(token, "123")

    # Validation comes after the expiry check and before the delete, so the token
    # survives and the user can retry with a valid password.
    assert PasswordResetToken.query.count() == 1


def test_reset_com_usuario_ja_removido_400_e_apaga_o_registro(_db, aluno):
    token = _token_de_reset(_db, aluno.user.id)
    _db.session.delete(aluno.user)
    _db.session.commit()

    # The token goes too via the user's ON DELETE CASCADE, so the observable path is
    # the same as a missing token. That's why buska-core's `reset_password` missing-user
    # branch can't be reached here.
    with pytest.raises(ValidationError) as exc:
        reset_password(token, "NovaSenha123!")

    assert str(exc.value) == "Link inválido ou expirado"
    assert PasswordResetToken.query.count() == 0


# ─── recovery link uses the public URL ───────────────────────────────────────


def test_forgot_password_monta_link_com_frontend_url_e_nao_com_url_root(
    _db, app, client, aluno, emails_enviados, monkeypatch
):
    monkeypatch.setitem(app.config, "FRONTEND_URL", "https://buska.exemplo.test")
    resposta = client.post("/v1/auth/forgot-password", json={"email": aluno.user.email})

    assert resposta.status_code == 200
    token = _token_do_link(emails_enviados[0]["body_plain"])
    esperado = f"https://buska.exemplo.test/redefinir-senha/{token}"
    assert esperado in emails_enviados[0]["body_plain"]
    assert f'href="{esperado}"' in emails_enviados[0]["body_html"]
