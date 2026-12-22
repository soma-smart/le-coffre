from password_management_context.application.commands import RevokeUnreadableOneTimeLinksForCreatorCommand
from password_management_context.application.gateways import OneTimeLinkRepository
from password_management_context.application.services import UnreadableOneTimeLinkSweeper
from shared_kernel.application.gateways import TimeGateway
from shared_kernel.application.tracing import TracedUseCase


class RevokeUnreadableOneTimeLinksForCreatorUseCase(TracedUseCase):
    """Revoke the live links a user issued on passwords they can no longer read.

    Run when someone leaves a group. Consumption already refuses such links;
    revoking them also shows them as dead and frees their slot under the cap.
    """

    def __init__(
        self,
        one_time_link_repository: OneTimeLinkRepository,
        one_time_link_sweeper: UnreadableOneTimeLinkSweeper,
        time_gateway: TimeGateway,
    ):
        self.one_time_link_repository = one_time_link_repository
        self.one_time_link_sweeper = one_time_link_sweeper
        self.time_gateway = time_gateway

    def execute(self, command: RevokeUnreadableOneTimeLinksForCreatorCommand) -> int:
        now = self.time_gateway.get_current_time()
        # Every live link in one read: a count taken first could let a link issued
        # in between push an unreadable one out of a limited page.
        links = self.one_time_link_repository.list_for_creator(
            command.creator_id, now, include_inactive=False, limit=None
        )
        return self.one_time_link_sweeper.sweep(links, now)
