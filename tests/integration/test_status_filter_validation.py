"""The ?status= filter of the gestor listings (students and ocorrências).

Both services did `Enum[status]` inside a `try/except KeyError: pass`. When the
gestor sent an invalid status (typo, lowercase, a value from another enum) the filter
was silently dropped and the query returned **everything** with 200. The gestor saw a
screen saying "pending approval" listing people already active, with no sign of
error. Now both return 400 VALIDATION_ERROR.
"""

import pytest

from app.models.enum import StatusOcorrencia, TipoOcorrencia, UserStatus
from app.models.ocorrencia import Ocorrencia


@pytest.mark.integration
def test_status_invalido_devolve_400_e_nao_lista_todo_mundo(gestor, aluno, aluno_pending, _db):
    """The error must be explicit; it can't fall back to "no filter"."""
    aluno.user.status = UserStatus.ACTIVE
    _db.session.commit()

    r = gestor.client.get("/v1/alunos/?status=pending_approval")

    assert r.status_code == 400, r.get_data(as_text=True)

    body = r.get_json() or {}
    assert body["error"]["code"] == "VALIDATION_ERROR"
    # the old leak: answering 200 with the whole list
    assert "items" not in body, "filtro inválido não pode devolver a lista sem filtro"


@pytest.mark.integration
def test_status_valido_continua_filtrando(gestor, aluno, aluno_pending, _db):
    """Guards against over-fixing and rejecting a legitimate status."""
    aluno.user.status = UserStatus.ACTIVE
    _db.session.commit()

    r = gestor.client.get("/v1/alunos/?status=ACTIVE")

    assert r.status_code == 200, r.get_data(as_text=True)

    body = r.get_json() or {}
    ids = {item["id"] for item in body["items"]}
    assert ids == {str(aluno.user.id)}, "deveria trazer só o aluno ACTIVE"


@pytest.mark.integration
def test_sem_status_lista_todos(gestor, aluno, aluno_pending):
    """No filter still lists the whole prefeitura."""
    r = gestor.client.get("/v1/alunos/")

    assert r.status_code == 200, r.get_data(as_text=True)

    body = r.get_json() or {}
    ids = {item["id"] for item in body["items"]}
    assert {str(aluno.user.id), str(aluno_pending.user.id)} <= ids


@pytest.fixture()
def ocorrencias(_db, aluno):
    """One open and one resolved ocorrência, both from the gestor's prefeitura."""
    aberta = Ocorrencia(
        autor_id=aluno.user.id,
        tipo=TipoOcorrencia.ATRASO,
        descricao="ônibus atrasou",
        status=StatusOcorrencia.ABERTA,
    )
    resolvida = Ocorrencia(
        autor_id=aluno.user.id,
        tipo=TipoOcorrencia.SUPERLOTACAO,
        descricao="ônibus lotado",
        status=StatusOcorrencia.RESOLVIDA,
    )
    _db.session.add_all([aberta, resolvida])
    _db.session.commit()
    return aberta, resolvida


@pytest.mark.integration
def test_ocorrencia_status_invalido_devolve_400(gestor, ocorrencias):
    """Same bug on the ocorrências side: an invalid filter can't become 'no filter'."""
    r = gestor.client.get("/v1/ocorrencias/?status=aberta")

    assert r.status_code == 400, r.get_data(as_text=True)

    body = r.get_json() or {}
    assert body["error"]["code"] == "VALIDATION_ERROR"
    # the listing returns a bare list; the old leak was 200 + everything
    assert not isinstance(body, list)


@pytest.mark.integration
def test_ocorrencia_status_valido_continua_filtrando(gestor, ocorrencias):
    """Guards against rejecting a legitimate status."""
    aberta, _resolvida = ocorrencias

    r = gestor.client.get("/v1/ocorrencias/?status=ABERTA")

    assert r.status_code == 200, r.get_data(as_text=True)

    body = r.get_json()
    assert [o["id"] for o in body] == [str(aberta.id)]
