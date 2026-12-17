from buska_core.schemas import BaseSchema
from marshmallow import fields

# ==========================================
# Input Schemas (Validation)
# ==========================================


class PontoCreateRequestSchema(BaseSchema):
    """Schema for creating a new point."""

    apelido = fields.String(required=False, allow_none=True)
    latitude = fields.Float(required=True)
    longitude = fields.Float(required=True)


class PontoUpdateRequestSchema(BaseSchema):
    """Schema for updating a point (all fields optional)."""

    apelido = fields.String()
    latitude = fields.Float()
    longitude = fields.Float()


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
    # AMBOS, IDA or VOLTA. Only in GET /rotas/{id}/pontos and /viagens/{id}/pontos-embarque.
    sentido = fields.String()
    # Only filled in GET /rotas/{id}/pontos; omitted everywhere else.
    instituicao = fields.Nested(PontoInstituicaoResponseSchema, allow_none=True)
    # Also only in GET /rotas/{id}/pontos: "Rua, número - bairro", or null without an address.
    endereco = fields.String(allow_none=True)


class PontoFlatListResponseSchema(BaseSchema):
    items = fields.List(fields.Nested(PontoFlatResponseSchema), required=True)
    total = fields.Integer(required=True)


class PontoListResponseSchema(BaseSchema):
    items = fields.List(fields.Nested(PontoResponseSchema), required=True)
    total = fields.Integer(required=True)
