"""Operação do dia no painel do gestor: os números, as pendências e as viagens."""

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, or_, select

from app.core.authz import get_gestor_or_403
from app.models.base import db
from app.models.enum import StatusOcorrencia, StatusViagem, UserStatus
from app.models.ocorrencia import Ocorrencia
from app.models.onibus import Onibus
from app.models.rota import HorarioRota, Rota
from app.models.user import Aluno, Motorista, User
from app.models.viagem import AlunosConfirmados, Viagem

FUSO = ZoneInfo("America/Sao_Paulo")
TOLERANCIA_DE_SAIDA = timedelta(minutes=10)


def _hoje() -> date:
    return datetime.now(FUSO).date()


def _viagens_do_dia(prefeitura_id: Any, dia: date) -> Any:
    """Uma linha por viagem das rotas da prefeitura, já com o total de confirmados."""
    confirmados = (
        select(func.count())
        .where(AlunosConfirmados.viagem_id == Viagem.id, AlunosConfirmados.confirmacao.is_(True))
        .scalar_subquery()
    )
    return (
        db.session.query(
            Viagem.id,
            Viagem.status,
            Viagem.motorista_id,
            Viagem.inicio_real,
            HorarioRota.horario_saida,
            HorarioRota.sentido,
            Rota.nome.label("rota"),
            Motorista.nome.label("motorista"),
            Onibus.placa,
            Onibus.capacidade,
            confirmados.label("confirmados"),
        )
        .join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .join(Rota, HorarioRota.rota_id == Rota.id)
        .outerjoin(Motorista, Viagem.motorista_id == Motorista.id)
        .outerjoin(Onibus, Viagem.veiculo_id == Onibus.id)
        .filter(Rota.prefeitura_id == prefeitura_id, Viagem.data == dia)
    )


def resumo(gestor_id: str) -> dict[str, Any]:
    """Números e pendências de hoje. Viagem cancelada só entra na contagem por situação."""
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    hoje = _hoje()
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
            if viagem.inicio_real <= saida + TOLERANCIA_DE_SAIDA:
                no_horario += 1

    ocorrencias = (
        db.session.query(Ocorrencia.id)
        .join(User, Ocorrencia.autor_id == User.id)
        .filter(User.prefeitura_id == prefeitura_id, Ocorrencia.status == StatusOcorrencia.ABERTA)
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


def viagens(gestor_id: str, filtros: dict[str, Any]) -> dict[str, Any]:
    """Viagens de hoje, por página: as em andamento primeiro, depois as que ainda vão sair."""
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    consulta = _viagens_do_dia(prefeitura_id, _hoje())
    if filtros["status"]:
        consulta = consulta.filter(Viagem.status == filtros["status"])
    if filtros["q"]:
        consulta = consulta.filter(
            or_(
                Rota.nome.icontains(filtros["q"], autoescape=True),
                Motorista.nome.icontains(filtros["q"], autoescape=True),
            )
        )
    total = consulta.count()
    ordem = case(
        (Viagem.status == StatusViagem.EM_ANDAMENTO, 0),
        (Viagem.status == StatusViagem.AGENDADA, 1),
        (Viagem.status == StatusViagem.FINALIZADA, 2),
        else_=3,
    )
    pagina = (
        consulta.order_by(ordem, HorarioRota.horario_saida, Viagem.id)
        .limit(filtros["limit"])
        .offset(filtros["offset"])
    )
    itens = []
    for viagem in pagina:
        itens.append(
            {
                "id": str(viagem.id),
                "horario": viagem.horario_saida.strftime("%H:%M"),
                "sentido": viagem.sentido.value,
                "rota": viagem.rota,
                "motorista": viagem.motorista,
                "placa": viagem.placa,
                "confirmados": viagem.confirmados,
                "lugares": viagem.capacidade,
                "status": viagem.status.value,
            }
        )
    return {"items": itens, "total": total}
