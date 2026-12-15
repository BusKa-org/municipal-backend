"""rota: duração estimada da viagem (motorista e ônibus ocupados durante ela)

Revision ID: c3e4f5a6b7d8
Revises: b2d3f4a5c6e7
Create Date: 2026-12-15 12:00:00.000000+00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic
revision: str = "c3e4f5a6b7d8"
down_revision: Union[str, None] = "b2d3f4a5c6e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("rota", sa.Column("duracao_estimada_minutos", sa.Integer(), nullable=True))
    op.create_check_constraint(
        "ck_rota_duracao_estimada", "rota", "duracao_estimada_minutos BETWEEN 1 AND 1440"
    )


def downgrade() -> None:
    op.drop_constraint("ck_rota_duracao_estimada", "rota", type_="check")
    op.drop_column("rota", "duracao_estimada_minutos")
