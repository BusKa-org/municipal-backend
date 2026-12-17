from typing import Any

from marshmallow import ValidationError, fields, validate, validates_schema

from app.models.enum import StatusOcorrencia, StatusViagem, TipoOcorrencia, UserStatus
from app.schemas.common import BaseSchema
from app.schemas.viagem_schema import EnumByNameField

MAXIMO_DE_DIAS = 366


class PaginaQuerySchema(BaseSchema):
    """Toda lista do painel: ?limit=..&offset=..&q=.. (opcionais)."""

    limit = fields.Integer(load_default=8, validate=validate.Range(min=1, max=100))
    offset = fields.Integer(load_default=0, validate=validate.Range(min=0))
    q = fields.String(load_default="", validate=validate.Length(max=100))


class PeriodoMixin:
    @validates_schema
    def validar_periodo(self, data: dict[str, Any], **kwargs: Any) -> None:
        inicio, fim = data.get("data_inicio"), data.get("data_fim")
        if inicio is None or fim is None:
            return
        if fim < inicio:
            raise ValidationError({"data_fim": ["A data final vem antes da inicial."]})
        if (fim - inicio).days > MAXIMO_DE_DIAS:
            raise ValidationError({"data_fim": ["O período máximo é de um ano."]})


class ViagensQuerySchema(PeriodoMixin, PaginaQuerySchema):
    status = EnumByNameField(StatusViagem, load_default=None)
    data_inicio = fields.Date(load_default=None)
    data_fim = fields.Date(load_default=None)


class AlunosQuerySchema(PaginaQuerySchema):
    status = EnumByNameField(UserStatus, load_default=None)


class OcorrenciasQuerySchema(PaginaQuerySchema):
    status = EnumByNameField(StatusOcorrencia, load_default=None)
    tipo = EnumByNameField(TipoOcorrencia, load_default=None)


class RelatorioQuerySchema(PeriodoMixin, PaginaQuerySchema):
    data_inicio = fields.Date(required=True)
    data_fim = fields.Date(required=True)
    # Repetido na URL: ?rota_id=a&rota_id=b. Vazio vale para todas.
    rota_id = fields.List(fields.UUID(), load_default=[], validate=validate.Length(max=100))
