import logging
import threading
from concurrent.futures import Executor

from identity_access_management_context.domain.events import LoginAttemptsSlowedEvent
from notification_context.application.commands import NotifyLoginAttemptsSlowedCommand
from notification_context.application.use_cases import NotifyLoginAttemptsSlowedUseCase

logger = logging.getLogger(__name__)

# Each warning is one SMTP send, which a slow relay can hold for its whole timeout.
DEFAULT_MAX_PENDING_NOTIFICATIONS = 50


class LoginAttemptsSlowedEventSubscriber:
    """Primary adapter subscribing to LoginAttemptsSlowedEvent to warn the account holder.

    The event is published from inside a failed sign-in. Looking the holder up
    and sending the email there would make that response slower when the email
    belongs to an account, so the work is handed to an executor. Guesses spread
    over many accounts raise one event per account: past ``max_pending`` warnings
    waiting to go out, further ones are dropped and logged rather than queued
    without end.
    """

    def __init__(
        self,
        notify_use_case: NotifyLoginAttemptsSlowedUseCase,
        executor: Executor,
        max_pending: int = DEFAULT_MAX_PENDING_NOTIFICATIONS,
    ):
        self._notify_use_case = notify_use_case
        self._executor = executor
        self._pending_slots = threading.BoundedSemaphore(max_pending)

    def handle(self, event: LoginAttemptsSlowedEvent) -> None:
        if not self._pending_slots.acquire(blocking=False):
            logger.warning("Too many login-slowdown notifications waiting to be sent; dropping one")
            return
        try:
            self._executor.submit(self._notify, NotifyLoginAttemptsSlowedCommand(email=event.email))
        except Exception:
            self._pending_slots.release()
            raise

    def _notify(self, command: NotifyLoginAttemptsSlowedCommand) -> None:
        # Runs on the executor, whose Future nobody reads: without this, a failure
        # would vanish without a trace.
        try:
            self._notify_use_case.execute(command)
        except Exception:  # noqa: BLE001 - courtesy email: a failure is logged, never raised into the executor
            logger.error("Failed to send the login-slowdown notification", exc_info=True)
        finally:
            self._pending_slots.release()
