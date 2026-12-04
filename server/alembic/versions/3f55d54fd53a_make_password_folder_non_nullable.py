"""make password folder non-nullable

A password always lives in a folder, "default" being the group root. Folder
names lose their surrounding spaces, and rows left without one, NULL, empty or
blank, are moved to the root before the column refuses a NULL.

Revision ID: 3f55d54fd53a
Revises: c0b216aa41a7
Create Date: 2026-12-04 10:00:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '3f55d54fd53a'
down_revision: Union[str, Sequence[str], None] = 'c0b216aa41a7'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(sa.text("""UPDATE "Password" SET folder = TRIM(folder) WHERE folder <> TRIM(folder)"""))
    op.execute(sa.text("""UPDATE "Password" SET folder = 'default' WHERE folder IS NULL OR folder = ''"""))

    with op.batch_alter_table('Password') as batch_op:
        batch_op.alter_column('folder', existing_type=sqlmodel.sql.sqltypes.AutoString(), nullable=False)


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('Password') as batch_op:
        batch_op.alter_column('folder', existing_type=sqlmodel.sql.sqltypes.AutoString(), nullable=True)
