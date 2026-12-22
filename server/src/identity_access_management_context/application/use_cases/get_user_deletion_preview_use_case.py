from identity_access_management_context.application.commands import GetUserDeletionPreviewCommand
from identity_access_management_context.application.gateways import (
    GroupMemberRepository,
    GroupPasswordCountGateway,
    GroupRepository,
    GroupUsageGateway,
    UserRepository,
)
from identity_access_management_context.application.responses import (
    OrphanedGroupPreview,
    UserDeletionPreviewResponse,
)
from identity_access_management_context.application.services import groups_left_by_user
from identity_access_management_context.domain.exceptions import UserNotFoundError
from shared_kernel.application.tracing import TracedUseCase
from shared_kernel.domain.services import AdminPermissionChecker


class GetUserDeletionPreviewUseCase(TracedUseCase):
    """Tells an admin what deleting a user removes, and which groups need a decision first."""

    def __init__(
        self,
        user_repository: UserRepository,
        group_repository: GroupRepository,
        group_member_repository: GroupMemberRepository,
        group_usage_gateway: GroupUsageGateway,
        group_password_count_gateway: GroupPasswordCountGateway,
    ):
        self.user_repository = user_repository
        self.group_repository = group_repository
        self.group_member_repository = group_member_repository
        self.group_usage_gateway = group_usage_gateway
        self.group_password_count_gateway = group_password_count_gateway

    def execute(self, command: GetUserDeletionPreviewCommand) -> UserDeletionPreviewResponse:
        AdminPermissionChecker().ensure_admin(command.requesting_user, "preview a user deletion")
        if self.user_repository.get_by_id(command.user_id) is None:
            raise UserNotFoundError(command.user_id)

        personal_group = self.group_repository.get_by_principal_id(command.user_id)
        personal_password_count = (
            self.group_password_count_gateway.count_for_group(personal_group.id).owned if personal_group else 0
        )

        left = groups_left_by_user(
            command.user_id, self.group_repository, self.group_member_repository, self.group_usage_gateway.is_group_used
        )
        groups = []
        for group in left.used_orphans:
            counts = self.group_password_count_gateway.count_for_group(group.id)
            groups.append(
                OrphanedGroupPreview(
                    id=group.id,
                    name=group.name,
                    owned_password_count=counts.owned,
                    shared_password_count=counts.shared,
                )
            )
        return UserDeletionPreviewResponse(personal_password_count=personal_password_count, groups=groups)
