"""Bus (Onibus) service - fleet management."""

import logging
from typing import Any

from app.core.exceptions import (
    AppError,
    ConflictError,
    ForbiddenError,
    NotFoundError,
    ValidationError,
)
from app.core.transaction import transactional, travar_para_edicao
from app.models.base import db
from app.models.enum import UserRole
from app.models.gestao import ALTERACAO, CRIACAO, EXCLUSAO
from app.models.onibus import Onibus
from app.models.user import User
from app.services.atividade_service import registrar

logger = logging.getLogger(__name__)


def list_all(user_id: str) -> list[Onibus]:
    """List all buses for user's prefeitura."""
    user = db.session.get(User, user_id)
    if not user:
        raise NotFoundError("Usuário não encontrado")

    return Onibus.query.filter_by(prefeitura_id=user.prefeitura_id).all()


def get_by_id(user_id: str, onibus_id: str) -> Onibus:
    """
    Get bus by ID (with tenant check).

    Raises: NotFoundError, ForbiddenError
    """
    user = db.session.get(User, user_id)
    if not user:
        raise NotFoundError("Usuário não encontrado")

    onibus = db.session.get(Onibus, onibus_id)
    if not onibus:
        raise NotFoundError("Ônibus não encontrado")

    if onibus.prefeitura_id != user.prefeitura_id:
        raise ForbiddenError("Acesso negado a este recurso")

    return onibus


def create_onibus(user_id: str, data: dict[str, Any]) -> Onibus:
    """
    Create a new bus (gestor only).

    Raises: ForbiddenError, ValidationError, ConflictError, AppError
    """
    user = db.session.get(User, user_id)

    if not user or user.role != UserRole.GESTOR:
        raise ForbiddenError("Apenas gestores podem gerenciar a frota")

    placa = data.get("placa", "").upper().strip()
    modelo = data.get("modelo", "").strip()
    capacidade = data.get("capacidade")

    if not placa or not capacidade:
        raise ValidationError("Placa e Capacidade são obrigatórios")

    if Onibus.query.filter_by(placa=placa).first():
        raise ConflictError(f"Já existe um ônibus com a placa {placa}")

    with transactional():
        novo_onibus = Onibus(
            placa=placa,
            modelo=modelo,
            capacidade=capacidade,
            prefeitura_id=user.prefeitura_id,
        )
        db.session.add(novo_onibus)
        registrar(user, CRIACAO, f"Cadastrou o veículo {placa}", f"{modelo}, {capacidade} lugares")

    return novo_onibus


def update_onibus(user_id: str, onibus_id: str, data: dict[str, Any]) -> Onibus:
    """
    Update bus details (gestor only).

    Raises: ForbiddenError, NotFoundError, ConflictError, AppError
    """
    user = db.session.get(User, user_id)

    if not user or user.role != UserRole.GESTOR:
        raise ForbiddenError("Apenas gestores podem gerenciar a frota")

    onibus = db.session.get(Onibus, onibus_id)
    if not onibus:
        raise NotFoundError("Ônibus não encontrado")

    if onibus.prefeitura_id != user.prefeitura_id:
        raise ForbiddenError("Proibido alterar dados de outra prefeitura")

    with transactional():
        travar_para_edicao(Onibus, onibus.id, data.get("versao"))
        if placa := data.get("placa"):
            placa = placa.upper().strip()
            existing = Onibus.query.filter_by(placa=placa).first()
            if existing and str(existing.id) != str(onibus_id):
                raise ConflictError(f"Já existe um ônibus com a placa {placa}", field="placa")
            onibus.placa = placa

        if modelo := data.get("modelo"):
            onibus.modelo = modelo.strip()

        if (capacidade := data.get("capacidade")) is not None:
            if not isinstance(capacidade, int) or capacidade < 1:
                raise ValidationError("Capacidade deve ser um número inteiro positivo")
            onibus.capacidade = capacidade

        registrar(
            user,
            ALTERACAO,
            f"Alterou o veículo {onibus.placa}",
            f"{onibus.modelo}, {onibus.capacidade} lugares",
        )

    return onibus


def delete_onibus(user_id: str, onibus_id: str) -> None:
    """
    Delete a bus (gestor only).

    Raises: ForbiddenError, NotFoundError, AppError
    """
    user = db.session.get(User, user_id)

    if not user or user.role != UserRole.GESTOR:
        raise ForbiddenError("Apenas gestores podem gerenciar a frota")

    onibus = db.session.get(Onibus, onibus_id)
    if not onibus:
        raise NotFoundError("Ônibus não encontrado")

    if onibus.prefeitura_id != user.prefeitura_id:
        raise ForbiddenError("Proibido alterar dados de outra prefeitura")

    try:
        with transactional():
            registrar(user, EXCLUSAO, f"Excluiu o veículo {onibus.placa}")
            db.session.delete(onibus)
    except ConflictError as e:
        raise AppError(
            "Não é possível remover este veículo pois ele possui viagens vinculadas", 400
        ) from e
