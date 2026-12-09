from buska_core.exceptions import AppError

from app import manter_aviso_de_servico_externo


def _payload():
    return {"error": {"code": "X", "message": "Erro interno do servidor"}}


def test_502_e_503_mantem_a_mensagem_do_servico():
    erro = AppError("Serviço de CEP indisponível", 503, "CEP_UNAVAILABLE")
    assert manter_aviso_de_servico_externo(_payload(), erro, 503)["error"]["message"] == (
        "Serviço de CEP indisponível"
    )


def test_500_continua_generico():
    erro = AppError("detalhe interno", 500)
    assert manter_aviso_de_servico_externo(_payload(), erro, 500)["error"]["message"] == (
        "Erro interno do servidor"
    )
    assert manter_aviso_de_servico_externo(_payload(), RuntimeError("x"), 503)["error"][
        "message"
    ] == ("Erro interno do servidor")
