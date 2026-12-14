import logging

from password_management_context.application.commands import RevokeUnreadableOneTimeLinksForCreatorCommand
from password_management_context.application.gateways import OneTimeLinkRepository
from password_management_context.application.services import PasswordReadAccessService
from password_management_context.domain.value_objects import OneTimeLinkRevocationReason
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

        readable = self.password_read_access_service.readable_among(
            command.creator_id, (link.password_id for link in links), now
        )
        unreadable = {link.password_id for link in links} - readable
        revoked = self.one_time_link_repository.revoke_active_for_creator_on_passwords(
            command.creator_id, unreadable, now, OneTimeLinkRevocationReason.CREATOR_LOST_ACCESS
        )

        if revoked:
            logger.info(
                "One-time links revoked after their issuer lost access",
                extra={"creator_id": str(command.creator_id), "revoked_count": revoked},
            )
        return revoked
