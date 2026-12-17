from buska_core.models import TenantMixin

from .base import db


class Prefeitura(TenantMixin, db.Model):
    __tablename__ = "prefeitura"

    codigo_ibge = db.Column(db.String(10), nullable=False, unique=True, index=True)
    # When on, students from other prefeituras can search and subscribe to this one's routes.
    aceita_alunos_de_fora = db.Column(db.Boolean, nullable=False, server_default="false")

    usuarios = db.relationship("User", backref=db.backref("prefeitura", lazy="joined"), lazy=True)
