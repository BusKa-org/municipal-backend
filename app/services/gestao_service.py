"""Gestores, histórico e configurações da prefeitura. Escrever é só para o gestor master."""

import hashlib
import logging
import secrets
import smtplib
from datetime import UTC, datetime, timedelta
from typing import Any

from flask import current_app
from werkzeug.security import generate_password_hash

from app.core.authz import get_gestor_or_403
from app.core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.core.transaction import transactional
from app.models.base import db
from app.models.enum import UserRole, UserStatus
from app.models.gestao import ALTERACAO, CRIACAO, EXCLUSAO, Atividade, ConviteGestor
from app.models.prefeitura import Prefeitura
from app.models.user import Gestor, User
from app.services.atividade_service import mudanca, registrar
from app.services.painel_gestor_service import FUSO, buscar, pagina
from app.utils import validate_cpf, validate_email
from app.utils.email_sender import send_email
from app.utils.email_template import montar_email_html
from app.utils.senha_segura import validar_senha_nova

logger = logging.getLogger(__name__)

VALIDADE_DO_CONVITE = timedelta(days=7)
MAXIMO_DA_LOGO = 1024 * 1024
TIPOS_DE_LOGO = {b"\x89PNG\r\n\x1a\n": "image/png", b"\xff\xd8\xff": "image/jpeg"}
NOMES_DOS_PARAMETROS = {
    "orgao_responsavel": "Órgão responsável",
    "ocupacao_alta": "Ocupação alta a partir de",
    "ocupacao_baixa": "Ocupação baixa até",
    "tolerancia_minutos": "Tolerância de pontualidade",
}


def get_master_or_403(user_id: str) -> Gestor:
    gestor = get_gestor_or_403(user_id)
    if not gestor.master:
        raise ForbiddenError("Apenas o gestor master pode acessar esta área")
    return gestor


# ---------- Gestores ----------


def gestores(user_id: str, filtros: dict[str, Any]) -> dict[str, Any]:
    master = get_master_or_403(user_id)
    consulta = Gestor.query.filter(Gestor.prefeitura_id == master.prefeitura_id)
    consulta = buscar(consulta, filtros["q"], Gestor.nome, Gestor.email)

    def montar(gestor: Gestor) -> dict[str, Any]:
        return {
            "id": str(gestor.id),
            "nome": gestor.nome,
            "email": gestor.email,
            "master": gestor.master,
            "ativo": gestor.status != UserStatus.DISABLED,
            "conta_atual": gestor.id == master.id,
        }

    return pagina(consulta.order_by(Gestor.nome, Gestor.id), filtros, montar)


def _gestor_da_prefeitura(master: Gestor, gestor_id: str) -> Gestor:
    # Só a linha da conta: a prefeitura vem junto por junção externa, que o Postgres não trava.
    gestor = db.session.get(Gestor, gestor_id, with_for_update={"of": User}, populate_existing=True)
    if gestor is None or gestor.prefeitura_id != master.prefeitura_id:
        raise NotFoundError("Gestor não encontrado")
    return gestor


def remover_acesso(user_id: str, gestor_id: str) -> None:
    """Desativa a conta e encerra as sessões abertas. O histórico dela continua."""
    master = get_master_or_403(user_id)
    # Ninguém tira o próprio acesso, então sempre sobra ao menos este master.
    if str(master.id) == gestor_id:
        raise ValidationError("Você não pode remover o seu próprio acesso")
    with transactional():
        # A mesma ordem em todo mundo: dois masters removendo um ao outro não travam nem somem juntos.
        for identificador in sorted([str(master.id), gestor_id]):
            _gestor_da_prefeitura(master, identificador)
        if master.status == UserStatus.DISABLED:
            raise ForbiddenError("Seu acesso foi removido")
        gestor = _gestor_da_prefeitura(master, gestor_id)
        gestor.status = UserStatus.DISABLED
        gestor.senha_alterada_em = datetime.now(UTC)
        registrar(master, EXCLUSAO, f"Removeu o acesso de {gestor.nome}", gestor.email)


def restaurar_acesso(user_id: str, gestor_id: str) -> None:
    master = get_master_or_403(user_id)
    with transactional():
        gestor = _gestor_da_prefeitura(master, gestor_id)
        gestor.status = UserStatus.ACTIVE
        registrar(master, ALTERACAO, f"Restaurou o acesso de {gestor.nome}", gestor.email)


# ---------- Convites ----------


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _em_aberto() -> Any:
    return ConviteGestor.query.filter(
        ConviteGestor.aceito_em.is_(None), ConviteGestor.cancelado_em.is_(None)
    )


def convites(user_id: str, filtros: dict[str, Any]) -> dict[str, Any]:
    master = get_master_or_403(user_id)
    consulta = _em_aberto().filter(ConviteGestor.prefeitura_id == master.prefeitura_id)
    consulta = buscar(consulta, filtros["q"], ConviteGestor.nome, ConviteGestor.email)

    def montar(convite: ConviteGestor) -> dict[str, Any]:
        return {
            "id": str(convite.id),
            "nome": convite.nome,
            "email": convite.email,
            "master": convite.master,
            "expira_em": convite.expira_em.isoformat(),
            "vencido": convite.expira_em < datetime.now(UTC),
        }

    return pagina(
        consulta.order_by(ConviteGestor.criado_em.desc(), ConviteGestor.id), filtros, montar
    )


def _enviar_convite(convite: ConviteGestor, quem: str, token: str) -> None:
    base = (current_app.config.get("FRONTEND_URL") or "https://buska.lsd.ufcg.edu.br").rstrip("/")
    link = f"{base}/gestor/convite/{token}"
    perfil = "gestor master" if convite.master else "gestor"
    prefeitura = f"Prefeitura de {convite.prefeitura.nome}"
    texto = (
        f"{quem} convidou você para administrar o transporte escolar da {prefeitura} no BusKá, "
        f"com o perfil de {perfil}."
    )
    prazo = (
        f"O convite é válido até {convite.expira_em.astimezone(FUSO).strftime('%d/%m/%Y')} e só "
        "pode ser usado uma vez. Caso não reconheça este convite, desconsidere a mensagem."
    )
    enviado = send_email(
        to=convite.email,
        subject="Convite para o painel do gestor - BusKá",
        body_plain=f"Prezado(a) {convite.nome},\n\n{texto}\n\nConclua o cadastro:\n{link}\n\n{prazo}",
        body_html=montar_email_html(
            titulo="Convite para o painel do gestor",
            preheader=f"Conclua o cadastro para administrar o transporte da {prefeitura}.",
            saudacao=f"Prezado(a) {convite.nome},",
            paragrafos=[
                texto,
                "Para ativar o acesso, conclua o cadastro com seus dados e defina uma senha.",
            ],
            botao_texto="Concluir cadastro",
            botao_url=link,
            validade=prazo,
        ),
        logo_inline=True,
    )
    if not enviado:
        raise smtplib.SMTPException("e-mail não configurado")


def convidar(user_id: str, dados: dict[str, Any]) -> None:
    master = get_master_or_403(user_id)
    email = validate_email(dados["email"]).lower()
    if User.query.filter(db.func.lower(User.email) == email).first():
        raise ConflictError("Já existe uma conta com este e-mail.", field="email")
    token = secrets.token_urlsafe(32)
    with transactional():
        # O convite vencido deixa de ocupar o e-mail.
        _em_aberto().filter(
            db.func.lower(ConviteGestor.email) == email,
            ConviteGestor.expira_em < datetime.now(UTC),
        ).update({"cancelado_em": datetime.now(UTC)}, synchronize_session=False)
        convite = ConviteGestor(
            prefeitura_id=master.prefeitura_id,
            nome=dados["nome"],
            email=email,
            master=dados["master"],
            token_hash=_hash(token),
            expira_em=datetime.now(UTC) + VALIDADE_DO_CONVITE,
        )
        db.session.add(convite)
        perfil = "gestor master" if convite.master else "gestor"
        registrar(master, CRIACAO, f"Convidou {convite.nome} como {perfil}", email)
        db.session.flush()
        try:
            _enviar_convite(convite, master.nome, token)
        except (smtplib.SMTPException, OSError) as erro:
            # Sem e-mail não há link: o convite é desfeito para poder ser refeito.
            logger.error("Convite de gestor não enviado: %s", type(erro).__name__)
            raise AppError(
                "Não foi possível enviar o e-mail do convite. Tente novamente mais tarde.", 503
            ) from erro


def cancelar_convite(user_id: str, convite_id: str) -> None:
    master = get_master_or_403(user_id)
    with transactional():
        convite = (
            _em_aberto()
            .filter_by(id=convite_id, prefeitura_id=master.prefeitura_id)
            .with_for_update()
            .first()
        )
        if convite is None:
            raise NotFoundError("Convite não encontrado ou já utilizado")
        convite.cancelado_em = datetime.now(UTC)
        registrar(master, EXCLUSAO, f"Cancelou o convite de {convite.nome}", convite.email)


def _convite_valido(token: str, travar: bool = False) -> ConviteGestor:
    consulta = _em_aberto().filter(
        ConviteGestor.token_hash == _hash(token), ConviteGestor.expira_em >= datetime.now(UTC)
    )
    if travar:
        consulta = consulta.with_for_update()
    convite = consulta.first()
    if convite is None:
        raise NotFoundError("Convite inválido, vencido ou já utilizado")
    return convite


def ver_convite(token: str) -> dict[str, Any]:
    convite = _convite_valido(token)
    return {
        "nome": convite.nome,
        "email": convite.email,
        "master": convite.master,
        "municipio_nome": convite.prefeitura.nome,
    }


def aceitar_convite(token: str, dados: dict[str, Any]) -> None:
    if not dados["aceite_termos"]:
        raise ValidationError("É preciso aceitar os Termos de uso e a Política de privacidade")
    cpf = validate_cpf(dados["cpf"])
    with transactional():
        convite = _convite_valido(token, travar=True)
        senha = validar_senha_nova(dados["senha"], convite.email, dados["nome"])
        gestor = Gestor(
            prefeitura_id=convite.prefeitura_id,
            nome=dados["nome"],
            email=convite.email,
            senha_hash=generate_password_hash(senha),
            cpf=cpf,
            telefone=dados["telefone"] or None,
            role=UserRole.GESTOR,
            status=UserStatus.ACTIVE,
            signup_completed_at=datetime.now(UTC),
            master=convite.master,
        )
        db.session.add(gestor)
        convite.aceito_em = datetime.now(UTC)
        db.session.flush()
        registrar(gestor, CRIACAO, "Concluiu o cadastro pelo convite", gestor.email)


# ---------- Atividades ----------


def atividades(user_id: str, filtros: dict[str, Any]) -> dict[str, Any]:
    master = get_master_or_403(user_id)
    consulta = Atividade.query.filter(Atividade.prefeitura_id == master.prefeitura_id)
    if filtros["acao"]:
        consulta = consulta.filter(Atividade.acao == filtros["acao"])
    if filtros["data_inicio"]:
        inicio = datetime.combine(filtros["data_inicio"], datetime.min.time(), FUSO)
        consulta = consulta.filter(Atividade.criada_em >= inicio)
    if filtros["data_fim"]:
        fim = datetime.combine(filtros["data_fim"], datetime.max.time(), FUSO)
        consulta = consulta.filter(Atividade.criada_em <= fim)
    consulta = buscar(
        consulta, filtros["q"], Atividade.gestor_nome, Atividade.descricao, Atividade.detalhe
    )

    def montar(atividade: Atividade) -> dict[str, Any]:
        return {
            "id": str(atividade.id),
            "criada_em": atividade.criada_em.isoformat(),
            "gestor": atividade.gestor_nome,
            "acao": atividade.acao,
            "descricao": atividade.descricao,
            "detalhe": atividade.detalhe,
        }

    return pagina(consulta.order_by(Atividade.criada_em.desc(), Atividade.id), filtros, montar)


# ---------- Configurações ----------


def configuracoes(user_id: str) -> dict[str, Any]:
    """Todo gestor lê: as telas usam a logo e as faixas de ocupação."""
    prefeitura = db.session.get_one(Prefeitura, get_gestor_or_403(user_id).prefeitura_id)
    return {
        "orgao_responsavel": prefeitura.orgao_responsavel,
        "ocupacao_alta": prefeitura.ocupacao_alta,
        "ocupacao_baixa": prefeitura.ocupacao_baixa,
        "tolerancia_minutos": prefeitura.tolerancia_minutos,
        # Muda a cada envio, para o navegador não mostrar a logo antiga.
        "logo_versao": (
            int(prefeitura.logo_em.timestamp()) if prefeitura.logo_em is not None else None
        ),
    }


def _prefeitura_travada(master: Gestor) -> Prefeitura:
    return db.session.get_one(
        Prefeitura, master.prefeitura_id, with_for_update=True, populate_existing=True
    )


def salvar_configuracoes(user_id: str, dados: dict[str, Any]) -> dict[str, Any]:
    master = get_master_or_403(user_id)
    with transactional():
        prefeitura = _prefeitura_travada(master)
        for campo, nome in NOMES_DOS_PARAMETROS.items():
            antes = getattr(prefeitura, campo)
            if dados[campo] == antes:
                continue
            setattr(prefeitura, campo, dados[campo])
            registrar(master, ALTERACAO, f"Alterou {nome}", mudanca(antes, dados[campo]))
    return configuracoes(user_id)


def salvar_logo(user_id: str, imagem: bytes | None) -> dict[str, Any]:
    """Guarda a logo, ou apaga com None. O tipo vem do conteúdo, e não do nome do arquivo."""
    master = get_master_or_403(user_id)
    tipo = None
    if imagem is not None:
        if len(imagem) > MAXIMO_DA_LOGO:
            raise ValidationError("A imagem deve ter até 1 MB")
        for assinatura, nome in TIPOS_DE_LOGO.items():
            if imagem.startswith(assinatura):
                tipo = nome
        if tipo is None:
            raise ValidationError("Envie uma imagem PNG ou JPG")
    with transactional():
        prefeitura = _prefeitura_travada(master)
        prefeitura.logo = imagem
        prefeitura.logo_tipo = tipo
        prefeitura.logo_em = datetime.now(UTC) if imagem else None
        if imagem:
            registrar(master, ALTERACAO, "Alterou a logo da prefeitura")
        else:
            registrar(master, EXCLUSAO, "Removeu a logo da prefeitura")
    return configuracoes(user_id)


def logo(user_id: str) -> tuple[bytes, str]:
    prefeitura = db.session.get_one(Prefeitura, get_gestor_or_403(user_id).prefeitura_id)
    if prefeitura.logo is None:
        raise NotFoundError("A prefeitura não tem logo")
    return prefeitura.logo, prefeitura.logo_tipo
