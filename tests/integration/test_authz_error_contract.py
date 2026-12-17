"""Pins the authorization error contract: status, code and message.

Why this file exists
--------------------
Permission checks are spread across the services and each writes its own message by
hand. The same "not allowed" comes out as "Acesso negado", "Acesso negado a este
recurso" or "Permissão negada" depending on the file.

Centralizing authorization in ``app/core/authz.py`` will rewrite these messages. This
is a characterization test: it captures what the HTTP client gets TODAY, so the diff
of that change shows exactly which responses changed, instead of it reaching the app
silently.

When that centralization (or any authorization change) breaks this
-------------------------------------------------------------------
A failure does NOT mean "the code is wrong". It means "the visible contract changed,
confirm it was intended". If it was, update the table in the same commit, so the
history records the API contract break.
"""

from __future__ import annotations

import pytest
from flask_jwt_extended import create_access_token

# A syntactically valid UUID that never exists in the database: exercises the
# "well-formed token, user gone" path (deleted user / recreated database).
GHOST_USER_ID = "02d895f4-35f2-49d4-818f-63fc75e8c48b"


@pytest.fixture()
def ghost_headers(app):
    with app.app_context():
        token = create_access_token(identity=GHOST_USER_ID)
    return {"Authorization": f"Bearer {token}"}


# (case, actor, method, path, status, code, message)
#
# `path` accepts the {rota_id}, {ponto_id} and {onibus_id} placeholders.
AUTHZ_CONTRACT = [
    # --- Role gate: "only gestor does this" ---------------------------------
    # All go through user_service._get_gestor_or_403, each with its own string. This is
    # the set a future centralization will likely unify.
    (
        "listar usuários exige gestor",
        "aluno",
        "get",
        "/v1/users",
        403,
        "FORBIDDEN",
        "Apenas gestores podem listar usuários",
    ),
    (
        "listar alunos exige gestor (aluno)",
        "aluno",
        "get",
        "/v1/alunos/",
        403,
        "FORBIDDEN",
        "Apenas gestores podem listar alunos",
    ),
    (
        "listar alunos exige gestor (motorista)",
        "motorista",
        "get",
        "/v1/alunos/",
        403,
        "FORBIDDEN",
        "Apenas gestores podem listar alunos",
    ),
    (
        "histórico de viagens exige gestor",
        "aluno",
        "get",
        "/v1/viagens/",
        403,
        "FORBIDDEN",
        "Apenas gestores podem acessar o histórico completo",
    ),
    (
        "relatório operacional exige gestor",
        "aluno",
        "get",
        "/v1/dashboard/relatorios/periodo?data_inicio=2026-01-01&data_fim=2026-02-01",
        403,
        "FORBIDDEN",
        "Apenas gestores podem visualizar relatórios operacionais",
    ),
    # --- Hand-written role gate ("Permissão negada") ------------------------
    # Same intent as the block above, but without _get_gestor_or_403, so the message is
    # generic and doesn't say what was missing.
    (
        "criar ponto exige gestor",
        "aluno",
        "post",
        "/v1/pontos/",
        403,
        "FORBIDDEN",
        "Permissão negada",
    ),
    (
        "criar rota exige gestor",
        "aluno",
        "post",
        "/v1/rotas/",
        403,
        "FORBIDDEN",
        "Permissão negada",
    ),
    # --- Isolation between prefeituras ("Acesso negado") --------------------
    # The actor is a real gestor, but from ANOTHER prefeitura. The resource exists: the
    # answer is 403, not 404, so the API confirms the ID exists to someone who can't see it.
    (
        "ler rota de outra prefeitura",
        "other_gestor",
        "get",
        "/v1/rotas/{rota_id}",
        403,
        "FORBIDDEN",
        "Acesso negado",
    ),
    (
        "editar rota de outra prefeitura",
        "other_gestor",
        "put",
        "/v1/rotas/{rota_id}",
        403,
        "FORBIDDEN",
        "Acesso negado",
    ),
    (
        "ler ponto de outra prefeitura",
        "other_gestor",
        "get",
        "/v1/pontos/{ponto_id}",
        403,
        "FORBIDDEN",
        "Acesso negado",
    ),
    (
        "apagar ponto de outra prefeitura",
        "other_gestor",
        "delete",
        "/v1/pontos/{ponto_id}",
        403,
        "FORBIDDEN",
        "Acesso negado",
    ),
    (
        "ler ônibus de outra prefeitura",
        "other_gestor",
        "get",
        "/v1/onibus/{onibus_id}",
        403,
        "FORBIDDEN",
        "Acesso negado a este recurso",
    ),
    # --- Valid token, missing user ------------------------------------------
    # 404 (not 401), because the check happens in the service, not in the JWT.
    (
        "usuário sumido — pontos",
        "ghost",
        "get",
        "/v1/pontos/",
        404,
        "NOT_FOUND",
        "Usuário não encontrado",
    ),
    (
        "usuário sumido — rotas",
        "ghost",
        "get",
        "/v1/rotas/",
        404,
        "NOT_FOUND",
        "Usuário não encontrado",
    ),
    (
        "usuário sumido — ônibus",
        "ghost",
        "get",
        "/v1/onibus/",
        404,
        "NOT_FOUND",
        "Usuário não encontrado",
    ),
    (
        "usuário sumido — perfil próprio",
        "ghost",
        "get",
        "/v1/users/me",
        404,
        "NOT_FOUND",
        "Usuário não encontrado",
    ),
]

# Minimal bodies for the write routes, just enough to get past deserialization and
# reach the permission check, which is what we measure.
BODIES = {
    ("post", "/v1/pontos/"): {"nome": "Ponto", "latitude": -7.21, "longitude": -35.90},
    ("post", "/v1/rotas/"): {"nome": "Rota"},
    ("put", "/v1/rotas/{rota_id}"): {"nome": "Rota"},
}


@pytest.mark.integration
def test_authz_error_contract(
    client, gestor, other_gestor, aluno, motorista, ghost_headers, rota, ponto, onibus
):
    """Walks the whole table and reports ALL mismatches at once.

    A single test instead of parametrize on purpose: when these messages get
    centralized, the developer wants the full list of changes in one failure, not
    16 red tests fixed one by one.
    """
    headers_por_ator = {
        "gestor": gestor.headers,
        "other_gestor": other_gestor.headers,
        "aluno": aluno.headers,
        "motorista": motorista.headers,
        "ghost": ghost_headers,
    }
    ids = {"rota_id": rota.id, "ponto_id": ponto.id, "onibus_id": onibus.id}

    divergencias = []
    for caso, ator, metodo, path_tpl, status, code, message in AUTHZ_CONTRACT:
        path = path_tpl.format(**ids)
        body = BODIES.get((metodo, path_tpl))
        kwargs = {"json": body} if body is not None else {}

        resposta = getattr(client, metodo)(path, headers=headers_por_ator[ator], **kwargs)
        corpo = resposta.get_json() or {}
        erro = corpo.get("error", {}) if isinstance(corpo, dict) else {}

        obtido = (resposta.status_code, erro.get("code"), erro.get("message"))
        esperado = (status, code, message)
        if obtido != esperado:
            divergencias.append(
                f"  {caso}\n"
                f"    {metodo.upper()} {path} como {ator}\n"
                f"    esperado: {esperado}\n"
                f"    obtido:   {obtido}"
            )

    assert not divergencias, (
        "O contrato de erro de autorização mudou em "
        f"{len(divergencias)} de {len(AUTHZ_CONTRACT)} casos.\n"
        "Se a mudança foi intencional, atualize AUTHZ_CONTRACT no mesmo commit.\n\n"
        + "\n".join(divergencias)
    )


@pytest.mark.integration
def test_authz_falhas_conhecidas(client, aluno):
    """Captures REAL authorization holes that exist today.

    WARNING: unlike the test above, what is pinned here is NOT the desired behaviour.
    These are confirmed flaws, left out of scope of this PR (characterization only, no
    behaviour change).

    As each one is fixed this test will break, and that is the sign of success. Remove
    the matching block together with the fix.
    """
    # Inconsistent error envelope: validation through flask_restx reqparse
    #    (@api.expect(parser, validate=True)) answers in restx's own format and skips
    #    the @app.errorhandler handlers. The client gets a 400 without `error.code`,
    #    breaking the contract guaranteed by test_error_contract.
    r = client.get("/v1/dashboard/relatorios/periodo", headers=aluno.headers)
    assert r.status_code == 400
    corpo = r.get_json() or {}
    assert "error" not in corpo, "corrigido? este endpoint agora usa o envelope padrão"
    assert corpo["message"] == "Input payload validation failed"
