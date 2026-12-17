from marshmallow import fields, validate

from app.schemas.common import BaseSchema

LATITUDE = validate.Range(min=-90, max=90)
LONGITUDE = validate.Range(min=-180, max=180)

# ==========================================
# Input Schemas (Validation)
# ==========================================


class PontoCreateRequestSchema(BaseSchema):
    """Schema for creating a new point."""

    apelido = fields.String(required=False, allow_none=True, validate=validate.Length(max=100))
    latitude = fields.Float(required=True, validate=LATITUDE)
    longitude = fields.Float(required=True, validate=LONGITUDE)


class PontoUpdateRequestSchema(BaseSchema):
    """Schema for updating a point (all fields optional)."""

    apelido = fields.String(validate=validate.Length(min=1, max=100))
    latitude = fields.Float(validate=LATITUDE)
    longitude = fields.Float(validate=LONGITUDE)


# ==========================================
# Response Schemas (Serialization)
# ==========================================


class PontoResponseSchema(BaseSchema):
    id = fields.UUID()
    apelido = fields.String()
    latitude = fields.Float()
    longitude = fields.Float()
    endereco = fields.String(dump_default=None)
    instituicao = fields.String(dump_default=None)


class PontoInstituicaoResponseSchema(BaseSchema):
    id = fields.String()
    nome = fields.String()
    tipo = fields.String()


class PontoFlatResponseSchema(BaseSchema):
    id = fields.String()
    apelido = fields.String()
    latitude = fields.Float()
    longitude = fields.Float()
    ordem = fields.Integer()
    # AMBOS, IDA ou VOLTA. Só vem em GET /rotas/{id}/pontos e em /viagens/{id}/pontos-embarque.
    sentido = fields.String()
    # Só vem preenchido em GET /rotas/{id}/pontos; nos demais usos o campo é omitido.
    instituicao = fields.Nested(PontoInstituicaoResponseSchema, allow_none=True)
    # Também só em GET /rotas/{id}/pontos: "Rua, número - bairro", ou null sem endereço.
    endereco = fields.String(allow_none=True)


class PontoFlatListResponseSchema(BaseSchema):
    items = fields.List(fields.Nested(PontoFlatResponseSchema), required=True)
    total = fields.Integer(required=True)


class PontoListResponseSchema(BaseSchema):
    items = fields.List(fields.Nested(PontoResponseSchema), required=True)
    total = fields.Integer(required=True)
