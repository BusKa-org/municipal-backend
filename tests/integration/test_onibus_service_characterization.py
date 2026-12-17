"""Characterization tests for ``app/services/onibus_service.py``.

Purpose: pin the CURRENT observable behaviour of every public function in the
module so the upcoming refactor can be proven behaviour-preserving. These are
deliberately NOT "should" tests: where the behaviour pinned here is a known
bug, the test name and comment say so. If one of these tests changes in
the SAME PR that changes the behaviour of
`onibus_service.py`, the change was not a refactor.
"""

import uuid
from datetime import date

import pytest
from buska_core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from sqlalchemy.exc import DataError

from app.models.onibus import Onibus
from app.models.rota import Rota
from app.services.onibus_service import (
    create_onibus,
    delete_onibus,
    get_by_id,
    list_all,
    update_onibus,
)
from tests.factories.onibus_factory import OnibusFactory
from tests.factories.viagem_factory import ViagemFactory

pytestmark = pytest.mark.integration


# ─── helpers ────────────────────────────────────────────────────────────────


def _cria_onibus(_db, prefeitura_id, placa="ABC1D23"):
    o = OnibusFactory(prefeitura_id=prefeitura_id, placa=placa, modelo="Marcopolo", capacidade=40)
    _db.session.add(o)
    _db.session.commit()
    return o


# ─── list_all ───────────────────────────────────────────────────────────────


def test_list_all_retorna_onibus_da_prefeitura_do_usuario(_db, gestor, onibus):
    resultado = list_all(str(gestor.user.id))

    assert [o.id for o in resultado] == [onibus.id]


def test_list_all_nao_vaza_onibus_de_outra_prefeitura(_db, gestor, other_prefeitura, onibus):
    alheio = _cria_onibus(_db, other_prefeitura.id, placa="XYZ9Z99")

    resultado = list_all(str(gestor.user.id))

    assert alheio.id not in [o.id for o in resultado]


def test_list_all_nao_exige_papel_aluno_lista_a_frota(_db, aluno, onibus):
    # No role gate: an ALUNO sees their own prefeitura's fleet.
    resultado = list_all(str(aluno.user.id))

    assert [o.id for o in resultado] == [onibus.id]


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


def test_get_by_id_gestor_recebe_onibus_da_propria_prefeitura(_db, gestor, onibus):
    resultado = get_by_id(str(gestor.user.id), str(onibus.id))

    assert resultado.id == onibus.id


def test_get_by_id_nao_exige_papel_aluno_le_a_frota(_db, aluno, onibus):
    # No role gate on the single read.
    resultado = get_by_id(str(aluno.user.id), str(onibus.id))

    assert resultado.id == onibus.id


def test_get_by_id_usuario_inexistente_404(_db, onibus):
    with pytest.raises(NotFoundError) as exc:
        get_by_id(str(uuid.uuid4()), str(onibus.id))

    assert str(exc.value) == "Usuário não encontrado"
    assert exc.value.status_code == 404


def test_get_by_id_onibus_inexistente_404(_db, gestor):
    with pytest.raises(NotFoundError) as exc:
        get_by_id(str(gestor.user.id), str(uuid.uuid4()))

    assert str(exc.value) == "Ônibus não encontrado"
    assert exc.value.status_code == 404


def test_get_by_id_cross_tenant_403(_db, gestor, other_prefeitura):
    alheio = _cria_onibus(_db, other_prefeitura.id, placa="XYZ9Z99")

    with pytest.raises(ForbiddenError) as exc:
        get_by_id(str(gestor.user.id), str(alheio.id))

    assert str(exc.value) == "Acesso negado a este recurso"
    assert exc.value.status_code == 403


def test_get_by_id_nao_valida_formato_de_uuid_do_onibus(_db, gestor):
    # KNOWN BUG CHARACTERIZATION (not fixed here)
    # Same case as `list_all`: a malformed id becomes DataError and 500.
    with pytest.raises(DataError):
        get_by_id(str(gestor.user.id), "nao-e-uuid")


# ─── create_onibus ──────────────────────────────────────────────────────────


def test_create_onibus_gestor_cria_e_normaliza_placa_e_modelo(_db, gestor, prefeitura):
    resultado = create_onibus(
        str(gestor.user.id),
        {"placa": " abc1d23 ", "modelo": "  Volare  ", "capacidade": 22},
    )

    assert resultado.placa == "ABC1D23"
    assert resultado.modelo == "Volare"
    assert resultado.capacidade == 22
    assert resultado.prefeitura_id == prefeitura.id
    assert Onibus.query.get(resultado.id) is not None


def test_create_onibus_aluno_403(_db, aluno):
    with pytest.raises(ForbiddenError) as exc:
        create_onibus(str(aluno.user.id), {"placa": "ABC1D23", "capacidade": 10})

    assert str(exc.value) == "Apenas gestores podem gerenciar a frota"
    assert exc.value.status_code == 403


def test_create_onibus_motorista_403(_db, motorista):
    with pytest.raises(ForbiddenError) as exc:
        create_onibus(str(motorista.user.id), {"placa": "ABC1D23", "capacidade": 10})

    assert str(exc.value) == "Apenas gestores podem gerenciar a frota"
    assert exc.value.status_code == 403


def test_create_onibus_usuario_inexistente_403(_db):
    # DIVERGENCE CHARACTERIZATION (not fixed here)
    # A missing user falls into the wrong-role branch and gets 403, while `list_all`
    # and `get_by_id` return 404 in the same scenario.
    with pytest.raises(ForbiddenError) as exc:
        create_onibus(str(uuid.uuid4()), {"placa": "ABC1D23", "capacidade": 10})

    assert str(exc.value) == "Apenas gestores podem gerenciar a frota"
    assert exc.value.status_code == 403


def test_create_onibus_sem_placa_400(_db, gestor):
    with pytest.raises(ValidationError) as exc:
        create_onibus(str(gestor.user.id), {"capacidade": 10})

    assert str(exc.value) == "Placa e Capacidade são obrigatórios"
    assert exc.value.status_code == 400


def test_create_onibus_placa_so_com_espacos_400(_db, gestor):
    with pytest.raises(ValidationError) as exc:
        create_onibus(str(gestor.user.id), {"placa": "   ", "capacidade": 10})

    assert str(exc.value) == "Placa e Capacidade são obrigatórios"


def test_create_onibus_sem_capacidade_400(_db, gestor):
    with pytest.raises(ValidationError) as exc:
        create_onibus(str(gestor.user.id), {"placa": "ABC1D23"})

    assert str(exc.value) == "Placa e Capacidade são obrigatórios"


def test_create_onibus_capacidade_zero_cai_na_mensagem_de_obrigatorio(_db, gestor):
    # DIVERGENCE CHARACTERIZATION (not fixed here)
    # The check is `not capacidade`, so 0 counts as missing and the message talks about
    # a required field instead of an invalid value.
    with pytest.raises(ValidationError) as exc:
        create_onibus(str(gestor.user.id), {"placa": "ABC1D23", "capacidade": 0})

    assert str(exc.value) == "Placa e Capacidade são obrigatórios"


def test_create_onibus_aceita_capacidade_negativa(_db, gestor):
    # KNOWN BUG CHARACTERIZATION (not fixed here)
    # `create` doesn't validate the capacity value, only its presence. A negative
    # capacity is accepted and saved. `update_onibus` validates the same field.
    resultado = create_onibus(str(gestor.user.id), {"placa": "ABC1D23", "capacidade": -5})

    assert resultado.capacidade == -5


def test_create_onibus_placa_nula_quebra_com_attribute_error(_db, gestor):
    # KNOWN BUG CHARACTERIZATION (not fixed here)
    # `data.get("placa", "")` returns None when the key exists with a null value, and
    # `None.upper()` raises AttributeError, becoming a generic 500.
    with pytest.raises(AttributeError):
        create_onibus(str(gestor.user.id), {"placa": None, "capacidade": 10})


def test_create_onibus_placa_duplicada_409(_db, gestor, prefeitura):
    _cria_onibus(_db, prefeitura.id, placa="ABC1D23")

    with pytest.raises(ConflictError) as exc:
        create_onibus(str(gestor.user.id), {"placa": "abc1d23", "capacidade": 10})

    assert str(exc.value) == "Já existe um ônibus com a placa ABC1D23"
    assert exc.value.status_code == 409


def test_create_onibus_placa_duplicada_de_outra_prefeitura_409(_db, gestor, other_prefeitura):
    # KNOWN BUG CHARACTERIZATION (not fixed here)
    # The plate check is global, with no prefeitura filter. A gestor learns that a bus
    # with that plate exists in another prefeitura and can't register the same plate.
    _cria_onibus(_db, other_prefeitura.id, placa="ABC1D23")

    with pytest.raises(ConflictError) as exc:
        create_onibus(str(gestor.user.id), {"placa": "ABC1D23", "capacidade": 10})

    assert str(exc.value) == "Já existe um ônibus com a placa ABC1D23"


def test_create_onibus_sem_modelo_grava_string_vazia(_db, gestor):
    resultado = create_onibus(str(gestor.user.id), {"placa": "ABC1D23", "capacidade": 10})

    assert resultado.modelo == ""


def test_create_onibus_capacidade_nao_numerica_nao_vaza_texto_do_driver(_db, gestor):
    # A text capacity still fails only on commit, but the DataError propagates raw and
    # the generic handler answers 500 "Erro interno do servidor", without the SQL or
    # the column name in the body.
    with pytest.raises(DataError):
        create_onibus(str(gestor.user.id), {"placa": "ABC1D23", "capacidade": "muitos"})


# ─── update_onibus ──────────────────────────────────────────────────────────


def test_update_onibus_gestor_atualiza_e_normaliza_campos(_db, gestor, onibus):
    resultado = update_onibus(
        str(gestor.user.id),
        str(onibus.id),
        {"placa": " zzz9z99 ", "modelo": "  Volare  ", "capacidade": 33},
    )

    assert resultado.placa == "ZZZ9Z99"
    assert resultado.modelo == "Volare"
    assert resultado.capacidade == 33


def test_update_onibus_aluno_403(_db, aluno, onibus):
    with pytest.raises(ForbiddenError) as exc:
        update_onibus(str(aluno.user.id), str(onibus.id), {"modelo": "Novo"})

    assert str(exc.value) == "Apenas gestores podem gerenciar a frota"
    assert exc.value.status_code == 403


def test_update_onibus_usuario_inexistente_403(_db, onibus):
    # DIVERGENCE CHARACTERIZATION (not fixed here)
    # Same case as `create_onibus`: a missing user gets 403.
    with pytest.raises(ForbiddenError) as exc:
        update_onibus(str(uuid.uuid4()), str(onibus.id), {"modelo": "Novo"})

    assert str(exc.value) == "Apenas gestores podem gerenciar a frota"


def test_update_onibus_inexistente_404(_db, gestor):
    with pytest.raises(NotFoundError) as exc:
        update_onibus(str(gestor.user.id), str(uuid.uuid4()), {"modelo": "Novo"})

    assert str(exc.value) == "Ônibus não encontrado"
    assert exc.value.status_code == 404


def test_update_onibus_cross_tenant_403_com_outra_mensagem(_db, gestor, other_prefeitura):
    # DIVERGENCE CHARACTERIZATION (not fixed here)
    # The same tenant violation returns "Acesso negado a este recurso" in `get_by_id`
    # and "Proibido alterar dados de outra prefeitura" here.
    alheio = _cria_onibus(_db, other_prefeitura.id, placa="XYZ9Z99")

    with pytest.raises(ForbiddenError) as exc:
        update_onibus(str(gestor.user.id), str(alheio.id), {"modelo": "Novo"})

    assert str(exc.value) == "Proibido alterar dados de outra prefeitura"
    assert exc.value.status_code == 403


def test_update_onibus_placa_duplicada_409_com_campo(_db, gestor, prefeitura, onibus):
    _cria_onibus(_db, prefeitura.id, placa="ABC1D23")

    with pytest.raises(ConflictError) as exc:
        update_onibus(str(gestor.user.id), str(onibus.id), {"placa": "abc1d23"})

    assert str(exc.value) == "Já existe um ônibus com a placa ABC1D23"
    assert exc.value.status_code == 409
    assert exc.value.field == "placa"


def test_update_onibus_manter_a_propria_placa_nao_da_conflito(_db, gestor, prefeitura):
    o = _cria_onibus(_db, prefeitura.id, placa="ABC1D23")

    resultado = update_onibus(str(gestor.user.id), str(o.id), {"placa": "ABC1D23"})

    assert resultado.placa == "ABC1D23"


def test_update_onibus_placa_vazia_e_ignorada(_db, gestor, onibus):
    # The walrus tests the value's truthiness, so an empty string doesn't clear the
    # field: the old plate stays.
    placa_antiga = onibus.placa

    resultado = update_onibus(str(gestor.user.id), str(onibus.id), {"placa": ""})

    assert resultado.placa == placa_antiga


def test_update_onibus_modelo_vazio_e_ignorado(_db, gestor, onibus):
    modelo_antigo = onibus.modelo

    resultado = update_onibus(str(gestor.user.id), str(onibus.id), {"modelo": ""})

    assert resultado.modelo == modelo_antigo


def test_update_onibus_capacidade_ausente_e_ignorada(_db, gestor, onibus):
    capacidade_antiga = onibus.capacidade

    resultado = update_onibus(str(gestor.user.id), str(onibus.id), {"modelo": "Novo"})

    assert resultado.capacidade == capacidade_antiga


def test_update_onibus_capacidade_nula_e_ignorada(_db, gestor, onibus):
    capacidade_antiga = onibus.capacidade

    resultado = update_onibus(str(gestor.user.id), str(onibus.id), {"capacidade": None})

    assert resultado.capacidade == capacidade_antiga


def test_update_onibus_capacidade_zero_400(_db, gestor, onibus):
    with pytest.raises(ValidationError) as exc:
        update_onibus(str(gestor.user.id), str(onibus.id), {"capacidade": 0})

    assert str(exc.value) == "Capacidade deve ser um número inteiro positivo"
    assert exc.value.status_code == 400


def test_update_onibus_capacidade_textual_400(_db, gestor, onibus):
    # Here a text capacity is stopped before the database, unlike `create_onibus`,
    # which only breaks on commit.
    with pytest.raises(ValidationError) as exc:
        update_onibus(str(gestor.user.id), str(onibus.id), {"capacidade": "muitos"})

    assert str(exc.value) == "Capacidade deve ser um número inteiro positivo"


def test_update_onibus_capacidade_invalida_desfaz_placa_ja_atribuida(_db, gestor, onibus):
    # The plate is still assigned before the capacity is validated, but the
    # ValidationError is now raised inside `transactional()`, which rolls back. The
    # object goes back to the database state instead of staying dirty in the session,
    # waiting for a later commit to save the rejected plate.
    placa_original = onibus.placa

    with pytest.raises(ValidationError):
        update_onibus(str(gestor.user.id), str(onibus.id), {"placa": "ZZZ9Z99", "capacidade": 0})

    assert onibus.placa == placa_original


def test_update_onibus_modelo_longo_demais_nao_vaza_o_erro_do_banco(_db, gestor, onibus):
    # `modelo` is String(50) and the service still doesn't validate its length, so the
    # invalid input still only fails on commit. What changed is the response: raw
    # DataError to the generic handler, 500 "Erro interno do servidor", without the
    # Postgres text in the body.
    with pytest.raises(DataError):
        update_onibus(str(gestor.user.id), str(onibus.id), {"modelo": "M" * 51})


# ─── delete_onibus ──────────────────────────────────────────────────────────


def test_delete_onibus_gestor_remove(_db, gestor, onibus):
    onibus_id = onibus.id

    assert delete_onibus(str(gestor.user.id), str(onibus_id)) is None

    assert Onibus.query.get(onibus_id) is None


def test_delete_onibus_aluno_403(_db, aluno, onibus):
    with pytest.raises(ForbiddenError) as exc:
        delete_onibus(str(aluno.user.id), str(onibus.id))

    assert str(exc.value) == "Apenas gestores podem gerenciar a frota"
    assert exc.value.status_code == 403


def test_delete_onibus_usuario_inexistente_403(_db, onibus):
    with pytest.raises(ForbiddenError) as exc:
        delete_onibus(str(uuid.uuid4()), str(onibus.id))

    assert str(exc.value) == "Apenas gestores podem gerenciar a frota"


def test_delete_onibus_inexistente_404(_db, gestor):
    with pytest.raises(NotFoundError) as exc:
        delete_onibus(str(gestor.user.id), str(uuid.uuid4()))

    assert str(exc.value) == "Ônibus não encontrado"
    assert exc.value.status_code == 404


def test_delete_onibus_cross_tenant_403(_db, gestor, other_prefeitura):
    alheio = _cria_onibus(_db, other_prefeitura.id, placa="XYZ9Z99")

    with pytest.raises(ForbiddenError) as exc:
        delete_onibus(str(gestor.user.id), str(alheio.id))

    assert str(exc.value) == "Proibido alterar dados de outra prefeitura"
    assert exc.value.status_code == 403


def test_delete_onibus_vinculado_a_rota_apaga_e_zera_o_veiculo_padrao(_db, gestor, onibus, rota):
    # KNOWN BUG CHARACTERIZATION (not fixed here)
    # The `veiculo_padrao_id` FK is ON DELETE SET NULL. Deleting the bus is accepted and
    # the route silently loses its default vehicle.
    delete_onibus(str(gestor.user.id), str(onibus.id))

    _db.session.expire_all()
    assert Rota.query.get(rota.id).veiculo_padrao_id is None


def test_delete_onibus_vinculado_a_viagem_400(_db, gestor, onibus):
    # The trip's `veiculo_id` FK is ON DELETE RESTRICT. The IntegrityError is
    # turned into a business message with status 400.
    viagem = ViagemFactory(veiculo_id=onibus.id, data=date(2026, 8, 14))
    _db.session.add(viagem)
    _db.session.commit()

    with pytest.raises(AppError) as exc:
        delete_onibus(str(gestor.user.id), str(onibus.id))

    assert str(exc.value) == (
        "Não é possível remover este veículo pois ele possui viagens vinculadas"
    )
    assert exc.value.status_code == 400
