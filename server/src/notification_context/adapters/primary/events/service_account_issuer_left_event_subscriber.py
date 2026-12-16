import logging
from concurrent.futures import Executor

from identity_access_management_context.domain.events import ServiceAccountIssuerLeftGroupEvent
from notification_context.application.commands import NotifyServiceAccountIssuerLeftCommand
from notification_context.application.use_cases import NotifyServiceAccountIssuerLeftUseCase

logger = logging.getLogger(__name__)


class ServiceAccountIssuerLeftEventSubscriber:
    """Primary adapter subscribing to ServiceAccountIssuerLeftGroupEvent to email the remaining owners.

    The event is published from inside a group departure or a user deletion, one
    per group concerned. The emails go out on an executor so a slow mail relay
    does not hold up that request.
    """

    def __init__(self, notify_use_case: NotifyServiceAccountIssuerLeftUseCase, executor: Executor):
        self._notify_use_case = notify_use_case
        self._executor = executor

    def handle(self, event: ServiceAccountIssuerLeftGroupEvent) -> None:
        self._executor.submit(
            self._notify,
            NotifyServiceAccountIssuerLeftCommand(
                group_name=event.group_name,
                departed_user_name=event.departed_user_name,
                service_account_names=event.service_account_names,
                remaining_owner_ids=event.remaining_owner_ids,
            ),
        )

    def _notify(self, command: NotifyServiceAccountIssuerLeftCommand) -> None:
        # Runs on the executor, whose Future nobody reads: without this, a failure
        # would vanish without a trace.
        try:
            self._notify_use_case.execute(command)
        except Exception:  # noqa: BLE001 - a failure is logged, never raised into the executor
            logger.error("Failed to send the service account issuer notice", exc_info=True)
