from typing import Any

from marshmallow import ValidationError, fields, validate, validates_schema

from app.models.gestao import ACOES
from app.schemas.common import BaseSchema
from app.schemas.dashboard_schema import PaginaQuerySchema, PeriodoMixin


class ConvidarGestorSchema(BaseSchema):
    nome = fields.String(required=True, validate=validate.Length(min=1, max=100))
    email = fields.Email(required=True, validate=validate.Length(max=120))
    master = fields.Boolean(load_default=False)


class AceitarConviteGestorSchema(BaseSchema):
    nome = fields.String(required=True, validate=validate.Length(min=1, max=100))
    cpf = fields.String(required=True, validate=validate.Length(min=1, max=14))
    telefone = fields.String(load_default="", validate=validate.Length(max=20))
    senha = fields.String(required=True, load_only=True, validate=validate.Length(min=1, max=200))
    aceite_termos = fields.Boolean(required=True)


class AtividadesQuerySchema(PeriodoMixin, PaginaQuerySchema):
    acao = fields.String(load_default=None, validate=validate.OneOf(ACOES))
    data_inicio = fields.Date(load_default=None)
    data_fim = fields.Date(load_default=None)


class ConfiguracoesSchema(BaseSchema):
    orgao_responsavel = fields.String(required=True, validate=validate.Length(max=100))
    ocupacao_alta = fields.Integer(required=True, validate=validate.Range(min=2, max=100))
    ocupacao_baixa = fields.Integer(required=True, validate=validate.Range(min=1, max=99))
    tolerancia_minutos = fields.Integer(required=True, validate=validate.Range(min=0, max=120))

    @validates_schema
    def validar_faixas(self, data: dict[str, Any], **kwargs: Any) -> None:
        if data["ocupacao_baixa"] >= data["ocupacao_alta"]:
            raise ValidationError(
                {"ocupacao_baixa": ["O limite de ocupação baixa deve ser menor que o de alta."]}
            )
