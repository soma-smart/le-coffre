"""record the address a pairing is approved from

A pairing approved from another address than the one that started it mints a
token that expires sooner, so the approving address is kept with the pairing
until the exchange, along with whether the approver confirmed another address,
which also shortens it. The starting address it is compared with gets its own
column, empty when that address is a proxy's: created_from_ip keeps whatever
was seen, for the audit trail. Pairings in flight at the upgrade have no
comparable address, and count as approved from another address.

Revision ID: 909b091c5c9a
Revises: ce889535e0ed
Create Date: 2026-12-17 14:06:41.911207

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '909b091c5c9a'
down_revision: Union[str, Sequence[str], None] = 'ce889535e0ed'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        'ExtensionPairing', sa.Column('created_from_comparable_ip', sqlmodel.sql.sqltypes.AutoString(), nullable=True)
    )
    op.add_column('ExtensionPairing', sa.Column('approved_from_ip', sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    op.add_column(
        'ExtensionPairing',
        sa.Column('other_address_confirmed', sa.Boolean(), nullable=False, server_default=sa.false()),
    )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('ExtensionPairing') as batch_op:
        batch_op.drop_column('other_address_confirmed')
        batch_op.drop_column('approved_from_ip')
        batch_op.drop_column('created_from_comparable_ip')
