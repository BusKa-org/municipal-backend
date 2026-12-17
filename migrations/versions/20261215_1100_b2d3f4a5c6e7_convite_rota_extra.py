"""convite: routes besides the main one (the student joins all of them on accept)

Revision ID: b2d3f4a5c6e7
Revises: a1c2e3f4b5d6
Create Date: 2026-12-15 11:00:00.000000+00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic
revision: str = "b2d3f4a5c6e7"
down_revision: Union[str, None] = "a1c2e3f4b5d6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "convite_rota_extra",
        sa.Column(
            "convite_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("convite.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "rota_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("rota.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )


def downgrade() -> None:
    op.drop_table("convite_rota_extra")
