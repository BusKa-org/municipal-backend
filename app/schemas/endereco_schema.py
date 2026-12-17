"""Student home address (no coordinates). Stop addresses come from buska_core.schemas."""

from buska_core.schemas import BaseSchema
from marshmallow import fields, validate


class EnderecoMoradiaInputSchema(BaseSchema):
    """Home address given when accepting the invite, without coordinates."""

    logradouro = fields.String(required=True, validate=validate.Length(min=1, max=150))
    numero = fields.String(required=True, validate=validate.Length(min=1, max=20))
    bairro = fields.String(required=True, validate=validate.Length(min=1, max=100))
    cidade = fields.String(required=True, validate=validate.Length(min=1, max=100))
    estado = fields.String(required=True, validate=validate.Regexp(r"^[A-Za-z]{2}$"))
    cep = fields.String(load_default=None, allow_none=True, validate=validate.Length(max=10))
    complemento = fields.String(
        load_default=None, allow_none=True, validate=validate.Length(max=100)
    )


class EnderecoMoradiaResponseSchema(BaseSchema):
    logradouro = fields.String(dump_default=None)
    numero = fields.String(dump_default=None)
    bairro = fields.String(dump_default=None)
    cidade = fields.String(dump_default=None)
    estado = fields.String(dump_default=None)
    cep = fields.String(dump_default=None)
    complemento = fields.String(dump_default=None)
