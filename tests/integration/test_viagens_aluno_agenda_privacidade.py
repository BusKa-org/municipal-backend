"""A student's agenda must not expose another student's confirmation.

The `status_confirmacao` and `ponto_embarque_id` fields are personal data: they say
whether that student confirmed presence and where they board. When two students are
confirmed on the same trip, each one's agenda must reflect only their own record.
"""

import pytest
from buska_core.testing import Actor, AuthenticatedClient
from flask_jwt_extended import create_access_token

from tests.factories.geo_factory import PontoFactory
from tests.factories.rota_factory import RotaAlunoFactory
from tests.factories.user_factory import AlunoFactory
from tests.factories.viagem_factory import AlunosConfirmadosFactory


@pytest.fixture()
def segundo_aluno(client, app, _db, prefeitura):
    """Another student of the same prefeitura, to share the same trip."""
    u = AlunoFactory(prefeitura_id=prefeitura.id)
    _db.session.add(u)
    _db.session.commit()

    with app.app_context():
        token = create_access_token(identity=str(u.id))

    headers = {"Authorization": f"Bearer {token}"}
    return Actor(user=u, headers=headers, client=AuthenticatedClient(client, headers))


@pytest.fixture()
def outro_ponto(_db, prefeitura):
    """Second boarding stop, different from the `ponto` fixture."""
    p = PontoFactory(prefeitura_id=prefeitura.id)
    _db.session.add(p)
    _db.session.commit()
    return p


@pytest.fixture()
def viagem_com_dois_alunos_confirmados(
    _db,
    rota,
    rota_aluno,
    dia_operacao,
    viagem_futura_agendada_com_motorista,
    aluno,
    segundo_aluno,
    ponto,
    outro_ponto,
):
    """A trip with two confirmed students, with deliberately different data so one
    record can never pass for the other.

    aluno         -> confirmed,     boards at `ponto`
    segundo_aluno -> not confirmed, boards at `outro_ponto`
    """
    viagem = viagem_futura_agendada_com_motorista

    # `rota_aluno` already subscribed the first student; the second needs the same route,
    # or the trip doesn't even show on their agenda.
    _db.session.add(RotaAlunoFactory(rota_id=rota.id, aluno_id=segundo_aluno.user.id))

    _db.session.add(
        AlunosConfirmadosFactory(
            viagem_id=viagem.id,
            aluno_id=aluno.user.id,
            confirmacao=True,
            ponto_embarque_id=ponto.id,
            ponto_destino_id=None,
        )
    )
    _db.session.add(
        AlunosConfirmadosFactory(
            viagem_id=viagem.id,
            aluno_id=segundo_aluno.user.id,
            confirmacao=False,
            ponto_embarque_id=outro_ponto.id,
            ponto_destino_id=None,
        )
    )
    _db.session.commit()
    return viagem


def _item_da_viagem(actor, viagem):
    """Returns the item of `actor`'s agenda that matches `viagem`."""
    r = actor.client.get("/v1/viagens/aluno/agenda")
    assert r.status_code == 200, r.get_data(as_text=True)

    itens = [i for i in (r.get_json() or {}).get("items", []) if i["viagem_id"] == str(viagem.id)]
    assert len(itens) == 1, f"esperava a viagem exatamente uma vez, veio {len(itens)}"
    return itens[0]


def test_agenda_mostra_apenas_a_confirmacao_do_proprio_aluno(
    viagem_com_dois_alunos_confirmados, aluno, segundo_aluno, ponto, outro_ponto
):
    """Each student sees their own record.

    The two records have opposite values, so any leak between them is caught: if the
    agenda returns the wrong record, the values show up swapped.
    """
    viagem = viagem_com_dois_alunos_confirmados

    item_do_aluno = _item_da_viagem(aluno, viagem)
    item_do_segundo = _item_da_viagem(segundo_aluno, viagem)

    assert item_do_aluno["status_confirmacao"] is True
    assert item_do_aluno["ponto_embarque_id"] == str(ponto.id)

    assert item_do_segundo["status_confirmacao"] is False
    assert item_do_segundo["ponto_embarque_id"] == str(outro_ponto.id)


def test_agenda_nao_expoe_ponto_de_embarque_de_outro_aluno(
    viagem_com_dois_alunos_confirmados, aluno, segundo_aluno, ponto, outro_ponto
):
    """One student's boarding stop never shows on the other's agenda."""
    viagem = viagem_com_dois_alunos_confirmados

    item_do_aluno = _item_da_viagem(aluno, viagem)
    item_do_segundo = _item_da_viagem(segundo_aluno, viagem)

    assert item_do_aluno["ponto_embarque_id"] != str(outro_ponto.id)
    assert item_do_segundo["ponto_embarque_id"] != str(ponto.id)


def test_contagem_de_confirmados_continua_somando_a_viagem_inteira(
    viagem_com_dois_alunos_confirmados, aluno, segundo_aluno
):
    """Bus occupancy is a trip number, not a student one.

    Filtering personal data must not shrink that count to the requester's record: both
    students must see the same total.
    """
    viagem = viagem_com_dois_alunos_confirmados

    item_do_aluno = _item_da_viagem(aluno, viagem)
    item_do_segundo = _item_da_viagem(segundo_aluno, viagem)

    # only one of the two confirmed presence
    assert item_do_aluno["alunos_confirmados_count"] == 1
    assert item_do_segundo["alunos_confirmados_count"] == 1
