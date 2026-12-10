import logging
from uuid import UUID

from password_management_context.application.commands import RevokeUnreadableOneTimeLinksForCreatorCommand
from password_management_context.application.gateways import OneTimeLinkRepository
from password_management_context.application.services import PasswordReadAccessService
from shared_kernel.application.gateways import TimeGateway
from shared_kernel.application.tracing import TracedUseCase

logger = logging.getLogger(__name__)


class RevokeUnreadableOneTimeLinksForCreatorUseCase(TracedUseCase):
    """Revoke the live links a user issued on passwords they can no longer read.

    Run when someone leaves a group. Consumption already refuses such links;
    revoking them also shows them as dead and frees their slot under the cap.
    """

    def __init__(
        self,
        one_time_link_repository: OneTimeLinkRepository,
        password_read_access_service: PasswordReadAccessService,
        time_gateway: TimeGateway,
    ):
        self.one_time_link_repository = one_time_link_repository
        self.password_read_access_service = password_read_access_service
        self.time_gateway = time_gateway

    def execute(self, command: RevokeUnreadableOneTimeLinksForCreatorCommand) -> int:
        now = self.time_gateway.get_current_time()
        live_count = self.one_time_link_repository.count_for_creator(command.creator_id, now, include_inactive=False)
        if not live_count:
            return 0
        links = self.one_time_link_repository.list_for_creator(
            command.creator_id, now, include_inactive=False, limit=live_count
        )

        readable: dict[UUID, bool] = {}
        revoked = 0
        for link in links:
            if link.password_id not in readable:
                readable[link.password_id] = self.password_read_access_service.can_read(
                    command.creator_id, link.password_id, now
                )
            if not readable[link.password_id] and self.one_time_link_repository.revoke(link.id, now):
                revoked += 1

        if revoked:
            logger.info(
                "One-time links revoked after their issuer lost access",
                extra={"creator_id": str(command.creator_id), "revoked_count": revoked},
            )
        return revoked
