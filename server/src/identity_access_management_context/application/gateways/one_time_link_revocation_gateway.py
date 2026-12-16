from typing import Protocol
from uuid import UUID


class OneTimeLinkRevocationGateway(Protocol):
    def revoke_all_for_user(self, user_id: UUID) -> int:
        """Revoke every still-redeemable one-time link issued by this user"""
        ...

    def revoke_unreadable_for_user(self, user_id: UUID) -> int:
        """Revoke this user's still-redeemable links on passwords they can no longer read"""
        ...
