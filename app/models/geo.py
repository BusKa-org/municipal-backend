import uuid

from buska_core.models import EnderecoMixin, PontoMixin
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship

from .base import db
from .enum import TipoInstituicao


class Ponto(PontoMixin, db.Model):
    __tablename__ = "ponto"

    prefeitura_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("prefeitura.id", ondelete="CASCADE"), nullable=False
    )

    endereco = relationship(
        "Endereco", back_populates="ponto", uselist=False, cascade="all, delete-orphan"
    )
    instituicao = relationship(
        "Instituicao", back_populates="ponto", uselist=False, cascade="all, delete-orphan"
    )

    def to_dict(self):
        return {
            "id": str(self.id),
            "apelido": self.apelido,
            "latitude": float(self.latitude),
            "longitude": float(self.longitude),
            # Optional: return extra data if available
            "endereco": self.endereco.logradouro if self.endereco else None,
            "instituicao": self.instituicao.nome if self.instituicao else None,
        }


class Endereco(EnderecoMixin, db.Model):
    __tablename__ = "endereco"

    # Student's home address, without a point: deleted with the account.
    aluno_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("aluno.usuario_id", ondelete="CASCADE"), nullable=True
    )

    ponto = relationship("Ponto", back_populates="endereco")


class Instituicao(db.Model):
    __tablename__ = "instituicao"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)

    fonte = db.Column(db.String(20), nullable=False)  # "EMEC" | "INEP" | "MANUAL"
    codigo_externo = db.Column(db.String(30), nullable=False)

    nome = db.Column(db.String(200), nullable=False)
    sigla = db.Column(db.String(40))
    cnpj = db.Column(db.String(20))

    tipo = db.Column(
        db.Enum(TipoInstituicao, name="tipo_instituicao"),
        nullable=False,
    )

    uf = db.Column(db.String(2), nullable=False, index=True)

    prefeitura_id = db.Column(
        UUID(as_uuid=True),
        db.ForeignKey("prefeitura.id"),
        nullable=False,
        index=True,
    )

    prefeitura = db.relationship("Prefeitura", lazy="joined")

    situacao = db.Column(db.String(80))
    categoria_administrativa = db.Column(db.String(80))
    organizacao_academica = db.Column(db.String(80))

    ponto_id = db.Column(
        UUID(as_uuid=True),
        db.ForeignKey("ponto.id", ondelete="CASCADE"),
        nullable=True,
    )

    ponto = relationship("Ponto", back_populates="instituicao")

    __table_args__ = (
        db.UniqueConstraint(
            "fonte",
            "codigo_externo",
            name="uq_instituicao_fonte_codigo_externo",
        ),
    )
