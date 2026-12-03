from sqlalchemy import engine_from_config, pool
from sqlmodel import SQLModel

from alembic import context
from config import get_database_url

# Import all models so they are registered with SQLModel.metadata
from identity_access_management_context.adapters.secondary.sql import (
    CredentialRecordTable,
    GroupMemberTable,
    GroupTable,
    PasswordCredentialRecordTable,
    PrincipalTable,
    ServiceAccountPrincipalTable,
    SsoConfigurationTable,
    SSOCredentialRecordTable,
    TokenCredentialRecordTable,
    UserPrincipalTable,
)
from identity_access_management_context.adapters.secondary.sql.model.iam_event import IamEventTable
from notification_context.adapters.secondary.sql import NotificationPreferenceTable
from password_management_context.adapters.secondary.sql import (
    OneTimeLinkTable,
    OwnershipTable,
    PasswordEventTable,
    PasswordTable,
    PermissionsTable,
)
from vault_management_context.adapters.secondary.sql import VaultTable
from vault_management_context.adapters.secondary.sql.models.vault_event import VaultEventTable

# Silence ruff unused-import warnings for model registration
_ = (
    PrincipalTable,
    UserPrincipalTable,
    GroupTable,
    GroupMemberTable,
    SsoConfigurationTable,
    CredentialRecordTable,
    PasswordCredentialRecordTable,
    SSOCredentialRecordTable,
    PermissionsTable,
    OwnershipTable,
    PasswordTable,
    PasswordEventTable,
    OneTimeLinkTable,
    VaultTable,
    NotificationPreferenceTable,
    VaultEventTable,
    IamEventTable,
    ServiceAccountPrincipalTable,
    TokenCredentialRecordTable,
)

# this is the Alembic Config object, which provides
# access to the values within the .ini file in use.
config = context.config

# Set sqlalchemy.url from environment if not set in config
if not config.get_main_option("sqlalchemy.url"):
    config.set_main_option("sqlalchemy.url", get_database_url())

# add your model's MetaData object here
# for 'autogenerate' support
# from myapp import mymodel
# target_metadata = mymodel.Base.metadata
target_metadata = SQLModel.metadata

# other values from the config, defined by the needs of env.py,
# can be acquired:
# my_important_option = config.get_main_option("my_important_option")
# ... etc.


def run_migrations_offline() -> None:
    """Run migrations in 'offline' mode.

    This configures the context with just a URL
    and not an Engine, though an Engine is acceptable
    here as well.  By skipping the Engine creation
    we don't even need a DBAPI to be available.

    Calls to context.execute() here emit the given string to the
    script output.

    """
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Run migrations in 'online' mode.

    In this scenario we need to create an Engine
    and associate a connection with the context.

    """
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
        # A failing data migration would otherwise carry the values it moves,
        # e-mails and password or token hashes, into the startup logs.
        hide_parameters=True,
    )

    with connectable.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata)

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
