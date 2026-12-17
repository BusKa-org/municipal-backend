import uuid

from sqlalchemy.dialects.postgresql import UUID

from .base import db

CRIACAO, ALTERACAO, EXCLUSAO, APROVACAO = "CRIACAO", "ALTERACAO", "EXCLUSAO", "APROVACAO"
ACOES = (CRIACAO, ALTERACAO, EXCLUSAO, APROVACAO)


class Atividade(db.Model):
    """O que cada gestor fez. Só se insere: nenhuma tela altera nem apaga."""

    __tablename__ = "atividade"
    __table_args__ = (db.Index("idx_atividade_prefeitura_data", "prefeitura_id", "criada_em"),)

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    prefeitura_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("prefeitura.id", ondelete="CASCADE"), nullable=False
    )
    gestor_id = db.Column(UUID(as_uuid=True), db.ForeignKey("usuario.id", ondelete="SET NULL"))
    # Guardado aqui para o histórico não mudar se a conta for renomeada ou excluída.
    gestor_nome = db.Column(db.String(100), nullable=False)
    acao = db.Column(db.String(20), nullable=False)
    descricao = db.Column(db.String(300), nullable=False)
    detalhe = db.Column(db.String(300), nullable=False, default="")
    criada_em = db.Column(
        db.DateTime(timezone=True), nullable=False, server_default=db.func.clock_timestamp()
    )


class ConviteGestor(db.Model):
    """Convite para administrar a prefeitura. O token só existe em hash; o link vai por e-mail."""

    __tablename__ = "convite_gestor"
    __table_args__ = (
        # Um convite em aberto por e-mail: dois gestores convidando juntos não geram dois links.
        db.Index(
            "uq_convite_gestor_aberto",
            db.text("lower(email)"),
            unique=True,
            postgresql_where=db.text("aceito_em IS NULL AND cancelado_em IS NULL"),
        ),
    )

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    prefeitura_id = db.Column(
        UUID(as_uuid=True), db.ForeignKey("prefeitura.id", ondelete="CASCADE"), nullable=False
    )
    nome = db.Column(db.String(100), nullable=False)
    email = db.Column(db.String(120), nullable=False)
    master = db.Column(db.Boolean, nullable=False, default=False)
    token_hash = db.Column(db.String(64), nullable=False, unique=True)
    expira_em = db.Column(db.DateTime(timezone=True), nullable=False)
    aceito_em = db.Column(db.DateTime(timezone=True))
    cancelado_em = db.Column(db.DateTime(timezone=True))
    criado_em = db.Column(db.DateTime(timezone=True), nullable=False, server_default=db.func.now())

    prefeitura = db.relationship("Prefeitura")
