from buska_core.models import (  # noqa: F401 (status reexportados)
    ACEITO,
    CANCELADO,
    CONVITE_STATUS,
    ENVIADO,
    EXPIRADO,
    PENDENTE,
    ConviteMixin,
)
from sqlalchemy.dialects.postgresql import UUID

from .base import db

STATUS_DO_CONVITE = CONVITE_STATUS


class Convite(ConviteMixin, db.Model):
    """Convite para o aluno concluir o próprio cadastro. Token e PIN só existem em hash."""

    __tablename__ = "convite"
    __table_args__ = (
        db.Index("idx_convite_prefeitura_status", "prefeitura_id", "status"),
        # Um convite em aberto por e-mail e prefeitura.
        db.Index(
            "uq_convite_aberto_por_email",
            "prefeitura_id",
            "email",
            unique=True,
            postgresql_where=db.text("status IN ('PENDENTE', 'ENVIADO')"),
        ),
    )

    prefeitura_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("prefeitura.id", ondelete="CASCADE"), nullable=False
    )
    criado_por_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuario.id", ondelete="SET NULL"))

    # Pré-cadastro feito pelo gestor
    telefone = db.Column(db.String(20))
    ponto_id = db.Column(UUID(as_uuid=True), db.ForeignKey("ponto.id", ondelete="SET NULL"))
    instituicao_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("instituicao.id", ondelete="SET NULL")
    )
    rota_id = db.Column(UUID(as_uuid=True), db.ForeignKey("rota.id", ondelete="SET NULL"))

    # PIN conferido só com o e-mail, para o cadastro pelo app (o do core exige o token do link).
    pin_hash_app = db.Column(db.String(64))
    termos_versao = db.Column(db.String(20))
    aluno_id = db.Column(UUID(as_uuid=True), db.ForeignKey("aluno.usuario_id", ondelete="SET NULL"))

    ponto = db.relationship("Ponto")
    instituicao = db.relationship("Instituicao")
    rota = db.relationship("Rota")
