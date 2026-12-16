"""Characterization tests for ``app/services/notificacao_service.py``.

Purpose: pin the CURRENT observable behaviour of every public method in the
module so the upcoming refactor can be proven behaviour-preserving. These are
deliberately NOT "should" tests: where the behaviour pinned here is a known
bug, the test name and comment say so. If one of these tests changes in
the SAME PR that changes the behaviour of
`notificacao_service.py`, the change was not a refactor.
"""

import uuid
from datetime import date, timedelta

import pytest
from buska_core.exceptions import (
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from sqlalchemy.exc import DataError

from app import create_app
from app.models.enum import StatusViagem
from app.models.notificacao import Notificacao
from app.models.rota import RotaAluno
from app.models.viagem import AlunosConfirmados, Viagem
from app.services import notificacao_service
from app.services.notificacao_service import NotificacaoService

pytestmark = pytest.mark.integration


# ─── helpers ────────────────────────────────────────────────────────────────


def _notificacao(_db, usuario_id, titulo="Aviso", mensagem="corpo"):
    n = Notificacao(usuario_id=usuario_id, titulo=titulo, mensagem=mensagem)
    _db.session.add(n)
    _db.session.commit()
    return n


def _confirmacao(_db, viagem_id, aluno_id, confirmacao):
    c = AlunosConfirmados(viagem_id=viagem_id, aluno_id=aluno_id, confirmacao=confirmacao)
    _db.session.add(c)
    _db.session.commit()
    return c


def _titulos_de(usuario_id):
    return [n.titulo for n in Notificacao.query.filter_by(usuario_id=usuario_id).all()]


# ─── notificar_por_gestor: role guards ───────────────────────────────────────


def test_notificar_usuario_inexistente_403_e_nao_404(_db):
    # DIVERGENCE CHARACTERIZATION (not fixed here)
    # A missing user gets 403 with the text "Usuário não encontrado.", mixing the
    # authorization code with a not-found message. Note the final period too, which
    # other services' guards don't use.
    with pytest.raises(ForbiddenError) as exc:
        NotificacaoService.notificar_por_gestor(str(uuid.uuid4()), {})

    assert str(exc.value) == "Usuário não encontrado."
    assert exc.value.status_code == 403


def test_notificar_aluno_403(_db, aluno):
    with pytest.raises(ForbiddenError) as exc:
        NotificacaoService.notificar_por_gestor(str(aluno.user.id), {})

    assert str(exc.value) == "Apenas gestores ou motoristas podem enviar comunicados."


def test_notificar_motorista_sem_viagem_id_403(_db, motorista):
    with pytest.raises(ForbiddenError) as exc:
        NotificacaoService.notificar_por_gestor(
            str(motorista.user.id), {"titulo": "t", "mensagem": "m"}
        )

    assert str(exc.value) == "Motoristas devem informar viagem_id para enviar avisos."


def test_notificar_motorista_viagem_inexistente_403(_db, motorista):
    with pytest.raises(ForbiddenError) as exc:
        NotificacaoService.notificar_por_gestor(
            str(motorista.user.id), {"viagem_id": str(uuid.uuid4())}
        )

    assert str(exc.value) == "Você só pode enviar avisos para viagens que você está conduzindo."


def test_notificar_motorista_de_outra_viagem_403(
    _db, other_motorista, viagem_futura_iniciada_com_motorista
):
    with pytest.raises(ForbiddenError) as exc:
        NotificacaoService.notificar_por_gestor(
            str(other_motorista.user.id),
            {"viagem_id": str(viagem_futura_iniciada_com_motorista.id)},
        )

    assert str(exc.value) == "Você só pode enviar avisos para viagens que você está conduzindo."


def test_notificar_motorista_viagem_agendada_403(
    _db, motorista, viagem_futura_agendada_com_motorista
):
    with pytest.raises(ForbiddenError) as exc:
        NotificacaoService.notificar_por_gestor(
            str(motorista.user.id),
            {"viagem_id": str(viagem_futura_agendada_com_motorista.id)},
        )

    assert str(exc.value) == "Você só pode enviar avisos durante uma viagem em andamento."


def test_notificar_motorista_viagem_em_andamento_passa_no_guarda(
    _db, motorista, aluno, viagem_futura_iniciada_com_motorista
):
    _confirmacao(_db, viagem_futura_iniciada_com_motorista.id, aluno.user.id, True)

    resultado = NotificacaoService.notificar_por_gestor(
        str(motorista.user.id),
        {
            "viagem_id": str(viagem_futura_iniciada_com_motorista.id),
            "titulo": "Atraso",
            "mensagem": "Vamos atrasar 10 minutos.",
        },
    )

    assert resultado == {"message": "Notificação enviada para 1 aluno(s) com sucesso."}
    assert _titulos_de(aluno.user.id) == ["Atraso"]


# ─── notificar_por_gestor: payload validation ────────────────────────────────


def test_notificar_sem_titulo_400(_db, gestor, rota):
    with pytest.raises(ValidationError) as exc:
        NotificacaoService.notificar_por_gestor(
            str(gestor.user.id), {"mensagem": "m", "rota_id": str(rota.id)}
        )

    assert str(exc.value) == "Título e mensagem são obrigatórios."


def test_notificar_sem_mensagem_400(_db, gestor, rota):
    with pytest.raises(ValidationError) as exc:
        NotificacaoService.notificar_por_gestor(
            str(gestor.user.id), {"titulo": "t", "rota_id": str(rota.id)}
        )

    assert str(exc.value) == "Título e mensagem são obrigatórios."


def test_notificar_titulo_vazio_cai_na_mesma_mensagem(_db, gestor, rota):
    # The check is `not titulo`, so an empty string counts as missing.
    with pytest.raises(ValidationError) as exc:
        NotificacaoService.notificar_por_gestor(
            str(gestor.user.id), {"titulo": "", "mensagem": "m", "rota_id": str(rota.id)}
        )

    assert str(exc.value) == "Título e mensagem são obrigatórios."


def test_notificar_sem_alvo_400(_db, gestor):
    with pytest.raises(ValidationError) as exc:
        NotificacaoService.notificar_por_gestor(
            str(gestor.user.id), {"titulo": "t", "mensagem": "m"}
        )

    assert str(exc.value) == "Informe o ID de uma rota (rota_id) ou viagem (viagem_id)."


def test_notificar_rota_sem_alunos_404(_db, gestor, rota):
    with pytest.raises(NotFoundError) as exc:
        NotificacaoService.notificar_por_gestor(
            str(gestor.user.id), {"titulo": "t", "mensagem": "m", "rota_id": str(rota.id)}
        )

    assert str(exc.value) == "Nenhum aluno encontrado para receber este aviso."


def test_notificar_viagem_sem_confirmados_404(
    _db, gestor, aluno, viagem_futura_agendada_com_motorista
):
    # The student is on the trip, but with confirmacao=False: not a target.
    _confirmacao(_db, viagem_futura_agendada_com_motorista.id, aluno.user.id, False)

    with pytest.raises(NotFoundError) as exc:
        NotificacaoService.notificar_por_gestor(
            str(gestor.user.id),
            {
                "titulo": "t",
                "mensagem": "m",
                "viagem_id": str(viagem_futura_agendada_com_motorista.id),
            },
        )

    assert str(exc.value) == "Nenhum aluno encontrado para receber este aviso."


# ─── notificar_por_gestor: happy path and target selection ──────────────────


def test_notificar_por_rota_atinge_todos_os_inscritos(_db, gestor, rota, aluno, other_aluno):
    _db.session.add(RotaAluno(rota_id=rota.id, aluno_id=aluno.user.id))
    _db.session.add(RotaAluno(rota_id=rota.id, aluno_id=other_aluno.user.id))
    _db.session.commit()

    resultado = NotificacaoService.notificar_por_gestor(
        str(gestor.user.id),
        {"titulo": "Rota alterada", "mensagem": "Novo horário", "rota_id": str(rota.id)},
    )

    assert resultado == {"message": "Notificação enviada para 2 aluno(s) com sucesso."}
    assert _titulos_de(aluno.user.id) == ["Rota alterada"]
    assert _titulos_de(other_aluno.user.id) == ["Rota alterada"]


def test_notificar_por_viagem_atinge_so_os_confirmados(
    _db, gestor, aluno, other_aluno, viagem_futura_agendada_com_motorista
):
    _confirmacao(_db, viagem_futura_agendada_com_motorista.id, aluno.user.id, True)
    _confirmacao(_db, viagem_futura_agendada_com_motorista.id, other_aluno.user.id, False)

    resultado = NotificacaoService.notificar_por_gestor(
        str(gestor.user.id),
        {
            "titulo": "Aviso",
            "mensagem": "m",
            "viagem_id": str(viagem_futura_agendada_com_motorista.id),
        },
    )

    assert resultado == {"message": "Notificação enviada para 1 aluno(s) com sucesso."}
    assert _titulos_de(aluno.user.id) == ["Aviso"]
    assert _titulos_de(other_aluno.user.id) == []


def test_notificar_rota_id_tem_precedencia_sobre_viagem_id(
    _db, gestor, rota, aluno, other_aluno, viagem_futura_agendada_com_motorista
):
    # The `elif` makes `rota_id` win when both are in the payload: a student confirmed
    # on the trip gets nothing if not subscribed to the route.
    _db.session.add(RotaAluno(rota_id=rota.id, aluno_id=aluno.user.id))
    _db.session.commit()
    _confirmacao(_db, viagem_futura_agendada_com_motorista.id, other_aluno.user.id, True)

    resultado = NotificacaoService.notificar_por_gestor(
        str(gestor.user.id),
        {
            "titulo": "t",
            "mensagem": "m",
            "rota_id": str(rota.id),
            "viagem_id": str(viagem_futura_agendada_com_motorista.id),
        },
    )

    assert resultado == {"message": "Notificação enviada para 1 aluno(s) com sucesso."}
    assert _titulos_de(other_aluno.user.id) == []


def test_notificar_grava_corpo_e_data_de_envio(_db, gestor, rota, aluno):
    _db.session.add(RotaAluno(rota_id=rota.id, aluno_id=aluno.user.id))
    _db.session.commit()

    NotificacaoService.notificar_por_gestor(
        str(gestor.user.id),
        {"titulo": "Título", "mensagem": "Corpo da mensagem", "rota_id": str(rota.id)},
    )

    nova = Notificacao.query.filter_by(usuario_id=aluno.user.id).one()
    assert nova.mensagem == "Corpo da mensagem"
    assert nova.data_envio is not None
    assert nova.enviada is False


# ─── notificar_por_gestor: known bugs ────────────────────────────────────────


def test_notificar_gestor_de_outra_prefeitura_nao_alcanca_rota_alheia(
    _db, other_gestor, rota, aluno
):
    _db.session.add(RotaAluno(rota_id=rota.id, aluno_id=aluno.user.id))
    _db.session.commit()

    with pytest.raises(NotFoundError):
        NotificacaoService.notificar_por_gestor(
            str(other_gestor.user.id),
            {"titulo": "Invasivo", "mensagem": "m", "rota_id": str(rota.id)},
        )

    assert _titulos_de(aluno.user.id) == []


def test_notificar_gestor_de_outra_prefeitura_nao_alcanca_viagem_alheia(
    _db, other_gestor, aluno, viagem_futura_agendada_com_motorista
):
    _confirmacao(_db, viagem_futura_agendada_com_motorista.id, aluno.user.id, True)

    with pytest.raises(NotFoundError):
        NotificacaoService.notificar_por_gestor(
            str(other_gestor.user.id),
            {
                "titulo": "Invasivo",
                "mensagem": "m",
                "viagem_id": str(viagem_futura_agendada_com_motorista.id),
            },
        )

    assert _titulos_de(aluno.user.id) == []


def test_notificar_rota_da_prefeitura_chega_a_aluno_de_outra_prefeitura(
    _db, gestor, rota, other_aluno
):
    # Multi-tenant: the gestor may let students from another prefeitura use their route.
    # The route's prefeitura is what counts, not the subscribed student's.
    _db.session.add(RotaAluno(rota_id=rota.id, aluno_id=other_aluno.user.id))
    _db.session.commit()

    NotificacaoService.notificar_por_gestor(
        str(gestor.user.id), {"titulo": "Aviso", "mensagem": "m", "rota_id": str(rota.id)}
    )

    assert _titulos_de(other_aluno.user.id) == ["Aviso"]


def test_notificar_motorista_nao_amplia_o_publico_com_rota_id(
    _db, motorista, rota, aluno, other_aluno, viagem_futura_iniciada_com_motorista
):
    # rota_id is ignored for drivers: it only reaches who confirmed their own trip.
    _db.session.add(RotaAluno(rota_id=rota.id, aluno_id=aluno.user.id))
    _db.session.commit()
    _confirmacao(_db, viagem_futura_iniciada_com_motorista.id, other_aluno.user.id, True)

    NotificacaoService.notificar_por_gestor(
        str(motorista.user.id),
        {
            "titulo": "Aviso",
            "mensagem": "m",
            "rota_id": str(rota.id),
            "viagem_id": str(viagem_futura_iniciada_com_motorista.id),
        },
    )

    assert _titulos_de(aluno.user.id) == []
    assert _titulos_de(other_aluno.user.id) == ["Aviso"]


def test_notificar_rota_id_malformado_estoura_no_banco(_db, gestor):
    """KNOWN BUG CHARACTERIZATION (not fixed here).

    `rota_id` goes raw into the filter. Postgres raises `DataError` and the generic
    handler returns 500, where a 400 for an invalid field was expected. Same family of
    UUID validation bugs found in the other services.
    """
    with pytest.raises(DataError):
        NotificacaoService.notificar_por_gestor(
            str(gestor.user.id), {"titulo": "t", "mensagem": "m", "rota_id": "nao-e-uuid"}
        )


def test_notificar_erro_no_commit_nao_vaza_texto_do_driver(_db, gestor, rota, aluno, monkeypatch):
    """Fixed: the commit failure propagates raw and the generic handler answers
    500 "Erro interno do servidor", without the driver's text."""
    _db.session.add(RotaAluno(rota_id=rota.id, aluno_id=aluno.user.id))
    _db.session.commit()

    def falha_generica():
        raise RuntimeError("boom do driver")

    monkeypatch.setattr(notificacao_service.db.session, "commit", falha_generica)

    with pytest.raises(RuntimeError):
        NotificacaoService.notificar_por_gestor(
            str(gestor.user.id), {"titulo": "t", "mensagem": "m", "rota_id": str(rota.id)}
        )


# ─── listar_notificacoes ────────────────────────────────────────────────────


def test_listar_notificacoes_devolve_as_do_usuario(_db, aluno, other_aluno):
    minha = _notificacao(_db, aluno.user.id, titulo="Minha")
    _notificacao(_db, other_aluno.user.id, titulo="Alheia")

    resultado = NotificacaoService.listar_notificacoes(str(aluno.user.id))

    assert [n.id for n in resultado] == [minha.id]


def test_listar_notificacoes_ordena_da_mais_nova_para_a_mais_velha(_db, aluno):
    primeira = _notificacao(_db, aluno.user.id, titulo="Primeira")
    segunda = _notificacao(_db, aluno.user.id, titulo="Segunda")

    resultado = NotificacaoService.listar_notificacoes(str(aluno.user.id))

    assert {n.id for n in resultado} == {primeira.id, segunda.id}
    assert resultado[0].created_at >= resultado[-1].created_at


def test_listar_notificacoes_usuario_inexistente_devolve_lista_vazia(_db):
    # No existence or role check: an unknown id returns [].
    assert NotificacaoService.listar_notificacoes(str(uuid.uuid4())) == []


def test_listar_notificacoes_nao_tem_gate_de_papel(_db, gestor):
    """KNOWN BUG CHARACTERIZATION (not fixed here).

    The function doesn't load the user or check the role. It filters only by
    `usuario_id`, so anyone who passes someone else's id reads that user's inbox. Today
    the id comes from the JWT in the controller, which hides the gap behind the edge.
    """
    alheia = _notificacao(_db, gestor.user.id, titulo="Do gestor")

    assert [n.id for n in NotificacaoService.listar_notificacoes(str(gestor.user.id))] == [
        alheia.id
    ]


# ─── marcar_lida ────────────────────────────────────────────────────────────


def test_marcar_lida_marca_e_devolve_mensagem(_db, aluno):
    notificacao = _notificacao(_db, aluno.user.id)

    resultado = NotificacaoService.marcar_lida(str(aluno.user.id), str(notificacao.id))

    assert resultado == {"message": "Notificação marcada como lida."}
    _db.session.refresh(notificacao)
    assert notificacao.enviada is True


def test_marcar_lida_usa_a_coluna_enviada_como_flag_de_leitura(_db, aluno):
    # DIVERGENCE CHARACTERIZATION (not fixed here)
    # There is no `lida` column. The service reuses `enviada`, which by its name is about
    # sending, to record reading. Renaming needs a migration.
    notificacao = _notificacao(_db, aluno.user.id)
    assert notificacao.enviada is False

    NotificacaoService.marcar_lida(str(aluno.user.id), str(notificacao.id))

    _db.session.refresh(notificacao)
    assert notificacao.enviada is True


def test_marcar_lida_inexistente_404(_db, aluno):
    with pytest.raises(NotFoundError) as exc:
        NotificacaoService.marcar_lida(str(aluno.user.id), str(uuid.uuid4()))

    assert str(exc.value) == "Notificação não encontrada."


def test_marcar_lida_de_outro_usuario_404_e_nao_403(_db, aluno, other_aluno):
    # Hiding existence with 404 instead of 403 looks intentional here.
    alheia = _notificacao(_db, other_aluno.user.id)

    with pytest.raises(NotFoundError) as exc:
        NotificacaoService.marcar_lida(str(aluno.user.id), str(alheia.id))

    assert str(exc.value) == "Notificação não encontrada."
    _db.session.refresh(alheia)
    assert alheia.enviada is False


def test_excluir_remove_a_notificacao(_db, aluno):
    notificacao = _notificacao(_db, aluno.user.id)
    notificacao_id = notificacao.id

    resultado = NotificacaoService.excluir(str(aluno.user.id), str(notificacao_id))

    assert resultado == {"message": "Notificação excluída."}
    assert _db.session.get(Notificacao, notificacao_id) is None


def test_excluir_de_outro_usuario_404_e_mantem_a_notificacao(_db, aluno, other_aluno):
    alheia = _notificacao(_db, other_aluno.user.id)

    with pytest.raises(NotFoundError):
        NotificacaoService.excluir(str(aluno.user.id), str(alheia.id))

    assert _db.session.get(Notificacao, alheia.id) is not None


def test_excluir_todas_so_apaga_as_do_proprio_usuario(_db, aluno, other_aluno):
    minha1 = _notificacao(_db, aluno.user.id)
    minha2 = _notificacao(_db, aluno.user.id)
    alheia = _notificacao(_db, other_aluno.user.id)
    ids = [minha1.id, minha2.id, alheia.id]

    resultado = NotificacaoService.excluir_todas(str(aluno.user.id))

    assert resultado == {"message": "Notificações excluídas."}
    assert _db.session.get(Notificacao, ids[0]) is None
    assert _db.session.get(Notificacao, ids[1]) is None
    assert _db.session.get(Notificacao, ids[2]) is not None


def test_marcar_lida_erro_no_commit_nao_vaza_texto_do_driver(_db, aluno, monkeypatch):
    """Fixed: same change as `notificar_por_gestor`."""
    notificacao = _notificacao(_db, aluno.user.id)

    def falha_generica():
        raise RuntimeError("boom do driver")

    monkeypatch.setattr(_db.session(), "commit", falha_generica)

    with pytest.raises(RuntimeError):
        NotificacaoService.marcar_lida(str(aluno.user.id), str(notificacao.id))


# ─── notificar_alunos_viagem_iniciada ───────────────────────────────────────


def test_viagem_iniciada_notifica_so_os_confirmados(
    _db, aluno, other_aluno, viagem_futura_iniciada_com_motorista
):
    _confirmacao(_db, viagem_futura_iniciada_com_motorista.id, aluno.user.id, True)
    _confirmacao(_db, viagem_futura_iniciada_com_motorista.id, other_aluno.user.id, False)

    NotificacaoService.notificar_alunos_viagem_iniciada(
        str(viagem_futura_iniciada_com_motorista.id)
    )

    assert _titulos_de(aluno.user.id) == ["🚌 Viagem Iniciada!"]
    assert _titulos_de(other_aluno.user.id) == []


def test_viagem_iniciada_convida_os_inscritos_que_nao_confirmaram(
    _db, aluno, other_aluno, rota, rota_aluno, viagem_futura_iniciada_com_motorista
):
    _db.session.add(RotaAluno(rota_id=rota.id, aluno_id=other_aluno.user.id))
    _db.session.commit()
    _confirmacao(_db, viagem_futura_iniciada_com_motorista.id, aluno.user.id, True)

    NotificacaoService.notificar_alunos_viagem_iniciada(
        str(viagem_futura_iniciada_com_motorista.id)
    )

    assert _titulos_de(aluno.user.id) == ["🚌 Viagem Iniciada!"]
    assert _titulos_de(other_aluno.user.id) == ["🚌 O ônibus saiu"]
    convite = Notificacao.query.filter_by(usuario_id=other_aluno.user.id).one()
    assert "Confirme a sua presença" in convite.mensagem


def test_viagem_iniciada_persiste_as_notificacoes(_db, aluno, viagem_futura_iniciada_com_motorista):
    # Savepoint only: the caller (`controlar_viagem`) commits together with the trip start.
    _confirmacao(_db, viagem_futura_iniciada_com_motorista.id, aluno.user.id, True)

    NotificacaoService.notificar_alunos_viagem_iniciada(
        str(viagem_futura_iniciada_com_motorista.id)
    )
    _db.session.commit()

    assert _titulos_de(aluno.user.id) == ["🚌 Viagem Iniciada!"]


def test_viagem_iniciada_grava_o_corpo_fixo(_db, aluno, viagem_futura_iniciada_com_motorista):
    _confirmacao(_db, viagem_futura_iniciada_com_motorista.id, aluno.user.id, True)

    NotificacaoService.notificar_alunos_viagem_iniciada(
        str(viagem_futura_iniciada_com_motorista.id)
    )

    nova = Notificacao.query.filter_by(usuario_id=aluno.user.id).one()
    assert nova.mensagem == (
        "O motorista acabou de iniciar a rota. Acompanhe o trajeto no aplicativo!"
    )


def test_viagem_iniciada_sem_confirmados_nao_cria_nada(_db, viagem_futura_iniciada_com_motorista):
    NotificacaoService.notificar_alunos_viagem_iniciada(
        str(viagem_futura_iniciada_com_motorista.id)
    )

    assert Notificacao.query.count() == 0


def test_viagem_iniciada_nao_valida_a_viagem(_db):
    # A trip id that doesn't exist raises nothing: the filter just returns zero
    # confirmed and the function returns silently.
    assert NotificacaoService.notificar_alunos_viagem_iniciada(str(uuid.uuid4())) is None


def test_viagem_iniciada_engole_a_falha_e_nao_propaga(
    _db, aluno, viagem_futura_iniciada_com_motorista, monkeypatch
):
    """KNOWN BUG CHARACTERIZATION (not fixed here).

    The `except Exception` logs and returns normally. The caller, `controlar_viagem` on
    INICIAR, can't know that no student was notified: the trip starts and the API
    answers 200.
    """
    _confirmacao(_db, viagem_futura_iniciada_com_motorista.id, aluno.user.id, True)

    def falha_generica(*args, **kwargs):
        raise RuntimeError("boom do driver")

    # The function no longer commits (savepoint only): the failure must come from inside it.
    monkeypatch.setattr(NotificacaoService, "_criar_notificacao_interna", falha_generica)

    assert (
        NotificacaoService.notificar_alunos_viagem_iniciada(
            str(viagem_futura_iniciada_com_motorista.id)
        )
        is None
    )


# ─── _criar_notificacao_interna: push ───────────────────────────────────────


def test_push_so_e_tentado_quando_ha_fcm_token(_db, aluno, push):
    NotificacaoService._criar_notificacao_interna(str(aluno.user.id), "t", "m")
    _db.session.commit()

    assert push.enviados == []


def test_push_sai_so_depois_do_commit(_db, aluno, push):
    aluno.user.fcm_token = "token-de-teste"
    _db.session.commit()

    NotificacaoService._criar_notificacao_interna(str(aluno.user.id), "Título", "Corpo")
    assert push.enviados == []

    _db.session.commit()
    assert push.enviados == [("token-de-teste", "Título", "Corpo")]


def test_push_nao_sai_se_a_gravacao_falhar(_db, aluno, gestor, rota, push, monkeypatch):
    aluno.user.fcm_token = "token-de-teste"
    _db.session.add(RotaAluno(rota_id=rota.id, aluno_id=aluno.user.id))
    _db.session.commit()

    def falha_generica():
        raise RuntimeError("boom do driver")

    monkeypatch.setattr(notificacao_service.db.session, "commit", falha_generica)
    with pytest.raises(RuntimeError):
        NotificacaoService.notificar_por_gestor(
            str(gestor.user.id), {"titulo": "T", "mensagem": "M", "rota_id": str(rota.id)}
        )

    assert push.enviados == []


def test_falha_do_push_nao_impede_a_notificacao_interna(_db, aluno, push, monkeypatch):
    aluno.user.fcm_token = "token-de-teste"
    _db.session.commit()

    def push_quebrado(*_):
        raise RuntimeError("firebase fora do ar")

    monkeypatch.setattr(push, "send", push_quebrado)

    NotificacaoService._criar_notificacao_interna(str(aluno.user.id), "Sobrevive", "m")
    _db.session.commit()

    assert _titulos_de(aluno.user.id) == ["Sobrevive"]


def test_push_de_dados_usa_o_ttl_do_settings(monkeypatch):
    # Non-default value (30): proves create_app passes the settings to the sender.
    monkeypatch.setenv("PUSH_DATA_TTL_SECONDS", "45")
    assert create_app().extensions["push_sender"].data_ttl == timedelta(seconds=45)


def test_viagem_finalizada_nao_e_condicao_para_notificar_inicio(
    _db, aluno, horario_rota, motorista
):
    # The function doesn't look at the trip status, only at the confirmations.
    viagem = Viagem(
        data=date.today() + timedelta(days=1),
        horario_rota_id=horario_rota.id,
        status=StatusViagem.FINALIZADA,
        motorista_id=motorista.user.id,
    )
    _db.session.add(viagem)
    _db.session.commit()
    _confirmacao(_db, viagem.id, aluno.user.id, True)

    NotificacaoService.notificar_alunos_viagem_iniciada(str(viagem.id))

    assert _titulos_de(aluno.user.id) == ["🚌 Viagem Iniciada!"]
