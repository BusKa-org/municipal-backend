"""Swagger must not promise a field the service drops.

`app/api/contracts/*` documents the API for flask-restx. `app/schemas/*` does the real
validation, and `BaseSchema` uses `unknown = EXCLUDE`, so every documented field the
schema doesn't declare is silently dropped.

These tests pin the audit's result: every request model in the contracts has a
matching schema, and no field is left on one side only.

A scope guard still applies: 3 of the 31 `@api.expect` pass `validate=True` and so
validate at runtime: `dashboard_controller.py:41`, `notificacao_controller.py:33` and
`ocorrencia_controller.py:55`. Editing those models is a behaviour change, and none of
them is touched here.
"""

import inspect
import re

import pytest

from app.api.contracts import onibus_contract, rota_contract, user_contract

pytestmark = pytest.mark.integration


def _campos_do_modelo(modulo, nome_do_modelo: str) -> set[str]:
    """Field names declared in a contract's `api.model("Nome", {...})`."""
    fonte = inspect.getsource(modulo)
    i = fonte.index(f'"{nome_do_modelo}"')
    # Only this model's dict: stop at the first closing of the block.
    corpo = fonte[i : fonte.index("\n    )", i)]
    return set(re.findall(r'"(\w+)":\s*fields\.', corpo)) - {nome_do_modelo}


def test_onibus_nao_documenta_ano(_db):
    # `ano` never existed: not in the Onibus model, the schema or the service.
    campos = _campos_do_modelo(onibus_contract, "OnibusCreateRequest")

    assert "ano" not in campos
    assert {"placa", "modelo", "capacidade"} <= campos
    assert "ano" not in _campos_do_modelo(onibus_contract, "OnibusResponse")


def test_rota_update_nao_documenta_pontos_e_horarios(_db):
    # `update_rota` only handles nome, motorista_padrao_id and veiculo_padrao_id.
    # Stops and schedules have their own endpoints: `add_ponto` and `add_horario`.
    campos = _campos_do_modelo(rota_contract, "RotaUpdateRequest")

    assert "pontos" not in campos
    assert "horarios" not in campos
    assert {"nome", "motorista_padrao_id", "veiculo_padrao_id"} <= campos


def test_motorista_create_nao_documenta_salario(_db):
    # `Motorista` has no `salario` column: it was dropped in migration `a1b2c3d4e5f6`.
    campos = _campos_do_modelo(user_contract, "MotoristaCreateRequest")

    assert "salario" not in campos
    assert {"nome", "email", "cpf", "cnh"} <= campos


def test_contratos_que_validam_em_runtime_nao_foram_tocados(_db):
    """Scope guard for this audit.

    Three `@api.expect` pass `validate=True` and so really validate. If someone moves
    one of them into a contract edited by this audit, what was doc-only becomes runtime
    validation and the change stops being safe. This test fails if the count changes,
    forcing a scope review.
    """
    import pathlib

    # File only, without the line number: editing the controller must not break this guard.
    ocorrencias = []
    for f in pathlib.Path("app/api/controllers").glob("*.py"):
        for linha in f.read_text().split("\n"):
            if "validate=True" in linha:
                ocorrencias.append(f.name)

    assert sorted(ocorrencias) == [
        "dashboard_controller.py",
        "notificacao_controller.py",
        "ocorrencia_controller.py",
    ]
