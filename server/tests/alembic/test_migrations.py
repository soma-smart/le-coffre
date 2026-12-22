"""
Tests for Alembic database migrations.

This module tests that migrations can be applied and rolled back successfully.
"""

import importlib
import inspect
import json
import os
import tempfile
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pytest
import sqlalchemy
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlmodel import SQLModel

from alembic import command


def get_expected_application_tables():
    """
    Dynamically discover all SQLModel table classes from the application.

    This function scans all adapters/secondary/sql/__init__.py files in the src directory,
    imports them, and extracts all classes that inherit from SQLModel and have table=True.
    This ensures the test automatically stays in sync with model changes.
    """
    # Get the src directory path
    src_dir = Path(__file__).parent.parent.parent / "src"

    # Find all sql __init__.py files
    sql_init_files = list(src_dir.glob("**/adapters/secondary/sql/__init__.py"))

    table_names = []

    for init_file in sql_init_files:
        # Build module path relative to src directory
        relative_path = init_file.relative_to(src_dir)
        module_parts = list(relative_path.parts[:-1])  # Remove __init__.py
        module_name = ".".join(module_parts)

        try:
            # Import the module
            module = importlib.import_module(module_name)

            # Inspect all members of the module
            for _, obj in inspect.getmembers(module):
                # Check if it's a class that inherits from SQLModel
                if inspect.isclass(obj) and issubclass(obj, SQLModel) and obj is not SQLModel:
                    # Only table=True classes are mapped; every SQLModel has a __tablename__
                    if hasattr(obj, "__table__"):
                        table_names.append(obj.__tablename__)
        except (ImportError, AttributeError):
            # Some modules might not be importable or might not have tables
            # This is expected (e.g., shared_kernel has no tables)
            continue

    return sorted(set(table_names))  # Return unique sorted list


@pytest.fixture
def temp_database():
    """Create a temporary SQLite database for testing."""
    db_fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(db_fd)

    database_url = f"sqlite:///{db_path}"

    yield database_url, db_path

    # Cleanup
    try:
        os.unlink(db_path)
    except OSError:
        pass


@pytest.fixture
def alembic_config(temp_database):
    """Create an Alembic config for testing."""
    database_url, _ = temp_database

    # Get the path to alembic.ini
    alembic_ini_path = Path(__file__).parent.parent.parent / "alembic.ini"

    config = Config(str(alembic_ini_path))
    config.set_main_option("sqlalchemy.url", database_url)

    return config


def test_upgrade_migration_creates_all_tables(alembic_config, temp_database):
    """Test that running 'upgrade head' creates all expected tables."""
    database_url, db_path = temp_database

    # Run migrations
    command.upgrade(alembic_config, "head")

    # Verify tables were created
    engine = create_engine(database_url)
    with engine.connect() as conn:
        # Check for alembic version table
        result = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name='alembic_version'"))
        assert result.fetchone() is not None, "alembic_version table should exist"

        # Get expected tables dynamically from model __tablename__ attributes
        # This ensures the test stays in sync with model changes
        expected_tables = get_expected_application_tables()

        # Verify each expected table exists
        for table_name in expected_tables:
            result = conn.execute(
                text("SELECT name FROM sqlite_master WHERE type='table' AND name=:table_name"),
                {"table_name": table_name},
            )
            assert result.fetchone() is not None, f"Table {table_name} should exist after migration"

    engine.dispose()


def test_downgrade_migration_removes_tables(alembic_config, temp_database):
    """Test that running 'downgrade' removes all tables."""
    database_url, db_path = temp_database

    # First upgrade to head
    command.upgrade(alembic_config, "head")

    # Verify tables exist
    engine = create_engine(database_url)
    with engine.connect() as conn:
        result = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name='iam__principal'"))
        assert result.fetchone() is not None, "iam__principal should exist before downgrade"
    engine.dispose()

    # Now downgrade
    command.downgrade(alembic_config, "base")

    # Verify tables are removed (except alembic_version)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        result = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name='iam__principal'"))
        assert result.fetchone() is None, "iam__principal should not exist after downgrade"

        result = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name='Vault'"))
        assert result.fetchone() is None, "Vault table should not exist after downgrade"

        # alembic_version should still exist
        result = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name='alembic_version'"))
        assert result.fetchone() is not None, "alembic_version table should still exist"

    engine.dispose()


def test_migration_is_at_head_after_upgrade(alembic_config, temp_database):
    """Test that after upgrade, the database is at the head revision."""
    database_url, db_path = temp_database

    # Run migrations
    command.upgrade(alembic_config, "head")

    # Get the current revision
    script = ScriptDirectory.from_config(alembic_config)
    head_revision = script.get_current_head()

    # Check database revision
    engine = create_engine(database_url)
    with engine.connect() as conn:
        result = conn.execute(text("SELECT version_num FROM alembic_version"))
        current_revision = result.fetchone()[0]
    engine.dispose()

    assert current_revision == head_revision, (
        f"Database should be at head revision {head_revision}, but is at {current_revision}"
    )


def test_multiple_upgrade_downgrade_cycles(alembic_config, temp_database):
    """Test that migrations can be applied and rolled back multiple times."""
    database_url, db_path = temp_database

    # Cycle 1: Upgrade
    command.upgrade(alembic_config, "head")
    engine = create_engine(database_url)
    with engine.connect() as conn:
        result = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name='iam__principal'"))
        assert result.fetchone() is not None
    engine.dispose()

    # Cycle 1: Downgrade
    command.downgrade(alembic_config, "base")
    engine = create_engine(database_url)
    with engine.connect() as conn:
        result = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name='iam__principal'"))
        assert result.fetchone() is None
    engine.dispose()

    # Cycle 2: Upgrade again
    command.upgrade(alembic_config, "head")
    engine = create_engine(database_url)
    with engine.connect() as conn:
        result = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name='iam__principal'"))
        assert result.fetchone() is not None
    engine.dispose()

    # Cycle 2: Downgrade again
    command.downgrade(alembic_config, "base")
    engine = create_engine(database_url)
    with engine.connect() as conn:
        result = conn.execute(text("SELECT name FROM sqlite_master WHERE type='table' AND name='iam__principal'"))
        assert result.fetchone() is None
    engine.dispose()


PRE_PRINCIPAL_REVISION = "6f3f296a75c9"
"""Last revision where users and service accounts had their own tables."""

PRINCIPAL_REVISION = "b2756d236d95"
"""Revision adding the principal registry, before credentials had their own tables."""

CREDENTIALS_REVISION = "c2fe6004a6d0"
"""Revision moving credentials to their own tables, while revoked accounts still kept their token."""

REVOKED_TOKENS_REVISION = "528c0676a893"
"""Revision deleting the token credentials of revoked service accounts."""


def test_principal_registry_migration_keeps_every_id_with_its_kind(alembic_config, temp_database):
    """Users and service accounts survive the move, under the same ids, and come back on downgrade."""
    database_url, _ = temp_database
    user_id, account_id, group_id = uuid4(), uuid4(), uuid4()

    command.upgrade(alembic_config, PRE_PRINCIPAL_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                'INSERT INTO "User" (id, username, email, name, roles, current_refresh_token_jti) '
                "VALUES (:id, 'alice', 'alice@example.com', 'Alice', '[\"admin\"]', 'jti-1')"
            ),
            {"id": user_id.hex},
        )
        conn.execute(
            text(
                'INSERT INTO "ServiceAccount" (id, group_id, name, token_hash) '
                "VALUES (:id, :group_id, 'nightly-backup', 'hash-1')"
            ),
            {"id": account_id.hex, "group_id": group_id.hex},
        )
    engine.dispose()

    command.upgrade(alembic_config, PRINCIPAL_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        kinds = dict(conn.execute(text("SELECT id, kind FROM iam__principal")).all())
        user = conn.execute(
            text("SELECT username, email, name, roles, current_refresh_token_jti FROM iam__principal__user")
        ).one()
        account = conn.execute(
            text("SELECT principal_id, group_id, name, token_hash FROM iam__principal__service_account")
        ).one()
    engine.dispose()

    assert kinds == {user_id.hex: "user", account_id.hex: "service_account"}
    assert tuple(user) == ("alice", "alice@example.com", "Alice", '["admin"]', "jti-1")
    assert tuple(account) == (account_id.hex, group_id.hex, "nightly-backup", "hash-1")

    command.downgrade(alembic_config, PRE_PRINCIPAL_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        assert conn.execute(text('SELECT id, username FROM "User"')).all() == [(user_id.hex, "alice")]
        assert conn.execute(text('SELECT id, token_hash FROM "ServiceAccount"')).all() == [(account_id.hex, "hash-1")]
    engine.dispose()


def test_credentials_migration_moves_every_verifier_to_its_principal(alembic_config, temp_database):
    """Passwords, SSO subjects and token hashes move to credential tables and come back on downgrade."""
    database_url, _ = temp_database
    user_id, sso_user_id, orphan_id, account_id = uuid4(), uuid4(), uuid4(), uuid4()

    command.upgrade(alembic_config, PRINCIPAL_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        for principal_id, kind in ((user_id, "user"), (sso_user_id, "user"), (account_id, "service_account")):
            conn.execute(
                text("INSERT INTO iam__principal (id, kind) VALUES (:id, :kind)"),
                {"id": principal_id.hex, "kind": kind},
            )
        for principal_id, username in ((user_id, "alice"), (sso_user_id, "bob")):
            conn.execute(
                text(
                    "INSERT INTO iam__principal__user (principal_id, username, email, name, roles) "
                    "VALUES (:id, :username, :email, :name, '[]')"
                ),
                {"id": principal_id.hex, "username": username, "email": f"{username}@new.example", "name": username},
            )
        conn.execute(
            text(
                "INSERT INTO iam__principal__service_account (principal_id, group_id, name, token_hash) "
                "VALUES (:id, :group_id, 'nightly-backup', 'hash-1')"
            ),
            {"id": account_id.hex, "group_id": uuid4().hex},
        )
        # The copies drifted from the user: the login email must survive, the display name must not.
        for principal_id, email in ((user_id, "alice@old.example"), (orphan_id, "gone@example.com")):
            conn.execute(
                text(
                    'INSERT INTO "UserPassword" (id, email, password_hash, display_name) '
                    "VALUES (:id, :email, :hash, 'Stale Name')"
                ),
                {"id": principal_id.hex, "email": email, "hash": b"bcrypt-hash"},
            )
        conn.execute(
            text(
                'INSERT INTO "SsoUser" (internal_user_id, email, display_name, sso_user_id, sso_provider) '
                "VALUES (:id, 'bob@old.example', 'Stale Name', 'subject-1', 'google')"
            ),
            {"id": sso_user_id.hex},
        )
    engine.dispose()

    command.upgrade(alembic_config, CREDENTIALS_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:

        def credentials(kind: str, columns: str) -> list:
            return conn.execute(
                text(
                    f"SELECT c.principal_id, {columns} FROM iam__credential c "
                    f"JOIN iam__credential__{kind} d ON d.credential_id = c.id WHERE c.kind = :kind"
                ),
                {"kind": kind},
            ).all()

        passwords = credentials("password", "d.email, d.password_hash")
        sso = credentials("sso", "d.provider, d.subject")
        tokens = credentials("token", "d.token_hash")
        registered = conn.execute(text("SELECT count(*) FROM iam__credential")).scalar_one()
        account_columns = {
            row[1] for row in conn.execute(text("PRAGMA table_info(iam__principal__service_account)")).all()
        }
    engine.dispose()

    # The orphaned password is left behind: it pointed to no principal.
    assert passwords == [(user_id.hex, "alice@old.example", b"bcrypt-hash")]
    assert sso == [(sso_user_id.hex, "google", "subject-1")]
    assert tokens == [(account_id.hex, "hash-1")]
    assert registered == 3
    assert "token_hash" not in account_columns

    command.downgrade(alembic_config, PRINCIPAL_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        assert conn.execute(text('SELECT id, email, display_name FROM "UserPassword"')).all() == [
            (user_id.hex, "alice@old.example", "alice")
        ]
        assert conn.execute(text('SELECT internal_user_id, email, display_name, sso_user_id FROM "SsoUser"')).all() == [
            (sso_user_id.hex, "bob@new.example", "bob", "subject-1")
        ]
        assert conn.execute(text("SELECT principal_id, token_hash FROM iam__principal__service_account")).all() == [
            (account_id.hex, "hash-1")
        ]
    engine.dispose()


def test_revoked_tokens_migration_deletes_only_revoked_accounts_tokens(alembic_config, temp_database):
    """A revoked account loses its token credential; an active one keeps it."""
    database_url, _ = temp_database
    active_id, revoked_id = uuid4(), uuid4()

    command.upgrade(alembic_config, CREDENTIALS_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        for principal_id, revoked_at in ((active_id, None), (revoked_id, "2026-01-01 12:00:00")):
            credential_id = uuid4()
            conn.execute(
                text("INSERT INTO iam__principal (id, kind) VALUES (:id, 'service_account')"), {"id": principal_id.hex}
            )
            conn.execute(
                text(
                    "INSERT INTO iam__principal__service_account (principal_id, group_id, name, revoked_at) "
                    "VALUES (:id, :group_id, 'nightly-backup', :revoked_at)"
                ),
                {"id": principal_id.hex, "group_id": uuid4().hex, "revoked_at": revoked_at},
            )
            conn.execute(
                text("INSERT INTO iam__credential (id, kind, principal_id) VALUES (:id, 'token', :principal_id)"),
                {"id": credential_id.hex, "principal_id": principal_id.hex},
            )
            conn.execute(
                text("INSERT INTO iam__credential__token (credential_id, token_hash) VALUES (:id, :hash)"),
                {"id": credential_id.hex, "hash": f"hash-{principal_id.hex}"},
            )
    engine.dispose()

    command.upgrade(alembic_config, REVOKED_TOKENS_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        registered = conn.execute(text("SELECT principal_id FROM iam__credential")).scalars().all()
        hashes = conn.execute(text("SELECT token_hash FROM iam__credential__token")).scalars().all()
    engine.dispose()

    assert registered == [active_id.hex]
    assert hashes == [f"hash-{active_id.hex}"]


def test_credentials_downgrade_restores_a_hash_for_every_service_account(alembic_config, temp_database):
    """Revoked accounts hold no token and some may hold several, yet the restored column is not nullable."""
    database_url, _ = temp_database
    revoked_id, multi_id, single_id = uuid4(), uuid4(), uuid4()
    hashes = {multi_id: ["b" * 64, "a" * 64], single_id: ["c" * 64]}
    group_id = uuid4()

    command.upgrade(alembic_config, CREDENTIALS_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO "Group" (id, name, is_personal) VALUES (:id, 'Team', 0)"""), {"id": group_id.hex}
        )
        for principal_id, revoked_at in ((revoked_id, "2026-01-01 12:00:00"), (multi_id, None), (single_id, None)):
            conn.execute(
                text("INSERT INTO iam__principal (id, kind) VALUES (:id, 'service_account')"), {"id": principal_id.hex}
            )
            conn.execute(
                text(
                    "INSERT INTO iam__principal__service_account (principal_id, group_id, name, revoked_at) "
                    "VALUES (:id, :group_id, 'nightly-backup', :revoked_at)"
                ),
                {"id": principal_id.hex, "group_id": group_id.hex, "revoked_at": revoked_at},
            )
            for token_hash in hashes.get(principal_id, []):
                credential_id = uuid4()
                conn.execute(
                    text("INSERT INTO iam__credential (id, kind, principal_id) VALUES (:id, 'token', :principal_id)"),
                    {"id": credential_id.hex, "principal_id": principal_id.hex},
                )
                conn.execute(
                    text("INSERT INTO iam__credential__token (credential_id, token_hash) VALUES (:id, :hash)"),
                    {"id": credential_id.hex, "hash": token_hash},
                )
    engine.dispose()

    command.upgrade(alembic_config, "head")
    command.downgrade(alembic_config, PRINCIPAL_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        restored = dict(
            conn.execute(text("SELECT principal_id, token_hash FROM iam__principal__service_account")).all()
        )
    engine.dispose()

    assert restored[single_id.hex] == "c" * 64
    assert restored[multi_id.hex] == "a" * 64
    assert restored[revoked_id.hex] == f"revoked:{revoked_id.hex}"


def test_deleting_a_principal_deletes_its_credentials(alembic_config, temp_database):
    """The foreign keys cascade from the principal to its registry rows, then to their details."""
    database_url, _ = temp_database
    principal_id, credential_id = uuid4(), uuid4()
    command.upgrade(alembic_config, "head")

    engine = create_engine(database_url)
    with engine.begin() as conn:
        # SQLite enforces foreign keys, and so runs the cascade, only when asked to.
        conn.execute(text("PRAGMA foreign_keys = ON"))
        conn.execute(text("INSERT INTO iam__principal (id, kind) VALUES (:id, 'user')"), {"id": principal_id.hex})
        conn.execute(
            text("INSERT INTO iam__credential (id, kind, principal_id) VALUES (:id, 'password', :principal_id)"),
            {"id": credential_id.hex, "principal_id": principal_id.hex},
        )
        conn.execute(
            text(
                "INSERT INTO iam__credential__password (credential_id, email, password_hash) "
                "VALUES (:id, 'alice@example.com', :hash)"
            ),
            {"id": credential_id.hex, "hash": b"bcrypt-hash"},
        )

        conn.execute(text("DELETE FROM iam__principal WHERE id = :id"), {"id": principal_id.hex})

        assert conn.execute(text("SELECT count(*) FROM iam__credential")).scalar_one() == 0
        assert conn.execute(text("SELECT count(*) FROM iam__credential__password")).scalar_one() == 0
    engine.dispose()


def test_principal_kind_column_accepts_exactly_the_enum_values(alembic_config, temp_database):
    """Adding a PrincipalKind without a migration extending the CHECK constraint fails here."""
    from identity_access_management_context.adapters.secondary.sql import PrincipalKind

    database_url, _ = temp_database
    command.upgrade(alembic_config, "head")

    engine = create_engine(database_url)
    with engine.begin() as conn:
        for kind in PrincipalKind:
            conn.execute(
                text("INSERT INTO iam__principal (id, kind) VALUES (:id, :kind)"),
                {"id": uuid4().hex, "kind": kind.value},
            )
    with pytest.raises(IntegrityError), engine.begin() as conn:
        conn.execute(text("INSERT INTO iam__principal (id, kind) VALUES (:id, 'robot')"), {"id": uuid4().hex})
    engine.dispose()


def test_a_principal_may_hold_several_credentials_of_one_kind(alembic_config, temp_database):
    """Credentials of a kind are not limited to one per principal."""
    database_url, _ = temp_database
    command.upgrade(alembic_config, "head")
    principal_id = uuid4()

    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO iam__principal (id, kind) VALUES (:id, 'user')"), {"id": principal_id.hex})
        for _ in range(2):
            conn.execute(
                text("INSERT INTO iam__credential (id, kind, principal_id) VALUES (:id, 'password', :principal_id)"),
                {"id": uuid4().hex, "principal_id": principal_id.hex},
            )
        registered = conn.execute(
            text("SELECT count(*) FROM iam__credential WHERE principal_id = :id"), {"id": principal_id.hex}
        ).scalar_one()
    engine.dispose()

    assert registered == 2


PRINCIPAL_COLUMNS_REVISION = "83cc85f63482"
"""Revision renaming the user columns that hold any principal."""


def test_principal_columns_migration_keeps_every_value(alembic_config, temp_database):
    """Renamed columns keep their values, and get their old names back on downgrade."""
    database_url, _ = temp_database
    principal_id, group_id = uuid4().hex, uuid4().hex
    rows = {
        "Group": ("id, name, is_personal, user_id", f"'{group_id}', 'Personal', 1, '{principal_id}'"),
        "GroupMember": ("group_id, user_id, is_owner", f"'{group_id}', '{principal_id}', 1"),
        "AuthSession": (
            "id, user_id, current_refresh_token_jti, created_at, updated_at",
            f"'{uuid4().hex}', '{principal_id}', 'jti-1', '2026-01-01 12:00:00', '2026-01-01 12:00:00'",
        ),
        "RevokedToken": (
            "id, jti, user_id, token_type, revoked_at, reason",
            f"'{uuid4().hex}', 'jti-2', '{principal_id}', 'refresh', '2026-01-01 12:00:00', 'logout'",
        ),
        "IamEvent": (
            "event_id, event_type, occurred_on, actor_user_id, event_data",
            f"'{uuid4().hex}', 'GroupCreatedEvent', '2026-01-01 12:00:00', '{principal_id}', '{{}}'",
        ),
        "PasswordEvent": (
            "event_id, event_type, occurred_on, password_id, actor_user_id, event_data",
            f"'{uuid4().hex}', 'PasswordCreatedEvent', '2026-01-01 12:00:00', '{uuid4().hex}', '{principal_id}', '{{}}'",
        ),
        "VaultEvent": (
            "event_id, event_type, occurred_on, actor_user_id, event_data",
            f"'{uuid4().hex}', 'VaultLockedEvent', '2026-01-01 12:00:00', '{principal_id}', '{{}}'",
        ),
        "OneTimeLink": (
            "id, password_id, token_hash, created_by_user_id, created_at, expires_at",
            f"'{uuid4().hex}', '{uuid4().hex}', 'hash-1', '{principal_id}', '2026-01-01 12:00:00', '2026-01-02 12:00:00'",
        ),
    }
    renamed = {
        "Group": "principal_id",
        "GroupMember": "principal_id",
        "AuthSession": "principal_id",
        "RevokedToken": "principal_id",
        "IamEvent": "actor_principal_id",
        "PasswordEvent": "actor_principal_id",
        "OneTimeLink": "created_by_principal_id",
        "VaultEvent": "actor_principal_id",
    }

    command.upgrade(alembic_config, REVOKED_TOKENS_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        for table, (columns, values) in rows.items():
            conn.execute(text(f'INSERT INTO "{table}" ({columns}) VALUES ({values})'))
    engine.dispose()

    command.upgrade(alembic_config, PRINCIPAL_COLUMNS_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        upgraded = {
            table: conn.execute(text(f'SELECT {column} FROM "{table}"')).scalar_one()
            for table, column in renamed.items()
        }
    engine.dispose()

    command.downgrade(alembic_config, REVOKED_TOKENS_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        downgraded = {
            table: conn.execute(text(f'SELECT {column.replace("principal", "user")} FROM "{table}"')).scalar_one()
            for table, column in renamed.items()
        }
    engine.dispose()

    assert upgraded == dict.fromkeys(renamed, principal_id)
    assert downgraded == dict.fromkeys(renamed, principal_id)


PAYLOAD_KEYS_REVISION = "76b9210560fd"
"""Revision renaming the user keys that hold an actor in stored event payloads."""


def test_payload_keys_migration_renames_only_principal_keys(alembic_config, temp_database):
    """Principal keys are renamed and come back on downgrade; a user-only payload keeps user_id."""
    database_url, _ = temp_database
    principal_id = uuid4().hex
    iam_events = {
        "UserAddedToGroupEvent": {"group_id": "g-1", "user_id": principal_id},
        "ServiceAccountCreatedEvent": {"user_id": principal_id, "service_account_id": "sa-1"},
        "UserCreatedEvent": {"user_id": principal_id, "username": "alice"},
    }
    password_event = {"password_id": "p-1", "by_user_id": principal_id, "issued_by_user_id": principal_id}

    command.upgrade(alembic_config, PRINCIPAL_COLUMNS_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        for event_type, data in iam_events.items():
            conn.execute(
                text(
                    'INSERT INTO "IamEvent" (event_id, event_type, occurred_on, event_data) '
                    "VALUES (:id, :type, '2026-01-01 12:00:00', :data)"
                ),
                {"id": uuid4().hex, "type": event_type, "data": json.dumps(data)},
            )
        conn.execute(
            text(
                'INSERT INTO "PasswordEvent" (event_id, event_type, occurred_on, password_id, actor_principal_id, event_data) '
                "VALUES (:id, 'OneTimeLinkRevokedEvent', '2026-01-01 12:00:00', :password_id, :actor, :data)"
            ),
            {"id": uuid4().hex, "password_id": uuid4().hex, "actor": principal_id, "data": json.dumps(password_event)},
        )
    engine.dispose()

    def payloads() -> tuple[dict, dict]:
        engine = create_engine(database_url)
        with engine.connect() as conn:
            iam = {
                t: json.loads(d) for t, d in conn.execute(text('SELECT event_type, event_data FROM "IamEvent"')).all()
            }
            password = json.loads(conn.execute(text('SELECT event_data FROM "PasswordEvent"')).scalar_one())
        engine.dispose()
        return iam, password

    command.upgrade(alembic_config, PAYLOAD_KEYS_REVISION)
    iam, password = payloads()
    assert iam["UserAddedToGroupEvent"] == {"group_id": "g-1", "user_id": principal_id}
    assert iam["ServiceAccountCreatedEvent"] == {"actor_principal_id": principal_id, "service_account_id": "sa-1"}
    assert iam["UserCreatedEvent"] == {"user_id": principal_id, "username": "alice"}
    assert password == {"password_id": "p-1", "by_principal_id": principal_id, "issued_by_principal_id": principal_id}

    command.downgrade(alembic_config, PRINCIPAL_COLUMNS_REVISION)
    iam, password = payloads()
    assert iam == iam_events
    assert password == password_event


TOKEN_LIFECYCLE_REVISION = "a237709960ce"
EXTENSION_TOKENS_REVISION = "e41b6f0c2d93"


def test_extension_tokens_migration_moves_only_usable_tokens_and_keeps_their_hash(alembic_config, temp_database):
    """A usable extension token becomes a read-only token credential of its user; the rest stay behind."""
    database_url, _ = temp_database
    user_id = uuid4()
    usable, revoked, expired, orphaned = uuid4(), uuid4(), uuid4(), uuid4()

    command.upgrade(alembic_config, TOKEN_LIFECYCLE_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO iam__principal (id, kind) VALUES (:id, 'user')"), {"id": user_id.hex})
        for token_id, owner, expires_at, revoked_at in (
            (usable, user_id, "2999-01-01 00:00:00", None),
            (revoked, user_id, "2999-01-01 00:00:00", "2026-01-01 00:00:00"),
            (expired, user_id, "2000-01-01 00:00:00", None),
            (orphaned, uuid4(), "2999-01-01 00:00:00", None),
        ):
            conn.execute(
                text(
                    'INSERT INTO "ExtensionToken" (id, user_id, token_hash, device_name, created_at, expires_at, '
                    "last_used_at, revoked_at) VALUES (:id, :user_id, :hash, 'Laptop', '2026-01-01 00:00:00', "
                    ":expires_at, NULL, :revoked_at)"
                ),
                {
                    "id": token_id.hex,
                    "user_id": owner.hex,
                    "hash": f"hash-{token_id.hex}",
                    "expires_at": expires_at,
                    "revoked_at": revoked_at,
                },
            )
    engine.dispose()

    command.upgrade(alembic_config, EXTENSION_TOKENS_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        moved = conn.execute(
            text(
                "SELECT c.id, c.principal_id, t.token_hash, t.read_only, t.label, t.last_used_at, t.max_idle_seconds "
                "FROM iam__credential c JOIN iam__credential__token t ON t.credential_id = c.id"
            )
        ).all()
        tables = conn.execute(text("SELECT name FROM sqlite_master WHERE type = 'table'")).scalars().all()
    engine.dispose()

    assert [tuple(row) for row in moved] == [
        (usable.hex, user_id.hex, f"hash-{usable.hex}", 1, "Laptop", "2026-01-01 00:00:00", 14 * 86400)
    ]
    assert "ExtensionToken" not in tables


def test_extension_tokens_downgrade_gives_back_read_only_tokens_only(alembic_config, temp_database):
    """Going back restores the extension tokens and leaves service-account tokens where they are."""
    database_url, _ = temp_database
    user_id, account_id = uuid4(), uuid4()
    extension_credential, account_credential = uuid4(), uuid4()

    command.upgrade(alembic_config, EXTENSION_TOKENS_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        for principal_id, kind in ((user_id, "user"), (account_id, "service_account")):
            conn.execute(
                text("INSERT INTO iam__principal (id, kind) VALUES (:id, :kind)"),
                {"id": principal_id.hex, "kind": kind},
            )
        for credential_id, principal_id, read_only, expires_at in (
            (extension_credential, user_id, True, "2999-01-01 00:00:00"),
            (account_credential, account_id, False, None),
        ):
            conn.execute(
                text("INSERT INTO iam__credential (id, kind, principal_id) VALUES (:id, 'token', :principal_id)"),
                {"id": credential_id.hex, "principal_id": principal_id.hex},
            )
            conn.execute(
                text(
                    "INSERT INTO iam__credential__token (credential_id, token_hash, read_only, label, expires_at, "
                    "last_used_at) VALUES (:id, :hash, :read_only, 'Laptop', :expires_at, '2026-01-01 00:00:00')"
                ),
                {
                    "id": credential_id.hex,
                    "hash": f"hash-{credential_id.hex}",
                    "read_only": read_only,
                    "expires_at": expires_at,
                },
            )
    engine.dispose()

    command.downgrade(alembic_config, TOKEN_LIFECYCLE_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        restored = conn.execute(text('SELECT id, user_id, token_hash, device_name FROM "ExtensionToken"')).all()
        remaining = conn.execute(text("SELECT id FROM iam__credential")).scalars().all()
    engine.dispose()

    assert [tuple(row) for row in restored] == [
        (extension_credential.hex, user_id.hex, f"hash-{extension_credential.hex}", "Laptop")
    ]
    assert remaining == [account_credential.hex]


UNIQUE_EMAIL_REVISION = "f2c8a61d4b07"


def _insert_users(database_url, emails):
    engine = create_engine(database_url)
    with engine.begin() as conn:
        for email in emails:
            user_id = uuid4().hex
            conn.execute(text("INSERT INTO iam__principal (id, kind) VALUES (:id, 'user')"), {"id": user_id})
            conn.execute(
                text(
                    "INSERT INTO iam__principal__user (principal_id, username, email, name, roles) "
                    "VALUES (:id, :username, :email, 'Someone', '[]')"
                ),
                {"id": user_id, "username": email.split("@")[0], "email": email},
            )
    engine.dispose()


def test_unique_email_migration_refuses_to_run_and_names_the_duplicates(alembic_config, temp_database):
    database_url, _ = temp_database
    command.upgrade(alembic_config, EXTENSION_TOKENS_REVISION)
    _insert_users(database_url, ["twice@example.com", "twice@example.com", "once@example.com"])

    with pytest.raises(RuntimeError, match=r"twice@example\.com \(2 users\)"):
        command.upgrade(alembic_config, UNIQUE_EMAIL_REVISION)


def test_unique_email_migration_then_refuses_a_second_user_with_the_same_email(alembic_config, temp_database):
    database_url, _ = temp_database
    command.upgrade(alembic_config, EXTENSION_TOKENS_REVISION)
    _insert_users(database_url, ["alice@example.com"])

    command.upgrade(alembic_config, UNIQUE_EMAIL_REVISION)

    with pytest.raises(IntegrityError):
        _insert_users(database_url, ["alice@example.com"])


ORPHANED_ACCOUNTS_REVISION = "9c4e1a7b3d52"
"""Revision revoking the service accounts whose group was deleted without them."""


def test_orphaned_accounts_migration_revokes_only_accounts_whose_group_is_gone(alembic_config, temp_database):
    """An account of a deleted group loses its token and is revoked; one of a live group is untouched."""
    database_url, _ = temp_database
    live_group_id, gone_group_id = uuid4(), uuid4()
    live_id, orphan_id = uuid4(), uuid4()

    command.upgrade(alembic_config, UNIQUE_EMAIL_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO "Group" (id, name, is_personal) VALUES (:id, 'CI-Prod', 0)"""),
            {"id": live_group_id.hex},
        )
        for principal_id, group_id in ((live_id, live_group_id), (orphan_id, gone_group_id)):
            credential_id = uuid4()
            conn.execute(
                text("INSERT INTO iam__principal (id, kind) VALUES (:id, 'service_account')"), {"id": principal_id.hex}
            )
            conn.execute(
                text(
                    "INSERT INTO iam__principal__service_account (principal_id, group_id, name, revoked_at) "
                    "VALUES (:id, :group_id, 'deploy', NULL)"
                ),
                {"id": principal_id.hex, "group_id": group_id.hex},
            )
            conn.execute(
                text("INSERT INTO iam__credential (id, kind, principal_id) VALUES (:id, 'token', :principal_id)"),
                {"id": credential_id.hex, "principal_id": principal_id.hex},
            )
            conn.execute(
                text("INSERT INTO iam__credential__token (credential_id, token_hash) VALUES (:id, :hash)"),
                {"id": credential_id.hex, "hash": f"hash-{principal_id.hex}"},
            )
    engine.dispose()

    command.upgrade(alembic_config, ORPHANED_ACCOUNTS_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        registered = conn.execute(text("SELECT principal_id FROM iam__credential")).scalars().all()
        hashes = conn.execute(text("SELECT token_hash FROM iam__credential__token")).scalars().all()
        revoked = dict(conn.execute(text("SELECT principal_id, revoked_at FROM iam__principal__service_account")).all())
    engine.dispose()

    assert registered == [live_id.hex]
    assert hashes == [f"hash-{live_id.hex}"]
    assert revoked[live_id.hex] is None
    assert revoked[orphan_id.hex] is not None, "the orphaned account must be revoked, its row kept"


EVENT_GROUP_REVISION = "d5a8c3f1e7b9"
"""Revision giving service account lifecycle events the group of their account."""


def test_event_group_migration_gives_lifecycle_events_their_group(alembic_config, temp_database):
    """Lifecycle events take their account's group id, in dashed form, and its name while the group exists.

    A listing, or an event whose account is unknown, is untouched. A downgrade keeps both keys.
    """
    database_url, _ = temp_database
    group_id, account_id = uuid4(), uuid4()
    deleted_group_id, account_of_deleted_group_id = uuid4(), uuid4()
    lifecycle = {
        "ServiceAccountCreatedEvent": {"actor_principal_id": "u-1", "service_account_id": str(account_id)},
        "ServiceAccountRevokedEvent": {"actor_principal_id": "u-1", "service_account_id": str(account_id)},
    }
    listed = {"actor_principal_id": "u-1", "group_id": "listed-group"}
    unknown_account = {"actor_principal_id": "u-1", "service_account_id": str(uuid4())}
    of_a_deleted_group = {"actor_principal_id": "u-1", "service_account_id": str(account_of_deleted_group_id)}

    command.upgrade(alembic_config, ORPHANED_ACCOUNTS_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(
            text("""INSERT INTO "Group" (id, name, is_personal) VALUES (:id, 'CI-Prod', 0)"""), {"id": group_id.hex}
        )
        for principal_id, principal_group_id in (
            (account_id, group_id),
            (account_of_deleted_group_id, deleted_group_id),
        ):
            conn.execute(
                text("INSERT INTO iam__principal (id, kind) VALUES (:id, 'service_account')"), {"id": principal_id.hex}
            )
            conn.execute(
                text(
                    "INSERT INTO iam__principal__service_account (principal_id, group_id, name) "
                    "VALUES (:id, :group_id, 'deploy')"
                ),
                {"id": principal_id.hex, "group_id": principal_group_id.hex},
            )
        for event_type, data in [
            *lifecycle.items(),
            ("ServiceAccountsListedEvent", listed),
            ("ServiceAccountTokenRotatedEvent", unknown_account),
        ]:
            conn.execute(
                text(
                    'INSERT INTO "IamEvent" (event_id, event_type, occurred_on, event_data) '
                    "VALUES (:id, :type, '2026-01-01 12:00:00', :data)"
                ),
                {"id": uuid4().hex, "type": event_type, "data": json.dumps(data)},
            )
        # Keyed apart from the others below: same event type, other account.
        conn.execute(
            text(
                'INSERT INTO "IamEvent" (event_id, event_type, occurred_on, event_data) '
                "VALUES (:id, 'ServiceAccountTokenRotatedEvent', '2026-01-01 13:00:00', :data)"
            ),
            {"id": uuid4().hex, "data": json.dumps(of_a_deleted_group)},
        )
    engine.dispose()

    def payloads() -> dict:
        engine = create_engine(database_url)
        with engine.connect() as conn:
            rows = conn.execute(text('SELECT event_type, event_data FROM "IamEvent" ORDER BY occurred_on')).all()
        engine.dispose()
        by_type = {}
        for event_type, data in rows:
            payload = json.loads(data)
            key = (
                "deleted-group" if payload.get("service_account_id") == str(account_of_deleted_group_id) else event_type
            )
            by_type[key] = payload
        return by_type

    command.upgrade(alembic_config, EVENT_GROUP_REVISION)
    upgraded = payloads()
    for event_type, data in lifecycle.items():
        assert upgraded[event_type] == data | {"group_id": str(group_id), "group_name": "CI-Prod"}
    assert upgraded["deleted-group"] == of_a_deleted_group | {"group_id": str(deleted_group_id)}, "no group, no name"
    assert upgraded["ServiceAccountsListedEvent"] == listed
    assert upgraded["ServiceAccountTokenRotatedEvent"] == unknown_account, "no account row, nothing to take"

    command.downgrade(alembic_config, ORPHANED_ACCOUNTS_REVISION)
    assert payloads() == upgraded, "the code before ignores the keys: removing them would lose the names"


LAST_USE_REVISION = "c0b216aa41a7"
"""Revision giving each service account the date one of its tokens was last used."""


def test_last_use_migration_takes_the_latest_use_among_the_accounts_tokens(alembic_config, temp_database):
    """An account whose tokens were never used, or that holds none since its revocation, stays empty.

    A downgrade drops the column.
    """
    database_url, _ = temp_database
    used_id, unused_id, revoked_id = uuid4(), uuid4(), uuid4()
    token_uses = {used_id: ["2026-01-01 12:00:00", "2026-01-02 08:00:00"], unused_id: [None], revoked_id: []}

    command.upgrade(alembic_config, EVENT_GROUP_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        for principal_id, uses in token_uses.items():
            conn.execute(
                text("INSERT INTO iam__principal (id, kind) VALUES (:id, 'service_account')"), {"id": principal_id.hex}
            )
            conn.execute(
                text(
                    "INSERT INTO iam__principal__service_account (principal_id, group_id, name) "
                    "VALUES (:id, :group_id, 'deploy')"
                ),
                {"id": principal_id.hex, "group_id": uuid4().hex},
            )
            for last_used_at in uses:
                credential_id = uuid4()
                conn.execute(
                    text("INSERT INTO iam__credential (id, kind, principal_id) VALUES (:id, 'token', :principal_id)"),
                    {"id": credential_id.hex, "principal_id": principal_id.hex},
                )
                conn.execute(
                    text(
                        "INSERT INTO iam__credential__token (credential_id, token_hash, last_used_at) "
                        "VALUES (:id, :hash, :last_used_at)"
                    ),
                    {"id": credential_id.hex, "hash": f"hash-{credential_id.hex}", "last_used_at": last_used_at},
                )
    engine.dispose()

    command.upgrade(alembic_config, LAST_USE_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        last_used = dict(
            conn.execute(text("SELECT principal_id, last_used_at FROM iam__principal__service_account")).all()
        )
    engine.dispose()

    assert last_used == {used_id.hex: "2026-01-02 08:00:00", unused_id.hex: None, revoked_id.hex: None}

    command.downgrade(alembic_config, EVENT_GROUP_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        columns = [row[1] for row in conn.execute(text("PRAGMA table_info(iam__principal__service_account)")).all()]
    engine.dispose()

    assert "last_used_at" not in columns


def test_given_a_failing_statement_the_migration_engine_keeps_its_bound_values_out_of_the_error(
    alembic_config, monkeypatch
):
    """A failing data migration must not carry the e-mails or hashes it moves into the startup logs."""
    built = []
    real_engine_from_config = sqlalchemy.engine_from_config

    def keep_the_engine(*args, **kwargs):
        engine = real_engine_from_config(*args, **kwargs)
        built.append(engine)
        return engine

    # env.py imports engine_from_config each time a command runs, so it picks this one up.
    monkeypatch.setattr(sqlalchemy, "engine_from_config", keep_the_engine)
    command.upgrade(alembic_config, "head")
    (engine,) = built

    token_hash = "f" * 64
    with engine.connect() as connection, pytest.raises(SQLAlchemyError) as raised:
        connection.execute(
            text("SELECT * FROM no_such_table WHERE token_hash = :token_hash"), {"token_hash": token_hash}
        )

    assert "hidden" in str(raised.value)
    assert token_hash not in str(raised.value)


NON_NULL_FOLDER_REVISION = "3f55d54fd53a"
"""Revision trimming folder names, moving passwords without one to the root, then forbidding a null folder."""


def _insert_password(conn, folder):
    password_id = uuid4().hex
    conn.execute(
        text("""INSERT INTO "Password" (id, name, encrypted_value, folder) VALUES (:id, 'Wiki', 'enc', :folder)"""),
        {"id": password_id, "folder": folder},
    )
    return password_id


def test_non_null_folder_migration_trims_folders_and_moves_empty_ones_to_the_root(alembic_config, temp_database):
    database_url, _ = temp_database
    command.upgrade(alembic_config, LAST_USE_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        null_id, empty_id, blank_id, work_id, padded_id, tab_blank_id, tab_padded_id = (
            _insert_password(conn, folder) for folder in (None, "", "   ", "Work", "  Work ", "\t \n", "\tWork\n")
        )
    engine.dispose()

    command.upgrade(alembic_config, NON_NULL_FOLDER_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        folders = dict(conn.execute(text('SELECT id, folder FROM "Password"')).all())
    with pytest.raises(IntegrityError), engine.begin() as conn:
        _insert_password(conn, None)
    engine.dispose()

    assert folders == {
        null_id: "default",
        empty_id: "default",
        blank_id: "default",
        work_id: "Work",
        padded_id: "Work",
        tab_blank_id: "default",
        tab_padded_id: "Work",
    }


NORMALIZED_EMAILS_REVISION = "954b72e6fbb0"
"""Revision storing every user email, and every password login, trimmed and in lower case."""


def _insert_user_with_password_login(database_url, email, login_email=None):
    user_id = uuid4().hex
    _insert_users_with_ids(database_url, [(user_id, email)])
    engine = create_engine(database_url)
    with engine.begin() as conn:
        credential_id = uuid4().hex
        conn.execute(
            text("INSERT INTO iam__credential (id, kind, principal_id) VALUES (:id, 'password', :principal_id)"),
            {"id": credential_id, "principal_id": user_id},
        )
        conn.execute(
            text(
                "INSERT INTO iam__credential__password (credential_id, email, password_hash) VALUES (:id, :email, :h)"
            ),
            {"id": credential_id, "email": login_email or email, "h": b"hash"},
        )
    engine.dispose()


def _insert_users_with_ids(database_url, users):
    engine = create_engine(database_url)
    with engine.begin() as conn:
        for user_id, email in users:
            conn.execute(text("INSERT INTO iam__principal (id, kind) VALUES (:id, 'user')"), {"id": user_id})
            conn.execute(
                text(
                    "INSERT INTO iam__principal__user (principal_id, username, email, name, roles) "
                    "VALUES (:id, :username, :email, 'Someone', '[]')"
                ),
                {"id": user_id, "username": user_id[:8], "email": email},
            )
    engine.dispose()


def _emails(database_url, table):
    engine = create_engine(database_url)
    with engine.connect() as conn:
        emails = sorted(conn.execute(text(f"SELECT email FROM {table}")).scalars())
    engine.dispose()
    return emails


def test_normalized_emails_migration_trims_and_lowers_every_user_email_and_login(alembic_config, temp_database):
    database_url, _ = temp_database
    command.upgrade(alembic_config, NON_NULL_FOLDER_REVISION)
    _insert_user_with_password_login(database_url, " Alice@Example.COM", login_email="Alice@Example.com ")
    _insert_user_with_password_login(database_url, "bob@example.com")

    command.upgrade(alembic_config, NORMALIZED_EMAILS_REVISION)

    assert _emails(database_url, "iam__principal__user") == ["alice@example.com", "bob@example.com"]
    assert _emails(database_url, "iam__credential__password") == ["alice@example.com", "bob@example.com"]


def test_normalized_emails_migration_refuses_case_variants_names_them_and_writes_nothing(alembic_config, temp_database):
    database_url, _ = temp_database
    command.upgrade(alembic_config, NON_NULL_FOLDER_REVISION)
    _insert_user_with_password_login(database_url, "Bob@example.com")
    _insert_user_with_password_login(database_url, "bob@example.com ")
    _insert_user_with_password_login(database_url, "Carol@example.com")

    with pytest.raises(RuntimeError, match=r"bob@example\.com \(2 users: Bob@example\.com, bob@example\.com \)"):
        command.upgrade(alembic_config, NORMALIZED_EMAILS_REVISION)

    assert _emails(database_url, "iam__principal__user") == ["Bob@example.com", "Carol@example.com", "bob@example.com "]


def test_normalized_emails_migration_refuses_a_login_that_would_match_another_users_profile(
    alembic_config, temp_database
):
    """Bob's address would show Bob in search but sign Alice in: the upgrade stops and writes nothing."""
    database_url, _ = temp_database
    command.upgrade(alembic_config, NON_NULL_FOLDER_REVISION)
    _insert_user_with_password_login(database_url, "alice@example.com", login_email="BOB@Example.com")
    _insert_users_with_ids(database_url, [(uuid4().hex, "bob@example.com")])

    with pytest.raises(
        RuntimeError,
        match=r"bob@example\.com \(a profile: bob@example\.com, another account's password login: BOB@Example\.com\)",
    ):
        command.upgrade(alembic_config, NORMALIZED_EMAILS_REVISION)

    assert _emails(database_url, "iam__credential__password") == ["BOB@Example.com"]


def test_normalized_emails_migration_accepts_a_users_own_login_and_profile_on_one_address(
    alembic_config, temp_database
):
    database_url, _ = temp_database
    command.upgrade(alembic_config, NON_NULL_FOLDER_REVISION)
    _insert_user_with_password_login(database_url, "carol@example.com", login_email="Carol@Example.com")

    command.upgrade(alembic_config, NORMALIZED_EMAILS_REVISION)

    assert _emails(database_url, "iam__credential__password") == ["carol@example.com"]


LINK_REVOCATION_REASON_REVISION = "31830d4a98c9"
"""Revision recording why a one-time link was revoked."""

IDLE_CLOCK_REVISION = "e448bca31aa3"
"""Revision starting every service account token's idle clock at the upgrade."""


def test_idle_clock_migration_dates_every_service_account_token_at_the_upgrade(alembic_config, temp_database):
    """Used long ago or never, a service account token restarts its clock. A user's token keeps its date."""
    database_url, _ = temp_database
    tokens = {
        "service_account": ["2025-01-01 12:00:00", None],
        "user": ["2026-11-30 08:00:00"],
    }

    command.upgrade(alembic_config, LINK_REVOCATION_REASON_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        for kind, uses in tokens.items():
            principal_id = uuid4().hex
            conn.execute(
                text("INSERT INTO iam__principal (id, kind) VALUES (:id, :kind)"), {"id": principal_id, "kind": kind}
            )
            for last_used_at in uses:
                credential_id = uuid4().hex
                conn.execute(
                    text("INSERT INTO iam__credential (id, kind, principal_id) VALUES (:id, 'token', :principal_id)"),
                    {"id": credential_id, "principal_id": principal_id},
                )
                conn.execute(
                    text(
                        "INSERT INTO iam__credential__token (credential_id, token_hash, last_used_at) "
                        "VALUES (:id, :hash, :last_used_at)"
                    ),
                    {"id": credential_id, "hash": f"hash-{credential_id}", "last_used_at": last_used_at},
                )
    engine.dispose()

    before = datetime.now(UTC).replace(tzinfo=None, microsecond=0)
    command.upgrade(alembic_config, IDLE_CLOCK_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:
        dates = conn.execute(
            text(
                "SELECT p.kind, t.last_used_at FROM iam__credential__token t "
                "JOIN iam__credential c ON c.id = t.credential_id JOIN iam__principal p ON p.id = c.principal_id"
            )
        ).all()
    engine.dispose()

    service_account_dates = [datetime.fromisoformat(d) for kind, d in dates if kind == "service_account"]
    assert len(service_account_dates) == 2
    assert all(before <= d <= datetime.now(UTC).replace(tzinfo=None) for d in service_account_dates)
    assert [d for kind, d in dates if kind == "user"] == ["2026-11-30 08:00:00"]


DELETED_GROUPS_PURGE_REVISION = "ce889535e0ed"
"""Revision removing the passwords whose owner group no longer exists."""


def test_deleted_groups_purge_removes_their_passwords_and_shares_and_keeps_the_rest(alembic_config, temp_database):
    database_url, _ = temp_database
    team, gone_group, other_gone_group = uuid4().hex, uuid4().hex, uuid4().hex
    orphan, kept, shared_with_gone = uuid4().hex, uuid4().hex, uuid4().hex

    command.upgrade(alembic_config, IDLE_CLOCK_REVISION)
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text("""INSERT INTO "Group" (id, name, is_personal) VALUES (:id, 'Team', 0)"""), {"id": team})
        for password_id, owner in ((orphan, gone_group), (kept, team), (shared_with_gone, team)):
            conn.execute(
                text(
                    """INSERT INTO "Password" (id, name, encrypted_value, folder) VALUES (:id, 'p', 'e', 'default')"""
                ),
                {"id": password_id},
            )
            conn.execute(
                text(
                    """INSERT INTO "Ownership" (id, group_id, resource_id, resource_type) VALUES (:id, :g, :p, 'Password')"""
                ),
                {"id": uuid4().hex, "g": owner, "p": password_id},
            )
        for group_id, password_id in ((team, orphan), (other_gone_group, shared_with_gone)):
            conn.execute(
                text(
                    """INSERT INTO "Permission" (id, group_id, resource_id, permission) VALUES (:id, :g, :p, 'READ')"""
                ),
                {"id": uuid4().hex, "g": group_id, "p": password_id},
            )
        conn.execute(
            text(
                """INSERT INTO "OneTimeLink" (id, password_id, token_hash, created_by_principal_id, created_at, expires_at)
                VALUES (:id, :p, 'hash', :creator, '2026-12-01 00:00:00', '2026-12-02 00:00:00')"""
            ),
            {"id": uuid4().hex, "p": orphan, "creator": uuid4().hex},
        )
        conn.execute(
            text(
                """INSERT INTO "PasswordEvent" (event_id, event_type, occurred_on, password_id, actor_principal_id, event_data)
                VALUES (:id, 'PasswordCreatedEvent', '2026-12-01 00:00:00', :p, :actor, '{}')"""
            ),
            {"id": uuid4().hex, "p": orphan, "actor": uuid4().hex},
        )
    engine.dispose()

    command.upgrade(alembic_config, DELETED_GROUPS_PURGE_REVISION)
    engine = create_engine(database_url)
    with engine.connect() as conn:

        def column(query: str) -> set[str]:
            return {row[0] for row in conn.execute(text(query))}

        passwords = column('SELECT id FROM "Password"')
        owners = column('SELECT group_id FROM "Ownership"')
        share_holders = column('SELECT group_id FROM "Permission"')
        links = column('SELECT password_id FROM "OneTimeLink"')
        history = column('SELECT password_id FROM "PasswordEvent"')
    engine.dispose()

    assert passwords == {kept, shared_with_gone}
    assert owners == {team}
    assert share_holders == set(), "the orphan's share and the one a gone group held are both removed"
    assert links == set()
    assert history == {orphan}


PAIRING_APPROVAL_ADDRESS_REVISION = "909b091c5c9a"


def test_pairing_approval_address_migration_adds_its_columns(alembic_config, temp_database):
    database_url, _ = temp_database
    command.upgrade(alembic_config, PAIRING_APPROVAL_ADDRESS_REVISION)

    engine = create_engine(database_url)
    columns = {column["name"]: column for column in sqlalchemy.inspect(engine).get_columns("ExtensionPairing")}
    engine.dispose()

    assert columns["approved_from_ip"]["nullable"] is True
    # Pairings in flight at the upgrade have no comparable address: approving them needs the confirmation.
    assert columns["created_from_comparable_ip"]["nullable"] is True
    # Pairings in flight at the upgrade were approved without the confirmation.
    assert columns["other_address_confirmed"]["nullable"] is False
    assert columns["other_address_confirmed"]["default"] is not None
