"""A trip is only created (or changes driver/bus) when both can do it on that day and time."""

import threading
from datetime import date, time, timedelta

import pytest
from buska_core.exceptions import ConflictError, ValidationError

from app.models.base import db
from app.models.enum import StatusViagem, UserStatus
from app.models.viagem import Viagem
from app.services.rotas_service import update_rota
from app.services.viagens_service import (
    controlar_viagem,
    gerar_viagem,
    gerar_viagens_em_lote,
    travar_onibus_e_motoristas,
)
from tests.factories.onibus_factory import OnibusFactory
from tests.factories.rota_factory import RotaFactory
from tests.factories.user_factory import MotoristaFactory
from tests.integration.test_viagens_service_characterization import _horario_operando_em

pytestmark = pytest.mark.integration


def _outra_rota(_db, prefeitura, motorista_id, onibus_id=None):
    if onibus_id is None:
        onibus = OnibusFactory(prefeitura_id=prefeitura.id)
        _db.session.add(onibus)
        _db.session.flush()
        onibus_id = onibus.id
    r = RotaFactory(
        prefeitura_id=prefeitura.id, motorista_padrao_id=motorista_id, veiculo_padrao_id=onibus_id
    )
    _db.session.add(r)
    _db.session.commit()
    return r


def _amanha():
    return date.today() + timedelta(days=1)


def _gerar(gestor, rota, data=None, **extra):
    data = data or _amanha()
    return gerar_viagem(str(gestor.user.id), {"rota_id": str(rota.id), "data": data, **extra})


def test_gerar_viagem_recusa_motorista_desativado(_db, gestor, rota, motorista):
    _horario_operando_em(_db, rota, _amanha())
    motorista.user.status = UserStatus.DISABLED
    _db.session.commit()

    with pytest.raises(ValidationError, match="Motorista desativado"):
        _gerar(gestor, rota)


def test_gerar_viagem_recusa_motorista_ja_ocupado_no_mesmo_horario(
    _db, gestor, prefeitura, rota, motorista
):
    outra = _outra_rota(_db, prefeitura, motorista.user.id)
    _horario_operando_em(_db, rota, _amanha())
    _horario_operando_em(_db, outra, _amanha())
    _gerar(gestor, outra)

    with pytest.raises(ConflictError, match="O motorista já tem viagem"):
        _gerar(gestor, rota)


def test_gerar_viagem_recusa_onibus_ja_ocupado_no_mesmo_horario(
    _db, gestor, prefeitura, rota, onibus
):
    outro_motorista = MotoristaFactory(prefeitura_id=prefeitura.id)
    _db.session.add(outro_motorista)
    _db.session.flush()
    outra = _outra_rota(_db, prefeitura, outro_motorista.id, onibus.id)
    _horario_operando_em(_db, rota, _amanha())
    _horario_operando_em(_db, outra, _amanha())
    _gerar(gestor, outra)

    with pytest.raises(ConflictError, match="O ônibus já tem viagem"):
        _gerar(gestor, rota)


def test_gerar_viagem_recusa_data_passada(_db, gestor, rota):
    ontem = date.today() - timedelta(days=1)
    _horario_operando_em(_db, rota, ontem)

    with pytest.raises(ValidationError, match="data passada"):
        _gerar(gestor, rota, ontem)


def test_gerar_viagem_recusa_rota_sem_onibus(_db, gestor, rota):
    rota.veiculo_padrao_id = None
    _db.session.commit()
    _horario_operando_em(_db, rota, _amanha())

    with pytest.raises(ValidationError, match="precisa de ônibus"):
        _gerar(gestor, rota)


def test_lote_pula_e_relata_viagem_impossivel_sem_derrubar_as_outras(
    _db, gestor, prefeitura, rota, motorista
):
    ocupada = _outra_rota(_db, prefeitura, motorista.user.id)
    sem_onibus = _outra_rota(_db, prefeitura, None)
    sem_onibus.veiculo_padrao_id = None
    _db.session.commit()
    for r in (rota, ocupada, sem_onibus):
        _horario_operando_em(_db, r, _amanha())

    relatorio = gerar_viagens_em_lote(str(gestor.user.id), _amanha())

    assert relatorio["viagens_criadas"] == 1
    assert Viagem.query.filter_by(data=_amanha()).count() == 1
    puladas = [d for d in relatorio["detalhes"] if d.startswith("Viagem pulada")]
    assert len(puladas) == 2
    assert any("já tem viagem" in d for d in puladas)
    assert any("precisa de ônibus" in d for d in puladas)


def test_update_rota_recusa_trocar_para_motorista_ocupado_no_mesmo_horario(
    _db, gestor, prefeitura, rota, motorista
):
    outro_motorista = MotoristaFactory(prefeitura_id=prefeitura.id)
    _db.session.add(outro_motorista)
    _db.session.flush()
    outra = _outra_rota(_db, prefeitura, outro_motorista.id)
    _horario_operando_em(_db, rota, _amanha())
    _horario_operando_em(_db, outra, _amanha())
    _gerar(gestor, rota)
    _gerar(gestor, outra)

    with pytest.raises(ConflictError, match="O motorista já tem viagem"):
        update_rota(
            str(gestor.user.id), str(outra.id), {"motorista_padrao_id": str(motorista.user.id)}
        )


def test_update_rota_gera_viagens_quando_a_rota_ganha_onibus(_db, gestor, rota, onibus):
    rota.veiculo_padrao_id = None
    _db.session.commit()
    amanha = _amanha()
    _horario_operando_em(_db, rota, amanha)

    update_rota(str(gestor.user.id), str(rota.id), {"veiculo_padrao_id": str(onibus.id)})

    assert Viagem.query.filter_by(data=amanha, veiculo_id=onibus.id).count() == 1


# The trip holds the driver and bus from departure to departure + duration (default 60 min).


@pytest.mark.parametrize("hora, choca", [(time(8, 0), True), (time(8, 30), False)])
def test_gerar_viagem_recusa_motorista_em_viagem_que_ainda_nao_acabou(
    _db, gestor, prefeitura, rota, motorista, hora, choca
):
    outra = _outra_rota(_db, prefeitura, motorista.user.id)
    _horario_operando_em(_db, outra, _amanha(), hora=time(7, 30))
    _horario_operando_em(_db, rota, _amanha(), hora=hora)
    _gerar(gestor, outra)

    if choca:
        with pytest.raises(ConflictError, match="O motorista já tem viagem .* das 07:30 às 08:30"):
            _gerar(gestor, rota)
    else:
        _gerar(gestor, rota)


def test_duracao_estimada_da_rota_vale_no_lugar_do_padrao(_db, gestor, prefeitura, rota, motorista):
    outra = _outra_rota(_db, prefeitura, motorista.user.id)
    outra.duracao_estimada_minutos = 120
    _db.session.commit()
    _horario_operando_em(_db, outra, _amanha(), hora=time(7, 0))
    _horario_operando_em(_db, rota, _amanha(), hora=time(8, 30))
    _gerar(gestor, outra)

    with pytest.raises(ConflictError, match="das 07:00 às 09:00"):
        _gerar(gestor, rota)


def test_viagem_que_cruza_a_meia_noite_ocupa_o_dia_seguinte(
    _db, gestor, prefeitura, rota, motorista
):
    depois = _amanha() + timedelta(days=1)
    outra = _outra_rota(_db, prefeitura, motorista.user.id)
    _horario_operando_em(_db, outra, _amanha(), hora=time(23, 30))
    _horario_operando_em(_db, rota, depois, hora=time(0, 10))
    _gerar(gestor, outra)

    with pytest.raises(ConflictError, match="O motorista já tem viagem"):
        _gerar(gestor, rota, depois)


@pytest.mark.parametrize("status", [StatusViagem.CANCELADA, StatusViagem.FINALIZADA])
def test_viagem_cancelada_ou_finalizada_nao_ocupa(_db, gestor, prefeitura, rota, motorista, status):
    outra = _outra_rota(_db, prefeitura, motorista.user.id)
    _horario_operando_em(_db, outra, _amanha())
    _horario_operando_em(_db, rota, _amanha())
    _gerar(gestor, outra).status = status
    _db.session.commit()

    _gerar(gestor, rota)


def test_update_rota_recusa_aumentar_duracao_que_sobrepoe_a_proxima_viagem(
    _db, gestor, prefeitura, rota, motorista
):
    outra = _outra_rota(_db, prefeitura, motorista.user.id)
    _horario_operando_em(_db, rota, _amanha(), hora=time(7, 0))
    _horario_operando_em(_db, outra, _amanha(), hora=time(8, 0))
    _gerar(gestor, rota)
    _gerar(gestor, outra)

    with pytest.raises(ConflictError, match="O motorista já tem viagem"):
        update_rota(str(gestor.user.id), str(rota.id), {"duracao_estimada_minutos": 90})


def test_update_so_da_duracao_nao_reavalia_motorista_desativado(_db, gestor, rota, motorista):
    _horario_operando_em(_db, rota, _amanha())
    _gerar(gestor, rota)
    motorista.user.status = UserStatus.DISABLED
    _db.session.commit()

    update_rota(str(gestor.user.id), str(rota.id), {"duracao_estimada_minutos": 90})

    assert rota.duracao_estimada_minutos == 90


def _em_andamento_e_agendada_hoje(_db, prefeitura, rota, motorista_id, onibus_id=None):
    outra = _outra_rota(_db, prefeitura, motorista_id, onibus_id)
    hoje = date.today()
    h_outra = _horario_operando_em(_db, outra, hoje, hora=time(6, 0))
    h_rota = _horario_operando_em(_db, rota, hoje, hora=time(9, 0))
    _db.session.add(
        Viagem(
            data=hoje,
            horario_rota_id=h_outra.id,
            motorista_id=outra.motorista_padrao_id,
            veiculo_id=outra.veiculo_padrao_id,
            status=StatusViagem.EM_ANDAMENTO,
        )
    )
    agendada = Viagem(
        data=hoje,
        horario_rota_id=h_rota.id,
        motorista_id=rota.motorista_padrao_id,
        veiculo_id=rota.veiculo_padrao_id,
        status=StatusViagem.AGENDADA,
    )
    _db.session.add(agendada)
    _db.session.commit()
    return agendada


def test_iniciar_recusa_motorista_ja_em_viagem_em_andamento(
    _db, gestor, prefeitura, rota, motorista
):
    agendada = _em_andamento_e_agendada_hoje(_db, prefeitura, rota, motorista.user.id)

    with pytest.raises(ConflictError, match="O motorista já está em outra viagem em andamento"):
        controlar_viagem(str(gestor.user.id), str(agendada.id), {"acao": "INICIAR"})


def test_iniciar_recusa_onibus_ja_em_viagem_em_andamento(_db, gestor, prefeitura, rota, onibus):
    outro_motorista = MotoristaFactory(prefeitura_id=prefeitura.id)
    _db.session.add(outro_motorista)
    _db.session.commit()
    agendada = _em_andamento_e_agendada_hoje(_db, prefeitura, rota, outro_motorista.id, onibus.id)

    with pytest.raises(ConflictError, match="O ônibus já está em outra viagem em andamento"):
        controlar_viagem(str(gestor.user.id), str(agendada.id), {"acao": "INICIAR"})


def test_retomar_cancelada_recusa_quando_outra_viagem_ocupou_o_horario(
    _db, gestor, prefeitura, rota, motorista
):
    hoje = date.today()
    h_rota = _horario_operando_em(_db, rota, hoje, hora=time(23, 0))
    cancelada = Viagem(
        data=hoje,
        horario_rota_id=h_rota.id,
        motorista_id=rota.motorista_padrao_id,
        veiculo_id=rota.veiculo_padrao_id,
        status=StatusViagem.CANCELADA,
    )
    _db.session.add(cancelada)
    _db.session.commit()
    outra = _outra_rota(_db, prefeitura, motorista.user.id)
    _horario_operando_em(_db, outra, hoje, hora=time(23, 30))
    _gerar(gestor, outra, hoje)

    with pytest.raises(ConflictError, match="O motorista já tem viagem"):
        controlar_viagem(str(gestor.user.id), str(cancelada.id), {"acao": "INICIAR"})


def test_geracao_concorrente_espera_a_trava_e_ve_a_viagem_da_outra(
    app, _db, gestor, prefeitura, rota, motorista
):
    outra = _outra_rota(_db, prefeitura, motorista.user.id)
    h_outra = _horario_operando_em(_db, outra, _amanha())
    _horario_operando_em(_db, rota, _amanha())
    gestor_id, rota_id = str(gestor.user.id), str(rota.id)

    # This session locks the driver and writes the trip without committing yet.
    travar_onibus_e_motoristas([outra.veiculo_padrao_id], [motorista.user.id])
    _db.session.add(
        Viagem(
            data=_amanha(),
            horario_rota_id=h_outra.id,
            motorista_id=motorista.user.id,
            veiculo_id=outra.veiculo_padrao_id,
        )
    )
    _db.session.flush()

    resultado: list = []

    def gerar_em_outra_sessao():
        with app.app_context():
            try:
                gerar_viagem(gestor_id, {"rota_id": rota_id, "data": _amanha()})
                resultado.append("criou")
            except ConflictError as e:
                resultado.append(e)
            finally:
                db.session.remove()

    concorrente = threading.Thread(target=gerar_em_outra_sessao)
    concorrente.start()
    concorrente.join(timeout=1)
    assert concorrente.is_alive(), "a segunda geração devia esperar a trava do motorista"

    _db.session.commit()
    concorrente.join(timeout=10)

    assert not concorrente.is_alive()
    assert len(resultado) == 1 and isinstance(resultado[0], ConflictError)
    assert "O motorista já tem viagem" in resultado[0].message
