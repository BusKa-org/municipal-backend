"""convite: hash of the PIN checked with the e-mail only (sign-up in the app)

Revision ID: a1c2e3f4b5d6
Revises: f0a1b2c3d4e5
Create Date: 2026-12-15 10:00:00.000000+00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic
revision: str = "a1c2e3f4b5d6"
down_revision: Union[str, None] = "f0a1b2c3d4e5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("convite", sa.Column("pin_hash_app", sa.String(length=64), nullable=True))
    op.add_column(
        "convite",
        sa.Column("pin_tentativas_app", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("convite", "pin_tentativas_app")
    op.drop_column("convite", "pin_hash_app")
