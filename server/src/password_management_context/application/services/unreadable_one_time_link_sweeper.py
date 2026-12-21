"""Revokes the live links whose creator can no longer read the password"""

import logging
from collections import defaultdict
from collections.abc import Collection, Iterable
from datetime import datetime
from uuid import UUID

from password_management_context.application.gateways import OneTimeLinkRepository
from password_management_context.domain.entities import OneTimeLink
from password_management_context.domain.value_objects import OneTimeLinkRevocationReason

from .password_read_access_service import PasswordReadAccessService

logger = logging.getLogger(__name__)


class UnreadableOneTimeLinkSweeper:
    """Consumption already refuses a link whose creator lost read access. Revoking
    it as well shows it as dead, frees its slot under the cap, and keeps it dead
    if that access comes back.

    A share that lapses fires nothing, so callers sweep wherever they notice it.
    """

    def __init__(
        self,
        one_time_link_repository: OneTimeLinkRepository,
        password_read_access_service: PasswordReadAccessService,
    ):
        self.one_time_link_repository = one_time_link_repository
        self.password_read_access_service = password_read_access_service

    def sweep(self, links: Iterable[OneTimeLink], now: datetime) -> int:
        password_ids_by_creator: dict[UUID, set[UUID]] = defaultdict(set)
        for link in links:
            password_ids_by_creator[link.created_by_principal_id].add(link.password_id)

        if not password_ids_by_creator:
            return 0
        readable = self.password_read_access_service.readable_by_principal(password_ids_by_creator, now)
        return sum(
            self.revoke_unreadable(creator_id, password_ids, readable[creator_id], now)
            for creator_id, password_ids in password_ids_by_creator.items()
        )

    def sweep_password(self, password_id: UUID, now: datetime) -> int:
        return self.sweep(self.one_time_link_repository.list_active_for_password(password_id, now, limit=None), now)

    def revoke_unreadable(
        self, creator_id: UUID, password_ids: Collection[UUID], readable: Collection[UUID], now: datetime
    ) -> int:
        """For a caller that already knows which of these passwords the creator can read."""
        unreadable = set(password_ids) - set(readable)
        if not unreadable:
            return 0
        revoked = self.one_time_link_repository.revoke_active_for_creator_on_passwords(
            creator_id, unreadable, now, OneTimeLinkRevocationReason.CREATOR_LOST_ACCESS
        )
        if revoked:
            logger.info(
                "One-time links revoked after their issuer lost access",
                extra={"creator_id": str(creator_id), "revoked_count": revoked},
            )
        return revoked
