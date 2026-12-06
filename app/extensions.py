"""Flask extensions module to prevent circular imports."""

from buska_core.logging import AuditLogger
from flask_apscheduler import APScheduler

scheduler = APScheduler()
audit_logger = AuditLogger()
