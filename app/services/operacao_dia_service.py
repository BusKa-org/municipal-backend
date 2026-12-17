"""Operação do dia no painel do gestor: os números e as pendências."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select

from app.core.authz import get_gestor_or_403
from app.models.base import db
from app.models.enum import StatusOcorrencia, StatusViagem, UserStatus
from app.models.ocorrencia import Ocorrencia
from app.models.onibus import Onibus
from app.models.rota import HorarioRota, Rota
from app.models.user import Aluno
from app.models.viagem import AlunosConfirmados, Viagem
from app.services import painel_gestor_service
from app.services.painel_gestor_service import FUSO


def _viagens_do_dia(prefeitura_id: Any, dia: date) -> Any:
    confirmados = (
        select(func.count())
        .where(AlunosConfirmados.viagem_id == Viagem.id, AlunosConfirmados.confirmacao.is_(True))
        .scalar_subquery()
    )
    return (
        db.session.query(
            Viagem.status,
            Viagem.motorista_id,
            Viagem.inicio_real,
            HorarioRota.horario_saida,
            Onibus.capacidade,
            confirmados.label("confirmados"),
        )
        .join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .join(Rota, HorarioRota.rota_id == Rota.id)
        .outerjoin(Onibus, Viagem.veiculo_id == Onibus.id)
        .filter(Rota.prefeitura_id == prefeitura_id, Viagem.data == dia)
    )


def resumo(gestor_id: str) -> dict[str, Any]:
    """Números e pendências de hoje. Viagem cancelada só entra na contagem por situação."""
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    hoje = painel_gestor_service.hoje()
    tolerancia = painel_gestor_service.tolerancia_de_saida(prefeitura_id)
    por_status = dict.fromkeys(StatusViagem, 0)
    total = confirmados = 0
    lugares = confirmados_com_lugar = 0
    iniciadas = no_horario = 0
    sem_motorista = 0
    for viagem in _viagens_do_dia(prefeitura_id, hoje):
        total += 1
        por_status[viagem.status] += 1
        if viagem.status == StatusViagem.CANCELADA:
            continue
        confirmados += viagem.confirmados
        # Sem veículo não há lugares: a viagem fica fora da ocupação.
        if viagem.capacidade:
            lugares += viagem.capacidade
            confirmados_com_lugar += viagem.confirmados
        if viagem.motorista_id is None:
            if viagem.status == StatusViagem.AGENDADA:
                sem_motorista += 1
            # Sem motorista, o início é quando o primeiro aluno compartilha, e não a saída.
            continue
        if viagem.inicio_real is not None:
            iniciadas += 1
            saida = datetime.combine(hoje, viagem.horario_saida, tzinfo=FUSO)
            if viagem.inicio_real <= saida + tolerancia:
                no_horario += 1

    ocorrencias = (
        painel_gestor_service.consulta_de_ocorrencias(prefeitura_id, Ocorrencia.id)
        .filter(Ocorrencia.status == StatusOcorrencia.ABERTA)
        .count()
    )
    cadastros = Aluno.query.filter_by(
        prefeitura_id=prefeitura_id, status=UserStatus.PENDING_APPROVAL
    ).count()
    return {
        "data": hoje.isoformat(),
        "viagens": total,
        "agendadas": por_status[StatusViagem.AGENDADA],
        "em_andamento": por_status[StatusViagem.EM_ANDAMENTO],
        "finalizadas": por_status[StatusViagem.FINALIZADA],
        "canceladas": por_status[StatusViagem.CANCELADA],
        "confirmados": confirmados,
        "lugares": lugares,
        "confirmados_com_lugar": confirmados_com_lugar,
        "iniciadas": iniciadas,
        "no_horario": no_horario,
        "viagens_sem_motorista": sem_motorista,
        "ocorrencias_abertas": ocorrencias,
        "cadastros_em_analise": cadastros,
    }
