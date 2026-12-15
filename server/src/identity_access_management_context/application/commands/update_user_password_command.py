from dataclasses import dataclass
from uuid import UUID


@dataclass
class UpdateUserPasswordCommand:
    user_id: UUID
    old_password: str
    new_password: str
    # Resolved by the route from the trusted proxy chain; keys the per-address lock.
    client_ip: str = "unknown"
