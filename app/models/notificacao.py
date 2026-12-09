from buska_core.models import NotificacaoMixin

from .base import db


class Notificacao(NotificacaoMixin, db.Model):
    # O mixin traz as colunas, a FK para usuario e o índice idx_notificacoes_usuario.
    __tablename__ = "notificacoes"
