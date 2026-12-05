from buska_core.schemas import BaseSchema
from marshmallow import fields, validate


# Senhas com strip ("strip": True) como antes do buska-core: os hashes já gravados são da senha
# sem espaços nas pontas, e o login precisa continuar batendo com eles.
class LoginRequestSchema(BaseSchema):
    email = fields.Email(required=True)
    password = fields.String(
        required=True, load_only=True, validate=validate.Length(min=1), metadata={"strip": True}
    )


class UserInfoSchema(BaseSchema):
    id = fields.String(required=True)
    nome = fields.String(required=True)
    email = fields.Email(required=True)
    role = fields.String(required=True)


class TokenResponseSchema(BaseSchema):
    message = fields.String(required=True)
    token = fields.String(required=True)
    user = fields.Nested(UserInfoSchema(), required=True)
