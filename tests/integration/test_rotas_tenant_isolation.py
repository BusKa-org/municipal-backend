"""Creating a route must not link stops from another prefeitura.

`add_ponto` already rejected stops from a different prefeitura, but `create_rota`
accepted any existing `ponto_id`. Since the endpoint takes the raw ID from the client,
a gestor could build a route pointing at another municipality's stops, leaking
boarding coordinates across tenants.

**Decision revised on 2026-08-16.** This file first chose to silently ignore the stop
and carry on with the rest of the route. After a fix made `add_ponto` raise, the
module's two stop writes refused in different ways: one answered success without the
stop, the other aborted. The same action gave a different result depending on the
endpoint.

The tie was broken towards failing, for the same reason as that fix: the frontend
shows success and the stop vanishes on the next load, so the user can't tell. The
tests below were rewritten with it.
"""

import pytest

from app.models.rota import Rota, RotaPonto
from tests.factories.geo_factory import PontoFactory


@pytest.fixture()
def ponto_de_outra_prefeitura(_db, other_prefeitura):
    p = PontoFactory(prefeitura_id=other_prefeitura.id)
    _db.session.add(p)
    _db.session.commit()
    return p


def test_create_rota_recusa_ponto_de_outra_prefeitura(gestor, _db, ponto_de_outra_prefeitura):
    resp = gestor.client.post(
        "/v1/rotas/",
        json={
            "nome": "Rota com ponto alheio",
            "pontos": [{"ponto_id": str(ponto_de_outra_prefeitura.id), "ordem": 1}],
        },
    )

    assert resp.status_code == 403
    assert Rota.query.filter_by(nome="Rota com ponto alheio").count() == 0, (
        "a rota não pode nascer quando um dos pontos é recusado: "
        "o rollback do transactional desfaz tudo"
    )


def test_create_rota_vincula_ponto_da_propria_prefeitura(gestor, _db, ponto):
    """Control: the new guard must not break the legitimate path."""
    resp = gestor.client.post(
        "/v1/rotas/",
        json={
            "nome": "Rota own-tenant",
            "pontos": [{"ponto_id": str(ponto.id), "ordem": 1}],
        },
    )

    assert resp.status_code == 201

    rota_id = resp.get_json()["id"]
    vinculos = RotaPonto.query.filter_by(rota_id=rota_id).all()

    assert len(vinculos) == 1
    assert str(vinculos[0].ponto_id) == str(ponto.id)


def test_create_rota_mista_falha_inteira_em_vez_de_aceitar_parcial(
    gestor, _db, ponto, ponto_de_outra_prefeitura
):
    """One foreign stop in the list aborts the whole creation.

    This test used to say the opposite: that the valid stops survived dropping the
    foreign one. The change is the visible part of the decision, and the case to revisit
    if it is reverted.
    """
    resp = gestor.client.post(
        "/v1/rotas/",
        json={
            "nome": "Rota mista",
            "pontos": [
                {"ponto_id": str(ponto_de_outra_prefeitura.id), "ordem": 1},
                {"ponto_id": str(ponto.id), "ordem": 2},
            ],
        },
    )

    assert resp.status_code == 403
    assert Rota.query.filter_by(nome="Rota mista").count() == 0
    assert RotaPonto.query.filter_by(ponto_id=ponto.id).count() == 0
