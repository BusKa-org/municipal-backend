"""Viagem só nasce (ou troca de motorista/ônibus) quando os dois podem fazê-la naquele dia e hora."""

from datetime import date, timedelta

import pytest
from buska_core.exceptions import ConflictError, ValidationError

from app.models.enum import UserStatus
from app.models.viagem import Viagem
from app.services.rotas_service import update_rota
from app.services.viagens_service import gerar_viagem, gerar_viagens_em_lote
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
