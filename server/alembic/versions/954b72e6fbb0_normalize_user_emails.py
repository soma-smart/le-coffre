"""normalize user emails

An email identifies one person whatever its case: emails are now stored trimmed
and in lower case, so the unique indexes hold regardless of case. Existing
emails, the ones users show and the ones they sign in with, are normalized
here, with the EmailAddress rule.

Two accounts whose emails differ only by case or surrounding spaces are not
merged: which one should keep the address is not something a migration can
decide. The upgrade then stops and names them, for an operator to resolve
before running it again. Nothing is written in that case.

Revision ID: 954b72e6fbb0
Revises: 3f55d54fd53a
Create Date: 2026-12-10 16:00:00.000000

"""
from collections import defaultdict
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '954b72e6fbb0'
down_revision: Union[str, Sequence[str], None] = '3f55d54fd53a'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

# Table, its key column, and what a row of it is, for the message.
TABLES = (
    ("iam__principal__user", "principal_id", "users"),
    ("iam__credential__password", "credential_id", "password logins"),
)


def _normalize(email: str) -> str:
    # Same rule as EmailAddress.
    return email.strip().lower()


def _rows(table: str, key: str) -> list[tuple[object, str]]:
    return list(op.get_bind().execute(sa.text(f"SELECT {key}, email FROM {table}")).all())


def upgrade() -> None:
    """Upgrade schema."""
    rows_by_table = {table: _rows(table, key) for table, key, _ in TABLES}

    collisions = []
    for table, _, what in TABLES:
        emails_by_normalized = defaultdict(list)
        for _, email in rows_by_table[table]:
            emails_by_normalized[_normalize(email)].append(email)
        for normalized, emails in sorted(emails_by_normalized.items()):
            if len(emails) > 1:
                collisions.append(f"{normalized} ({len(emails)} {what}: {', '.join(sorted(emails))})")

    # A password login may differ from its user's profile email, so the two tables
    # can also collide: once normalized, the address would show one account and
    # sign in another. Only a user's own login may share its profile's address.
    profiles_by_normalized = {
        _normalize(email): (principal_id, email) for principal_id, email in rows_by_table["iam__principal__user"]
    }
    login_owners = dict(
        op.get_bind()
        .execute(
            sa.text(
                "SELECT c.id, c.principal_id FROM iam__credential c "
                "JOIN iam__credential__password p ON p.credential_id = c.id"
            )
        )
        .all()
    )
    for credential_id, email in rows_by_table["iam__credential__password"]:
        profile = profiles_by_normalized.get(_normalize(email))
        if profile is not None and profile[0] != login_owners[credential_id]:
            collisions.append(
                f"{_normalize(email)} (a profile: {profile[1]}, another account's password login: {email})"
            )

    if collisions:
        raise RuntimeError(
            "Cannot make user emails unique regardless of case: several accounts share an email. "
            f"Give each of them a distinct email, or delete the extra accounts, then upgrade again: "
            f"{'; '.join(collisions)}"
        )

    for table, key, _ in TABLES:
        for row_key, email in rows_by_table[table]:
            if _normalize(email) != email:
                op.execute(
                    sa.text(f"UPDATE {table} SET email = :email WHERE {key} = :key").bindparams(
                        email=_normalize(email), key=row_key
                    )
                )


def downgrade() -> None:
    """Downgrade schema."""
    # The original case is gone, and the code before accepts emails in lower case.
