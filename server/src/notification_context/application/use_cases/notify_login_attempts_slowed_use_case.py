import logging

from notification_context.application.commands import NotifyLoginAttemptsSlowedCommand
from notification_context.application.gateways import UserContactGateway
from shared_kernel.application.gateways import EmailGateway
from shared_kernel.application.tracing import TracedUseCase
from shared_kernel.domain.exceptions import EmailDeliveryError

logger = logging.getLogger(__name__)


class NotifyLoginAttemptsSlowedUseCase(TracedUseCase):
    """Tell an account holder that failed sign-ins on their email are being slowed down.

    Sent once per episode, when attempts spread over several addresses cross
    the threshold: a typo streak from one place never gets that far. Only an
    address that signs in with a password is written to, so guessing at random
    emails does not turn the server into a mailer.

    Courtesy send: a lookup or delivery failure is logged and never surfaces on
    the sign-in attempt that triggered it.
    """

    def __init__(self, user_contact_gateway: UserContactGateway, email_gateway: EmailGateway, app_base_url: str):
        self._user_contact_gateway = user_contact_gateway
        self._email_gateway = email_gateway
        self._app_base_url = app_base_url

    def execute(self, command: NotifyLoginAttemptsSlowedCommand) -> None:
        try:
            contact = self._user_contact_gateway.get_login_slowdown_recipient(command.email)
        except Exception:  # noqa: BLE001 - courtesy send: a lookup failure must not surface on a sign-in attempt
            logger.error("Failed to look up the password login holder for a login slowdown", exc_info=True)
            return

        if contact is None:
            return

        subject = "Repeated failed sign-in attempts on your account"
        body = (
            f"Hello {contact.display_name},\n\n"
            "Many sign-in attempts with a wrong password were made on your Le Coffre account, "
            "from several addresses. Further attempts are now slowed down, except from addresses "
            "that recently signed in to your account.\n\n"
            "If this was not you, someone may be trying to guess your password. "
            "If it is weak or used elsewhere, change it from your profile:\n"
            f"{self._app_base_url}/profile"
        )

        try:
            self._email_gateway.send(to=contact.email, subject=subject, body=body)
        except EmailDeliveryError:
            logger.error("Failed to send the login-slowdown email to %s", contact.email, exc_info=True)
