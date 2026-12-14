from identity_access_management_context.domain.events import LoginAttemptsSlowedEvent
from notification_context.application.commands import NotifyLoginAttemptsSlowedCommand
from notification_context.application.use_cases import NotifyLoginAttemptsSlowedUseCase


class LoginAttemptsSlowedEventSubscriber:
    """Primary adapter subscribing to LoginAttemptsSlowedEvent to warn the account holder."""

    def __init__(self, notify_use_case: NotifyLoginAttemptsSlowedUseCase):
        self._notify_use_case = notify_use_case

    def handle(self, event: LoginAttemptsSlowedEvent) -> None:
        self._notify_use_case.execute(NotifyLoginAttemptsSlowedCommand(email=event.email))
