import logging

from notification_context.application.commands import NotifyServiceAccountIssuerLeftCommand
from notification_context.application.gateways import RecipientGateway
from shared_kernel.application.gateways import EmailGateway
from shared_kernel.application.tracing import TracedUseCase
from shared_kernel.domain.exceptions import EmailDeliveryError
from shared_kernel.domain.value_objects import OutgoingEmail

logger = logging.getLogger(__name__)


class NotifyServiceAccountIssuerLeftUseCase(TracedUseCase):
    """Tell a group's remaining owners which service account tokens to renew after a departure.

    Sent whatever the owners' preferences: the tokens keep working until someone acts.
    """

    def __init__(self, recipient_gateway: RecipientGateway, email_gateway: EmailGateway, app_base_url: str):
        self._recipient_gateway = recipient_gateway
        self._email_gateway = email_gateway
        self._app_base_url = app_base_url

    def execute(self, command: NotifyServiceAccountIssuerLeftCommand) -> None:
        recipients = self._recipient_gateway.get_recipients(list(command.remaining_owner_ids))
        if not recipients:
            logger.warning("No remaining owner of group %s to tell about a departure", command.group_name)
            return

        # A header may not span lines, and group names are free text.
        subject_group_name = " ".join(command.group_name.split())
        subject = f'Service account tokens to renew in "{subject_group_name}"'
        accounts = "\n".join(f"- {name}" for name in command.service_account_names)
        emails = [
            OutgoingEmail(
                to=recipient.email,
                subject=subject,
                body=(
                    f"Hello {recipient.display_name},\n\n"
                    f'{command.departed_user_name} is no longer a member of the group "{command.group_name}" '
                    f"and issued the current token of these service accounts:\n"
                    f"{accounts}\n\n"
                    "These tokens still work. Renew each one and update the tools that use it, "
                    "or revoke the account if it is no longer needed:\n"
                    f"{self._app_base_url}/groups"
                ),
            )
            for recipient in recipients
        ]

        try:
            failures = self._email_gateway.send_bulk(emails)
        except EmailDeliveryError as error:
            logger.error("Failed to send the service-account renewal email to any owner: %s", error)
            return

        for to, error in failures:
            logger.error("Failed to send the service-account renewal email to %s: %s", to, error)
