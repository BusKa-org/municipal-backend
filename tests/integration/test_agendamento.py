"""Integration tests for the batch trip generator."""

import pytest

from app.models.enum import StatusViagem
from app.models.viagem import Viagem
from app.services.viagens_service import gerar_viagens_periodo


@pytest.mark.integration
def test_gerar_viagens_periodo_cria_viagens_corretamente(
    gestor, prefeitura, rota, horario_rota, dia_operacao, dia_operacao_quarta
):
    """The core function creates trips only on the right weekdays and doesn't duplicate
    them when called more than once.
    """
    gerar_viagens_periodo(gestor_id=str(gestor.user.id), dias_futuros=14)

    viagens_criadas = Viagem.query.filter_by(horario_rota_id=horario_rota.id).all()

    assert len(viagens_criadas) == 4

    for viagem in viagens_criadas:
        assert viagem.status == StatusViagem.AGENDADA
        assert viagem.horario_rota_id == horario_rota.id
        assert viagem.data.weekday() in [0, 2]

    gerar_viagens_periodo(gestor_id=str(gestor.user.id), dias_futuros=14)

    viagens_apos_segunda_execucao = Viagem.query.filter_by(horario_rota_id=horario_rota.id).count()
    assert viagens_apos_segunda_execucao == 4, "A função gerou viagens duplicadas!"
