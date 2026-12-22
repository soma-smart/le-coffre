from dataclasses import replace
from datetime import datetime

from password_management_context.application.commands import ListMyOneTimeLinksCommand
from password_management_context.application.gateways import OneTimeLinkRepository
from password_management_context.application.responses import (
    ListOneTimeLinkAuditResponse,
    OneTimeLinkAuditItemResponse,
)
from password_management_context.application.services import (
    OneTimeLinkAuditAssembler,
    PasswordReadAccessService,
    UnreadableOneTimeLinkSweeper,
)
from password_management_context.domain.entities import OneTimeLink
from password_management_context.domain.value_objects import OneTimeLinkRevocationReason
from shared_kernel.application.gateways import TimeGateway
from shared_kernel.application.tracing import TracedUseCase

from .list_one_time_links_for_admin_use_case import MAX_AUDITED_LINKS


class ListMyOneTimeLinksUseCase(TracedUseCase):
    """The links the calling user issued, wherever they point.

    No permission check beyond authentication: the filter is the caller's own id,
    so there is nothing here they did not create themselves. The issuer is not
    resolved, since there is only one and it is them.

    Names are current, though, so they are hidden on a password the caller can
    no longer read: what it was renamed to after they left is not theirs to see.
    """

    def __init__(
        self,
        one_time_link_repository: OneTimeLinkRepository,
        audit_assembler: OneTimeLinkAuditAssembler,
        time_gateway: TimeGateway,
        password_read_access_service: PasswordReadAccessService,
        one_time_link_sweeper: UnreadableOneTimeLinkSweeper,
    ):
        self.one_time_link_repository = one_time_link_repository
        self.audit_assembler = audit_assembler
        self.time_gateway = time_gateway
        self.password_read_access_service = password_read_access_service
        self.one_time_link_sweeper = one_time_link_sweeper

    def execute(self, command: ListMyOneTimeLinksCommand) -> ListOneTimeLinkAuditResponse:
        principal_id = command.requesting_principal_id
        now = self.time_gateway.get_current_time()
        live = self.one_time_link_repository.list_for_creator(principal_id, now, include_inactive=False, limit=None)
        links = self._page(command, now)

        # One access check serves both purposes: a lapsed share fires nothing, so
        # its live links are found dead here, and names are hidden on the same answer.
        live_password_ids = {link.password_id for link in live}
        readable = self.password_read_access_service.readable_among(
            principal_id, live_password_ids | {link.password_id for link in links}, now
        )
        if self.one_time_link_sweeper.revoke_unreadable(principal_id, live_password_ids, readable, now):
            links = self._page(command, now)

        total = self.one_time_link_repository.count_for_creator(principal_id, now, command.include_inactive)
        items = self.audit_assembler.assemble(links, with_issuers=False)
        return ListOneTimeLinkAuditResponse(
            links=[item if item.password_id in readable else self._out_of_reach(item) for item in items],
            total=total,
        )

    def _page(self, command: ListMyOneTimeLinksCommand, now: datetime) -> list[OneTimeLink]:
        return self.one_time_link_repository.list_for_creator(
            command.requesting_principal_id, now, command.include_inactive, limit=MAX_AUDITED_LINKS
        )

    @staticmethod
    def _out_of_reach(item: OneTimeLinkAuditItemResponse) -> OneTimeLinkAuditItemResponse:
        # Losing access is the caller's own story; any other reason tells what became of the password since.
        reason = item.revocation_reason
        own_reason = reason if reason == OneTimeLinkRevocationReason.CREATOR_LOST_ACCESS else None
        return replace(item, password_name=None, group_name=None, revocation_reason=own_reason)
