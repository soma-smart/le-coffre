from datetime import timedelta

from identity_access_management_context.application.commands import GetExtensionPairingCommand
from identity_access_management_context.application.gateways import ExtensionPairingRepository
from identity_access_management_context.application.responses import ExtensionPairingDetailsResponse
from identity_access_management_context.application.services import ExtensionPairingLookupService
from identity_access_management_context.domain.entities import other_address_token_lifetime
from identity_access_management_context.domain.exceptions import ExtensionPairingNotFoundError
from shared_kernel.application.gateways import TimeGateway
from shared_kernel.application.tracing import TracedUseCase


class GetExtensionPairingUseCase(TracedUseCase):
    """Back the approval page with server-vouched facts about a pairing.

    Requires a session, so a pairing cannot be inspected by whoever merely knows
    the code. What it returns is deliberately thin: enough for the user to
    decide, nothing that would help someone who guessed a code.
    """

    def __init__(
        self,
        extension_pairing_repository: ExtensionPairingRepository,
        time_provider: TimeGateway,
        token_lifetime_seconds: int,
    ):
        self.extension_pairing_repository = extension_pairing_repository
        self.time_provider = time_provider
        self.token_lifetime_seconds = token_lifetime_seconds

    def execute(self, command: GetExtensionPairingCommand) -> ExtensionPairingDetailsResponse:
        pairing = ExtensionPairingLookupService.get_or_raise(self.extension_pairing_repository, command.user_code)
        now = self.time_provider.get_current_time()

        if pairing.is_expired(now):
            raise ExtensionPairingNotFoundError()

        configured = timedelta(seconds=self.token_lifetime_seconds)
        return ExtensionPairingDetailsResponse(
            user_code=pairing.user_code.value,
            device_name=pairing.device_name,
            created_at=pairing.created_at,
            expires_at=pairing.expires_at,
            seconds_left=max(0, int((pairing.expires_at - now).total_seconds())),
            access_lifetime_seconds=int(pairing.token_lifetime(configured, command.viewer_ip).total_seconds()),
            other_address_access_lifetime_seconds=int(other_address_token_lifetime(configured).total_seconds()),
            created_from_ip=pairing.created_from_comparable_ip,
            from_viewer_address=pairing.comes_from(command.viewer_ip),
            is_resolved=pairing.is_resolved(),
        )
