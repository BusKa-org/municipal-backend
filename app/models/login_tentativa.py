"""Consecutive login failures per e-mail, for the lockout with exponential backoff."""

from buska_core.models import LoginTentativaMixin

from .base import db


class LoginTentativa(LoginTentativaMixin, db.Model):
    __tablename__ = "login_tentativa"
