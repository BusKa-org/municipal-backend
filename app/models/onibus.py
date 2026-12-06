from buska_core.models import OnibusMixin
from sqlalchemy.dialects.postgresql import UUID

from .base import db


class Onibus(OnibusMixin, db.Model):
    __tablename__ = "onibus"

    prefeitura_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("prefeitura.id", ondelete="CASCADE"), nullable=False
    )

    def __repr__(self):
        return f"<Onibus {self.placa}>"
