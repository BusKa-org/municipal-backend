from buska_core.models import NotificacaoMixin

from .base import db


class Notificacao(NotificacaoMixin, db.Model):
    # The mixin brings the columns, the FK to usuario and the idx_notificacoes_usuario index.
    __tablename__ = "notificacoes"
