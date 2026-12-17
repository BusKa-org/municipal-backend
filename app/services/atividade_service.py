"""Histórico do que os gestores fazem, lido pelo gestor master."""

from app.models.base import db
from app.models.enum import UserRole
from app.models.gestao import Atividade
from app.models.user import User


def registrar(user: User, acao: str, descricao: str, detalhe: str = "") -> None:
    """Grava junto com a ação: chame dentro de `transactional`. Só ações de gestor contam."""
    if user.role != UserRole.GESTOR:
        return
    db.session.add(
        Atividade(
            prefeitura_id=user.prefeitura_id,
            gestor_id=user.id,
            gestor_nome=user.nome,
            acao=acao,
            descricao=descricao[:300],
            detalhe=detalhe[:300],
        )
    )


def mudanca(antes: object, depois: object) -> str:
    return f"Antes: {antes or 'não definido'}. Depois: {depois or 'não definido'}"
