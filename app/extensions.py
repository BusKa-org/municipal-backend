"""Flask extensions module to prevent circular imports."""

from typing import Any

from buska_core.error_handlers import issued_before_password_change
from buska_core.logging import AuditLogger
from buska_core.ratelimit import (
    RateLimiter,
    config_limit,
    email_key,
    email_or_token_key,
    token_key,
)
from flask_apscheduler import APScheduler

from app.models.base import db
from app.models.user import User

scheduler = APScheduler()
audit_logger = AuditLogger()


def _senha_alterada_em(user_id: Any) -> Any:
    """A token issued before the last password change is no longer valid."""
    return db.session.query(User.senha_alterada_em).filter(User.id == user_id).scalar()


token_revogado = issued_before_password_change(_senha_alterada_em)

# Revoked tokens count by IP: someone holding a leaked token can't use up the owner's limit.
limiter = RateLimiter(is_revoked=token_revogado)

limite_auth_por_email = limiter.limit(
    config_limit("RATELIMIT_AUTH"), key_func=email_key, per_method=True
)
limite_auth_por_token = limiter.limit(
    config_limit("RATELIMIT_AUTH"), key_func=token_key, per_method=True
)
limite_sensivel_por_email_ou_token = limiter.limit(
    config_limit("RATELIMIT_SENSITIVE"), key_func=email_or_token_key, per_method=True
)
# Authenticated routes: count by JWT identity.
limite_sensivel = limiter.limit(config_limit("RATELIMIT_SENSITIVE"), per_method=True)
limite_tempo_real = limiter.limit(config_limit("RATELIMIT_REALTIME"), per_method=True)
