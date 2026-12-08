"""Password reset token for "forgot password" flow. Only the token's SHA-256 is stored."""

from buska_core.models import PasswordResetTokenMixin

from .base import db


class PasswordResetToken(PasswordResetTokenMixin, db.Model):
    __tablename__ = "password_reset_token"
