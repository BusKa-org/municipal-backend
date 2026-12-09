"""Falhas seguidas de login por e-mail, para a trava com espera exponencial."""

from buska_core.models import LoginTentativaMixin

from .base import db


class LoginTentativa(LoginTentativaMixin, db.Model):
    __tablename__ = "login_tentativa"
