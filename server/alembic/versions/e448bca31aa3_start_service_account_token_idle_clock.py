"""start service account token idle clock

Service account tokens now stop working after a period without use, counted
from their last use or, before any, from their issuance. Every token held
today starts that clock at the upgrade, whatever its past use: one unused for
longer than the limit must not stop working the moment the new code runs.

The account's own last use, the one a listing shows, is left as it is.

Revision ID: e448bca31aa3
Revises: 3f55d54fd53a
Create Date: 2026-12-10 10:00:00.000000

"""
from datetime import UTC, datetime
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = 'e448bca31aa3'
down_revision: Union[str, Sequence[str], None] = '3f55d54fd53a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        sa.text(
            """
            UPDATE iam__credential__token SET last_used_at = :now
            WHERE credential_id IN (
                SELECT c.id FROM iam__credential c
                JOIN iam__principal p ON p.id = c.principal_id
                WHERE p.kind = 'service_account'
            )
            """
        ).bindparams(now=datetime.now(UTC).replace(tzinfo=None))
    )


def downgrade() -> None:
    """Downgrade schema."""
    # The code before only reads these dates to coarsen how often it writes them.
