"""Onibus endpoint documentation models."""

from flask_restx import fields


def register_models(api):
    """Register onibus models with the API namespace."""

    onibus_create_request = api.model(
        # `ano` foi removido daqui: nunca existiu no modelo `Onibus`, no
        # `OnibusCreateRequestSchema` nem no `create_onibus`. O `BaseSchema` usa
        # `unknown = EXCLUDE`, então o campo era aceito no corpo e descartado.
        "OnibusCreateRequest",
        {
            "placa": fields.String(required=True, description="Placa do veículo"),
            "modelo": fields.String(description="Modelo"),
            "capacidade": fields.Integer(description="Capacidade de passageiros"),
        },
    )

    onibus_response = api.model(
        "OnibusResponse",
        {
            "id": fields.String(description="UUID do ônibus"),
            "placa": fields.String(description="Placa"),
            "modelo": fields.String(description="Modelo"),
            "capacidade": fields.Integer(description="Capacidade"),
            "ano": fields.Integer(description="Ano"),
            "versao": fields.Integer(description="Versão do cadastro, para editar com segurança"),
        },
    )

    onibus_list_response = api.model(
        "OnibusListResponse",
        {
            "items": fields.List(fields.Nested(onibus_response)),
            "total": fields.Integer(description="Total de ônibus"),
        },
    )

    onibus_update_request = api.model(
        "OnibusUpdateRequest",
        {
            "placa": fields.String(description="Nova placa do veículo"),
            "modelo": fields.String(description="Novo modelo"),
            "capacidade": fields.Integer(description="Nova capacidade de passageiros"),
            "versao": fields.Integer(description="Versão lida; 409 se outra pessoa já alterou"),
        },
    )

    return {
        "onibus_create_request": onibus_create_request,
        "onibus_update_request": onibus_update_request,
        "onibus_response": onibus_response,
        "onibus_list_response": onibus_list_response,
    }
