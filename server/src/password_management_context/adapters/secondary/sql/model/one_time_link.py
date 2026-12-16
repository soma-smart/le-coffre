from datetime import datetime
from uuid import UUID, uuid4

from sqlmodel import DateTime, Field, SQLModel


class OneTimeLinkTable(SQLModel, table=True):
    """SQLModel table for single-use password links.

    Rows survive consumption and revocation so the read stays auditable; only
    the SHA-256 of the token is kept, never the token itself.
    """

    __tablename__: str = "OneTimeLink"

    id: UUID = Field(default_factory=uuid4, nullable=False, primary_key=True, index=True)
    password_id: UUID = Field(nullable=False, index=True)
    token_hash: str = Field(nullable=False, unique=True, index=True, description="SHA-256 hex of the link token")
    created_by_principal_id: UUID = Field(nullable=False, index=True)
    created_at: datetime = Field(sa_type=DateTime, nullable=False)
    expires_at: datetime = Field(sa_type=DateTime, nullable=False, index=True)
    read_at: datetime | None = Field(sa_type=DateTime, default=None, description="When the link was consumed")
    revoked_at: datetime | None = Field(sa_type=DateTime, default=None, description="When the owner revoked the link")
    revocation_reason: str | None = Field(
        default=None, max_length=32, description="Set when the system revoked the link on its own, else NULL"
    )
