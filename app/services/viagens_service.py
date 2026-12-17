"""Trips (Viagem) service - trip management, student confirmations."""

import logging
from datetime import UTC, date, datetime, timedelta
from typing import Any

from buska_core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from buska_core.geo import haversine_distance_meters
from buska_core.transaction import lock_rows, transactional
from flask import current_app
from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import contains_eager, joinedload, selectinload

from app.core.authz import exigir_motorista_e_onibus_da_prefeitura
from app.extensions import audit_logger, scheduler
from app.models.base import db
from app.models.enum import DiaDaSemana, SentidoViagem, StatusViagem, UserRole, UserStatus
from app.models.geo import Instituicao, Ponto
from app.models.onibus import Onibus
from app.models.rota import (
    DiasOperacao,
    HorarioRota,
    PadraoPontosAluno,
    Rota,
    RotaAluno,
    RotaPonto,
    pontos_no_sentido,
)
from app.models.user import Aluno, Motorista, User
from app.models.viagem import AlunosConfirmados, TelemetriaViagem, Viagem, ViagemPonto
from app.services.notificacao_service import NotificacaoService
from app.tasks.expiracao_tasks import MOTIVO_NAO_REALIZADA
from app.tasks.viagem_tasks import realizar_auto_checkin

logger = logging.getLogger(__name__)

# On-demand GPS: the driver only speeds up sending when someone checked recently.
JANELA_OBSERVADOR_SEGUNDOS = 45
INTERVALO_COM_OBSERVADOR = 5
INTERVALO_SEM_OBSERVADOR = 30


# Eager loads for the relations `ViagemListResponseSchema` walks (avoids N+1). A function
# because building the options at import would configure the mappers too early.
def _carga_da_listagem():
    return (
        joinedload(Viagem.horario_rota)
        .joinedload(HorarioRota.rota)
        .selectinload(Rota.alunos_inscritos),
        selectinload(Viagem.alunos_confirmados)
        .joinedload(AlunosConfirmados.aluno)
        .joinedload(Aluno.instituicao),
        selectinload(Viagem.pontos_visitados),
    )


def _get_dia_semana_enum(data_obj: date) -> DiaDaSemana:
    """Convert weekday (0=Monday) to DiaDaSemana enum."""
    dias_map = {
        0: DiaDaSemana.SEG,
        1: DiaDaSemana.TER,
        2: DiaDaSemana.QUA,
        3: DiaDaSemana.QUI,
        4: DiaDaSemana.SEX,
        5: DiaDaSemana.SAB,
        6: DiaDaSemana.DOM,
    }
    dia = dias_map.get(data_obj.weekday())
    if not dia:
        raise ValidationError("Data inválida para cálculo do dia da semana")
    return dia


def _popular_dados_da_viagem(viagem_obj: Viagem, rota_obj: Rota, horario: HorarioRota) -> None:
    """Helper function that copies students and stops from route to trip."""
    inscricoes = db.session.query(RotaAluno).filter_by(rota_id=rota_obj.id).all()

    aluno_ids = [i.aluno_id for i in inscricoes]
    if aluno_ids:
        alunos = db.session.query(Aluno).filter(Aluno.usuario_id.in_(aluno_ids)).all()
        alunos_map = {a.usuario_id: a for a in alunos}
    else:
        alunos_map = {}

    for inscricao in inscricoes:
        aluno = alunos_map.get(inscricao.aluno_id)
        if not aluno:
            continue

        conf = AlunosConfirmados(
            viagem_id=viagem_obj.id,
            aluno_id=aluno.usuario_id,
            confirmacao=False,
            ponto_embarque_id=None,
            ponto_destino_id=None,
        )
        db.session.add(conf)

    pontos_rota = (
        db.session.query(RotaPonto).filter_by(rota_id=rota_obj.id).order_by(RotaPonto.ordem).all()
    )

    ordem_real = 1
    for pr in pontos_no_sentido(pontos_rota, horario.sentido):
        vp = ViagemPonto(
            viagem_id=viagem_obj.id, ponto_id=pr.ponto_id, ordem=ordem_real, visitado=False
        )
        db.session.add(vp)
        ordem_real += 1


def get_proximas_viagens_aluno(
    user_id: str,
    limit: int | None = None,
    offset: int = 0,
    rota_id: Any = None,
) -> list[Viagem]:
    """Returns upcoming trips (scheduled, running or cancelled) for the logged student.

    `limit`/`offset` paginate the list (without `limit` it returns everything, as the old app
    expects) and `rota_id` limits it to one route.
    """
    aluno = db.session.get(User, user_id)
    if not aluno or aluno.role != UserRole.ALUNO:
        raise ForbiddenError("Apenas alunos podem ver sua agenda de viagens")

    # Local date (TZ America/Sao_Paulo in prod), not UTC: with UTC today's trip vanishes after 21h.
    hoje = date.today()

    query = (
        db.session.query(Viagem)
        .join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .join(Rota, HorarioRota.rota_id == Rota.id)
        .join(RotaAluno, Rota.id == RotaAluno.rota_id)
        .outerjoin(
            AlunosConfirmados,
            (AlunosConfirmados.viagem_id == Viagem.id) & (AlunosConfirmados.aluno_id == aluno.id),
        )
        # The outerjoin doesn't filter `Viagem.alunos_confirmados`: the schema picks the student's record.
        .filter(
            RotaAluno.aluno_id == aluno.id,
            # A cancelled trip stays on the agenda with its reason: the student must see it won't happen.
            Viagem.status.in_(
                [StatusViagem.AGENDADA, StatusViagem.EM_ANDAMENTO, StatusViagem.CANCELADA]
            ),
            Viagem.data >= hoje,
        )
        # Schedule and route already come from the join above; confirmations in a single query.
        .options(
            contains_eager(Viagem.horario_rota).contains_eager(HorarioRota.rota),
            selectinload(Viagem.alunos_confirmados),
        )
        .order_by(Viagem.data.asc(), HorarioRota.horario_saida.asc(), Viagem.id.asc())
    )
    if rota_id is not None:
        query = query.filter(Rota.id == rota_id)
    if offset:
        query = query.offset(offset)
    if limit is not None:
        query = query.limit(limit)

    viagens = query.all()

    rotas_da_pagina = {viagem.horario_rota.rota_id for viagem in viagens}
    totais_por_rota: dict[Any, int] = {}
    if rotas_da_pagina:
        linhas = (
            db.session.query(RotaAluno.rota_id, func.count())
            .filter(RotaAluno.rota_id.in_(rotas_da_pagina))
            .group_by(RotaAluno.rota_id)
            .all()
        )
        for rota_da_linha, total in linhas:
            totais_por_rota[rota_da_linha] = total

    # Stop suggestion per trip: the institution on one side, the remembered default on the other.
    ponto_instituicao = _ponto_da_instituicao(aluno)
    inscricoes: dict[Any, RotaAluno] = {}
    for inscricao in RotaAluno.query.filter_by(aluno_id=aluno.id).all():
        inscricoes[inscricao.rota_id] = inscricao
    padroes_por_horario: dict[Any, PadraoPontosAluno] = {}
    horarios_da_pagina = {viagem.horario_rota_id for viagem in viagens}
    if horarios_da_pagina:
        for padrao_salvo in PadraoPontosAluno.query.filter(
            PadraoPontosAluno.aluno_id == aluno.id,
            PadraoPontosAluno.horario_rota_id.in_(horarios_da_pagina),
        ).all():
            padroes_por_horario[padrao_salvo.horario_rota_id] = padrao_salvo

    for viagem in viagens:
        inscricao = inscricoes[viagem.horario_rota.rota_id]
        viagem.total_alunos_rota = totais_por_rota.get(viagem.horario_rota.rota_id, 0)
        sentido = viagem.horario_rota.sentido
        lembrado = padroes_por_horario.get(viagem.horario_rota_id)
        embarque = lembrado.ponto_embarque_id if lembrado else None
        desembarque = lembrado.ponto_desembarque_id if lembrado else None
        # No remembered choice: the main institution at one end (drop-off on IDA, boarding on
        # VOLTA) and the route's old default at the other.
        if embarque is None:
            if sentido == SentidoViagem.VOLTA:
                embarque = ponto_instituicao
            else:
                embarque = inscricao.ponto_embarque_padrao_id
        if desembarque is None:
            if sentido == SentidoViagem.IDA:
                desembarque = ponto_instituicao
            else:
                desembarque = inscricao.ponto_desembarque_padrao_id
        viagem.ponto_embarque_sugerido_id = embarque
        viagem.ponto_destino_sugerido_id = desembarque
        viagem.precisa_escolher_ponto = embarque is None or desembarque is None

    return viagens


def _ponto_da_instituicao(aluno: Aluno) -> Any:
    if aluno.instituicao is None:
        return None
    return aluno.instituicao.ponto_id


def _ponto_da_instituicao_da_viagem(
    aluno: Aluno, horario: HorarioRota, data: dict[str, Any]
) -> Any:
    """Institution stop for this trip: the one the student picked or, without a pick, theirs.

    The student may ride from an institution that isn't theirs. The picked one must have a
    stop, and that stop must be on the trip's route.
    """
    instituicao_id = data.get("instituicao_id")
    if instituicao_id is None:
        rota = db.session.get(Rota, horario.rota_id)
        if rota is not None and rota.prefeitura_id != aluno.prefeitura_id:
            # A student from another municipality has no institution on this route: they must pick one.
            raise ValidationError(
                "Escolha a instituição da rota.", details={"field": "instituicao_id"}
            )
        return _ponto_da_instituicao(aluno)

    instituicao = db.session.get(Instituicao, instituicao_id)
    if instituicao is None or instituicao.ponto_id is None:
        raise ValidationError(
            "Instituição sem ponto de parada.", details={"field": "instituicao_id"}
        )
    na_rota = RotaPonto.query.filter_by(
        rota_id=horario.rota_id, ponto_id=instituicao.ponto_id
    ).first()
    if na_rota is None:
        raise ValidationError(
            "Esta instituição não faz parte da rota da viagem.", details={"field": "instituicao_id"}
        )
    return instituicao.ponto_id


def _ponto_da_rota(rota_id: Any, ponto_id: Any, campo: str) -> Any:
    """Stop picked by the student: must exist and belong to the trip's route."""
    if ponto_id is None:
        raise ValidationError(
            "Escolha o ponto na rota ou defina o seu ponto padrão",
            details={"field": campo},
        )
    na_rota = RotaPonto.query.filter_by(rota_id=rota_id, ponto_id=ponto_id).first()
    if na_rota is None:
        raise ValidationError("O ponto não pertence à rota da viagem", details={"field": campo})
    return ponto_id


def _resolver_pontos(
    aluno: Aluno, horario: HorarioRota, inscricao: RotaAluno, data: dict[str, Any]
) -> tuple[Any, Any, dict[str, Any]]:
    """Returns (boarding, destination, choices from the route's old default).

    The student picks boarding and drop-off in either direction. What they don't send comes, in
    this order, from what they saved for this schedule and from the default: on IDA the drop-off
    is their main institution (or the one in `instituicao_id`), on VOLTA it is the boarding.
    """
    sentido = horario.sentido
    lembrado = db.session.get(PadraoPontosAluno, (aluno.usuario_id, horario.id))
    escolhas: dict[str, Any] = {}

    def ponto_da_instituicao() -> Any:
        ponto = _ponto_da_instituicao_da_viagem(aluno, horario, data)
        if ponto is None:
            raise ValidationError(
                "Seu cadastro não tem instituição com ponto de parada. Fale com o gestor.",
                details={"field": "instituicao_id"},
            )
        return ponto

    # An institution picked now beats the remembered stop.
    instituicao_na_hora = data.get("instituicao_id") is not None
    # The institution's stop, when it comes from the profile, needn't be on the route (as always).
    confere_embarque = True
    confere_destino = True

    embarque = data.get("ponto_embarque_id")
    if embarque is not None and sentido != SentidoViagem.VOLTA:
        escolhas["ponto_embarque_padrao_id"] = embarque
    if embarque is None and sentido == SentidoViagem.VOLTA and instituicao_na_hora:
        embarque = ponto_da_instituicao()
        confere_embarque = False
    if embarque is None and lembrado is not None:
        embarque = lembrado.ponto_embarque_id
    if embarque is None:
        if sentido == SentidoViagem.VOLTA:
            embarque = ponto_da_instituicao()
            confere_embarque = False
        else:
            embarque = inscricao.ponto_embarque_padrao_id

    if confere_embarque:
        embarque = _ponto_da_rota(horario.rota_id, embarque, "ponto_embarque_id")

    destino = data.get("ponto_desembarque_id")
    if destino is not None and sentido != SentidoViagem.IDA:
        escolhas["ponto_desembarque_padrao_id"] = destino
    if destino is None and sentido == SentidoViagem.IDA and instituicao_na_hora:
        destino = ponto_da_instituicao()
        confere_destino = False
    if destino is None and lembrado is not None:
        destino = lembrado.ponto_desembarque_id
    if destino is None:
        if sentido == SentidoViagem.IDA:
            destino = ponto_da_instituicao()
            confere_destino = False
        else:
            destino = inscricao.ponto_desembarque_padrao_id

    if confere_destino:
        destino = _ponto_da_rota(horario.rota_id, destino, "ponto_desembarque_id")
    if embarque == destino:
        raise ValidationError(
            "Embarque e desembarque precisam ser pontos diferentes",
            details={"field": "ponto_desembarque_id"},
        )
    return embarque, destino, escolhas


def _lembrar_pontos_do_horario(aluno_id: Any, horario_id: Any, embarque: Any, destino: Any) -> None:
    padrao = db.session.get(PadraoPontosAluno, (aluno_id, horario_id))
    if padrao is None:
        padrao = PadraoPontosAluno(aluno_id=aluno_id, horario_rota_id=horario_id)
        db.session.add(padrao)
    padrao.ponto_embarque_id = embarque
    padrao.ponto_desembarque_id = destino


def confirmar_presenca_aluno(
    user_id: str, viagem_id: str, data: dict[str, Any]
) -> AlunosConfirmados:
    """Student confirms or cancels attendance."""
    aluno = db.session.get(Aluno, user_id)
    if not aluno:
        raise ForbiddenError("Aluno não encontrado")

    confirmacao: bool = data["confirmacao"]

    with transactional(db.session):
        # Lock the trip: a student's double tap waits for the first to finish, instead of
        # creating the record twice and getting a 409.
        viagem = db.session.get(Viagem, viagem_id, with_for_update=True, populate_existing=True)
        if not viagem:
            raise NotFoundError("Viagem não encontrada")
        if confirmacao and viagem.status == StatusViagem.CANCELADA:
            raise ValidationError("Esta viagem foi cancelada")
        if confirmacao and viagem.status == StatusViagem.FINALIZADA:
            raise ValidationError("Esta viagem já terminou")

        registro = db.session.get(AlunosConfirmados, (viagem.id, aluno.usuario_id))

        if not registro:
            horario = db.session.get(HorarioRota, viagem.horario_rota_id)
            if not horario:
                raise NotFoundError("Horário da viagem não encontrado")

            inscricao = db.session.get(RotaAluno, (horario.rota_id, aluno.usuario_id))
            if not inscricao:
                raise ForbiddenError("Você não está inscrito na rota desta viagem")

            registro = AlunosConfirmados(
                viagem_id=viagem.id,
                aluno_id=aluno.usuario_id,
                confirmacao=False,
                ponto_embarque_id=None,
                ponto_destino_id=None,
            )
            db.session.add(registro)

        if confirmacao:
            horario = db.session.get(HorarioRota, viagem.horario_rota_id)
            if not horario:
                raise NotFoundError("Horário da viagem não encontrado")

            inscricao = db.session.get(RotaAluno, (horario.rota_id, aluno.usuario_id))
            if inscricao is None:
                raise ForbiddenError("Você não está inscrito na rota desta viagem")
            embarque, destino, escolhas = _resolver_pontos(aluno, horario, inscricao, data)

            registro.confirmacao = True
            registro.ponto_embarque_id = embarque
            registro.ponto_destino_id = destino
            if data.get("lembrar_escolha") is True:
                for coluna, ponto_id in escolhas.items():
                    setattr(inscricao, coluna, ponto_id)
                _lembrar_pontos_do_horario(aluno.usuario_id, horario.id, embarque, destino)
        else:
            estava_confirmado = bool(registro.confirmacao)
            embarque_que_tinha = registro.ponto_embarque_id
            destino_que_tinha = registro.ponto_destino_id
            registro.confirmacao = False
            registro.ponto_embarque_id = None
            registro.ponto_destino_id = None
            if estava_confirmado:
                _avisar_motorista_do_cancelamento(
                    viagem, aluno.usuario_id, embarque_que_tinha, destino_que_tinha
                )

        return registro


def _avisar_motorista_do_cancelamento(
    viagem: Viagem, aluno_id: Any, embarque_id: Any, destino_id: Any
) -> None:
    """Tells the driver a confirmed student cancelled. If they were the only one using a boarding
    or drop-off stop, says the stop can be skipped. Only before the trip ends."""
    if viagem.motorista_id is None:
        return
    if viagem.status not in (StatusViagem.AGENDADA, StatusViagem.EM_ANDAMENTO):
        return

    usuario = db.session.get(User, aluno_id)
    nome = usuario.nome if usuario else "Um aluno"
    hora = viagem.horario_rota.horario_saida.strftime("%H:%M")
    mensagem = f"{nome} cancelou a presença na viagem das {hora}."

    restantes = AlunosConfirmados.query.filter(
        AlunosConfirmados.viagem_id == viagem.id,
        AlunosConfirmados.confirmacao.is_(True),
        AlunosConfirmados.aluno_id != aluno_id,
    ).all()
    ainda_usados = set()
    for conf in restantes:
        ainda_usados.add(conf.ponto_embarque_id)
        ainda_usados.add(conf.ponto_destino_id)

    sem_ninguem: list[str] = []
    for ponto_id in (embarque_id, destino_id):
        if ponto_id is None or ponto_id in ainda_usados:
            continue
        ponto = db.session.get(Ponto, ponto_id)
        if ponto and ponto.apelido not in sem_ninguem:
            sem_ninguem.append(ponto.apelido)
    if sem_ninguem:
        mensagem += f" Ninguém mais usa {', '.join(sem_ninguem)}: a parada pode ser pulada."

    NotificacaoService._criar_notificacao_interna(
        usuario_id=viagem.motorista_id,
        titulo="Aluno cancelou a presença",
        mensagem=mensagem,
    )


def listar_pontos_embarque(user_id: str, viagem_id: str) -> list[dict]:
    """
    Returns the boarding stops available for a specific trip.

    Raises: ForbiddenError, NotFoundError, AppError
    """
    aluno = db.session.get(User, user_id)
    if not aluno or aluno.role != UserRole.ALUNO:
        raise ForbiddenError("Acesso restrito a alunos")

    viagem = db.session.get(Viagem, viagem_id)
    if not viagem:
        raise NotFoundError("Viagem não encontrada")

    horario = db.session.get(HorarioRota, viagem.horario_rota_id)
    if not horario:
        raise AppError("Horário não encontrado", 500)

    inscricao = (
        db.session.query(RotaAluno).filter_by(rota_id=horario.rota_id, aluno_id=aluno.id).first()
    )

    if not inscricao:
        raise ForbiddenError("Você não está inscrito na rota desta viagem")

    pontos_query = (
        db.session.query(RotaPonto, Ponto)
        .join(Ponto, RotaPonto.ponto_id == Ponto.id)
        .filter(RotaPonto.rota_id == horario.rota_id)
        .order_by(RotaPonto.ordem)
        .all()
    )

    rota_pontos = []
    for rp, _ponto in pontos_query:
        rota_pontos.append(rp)
    validos = pontos_no_sentido(rota_pontos, horario.sentido)

    resultado = []
    for rp, ponto_obj in pontos_query:
        if rp not in validos:
            continue
        resultado.append(
            {
                "ponto_id": str(ponto_obj.id),
                "apelido": ponto_obj.apelido,
                "latitude": float(ponto_obj.latitude),
                "longitude": float(ponto_obj.longitude),
                "ordem": rp.ordem,
                "sentido": rp.sentido,
            }
        )

    return resultado


def _resolver_horario(rota: Rota, dia: DiaDaSemana, horario_rota_id: Any) -> HorarioRota:
    """The route's schedule on that weekday: the requested one, or the only one there is.

    Raises: NotFoundError, ValidationError
    """
    if horario_rota_id is None:
        candidatos = (
            db.session.query(HorarioRota)
            .join(DiasOperacao)
            .filter(HorarioRota.rota_id == rota.id, DiasOperacao.dia == dia)
            .order_by(HorarioRota.horario_saida, HorarioRota.id)
            .all()
        )
        if not candidatos:
            raise NotFoundError(
                f"Horário não encontrado para a rota {rota.nome} no dia {dia.value}"
            )
        if len(candidatos) > 1:
            opcoes = [
                {
                    "id": str(h.id),
                    "sentido": h.sentido.value,
                    "horario_saida": h.horario_saida.strftime("%H:%M"),
                }
                for h in candidatos
            ]
            raise ValidationError(
                f"A rota tem {len(candidatos)} horários em {dia.value}; informe horario_rota_id",
                details={"horarios": opcoes},
            )
        return candidatos[0]

    horario = db.session.get(HorarioRota, horario_rota_id)
    if not horario or horario.rota_id != rota.id:
        raise NotFoundError("Horário não encontrado nesta rota")
    if not any(d.dia == dia for d in horario.dias):
        raise ValidationError(f"O horário informado não opera em {dia.value}")
    return horario


def _duracao(minutos: int | None) -> timedelta:
    """How long the trip holds the driver and bus: the route's estimate or the default."""
    return timedelta(minutes=minutos or current_app.config["VIAGEM_DURACAO_PADRAO_MINUTOS"])


def _mesmo_recurso(motorista_id: Any, veiculo_id: Any) -> list[Any]:
    """Trip filters for the same driver or bus. An empty id is skipped: it would become IS NULL."""
    filtros = []
    if veiculo_id:
        filtros.append(Viagem.veiculo_id == veiculo_id)
    if motorista_id:
        filtros.append(Viagem.motorista_id == motorista_id)
    return filtros


def travar_onibus_e_motoristas(veiculo_ids: list[Any], motorista_ids: list[Any]) -> None:
    """Locks the bus and drivers until the transaction ends: whoever allocates or starts a trip
    with the same resource waits and then sees the other's trip.

    Always bus before drivers, each group by id, and before touching trips: the same order
    on every path avoids deadlocks.
    """
    lock_rows(
        db.session,
        *[(Onibus.id, i) for i in sorted({str(i) for i in veiculo_ids if i})],
        # The table column, not the mapper's: the mapper's SELECT joins `usuario` and locks it too.
        *[
            (Motorista.__table__.c.usuario_id, i)
            for i in sorted({str(i) for i in motorista_ids if i})
        ],
    )


def exigir_alocacao_possivel(
    data_viagem: date,
    horario: HorarioRota,
    motorista_id: Any,
    veiculo_id: Any,
    viagem_id: Any = None,
) -> None:
    """Are the driver and bus free during this trip?

    The trip occupies [departure, departure + duration); it clashes with any other scheduled or
    in-progress trip of the same driver or bus that overlaps it. Every trip creation and
    driver/bus change goes through here.
    Raises: ValidationError, ConflictError
    """
    if data_viagem < date.today():
        raise ValidationError("Não é possível gerar viagem para uma data passada")
    if not veiculo_id:
        raise ValidationError("A viagem precisa de ônibus; defina o ônibus padrão da rota")
    if motorista_id:
        motorista = db.session.get(User, motorista_id)
        # DISABLED only: no flow activates drivers, so real ones stay in PENDING_SIGNUP.
        if motorista is not None and motorista.status == UserStatus.DISABLED:
            raise ValidationError("Motorista desativado não pode receber viagens")

    exigir_sem_sobreposicao(data_viagem, horario, motorista_id, veiculo_id, viagem_id)


def exigir_sem_sobreposicao(
    data_viagem: date,
    horario: HorarioRota,
    motorista_id: Any,
    veiculo_id: Any,
    viagem_id: Any = None,
) -> None:
    """Only the part of exigir_alocacao_possivel that looks at the other trips.

    Raises: ConflictError
    """
    mesmo_recurso = _mesmo_recurso(motorista_id, veiculo_id)
    if not mesmo_recurso:
        return
    travar_onibus_e_motoristas([veiculo_id], [motorista_id])
    inicio = datetime.combine(data_viagem, horario.horario_saida)
    fim = inicio + _duracao(horario.rota.duracao_estimada_minutos)
    # Duration is at most 24h (validated on the route), so only the previous and next day can overlap.
    candidatas = (
        db.session.query(
            Viagem.motorista_id,
            Viagem.data,
            HorarioRota.horario_saida,
            Rota.nome,
            Rota.duracao_estimada_minutos,
        )
        .join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .join(Rota, HorarioRota.rota_id == Rota.id)
        .filter(
            Viagem.data.between(data_viagem - timedelta(days=1), data_viagem + timedelta(days=1)),
            Viagem.status.in_((StatusViagem.AGENDADA, StatusViagem.EM_ANDAMENTO)),
            Viagem.id != viagem_id,  # with None this becomes IS NOT NULL: excludes nothing
            or_(*mesmo_recurso),
        )
        .order_by(Viagem.data, HorarioRota.horario_saida)
        .all()
    )
    for outra in candidatas:
        outra_inicio = datetime.combine(outra.data, outra.horario_saida)
        outra_fim = outra_inicio + _duracao(outra.duracao_estimada_minutos)
        if outra_inicio < fim and inicio < outra_fim:
            quem = (
                "O motorista"
                if motorista_id and str(outra.motorista_id) == str(motorista_id)
                else "O ônibus"
            )
            raise ConflictError(
                f"{quem} já tem viagem em {outra.data:%d/%m/%Y} das "
                f"{outra_inicio:%H:%M} às {outra_fim:%H:%M} na rota {outra.nome}"
            )


def gerar_viagem(user_id: str, data_input: dict) -> Viagem:
    """
    Generates ONE trip for ONE specific route (Manual Mode).

    Raises: ForbiddenError, NotFoundError, ValidationError, ConflictError, AppError
    """
    user = db.session.get(User, user_id)
    if not user or user.role not in (UserRole.GESTOR, UserRole.MOTORISTA):
        raise ForbiddenError("Permissão negada")

    rota_id = data_input.get("rota_id")
    motorista_id = data_input.get("motorista_id")

    data_viagem = data_input.get("data")
    if not data_viagem:
        raise ValidationError("Data é obrigatória")

    rota = db.session.get(Rota, rota_id)
    if not rota:
        raise NotFoundError("Rota não encontrada")

    if rota.prefeitura_id != user.prefeitura_id:
        raise ForbiddenError("Acesso negado")
    # The form sends no driver: without the route's default the trip was created with nobody.
    motorista_id = motorista_id or rota.motorista_padrao_id
    exigir_motorista_e_onibus_da_prefeitura(user.prefeitura_id, motorista_id, None)

    dia_semana = _get_dia_semana_enum(data_viagem)
    horario_selecionado = _resolver_horario(rota, dia_semana, data_input.get("horario_rota_id"))

    existente = (
        db.session.query(Viagem.id)
        .filter_by(data=data_viagem, horario_rota_id=horario_selecionado.id)
        .first()
    )
    if existente:
        raise ConflictError(
            f"Viagem já gerada para este dia/horário: {data_viagem} {horario_selecionado.horario_saida.strftime('%H:%M')}"
        )

    exigir_alocacao_possivel(data_viagem, horario_selecionado, motorista_id, rota.veiculo_padrao_id)

    with transactional(db.session):
        nova_viagem = Viagem(
            data=data_viagem,
            horario_rota_id=horario_selecionado.id,
            motorista_id=motorista_id,
            veiculo_id=rota.veiculo_padrao_id,
            status=StatusViagem.AGENDADA,
        )
        db.session.add(nova_viagem)
        db.session.flush()

        _popular_dados_da_viagem(nova_viagem, rota, horario_selecionado)

        return nova_viagem


def gerar_viagens_em_lote(user_id: str, data_viagem: date) -> dict[str, Any]:
    """Batch create trips for all routes of a prefeitura on a specific date."""
    user = db.session.get(User, user_id)
    if not user or user.role != UserRole.GESTOR:
        raise ForbiddenError("Permissão negada. Apenas gestores podem gerar lote.")

    rotas = db.session.query(Rota).filter(Rota.prefeitura_id == user.prefeitura_id).all()

    relatorio: dict[str, Any] = {
        "total_rotas_analisadas": len(rotas),
        "viagens_criadas": 0,
        "detalhes": [],
    }

    with transactional(db.session):
        travar_onibus_e_motoristas(
            [r.veiculo_padrao_id for r in rotas], [r.motorista_padrao_id for r in rotas]
        )
        for rota in rotas:
            criadas, puladas = _criar_viagens_da_rota_no_dia(rota, data_viagem)
            relatorio["viagens_criadas"] += len(criadas)
            relatorio["detalhes"].extend(criadas + puladas)

        return relatorio


def _criar_viagens_da_rota_no_dia(rota: Rota, data_viagem: date) -> tuple[list[str], list[str]]:
    """Creates the route's missing trips for that day. Returns one row per trip created or skipped.

    An impossible trip is skipped and reported; it doesn't sink the day's batch.
    """
    dia_semana = _get_dia_semana_enum(data_viagem)
    horarios_validos = (
        db.session.query(HorarioRota)
        .join(DiasOperacao)
        .filter(HorarioRota.rota_id == rota.id, DiasOperacao.dia == dia_semana)
        .order_by(HorarioRota.horario_saida, HorarioRota.id)
        .all()
    )

    criadas: list[str] = []
    puladas: list[str] = []
    for horario in horarios_validos:
        existe = (
            db.session.query(Viagem.id)
            .filter_by(data=data_viagem, horario_rota_id=horario.id)
            .first()
        )
        if existe:
            continue

        try:
            exigir_alocacao_possivel(
                data_viagem, horario, rota.motorista_padrao_id, rota.veiculo_padrao_id
            )
        except (ValidationError, ConflictError) as e:
            linha = f"Viagem pulada: {rota.nome} - {horario.horario_saida}: {e.message}"
            logger.warning(linha)
            puladas.append(linha)
            continue

        try:
            # Savepoint: if another process just created the same trip (job and gestor at once),
            # the unique constraint rejects it and only this one is skipped, not the whole day.
            with db.session.begin_nested():
                nova_viagem = Viagem(
                    data=data_viagem,
                    horario_rota_id=horario.id,
                    motorista_id=rota.motorista_padrao_id,
                    veiculo_id=rota.veiculo_padrao_id,
                    status=StatusViagem.AGENDADA,
                )
                db.session.add(nova_viagem)
                db.session.flush()

                _popular_dados_da_viagem(nova_viagem, rota, horario)
        except IntegrityError:
            continue

        criadas.append(f"Viagem criada: {rota.nome} - {horario.horario_saida}")

    return criadas, puladas


def gerar_viagens_da_rota(rota_id: Any, dias_futuros: int = 14) -> int:
    """Creates a route's trips for today and the next days. The caller already checked permission.

    Used when the route is created and when it gets a schedule, so it doesn't wait for the weekly job.
    """
    rota = db.session.get(Rota, rota_id)
    if rota is None:
        return 0

    hoje = date.today()
    total = 0
    with transactional(db.session):
        for i in range(dias_futuros):
            criadas, _ = _criar_viagens_da_rota_no_dia(rota, hoje + timedelta(days=i))
            total += len(criadas)
    return total


def list_viagens_motorista(
    user_id: str,
    limit: int = 100,
    offset: int = 0,
    periodo: str | None = None,
    viagem_id: Any = None,
    rota_id: Any = None,
) -> list[Viagem]:
    """Driver's trips, paginated.

    `periodo="proximas"`: running, plus scheduled and cancelled from yesterday on (yesterday
    may still be open), nearest first. `periodo="historico"`: done, cancelled and scheduled
    from past days, newest first. Without `periodo`, everything, newest first. `viagem_id`
    limits it to one trip (always among the driver's own).
    """
    hoje = date.today()
    ainda_aberta = and_(
        Viagem.status.in_([StatusViagem.AGENDADA, StatusViagem.CANCELADA]),
        Viagem.data >= hoje - timedelta(days=1),
    )
    ja_passou = or_(
        Viagem.status.in_([StatusViagem.FINALIZADA, StatusViagem.CANCELADA]),
        and_(Viagem.status == StatusViagem.AGENDADA, Viagem.data < hoje),
    )

    query = (
        db.session.query(Viagem)
        .join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .options(*_carga_da_listagem())
        .filter(Viagem.motorista_id == user_id)
    )
    if viagem_id is not None:
        query = query.filter(Viagem.id == viagem_id)
    if rota_id is not None:
        query = query.filter(HorarioRota.rota_id == rota_id)

    if periodo == "proximas":
        query = query.filter(
            or_(Viagem.status == StatusViagem.EM_ANDAMENTO, ainda_aberta)
        ).order_by(Viagem.data.asc(), HorarioRota.horario_saida.asc(), Viagem.id.asc())
    else:
        if periodo == "historico":
            query = query.filter(ja_passou)
        query = query.order_by(
            Viagem.data.desc(), HorarioRota.horario_saida.desc(), Viagem.id.desc()
        )

    return query.offset(offset).limit(limit).all()


def _exigir_viagem_da_prefeitura(user: User, viagem: Viagem) -> None:
    """404 when the trip isn't from the user's prefeitura (the owner is the route's)."""
    if viagem.horario_rota is None or viagem.horario_rota.rota.prefeitura_id != user.prefeitura_id:
        raise NotFoundError("Viagem não encontrada")


def calcular_km_percorrido(viagem_id: Any) -> float:
    """Sums the distance between the trip's GPS points, in km."""
    rastros = (
        TelemetriaViagem.query.filter_by(viagem_id=viagem_id)
        .order_by(TelemetriaViagem.timestamp.asc())
        .all()
    )

    distancia_metros = 0.0
    for i in range(len(rastros) - 1):
        p1 = rastros[i]
        p2 = rastros[i + 1]
        distancia_metros += haversine_distance_meters(
            float(p1.latitude), float(p1.longitude), float(p2.latitude), float(p2.longitude)
        )
    return round(distancia_metros / 1000.0, 2)


def controlar_viagem(user_id: str, viagem_id: str, data: dict[str, Any]) -> Viagem:
    """Start or finish a trip. Expects schema-validated payload with 'acao'."""
    user = db.session.get(User, user_id)
    acao = data.get("acao")
    recursos = None
    if acao == "INICIAR":
        atual = db.session.get(Viagem, viagem_id)
        if atual:
            recursos = (atual.veiculo_id, atual.motorista_id)
            travar_onibus_e_motoristas([atual.veiculo_id], [atual.motorista_id])
    # Lock the row: two INICIAR, or INICIAR and CANCELAR at once, go one at a time.
    viagem = db.session.get(Viagem, viagem_id, with_for_update=True, populate_existing=True)

    if not user:
        raise NotFoundError("Usuário não encontrado")

    if not viagem:
        raise NotFoundError("Viagem não encontrada")

    if user.role not in (UserRole.MOTORISTA, UserRole.GESTOR):
        raise ForbiddenError("Apenas motoristas ou gestores podem iniciar ou finalizar viagens")
    _exigir_viagem_da_prefeitura(user, viagem)
    if user.role == UserRole.MOTORISTA and viagem.motorista_id != user.id:
        raise ForbiddenError("Esta viagem não pertence a você")

    with transactional(db.session):
        if acao == "INICIAR":
            # The bus may get fixed in time: starting today's cancelled trip undoes the cancellation.
            # A cancelled trip from another day is still refused.
            era_cancelada = viagem.status == StatusViagem.CANCELADA
            if era_cancelada and viagem.data != date.today():
                raise ValidationError("Só dá para retomar uma viagem cancelada no próprio dia")
            if viagem.status not in (StatusViagem.AGENDADA, StatusViagem.CANCELADA):
                raise ValidationError(
                    f"Não é possível iniciar viagem com status {viagem.status.name}"
                )
            if viagem.data > date.today():
                raise ValidationError("A viagem só pode ser iniciada no dia dela")
            if (viagem.veiculo_id, viagem.motorista_id) != recursos:
                raise ConflictError("A viagem trocou de motorista ou ônibus agora; tente de novo")
            if era_cancelada:
                # Cancelling freed the driver and bus; another trip may have taken the slot.
                exigir_sem_sobreposicao(
                    viagem.data,
                    viagem.horario_rota,
                    viagem.motorista_id,
                    viagem.veiculo_id,
                    viagem.id,
                )
            mesmo_recurso = _mesmo_recurso(viagem.motorista_id, viagem.veiculo_id)
            ocupado = mesmo_recurso and (
                db.session.query(Viagem.motorista_id)
                .filter(
                    Viagem.status == StatusViagem.EM_ANDAMENTO,
                    Viagem.id != viagem.id,
                    or_(*mesmo_recurso),
                )
                .first()
            )
            if ocupado:
                quem = (
                    "O motorista"
                    if viagem.motorista_id and ocupado.motorista_id == viagem.motorista_id
                    else "O ônibus"
                )
                raise ConflictError(
                    f"{quem} já está em outra viagem em andamento; finalize-a antes de iniciar esta"
                )
            viagem.status = StatusViagem.EM_ANDAMENTO
            viagem.inicio_real = datetime.now(UTC)

            if era_cancelada:
                viagem.motivo_cancelamento = None
                hora = viagem.horario_rota.horario_saida.strftime("%H:%M")
                for aluno_id in _alunos_da_viagem_a_avisar(viagem):
                    NotificacaoService._criar_notificacao_interna(
                        usuario_id=aluno_id,
                        titulo="Viagem retomada",
                        mensagem=f"A viagem de hoje às {hora} voltou a acontecer e o ônibus já saiu.",
                    )

            NotificacaoService.notificar_alunos_viagem_iniciada(viagem_id=viagem_id)

        elif acao == "FINALIZAR":
            if viagem.status != StatusViagem.EM_ANDAMENTO:
                raise ValidationError("A viagem precisa estar em andamento para ser finalizada")
            viagem.status = StatusViagem.FINALIZADA
            viagem.fim_real = datetime.now(UTC)

            viagem.km_real = calcular_km_percorrido(viagem.id)
        elif acao == "MARCAR_REALIZADA":
            # A trip past its time that wasn't recorded in the app: the driver confirms it happened.
            cancelada_pelo_prazo = (
                viagem.status == StatusViagem.CANCELADA
                and viagem.motivo_cancelamento == MOTIVO_NAO_REALIZADA
            )
            if viagem.status != StatusViagem.AGENDADA and not cancelada_pelo_prazo:
                raise ValidationError("Só uma viagem agendada pode ser marcada como realizada")
            saida = datetime.combine(viagem.data, viagem.horario_rota.horario_saida)
            if saida > datetime.now():
                raise ValidationError("A viagem ainda não começou")
            viagem.status = StatusViagem.FINALIZADA
            viagem.motivo_cancelamento = None
            viagem.realizada_sem_app = True
        else:
            raise ValidationError("Ação inválida. Use INICIAR, FINALIZAR ou MARCAR_REALIZADA")

        return viagem


def list_viagens_gestor(user_id: str, filters: dict[str, Any]) -> list[Viagem]:
    user = db.session.get(User, user_id)
    if not user or user.role != UserRole.GESTOR:
        raise ForbiddenError("Apenas gestores podem acessar o histórico completo")

    query = (
        db.session.query(Viagem)
        .join(HorarioRota)
        .join(Rota)
        .filter(Rota.prefeitura_id == user.prefeitura_id)
    )

    if filters.get("data_inicio"):
        query = query.filter(Viagem.data >= filters.get("data_inicio"))

    if filters.get("data_fim"):
        query = query.filter(Viagem.data <= filters.get("data_fim"))

    if filters.get("status"):
        query = query.filter(Viagem.status == filters.get("status"))

    if filters.get("motorista_id"):
        query = query.filter(Viagem.motorista_id == filters.get("motorista_id"))

    if filters.get("rota_id"):
        query = query.filter(Rota.id == filters.get("rota_id"))

    return (
        query.options(*_carga_da_listagem())
        .order_by(Viagem.data.desc(), Viagem.horario_rota_id)
        .all()
    )


def adicionar_ponto_na_viagem(user_id: str, viagem_id: str, data: dict[str, Any]) -> Viagem:
    """Driver adds a stop to this running trip only (the route doesn't change)."""
    user = db.session.get(User, user_id)
    if not user or user.role != UserRole.MOTORISTA:
        raise ForbiddenError("Apenas motoristas podem adicionar pontos à viagem")

    viagem = db.session.get(Viagem, viagem_id)
    if viagem is None or viagem.horario_rota is None:
        raise NotFoundError("Viagem não encontrada")
    if viagem.horario_rota.rota.prefeitura_id != user.prefeitura_id:
        raise NotFoundError("Viagem não encontrada")
    if viagem.motorista_id != user.id:
        raise ForbiddenError("Esta viagem não pertence a você")
    if viagem.status != StatusViagem.EM_ANDAMENTO:
        raise ValidationError("A viagem precisa estar em andamento para receber novos pontos")

    with transactional(db.session):
        if "ponto_id" in data:
            ponto = db.session.get(Ponto, data["ponto_id"])
            if ponto is None or ponto.prefeitura_id != user.prefeitura_id:
                raise NotFoundError("Ponto não encontrado")
        else:
            ponto = Ponto(
                prefeitura_id=user.prefeitura_id,
                apelido=data.get("apelido") or "Parada extra",
                latitude=data["latitude"],
                longitude=data["longitude"],
            )
            db.session.add(ponto)
            db.session.flush()

        # ViagemPonto's key is (trip, stop): the same stop can't go in twice (409).
        for parada in viagem.pontos_visitados:
            if parada.ponto_id == ponto.id:
                raise ConflictError("Este ponto já faz parte da viagem")

        if data.get("posicao", "proxima") == "fim":
            nova_ordem = len(viagem.pontos_visitados) + 1
        else:
            # Right after the last visited stop; the unvisited ones move down one position.
            ultima_visitada = 0
            for parada in viagem.pontos_visitados:
                if parada.visitado and parada.ordem > ultima_visitada:
                    ultima_visitada = parada.ordem
            nova_ordem = ultima_visitada + 1
            for parada in viagem.pontos_visitados:
                if parada.ordem >= nova_ordem:
                    parada.ordem += 1

        db.session.add(
            ViagemPonto(viagem_id=viagem.id, ponto_id=ponto.id, ordem=nova_ordem, visitado=False)
        )

    db.session.refresh(viagem)
    audit_logger.log_user_action(
        action="adicionar_ponto_na_viagem",
        user_id=user_id,
        resource_type="viagem",
        resource_id=viagem_id,
    )
    return viagem


# An "auto" arrival comes from the device GPS: only valid near the stop.
DISTANCIA_MAX_CHEGADA_AUTO_M = 150
# An old arrival is no longer useful as a notice to students; it only updates progress.
JANELA_AVISO_CHEGADA = timedelta(minutes=10)
TOLERANCIA_RELOGIO = timedelta(minutes=5)
IDADE_MAXIMA_CHEGADA = timedelta(hours=24)


def _motivo_de_rejeicao_da_chegada(
    evento: dict[str, Any], paradas: dict[Any, ViagemPonto], agora: datetime
) -> str | None:
    """Returns why the event can't be accepted, or None when it's fine."""
    parada = paradas.get(evento["ponto_id"])
    if parada is None:
        return "ponto_fora_da_viagem"
    if evento["detectado_em"] > agora + TOLERANCIA_RELOGIO:
        return "horario_no_futuro"
    if evento["detectado_em"] < agora - IDADE_MAXIMA_CHEGADA:
        return "horario_muito_antigo"
    if evento["origem"] == "auto":
        if "latitude" not in evento or "longitude" not in evento:
            return "sem_posicao"
        distancia = haversine_distance_meters(
            float(evento["latitude"]),
            float(evento["longitude"]),
            float(parada.ponto.latitude),
            float(parada.ponto.longitude),
        )
        if distancia > DISTANCIA_MAX_CHEGADA_AUTO_M:
            return "longe_do_ponto"
    return None


def registrar_chegadas(user_id: str, viagem_id: str, eventos: list[dict[str, Any]]) -> dict:
    """Marks, in batch, the stops the driver's app saw the bus reach.

    Idempotent: repeating an event changes nothing, and the earliest arrival wins. Accepts
    running or finished trips, because the app may send its queue after the end.
    """
    user = db.session.get(User, user_id)
    if not user or user.role != UserRole.MOTORISTA:
        raise ForbiddenError("Apenas motoristas podem registrar chegadas")

    viagem = db.session.get(Viagem, viagem_id)
    if viagem is None or viagem.horario_rota is None:
        raise NotFoundError("Viagem não encontrada")
    if viagem.horario_rota.rota.prefeitura_id != user.prefeitura_id:
        raise NotFoundError("Viagem não encontrada")
    if viagem.motorista_id != user.id:
        raise ForbiddenError("Esta viagem não pertence a você")
    if viagem.status not in (StatusViagem.EM_ANDAMENTO, StatusViagem.FINALIZADA):
        raise ValidationError("A viagem precisa estar em andamento ou finalizada")

    paradas: dict[Any, ViagemPonto] = {}
    for parada in viagem.pontos_visitados:
        paradas[parada.ponto_id] = parada

    agora = datetime.now(UTC)
    aceitos: list[str] = []
    rejeitados: list[dict[str, str]] = []
    novas: list[tuple[ViagemPonto, datetime]] = []

    with transactional(db.session):
        for evento in eventos:
            if evento["detectado_em"].tzinfo is None:
                evento["detectado_em"] = evento["detectado_em"].replace(tzinfo=UTC)
            motivo = _motivo_de_rejeicao_da_chegada(evento, paradas, agora)
            if motivo is not None:
                rejeitados.append({"ponto_id": str(evento["ponto_id"]), "motivo": motivo})
                continue

            parada = paradas[evento["ponto_id"]]
            aceitos.append(str(evento["ponto_id"]))
            if parada.visitado and parada.chegada_real is not None:
                if evento["detectado_em"] < parada.chegada_real:
                    parada.chegada_real = evento["detectado_em"]
                continue
            parada.visitado = True
            parada.chegada_real = evento["detectado_em"]
            parada.origem_chegada = evento["origem"]
            if evento["origem"] != "conferencia":
                novas.append((parada, evento["detectado_em"]))

    # Only notify who is waiting now: an old arrival or a finished trip sends no notice.
    if viagem.status == StatusViagem.EM_ANDAMENTO:
        for parada, detectado_em in novas:
            if agora - detectado_em > JANELA_AVISO_CHEGADA:
                continue
            esperando = AlunosConfirmados.query.filter_by(
                viagem_id=viagem.id,
                confirmacao=True,
                ponto_embarque_id=parada.ponto_id,
                embarcou=False,
            ).all()
            for conf in esperando:
                NotificacaoService._criar_notificacao_interna(
                    usuario_id=conf.aluno_id,
                    titulo="🚌 O ônibus chegou ao seu ponto",
                    mensagem=f"O ônibus está no seu ponto de embarque ({parada.ponto.apelido}).",
                )
        db.session.commit()

    audit_logger.log_user_action(
        action="registrar_chegadas",
        user_id=user_id,
        resource_type="viagem",
        resource_id=viagem_id,
    )
    return {"aceitos": aceitos, "rejeitados": rejeitados}


def _alunos_da_viagem_a_avisar(viagem: Viagem) -> list[Any]:
    """Every student subscribed to the trip's route, plus those who confirmed and left the route."""
    ids: list[Any] = []
    for inscricao in RotaAluno.query.filter_by(rota_id=viagem.horario_rota.rota_id).all():
        ids.append(inscricao.aluno_id)
    for conf in AlunosConfirmados.query.filter_by(viagem_id=viagem.id, confirmacao=True).all():
        if conf.aluno_id not in ids:
            ids.append(conf.aluno_id)
    return ids


def cancelar_viagem(user_id: str, viagem_id: str, motivo: str | None = None) -> dict[str, Any]:
    """Cancels a trip. A gestor cancels any trip in the prefeitura; a driver, only their own.

    Every student subscribed to the route is notified, confirmed or not, and the reason is saved
    on the trip for the student to see. Whoever didn't cancel is notified too: the driver when
    the gestor cancels, and the prefeitura's gestores when the driver cancels.
    """
    user = db.session.get(User, user_id)
    if not user or user.role not in (UserRole.GESTOR, UserRole.MOTORISTA):
        raise ForbiddenError("Apenas gestores e motoristas podem cancelar viagens")

    viagem = db.session.get(Viagem, viagem_id, with_for_update=True, populate_existing=True)
    if not viagem:
        raise NotFoundError("Viagem não encontrada")
    _exigir_viagem_da_prefeitura(user, viagem)
    if user.role == UserRole.MOTORISTA and viagem.motorista_id != user.id:
        raise ForbiddenError("Esta viagem não pertence a você")

    if viagem.status in (StatusViagem.FINALIZADA, StatusViagem.CANCELADA):
        raise ValidationError(f"Não é possível cancelar uma viagem com status {viagem.status.name}")

    with transactional(db.session):
        viagem.status = StatusViagem.CANCELADA
        viagem.motivo_cancelamento = motivo or None

        alunos_a_avisar = _alunos_da_viagem_a_avisar(viagem)
        data_formatada = viagem.data.strftime("%d/%m/%Y")
        hora_formatada = viagem.horario_rota.horario_saida.strftime("%H:%M")
        quem = "pelo motorista" if user.role == UserRole.MOTORISTA else "pela prefeitura"
        sufixo_motivo = f" Motivo: {motivo}." if motivo else ""

        for aluno_id in alunos_a_avisar:
            NotificacaoService._criar_notificacao_interna(
                usuario_id=aluno_id,
                titulo="Viagem Cancelada",
                mensagem=(
                    f"Atenção! A viagem da rota agendada para o dia {data_formatada} "
                    f"foi cancelada {quem}.{sufixo_motivo}"
                ),
            )

        texto_aviso = (
            f"A viagem de {data_formatada} às {hora_formatada} foi cancelada {quem}.{sufixo_motivo}"
        )
        if user.role == UserRole.GESTOR:
            if viagem.motorista_id:
                NotificacaoService._criar_notificacao_interna(
                    usuario_id=str(viagem.motorista_id),
                    titulo="Viagem Cancelada",
                    mensagem=texto_aviso,
                )
        else:
            gestores = User.query.filter_by(
                prefeitura_id=user.prefeitura_id, role=UserRole.GESTOR
            ).all()
            for gestor in gestores:
                NotificacaoService._criar_notificacao_interna(
                    usuario_id=str(gestor.id),
                    titulo="Viagem Cancelada",
                    mensagem=f"{user.nome} cancelou: {texto_aviso}",
                )

    audit_logger.log_user_action(
        action="cancelar_viagem", user_id=user_id, resource_type="viagem", resource_id=viagem_id
    )

    return {"message": "Viagem cancelada com sucesso", "alunos_notificados": len(alunos_a_avisar)}


def _info_observadores(viagem: Viagem, agora: datetime) -> dict:
    """Tells the driver whether someone checked the position within the window."""
    solicitada = viagem.localizacao_solicitada_em
    observadores = False
    if solicitada is not None:
        idade = (agora - solicitada).total_seconds()
        observadores = idade <= JANELA_OBSERVADOR_SEGUNDOS
    if observadores:
        intervalo = INTERVALO_COM_OBSERVADOR
    else:
        intervalo = INTERVALO_SEM_OBSERVADOR
    return {"observadores": observadores, "intervalo_sugerido_segundos": intervalo}


def _pedir_localizacao_ao_motorista(viagem: Viagem) -> None:
    motorista = db.session.get(User, viagem.motorista_id) if viagem.motorista_id else None
    if motorista is None:
        return
    NotificacaoService.enviar_push_so_dados(
        motorista,
        {"tipo": "demanda_localizacao", "viagem_id": str(viagem.id)},
        collapse_key=f"demanda_localizacao_{viagem.id}",
    )


def atualizar_localizacao(user_id: str, viagem_id: str, data: dict) -> dict:
    """Updates the driver's GPS, saves telemetry and triggers the auto check-in."""
    user = db.session.get(User, user_id)
    if not user or user.role != UserRole.MOTORISTA:
        raise ForbiddenError("Apenas motoristas podem enviar localização em tempo real")

    viagem = db.session.get(Viagem, viagem_id)
    if not viagem:
        raise NotFoundError("Viagem não encontrada")
    _exigir_viagem_da_prefeitura(user, viagem)
    if viagem.motorista_id != user.id:
        raise ForbiddenError("Esta viagem não pertence a você")

    if viagem.status != StatusViagem.EM_ANDAMENTO:
        raise ValidationError(f"A viagem não está em andamento (Status: {viagem.status.name})")

    agora = datetime.now(UTC)
    observadores = _info_observadores(viagem, agora)

    viagem.motorista_lat = data["latitude"]
    viagem.motorista_lon = data["longitude"]
    viagem.motorista_gps_hora = agora

    rastro = TelemetriaViagem(
        viagem_id=viagem.id, latitude=data["latitude"], longitude=data["longitude"], timestamp=agora
    )
    db.session.add(rastro)
    db.session.commit()

    proximos_pontos = (
        ViagemPonto.query.filter_by(viagem_id=viagem.id, visitado=False)
        .order_by(ViagemPonto.ordem)
        .all()
    )

    if not proximos_pontos:
        return {
            "message": "Todos os pontos já foram visitados. Viagem quase concluída!",
            **observadores,
        }

    proximo_ponto = proximos_pontos[0]
    ponto_geo = proximo_ponto.ponto

    distancia_metros = haversine_distance_meters(
        float(data["latitude"]),
        float(data["longitude"]),
        float(ponto_geo.latitude),
        float(ponto_geo.longitude),
    )

    DISTANCIA_GATILHO = 1000

    if distancia_metros <= DISTANCIA_GATILHO and not proximo_ponto.aviso_aproximacao_enviado:
        alunos_neste_ponto = AlunosConfirmados.query.filter_by(
            viagem_id=viagem.id, confirmacao=True, ponto_embarque_id=ponto_geo.id, embarcou=False
        ).all()

        data_execucao = agora + timedelta(minutes=5)

        for conf in alunos_neste_ponto:
            NotificacaoService._criar_notificacao_interna(
                usuario_id=conf.aluno_id,
                titulo="🚌 O Ônibus está chegando!",
                mensagem=f"O motorista está a aproximadamente {int(distancia_metros)}m do seu ponto de embarque ({ponto_geo.apelido}). Prepare-se!",
            )

            job_id = f"checkin_{viagem.id}_{conf.aluno_id}"

            if not scheduler.get_job(job_id):
                scheduler.add_job(
                    id=job_id,
                    func=realizar_auto_checkin,
                    args=[str(viagem.id), str(conf.aluno_id), 1],
                    trigger="date",
                    run_date=data_execucao,
                )

        proximo_ponto.aviso_aproximacao_enviado = True
        db.session.commit()
        return {
            "message": "Localização salva. Ponto próximo alcançado, notificações e auto-checkin engatilhados!",
            "distancia_metros": int(distancia_metros),
            **observadores,
        }

    return {
        "message": "Localização atualizada silenciosamente com telemetria.",
        "distancia_metros": int(distancia_metros),
        **observadores,
    }


def obter_localizacao_onibus(user_id: str, viagem_id: str, sem_erro: bool = False) -> dict:
    """
    Returns the bus's current location (the driver's GPS) for a trip in progress.
    A student (confirmed on the trip) or the trip's driver may query it.

    A trip not in progress answers 400; with sem_erro it answers 200 without a position, after
    checking access. Opt-in because old apps treat every 200 as a position.
    """
    user = db.session.get(User, user_id)
    if not user:
        raise ForbiddenError("Acesso negado")

    viagem = db.session.get(Viagem, viagem_id)
    if not viagem:
        raise NotFoundError("Viagem não encontrada")

    fora_de_andamento = viagem.status != StatusViagem.EM_ANDAMENTO
    if fora_de_andamento and not sem_erro:
        raise ValidationError(
            "A localização do ônibus só está disponível enquanto a viagem está em andamento."
        )

    if user.role == UserRole.MOTORISTA:
        if viagem.motorista_id != user.id:
            raise ForbiddenError("Apenas o motorista desta viagem pode consultar a localização.")
    elif user.role == UserRole.ALUNO:
        conf = AlunosConfirmados.query.filter_by(viagem_id=viagem.id, aluno_id=user_id).first()
        if not conf or not conf.confirmacao:
            raise ForbiddenError(
                "Você precisa estar confirmado nesta viagem para ver a localização do ônibus."
            )
    else:
        raise ForbiddenError(
            "Apenas alunos confirmados ou o motorista podem consultar a localização do ônibus."
        )

    if fora_de_andamento:
        # No position, nothing to observe: don't mark an observer or wake the driver's app.
        return {"latitude": None, "longitude": None, "atualizado_em": None, "pontos_visitados": []}

    # The driver's own query doesn't count as an observer.
    if user.role != UserRole.MOTORISTA:
        agora = datetime.now(UTC)
        eram_observadores = _info_observadores(viagem, agora)["observadores"]
        viagem.localizacao_solicitada_em = agora
        db.session.commit()
        # Going from no observer to an observer: wake the driver's app.
        if not eram_observadores:
            _pedir_localizacao_ao_motorista(viagem)

    # The student app uses the visited stops to know which one is next.
    pontos_visitados: list[str] = []
    for parada in viagem.pontos_visitados:
        if parada.visitado:
            pontos_visitados.append(str(parada.ponto_id))

    return {
        "latitude": float(viagem.motorista_lat) if viagem.motorista_lat is not None else None,
        "longitude": float(viagem.motorista_lon) if viagem.motorista_lon is not None else None,
        "atualizado_em": (
            viagem.motorista_gps_hora.isoformat() if viagem.motorista_gps_hora else None
        ),
        "pontos_visitados": pontos_visitados,
    }


def atualizar_localizacao_aluno(user_id: str, viagem_id: str, data: dict) -> dict:
    """Updates the student's current GPS coordinates for auto-checkin."""
    user = db.session.get(User, user_id)
    if not user or user.role != UserRole.ALUNO:
        raise ForbiddenError("Apenas alunos podem enviar a localização de embarque.")

    viagem = db.session.get(Viagem, viagem_id)
    if not viagem:
        raise NotFoundError("Viagem não encontrada.")

    if viagem.status != StatusViagem.EM_ANDAMENTO:
        raise ValidationError("A viagem precisa de estar em andamento para rastrear o embarque.")

    conf = AlunosConfirmados.query.filter_by(viagem_id=viagem.id, aluno_id=user_id).first()
    if not conf or not conf.confirmacao:
        raise ForbiddenError("O utilizador não está confirmado nesta viagem.")

    if conf.embarcou:
        return {
            "message": "Embarque já realizado. O rastreio em tempo real pode ser desligado.",
            "embarcou": True,
        }

    agora = datetime.now(UTC)

    conf.aluno_lat = data["latitude"]
    conf.aluno_lon = data["longitude"]
    conf.aluno_gps_hora = agora

    db.session.commit()

    return {
        "message": "Localização do aluno atualizada com sucesso para validação de check-in.",
        "embarcou": False,
    }


def gerar_viagens_periodo(gestor_id: str, dias_futuros: int = 14) -> int:
    """
    Central function to generate trips in bulk for the next N days.
    It can be called both by background jobs and by user actions.

    Returns the total number of trips created. Each day is isolated: a failure on one day
    does not stop the following ones, since before an error on day 3 silently aborted the
    other 11 and the job still logged success.
    """
    hoje = date.today()
    total = 0

    for i in range(dias_futuros):
        data_alvo = hoje + timedelta(days=i)
        try:
            relatorio = gerar_viagens_em_lote(user_id=gestor_id, data_viagem=data_alvo)
            total += relatorio["viagens_criadas"]
        except Exception as e:
            logger.error(f"Falha ao gerar viagens de {data_alvo} para o gestor {gestor_id}: {e}")

    logger.info(f"Gestor {gestor_id}: {total} viagens criadas em {dias_futuros} dias")
    return total
