"""remove a localizacao colaborativa da demo (viagem_relato)

Revision ID: e9f0a1b2c3d4
Revises: d8e9f0a1b2c3
Create Date: 2026-12-05 10:00:00.000000+00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic
revision: str = "e9f0a1b2c3d4"
down_revision: Union[str, None] = "d8e9f0a1b2c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade database schema."""
    op.drop_table("viagem_relato")
    op.drop_column("viagem", "pedido_colaborativo_em")


def downgrade() -> None:
    """Downgrade database schema."""
    op.add_column(
        "viagem", sa.Column("pedido_colaborativo_em", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_table(
        "viagem_relato",
        sa.Column("viagem_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("aluno_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("latitude", sa.Float(), nullable=False),
        sa.Column("longitude", sa.Float(), nullable=False),
        sa.Column("precisao_m", sa.Float(), nullable=False),
        sa.Column("recebido_em", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["viagem_id"], ["viagem.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["aluno_id"], ["aluno.usuario_id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("viagem_id", "aluno_id"),
    )
