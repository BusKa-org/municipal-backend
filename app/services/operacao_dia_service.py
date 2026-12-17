"""Operação do dia no painel do gestor: os números e as pendências."""

from datetime import date, datetime
from typing import Any

from sqlalchemy import func, select

from app.core.authz import get_gestor_or_403
from app.core.exceptions import NotFoundError
from app.models.base import db
from app.models.enum import StatusOcorrencia, StatusViagem, UserStatus
from app.models.ocorrencia import Ocorrencia
from app.models.onibus import Onibus
from app.models.rota import HorarioRota, Rota
from app.models.user import Aluno, Motorista
from app.models.viagem import AlunosConfirmados, Viagem
from app.services import painel_gestor_service, painel_indicadores, viagens_service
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


def onibus_em_andamento(gestor_id: str) -> dict[str, Any]:
    """Onde está cada ônibus com viagem em andamento. Sem posição, `latitude` vem nula."""
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    viagens = (
        db.session.query(
            Viagem.id,
            Viagem.motorista_lat,
            Viagem.motorista_lon,
            Viagem.motorista_gps_hora,
            HorarioRota.horario_saida,
            HorarioRota.sentido,
            Rota.nome.label("rota"),
            Motorista.nome.label("motorista"),
            Onibus.placa,
        )
        .join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .join(Rota, HorarioRota.rota_id == Rota.id)
        .outerjoin(Motorista, Viagem.motorista_id == Motorista.id)
        .outerjoin(Onibus, Viagem.veiculo_id == Onibus.id)
        .filter(Rota.prefeitura_id == prefeitura_id, Viagem.status == StatusViagem.EM_ANDAMENTO)
        .order_by(Rota.nome, HorarioRota.horario_saida, Viagem.id)
    )
    itens = []
    for viagem in viagens:
        hora = viagem.motorista_gps_hora
        itens.append(
            {
                "id": str(viagem.id),
                "rota": viagem.rota,
                "horario": viagem.horario_saida.strftime("%H:%M"),
                "sentido": viagem.sentido.value,
                "motorista": viagem.motorista,
                "placa": viagem.placa,
                "latitude": viagem.motorista_lat,
                "longitude": viagem.motorista_lon,
                "atualizado_em": hora.isoformat() if hora else None,
            }
        )
    return {"items": itens, "total": len(itens)}


def mapa_da_viagem(gestor_id: str, viagem_id: str) -> dict[str, Any]:
    """Paradas e posição do ônibus de uma viagem, para acompanhar de perto."""
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    viagem = (
        Viagem.query.join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .join(Rota, HorarioRota.rota_id == Rota.id)
        .filter(Viagem.id == viagem_id, Rota.prefeitura_id == prefeitura_id)
        .first()
    )
    if viagem is None:
        raise NotFoundError("Viagem não encontrada")
    if viagem.status == StatusViagem.EM_ANDAMENTO:
        viagens_service.marcar_observador(viagem)
    mapa = painel_indicadores.mapa([viagem])
    assert mapa is not None  # só é None para uma lista vazia
    return mapa
