import uuid

from sqlalchemy.dialects.postgresql import UUID

from .base import db


class Prefeitura(db.Model):
    __tablename__ = "prefeitura"

    id = db.Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    nome = db.Column(db.String(150), nullable=False)
    estado = db.Column(db.String(2), nullable=False)
    codigo_ibge = db.Column(db.String(10), nullable=False, unique=True, index=True)
    ativo = db.Column(db.Boolean, server_default="true")
    # Quando ligado, alunos de outras prefeituras podem buscar e se inscrever nas rotas desta.
    aceita_alunos_de_fora = db.Column(db.Boolean, nullable=False, server_default="false")

    # Configurações do painel do gestor.
    orgao_responsavel = db.Column(db.String(100), nullable=False, default="", server_default="")
    ocupacao_alta = db.Column(db.Integer, nullable=False, default=85, server_default="85")
    ocupacao_baixa = db.Column(db.Integer, nullable=False, default=49, server_default="49")
    tolerancia_minutos = db.Column(db.Integer, nullable=False, default=10, server_default="10")
    # A imagem só é lida quando pedida: a prefeitura vem junto com todo usuário.
    logo = db.deferred(db.Column(db.LargeBinary, nullable=True))
    logo_tipo = db.Column(db.String(20), nullable=True)
    logo_em = db.Column(db.DateTime(timezone=True), nullable=True)

    created_at = db.Column(db.DateTime(timezone=True), server_default=db.func.now())

    usuarios = db.relationship("User", backref=db.backref("prefeitura", lazy="joined"), lazy=True)
