"""gestor master, convite de gestor, histórico de atividades e configurações da prefeitura

Revision ID: b2d3f4a5c6e7
Revises: a1c2e3f4b5d6
Create Date: 2026-12-17 01:00:00.000000+00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


# revision identifiers, used by Alembic
revision: str = 'b2d3f4a5c6e7'
down_revision: Union[str, None] = 'a1c2e3f4b5d6'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

PARAMETROS = [
    sa.Column('orgao_responsavel', sa.String(100), server_default='', nullable=False),
    sa.Column('ocupacao_alta', sa.Integer(), server_default='85', nullable=False),
    sa.Column('ocupacao_baixa', sa.Integer(), server_default='49', nullable=False),
    sa.Column('tolerancia_minutos', sa.Integer(), server_default='10', nullable=False),
    sa.Column('logo', sa.LargeBinary(), nullable=True),
    sa.Column('logo_tipo', sa.String(20), nullable=True),
    sa.Column('logo_em', sa.DateTime(timezone=True), nullable=True),
]


def upgrade() -> None:
    """Upgrade database schema."""
    op.add_column('gestor', sa.Column('master', sa.Boolean(), server_default='false', nullable=False))
    # Quem já era gestor podia tudo: continua podendo.
    op.execute('UPDATE gestor SET master = true')
    for coluna in PARAMETROS:
        op.add_column('prefeitura', coluna.copy())
    op.create_table(
        'atividade',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('prefeitura_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('prefeitura.id', ondelete='CASCADE'), nullable=False),
        sa.Column('gestor_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('usuario.id', ondelete='SET NULL')),
        sa.Column('gestor_nome', sa.String(100), nullable=False),
        sa.Column('acao', sa.String(20), nullable=False),
        sa.Column('descricao', sa.String(300), nullable=False),
        sa.Column('detalhe', sa.String(300), nullable=False),
        sa.Column('criada_em', sa.DateTime(timezone=True), server_default=sa.text('clock_timestamp()'), nullable=False),
    )
    op.create_index('idx_atividade_prefeitura_data', 'atividade', ['prefeitura_id', 'criada_em'])
    op.create_table(
        'convite_gestor',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('prefeitura_id', postgresql.UUID(as_uuid=True), sa.ForeignKey('prefeitura.id', ondelete='CASCADE'), nullable=False),
        sa.Column('nome', sa.String(100), nullable=False),
        sa.Column('email', sa.String(120), nullable=False),
        sa.Column('master', sa.Boolean(), nullable=False),
        sa.Column('token_hash', sa.String(64), nullable=False, unique=True),
        sa.Column('expira_em', sa.DateTime(timezone=True), nullable=False),
        sa.Column('aceito_em', sa.DateTime(timezone=True)),
        sa.Column('cancelado_em', sa.DateTime(timezone=True)),
        sa.Column('criado_em', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    )
    op.create_index(
        'uq_convite_gestor_aberto', 'convite_gestor', [sa.text('lower(email)')], unique=True,
        postgresql_where=sa.text('aceito_em IS NULL AND cancelado_em IS NULL'),
    )


def downgrade() -> None:
    """Downgrade database schema."""
    op.drop_table('convite_gestor')
    op.drop_table('atividade')
    for coluna in reversed(PARAMETROS):
        op.drop_column('prefeitura', coluna.name)
    op.drop_column('gestor', 'master')
