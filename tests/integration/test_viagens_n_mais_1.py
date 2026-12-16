"""Query count of the gestor's trip listing.

`ViagemListResponseSchema` serializes each trip with `fields.Method` accessors that
walk lazy relations: `obj.horario_rota.rota.alunos_inscritos`,
`obj.alunos_confirmados`, `obj.pontos_visitados`. Without eager loading, each trip on
the page fires its own set of SELECTs.

These tests measure the cost as a function of the number of trips. What marks N+1 is
not the absolute value but the slope: if doubling the trips doubles the queries, the
problem is structural and no index or cache fixes it.
"""

from datetime import date, timedelta

import pytest

from app.models.enum import StatusViagem
from app.models.rota import RotaAluno
from app.models.viagem import AlunosConfirmados, Viagem
from app.schemas.viagem_schema import ViagemListResponseSchema
from app.services.viagens_service import list_viagens_gestor

pytestmark = pytest.mark.integration


def _monta_viagens(_db, rota, horario_rota, aluno, motorista, quantidade, primeiro_dia=1):
    """Creates `quantidade` trips on the same route, with a subscribed and confirmed student.

    Each schedule accepts one trip per day, so callers building two batches pass `primeiro_dia`.
    """
    if not _db.session.get(RotaAluno, (rota.id, aluno.user.id)):
        _db.session.add(RotaAluno(rota_id=rota.id, aluno_id=aluno.user.id))
        _db.session.flush()

    for i in range(quantidade):
        viagem = Viagem(
            data=date.today() + timedelta(days=primeiro_dia + i),
            horario_rota_id=horario_rota.id,
            status=StatusViagem.AGENDADA,
            motorista_id=motorista.user.id,
        )
        _db.session.add(viagem)
        _db.session.flush()
        _db.session.add(
            AlunosConfirmados(viagem_id=viagem.id, aluno_id=aluno.user.id, confirmacao=True)
        )
    _db.session.commit()


def _queries_para_listar(_db, query_counter, gestor, quantidade):
    _db.session.expire_all()
    with query_counter() as qc:
        viagens = list_viagens_gestor(str(gestor.user.id), {})
        ViagemListResponseSchema().dump({"items": viagens, "total": len(viagens)})
    return len(qc.statements)


def test_listagem_de_viagens_nao_cresce_com_o_numero_de_viagens(
    _db, query_counter, gestor, rota, horario_rota, aluno, motorista
):
    """The main test of this file.

    Measures with 2 and with 8 trips. With eager loading the cost is about the same in
    both cases: the relations come in the same SELECTs. Without eager loading the cost
    follows the number of trips.

    The margin is generous on purpose: the goal is to catch linear growth, not to pin an
    exact number that breaks on every schema change.
    """
    _monta_viagens(_db, rota, horario_rota, aluno, motorista, 2)
    com_2 = _queries_para_listar(_db, query_counter, gestor, 2)

    _monta_viagens(_db, rota, horario_rota, aluno, motorista, 6, primeiro_dia=3)
    com_8 = _queries_para_listar(_db, query_counter, gestor, 8)

    crescimento = com_8 - com_2
    assert crescimento <= 4, (
        f"{com_2} queries para 2 viagens e {com_8} para 8: "
        f"o custo cresce {crescimento} queries ao somar 6 viagens, "
        "o que é N+1. Falta eager loading nas relações que o schema percorre."
    )


def test_listagem_de_viagens_tem_teto_absoluto(
    _db, query_counter, gestor, rota, horario_rota, aluno, motorista
):
    """Sanity ceiling, separate from the slope test.

    Covers someone swapping lazy for an eager load that fixes the growth but emits an
    absurd number of fixed SELECTs.
    """
    _monta_viagens(_db, rota, horario_rota, aluno, motorista, 8)

    total = _queries_para_listar(_db, query_counter, gestor, 8)

    assert total <= 20, f"{total} queries para listar 8 viagens"
