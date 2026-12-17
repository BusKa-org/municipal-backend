"""Listas paginadas e relatório do painel do gestor. Só leitura, sempre da prefeitura de quem pede.

As ações (aprovar, cancelar, cadastrar) ficam nos services de cada assunto.
"""

from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import case, func, literal, or_, select

from app.core.authz import get_gestor_or_403
from app.models.base import db
from app.models.enum import StatusOcorrencia, StatusViagem, UserStatus
from app.models.geo import Instituicao
from app.models.ocorrencia import Ocorrencia
from app.models.onibus import Onibus
from app.models.prefeitura import Prefeitura
from app.models.rota import HorarioRota, Rota, RotaAluno, RotaPonto
from app.models.user import Aluno, Motorista, User
from app.models.viagem import AlunosConfirmados, Viagem

FUSO = ZoneInfo("America/Sao_Paulo")


def hoje() -> date:
    return datetime.now(FUSO).date()


def tolerancia_de_saida(prefeitura_id: Any) -> timedelta:
    minutos = db.session.query(Prefeitura.tolerancia_minutos).filter_by(id=prefeitura_id).scalar()
    return timedelta(minutes=minutos)


def pagina(
    consulta: Any, filtros: dict[str, Any], montar: Callable[[Any], dict[str, Any]]
) -> dict[str, Any]:
    """`consulta` já filtrada e ordenada. O total conta todas as páginas."""
    total = consulta.order_by(None).count()
    itens = []
    for linha in consulta.limit(filtros["limit"]).offset(filtros["offset"]):
        itens.append(montar(linha))
    return {"items": itens, "total": total}


def buscar(consulta: Any, texto: str, *colunas: Any) -> Any:
    if not texto:
        return consulta
    condicoes = []
    for coluna in colunas:
        condicoes.append(coluna.icontains(texto, autoescape=True))
    return consulta.filter(or_(*condicoes))


def _contar(coluna: Any, *condicoes: Any) -> Any:
    return select(func.count(coluna)).where(*condicoes).scalar_subquery()


# ---------- Viagens ----------


def _linhas_de_viagem(prefeitura_id: Any, inicio: date, fim: date) -> Any:
    """Uma linha por viagem das rotas da prefeitura, já com o total de confirmados."""
    return (
        db.session.query(
            Viagem.id,
            Viagem.data,
            Viagem.status,
            Viagem.motivo_cancelamento,
            HorarioRota.horario_saida,
            HorarioRota.sentido,
            Rota.nome.label("rota"),
            Motorista.nome.label("motorista"),
            Onibus.placa,
            Onibus.capacidade,
            _contar(
                AlunosConfirmados.aluno_id,
                AlunosConfirmados.viagem_id == Viagem.id,
                AlunosConfirmados.confirmacao.is_(True),
            ).label("confirmados"),
        )
        .join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .join(Rota, HorarioRota.rota_id == Rota.id)
        .outerjoin(Motorista, Viagem.motorista_id == Motorista.id)
        .outerjoin(Onibus, Viagem.veiculo_id == Onibus.id)
        .filter(Rota.prefeitura_id == prefeitura_id, Viagem.data.between(inicio, fim))
    )


def viagens(gestor_id: str, filtros: dict[str, Any]) -> dict[str, Any]:
    """Viagens do período (hoje, sem datas). Em um dia só, as em andamento vêm primeiro."""
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    inicio = filtros["data_inicio"] or hoje()
    fim = filtros["data_fim"] or inicio
    consulta = _linhas_de_viagem(prefeitura_id, inicio, fim)
    if filtros["status"]:
        consulta = consulta.filter(Viagem.status == filtros["status"])
    consulta = buscar(consulta, filtros["q"], Rota.nome, Motorista.nome)
    ordem = [Viagem.data, HorarioRota.horario_saida, Viagem.id]
    if inicio == fim:
        ordem.insert(
            0,
            case(
                (Viagem.status == StatusViagem.EM_ANDAMENTO, 0),
                (Viagem.status == StatusViagem.AGENDADA, 1),
                (Viagem.status == StatusViagem.FINALIZADA, 2),
                else_=3,
            ),
        )

    def montar(viagem: Any) -> dict[str, Any]:
        return {
            "id": str(viagem.id),
            "data": viagem.data.isoformat(),
            "horario": viagem.horario_saida.strftime("%H:%M"),
            "sentido": viagem.sentido.value,
            "rota": viagem.rota,
            "motorista": viagem.motorista,
            "placa": viagem.placa,
            "confirmados": viagem.confirmados,
            "lugares": viagem.capacidade,
            "status": viagem.status.value,
            "motivo_cancelamento": viagem.motivo_cancelamento,
        }

    return pagina(consulta.order_by(*ordem), filtros, montar)


# ---------- Cadastros ----------


def rotas(gestor_id: str, filtros: dict[str, Any]) -> dict[str, Any]:
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    consulta = (
        db.session.query(
            Rota.id,
            Rota.nome,
            Rota.versao,
            Rota.motorista_padrao_id,
            Rota.veiculo_padrao_id,
            Motorista.nome.label("motorista"),
            Onibus.placa,
            _contar(RotaPonto.ponto_id, RotaPonto.rota_id == Rota.id).label("paradas"),
            _contar(RotaAluno.aluno_id, RotaAluno.rota_id == Rota.id).label("alunos"),
            _contar(HorarioRota.id, HorarioRota.rota_id == Rota.id).label("horarios"),
        )
        .outerjoin(Motorista, Rota.motorista_padrao_id == Motorista.id)
        .outerjoin(Onibus, Rota.veiculo_padrao_id == Onibus.id)
        .filter(Rota.prefeitura_id == prefeitura_id)
    )
    consulta = buscar(consulta, filtros["q"], Rota.nome, Motorista.nome, Onibus.placa)

    def montar(rota: Any) -> dict[str, Any]:
        return {
            "id": str(rota.id),
            "nome": rota.nome,
            "versao": rota.versao,
            "motorista_id": str(rota.motorista_padrao_id) if rota.motorista_padrao_id else None,
            "veiculo_id": str(rota.veiculo_padrao_id) if rota.veiculo_padrao_id else None,
            "motorista": rota.motorista,
            "placa": rota.placa,
            "paradas": rota.paradas,
            "alunos": rota.alunos,
            "horarios": rota.horarios,
        }

    return pagina(consulta.order_by(Rota.nome, Rota.id), filtros, montar)


def alunos(gestor_id: str, filtros: dict[str, Any]) -> dict[str, Any]:
    """Alunos da prefeitura. CPF, endereço e responsável ficam fora: a lista não precisa deles."""
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    consulta = (
        db.session.query(
            Aluno.id,
            Aluno.nome,
            Aluno.email,
            Aluno.telefone,
            Aluno.status,
            Aluno.created_at,
            Instituicao.nome.label("instituicao"),
            _contar(RotaAluno.rota_id, RotaAluno.aluno_id == Aluno.id).label("rotas"),
        )
        .outerjoin(Instituicao, Aluno.instituicao_id == Instituicao.id)
        .filter(Aluno.prefeitura_id == prefeitura_id)
    )
    if filtros["status"]:
        consulta = consulta.filter(Aluno.status == filtros["status"])
    consulta = buscar(consulta, filtros["q"], Aluno.nome, Aluno.email, Instituicao.nome)
    # Quem espera aprovação vem primeiro.
    em_analise_primeiro = case((Aluno.status == UserStatus.PENDING_APPROVAL, 0), else_=1)

    def montar(aluno: Any) -> dict[str, Any]:
        return {
            "id": str(aluno.id),
            "nome": aluno.nome,
            "email": aluno.email,
            "telefone": aluno.telefone,
            "status": aluno.status.value,
            "instituicao": aluno.instituicao,
            "rotas": aluno.rotas,
            "cadastrado_em": aluno.created_at.isoformat() if aluno.created_at else None,
        }

    return pagina(consulta.order_by(em_analise_primeiro, Aluno.nome, Aluno.id), filtros, montar)


def motoristas(gestor_id: str, filtros: dict[str, Any]) -> dict[str, Any]:
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    consulta = db.session.query(
        Motorista.id,
        Motorista.nome,
        Motorista.email,
        Motorista.telefone,
        _contar(Rota.id, Rota.motorista_padrao_id == Motorista.id).label("rotas"),
    ).filter(Motorista.prefeitura_id == prefeitura_id)
    consulta = buscar(consulta, filtros["q"], Motorista.nome, Motorista.email)

    def montar(motorista: Any) -> dict[str, Any]:
        return {
            "id": str(motorista.id),
            "nome": motorista.nome,
            "email": motorista.email,
            "telefone": motorista.telefone,
            "rotas": motorista.rotas,
        }

    return pagina(consulta.order_by(Motorista.nome, Motorista.id), filtros, montar)


def veiculos(gestor_id: str, filtros: dict[str, Any]) -> dict[str, Any]:
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    consulta = db.session.query(
        Onibus.id,
        Onibus.placa,
        Onibus.modelo,
        Onibus.capacidade,
        Onibus.versao,
        _contar(Rota.id, Rota.veiculo_padrao_id == Onibus.id).label("rotas"),
    ).filter(Onibus.prefeitura_id == prefeitura_id)
    consulta = buscar(consulta, filtros["q"], Onibus.placa, Onibus.modelo)

    def montar(veiculo: Any) -> dict[str, Any]:
        return {
            "id": str(veiculo.id),
            "placa": veiculo.placa,
            "modelo": veiculo.modelo,
            "capacidade": veiculo.capacidade,
            "versao": veiculo.versao,
            "rotas": veiculo.rotas,
        }

    return pagina(consulta.order_by(Onibus.placa), filtros, montar)


# ---------- Ocorrências ----------


def consulta_de_ocorrencias(prefeitura_id: Any, *colunas: Any) -> Any:
    """Ocorrências de quem é da prefeitura ou de viagem de uma rota dela (aluno de fora)."""
    return (
        db.session.query(*colunas)
        .select_from(Ocorrencia)
        .join(User, Ocorrencia.autor_id == User.id)
        .outerjoin(Viagem, Ocorrencia.viagem_id == Viagem.id)
        .outerjoin(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .outerjoin(Rota, HorarioRota.rota_id == Rota.id)
        .filter(or_(User.prefeitura_id == prefeitura_id, Rota.prefeitura_id == prefeitura_id))
    )


def ocorrencias(gestor_id: str, filtros: dict[str, Any]) -> dict[str, Any]:
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    consulta = consulta_de_ocorrencias(
        prefeitura_id,
        Ocorrencia.id,
        Ocorrencia.tipo,
        Ocorrencia.descricao,
        Ocorrencia.status,
        Ocorrencia.created_at,
        User.nome.label("autor"),
        User.prefeitura_id.label("prefeitura_do_autor"),
        Rota.nome.label("rota"),
    )
    if filtros["status"]:
        consulta = consulta.filter(Ocorrencia.status == filtros["status"])
    if filtros["tipo"]:
        consulta = consulta.filter(Ocorrencia.tipo == filtros["tipo"])
    consulta = buscar(consulta, filtros["q"], Ocorrencia.descricao, Rota.nome)
    abertas_primeiro = case((Ocorrencia.status == StatusOcorrencia.ABERTA, 0), else_=1)

    def montar(ocorrencia: Any) -> dict[str, Any]:
        # O gestor não vê o nome de aluno de outro município, como na lista de confirmados.
        da_casa = ocorrencia.prefeitura_do_autor == prefeitura_id
        return {
            "id": str(ocorrencia.id),
            "tipo": ocorrencia.tipo.value,
            "descricao": ocorrencia.descricao,
            "status": ocorrencia.status.value,
            "criada_em": ocorrencia.created_at.isoformat(),
            "autor": ocorrencia.autor if da_casa else "Aluno de outro município",
            "rota": ocorrencia.rota,
        }

    return pagina(
        consulta.order_by(abertas_primeiro, Ocorrencia.created_at.desc(), Ocorrencia.id),
        filtros,
        montar,
    )


# ---------- Relatório ----------


def _viagens_do_relatorio(prefeitura_id: Any, filtros: dict[str, Any]) -> Any:
    """Uma linha por viagem prevista até hoje, com o que o relatório soma."""
    # Sem motorista, o início é quando o primeiro aluno compartilha, e não a saída do ônibus.
    iniciada = Viagem.inicio_real.isnot(None) & Viagem.motorista_id.isnot(None)
    limite = func.timezone(
        "America/Sao_Paulo",
        Viagem.data + HorarioRota.horario_saida + literal(tolerancia_de_saida(prefeitura_id)),
    )
    consulta = (
        db.session.query(
            Viagem.data,
            Viagem.status,
            Viagem.km_real,
            Rota.id.label("rota_id"),
            Rota.nome.label("rota"),
            Onibus.capacidade.label("lugares"),
            _contar(
                AlunosConfirmados.aluno_id,
                AlunosConfirmados.viagem_id == Viagem.id,
                AlunosConfirmados.confirmacao.is_(True),
            ).label("confirmados"),
            iniciada.label("iniciada"),
            (iniciada & (Viagem.inicio_real <= limite)).label("no_horario"),
        )
        .join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .join(Rota, HorarioRota.rota_id == Rota.id)
        .outerjoin(Onibus, Viagem.veiculo_id == Onibus.id)
        .filter(
            Rota.prefeitura_id == prefeitura_id,
            Viagem.data.between(filtros["data_inicio"], min(filtros["data_fim"], hoje())),
        )
    )
    if filtros["rota_id"]:
        consulta = consulta.filter(Rota.id.in_(filtros["rota_id"]))
    return consulta.subquery()


def _somas(v: Any) -> list[Any]:
    realizada = v.c.status == StatusViagem.FINALIZADA
    com_lugar = realizada & v.c.lugares.isnot(None)
    return [
        func.count().label("previstas"),
        func.count().filter(realizada).label("realizadas"),
        func.count().filter(v.c.status == StatusViagem.CANCELADA).label("canceladas"),
        func.coalesce(func.sum(v.c.km_real).filter(realizada), 0).label("km"),
        func.coalesce(func.sum(v.c.confirmados).filter(realizada), 0).label("presencas"),
        func.coalesce(func.sum(v.c.confirmados).filter(com_lugar), 0).label("presencas_com_lugar"),
        func.coalesce(func.sum(v.c.lugares).filter(com_lugar), 0).label("lugares"),
        func.count().filter(v.c.iniciada).label("iniciadas"),
        func.count().filter(v.c.no_horario).label("no_horario"),
    ]


def _montar_somas(linha: Any) -> dict[str, Any]:
    return {
        "previstas": linha.previstas,
        "realizadas": linha.realizadas,
        "canceladas": linha.canceladas,
        "km": float(linha.km),
        "presencas": int(linha.presencas),
        "presencas_com_lugar": int(linha.presencas_com_lugar),
        "lugares": int(linha.lugares),
        "iniciadas": linha.iniciadas,
        "no_horario": linha.no_horario,
    }


def relatorio(gestor_id: str, filtros: dict[str, Any]) -> dict[str, Any]:
    """Totais do período, presenças por dia e ocorrências por tipo."""
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    v = _viagens_do_relatorio(prefeitura_id, filtros)
    por_dia = []
    for linha in db.session.query(v.c.data, *_somas(v)).group_by(v.c.data).order_by(v.c.data):
        por_dia.append(
            {
                "data": linha.data.isoformat(),
                "presencas": int(linha.presencas),
                "canceladas": linha.canceladas,
            }
        )
    inicio = datetime.combine(filtros["data_inicio"], datetime.min.time(), FUSO)
    fim = datetime.combine(filtros["data_fim"], datetime.max.time(), FUSO)
    consulta = consulta_de_ocorrencias(
        prefeitura_id,
        Ocorrencia.tipo,
        func.count().label("total"),
        func.count().filter(Ocorrencia.status == StatusOcorrencia.ABERTA).label("abertas"),
    ).filter(Ocorrencia.created_at.between(inicio, fim))
    if filtros["rota_id"]:
        consulta = consulta.filter(Rota.id.in_(filtros["rota_id"]))
    por_tipo = []
    for linha in consulta.group_by(Ocorrencia.tipo).order_by(func.count().desc(), Ocorrencia.tipo):
        por_tipo.append({"tipo": linha.tipo.value, "total": linha.total, "abertas": linha.abertas})
    return {
        "totais": _montar_somas(db.session.query(*_somas(v)).one()),
        "por_dia": por_dia,
        "ocorrencias": por_tipo,
    }


def relatorio_por_aluno(gestor_id: str, filtros: dict[str, Any]) -> dict[str, Any]:
    """Frequência de cada aluno nas viagens realizadas das rotas em que está inscrito.

    Quem não confirmou nenhuma também aparece, com zero. Aluno de outro município aparece sem nome.
    """
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    confirmou = AlunosConfirmados.confirmacao.is_(True)
    da_casa = Aluno.prefeitura_id == prefeitura_id
    consulta = (
        db.session.query(
            Aluno.id,
            case((da_casa, Aluno.nome), else_="Aluno de outro município").label("nome"),
            case((da_casa, Instituicao.nome)).label("instituicao"),
            func.count().label("viagens"),
            func.count().filter(confirmou).label("presencas"),
            func.count(Viagem.data.distinct()).filter(confirmou).label("dias"),
            func.max(Viagem.data).filter(confirmou).label("ultima"),
        )
        .select_from(AlunosConfirmados)
        .join(Aluno, AlunosConfirmados.aluno_id == Aluno.id)
        .outerjoin(Instituicao, Aluno.instituicao_id == Instituicao.id)
        .join(Viagem, AlunosConfirmados.viagem_id == Viagem.id)
        .join(HorarioRota, Viagem.horario_rota_id == HorarioRota.id)
        .join(Rota, HorarioRota.rota_id == Rota.id)
        .filter(
            Rota.prefeitura_id == prefeitura_id,
            Viagem.status == StatusViagem.FINALIZADA,
            Viagem.data.between(filtros["data_inicio"], filtros["data_fim"]),
        )
        .group_by(Aluno.id, Aluno.nome, Aluno.prefeitura_id, Instituicao.nome)
        .order_by(case((da_casa, 0), else_=1), "nome", Aluno.id)
    )
    if filtros["rota_id"]:
        consulta = consulta.filter(Rota.id.in_(filtros["rota_id"]))
    if filtros["q"]:
        # Só os da prefeitura: achar pelo nome revelaria quem é o aluno de fora.
        consulta = buscar(consulta.filter(da_casa), filtros["q"], Aluno.nome, Instituicao.nome)

    def montar(linha: Any) -> dict[str, Any]:
        return {
            "id": str(linha.id),
            "nome": linha.nome,
            "instituicao": linha.instituicao,
            "viagens": linha.viagens,
            "presencas": linha.presencas,
            "dias": linha.dias,
            "ultima": linha.ultima.isoformat() if linha.ultima else None,
        }

    return pagina(consulta, filtros, montar)


def relatorio_por_rota(gestor_id: str, filtros: dict[str, Any]) -> dict[str, Any]:
    prefeitura_id = get_gestor_or_403(gestor_id).prefeitura_id
    v = _viagens_do_relatorio(prefeitura_id, filtros)
    consulta = (
        db.session.query(v.c.rota_id, v.c.rota, *_somas(v))
        .group_by(v.c.rota_id, v.c.rota)
        .order_by(v.c.rota, v.c.rota_id)
    )

    def montar(linha: Any) -> dict[str, Any]:
        return {"id": str(linha.rota_id), "rota": linha.rota, **_montar_somas(linha)}

    return pagina(consulta, filtros, montar)
