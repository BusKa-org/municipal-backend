"""rota: nome único por prefeitura; rota e ônibus: versão para edição simultânea

Revision ID: a1c2e3f4b5d6
Revises: d9e0f1a2b3c4
Create Date: 2026-12-17 00:00:00.000000+00:00
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op


# revision identifiers, used by Alembic
revision: str = 'a1c2e3f4b5d6'
down_revision: Union[str, None] = 'd9e0f1a2b3c4'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade database schema."""
    for tabela in ('rota', 'onibus'):
        op.add_column(tabela, sa.Column('versao', sa.Integer(), server_default='1', nullable=False))
    op.create_index(
        'uq_rota_prefeitura_nome', 'rota', ['prefeitura_id', sa.text('lower(btrim(nome))')], unique=True
    )


def downgrade() -> None:
    """Downgrade database schema."""
    op.drop_index('uq_rota_prefeitura_nome', table_name='rota')
    for tabela in ('onibus', 'rota'):
        op.drop_column(tabela, 'versao')
