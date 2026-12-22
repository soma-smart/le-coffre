from fastapi import Depends
from sqlmodel import Session
from starlette.requests import Request

from config import (
    get_extension_pairing_lifetime_seconds,
    get_extension_pairing_poll_interval_seconds,
    get_extension_token_inactivity_seconds,
    get_extension_token_lifetime_seconds,
    get_max_active_service_accounts_per_group,
    get_service_account_token_inactivity_seconds,
    get_session_max_lifetime_seconds,
)
from identity_access_management_context.adapters.primary.private_api import (
    UserInfoApi,
)
from identity_access_management_context.adapters.secondary.group_access_gateway_adapter import (
    GroupAccessGatewayAdapter,
)
from identity_access_management_context.adapters.secondary.private_api import (
    PrivateApiGroupPasswordCountGateway,
    PrivateApiGroupPasswordsPurgeGateway,
    PrivateApiGroupUsageGateway,
    PrivateApiOneTimeLinkRevocationGateway,
)
from identity_access_management_context.adapters.secondary.sql import (
    SqlAuthSessionRepository,
    SqlExtensionPairingRepository,
    SqlGroupMemberRepository,
    SqlGroupRepository,
    SqlIamEventRepository,
    SqlPasswordCredentialRecordRepository,
    SQLPrincipalRepository,
    SqlRevokedTokenRepository,
    SqlServiceAccountEventRepository,
    SqlServiceAccountRepository,
    SqlSsoConfigurationRepository,
    SqlSSOCredentialRecordRepository,
    SqlTokenCredentialRecordRepository,
    SqlUserRepository,
)
from identity_access_management_context.application.gateways import (
    AdminEventRepository,
    AuthSessionRepository,
    ExtensionPairingRepository,
    GroupEventRepository,
    GroupMemberRepository,
    GroupPasswordCountGateway,
    GroupPasswordsPurgeGateway,
    GroupRepository,
    GroupUsageGateway,
    LoginLockoutGateway,
    OneTimeLinkRevocationGateway,
    PasswordCredentialRecordRepository,
    PasswordHashingGateway,
    RevokedTokenRepository,
    ServiceAccountEventRepository,
    ServiceAccountRepository,
    SsoConfigurationRepository,
    SSOCredentialRecordRepository,
    SsoEncryptionGateway,
    SsoEventRepository,
    SsoGateway,
    TokenCredentialRecordRepository,
    TokenGateway,
    UserEventRepository,
    UserRepository,
)
from identity_access_management_context.application.services import (
    ServiceAccountDepartureNoticeService,
    ServiceAccountPermissionService,
    ServiceAccountRevocationService,
)
from identity_access_management_context.application.services.authentication import (
    PasswordAuthenticator,
    SSOAuthenticator,
)
from identity_access_management_context.application.use_cases import (
    AddOwnerToGroupUseCase,
    AddUserToGroupUseCase,
    ApproveExtensionPairingUseCase,
    ConfigureSsoProviderUseCase,
    CreateGroupUseCase,
    CreateServiceAccountUseCase,
    CreateUserUseCase,
    DeleteGroupUseCase,
    DeleteUserUseCase,
    DemoteOwnerToMemberUseCase,
    DenyExtensionPairingUseCase,
    ExchangeExtensionPairingUseCase,
    GetExtensionPairingUseCase,
    GetGroupUseCase,
    GetPrincipalUseCase,
    GetServiceAccountMeUseCase,
    GetSsoAuthorizeUrlUseCase,
    GetStatisticForAdminUseCase,
    GetUserDeletionPreviewUseCase,
    GetUserMeUseCase,
    GetUserUseCase,
    IsSsoConfigSetUseCase,
    ListExtensionTokensUseCase,
    ListGroupEventsUseCase,
    ListGroupsUseCase,
    ListServiceAccountsUseCase,
    ListUserUseCase,
    LogoutUseCase,
    PasswordLoginUseCase,
    PromoteAdminUseCase,
    RefreshAccessTokenUseCase,
    RegisterAdminWithPasswordUseCase,
    RemoveUserFromGroupUseCase,
    RevokeAllExtensionTokensForUserUseCase,
    RevokeAllExtensionTokensUseCase,
    RevokeExtensionTokenUseCase,
    RevokeServiceAccountUseCase,
    RotateServiceAccountTokenUseCase,
    SearchUsersUseCase,
    SsoLoginUseCase,
    StartExtensionPairingUseCase,
    UpdateGroupUseCase,
    UpdateUserPasswordUseCase,
    UpdateUserUseCase,
)
from password_management_context.adapters.primary.private_api import (
    GroupPasswordCountApi,
    GroupPasswordsPurgeApi,
    GroupUsageApi,
    OneTimeLinkRevocationApi,
)
from password_management_context.adapters.secondary import (
    SqlOneTimeLinkRepository,
    SqlPasswordEventRepository,
    SqlPasswordPermissionsRepository,
    SqlPasswordRepository,
)
from password_management_context.application.services import PasswordReadAccessService, UnreadableOneTimeLinkSweeper
from password_management_context.application.use_cases import (
    CountGroupPasswordsUseCase,
    IsGroupUsedUseCase,
    PurgeGroupPasswordsUseCase,
    RevokeUnreadableOneTimeLinksForCreatorUseCase,
)
from security.client_ip import resolve_client_ip, resolve_distinct_client_ip
from shared_kernel.adapters.primary.dependencies import get_session
from shared_kernel.adapters.secondary.utc_time_gateway import UtcTimeGateway
from shared_kernel.application.gateways import DomainEventPublisher, PrincipalRepository, TimeGateway


def get_event_publisher(request: Request) -> DomainEventPublisher:
    return request.app.state.domain_event_publisher


def get_user_event_repository(
    session: Session = Depends(get_session),
) -> UserEventRepository:
    return SqlIamEventRepository(session)


def get_group_event_repository(
    session: Session = Depends(get_session),
) -> GroupEventRepository:
    return SqlIamEventRepository(session)


def get_service_account_repository(
    session: Session = Depends(get_session),
) -> ServiceAccountRepository:
    return SqlServiceAccountRepository(session)


def get_token_credential_record_repository(
    session: Session = Depends(get_session),
) -> TokenCredentialRecordRepository:
    return SqlTokenCredentialRecordRepository(session)


def get_service_account_event_repository(
    session: Session = Depends(get_session),
) -> ServiceAccountEventRepository:
    return SqlServiceAccountEventRepository(session)


def get_sso_event_repository(
    session: Session = Depends(get_session),
) -> SsoEventRepository:
    return SqlIamEventRepository(session)


def get_admin_event_repository(
    session: Session = Depends(get_session),
) -> AdminEventRepository:
    return SqlIamEventRepository(session)


# Hoisted above the use-case providers: Depends(...) in a def line is evaluated
# at import time, so these must exist before any provider that references them
# (get_delete_user_usecase does, well before the extension block).
def get_extension_pairing_repository(
    session: Session = Depends(get_session),
) -> ExtensionPairingRepository:
    return SqlExtensionPairingRepository(session)


def get_group_repository(session: Session = Depends(get_session)) -> GroupRepository:
    return SqlGroupRepository(session)


def get_group_member_repository(
    session: Session = Depends(get_session),
) -> GroupMemberRepository:
    return SqlGroupMemberRepository(session)


def get_service_account_permission_service(
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
) -> ServiceAccountPermissionService:
    return ServiceAccountPermissionService(group_repository, group_member_repository)


def get_group_usage_gateway(
    session: Session = Depends(get_session),
) -> GroupUsageGateway:
    # Create the password permissions repository with session
    password_permissions_repository = SqlPasswordPermissionsRepository(session)
    # Create the use case
    is_group_used_use_case = IsGroupUsedUseCase(password_permissions_repository)
    # Create the API
    group_usage_api = GroupUsageApi(is_group_used_use_case)
    # Create and return the gateway
    return PrivateApiGroupUsageGateway(group_usage_api)


def get_one_time_link_revocation_gateway(
    session: Session = Depends(get_session),
) -> OneTimeLinkRevocationGateway:
    one_time_link_repository = SqlOneTimeLinkRepository(session)
    time_gateway = UtcTimeGateway()
    read_access_service = PasswordReadAccessService(
        SqlPasswordPermissionsRepository(session),
        GroupAccessGatewayAdapter(
            SqlGroupRepository(session), SqlGroupMemberRepository(session), SqlServiceAccountRepository(session)
        ),
    )
    revoke_unreadable_use_case = RevokeUnreadableOneTimeLinksForCreatorUseCase(
        one_time_link_repository,
        UnreadableOneTimeLinkSweeper(one_time_link_repository, read_access_service),
        time_gateway,
    )
    revocation_api = OneTimeLinkRevocationApi(one_time_link_repository, time_gateway, revoke_unreadable_use_case)
    return PrivateApiOneTimeLinkRevocationGateway(revocation_api)


def get_group_passwords_purge_gateway(
    session: Session = Depends(get_session),
) -> GroupPasswordsPurgeGateway:
    purge_use_case = PurgeGroupPasswordsUseCase(
        SqlPasswordRepository(session),
        SqlPasswordPermissionsRepository(session),
        SqlOneTimeLinkRepository(session),
        SqlPasswordEventRepository(session),
    )
    return PrivateApiGroupPasswordsPurgeGateway(GroupPasswordsPurgeApi(purge_use_case))


def get_group_password_count_gateway(session: Session = Depends(get_session)) -> GroupPasswordCountGateway:
    count_use_case = CountGroupPasswordsUseCase(SqlPasswordPermissionsRepository(session))
    return PrivateApiGroupPasswordCountGateway(GroupPasswordCountApi(count_use_case))


def get_user_repository(session: Session = Depends(get_session)) -> UserRepository:
    return SqlUserRepository(session)


def get_principal_repository(
    session: Session = Depends(get_session),
    user_repository: UserRepository = Depends(get_user_repository),
    service_account_repository: ServiceAccountRepository = Depends(get_service_account_repository),
) -> PrincipalRepository:
    return SQLPrincipalRepository(session, user_repository, service_account_repository)


def get_password_credential_record_repository(
    session: Session = Depends(get_session),
) -> PasswordCredentialRecordRepository:
    return SqlPasswordCredentialRecordRepository(session)


def get_revoked_token_repository(
    session: Session = Depends(get_session),
) -> RevokedTokenRepository:
    return SqlRevokedTokenRepository(session)


def get_auth_session_repository(
    session: Session = Depends(get_session),
) -> AuthSessionRepository:
    return SqlAuthSessionRepository(session)


def get_sso_credential_record_repository(
    session: Session = Depends(get_session),
) -> SSOCredentialRecordRepository:
    return SqlSSOCredentialRecordRepository(session)


def get_sso_configuration_repository(
    session: Session = Depends(get_session),
) -> SsoConfigurationRepository:
    return SqlSsoConfigurationRepository(session)


def get_password_hashing_gateway(request: Request) -> PasswordHashingGateway:
    return request.app.state.password_hashing_gateway


def get_token_gateway(request: Request) -> TokenGateway:
    return request.app.state.token_gateway


def get_sso_gateway(request: Request) -> SsoGateway:
    return request.app.state.sso_gateway


def get_time_provider(request: Request) -> TimeGateway:
    return request.app.state.time_provider


def get_sso_encryption_gateway(request: Request) -> SsoEncryptionGateway:
    return request.app.state.sso_encryption_gateway


def get_service_account_revocation_service(
    service_account_repository: ServiceAccountRepository = Depends(get_service_account_repository),
    service_account_event_repository: ServiceAccountEventRepository = Depends(get_service_account_event_repository),
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    time_provider: TimeGateway = Depends(get_time_provider),
) -> ServiceAccountRevocationService:
    return ServiceAccountRevocationService(
        service_account_repository,
        service_account_event_repository,
        token_credential_record_repository,
        event_publisher,
        time_provider,
    )


# User Management Use Cases
def get_get_user_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
):
    return GetUserUseCase(user_repository)


def get_service_account_departure_notice_service(
    service_account_repository: ServiceAccountRepository = Depends(get_service_account_repository),
    service_account_event_repository: ServiceAccountEventRepository = Depends(get_service_account_event_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
) -> ServiceAccountDepartureNoticeService:
    return ServiceAccountDepartureNoticeService(
        service_account_repository,
        service_account_event_repository,
        group_member_repository,
        event_publisher,
    )


def get_delete_user_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    user_event_repository: UserEventRepository = Depends(get_user_event_repository),
    one_time_link_revocation_gateway: OneTimeLinkRevocationGateway = Depends(get_one_time_link_revocation_gateway),
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    admin_event_repository: AdminEventRepository = Depends(get_admin_event_repository),
    time_provider: TimeGateway = Depends(get_time_provider),
    auth_session_repository: AuthSessionRepository = Depends(get_auth_session_repository),
    service_account_revocation_service: ServiceAccountRevocationService = Depends(
        get_service_account_revocation_service
    ),
    group_usage_gateway: GroupUsageGateway = Depends(get_group_usage_gateway),
    service_account_departure_notice_service: ServiceAccountDepartureNoticeService = Depends(
        get_service_account_departure_notice_service
    ),
    group_passwords_purge_gateway: GroupPasswordsPurgeGateway = Depends(get_group_passwords_purge_gateway),
    group_event_repository: GroupEventRepository = Depends(get_group_event_repository),
):
    return DeleteUserUseCase(
        user_repository,
        group_repository,
        group_member_repository,
        event_publisher,
        user_event_repository,
        one_time_link_revocation_gateway,
        token_credential_record_repository,
        admin_event_repository,
        time_provider,
        auth_session_repository,
        service_account_revocation_service,
        group_usage_gateway,
        service_account_departure_notice_service,
        group_passwords_purge_gateway,
        group_event_repository,
    )


def get_user_deletion_preview_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    group_usage_gateway: GroupUsageGateway = Depends(get_group_usage_gateway),
    group_password_count_gateway: GroupPasswordCountGateway = Depends(get_group_password_count_gateway),
) -> GetUserDeletionPreviewUseCase:
    return GetUserDeletionPreviewUseCase(
        user_repository, group_repository, group_member_repository, group_usage_gateway, group_password_count_gateway
    )


def get_promote_admin_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    user_event_repository: UserEventRepository = Depends(get_user_event_repository),
):
    return PromoteAdminUseCase(user_repository, event_publisher, user_event_repository)


def get_update_user_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
    password_credential_record_repository: PasswordCredentialRecordRepository = Depends(
        get_password_credential_record_repository
    ),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    user_event_repository: UserEventRepository = Depends(get_user_event_repository),
):
    return UpdateUserUseCase(
        user_repository, password_credential_record_repository, event_publisher, user_event_repository
    )


def get_login_lockout_gateway(request: Request) -> LoginLockoutGateway:
    return request.app.state.login_lockout_gateway


def get_update_user_password_usecase(
    password_credential_record_repository: PasswordCredentialRecordRepository = Depends(
        get_password_credential_record_repository
    ),
    password_hashing_gateway: PasswordHashingGateway = Depends(get_password_hashing_gateway),
    user_repository: UserRepository = Depends(get_user_repository),
    auth_session_repository: AuthSessionRepository = Depends(get_auth_session_repository),
    token_gateway: TokenGateway = Depends(get_token_gateway),
    time_provider: TimeGateway = Depends(get_time_provider),
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    admin_event_repository: AdminEventRepository = Depends(get_admin_event_repository),
    login_lockout_gateway: LoginLockoutGateway = Depends(get_login_lockout_gateway),
):
    return UpdateUserPasswordUseCase(
        password_credential_record_repository,
        password_hashing_gateway,
        user_repository,
        auth_session_repository,
        token_gateway,
        time_provider,
        token_credential_record_repository,
        event_publisher,
        admin_event_repository,
        login_lockout_gateway,
    )


def get_create_user_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
    password_credential_record_repository: PasswordCredentialRecordRepository = Depends(
        get_password_credential_record_repository
    ),
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    password_hashing_gateway: PasswordHashingGateway = Depends(get_password_hashing_gateway),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    user_event_repository: UserEventRepository = Depends(get_user_event_repository),
):
    return CreateUserUseCase(
        user_repository,
        password_credential_record_repository,
        group_repository,
        group_member_repository,
        password_hashing_gateway,
        event_publisher,
        user_event_repository,
    )


def get_list_user_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
):
    return ListUserUseCase(user_repository)


def get_search_users_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
):
    return SearchUsersUseCase(user_repository)


def get_get_user_me_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
    sso_credential_record_repository: SSOCredentialRecordRepository = Depends(get_sso_credential_record_repository),
):
    return GetUserMeUseCase(user_repository, sso_credential_record_repository)


# Authentication Use Cases
def get_password_authenticator(
    password_credential_record_repository: PasswordCredentialRecordRepository = Depends(
        get_password_credential_record_repository
    ),
    principal_repository: PrincipalRepository = Depends(get_principal_repository),
    password_hashing_gateway: PasswordHashingGateway = Depends(get_password_hashing_gateway),
) -> PasswordAuthenticator:
    return PasswordAuthenticator(
        principal_repository=principal_repository,
        password_credential_record_repository=password_credential_record_repository,
        password_hashing_gateway=password_hashing_gateway,
    )


def get_password_login_usecase(
    password_authenticator: PasswordAuthenticator = Depends(get_password_authenticator),
    auth_session_repository: AuthSessionRepository = Depends(get_auth_session_repository),
    token_gateway: TokenGateway = Depends(get_token_gateway),
    time_provider: TimeGateway = Depends(get_time_provider),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    admin_event_repository: AdminEventRepository = Depends(get_admin_event_repository),
    login_lockout_gateway: LoginLockoutGateway = Depends(get_login_lockout_gateway),
):
    return PasswordLoginUseCase(
        password_authenticator,
        auth_session_repository,
        token_gateway,
        time_provider,
        event_publisher,
        admin_event_repository,
        login_lockout_gateway,
    )


def get_register_admin_with_password_usecase(
    password_credential_record_repository: PasswordCredentialRecordRepository = Depends(
        get_password_credential_record_repository
    ),
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    password_hashing_gateway: PasswordHashingGateway = Depends(get_password_hashing_gateway),
    user_repository: UserRepository = Depends(get_user_repository),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    admin_event_repository: AdminEventRepository = Depends(get_admin_event_repository),
):
    return RegisterAdminWithPasswordUseCase(
        password_credential_record_repository,
        password_hashing_gateway,
        user_repository,
        group_repository,
        group_member_repository,
        event_publisher,
        admin_event_repository,
    )


# Alias for backward compatibility
get_register_admin_usecase = get_register_admin_with_password_usecase


def get_sso_authorize_url_usecase(
    sso_gateway: SsoGateway = Depends(get_sso_gateway),
    sso_configuration_repository: SsoConfigurationRepository = Depends(get_sso_configuration_repository),
    sso_encryption_gateway: SsoEncryptionGateway = Depends(get_sso_encryption_gateway),
):
    return GetSsoAuthorizeUrlUseCase(sso_gateway, sso_configuration_repository, sso_encryption_gateway)


# Alias for backward compatibility
get_sso_url_usecase = get_sso_authorize_url_usecase


def get_configure_sso_provider_usecase(
    sso_gateway: SsoGateway = Depends(get_sso_gateway),
    sso_configuration_repository: SsoConfigurationRepository = Depends(get_sso_configuration_repository),
    sso_encryption_gateway: SsoEncryptionGateway = Depends(get_sso_encryption_gateway),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    sso_event_repository: SsoEventRepository = Depends(get_sso_event_repository),
):
    return ConfigureSsoProviderUseCase(
        sso_gateway,
        sso_configuration_repository,
        sso_encryption_gateway,
        event_publisher,
        sso_event_repository,
    )


def get_is_sso_config_set_usecase(
    sso_configuration_repository: SsoConfigurationRepository = Depends(get_sso_configuration_repository),
):
    return IsSsoConfigSetUseCase(sso_configuration_repository)


def get_sso_authenticator(
    sso_credential_record_repository: SSOCredentialRecordRepository = Depends(get_sso_credential_record_repository),
    principal_repository: PrincipalRepository = Depends(get_principal_repository),
) -> SSOAuthenticator:
    return SSOAuthenticator(
        principal_repository=principal_repository,
        sso_credential_record_repository=sso_credential_record_repository,
    )


def get_sso_login_usecase(
    sso_gateway: SsoGateway = Depends(get_sso_gateway),
    sso_authenticator: SSOAuthenticator = Depends(get_sso_authenticator),
    sso_credential_record_repository: SSOCredentialRecordRepository = Depends(get_sso_credential_record_repository),
    user_repository: UserRepository = Depends(get_user_repository),
    password_credential_record_repository: PasswordCredentialRecordRepository = Depends(
        get_password_credential_record_repository
    ),
    auth_session_repository: AuthSessionRepository = Depends(get_auth_session_repository),
    password_hashing_gateway: PasswordHashingGateway = Depends(get_password_hashing_gateway),
    token_gateway: TokenGateway = Depends(get_token_gateway),
    time_provider: TimeGateway = Depends(get_time_provider),
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    sso_configuration_repository: SsoConfigurationRepository = Depends(get_sso_configuration_repository),
    sso_encryption_gateway: SsoEncryptionGateway = Depends(get_sso_encryption_gateway),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    sso_event_repository: SsoEventRepository = Depends(get_sso_event_repository),
):
    return SsoLoginUseCase(
        sso_gateway,
        sso_authenticator,
        sso_credential_record_repository,
        user_repository,
        password_credential_record_repository,
        auth_session_repository,
        password_hashing_gateway,
        token_gateway,
        time_provider,
        group_repository,
        group_member_repository,
        sso_configuration_repository,
        sso_encryption_gateway,
        event_publisher,
        sso_event_repository,
    )


def get_refresh_access_token_usecase(
    token_gateway: TokenGateway = Depends(get_token_gateway),
    user_repository: UserRepository = Depends(get_user_repository),
    auth_session_repository: AuthSessionRepository = Depends(get_auth_session_repository),
    revoked_token_repository: RevokedTokenRepository = Depends(get_revoked_token_repository),
    time_provider: TimeGateway = Depends(get_time_provider),
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    admin_event_repository: AdminEventRepository = Depends(get_admin_event_repository),
):
    return RefreshAccessTokenUseCase(
        token_gateway,
        user_repository,
        auth_session_repository,
        revoked_token_repository,
        time_provider,
        get_session_max_lifetime_seconds(),
        token_credential_record_repository,
        event_publisher,
        admin_event_repository,
    )


def get_logout_usecase(
    token_gateway: TokenGateway = Depends(get_token_gateway),
    revoked_token_repository: RevokedTokenRepository = Depends(get_revoked_token_repository),
    auth_session_repository: AuthSessionRepository = Depends(get_auth_session_repository),
    time_provider: TimeGateway = Depends(get_time_provider),
):
    return LogoutUseCase(
        token_gateway,
        revoked_token_repository,
        auth_session_repository,
        time_provider,
    )


# Group Management Use Cases
def get_create_group_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    group_event_repository: GroupEventRepository = Depends(get_group_event_repository),
):
    return CreateGroupUseCase(
        user_repository,
        group_repository,
        group_member_repository,
        event_publisher,
        group_event_repository,
    )


def get_add_user_to_group_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    group_event_repository: GroupEventRepository = Depends(get_group_event_repository),
    one_time_link_revocation_gateway: OneTimeLinkRevocationGateway = Depends(get_one_time_link_revocation_gateway),
):
    return AddUserToGroupUseCase(
        user_repository,
        group_repository,
        group_member_repository,
        event_publisher,
        group_event_repository,
        one_time_link_revocation_gateway,
    )


def get_add_owner_to_group_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    group_event_repository: GroupEventRepository = Depends(get_group_event_repository),
):
    return AddOwnerToGroupUseCase(
        user_repository,
        group_repository,
        group_member_repository,
        event_publisher,
        group_event_repository,
    )


def get_demote_owner_to_member_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    group_event_repository: GroupEventRepository = Depends(get_group_event_repository),
):
    return DemoteOwnerToMemberUseCase(
        user_repository,
        group_repository,
        group_member_repository,
        event_publisher,
        group_event_repository,
    )


def get_remove_user_from_group_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    group_event_repository: GroupEventRepository = Depends(get_group_event_repository),
    one_time_link_revocation_gateway: OneTimeLinkRevocationGateway = Depends(get_one_time_link_revocation_gateway),
    service_account_departure_notice_service: ServiceAccountDepartureNoticeService = Depends(
        get_service_account_departure_notice_service
    ),
):
    return RemoveUserFromGroupUseCase(
        user_repository,
        group_repository,
        group_member_repository,
        event_publisher,
        group_event_repository,
        one_time_link_revocation_gateway,
        service_account_departure_notice_service,
    )


def get_get_group_usecase(
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
):
    return GetGroupUseCase(group_repository, group_member_repository)


def get_list_group_events_usecase(
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    user_repository: UserRepository = Depends(get_user_repository),
    group_event_repository: GroupEventRepository = Depends(get_group_event_repository),
    principal_repository: PrincipalRepository = Depends(get_principal_repository),
):
    return ListGroupEventsUseCase(
        group_repository,
        group_member_repository,
        user_repository,
        group_event_repository,
        principal_repository,
    )


def get_get_principal_usecase(
    principal_repository: PrincipalRepository = Depends(get_principal_repository),
) -> GetPrincipalUseCase:
    return GetPrincipalUseCase(principal_repository)


def get_user_info_api(
    get_user_usecase: GetUserUseCase = Depends(get_get_user_usecase),
    get_group_usecase: GetGroupUseCase = Depends(get_get_group_usecase),
    get_principal_usecase: GetPrincipalUseCase = Depends(get_get_principal_usecase),
) -> UserInfoApi:
    """Private API for other contexts to query user information"""
    return UserInfoApi(get_user_usecase, get_group_usecase, get_principal_usecase)


def get_list_groups_usecase(
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
):
    return ListGroupsUseCase(group_repository, group_member_repository)


def get_update_group_usecase(
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    group_event_repository: GroupEventRepository = Depends(get_group_event_repository),
):
    return UpdateGroupUseCase(
        group_repository,
        group_member_repository,
        event_publisher,
        group_event_repository,
    )


def get_delete_group_usecase(
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
    group_usage_gateway: GroupUsageGateway = Depends(get_group_usage_gateway),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    group_event_repository: GroupEventRepository = Depends(get_group_event_repository),
    service_account_revocation_service: ServiceAccountRevocationService = Depends(
        get_service_account_revocation_service
    ),
):
    return DeleteGroupUseCase(
        group_repository,
        group_member_repository,
        group_usage_gateway,
        event_publisher,
        group_event_repository,
        service_account_revocation_service,
    )


def get_statistic_for_admin_usecase(
    user_repository: UserRepository = Depends(get_user_repository),
    group_repository: GroupRepository = Depends(get_group_repository),
):
    return GetStatisticForAdminUseCase(user_repository, group_repository)


def get_create_service_account_usecase(
    service_account_repository: ServiceAccountRepository = Depends(get_service_account_repository),
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    permission_service: ServiceAccountPermissionService = Depends(get_service_account_permission_service),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    service_account_event_repository: ServiceAccountEventRepository = Depends(get_service_account_event_repository),
    time_provider: TimeGateway = Depends(get_time_provider),
):
    return CreateServiceAccountUseCase(
        service_account_repository,
        token_credential_record_repository,
        permission_service,
        event_publisher,
        service_account_event_repository,
        time_provider,
        get_max_active_service_accounts_per_group(),
    )


def get_list_service_accounts_usecase(
    service_account_repository: ServiceAccountRepository = Depends(get_service_account_repository),
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    permission_service: ServiceAccountPermissionService = Depends(get_service_account_permission_service),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    service_account_event_repository: ServiceAccountEventRepository = Depends(get_service_account_event_repository),
    time_provider: TimeGateway = Depends(get_time_provider),
    user_repository: UserRepository = Depends(get_user_repository),
    group_repository: GroupRepository = Depends(get_group_repository),
    group_member_repository: GroupMemberRepository = Depends(get_group_member_repository),
):
    return ListServiceAccountsUseCase(
        service_account_repository,
        token_credential_record_repository,
        permission_service,
        event_publisher,
        service_account_event_repository,
        time_provider,
        user_repository,
        group_repository,
        group_member_repository,
        get_max_active_service_accounts_per_group(),
        get_service_account_token_inactivity_seconds(),
    )


def get_rotate_service_account_token_usecase(
    service_account_repository: ServiceAccountRepository = Depends(get_service_account_repository),
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    permission_service: ServiceAccountPermissionService = Depends(get_service_account_permission_service),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    service_account_event_repository: ServiceAccountEventRepository = Depends(get_service_account_event_repository),
    time_provider: TimeGateway = Depends(get_time_provider),
):
    return RotateServiceAccountTokenUseCase(
        service_account_repository,
        token_credential_record_repository,
        permission_service,
        event_publisher,
        service_account_event_repository,
        time_provider,
    )


# The pairing routes record the requesting IP so the approval page can show it:
# a foreign address is what gives away a remote attacker who started the pairing.
#
# `security.client_ip` is imported as a submodule rather than through the
# `security` package root. That root pulls in CsrfMiddleware, which imports this
# context's SQL adapters, so the direct submodule import keeps the chain short.
# It also cannot live in shared_kernel: security/csrf_routes.py already imports
# shared_kernel's dependencies, so putting it there would close a real cycle.
def get_client_ip(request: Request) -> str:
    return resolve_client_ip(
        request,
        trusted_proxies=request.app.state.rate_limit_trusted_proxies,
        hops=request.app.state.rate_limit_trusted_proxy_hops,
    )


def get_pairing_client_ip(request: Request) -> str | None:
    """The address a pairing compares, None when a proxy's own would make strangers match."""
    return resolve_distinct_client_ip(
        request,
        trusted_proxies=request.app.state.rate_limit_trusted_proxies,
        hops=request.app.state.rate_limit_trusted_proxy_hops,
    )


def get_start_extension_pairing_usecase(
    extension_pairing_repository: ExtensionPairingRepository = Depends(get_extension_pairing_repository),
    time_provider: TimeGateway = Depends(get_time_provider),
):
    return StartExtensionPairingUseCase(
        extension_pairing_repository,
        time_provider,
        get_extension_pairing_lifetime_seconds(),
        get_extension_pairing_poll_interval_seconds(),
    )


def get_get_extension_pairing_usecase(
    extension_pairing_repository: ExtensionPairingRepository = Depends(get_extension_pairing_repository),
    time_provider: TimeGateway = Depends(get_time_provider),
):
    return GetExtensionPairingUseCase(
        extension_pairing_repository,
        time_provider,
        get_extension_token_lifetime_seconds(),
    )


def get_approve_extension_pairing_usecase(
    extension_pairing_repository: ExtensionPairingRepository = Depends(get_extension_pairing_repository),
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    admin_event_repository: AdminEventRepository = Depends(get_admin_event_repository),
    time_provider: TimeGateway = Depends(get_time_provider),
):
    return ApproveExtensionPairingUseCase(
        extension_pairing_repository,
        token_credential_record_repository,
        event_publisher,
        admin_event_repository,
        time_provider,
    )


def get_deny_extension_pairing_usecase(
    extension_pairing_repository: ExtensionPairingRepository = Depends(get_extension_pairing_repository),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    admin_event_repository: AdminEventRepository = Depends(get_admin_event_repository),
    time_provider: TimeGateway = Depends(get_time_provider),
):
    return DenyExtensionPairingUseCase(
        extension_pairing_repository, event_publisher, admin_event_repository, time_provider
    )


def get_exchange_extension_pairing_usecase(
    extension_pairing_repository: ExtensionPairingRepository = Depends(get_extension_pairing_repository),
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    user_repository: UserRepository = Depends(get_user_repository),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    admin_event_repository: AdminEventRepository = Depends(get_admin_event_repository),
    time_provider: TimeGateway = Depends(get_time_provider),
):
    return ExchangeExtensionPairingUseCase(
        extension_pairing_repository,
        token_credential_record_repository,
        user_repository,
        event_publisher,
        admin_event_repository,
        time_provider,
        get_extension_token_lifetime_seconds(),
        get_extension_token_inactivity_seconds(),
        get_extension_pairing_poll_interval_seconds(),
    )


def get_list_extension_tokens_usecase(
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    time_provider: TimeGateway = Depends(get_time_provider),
):
    return ListExtensionTokensUseCase(token_credential_record_repository, time_provider)


def get_revoke_extension_token_usecase(
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    admin_event_repository: AdminEventRepository = Depends(get_admin_event_repository),
):
    return RevokeExtensionTokenUseCase(
        token_credential_record_repository,
        event_publisher,
        admin_event_repository,
    )


def get_revoke_service_account_usecase(
    service_account_repository: ServiceAccountRepository = Depends(get_service_account_repository),
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    permission_service: ServiceAccountPermissionService = Depends(get_service_account_permission_service),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    service_account_event_repository: ServiceAccountEventRepository = Depends(get_service_account_event_repository),
    time_provider: TimeGateway = Depends(get_time_provider),
):
    return RevokeServiceAccountUseCase(
        service_account_repository,
        token_credential_record_repository,
        permission_service,
        event_publisher,
        service_account_event_repository,
        time_provider,
    )


def get_revoke_all_extension_tokens_usecase(
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    admin_event_repository: AdminEventRepository = Depends(get_admin_event_repository),
):
    return RevokeAllExtensionTokensUseCase(
        token_credential_record_repository,
        event_publisher,
        admin_event_repository,
    )


def get_revoke_all_extension_tokens_for_user_usecase(
    token_credential_record_repository: TokenCredentialRecordRepository = Depends(
        get_token_credential_record_repository
    ),
    user_repository: UserRepository = Depends(get_user_repository),
    event_publisher: DomainEventPublisher = Depends(get_event_publisher),
    admin_event_repository: AdminEventRepository = Depends(get_admin_event_repository),
):
    return RevokeAllExtensionTokensForUserUseCase(
        token_credential_record_repository,
        user_repository,
        event_publisher,
        admin_event_repository,
    )


def get_service_account_me_usecase(
    service_account_repository: ServiceAccountRepository = Depends(get_service_account_repository),
    group_repository: GroupRepository = Depends(get_group_repository),
) -> GetServiceAccountMeUseCase:
    return GetServiceAccountMeUseCase(service_account_repository, group_repository)
