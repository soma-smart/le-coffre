from identity_access_management_context.domain.events import ServiceAccountIssuerLeftGroupEvent
from notification_context.application.commands import NotifyServiceAccountIssuerLeftCommand
from notification_context.application.use_cases import NotifyServiceAccountIssuerLeftUseCase


class ServiceAccountIssuerLeftEventSubscriber:
    """Primary adapter subscribing to ServiceAccountIssuerLeftGroupEvent to email the remaining owners."""

    def __init__(self, notify_use_case: NotifyServiceAccountIssuerLeftUseCase):
        self._notify_use_case = notify_use_case

    def handle(self, event: ServiceAccountIssuerLeftGroupEvent) -> None:
        self._notify_use_case.execute(
            NotifyServiceAccountIssuerLeftCommand(
                group_name=event.group_name,
                departed_user_name=event.departed_user_name,
                service_account_names=event.service_account_names,
                remaining_owner_ids=event.remaining_owner_ids,
            )
        )
