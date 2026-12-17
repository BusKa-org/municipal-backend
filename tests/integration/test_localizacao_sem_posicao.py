"""GET /v1/viagens/<id>/localizacao with sem_erro: a trip not in progress isn't a failure."""

from app.models.viagem import AlunosConfirmados

SEM_POSICAO = {"latitude": None, "longitude": None, "atualizado_em": None, "pontos_visitados": []}


def test_sem_sem_erro_viagem_agendada_continua_400(motorista, viagem_futura_agendada_com_motorista):
    r = motorista.client.get(f"/v1/viagens/{viagem_futura_agendada_com_motorista.id}/localizacao")

    assert r.status_code == 400


def test_sem_erro_nao_abre_o_acesso_de_quem_nao_pode(
    _db, aluno, viagem_futura_agendada_com_motorista
):
    r = aluno.client.get(
        f"/v1/viagens/{viagem_futura_agendada_com_motorista.id}/localizacao?sem_erro=1"
    )

    assert r.status_code == 403


def test_aluno_confirmado_com_sem_erro_recebe_200_sem_posicao_e_nao_vira_observador(
    _db, aluno, viagem_futura_agendada_com_motorista
):
    viagem = viagem_futura_agendada_com_motorista
    _db.session.add(
        AlunosConfirmados(viagem_id=viagem.id, aluno_id=aluno.user.id, confirmacao=True)
    )
    _db.session.commit()

    r = aluno.client.get(f"/v1/viagens/{viagem.id}/localizacao?sem_erro=1")

    assert r.status_code == 200
    assert r.get_json() == SEM_POSICAO
    assert viagem.localizacao_solicitada_em is None
