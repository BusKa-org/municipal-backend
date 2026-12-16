from typing import Any

from flask import Response, current_app, jsonify, make_response, request
from flask_jwt_extended import unset_jwt_cookies
from flask_restx import Namespace, Resource

from app.api.contracts import auth_contract
from app.core.sessao_cookie import pede_cookie, resposta_com_cookie
from app.extensions import limite_auth_por_email, limite_sensivel_por_email_ou_token
from app.schemas.auth_schema import (
    ForgotPasswordRequestSchema,
    LoginRequestSchema,
    ResetPasswordRequestSchema,
    TokenResponseSchema,
)
from app.services import auth_service

api = Namespace("auth", description="Autenticação e gerenciamento de sessão")

# Register documentation models
models = auth_contract.register_models(api)

login_request_schema = LoginRequestSchema()
token_response_schema = TokenResponseSchema()
forgot_password_request_schema = ForgotPasswordRequestSchema()
reset_password_request_schema = ResetPasswordRequestSchema()


@api.route("/login")
class AuthLogin(Resource):
    @api.doc(
        "auth_login",
        responses={
            200: "Login successful - returns JWT token",
            400: "Validation error",
            401: "Invalid credentials",
            429: "Too many login attempts - rate limited",
        },
    )
    @api.expect(models["login_request"])
    @api.response(200, "Success", models["token_response"])
    @limite_auth_por_email
    def post(self) -> tuple[dict[str, Any], int] | Response:
        """
        Authenticate user and get JWT token.

        Use the returned token in the `Authorization` header for authenticated requests:
        `Authorization: Bearer <token>`
        """
        data = request.get_json(silent=True) or {}
        payload = login_request_schema.load(data)

        response = auth_service.login_user(payload)
        corpo = token_response_schema.dump(response)
        if pede_cookie():
            return resposta_com_cookie(corpo)
        return corpo, 200


@api.route("/logout")
class AuthLogout(Resource):
    @api.doc("auth_logout", responses={200: "Cookie de sessão apagado"})
    def post(self) -> Response:
        """Apaga o cookie de sessão do site. Para o app não muda nada, ele descarta o token."""
        resposta = make_response(jsonify({"message": "Sessão encerrada."}), 200)
        unset_jwt_cookies(resposta)
        return resposta


@api.route("/forgot-password")
class AuthForgotPassword(Resource):
    @api.doc(
        "auth_forgot_password",
        responses={
            200: "If request accepted (email sent if user exists)",
            400: "Invalid email format",
            429: "Too many requests - rate limited",
        },
    )
    @api.expect(models["forgot_password_request"])
    @limite_auth_por_email
    def post(self) -> tuple[dict[str, Any], int]:
        """Request password recovery. Sends email with reset link if the user exists."""
        data = request.get_json(silent=True) or {}
        payload = forgot_password_request_schema.load(data)
        # Configured public URL: request.url_root becomes http:// behind nginx without ProxyFix.
        base_url = (current_app.config.get("FRONTEND_URL") or request.url_root).rstrip("/")
        auth_service.request_password_reset(payload["email"], base_url)
        return {
            "message": "Se o e-mail estiver cadastrado, você receberá um link para redefinir a senha."
        }, 200


@api.route("/reset-password")
class AuthResetPassword(Resource):
    @api.doc(
        "auth_reset_password",
        responses={
            200: "Senha redefinida",
            400: "Token inválido ou expirado, senhas diferentes ou senha fraca",
            429: "Too many requests - rate limited",
        },
    )
    @api.expect(models["reset_password_request"])
    @limite_sensivel_por_email_ou_token
    def post(self) -> tuple[dict[str, Any], int]:
        """Reset password with the token from the e-mail link (sent by the frontend)."""
        data = request.get_json(silent=True) or {}
        payload = reset_password_request_schema.load(data)

        auth_service.reset_password(payload["token"], payload["new_password"])
        return {"message": "Senha redefinida com sucesso. Faça login com a nova senha."}, 200
