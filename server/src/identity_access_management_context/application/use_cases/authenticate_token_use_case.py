import logging
from datetime import datetime, timedelta

from identity_access_management_context.application.commands import AuthenticateTokenCommand
from identity_access_management_context.application.gateways import (
    AdminEventRepository,
    ServiceAccountEventRepository,
    ServiceAccountRepository,
    TokenCredentialRecordRepository,
)
from identity_access_management_context.application.responses import AuthenticateTokenResponse
from identity_access_management_context.application.services.authentication import TokenAuthenticator
from identity_access_management_context.domain.entities import ServiceAccount, TokenCredentialRecord, User
from identity_access_management_context.domain.events import TokenAuthenticationFailedEvent
from identity_access_management_context.domain.exceptions import (
    InvalidTokenCredentialError,
    TokenAuthenticationError,
)
from identity_access_management_context.domain.exceptions import (
    TokenAuthenticationFailureReason as Reason,
)
from identity_access_management_context.domain.value_objects import ServiceAccountTokenInactivity, TokenCredential
from shared_kernel.application.gateways import DomainEventPublisher, TimeGateway
from shared_kernel.application.tracing import TracedUseCase
from shared_kernel.domain.exceptions import OrphanedCredentialError, RejectedCredentialError, UnknownCredentialError

logger = logging.getLogger(__name__)


class AuthenticateTokenUseCase(TracedUseCase):
    """Resolves a presented token to the principal it proves, whatever its kind.

    Raises:
        TokenAuthenticationError: for a missing, malformed, unknown, expired or
            idle token (a service account's idles under one limit for them all,
            counted from its issuance when it was never dated),
            for a principal of another kind than required, or for an
            inactive service account. Only its reason differs, and errors are
            re-raised `from None` so the presented value never travels in a
            traceback.
    """

    def __init__(
        self,
        token_authenticator: TokenAuthenticator,
        token_credential_record_repository: TokenCredentialRecordRepository,
        service_account_repository: ServiceAccountRepository,
        service_account_event_repository: ServiceAccountEventRepository,
        event_publisher: DomainEventPublisher,
        admin_event_repository: AdminEventRepository,
        time_provider: TimeGateway,
        last_used_coarsening_seconds: int,
        service_account_token_inactivity_seconds: int,
    ):
        self._token_authenticator = token_authenticator
        self._token_credential_record_repository = token_credential_record_repository
        self._service_account_repository = service_account_repository
        self._service_account_event_repository = service_account_event_repository
        self._event_publisher = event_publisher
        self._admin_event_repository = admin_event_repository
        self._time_provider = time_provider
        self._last_used_coarsening = timedelta(seconds=last_used_coarsening_seconds)
        self._service_account_token_inactivity = ServiceAccountTokenInactivity.from_seconds(
            service_account_token_inactivity_seconds
        )

    def execute(self, command: AuthenticateTokenCommand) -> AuthenticateTokenResponse:
        try:
            return self._authenticate(command)
        except TokenAuthenticationError as error:
            self._record_failure(error, command.client_ip)
            raise

    def _record_failure(self, error: TokenAuthenticationError, client_ip: str | None) -> None:
        # A token has no lockout to fall back on: this trail is what shows someone
        # trying a leaked or guessed token.
        event = TokenAuthenticationFailedEvent(
            reason=error.reason,
            client_ip=client_ip or "unknown",
            occurred_on=self._time_provider.get_current_time(),
            principal_id=error.principal_id,
        )
        logger.warning("Token authentication failed reason='%s' client_ip=%s", error.reason.value, client_ip)
        # Best-effort: the request is refused either way, and a failing audit write
        # must not turn that 401 into a 500.
        try:
            self._event_publisher.publish(event)
            self._admin_event_repository.append_event(
                event_id=event.event_id,
                event_type=event.event_type,
                occurred_on=event.occurred_on,
                actor_principal_id=None,
                event_data=event.event_data,
            )
        except Exception as recording_error:  # noqa: BLE001
            logger.warning("Could not record a token authentication failure: %s", type(recording_error).__name__)

    def _authenticate(self, command: AuthenticateTokenCommand) -> AuthenticateTokenResponse:
        if command.token is None:
            raise TokenAuthenticationError(Reason.MISSING_TOKEN)
        try:
            token = TokenCredential(value=command.token)
        except InvalidTokenCredentialError:
            raise TokenAuthenticationError(Reason.MALFORMED_TOKEN) from None
        try:
            principal, credential_record = self._token_authenticator.authenticate_with_record(token)
        except RejectedCredentialError:
            raise TokenAuthenticationError(Reason.UNUSABLE_TOKEN) from None
        except (UnknownCredentialError, OrphanedCredentialError):
            raise TokenAuthenticationError(Reason.UNKNOWN_TOKEN) from None

        kind = "user" if isinstance(principal, User) else "service_account"
        if command.required_kind is not None and kind != command.required_kind:
            raise TokenAuthenticationError(Reason.PRINCIPAL_NOT_ALLOWED, principal.id)
        # Revoking deletes the account's tokens, this only guards a revocation that failed halfway.
        if isinstance(principal, ServiceAccount) and not principal.is_active:
            raise TokenAuthenticationError(Reason.INACTIVE_PRINCIPAL, principal.id)
        now = self._time_provider.get_current_time()
        if isinstance(principal, ServiceAccount) and self._is_idle(principal, credential_record, now):
            raise TokenAuthenticationError(Reason.IDLE_TOKEN, principal.id)

        # Best-effort: recording the use must never fail an authentication that succeeded.
        try:
            touched = self._token_credential_record_repository.touch_last_used(
                credential_record.token_hash, now, self._last_used_coarsening
            )
            if isinstance(principal, ServiceAccount) and (
                touched or self._is_first_use(principal, credential_record, token)
            ):
                self._service_account_repository.record_use(principal.id, now)
        except Exception as error:  # noqa: BLE001
            logger.warning(
                "Could not record the use of token credential %s: %s", credential_record.id, type(error).__name__
            )

        return AuthenticateTokenResponse(
            principal_id=principal.id,
            principal_kind=kind,
            roles=list(principal.roles) if isinstance(principal, User) else [],
            credential_id=credential_record.id,
            read_only=credential_record.read_only or kind != "user",
        )

    def _is_idle(self, account: ServiceAccount, credential_record: TokenCredentialRecord, now: datetime) -> bool:
        issued_at = None
        if credential_record.last_used_at is None and self._service_account_token_inactivity.max_idle is not None:
            # Only a version that did not date tokens leaves one undated: the account's history dates it.
            (facts,) = self._service_account_event_repository.get_lifecycle_facts([account.id])
            issued_at = facts.last_rotated_at or facts.created_at
        return self._service_account_token_inactivity.is_idle(credential_record.last_used_at, issued_at, now)

    def _is_first_use(
        self, account: ServiceAccount, credential_record: TokenCredentialRecord, token: TokenCredential
    ) -> bool:
        """Whether the account's use predates this token, issued too recently for its own date to move.

        Same coarsening as the token's otherwise: the account only writes when the token did.
        """
        issued_or_used_at = credential_record.last_used_at
        if issued_or_used_at is None or (
            account.last_used_at is not None and account.last_used_at >= issued_or_used_at
        ):
            return False
        # A rotation since the check must not mark the new token as used.
        return self._token_credential_record_repository.get_by_token_hash(token.hash) is not None
