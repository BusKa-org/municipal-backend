"""Leftover from PR #34's cleanup: fields the API advertised and the database no longer
has.

PR #34 fixed the sign-up that crashed when passing `nome_pai`, `nome_mae` and
`salario` to `User` constructors. The columns were removed by migration: `nome_pai`
became `nome_responsavel` and `nome_mae` was dropped in `d4e5f6a7b8c9`;
`Gestor.matricula` and `Gestor.salario` left in `a1b2c3d4e5f6`.

What remained was the documentation side: `UserResponseSchema` and `user_contract`
still advertised the three fields, which always serialized `null` and showed in
Swagger as if they existed.

These tests pin the contract after the cleanup, and prove the polymorphic fields that
**really** exist still come out.
"""

import pytest

from app.schemas.user_schema import UserResponseSchema

pytestmark = pytest.mark.integration


def test_resposta_de_usuario_nao_anuncia_campos_removidos_por_migracao(_db, aluno):
    dump = UserResponseSchema().dump(aluno.user)

    assert "nome_pai" not in dump
    assert "nome_mae" not in dump
    assert "salario" not in dump


def test_campos_polimorficos_reais_continuam_saindo(_db, aluno, motorista):
    dump_aluno = UserResponseSchema().dump(aluno.user)
    dump_motorista = UserResponseSchema().dump(motorista.user)

    # `matricula` exists on Aluno and `cnh` on Motorista. Both stay declared with
    # `dump_default=None` because serialization is polymorphic.
    assert "matricula" in dump_aluno
    assert dump_motorista["cnh"] == motorista.user.cnh


def test_resposta_de_usuario_mantem_os_campos_de_sempre(_db, aluno):
    dump = UserResponseSchema().dump(aluno.user)

    assert dump["id"] == str(aluno.user.id)
    assert dump["nome"] == aluno.user.nome
    assert dump["email"] == aluno.user.email
    assert dump["role"] == aluno.user.role.value


def test_contrato_do_swagger_nao_lista_campos_removidos():
    import inspect

    from app.api.contracts import user_contract

    fonte = inspect.getsource(user_contract)
    assert "nome_pai" not in fonte
    assert "nome_mae" not in fonte
    assert "salario" not in fonte
