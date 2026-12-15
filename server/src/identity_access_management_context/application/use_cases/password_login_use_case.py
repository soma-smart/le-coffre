import logging

from identity_access_management_context.application.commands import AdminLoginCommand
from identity_access_management_context.application.gateways import (
    AdminEventRepository,
    AuthSessionRepository,
    LoginLockoutGateway,
    TokenGateway,
)
from identity_access_management_context.application.responses import AdminLoginResponse
from identity_access_management_context.application.services.authentication.password_authenticator import (
    PasswordAuthenticator,
)
from identity_access_management_context.domain.entities import User
from identity_access_management_context.domain.events import (
    AdminLoginEvent,
    AdminLoginFailedEvent,
    LoginAttemptsSlowedEvent,
)
from identity_access_management_context.domain.exceptions import (
    AccountLockedException,
    AdminNotFoundException,
    InvalidCredentialsException,
)
from identity_access_management_context.domain.value_objects import EmailAddress, PasswordCredential
from shared_kernel.application.gateways import DomainEventPublisher, TimeGateway
from shared_kernel.application.tracing import TracedUseCase
from shared_kernel.domain.exceptions import (
    CredentialAuthenticationError,
    OrphanedCredentialError,
    RejectedCredentialError,
    UnknownCredentialError,
)

logger = logging.getLogger(__name__)

# The audit reason recorded for each way an email and password fail to prove a user.
FAILURE_REASONS: dict[type[CredentialAuthenticationError], str] = {
    UnknownCredentialError: "User not found",
    RejectedCredentialError: "Invalid credentials",
    OrphanedCredentialError: "Orphaned credentials",
}


class PasswordLoginUseCase(TracedUseCase):
    def __init__(
        self,
        password_authenticator: PasswordAuthenticator,
        auth_session_repository: AuthSessionRepository,
        token_gateway: TokenGateway,
        time_provider: TimeGateway,
        event_publisher: DomainEventPublisher,
        admin_event_repository: AdminEventRepository,
        login_lockout_gateway: LoginLockoutGateway,
    ):
        self._password_authenticator = password_authenticator
        self._auth_session_repository = auth_session_repository
        self._token_gateway = token_gateway
        self._time_provider = time_provider
        self._event_publisher = event_publisher
        self._admin_event_repository = admin_event_repository
        self._login_lockout_gateway = login_lockout_gateway

    def execute(self, command: AdminLoginCommand) -> AdminLoginResponse:
        email = EmailAddress(command.email).value
        now = self._time_provider.get_current_time()

        # Gate BEFORE touching the repository or bcrypt: a refused attempt's
        # latency must match any other 401 so the response time does not leak
        # account state. The attempt is counted here too, as a failure until
        # the password proves right: checking and counting in one step is what
        # keeps parallel requests from all passing before the first is recorded.
        decision = self._login_lockout_gateway.register_attempt([email], command.client_ip, now)
        if decision.retry_after_seconds is not None:
            reason = "Too many attempts" if decision.slowed_down else "Account locked"
            logger.warning("Login blocked for email=%s reason='%s'", email, reason)
            event = AdminLoginFailedEvent(email=email, reason=reason)
            self._event_publisher.publish(event)
            self._admin_event_repository.append_event(
                event_id=event.event_id,
                event_type=type(event).__name__,
                occurred_on=event.occurred_on,
                actor_principal_id=None,
                event_data={"email": email, "reason": reason},
            )
            raise AccountLockedException(retry_after_seconds=decision.retry_after_seconds)

        # DB reads and bcrypt verification are synchronous and blocking — run
        # them in a thread pool to avoid starving the event loop.
        def _lookup_and_verify() -> User:
            try:
                principal = self._password_authenticator.authenticate(
                    PasswordCredential(email=email, password=command.password)
                )
                if not isinstance(principal, User):
                    # Only users open a session: any other principal answers like an unknown email.
                    raise UnknownCredentialError()
                return principal
            except CredentialAuthenticationError as error:
                reason = FAILURE_REASONS.get(type(error), "Authentication failed")
                logger.warning("Login failed for email=%s reason='%s'", email, reason)
                event = AdminLoginFailedEvent(email=email, reason=reason)
                self._event_publisher.publish(event)
                self._admin_event_repository.append_event(
                    event_id=event.event_id,
                    event_type=type(event).__name__,
                    occurred_on=event.occurred_on,
                    actor_principal_id=None,
                    event_data={"email": email, "reason": reason},
                )
                if isinstance(error, RejectedCredentialError):
                    raise InvalidCredentialsException("Invalid credentials") from error
                # An orphaned credential answers exactly like an unknown email, so the
                # endpoint never confirms that the address once existed; the audit
                # reason stays distinct so an operator can still spot the leftover row.
                raise AdminNotFoundException("User not found") from error

        try:
            user = _lookup_and_verify()
        except (InvalidCredentialsException, AdminNotFoundException):
            self._try_record_failed_login(decision.attempt_id)
            raise
        except Exception:
            # Not a wrong password: the attempt still counts, but warns no one.
            self._try_record_unchecked_attempt(decision.attempt_id)
            raise

        self._try_record_successful_login(decision.attempt_id, email)

        token = self._token_gateway.generate_token(
            principal_id=user.id,
            email=email,
            roles=user.roles,
            claims={"display_name": user.name},
        )

        refresh_token = self._token_gateway.generate_refresh_token(
            principal_id=user.id,
            email=email,
            roles=user.roles,
        )
        if refresh_token.jti is not None:
            self._auth_session_repository.create_session(
                principal_id=user.id,
                refresh_token_jti=refresh_token.jti,
                created_at=now,
            )

        event = AdminLoginEvent(admin_id=user.id, email=email)
        self._event_publisher.publish(event)
        self._admin_event_repository.append_event(
            event_id=event.event_id,
            event_type=type(event).__name__,
            occurred_on=event.occurred_on,
            actor_principal_id=user.id,
            event_data={"email": email},
        )

        return AdminLoginResponse(
            jwt_token=token.value,
            refresh_token=refresh_token.value,
            admin_id=user.id,
            email=email,
        )

    def _try_record_failed_login(self, attempt_id: int | None) -> None:
        """Report the failure and announce a slowdown it confirms; never masks the error being raised."""
        if attempt_id is None:
            return
        try:
            confirmed = self._login_lockout_gateway.record_failed_login(attempt_id)
        except Exception:  # noqa: BLE001 - the login error must surface, not a counter outage
            logger.error("Lockout counter update failed on record_failed_login", exc_info=True)
            return
        for email in confirmed:
            self._event_publisher.publish(LoginAttemptsSlowedEvent(email=email))

    def _try_record_unchecked_attempt(self, attempt_id: int | None) -> None:
        """Settle an attempt whose password went unchecked; never masks the error being raised."""
        if attempt_id is None:
            return
        try:
            self._login_lockout_gateway.record_unchecked_attempt(attempt_id)
        except Exception:  # noqa: BLE001 - the login error must surface, not a counter outage
            logger.error("Lockout counter update failed on record_unchecked_attempt", exc_info=True)

    def _try_record_successful_login(self, attempt_id: int | None, email: str) -> None:
        """Clear the lockout counter; swallow outages so a counter blip doesn't gate token issuance."""
        if attempt_id is None:
            return
        try:
            self._login_lockout_gateway.record_successful_login(attempt_id)
        except Exception:  # noqa: BLE001 - availability over strict counter consistency here
            logger.error(
                "Lockout counter reset failed on record_successful_login for email=%s; "
                "proceeding with token issuance to avoid turning a counter-store outage "
                "into a full login outage.",
                email,
                exc_info=True,
            )
