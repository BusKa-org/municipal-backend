"""Route with more than one departure a day: the manual trip picks the schedule by `horario_rota_id`."""

from datetime import date, time, timedelta

import pytest
from buska_core.exceptions import NotFoundError, ValidationError

from app.services.viagens_service import gerar_viagem
from tests.factories.rota_factory import RotaFactory
from tests.integration.test_viagens_service_characterization import _horario_operando_em

pytestmark = pytest.mark.integration


def _gerar(gestor, rota, data, **extra):
    return gerar_viagem(str(gestor.user.id), {"rota_id": str(rota.id), "data": data, **extra})


def test_varios_horarios_no_dia_sem_horario_rota_id_lista_as_opcoes(_db, gestor, rota):
    amanha = date.today() + timedelta(days=1)
    tarde = _horario_operando_em(_db, rota, amanha, hora=time(17, 0))
    cedo = _horario_operando_em(_db, rota, amanha, hora=time(7, 0))

    with pytest.raises(ValidationError) as exc:
        _gerar(gestor, rota, amanha)

    assert [h["id"] for h in exc.value.details["horarios"]] == [str(cedo.id), str(tarde.id)]


def test_horario_rota_id_gera_a_segunda_saida_do_dia(_db, gestor, rota):
    amanha = date.today() + timedelta(days=1)
    _horario_operando_em(_db, rota, amanha, hora=time(7, 0))
    tarde = _horario_operando_em(_db, rota, amanha, hora=time(17, 0))

    nova = _gerar(gestor, rota, amanha, horario_rota_id=tarde.id)

    assert nova.horario_rota_id == tarde.id


def test_horario_rota_id_de_outra_rota_ou_de_outro_dia_e_recusado(_db, gestor, prefeitura, rota):
    amanha = date.today() + timedelta(days=1)
    outra = RotaFactory(
        prefeitura_id=prefeitura.id, motorista_padrao_id=None, veiculo_padrao_id=None
    )
    _db.session.add(outra)
    _db.session.commit()
    de_outra_rota = _horario_operando_em(_db, outra, amanha)
    de_outro_dia = _horario_operando_em(_db, rota, amanha + timedelta(days=1))

    with pytest.raises(NotFoundError):
        _gerar(gestor, rota, amanha, horario_rota_id=de_outra_rota.id)
    with pytest.raises(ValidationError, match="não opera"):
        _gerar(gestor, rota, amanha, horario_rota_id=de_outro_dia.id)
