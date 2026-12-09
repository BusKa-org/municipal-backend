from buska_core.auth import verify_password

from tests.factories.user_factory import AlunoFactory, GestorFactory


def test_create_with_password_grava_o_hash_da_senha_dada():
    for fabrica in (GestorFactory, AlunoFactory):
        user = fabrica.create_with_password("OutraSenha123!")
        assert verify_password(user.senha_hash, "OutraSenha123!")
        assert not hasattr(user, "raw_password")


def test_senha_padrao_continua_valendo():
    assert verify_password(GestorFactory().senha_hash, "StrongPass123!")
