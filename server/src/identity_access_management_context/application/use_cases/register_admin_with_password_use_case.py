from uuid import UUID

from identity_access_management_context.application.commands import (
    RegisterAdminWithPasswordCommand,
)
from identity_access_management_context.application.gateways import (
    AdminEventRepository,
    GroupMemberRepository,
    GroupRepository,
    PasswordCredentialRecordRepository,
    PasswordHashingGateway,
    UserRepository,
)
from identity_access_management_context.application.services import (
    UserCreationService,
    UserManagementService,
)
from identity_access_management_context.domain.entities import PasswordCredentialRecord
from identity_access_management_context.domain.events import AdminRegisteredEvent
from identity_access_management_context.domain.exceptions import (
    AdminAlreadyExistsException,
)
from identity_access_management_context.domain.value_objects import EmailAddress, RawPassword
from shared_kernel.application.gateways import DomainEventPublisher
from shared_kernel.application.tracing import TracedUseCase


class RegisterAdminWithPasswordUseCase(TracedUseCase):
    def __init__(
        self,
        password_credential_record_repository: PasswordCredentialRecordRepository,
        password_hashing_gateway: PasswordHashingGateway,
        user_repository: UserRepository,
        group_repository: GroupRepository,
        group_member_repository: GroupMemberRepository,
        event_publisher: DomainEventPublisher,
        admin_event_repository: AdminEventRepository,
    ):
        self._password_credential_record_repository = password_credential_record_repository
        self._password_hashing_gateway = password_hashing_gateway
        self._user_repository = user_repository
        self._group_repository = group_repository
        self._group_member_repository = group_member_repository
        self._event_publisher = event_publisher
        self._admin_event_repository = admin_event_repository

    def execute(self, command: RegisterAdminWithPasswordCommand) -> UUID:
        # Enforce the account-password policy before any work: constructing the value
        # object raises a PasswordPolicyViolationError on a weak password.
        password = RawPassword(command.password)

        # All operations are synchronous DB/CPU work.
        def _run() -> UUID:
            user_management_service = UserManagementService(self._user_repository, self._password_hashing_gateway)

            if not user_management_service.can_create_admin():
                raise AdminAlreadyExistsException("An admin account already exists")
            email = EmailAddress(command.email).value

            # Hashed before anything is written: it is the step most likely to fail.
            password_hash = self._password_hashing_gateway.hash(password.value)

            user = user_management_service.create_admin(
                user_id=command.id,
                email=email,
                username=email.split("@")[0],
                name=command.display_name,
            )

            # Each step commits on its own. Once the admin exists, can_create_admin()
            # refuses every retry, so a failure past this point must undo it: an admin
            # without a password would lock the instance out for good.
            try:
                # Saved after the user: a credential refers to its principal.
                self._password_credential_record_repository.save(
                    PasswordCredentialRecord(principal_id=user.id, email=email, password_hash=password_hash)
                )

                UserCreationService.create_personal_group_and_set_ownership(
                    user_id=user.id,
                    username=user.username,
                    group_repository=self._group_repository,
                    group_member_repository=self._group_member_repository,
                )

                event = AdminRegisteredEvent(admin_id=user.id, email=email)
                # Recorded before it is published: nothing announces a setup that may still be undone.
                self._admin_event_repository.append_event(
                    event_id=event.event_id,
                    event_type=type(event).__name__,
                    occurred_on=event.occurred_on,
                    actor_principal_id=user.id,
                    event_data={"email": email},
                )
            except Exception:
                self._undo_admin(user.id)
                raise

            self._event_publisher.publish(event)

            return user.id

        return _run()

    def _undo_admin(self, user_id: UUID) -> None:
        """Remove whatever a failed setup created, so that it can simply be retried."""
        personal_group = self._group_repository.get_by_principal_id(user_id)
        if personal_group is not None:
            self._group_member_repository.delete_by_group_id(personal_group.id)
            self._group_repository.delete_group(personal_group.id)
        # Takes the user's credential records with it.
        self._user_repository.delete(user_id)
