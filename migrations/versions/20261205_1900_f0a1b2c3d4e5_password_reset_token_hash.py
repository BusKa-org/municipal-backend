"""password_reset_token guarda só o hash (SHA-256) do token, como o buska-core

Os links de redefinição em aberto deixam de valer: o token em texto puro não é
convertido, as linhas são apagadas e quem pediu recebe um link novo ao pedir de novo.

Revision ID: f0a1b2c3d4e5
Revises: e9f0a1b2c3d4
Create Date: 2026-12-05 19:00:00.000000+00:00
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic
revision: str = "f0a1b2c3d4e5"
down_revision: Union[str, None] = "e9f0a1b2c3d4"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade database schema."""
    op.execute("DELETE FROM password_reset_token")
    op.drop_column("password_reset_token", "token")
    op.add_column("password_reset_token", sa.Column("token_hash", sa.String(64), nullable=False))
    op.create_unique_constraint(
        "password_reset_token_token_hash_key", "password_reset_token", ["token_hash"]
    )


def downgrade() -> None:
    """Downgrade database schema."""
    # O hash não volta a ser token: os links em aberto também se perdem na volta.
    op.execute("DELETE FROM password_reset_token")
    op.drop_column("password_reset_token", "token_hash")
    op.add_column("password_reset_token", sa.Column("token", sa.String(64), nullable=False))
    op.create_unique_constraint("password_reset_token_token_key", "password_reset_token", ["token"])
