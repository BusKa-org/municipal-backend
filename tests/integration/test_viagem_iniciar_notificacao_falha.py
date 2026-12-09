from sqlalchemy.exc import OperationalError

from app.models.base import db
from app.models.enum import StatusViagem
from app.models.viagem import AlunosConfirmados, Viagem
from app.services.notificacao_service import NotificacaoService


def test_iniciar_viagem_continua_iniciada_se_notificacao_falha(
    monkeypatch, _db, motorista, aluno, viagem_hoje_agendada_com_motorista
):
    viagem_id = viagem_hoje_agendada_com_motorista.id
    _db.session.add(
        AlunosConfirmados(viagem_id=viagem_id, aluno_id=aluno.user.id, confirmacao=True)
    )
    _db.session.commit()

    def falha(*args, **kwargs):
        raise OperationalError("INSERT INTO notificacoes", {}, Exception("db down"))

    monkeypatch.setattr(NotificacaoService, "_criar_notificacao_interna", falha)

    r = motorista.client.put(f"/v1/viagens/{viagem_id}/acao", json={"acao": "INICIAR"})

    assert r.status_code == 200
    assert r.get_json()["status"] == "EM_ANDAMENTO"
    db.session.expire_all()
    assert db.session.get(Viagem, viagem_id).status == StatusViagem.EM_ANDAMENTO
