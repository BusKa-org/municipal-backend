"""Characterization tests for ``app/services/pontos_service.py``.

Purpose: pin the CURRENT observable behaviour of every public function in the
module so the upcoming refactor can be proven behaviour-preserving. These are
deliberately NOT "should" tests: where the behaviour pinned here is a known
bug, the test name and comment say so. If one of these tests changes in
the SAME PR that changes the behaviour of
`pontos_service.py`, the change was not a refactor.
"""

import uuid

import pytest
from buska_core.exceptions import AppError, ForbiddenError, NotFoundError, ValidationError
from sqlalchemy.exc import DataError

from app.models.geo import Ponto
from app.services import pontos_service
from app.services.pontos_service import (
    create_ponto,
    delete_ponto,
    get_by_id,
    list_all,
    update_ponto,
)
from tests.factories.geo_factory import PontoFactory

pytestmark = pytest.mark.integration


# ─── helpers ────────────────────────────────────────────────────────────────


def _cria_ponto(_db, prefeitura_id, apelido="Ponto teste"):
    p = PontoFactory(prefeitura_id=prefeitura_id, apelido=apelido, latitude=-7.21, longitude=-35.88)
    _db.session.add(p)
    _db.session.commit()
    return p


# ─── list_all ───────────────────────────────────────────────────────────────


def test_list_all_retorna_pontos_da_prefeitura_do_usuario(_db, gestor, ponto):
    resultado = list_all(str(gestor.user.id))

    assert [p.id for p in resultado] == [ponto.id]


def test_list_all_nao_vaza_pontos_de_outra_prefeitura(_db, gestor, other_prefeitura, ponto):
    alheio = _cria_ponto(_db, other_prefeitura.id, apelido="Ponto alheio")

    resultado = list_all(str(gestor.user.id))

    assert alheio.id not in [p.id for p in resultado]


def test_list_all_nao_exige_papel_aluno_lista(_db, aluno, ponto):
    # No role gate: an ALUNO sees their own prefeitura's stops.
    resultado = list_all(str(aluno.user.id))

    assert [p.id for p in resultado] == [ponto.id]


def test_list_all_usuario_inexistente_404(_db):
    with pytest.raises(NotFoundError) as exc:
        list_all(str(uuid.uuid4()))

    assert str(exc.value) == "Usuário não encontrado"
    assert exc.value.status_code == 404


def test_list_all_nao_valida_formato_de_uuid(_db):
    # KNOWN BUG CHARACTERIZATION (not fixed here)
    # `User.query.get` hits the database with the raw text. Postgres raises DataError
    # and it becomes a generic 500. It should be a 404 like any other missing user.
    with pytest.raises(DataError):
        list_all("nao-e-uuid")


# ─── get_by_id ──────────────────────────────────────────────────────────────


def test_get_by_id_gestor_recebe_ponto_da_propria_prefeitura(_db, gestor, ponto):
    resultado = get_by_id(str(gestor.user.id), str(ponto.id))

    assert resultado.id == ponto.id


def test_get_by_id_nao_exige_papel_aluno_recebe(_db, aluno, ponto):
    # No role gate on the single read.
    resultado = get_by_id(str(aluno.user.id), str(ponto.id))

    assert resultado.id == ponto.id


def test_get_by_id_ponto_de_outra_prefeitura_403(_db, gestor, other_prefeitura):
    alheio = _cria_ponto(_db, other_prefeitura.id)

    with pytest.raises(ForbiddenError) as exc:
        get_by_id(str(gestor.user.id), str(alheio.id))

    assert str(exc.value) == "Acesso negado"
    assert exc.value.status_code == 403


def test_get_by_id_ponto_inexistente_404(_db, gestor):
    with pytest.raises(NotFoundError) as exc:
        get_by_id(str(gestor.user.id), str(uuid.uuid4()))

    assert str(exc.value) == "Ponto não encontrado"
    assert exc.value.status_code == 404


def test_get_by_id_usuario_inexistente_404(_db, ponto):
    with pytest.raises(NotFoundError) as exc:
        get_by_id(str(uuid.uuid4()), str(ponto.id))

    assert str(exc.value) == "Usuário não encontrado"


def test_get_by_id_nao_valida_formato_do_uuid_do_ponto(_db, gestor):
    # KNOWN BUG CHARACTERIZATION (not fixed here): 500 instead of 404.
    with pytest.raises(DataError):
        get_by_id(str(gestor.user.id), "nao-e-uuid")


# ─── create_ponto ───────────────────────────────────────────────────────────


def test_create_ponto_gestor_persiste_no_banco(_db, gestor):
    novo = create_ponto(
        str(gestor.user.id),
        {"apelido": "Praça Central", "latitude": -7.21, "longitude": -35.88},
    )

    salvo = Ponto.query.get(novo.id)
    assert salvo is not None
    assert salvo.apelido == "Praça Central"
    assert float(salvo.latitude) == -7.21
    assert float(salvo.longitude) == -35.88
    assert salvo.prefeitura_id == gestor.user.prefeitura_id


def test_create_ponto_motorista_tambem_cria(_db, motorista):
    novo = create_ponto(str(motorista.user.id), {"latitude": -7.21, "longitude": -35.88})

    assert Ponto.query.get(novo.id) is not None


def test_create_ponto_aluno_403(_db, aluno):
    with pytest.raises(ForbiddenError) as exc:
        create_ponto(str(aluno.user.id), {"latitude": -7.21, "longitude": -35.88})

    assert str(exc.value) == "Permissão negada"
    assert exc.value.status_code == 403


def test_create_ponto_usuario_inexistente_403_e_nao_404(_db):
    # DIVERGENCE CHARACTERIZATION (not fixed here)
    # `list_all` and `get_by_id` return 404 for a missing user. Here `not user` is glued
    # to the role check and the result is 403.
    with pytest.raises(ForbiddenError) as exc:
        create_ponto(str(uuid.uuid4()), {"latitude": -7.21, "longitude": -35.88})

    assert str(exc.value) == "Permissão negada"
    assert exc.value.status_code == 403


def test_create_ponto_apelido_ausente_vira_sem_nome(_db, gestor):
    novo = create_ponto(str(gestor.user.id), {"latitude": -7.21, "longitude": -35.88})

    assert novo.apelido == "Sem Nome"


def test_create_ponto_sem_latitude_400(_db, gestor):
    with pytest.raises(ValidationError) as exc:
        create_ponto(str(gestor.user.id), {"longitude": -35.88})

    assert str(exc.value) == "Lat/Lon são obrigatórios"
    assert exc.value.status_code == 400


def test_create_ponto_sem_longitude_400(_db, gestor):
    with pytest.raises(ValidationError) as exc:
        create_ponto(str(gestor.user.id), {"latitude": -7.21})

    assert str(exc.value) == "Lat/Lon são obrigatórios"


def test_create_ponto_coordenada_zero_e_recusada(_db, gestor):
    # KNOWN BUG CHARACTERIZATION (not fixed here)
    # The check is `not data.get(...)`, so 0 falls together with None. Latitude 0 is a
    # valid coordinate (the Equator) and should be accepted.
    with pytest.raises(ValidationError) as exc:
        create_ponto(str(gestor.user.id), {"latitude": 0, "longitude": -35.88})

    assert str(exc.value) == "Lat/Lon são obrigatórios"


def test_create_ponto_ignora_prefeitura_id_do_payload(_db, gestor, other_prefeitura):
    novo = create_ponto(
        str(gestor.user.id),
        {"latitude": -7.21, "longitude": -35.88, "prefeitura_id": str(other_prefeitura.id)},
    )

    assert novo.prefeitura_id == gestor.user.prefeitura_id


def test_create_ponto_erro_de_banco_nao_vaza_sql_na_mensagem(_db, gestor):
    # `:127` fixed in create. A text latitude still fails only on commit, but the
    # DataError propagates raw and the generic handler answers 500 "Erro interno do
    # servidor", without the SQL or the parameters in the body.
    with pytest.raises(DataError):
        create_ponto(str(gestor.user.id), {"latitude": "abc", "longitude": -35.88})


# ─── update_ponto ───────────────────────────────────────────────────────────


def test_update_ponto_gestor_altera_campos_simples(_db, gestor, ponto):
    atualizado = update_ponto(
        str(gestor.user.id),
        str(ponto.id),
        {"apelido": "Novo apelido", "latitude": -8.0, "longitude": -36.0},
    )

    assert atualizado.apelido == "Novo apelido"
    assert float(atualizado.latitude) == -8.0
    assert float(atualizado.longitude) == -36.0


def test_update_ponto_campos_ausentes_ficam_inalterados(_db, gestor, ponto):
    apelido_original = ponto.apelido

    atualizado = update_ponto(str(gestor.user.id), str(ponto.id), {"latitude": -8.0})

    assert atualizado.apelido == apelido_original
    assert float(atualizado.latitude) == -8.0


def test_update_ponto_ignora_campos_desconhecidos(_db, gestor, ponto):
    atualizado = update_ponto(
        str(gestor.user.id), str(ponto.id), {"prefeitura_id": str(uuid.uuid4())}
    )

    assert atualizado.prefeitura_id == gestor.user.prefeitura_id


def test_update_ponto_motorista_403_assimetria_com_create(_db, motorista, ponto):
    # DIVERGENCE CHARACTERIZATION (not fixed here)
    # MOTORISTA creates a stop but can't edit it, and the denial message is different.
    with pytest.raises(ForbiddenError) as exc:
        update_ponto(str(motorista.user.id), str(ponto.id), {"apelido": "x"})

    assert str(exc.value) == "Apenas gestores editam pontos"
    assert exc.value.status_code == 403


def test_update_ponto_aluno_403(_db, aluno, ponto):
    with pytest.raises(ForbiddenError) as exc:
        update_ponto(str(aluno.user.id), str(ponto.id), {"apelido": "x"})

    assert str(exc.value) == "Apenas gestores editam pontos"


def test_update_ponto_usuario_inexistente_403_e_nao_404(_db, ponto):
    # DIVERGENCE CHARACTERIZATION (not fixed here): same case as create.
    with pytest.raises(ForbiddenError) as exc:
        update_ponto(str(uuid.uuid4()), str(ponto.id), {"apelido": "x"})

    assert str(exc.value) == "Apenas gestores editam pontos"


def test_update_ponto_inexistente_404(_db, gestor):
    with pytest.raises(NotFoundError) as exc:
        update_ponto(str(gestor.user.id), str(uuid.uuid4()), {"apelido": "x"})

    assert str(exc.value) == "Ponto não encontrado"
    assert exc.value.status_code == 404


def test_update_ponto_de_outra_prefeitura_403(_db, gestor, other_prefeitura):
    alheio = _cria_ponto(_db, other_prefeitura.id)

    with pytest.raises(ForbiddenError) as exc:
        update_ponto(str(gestor.user.id), str(alheio.id), {"apelido": "x"})

    assert str(exc.value) == "Acesso negado"


def test_update_ponto_erro_de_banco_nao_vaza_sql_na_mensagem(_db, gestor, ponto):
    # Same fix as create: no `str(e)` in the response.
    with pytest.raises(DataError):
        update_ponto(str(gestor.user.id), str(ponto.id), {"latitude": "abc"})


# ─── delete_ponto ───────────────────────────────────────────────────────────


def test_delete_ponto_gestor_remove_do_banco(_db, gestor, ponto):
    ponto_id = ponto.id

    assert delete_ponto(str(gestor.user.id), str(ponto_id)) is None
    assert Ponto.query.get(ponto_id) is None


def test_delete_ponto_em_uso_por_rota_400(_db, gestor, ponto, rota_ponto):
    with pytest.raises(AppError) as exc:
        delete_ponto(str(gestor.user.id), str(ponto.id))

    assert str(exc.value) == "Este ponto está sendo usado em uma rota e não pode ser excluído"
    assert exc.value.status_code == 400
    assert Ponto.query.get(ponto.id) is not None


def test_delete_ponto_motorista_403(_db, motorista, ponto):
    with pytest.raises(ForbiddenError) as exc:
        delete_ponto(str(motorista.user.id), str(ponto.id))

    assert str(exc.value) == "Permissão negada"
    assert exc.value.status_code == 403


def test_delete_ponto_aluno_403(_db, aluno, ponto):
    with pytest.raises(ForbiddenError) as exc:
        delete_ponto(str(aluno.user.id), str(ponto.id))

    assert str(exc.value) == "Permissão negada"


def test_delete_ponto_usuario_inexistente_403_e_nao_404(_db, ponto):
    # DIVERGENCE CHARACTERIZATION (not fixed here): same case as create.
    with pytest.raises(ForbiddenError) as exc:
        delete_ponto(str(uuid.uuid4()), str(ponto.id))

    assert str(exc.value) == "Permissão negada"


def test_delete_ponto_inexistente_404(_db, gestor):
    with pytest.raises(NotFoundError) as exc:
        delete_ponto(str(gestor.user.id), str(uuid.uuid4()))

    assert str(exc.value) == "Ponto não encontrado"
    assert exc.value.status_code == 404


def test_delete_ponto_de_outra_prefeitura_403(_db, gestor, other_prefeitura):
    alheio = _cria_ponto(_db, other_prefeitura.id)

    with pytest.raises(ForbiddenError) as exc:
        delete_ponto(str(gestor.user.id), str(alheio.id))

    assert str(exc.value) == "Acesso negado"


def test_delete_ponto_erro_generico_nao_vira_mensagem_de_ponto_em_uso(
    _db, gestor, ponto, monkeypatch
):
    # `:127` fixed. Only `transactional()`'s ConflictError, which comes from an
    # IntegrityError, is rewrapped as the 400 "está sendo usado em uma rota". A
    # connection failure propagates raw instead of being labelled as the stop being in
    # use. The legitimate case stays pinned in `test_delete_ponto_em_uso_por_rota_400`.
    def falha_generica():
        raise RuntimeError("conexão perdida")

    monkeypatch.setattr(pontos_service.db.session, "commit", falha_generica)

    with pytest.raises(RuntimeError):
        delete_ponto(str(gestor.user.id), str(ponto.id))
