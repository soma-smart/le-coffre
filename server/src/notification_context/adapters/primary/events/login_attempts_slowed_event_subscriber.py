import logging
from concurrent.futures import Executor

from identity_access_management_context.domain.events import LoginAttemptsSlowedEvent
from notification_context.application.commands import NotifyLoginAttemptsSlowedCommand
from notification_context.application.use_cases import NotifyLoginAttemptsSlowedUseCase

logger = logging.getLogger(__name__)


class LoginAttemptsSlowedEventSubscriber:
    """Primary adapter subscribing to LoginAttemptsSlowedEvent to warn the account holder.

    The event is published from inside a failed sign-in. Looking the holder up
    and sending the email there would make that response slower when the email
    belongs to an account, so the work is handed to an executor.
    """

    def __init__(self, notify_use_case: NotifyLoginAttemptsSlowedUseCase, executor: Executor):
        self._notify_use_case = notify_use_case
        self._executor = executor

    def handle(self, event: LoginAttemptsSlowedEvent) -> None:
        self._executor.submit(self._notify, NotifyLoginAttemptsSlowedCommand(email=event.email))

    def _notify(self, command: NotifyLoginAttemptsSlowedCommand) -> None:
        # Runs on the executor, whose Future nobody reads: without this, a failure
        # would vanish without a trace.
        try:
            self._notify_use_case.execute(command)
        except Exception:  # noqa: BLE001 - courtesy email: a failure is logged, never raised into the executor
            logger.error("Failed to send the login-slowdown notification", exc_info=True)
