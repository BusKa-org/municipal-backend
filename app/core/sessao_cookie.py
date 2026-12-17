"""httpOnly cookie session for the website. The app keeps the token in the Authorization header."""

from typing import Any

from flask import Response, current_app, jsonify, make_response, request
from flask_jwt_extended import set_access_cookies

# The website sends this header on login and password change. Without it the response is unchanged.
CABECALHO_COOKIE = "X-Sessao-Cookie"


def pede_cookie() -> bool:
    valor: str | None = request.headers.get(CABECALHO_COOKIE)
    return valor == "1"


def resposta_com_cookie(corpo: dict[str, Any]) -> Response:
    """Moves the token from the body to the cookie, so the page's JavaScript never sees it."""
    token = corpo["token"]
    sem_token = {chave: valor for chave, valor in corpo.items() if chave != "token"}
    resposta = make_response(jsonify(sem_token), 200)
    # Same lifetime as the token: without it the cookie is a session cookie and dies with the browser.
    validade = current_app.config["JWT_ACCESS_TOKEN_EXPIRES"]
    set_access_cookies(resposta, token, max_age=int(validade.total_seconds()))
    return resposta
