from marshmallow import fields, validate

from app.models.enum import StatusViagem
from app.schemas.common import BaseSchema
from app.schemas.viagem_schema import EnumByNameField


class ViagensDoDiaQuerySchema(BaseSchema):
    """GET /dashboard/dia/viagens?limit=..&offset=..&q=..&status=.. (tudo opcional)."""

    limit = fields.Integer(load_default=8, validate=validate.Range(min=1, max=100))
    offset = fields.Integer(load_default=0, validate=validate.Range(min=0))
    q = fields.String(load_default="", validate=validate.Length(max=100))
    status = EnumByNameField(StatusViagem, load_default=None)
