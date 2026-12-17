"""Routes (Rota) service - route management, subscriptions, schedules."""

import logging
from datetime import date
from typing import Any

from buska_core.exceptions import (
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from buska_core.transaction import transactional
from buska_core.validation import validate_uuid
from sqlalchemy import case, or_
from sqlalchemy.orm import joinedload

from app.core.authz import exigir_motorista_e_onibus_da_prefeitura
from app.extensions import audit_logger
from app.models.base import db
from app.models.enum import DiaDaSemana, SentidoViagem, StatusViagem, UserRole
from app.models.geo import Instituicao, Ponto
from app.models.prefeitura import Prefeitura
from app.models.rota import (
    DiasOperacao,
    HorarioRota,
    Rota,
    RotaAluno,
    RotaInstituicaoOrdem,
    RotaPonto,
    pontos_no_sentido,
)
from app.models.user import User
from app.models.viagem import Viagem
from app.services.viagens_service import (
    exigir_alocacao_possivel,
    exigir_sem_sobreposicao,
    gerar_viagens_da_rota,
    travar_onibus_e_motoristas,
)

logger = logging.getLogger(__name__)


def list_all_rotas(
    user_id: str,
    limit: int = 100,
    offset: int = 0,
    q: str = "",
    uf: str | None = None,
    incluir_outras: bool = False,
) -> list[Rota]:
    """
    Routes visible to the user, paginated and in alphabetical order.

    Gestor and driver see only their own prefeitura's. The student sees their own prefeitura's
    and, with `incluir_outras`, those of active prefeituras that accept outside students. `q`
    searches the route and municipality names; `uf` filters by the municipality's state.

    Raises:
        NotFoundError: If user not found
    """
    validate_uuid(user_id, "User ID")
    user = User.query.get(user_id)
    if not user:
        raise NotFoundError("Usuário não encontrado")

    query = Rota.query.join(Prefeitura, Rota.prefeitura_id == Prefeitura.id)
    if incluir_outras and user.role == UserRole.ALUNO:
        query = query.filter(
            or_(
                Rota.prefeitura_id == user.prefeitura_id,
                (Prefeitura.aceita_alunos_de_fora.is_(True)) & (Prefeitura.ativo.is_(True)),
            )
        )
    else:
        query = query.filter(Rota.prefeitura_id == user.prefeitura_id)

    texto = q.strip()
    if texto:
        padrao = f"%{texto}%"
        query = query.filter(or_(Rota.nome.ilike(padrao), Prefeitura.nome.ilike(padrao)))
    if uf:
        query = query.filter(Prefeitura.estado == uf.upper())

    logger.debug(f"User {user_id} listing routes (incluir_outras={incluir_outras})")
    # The user's own prefeitura routes come first; alphabetical within each group.
    da_propria_prefeitura_primeiro = case((Rota.prefeitura_id == user.prefeitura_id, 0), else_=1)
    return (
        query.options(joinedload(Rota.prefeitura))
        .order_by(da_propria_prefeitura_primeiro, Rota.nome.asc(), Rota.id.asc())
        .offset(offset)
        .limit(limit)
        .all()
    )


def _rota_aberta_a_alunos_de_fora(rota: Rota) -> bool:
    """The route's owner prefeitura is active and accepts students from other prefeituras."""
    prefeitura = db.session.get(Prefeitura, rota.prefeitura_id)
    return bool(prefeitura and prefeitura.ativo and prefeitura.aceita_alunos_de_fora)


def _get_rota_para_leitura(user_id: str, rota_id: str) -> Rota:
    """Route for reading (detail, stops, schedules).

    Gestor and driver: own prefeitura only. Student: own prefeitura, a route they're already
    subscribed to, or a prefeitura that accepts outside students. Never valid for writes.

    Raises: NotFoundError, ForbiddenError
    """
    user = User.query.get(user_id)
    if not user:
        raise NotFoundError("Usuário não encontrado")

    rota = Rota.query.get(rota_id)
    if not rota:
        raise NotFoundError("Rota não encontrada")

    if rota.prefeitura_id == user.prefeitura_id:
        return rota
    if user.role == UserRole.ALUNO:
        inscrito = RotaAluno.query.filter_by(rota_id=rota.id, aluno_id=user.id).first()
        if inscrito is not None or _rota_aberta_a_alunos_de_fora(rota):
            return rota
    raise ForbiddenError("Acesso negado")


def get_abertura_municipal(user_id: str) -> dict[str, Any]:
    """(Gestor) Whether the prefeitura accepts students from other prefeituras."""
    user = User.query.get(user_id)
    if not user or user.role != UserRole.GESTOR:
        raise ForbiddenError("Permissão negada")
    prefeitura = db.session.get(Prefeitura, user.prefeitura_id)
    return {"aceita_alunos_de_fora": bool(prefeitura and prefeitura.aceita_alunos_de_fora)}


def set_abertura_municipal(user_id: str, aceita: bool) -> dict[str, Any]:
    """(Gestor) Turns entry of students from other prefeituras on or off.

    Turning it off only blocks new subscriptions: those already subscribed stay on the route.
    """
    user = User.query.get(user_id)
    if not user or user.role != UserRole.GESTOR:
        raise ForbiddenError("Permissão negada")
    prefeitura = db.session.get(Prefeitura, user.prefeitura_id)
    if prefeitura is None:
        raise NotFoundError("Prefeitura não encontrada")
    with transactional(db.session):
        prefeitura.aceita_alunos_de_fora = aceita
    audit_logger.log_user_action(
        action="abertura_municipal",
        user_id=user_id,
        resource_type="prefeitura",
        resource_id=str(prefeitura.id),
    )
    return {"aceita_alunos_de_fora": aceita}


def _get_rota_do_tenant(user_id: str, rota_id: str) -> Rota:
    """Resolves the route, making sure it belongs to the caller's prefeitura.

    Single guard for the three route reads. Before, `get_by_id` and `get_horarios`
    only compared the prefeitura for GESTOR and MOTORISTA, letting ALUNO through,
    and `get_pontos_by_rota` compared nothing.

    Raises: NotFoundError, ForbiddenError
    """
    user = User.query.get(user_id)
    if not user:
        raise NotFoundError("Usuário não encontrado")

    rota = Rota.query.get(rota_id)
    if not rota:
        raise NotFoundError("Rota não encontrada")

    if rota.prefeitura_id != user.prefeitura_id:
        raise ForbiddenError("Acesso negado")

    return rota


def list_my_rotas(user_id: str) -> list[Rota]:
    """List routes linked to the logged-in user."""
    validate_uuid(user_id, "User ID")
    user = User.query.get(user_id)
    if not user:
        raise NotFoundError("Usuário não encontrado")

    match user.role:
        case UserRole.ALUNO:
            inscricoes = RotaAluno.query.filter_by(aluno_id=user.id).all()
            rota_ids = [i.rota_id for i in inscricoes]
            return Rota.query.filter(Rota.id.in_(rota_ids)).all()
        case UserRole.MOTORISTA:
            return Rota.query.filter_by(motorista_padrao_id=user.id).all()
        case UserRole.GESTOR:
            return Rota.query.filter_by(prefeitura_id=user.prefeitura_id).all()
        case _:
            return []


def gerenciar_inscricao_aluno(user_id: str, rota_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """
    Manage student subscription to a route.

    Args:
        user_id: ID of the student
        rota_id: ID of the route
        data: Dictionary with 'acao' field ('inscrever' or 'desinscrever')

    Returns:
        Success message dictionary

    Raises:
        ForbiddenError: If user is not a student or route is from different prefeitura
        NotFoundError: If user or route not found
        ValidationError: If action is invalid
    """
    validate_uuid(user_id, "User ID")
    validate_uuid(rota_id, "Rota ID")

    aluno = db.session.get(User, user_id)
    if not aluno or str(getattr(aluno, "role", "")) != "ALUNO":
        logger.warning(f"Non-student {user_id} attempted route subscription")
        raise ForbiddenError("Apenas alunos podem se inscrever")

    rota = db.session.get(Rota, rota_id)
    if not rota:
        raise NotFoundError("Rota não encontrada")

    acao = data.get("acao")
    # The student's own prefeitura always works. Another only if it accepts outside students, and
    # only for joining: leaving stays possible even after the prefeitura closes entry.
    de_fora_permitido = acao == "inscrever" and _rota_aberta_a_alunos_de_fora(rota)
    de_fora_saindo = (
        acao == "desinscrever"
        and RotaAluno.query.filter_by(rota_id=rota.id, aluno_id=aluno.id).first() is not None
    )
    if rota.prefeitura_id != aluno.prefeitura_id and not (de_fora_permitido or de_fora_saindo):
        audit_logger.log_security_event(
            event_type="cross_tenant_subscription_attempt",
            severity="high",
            user_id=user_id,
            details={"rota_id": rota_id, "rota_prefeitura": rota.prefeitura_id},
        )
        raise ForbiddenError("Acesso negado a esta rota")

    if not acao or acao not in ["inscrever", "desinscrever"]:
        raise ValidationError("Ação inválida. Use 'inscrever' ou 'desinscrever'.")

    inscricao_existente = RotaAluno.query.filter_by(rota_id=rota.id, aluno_id=aluno.id).first()

    if acao == "inscrever":
        if inscricao_existente:
            return {"message": "Aluno já inscrito nesta rota"}

        with transactional(db.session):
            nova_inscricao = RotaAluno(rota_id=rota.id, aluno_id=aluno.id)
            db.session.add(nova_inscricao)

        audit_logger.log_user_action(
            action="subscribe_route",
            user_id=user_id,
            resource_type="rota",
            resource_id=rota_id,
        )
        logger.info(f"Student {user_id} subscribed to route {rota_id}")
        return {"message": "Inscrição realizada com sucesso"}

    if not inscricao_existente:
        raise NotFoundError("Aluno não está inscrito nesta rota")

    with transactional(db.session):
        db.session.delete(inscricao_existente)

    audit_logger.log_user_action(
        action="unsubscribe_route",
        user_id=user_id,
        resource_type="rota",
        resource_id=rota_id,
    )
    logger.info(f"Student {user_id} unsubscribed from route {rota_id}")
    return {"message": "Inscrição removida com sucesso"}


def _inscricao_do_aluno(user_id: str, rota_id: str) -> RotaAluno:
    """The student's subscription on the route. Anyone who isn't a subscribed student gets 403."""
    user = db.session.get(User, validate_uuid(user_id, "User ID"))
    if not user or user.role != UserRole.ALUNO:
        raise ForbiddenError("Apenas alunos podem usar este recurso")
    inscricao = db.session.get(RotaAluno, (validate_uuid(rota_id, "Rota ID"), user.id))
    if inscricao is None:
        raise ForbiddenError("Você não está inscrito nesta rota")
    return inscricao


def _ponto_resumo(ponto: Ponto | None) -> dict[str, Any] | None:
    if ponto is None:
        return None
    return {"id": str(ponto.id), "apelido": ponto.apelido}


def _padroes_resposta(inscricao: RotaAluno) -> dict[str, Any]:
    return {
        "rota_id": str(inscricao.rota_id),
        "ponto_embarque": _ponto_resumo(inscricao.ponto_embarque_padrao),  # type: ignore[arg-type, unused-ignore]
        "ponto_desembarque": _ponto_resumo(
            inscricao.ponto_desembarque_padrao  # type: ignore[arg-type, unused-ignore]
        ),
    }


def get_meu_ponto_embarque(user_id: str, rota_id: str) -> dict[str, Any]:
    return _padroes_resposta(_inscricao_do_aluno(user_id, rota_id))


def set_meu_ponto_embarque(user_id: str, rota_id: str, data: dict[str, Any]) -> dict[str, Any]:
    """The student picks, among the route's stops, where they usually board and get off."""
    inscricao = _inscricao_do_aluno(user_id, rota_id)
    if data.get("ponto_embarque_id") is None and data.get("ponto_desembarque_id") is None:
        raise ValidationError(
            "Informe ponto_embarque_id ou ponto_desembarque_id",
            details={"field": "ponto_embarque_id"},
        )

    for campo in ("ponto_embarque_id", "ponto_desembarque_id"):
        ponto_id = data.get(campo)
        if ponto_id is None:
            continue
        na_rota = RotaPonto.query.filter_by(rota_id=inscricao.rota_id, ponto_id=ponto_id).first()
        if na_rota is None:
            raise ValidationError("O ponto não pertence a esta rota", details={"field": campo})

    with transactional(db.session):
        if data.get("ponto_embarque_id") is not None:
            inscricao.ponto_embarque_padrao_id = data["ponto_embarque_id"]
        if data.get("ponto_desembarque_id") is not None:
            inscricao.ponto_desembarque_padrao_id = data["ponto_desembarque_id"]
    return _padroes_resposta(inscricao)


def esquecer_meu_ponto_embarque(user_id: str, rota_id: str) -> dict[str, Any]:
    """Clears both remembered choices: the app asks again on every confirmation."""
    inscricao = _inscricao_do_aluno(user_id, rota_id)
    with transactional(db.session):
        inscricao.ponto_embarque_padrao_id = None
        inscricao.ponto_desembarque_padrao_id = None
    return _padroes_resposta(inscricao)


def create_rota(gestor_id: str, data: dict[str, Any]) -> Rota:
    """
    Create a new route with optional points and schedules.

    Raises: ForbiddenError, ValidationError, AppError
    """
    user = db.session.get(User, gestor_id)
    if not user or user.role not in (UserRole.GESTOR, UserRole.MOTORISTA):
        raise ForbiddenError("Permissão negada")

    nome = data.get("nome")
    if not nome:
        raise ValidationError("Nome da rota é obrigatório")

    with transactional(db.session):
        # A driver who creates the route becomes its default driver.
        motorista_id = data.get("motorista_padrao_id")
        if not motorista_id and user.role == UserRole.MOTORISTA:
            motorista_id = user.id
        exigir_motorista_e_onibus_da_prefeitura(
            user.prefeitura_id, motorista_id, data.get("veiculo_padrao_id")
        )

        rota = Rota(
            nome=nome,
            motorista_padrao_id=motorista_id,
            veiculo_padrao_id=data.get("veiculo_padrao_id"),
            duracao_estimada_minutos=data.get("duracao_estimada_minutos"),
            prefeitura_id=user.prefeitura_id,
        )

        db.session.add(rota)
        db.session.flush()

        if "pontos" in data:
            for p_data in data["pontos"]:
                ponto_id = p_data.get("ponto_id")
                ordem = p_data.get("ordem", 0)
                sentido = p_data.get("sentido", "AMBOS")

                if ponto_id:
                    _exigir_ponto_da_prefeitura(ponto_id, rota.prefeitura_id)
                    rota_ponto = RotaPonto(
                        rota_id=rota.id, ponto_id=ponto_id, ordem=ordem, sentido=sentido
                    )
                    db.session.add(rota_ponto)
                elif "latitude" in p_data and "longitude" in p_data:
                    novo_ponto = Ponto(
                        prefeitura_id=user.prefeitura_id,
                        latitude=p_data["latitude"],
                        longitude=p_data["longitude"],
                        apelido=p_data.get("apelido", f"Ponto {ordem}"),
                    )
                    db.session.add(novo_ponto)
                    db.session.flush()

                    rota_ponto = RotaPonto(
                        rota_id=rota.id, ponto_id=novo_ponto.id, ordem=ordem, sentido=sentido
                    )
                    db.session.add(rota_ponto)

        if "horarios" in data:
            for h_data in data["horarios"]:
                novo_horario = HorarioRota(
                    rota_id=rota.id,
                    horario_saida=h_data["horario_saida"],
                    sentido=h_data["sentido"],
                )
                db.session.add(novo_horario)
                db.session.flush()

                dias_list = h_data.get("dias", [])
                for dia_str in dias_list:
                    if dia_str in ["SEG", "TER", "QUA", "QUI", "SEX", "SAB", "DOM"]:
                        novo_dia = DiasOperacao(horario_rota_id=novo_horario.id, dia=dia_str)
                        db.session.add(novo_dia)

    gerar_viagens_da_rota(rota.id)

    return rota


def _exigir_ponto_da_prefeitura(ponto_id: Any, prefeitura_id: Any) -> None:
    ponto = Ponto.query.get(ponto_id)
    if not ponto:
        raise NotFoundError(f"Ponto {ponto_id} não encontrado")
    if ponto.prefeitura_id != prefeitura_id:
        raise ForbiddenError(f"O ponto {ponto_id} pertence a outra prefeitura")


def add_ponto(gestor_id: str, rota_id: str, data: dict[str, Any]) -> None:
    """
    Add points to a route.

    Raises: ForbiddenError, NotFoundError, ValidationError, AppError
    """
    user = User.query.get(gestor_id)

    if not user or user.role not in (UserRole.GESTOR, UserRole.MOTORISTA):
        raise ForbiddenError("Permissão negada")

    rota = Rota.query.get(rota_id)
    if not rota:
        raise NotFoundError("Rota não encontrada")

    if rota.prefeitura_id != user.prefeitura_id:
        raise ForbiddenError("Acesso negado")

    pontos = data.get("pontos", [])
    if not pontos or not isinstance(pontos, list):
        raise ValidationError("A rota deve conter pelo menos um ponto válido")

    with transactional(db.session):
        RotaPonto.query.filter_by(rota_id=rota.id).delete()
        db.session.flush()

        for p in pontos:
            ponto_id = p.get("ponto_id")
            ordem = p.get("ordem", 1)
            sentido = p.get("sentido", "AMBOS")

            if ponto_id:
                _exigir_ponto_da_prefeitura(ponto_id, rota.prefeitura_id)
                novo_rota_ponto = RotaPonto(
                    rota_id=rota.id, ponto_id=ponto_id, ordem=ordem, sentido=sentido
                )
                db.session.add(novo_rota_ponto)

            else:
                nome_p = p.get("nome")
                lat = p.get("latitude")
                lon = p.get("longitude")

                if not nome_p or lat is None or lon is None:
                    raise ValidationError("Ponto novo exige nome, latitude e longitude")

                ponto = Ponto(
                    prefeitura_id=rota.prefeitura_id,
                    apelido=nome_p,
                    latitude=lat,
                    longitude=lon,
                )
                db.session.add(ponto)
                db.session.flush()

                novo_rota_ponto = RotaPonto(
                    rota_id=rota.id, ponto_id=ponto.id, ordem=ordem, sentido=sentido
                )
                db.session.add(novo_rota_ponto)


def add_horario(gestor_id: str, rota_id: str, data: dict[str, Any]) -> HorarioRota:
    """
    Add a schedule to a route.

    Raises: ForbiddenError, NotFoundError, ValidationError, AppError
    """
    user = User.query.get(gestor_id)
    if not user or user.role != UserRole.GESTOR:
        raise ForbiddenError("Apenas gestores gerenciam horários")

    rota = Rota.query.get(rota_id)
    if not rota:
        raise NotFoundError("Rota não encontrada")

    if rota.prefeitura_id != user.prefeitura_id:
        raise ForbiddenError("Acesso negado")

    dias_list = data.get("dias", [])
    if not dias_list:
        raise ValidationError("Selecione pelo menos um dia da semana")

    with transactional(db.session):
        novo_horario = HorarioRota(
            rota_id=rota.id,
            horario_saida=data.get("horario_saida"),
            sentido=SentidoViagem(data.get("sentido")),
        )
        db.session.add(novo_horario)
        db.session.flush()

        for dia_str in dias_list:
            novo_dia = DiasOperacao(horario_rota_id=novo_horario.id, dia=DiaDaSemana(dia_str))
            db.session.add(novo_dia)

    gerar_viagens_da_rota(rota.id)

    return novo_horario


def get_horarios(user_id: str, rota_id: str) -> list:
    """
    Get schedules for a route.

    Raises: NotFoundError, ForbiddenError
    """
    rota = _get_rota_para_leitura(user_id, rota_id)
    return rota.grade_horarios


def get_by_id(user_id: str, rota_id: str) -> Rota:
    """
    Get route by ID.

    Raises: NotFoundError, ForbiddenError
    """
    return _get_rota_para_leitura(user_id, rota_id)


def update_rota(user_id: str, rota_id: str, data: dict[str, Any]) -> Rota:
    """
    Update route name, driver, vehicle, or estimated trip duration.

    Args:
        user_id: ID of the gestor updating the route
        rota_id: ID of the route to update
        data: Dictionary with fields to update

    Returns:
        Updated Rota object

    Raises:
        ForbiddenError: If user is not a gestor or resource ownership violation
        NotFoundError: If user or route not found
        AppError: If database operation fails
    """
    validate_uuid(user_id, "User ID")
    validate_uuid(rota_id, "Rota ID")

    user = User.query.get(user_id)
    if not user or user.role != UserRole.GESTOR:
        logger.warning(f"Non-gestor {user_id} attempted to update route {rota_id}")
        raise ForbiddenError("Permissão negada")

    rota = Rota.query.get(rota_id)
    if not rota:
        raise NotFoundError("Rota não encontrada")

    if rota.prefeitura_id != user.prefeitura_id:
        audit_logger.log_security_event(
            event_type="unauthorized_route_update",
            severity="high",
            user_id=user_id,
            details={
                "rota_id": rota_id,
                "user_prefeitura": user.prefeitura_id,
                "rota_prefeitura": rota.prefeitura_id,
            },
        )
        logger.warning(
            f"Cross-tenant route update attempt: user {user_id} tried to update "
            f"route {rota_id} from different prefeitura"
        )
        raise ForbiddenError("Acesso negado")

    updated_fields: list[str] = []

    exigir_motorista_e_onibus_da_prefeitura(
        rota.prefeitura_id, data.get("motorista_padrao_id"), data.get("veiculo_padrao_id")
    )

    with transactional(db.session):
        if "nome" in data:
            rota.nome = data.get("nome")
            updated_fields.append("nome")

        if "motorista_padrao_id" in data:
            rota.motorista_padrao_id = data.get("motorista_padrao_id")
            updated_fields.append("motorista_padrao_id")

        if "veiculo_padrao_id" in data:
            rota.veiculo_padrao_id = data.get("veiculo_padrao_id")
            updated_fields.append("veiculo_padrao_id")

        if "duracao_estimada_minutos" in data:
            rota.duracao_estimada_minutos = data.get("duracao_estimada_minutos")
            updated_fields.append("duracao_estimada_minutos")

        # Future trips were already generated with the old driver, bus and duration.
        if {"motorista_padrao_id", "veiculo_padrao_id", "duracao_estimada_minutos"} & data.keys():
            viagens_futuras = (
                db.session.query(Viagem)
                .join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
                .filter(
                    HorarioRota.rota_id == rota.id,
                    Viagem.status == StatusViagem.AGENDADA,
                    Viagem.data >= date.today(),
                )
                .all()
            )
            novos = []
            for viagem in viagens_futuras:
                motorista_id = (
                    rota.motorista_padrao_id
                    if "motorista_padrao_id" in data
                    else viagem.motorista_id
                )
                veiculo_id = (
                    rota.veiculo_padrao_id if "veiculo_padrao_id" in data else viagem.veiculo_id
                )
                # An old trip generated without a bus gets the route's instead of blocking the change.
                novos.append((viagem, motorista_id, veiculo_id or rota.veiculo_padrao_id))
            # Lock before changing trips: the same order as starting a trip.
            travar_onibus_e_motoristas([n[2] for n in novos], [n[1] for n in novos])
            # Only the duration changed: driver and bus are the same, they just must not overlap.
            exigir = (
                exigir_alocacao_possivel
                if {"motorista_padrao_id", "veiculo_padrao_id"} & data.keys()
                else exigir_sem_sobreposicao
            )
            for viagem, motorista_id, veiculo_id in novos:
                viagem.motorista_id = motorista_id
                viagem.veiculo_id = veiculo_id
                exigir(
                    viagem.data,
                    viagem.horario_rota,
                    viagem.motorista_id,
                    viagem.veiculo_id,
                    viagem.id,
                )

    # A route without a bus generated no trips; once it gets one, create the missing ones.
    if data.get("veiculo_padrao_id"):
        gerar_viagens_da_rota(rota.id)

    audit_logger.log_user_action(
        action="update",
        user_id=user_id,
        resource_type="rota",
        resource_id=rota_id,
        details={"updated_fields": updated_fields},
    )
    logger.info(f"Route {rota_id} updated by {user_id}: {', '.join(updated_fields)}")

    return rota


def delete_rota(user_id: str, rota_id: str) -> None:
    """
    Delete a route.

    Args:
        user_id: ID of the gestor deleting the route
        rota_id: ID of the route to delete

    Raises:
        ForbiddenError: If user is not a gestor or resource ownership violation
        NotFoundError: If user or route not found
        AppError: If database operation fails
    """
    validate_uuid(user_id, "User ID")
    validate_uuid(rota_id, "Rota ID")

    user = User.query.get(user_id)
    if not user or user.role != UserRole.GESTOR:
        logger.warning(f"Non-gestor {user_id} attempted to delete route {rota_id}")
        raise ForbiddenError("Permissão negada")

    rota = Rota.query.get(rota_id)
    if not rota:
        raise NotFoundError("Rota não encontrada")

    if rota.prefeitura_id != user.prefeitura_id:
        audit_logger.log_security_event(
            event_type="unauthorized_route_deletion",
            severity="critical",
            user_id=user_id,
            details={
                "rota_id": rota_id,
                "user_prefeitura": user.prefeitura_id,
                "rota_prefeitura": rota.prefeitura_id,
            },
        )
        logger.error(
            f"Critical: Cross-tenant route deletion attempt by user {user_id} on route {rota_id}"
        )
        raise ForbiddenError("Acesso negado")

    rota_nome = rota.nome
    with transactional(db.session):
        db.session.delete(rota)

    audit_logger.log_user_action(
        action="delete",
        user_id=user_id,
        resource_type="rota",
        resource_id=rota_id,
        details={"rota_nome": rota_nome},
    )
    logger.info(f"Route {rota_id} ({rota_nome}) deleted by gestor {user_id}")


def _endereco_em_texto(endereco: Any) -> str | None:
    """Street, number and district on one line, so the student recognizes the stop. None without data."""
    if endereco is None:
        return None
    rua = endereco.logradouro
    if rua and endereco.numero:
        rua = f"{rua}, {endereco.numero}"
    partes = []
    for parte in (rua, endereco.bairro):
        if parte:
            partes.append(parte)
    if not partes:
        return None
    return " - ".join(partes)


def get_pontos_by_rota(
    user_id: str, rota_id: str, sentido: str | None = None
) -> list[dict[str, Any]]:
    """Route stops in order. With `sentido` (IDA or VOLTA), only those valid in that direction."""
    _get_rota_para_leitura(user_id, rota_id)

    rota_pontos = (
        RotaPonto.query.filter_by(rota_id=rota_id)
        .options(
            joinedload(RotaPonto.ponto).joinedload(Ponto.instituicao),
            joinedload(RotaPonto.ponto).joinedload(Ponto.endereco),
        )
        .order_by(RotaPonto.ordem.asc())
        .all()
    )

    resultado = []
    for rp in pontos_no_sentido(rota_pontos, sentido):
        ponto = rp.ponto
        instituicao = None
        if ponto.instituicao:
            instituicao = {
                "id": str(ponto.instituicao.id),
                "nome": ponto.instituicao.nome,
                "tipo": ponto.instituicao.tipo.value,
            }
        resultado.append(
            {
                "id": str(ponto.id),
                "apelido": ponto.apelido,
                "latitude": float(ponto.latitude),
                "longitude": float(ponto.longitude),
                "ordem": rp.ordem,
                "sentido": rp.sentido,
                "instituicao": instituicao,
                "endereco": _endereco_em_texto(ponto.endereco),
            }
        )

    return resultado


def _lista_ordem_instituicoes(rota_id: Any) -> list[dict[str, Any]]:
    linhas = (
        RotaInstituicaoOrdem.query.filter_by(rota_id=rota_id)
        .options(joinedload(RotaInstituicaoOrdem.instituicao))
        .order_by(RotaInstituicaoOrdem.ordem.asc())
        .all()
    )
    resultado = []
    for linha in linhas:
        resultado.append(
            {
                "instituicao_id": str(linha.instituicao_id),
                "nome": linha.instituicao.nome,
                "tipo": linha.instituicao.tipo.value,
                "ordem": linha.ordem,
            }
        )
    return resultado


def _exige_gestor_ou_motorista(user_id: str) -> None:
    user = db.session.get(User, user_id)
    if not user or user.role not in (UserRole.GESTOR, UserRole.MOTORISTA):
        raise ForbiddenError("Permissão negada")


def get_ordem_instituicoes(user_id: str, rota_id: str) -> list[dict[str, Any]]:
    """Saved order of the route's institutions (only what was already saved).

    Raises: NotFoundError, ForbiddenError
    """
    rota = _get_rota_do_tenant(user_id, rota_id)
    _exige_gestor_ou_motorista(user_id)
    return _lista_ordem_instituicoes(rota.id)


def set_ordem_instituicoes(
    user_id: str, rota_id: str, instituicao_ids: list[Any]
) -> list[dict[str, Any]]:
    """Replaces the whole order of the route's institutions (0..n-1).

    Raises: NotFoundError, ForbiddenError, ValidationError
    """
    rota = _get_rota_do_tenant(user_id, rota_id)
    _exige_gestor_ou_motorista(user_id)

    ids = list(instituicao_ids)
    if len(set(ids)) != len(ids):
        raise ValidationError("Instituições repetidas na lista")

    if ids:
        encontradas = Instituicao.query.filter(Instituicao.id.in_(ids)).all()
        if len(encontradas) != len(ids):
            raise ValidationError("Instituição não encontrada")
        for inst in encontradas:
            if inst.prefeitura_id != rota.prefeitura_id:
                raise ValidationError("Instituição de outra prefeitura")

    with transactional(db.session):
        RotaInstituicaoOrdem.query.filter_by(rota_id=rota.id).delete()
        for posicao, inst_id in enumerate(ids):
            db.session.add(
                RotaInstituicaoOrdem(rota_id=rota.id, instituicao_id=inst_id, ordem=posicao)
            )

    return _lista_ordem_instituicoes(rota.id)
