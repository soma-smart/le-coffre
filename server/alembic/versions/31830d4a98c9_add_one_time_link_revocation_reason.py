"""add one-time link revocation reason

Nullable: existing revoked links keep no reason, as do the ones someone
revokes by hand.

Revision ID: 31830d4a98c9
Revises: 954b72e6fbb0
Create Date: 2026-12-10 16:37:05.423894

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '31830d4a98c9'
down_revision: Union[str, Sequence[str], None] = '954b72e6fbb0'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('OneTimeLink') as batch_op:
        batch_op.add_column(
            sa.Column('revocation_reason', sqlmodel.sql.sqltypes.AutoString(length=32), nullable=True)
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('OneTimeLink') as batch_op:
        batch_op.drop_column('revocation_reason')
