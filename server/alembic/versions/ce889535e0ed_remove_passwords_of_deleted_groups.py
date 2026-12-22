"""remove passwords of deleted groups

Deleting an account used to leave the passwords of its personal group, and
deleting a group along with its last owner those of that group. Their owner
group is gone, so nobody can edit, delete or unshare them any more, while the
groups they were shared with can still read them.

This removes every password whose owner group no longer exists, with its
shares and one-time links, and the shares held by groups that no longer exist.
Password history is kept.

Revision ID: ce889535e0ed
Revises: e448bca31aa3
Create Date: 2026-12-16 16:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = 'ce889535e0ed'
down_revision: Union[str, Sequence[str], None] = 'e448bca31aa3'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_ORPHANED_PASSWORDS = 'SELECT resource_id FROM "Ownership" WHERE group_id NOT IN (SELECT id FROM "Group")'


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(sa.text(f'DELETE FROM "OneTimeLink" WHERE password_id IN ({_ORPHANED_PASSWORDS})'))
    op.execute(sa.text(f'DELETE FROM "Permission" WHERE resource_id IN ({_ORPHANED_PASSWORDS})'))
    op.execute(sa.text(f'DELETE FROM "Password" WHERE id IN ({_ORPHANED_PASSWORDS})'))
    op.execute(sa.text('DELETE FROM "Ownership" WHERE group_id NOT IN (SELECT id FROM "Group")'))
    op.execute(sa.text('DELETE FROM "Permission" WHERE group_id NOT IN (SELECT id FROM "Group")'))


def downgrade() -> None:
    """Downgrade schema."""
    # The rows are gone, and nothing could reach them before either.
