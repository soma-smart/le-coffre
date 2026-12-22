from collections.abc import Sequence
from enum import StrEnum
from uuid import UUID

from shared_kernel.domain.exceptions import CredentialAuthenticationError, UnknownCredentialError


class IdentityAccessManagementDomainError(Exception):
    """Base exception for all identity and access management domain errors"""

    pass


# Authentication-related exceptions
class AuthenticationDomainError(IdentityAccessManagementDomainError):
    """Base exception for authentication errors"""

    pass


class InvalidCredentialsException(AuthenticationDomainError):
    pass


class InvalidSessionException(AuthenticationDomainError):
    pass


class InvalidTokenException(InvalidSessionException):
    pass


class SessionNotFoundException(InvalidSessionException):
    pass


class InsufficientRoleException(InvalidSessionException):
    pass


class InvalidSsoCodeException(AuthenticationDomainError):
    pass


class InvalidSsoSettingsException(AuthenticationDomainError):
    pass


class DisallowedSsoEndpointException(InvalidSsoSettingsException):
    """Raised when an SSO URL targets a disallowed scheme or a private/internal address."""

    def __init__(self, message: str = "The provided SSO URL is not allowed") -> None:
        super().__init__(message)


class InvalidRefreshTokenException(AuthenticationDomainError):
    pass


class PasswordPolicyViolationError(IdentityAccessManagementDomainError):
    """Base exception for account-password policy violations.

    Deliberately NOT an ``AuthenticationDomainError``: that family maps to 401 on
    some routes, whereas a rejected new password is a bad request (400).
    """

    pass


class PasswordTooShortError(PasswordPolicyViolationError):
    """Raised when an account password is shorter than the policy minimum."""

    def __init__(self, current_length: int, min_length: int):
        super().__init__(
            f"Password is too short: {current_length} characters. Minimum required: {min_length} characters"
        )
        self.current_length = current_length
        self.min_length = min_length


class CommonPasswordError(PasswordPolicyViolationError):
    """Raised when an account password is a well-known common password."""

    def __init__(self):
        super().__init__("This password is too common. Please choose a less predictable one.")


class AccountLockedException(AuthenticationDomainError):
    """Raised when a login is attempted against an account that is temporarily locked.

    Carries ``retry_after_seconds`` as a typed attribute so the route can emit
    the ``Retry-After`` header. Domain layer stays import-pure — the caller
    (use case) bridges from the application-layer ``LoginAttemptDecision`` value
    object, which owns the positivity invariant.
    """

    def __init__(self, retry_after_seconds: int):
        if retry_after_seconds < 1:
            raise ValueError(f"AccountLockedException.retry_after_seconds must be >= 1; got {retry_after_seconds}")
        super().__init__(f"Account temporarily locked. Retry after {retry_after_seconds}s.")
        self.retry_after_seconds = retry_after_seconds


# User-related exceptions
class UserNotFoundException(IdentityAccessManagementDomainError):
    """Raised when attempting to get a user that doesn't exist"""

    def __init__(self, uuid_or_email: str | UUID):
        super().__init__(f"The requested user with {uuid_or_email} was not found")


class SsoEmailNotVerifiedException(IdentityAccessManagementDomainError):
    """Raised when a first SSO login brings an email its provider did not verify"""

    def __init__(self, email: str):
        super().__init__(f"The SSO provider has not verified the email '{email}'")


class EmailAlreadyUsedException(IdentityAccessManagementDomainError):
    """Raised when an email is already the email of another user"""

    def __init__(self, email: str):
        super().__init__(f"The email '{email}' already belongs to another account")


class UserAlreadyExistsException(IdentityAccessManagementDomainError):
    """Raised when attempting to create a user that already exists"""

    def __init__(self, username: str):
        super().__init__(f"The user with username '{username}' already exists")


class SSOCredentialAlreadyExistsException(IdentityAccessManagementDomainError):
    pass


class UserUpdateNotAllowedException(IdentityAccessManagementDomainError):
    """Raised when a user attempts to update a user they are neither (themselves nor an admin)"""

    def __init__(self, requesting_user_id: UUID, target_user_id: UUID):
        super().__init__(f"User '{requesting_user_id}' is not allowed to update user '{target_user_id}'")


# Group-related exceptions
class GroupAlreadyExistsException(IdentityAccessManagementDomainError):
    """Raised when attempting to create a group with a name that already exists"""

    def __init__(self, group_name: str):
        super().__init__(f"The group with name '{group_name}' already exists")


class GroupNotFoundException(IdentityAccessManagementDomainError):
    """Raised when attempting to access a group that doesn't exist"""

    def __init__(self, group_id: UUID):
        super().__init__(f"The group with ID '{group_id}' was not found")


class UserNotOwnerOfGroupException(IdentityAccessManagementDomainError):
    """Raised when a user attempts an owner-only action on a group they don't own"""

    def __init__(self, user_id: UUID, group_id: UUID):
        super().__init__(f"User '{user_id}' is not an owner of group '{group_id}'")


class CannotModifyPersonalGroupException(IdentityAccessManagementDomainError):
    """Raised when attempting to add/remove members from a personal group"""

    def __init__(self, group_id: UUID):
        super().__init__(f"Cannot modify members of personal group '{group_id}'")


class UserNotMemberOfGroupException(IdentityAccessManagementDomainError):
    """Raised when attempting to remove a user who is not a member"""

    def __init__(self, user_id: UUID, group_id: UUID):
        super().__init__(f"User '{user_id}' is not a member of group '{group_id}'")


class CannotRemoveOwnerException(IdentityAccessManagementDomainError):
    """Raised when attempting to remove an owner from a group"""

    def __init__(self, user_id: UUID, group_id: UUID):
        super().__init__(f"Cannot remove owner '{user_id}' from group '{group_id}'")


class CannotRemoveLastOwnerException(IdentityAccessManagementDomainError):
    """Raised when the last owner of a group tries to leave it"""

    def __init__(self, user_id: UUID, group_id: UUID):
        super().__init__(f"Cannot remove '{user_id}': group '{group_id}' would be left without an owner")


class CannotDemoteLastOwnerException(IdentityAccessManagementDomainError):
    """Raised when demoting an owner would leave the group with no owners"""

    def __init__(self, user_id: UUID, group_id: UUID):
        super().__init__(f"Cannot demote '{user_id}': group '{group_id}' would be left without an owner")


class CannotDemoteOtherOwnerException(IdentityAccessManagementDomainError):
    """Raised when a non-admin owner attempts to demote an owner other than themselves"""

    def __init__(self, requesting_user_id: UUID, target_user_id: UUID, group_id: UUID):
        super().__init__(
            f"User '{requesting_user_id}' is not allowed to demote owner '{target_user_id}' "
            f"of group '{group_id}'; only admins can demote an owner other than themselves"
        )


class CannotDeletePersonalGroupException(IdentityAccessManagementDomainError):
    """Raised when attempting to delete a personal group"""

    def __init__(self, group_id: UUID):
        super().__init__(f"Cannot delete personal group '{group_id}'")


class CannotDeleteGroupStillUsedException(IdentityAccessManagementDomainError):
    """Raised when attempting to delete a group that is still in use"""

    def __init__(self, group_id: UUID):
        super().__init__(f"Cannot delete group '{group_id}' because it is still in use")


class CannotDeleteSoleOwnerOfUsedGroupsException(IdentityAccessManagementDomainError):
    """Raised when deleting a user would leave groups still in use without any owner"""

    def __init__(self, user_id: UUID, group_names: Sequence[str]):
        self.user_id = user_id
        self.group_names = tuple(group_names)
        names = ", ".join(f"'{name}'" for name in self.group_names)
        super().__init__(
            f"Cannot delete this user: they are the only owner of {names}. "
            "Hand each of these groups over to another user or delete it with its passwords."
        )


class GroupDecisionNotApplicableError(IdentityAccessManagementDomainError):
    """Raised when a user deletion carries a decision for a group it does not leave without owner"""

    def __init__(self, group_id: UUID):
        self.group_id = group_id
        super().__init__(
            f"Group {group_id} is not a group this deletion leaves without owner: only those take a decision."
        )


class GroupHandOverFailedError(IdentityAccessManagementDomainError):
    """Raised when the new owner left the group before their promotion could complete"""

    def __init__(self, group_id: UUID, user_id: UUID):
        self.group_id = group_id
        self.user_id = user_id
        super().__init__(f"User {user_id} could not become an owner of group {group_id}: they are no longer in it.")


class CannotHandOverToSelfError(IdentityAccessManagementDomainError):
    """Raised when an admin deleting a user hands one of their groups over to themself"""

    def __init__(self):
        super().__init__("A group cannot be handed over to the admin deleting its owner: choose another user.")


class CannotHandOverToDeletedUserError(IdentityAccessManagementDomainError):
    """Raised when a group is handed over to the very user being deleted"""

    def __init__(self):
        super().__init__("A group cannot be handed over to the user being deleted.")


class HandOverRecipientNotFoundError(IdentityAccessManagementDomainError):
    """Raised when the user a group is handed over to does not exist"""

    def __init__(self, user_id: UUID):
        self.user_id = user_id
        super().__init__(f"User {user_id} to hand the group over to was not found.")


# Admin-related exceptions
class AdminNotFoundException(IdentityAccessManagementDomainError):
    pass


class AdminAlreadyExistsException(IdentityAccessManagementDomainError):
    """Raised when attempting to create an admin that already exists"""

    pass


class UserAlreadyAdminException(IdentityAccessManagementDomainError):
    """Raised when attempting to promote a user who is already an admin"""

    def __init__(self, user_id: UUID):
        super().__init__(f"User '{user_id}' is already an admin")


class SsoConfigurationNotFoundError(IdentityAccessManagementDomainError):
    """Raised when SSO is not configured and an SSO operation is attempted"""

    def __init__(self):
        super().__init__("SSO is not configured")


class SsoEncryptionUnavailableError(IdentityAccessManagementDomainError):
    """Raised when the vault is locked and SSO encryption/decryption cannot be performed"""

    def __init__(self):
        super().__init__("Vault is locked: unlock the vault to perform this operation")


# Service-account-related exceptions
class ServiceAccountNotFoundException(IdentityAccessManagementDomainError):
    """Raised when no service account matches the requested id within its group"""

    def __init__(self, service_account_id: UUID):
        super().__init__(f"Service account '{service_account_id}' not found")


class ServiceAccountAlreadyExistsException(IdentityAccessManagementDomainError):
    """Raised when a group already has an active service account under that name"""

    def __init__(self, group_id: UUID, name: str):
        super().__init__(f"Group '{group_id}' already has an active service account named '{name}'")


class ServiceAccountAlreadyRevokedException(IdentityAccessManagementDomainError):
    """Raised when regenerating or revoking a service account that is already revoked"""

    def __init__(self, service_account_id: UUID):
        super().__init__(f"Service account '{service_account_id}' has already been revoked")


class ServiceAccountHasSeveralTokensException(IdentityAccessManagementDomainError):
    """Raised when rotating the token of a service account that holds more than one"""

    def __init__(self, service_account_id: UUID):
        super().__init__(f"Service account '{service_account_id}' holds several tokens, rotating them is not supported")


class TooManyActiveServiceAccountsError(IdentityAccessManagementDomainError):
    """Raised when a group already has the maximum of active service accounts"""

    def __init__(self, active_count: int, max_active: int):
        self.active_count = active_count
        self.max_active = max_active
        super().__init__(
            f"This group already has {active_count} active service accounts "
            f"(maximum {max_active}). Revoke one before creating another."
        )


class InvalidServiceAccountNameError(IdentityAccessManagementDomainError):
    """Raised when a service account name is blank or longer than the allowed maximum"""

    def __init__(self, reason: str):
        super().__init__(f"Invalid service account name: {reason}")


class InvalidTokenInactivityLimitError(IdentityAccessManagementDomainError):
    """Raised when an inactivity limit is negative"""

    def __init__(self, seconds: int):
        super().__init__(f"An inactivity limit cannot be negative, got {seconds} seconds")


class InvalidTokenCredentialError(IdentityAccessManagementDomainError, UnknownCredentialError):
    """Raised when a presented token is too short to have been generated by us.

    No record can hold such a value, so it fails like a token nobody holds.
    The message never echoes the token.
    """

    def __init__(self) -> None:
        super().__init__("The token is malformed")


# Browser-extension pairing and credentials
class ExtensionDomainError(IdentityAccessManagementDomainError):
    """Base exception for browser-extension pairing and credential errors"""

    pass


class ExtensionTokenNotFoundError(ExtensionDomainError):
    def __init__(self):
        super().__init__("Invalid extension token")


class ExtensionTokenExpiredError(ExtensionDomainError):
    def __init__(self):
        super().__init__("Invalid extension token")


class TooManyActiveExtensionTokensError(ExtensionDomainError):
    """Raised when a user already holds the maximum number of paired extensions.

    Each active token is an independent read grant that has to be revoked
    individually, so capping how many can exist at once bounds the exposure and
    makes an accidental (or phished) accumulation visible immediately.
    """

    def __init__(self, maximum: int):
        super().__init__(
            f"You already have {maximum} connected extensions. Revoke one from your profile before connecting another."
        )


class InvalidPkceVerifierError(ExtensionDomainError):
    def __init__(self):
        super().__init__("Invalid pairing verifier")


class UnsupportedPkceMethodError(ExtensionDomainError):
    def __init__(self, method: str):
        super().__init__(f"Unsupported code challenge method '{method}'; only S256 is accepted")


class InvalidPairingUserCodeError(ExtensionDomainError):
    def __init__(self):
        super().__init__("Invalid pairing code")


class ExtensionPairingNotFoundError(ExtensionDomainError):
    def __init__(self):
        super().__init__("This pairing request is invalid or has expired")


class ExtensionPairingExpiredError(ExtensionDomainError):
    def __init__(self):
        super().__init__("This pairing request is invalid or has expired")


class ExtensionPairingAlreadyResolvedError(ExtensionDomainError):
    """Raised when a pairing has already been approved, denied or redeemed."""

    def __init__(self):
        super().__init__("This pairing request is invalid or has expired")


class ExtensionPairingFromAnotherAddressError(ExtensionDomainError):
    """Raised when a pairing started from another address is approved without saying so."""

    def __init__(self):
        super().__init__(
            "This request comes from another address than yours. Confirm that you started it on another machine."
        )


class ExtensionPairingNotApprovedError(ExtensionDomainError):
    def __init__(self):
        super().__init__("This pairing request has not been approved yet")


class ExtensionPairingDeniedError(ExtensionDomainError):
    def __init__(self):
        super().__init__("This pairing request is invalid or has expired")


class ExtensionPairingApprovalWithdrawnError(ExtensionDomainError):
    """Raised when the approval no longer stands: the approver's account was
    deleted, or its sessions were cut (password change, refresh-token reuse)
    after the approval was given."""

    def __init__(self):
        super().__init__("This pairing request is invalid or has expired")


# Legacy aliases for backward compatibility during migration
UserNotFoundError = UserNotFoundException
UserAlreadyExistsError = UserAlreadyExistsException
AdminAlreadyExistsError = AdminAlreadyExistsException


class TokenAuthenticationFailureReason(StrEnum):
    """Why a presented token was refused, whichever kind of principal it was meant for.

    Revoking deletes the token records and rotating overwrites them, so a revoked
    or rotated token is indistinguishable from one never issued: all three are
    `UNKNOWN_TOKEN`.
    """

    MISSING_TOKEN = "missing_token"  # noqa: S105
    MALFORMED_TOKEN = "malformed_token"  # noqa: S105
    UNKNOWN_TOKEN = "unknown_token"  # noqa: S105
    UNUSABLE_TOKEN = "unusable_token"  # noqa: S105
    """Expired, or unused for longer than its own limit."""
    IDLE_TOKEN = "idle_token"  # noqa: S105
    """A service account's token unused for longer than the limit they all share."""
    PRINCIPAL_NOT_ALLOWED = "principal_not_allowed"
    INACTIVE_PRINCIPAL = "inactive_principal"


class TokenAuthenticationError(IdentityAccessManagementDomainError, CredentialAuthenticationError):
    """Raised when a presented token proves no principal this caller may act as.

    The reason is for the audit log only: the caller always gets the same answer,
    so probing cannot tell a malformed token from a revoked one. The message
    never echoes the token.
    """

    def __init__(self, reason: TokenAuthenticationFailureReason, principal_id: UUID | None = None) -> None:
        super().__init__("Invalid token")
        self.reason = reason
        self.principal_id = principal_id
        """The principal holding the token, when the token itself was valid."""
