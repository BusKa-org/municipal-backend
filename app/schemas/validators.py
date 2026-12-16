"""Field validators for the Marshmallow schemas."""

import re
import uuid

from buska_core.exceptions import ValidationError as AppValidationError
from buska_core.validation import validate_cpf as core_validate_cpf
from marshmallow import ValidationError as MarshmallowValidationError


def validate_optional_string(value: str | None, field_name: str = "Texto") -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise MarshmallowValidationError(f"{field_name} deve ser uma string")
    return value


def validate_uuid4(value: str, field_name: str = "ID") -> str:
    try:
        uuid.UUID(value, version=4)
        return value
    except (ValueError, AttributeError, TypeError):
        raise MarshmallowValidationError(f"{field_name} deve ser um UUID4 válido")


def validate_optional_cpf(value: str | None, field_name: str = "CPF") -> str | None:
    if not value:
        return None
    return validate_cpf(value, field_name)


def validate_cpf(value: str, field_name: str = "CPF") -> str:
    """buska_core.validation.validate_cpf, with the error in Marshmallow's format."""
    if not value:
        raise MarshmallowValidationError(f"{field_name} não pode ser vazio")
    try:
        return core_validate_cpf(value)
    except AppValidationError as e:
        raise MarshmallowValidationError(e.message)


def validate_optional_phone(value: str | None, field_name: str = "Telefone") -> str | None:
    if not value:
        return None
    return validate_phone(value, field_name)


def validate_phone(value: str, field_name: str = "Telefone") -> str:
    """Brazilian phone number with area code; returns digits only."""
    raw_phone = re.sub(r"[^\d]", "", value)

    if len(raw_phone) not in [10, 11]:
        raise MarshmallowValidationError(f"{field_name} deve conter 10 ou 11 dígitos (com DDD)")

    area_code = int(raw_phone[:2])
    if area_code < 11 or area_code > 99:
        raise MarshmallowValidationError(f"{field_name} DDD inválido (deve estar entre 11 e 99)")

    return raw_phone
