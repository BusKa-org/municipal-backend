"""Characterization tests for ``app/services/instituicao_service.py``.

Purpose: pin the CURRENT observable behaviour of every public function in the
module so the upcoming refactor can be proven behaviour-preserving. These are
deliberately NOT "should" tests: where the behaviour pinned here is a known
bug, the test name and comment say so. If one of these tests changes in
the SAME PR that changes the behaviour of
`instituicao_service.py`, the change was not a refactor.
"""

import uuid

import pytest
from buska_core.exceptions import (
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)

from app.models.enum import TipoInstituicao
from app.models.geo import Instituicao, Ponto
from app.services.instituicao_service import (
    create_instituicao,
    delete_instituicao,
    get_by_id,
    list_all,
    list_all_public,
)

pytestmark = pytest.mark.integration


# ─── helpers ────────────────────────────────────────────────────────────────


def _instituicao(
    _db,
    prefeitura_id,
    nome="Escola Municipal",
    sigla="EM",
    uf="PB",
    codigo_externo=None,
    com_ponto=True,
):
    """A valid Instituicao. The service can't create one."""
    ponto = None
    if com_ponto:
        ponto = Ponto(
            prefeitura_id=prefeitura_id, latitude=-7.21, longitude=-35.88, apelido=f"Inst: {nome}"
        )
        _db.session.add(ponto)
        _db.session.flush()

    inst = Instituicao(
        fonte="MANUAL",
        codigo_externo=codigo_externo or str(uuid.uuid4())[:12],
        nome=nome,
        sigla=sigla,
        uf=uf,
        tipo=TipoInstituicao.ESCOLA_PUBLICA,
        prefeitura_id=prefeitura_id,
        ponto_id=ponto.id if ponto else None,
    )
    _db.session.add(inst)
    _db.session.commit()
    return inst


_ENDERECO = {
    "latitude": -7.21,
    "longitude": -35.88,
    "logradouro": "Rua A",
    "numero": "10",
    "bairro": "Centro",
    "cidade": "Campina Grande",
    "cep": "58400000",
}


# ─── create_instituicao ─────────────────────────────────────────────────────


def test_create_instituicao_aluno_403(_db, aluno):
    with pytest.raises(ForbiddenError) as exc:
        create_instituicao(str(aluno.user.id), {"nome": "X", "endereco": _ENDERECO})

    assert str(exc.value) == "Permissão negada. Apenas gestores criam instituições."


def test_create_instituicao_motorista_403(_db, motorista):
    with pytest.raises(ForbiddenError) as exc:
        create_instituicao(str(motorista.user.id), {"nome": "X", "endereco": _ENDERECO})

    assert str(exc.value) == "Permissão negada. Apenas gestores criam instituições."


def test_create_instituicao_usuario_inexistente_403(_db):
    # A missing user falls into the wrong-role branch and gets 403, while `list_all` and
    # `get_by_id` return 404 in the same scenario.
    with pytest.raises(ForbiddenError) as exc:
        create_instituicao(str(uuid.uuid4()), {"nome": "X", "endereco": _ENDERECO})

    assert str(exc.value) == "Permissão negada. Apenas gestores criam instituições."


def test_create_instituicao_sem_endereco_400(_db, gestor):
    with pytest.raises(ValidationError) as exc:
        create_instituicao(str(gestor.user.id), {"nome": "X"})

    assert str(exc.value) == "Dados de endereço são obrigatórios"


def test_create_instituicao_o_proprio_tipo_padrao_do_servico_e_invalido(_db, gestor):
    """KNOWN BUG CHARACTERIZATION (not fixed here).

    The service uses `data.get("tipo", "ESCOLA_PUBLICA")` and then
    `TipoInstituicao(tipo_str)`. The Enum constructor resolves by **value**, and the
    member's value is `"Escola Pública"`, not `"ESCOLA_PUBLICA"`. The service's own
    default raises `ValueError` before touching the database.

    With `transactional()` the `ValueError` propagates raw instead of becoming an
    `AppError` 500 with the text inside. The client still gets 500, now from the
    generic handler.
    """
    with pytest.raises(ValueError, match="not a valid TipoInstituicao"):
        create_instituicao(
            str(gestor.user.id),
            {"nome": "Escola Nova", "cnpj": "12345678000199", "endereco": _ENDERECO},
        )


def test_create_instituicao_com_o_tipo_certo_ainda_viola_not_null(_db, gestor):
    """KNOWN BUG CHARACTERIZATION (not fixed here).

    With the value the Enum accepts, the function goes further and dies on commit. The
    service's `Instituicao(...)` only passes `nome`, `cnpj`, `tipo` and `ponto_id`, but
    `fonte`, `codigo_externo`, `uf` and `prefeitura_id` are `nullable=False`. No payload
    makes this function succeed.

    The NOT NULL violation is an `IntegrityError`, so `transactional()` maps it to
    `ConflictError` 409. The 409 is semantically wrong: the cause is a server bug, not a
    client conflict. It goes away when that schema bug is fixed, which is the real fix.
    """
    with pytest.raises(ConflictError) as exc:
        create_instituicao(
            str(gestor.user.id),
            {"nome": "Escola Nova", "tipo": "Escola Pública", "endereco": _ENDERECO},
        )

    assert exc.value.status_code == 409


def test_create_instituicao_nao_vaza_texto_do_driver(_db, gestor):
    """Fixed: the response no longer carries the SQL or the name of the column that
    violated NOT NULL, only `transactional()`'s fixed message."""
    with pytest.raises(ConflictError) as exc:
        create_instituicao(
            str(gestor.user.id),
            {"nome": "Escola Nova", "tipo": "Escola Pública", "endereco": _ENDERECO},
        )

    assert str(exc.value) == "Violação de integridade"
    assert "INSERT INTO" not in str(exc.value)


def test_create_instituicao_tipo_invalido_sobe_como_value_error(_db, gestor):
    # An invalid type is client input and would deserve a 400. It still becomes a 500,
    # now from the generic handler instead of the service's `except Exception`.
    with pytest.raises(ValueError, match="not a valid TipoInstituicao"):
        create_instituicao(
            str(gestor.user.id),
            {"nome": "X", "tipo": "NAO_EXISTE", "endereco": _ENDERECO},
        )


def test_create_instituicao_faz_rollback_e_nao_deixa_ponto_orfao(_db, gestor):
    # The Ponto is created and flushed before the Instituicao. Since the commit fails,
    # the `except` rollback undoes the Ponto too.
    antes = Ponto.query.count()

    with pytest.raises(ConflictError):
        create_instituicao(
            str(gestor.user.id),
            {"nome": "Escola Nova", "tipo": "Escola Pública", "endereco": _ENDERECO},
        )

    assert Ponto.query.count() == antes


# ─── list_all ───────────────────────────────────────────────────────────────


def test_list_all_retorna_instituicoes_da_prefeitura(_db, gestor, prefeitura):
    inst = _instituicao(_db, prefeitura.id)

    assert [i.id for i in list_all(str(gestor.user.id))] == [inst.id]


def test_list_all_nao_vaza_instituicao_de_outra_prefeitura(
    _db, gestor, prefeitura, other_prefeitura
):
    minha = _instituicao(_db, prefeitura.id, nome="Minha")
    _instituicao(_db, other_prefeitura.id, nome="Alheia")

    assert [i.id for i in list_all(str(gestor.user.id))] == [minha.id]


def test_list_all_usuario_inexistente_404(_db):
    with pytest.raises(NotFoundError) as exc:
        list_all(str(uuid.uuid4()))

    assert str(exc.value) == "Usuário não encontrado"


def test_list_all_nao_exige_papel_de_gestor(_db, aluno, prefeitura):
    # The parameter is called `gestor_id`, but there is no role gate: any authenticated
    # user lists their own prefeitura's institutions.
    inst = _instituicao(_db, prefeitura.id)

    assert [i.id for i in list_all(str(aluno.user.id))] == [inst.id]


def test_list_all_sem_instituicoes_devolve_lista_vazia(_db, gestor):
    assert list_all(str(gestor.user.id)) == []


# ─── list_all_public ────────────────────────────────────────────────────────


def test_list_all_public_sem_filtro_lista_todas_as_prefeituras(_db, prefeitura, other_prefeitura):
    # Public sign-up endpoint: takes no user and so doesn't isolate by prefeitura, on
    # purpose.
    a = _instituicao(_db, prefeitura.id, nome="Alfa")
    b = _instituicao(_db, other_prefeitura.id, nome="Beta")

    resultado = list_all_public({})

    assert {i.id for i in resultado} == {a.id, b.id}


def test_list_all_public_ordena_por_nome(_db, prefeitura):
    _instituicao(_db, prefeitura.id, nome="Zulu")
    _instituicao(_db, prefeitura.id, nome="Alfa")

    assert [i.nome for i in list_all_public({})] == ["Alfa", "Zulu"]


def test_list_all_public_limite_padrao_e_dez(_db, prefeitura):
    for n in range(12):
        _instituicao(_db, prefeitura.id, nome=f"Escola {n:02d}")

    assert len(list_all_public({})) == 10


def test_list_all_public_respeita_o_limite_informado(_db, prefeitura):
    for n in range(5):
        _instituicao(_db, prefeitura.id, nome=f"Escola {n}")

    assert len(list_all_public({"limit": 2})) == 2


def test_list_all_public_busca_por_nome_e_case_insensitive(_db, prefeitura):
    alvo = _instituicao(_db, prefeitura.id, nome="Colégio Dom Pedro")
    _instituicao(_db, prefeitura.id, nome="Escola Rural")

    assert [i.id for i in list_all_public({"search": "dom pedro"})] == [alvo.id]


def test_list_all_public_busca_por_sigla(_db, prefeitura):
    alvo = _instituicao(_db, prefeitura.id, nome="Universidade Federal", sigla="UFCG")
    _instituicao(_db, prefeitura.id, nome="Outra", sigla="XYZ")

    assert [i.id for i in list_all_public({"search": "UFCG"})] == [alvo.id]


def test_list_all_public_busca_por_uf(_db, prefeitura):
    alvo = _instituicao(_db, prefeitura.id, nome="Do Ceará", uf="CE")
    _instituicao(_db, prefeitura.id, nome="Da Paraíba", uf="PB")

    assert [i.id for i in list_all_public({"search": "CE"})] == [alvo.id]


def test_list_all_public_busca_pelo_nome_da_prefeitura(_db, prefeitura, other_prefeitura):
    alvo = _instituicao(_db, prefeitura.id, nome="Sem pista no nome")
    _instituicao(_db, other_prefeitura.id, nome="Também sem pista")

    resultado = list_all_public({"search": prefeitura.nome})

    assert [i.id for i in resultado] == [alvo.id]


def test_list_all_public_busca_sem_resultado_devolve_vazio(_db, prefeitura):
    _instituicao(_db, prefeitura.id, nome="Alfa")

    assert list_all_public({"search": "nao-existe-nada-assim"}) == []


def test_list_all_public_ignora_instituicao_sem_prefeitura_valida(_db, prefeitura):
    # The `join(Prefeitura)` is inner: an institution without a matching prefeitura
    # disappears from the public listing instead of showing up without the data.
    _instituicao(_db, prefeitura.id, nome="Com prefeitura")

    assert len(list_all_public({})) == 1


# ─── get_by_id ──────────────────────────────────────────────────────────────


def test_get_by_id_devolve_instituicao_da_propria_prefeitura(_db, gestor, prefeitura):
    inst = _instituicao(_db, prefeitura.id)

    assert get_by_id(str(gestor.user.id), str(inst.id)).id == inst.id


def test_get_by_id_usuario_inexistente_404(_db, prefeitura):
    inst = _instituicao(_db, prefeitura.id)

    with pytest.raises(NotFoundError) as exc:
        get_by_id(str(uuid.uuid4()), str(inst.id))

    assert str(exc.value) == "Usuário não encontrado"


def test_get_by_id_instituicao_inexistente_404(_db, gestor):
    with pytest.raises(NotFoundError) as exc:
        get_by_id(str(gestor.user.id), str(uuid.uuid4()))

    assert str(exc.value) == "Instituição não encontrada"


def test_get_by_id_cross_tenant_403(_db, gestor, other_prefeitura):
    alheia = _instituicao(_db, other_prefeitura.id)

    with pytest.raises(ForbiddenError) as exc:
        get_by_id(str(gestor.user.id), str(alheia.id))

    assert str(exc.value) == "Acesso negado"


def test_get_by_id_nao_exige_papel_de_gestor(_db, aluno, prefeitura):
    inst = _instituicao(_db, prefeitura.id)

    assert get_by_id(str(aluno.user.id), str(inst.id)).id == inst.id


def test_list_all_e_get_by_id_usam_fontes_de_tenant_diferentes(
    _db, gestor, prefeitura, other_prefeitura
):
    """KNOWN BUG CHARACTERIZATION (not fixed here).

    `list_all` filters by `Instituicao.prefeitura_id`. `get_by_id` and
    `delete_instituicao` check `inst.ponto.prefeitura_id`. Two sources of truth for the
    same tenant, and nothing makes them agree. An institution registered in the
    gestor's prefeitura but pointing to the other's point shows in the listing and
    gives 403 on the single read.
    """
    inst = _instituicao(_db, prefeitura.id, com_ponto=False)
    ponto_alheio = Ponto(
        prefeitura_id=other_prefeitura.id, latitude=-7.0, longitude=-35.0, apelido="Alheio"
    )
    _db.session.add(ponto_alheio)
    _db.session.flush()
    inst.ponto_id = ponto_alheio.id
    _db.session.commit()

    assert [i.id for i in list_all(str(gestor.user.id))] == [inst.id]

    with pytest.raises(ForbiddenError):
        get_by_id(str(gestor.user.id), str(inst.id))


def test_get_by_id_instituicao_sem_ponto_estoura_attribute_error(_db, gestor, prefeitura):
    """KNOWN BUG CHARACTERIZATION (not fixed here).

    `ponto_id` is `nullable=True`, but the guard does `inst.ponto.prefeitura_id` without
    checking. An institution without a point becomes an `AttributeError` and a generic
    500, where 404 or 403 would fit.
    """
    inst = _instituicao(_db, prefeitura.id, com_ponto=False)

    with pytest.raises(AttributeError):
        get_by_id(str(gestor.user.id), str(inst.id))


# ─── delete_instituicao ─────────────────────────────────────────────────────


def test_delete_instituicao_remove_instituicao_e_ponto(_db, gestor, prefeitura):
    inst = _instituicao(_db, prefeitura.id)
    ponto_id = inst.ponto_id

    delete_instituicao(str(gestor.user.id), str(inst.id))

    assert _db.session.get(Instituicao, inst.id) is None
    assert _db.session.get(Ponto, ponto_id) is None


def test_delete_instituicao_apaga_o_ponto_para_remover_a_instituicao(_db, gestor, prefeitura):
    # The service does `db.session.delete(inst.ponto)`, not `delete(inst)`. The
    # institution is removed by the `ponto_id` FK's ON DELETE CASCADE.
    inst = _instituicao(_db, prefeitura.id)

    delete_instituicao(str(gestor.user.id), str(inst.id))
    _db.session.expire_all()

    assert Instituicao.query.count() == 0


def test_delete_instituicao_aluno_403(_db, aluno, prefeitura):
    inst = _instituicao(_db, prefeitura.id)

    with pytest.raises(ForbiddenError) as exc:
        delete_instituicao(str(aluno.user.id), str(inst.id))

    assert str(exc.value) == "Apenas gestores podem remover instituições"


def test_delete_instituicao_usuario_inexistente_403(_db, prefeitura):
    inst = _instituicao(_db, prefeitura.id)

    with pytest.raises(ForbiddenError) as exc:
        delete_instituicao(str(uuid.uuid4()), str(inst.id))

    assert str(exc.value) == "Apenas gestores podem remover instituições"


def test_delete_instituicao_inexistente_404(_db, gestor):
    with pytest.raises(NotFoundError) as exc:
        delete_instituicao(str(gestor.user.id), str(uuid.uuid4()))

    assert str(exc.value) == "Instituição não encontrada"


def test_delete_instituicao_cross_tenant_403(_db, gestor, other_prefeitura):
    alheia = _instituicao(_db, other_prefeitura.id)

    with pytest.raises(ForbiddenError) as exc:
        delete_instituicao(str(gestor.user.id), str(alheia.id))

    assert str(exc.value) == "Acesso negado"
    assert _db.session.get(Instituicao, alheia.id) is not None


def test_delete_instituicao_erro_no_commit_nao_vaza_texto_do_driver(
    _db, gestor, prefeitura, monkeypatch
):
    """Fixed: the commit failure propagates raw and the generic handler answers
    500 "Erro interno do servidor", without the driver's text."""
    from app.services import instituicao_service

    inst = _instituicao(_db, prefeitura.id)

    def falha_generica():
        raise RuntimeError("boom do driver")

    monkeypatch.setattr(instituicao_service.db.session, "commit", falha_generica)

    with pytest.raises(RuntimeError):
        delete_instituicao(str(gestor.user.id), str(inst.id))
