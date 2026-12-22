import logging
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Body, Depends, HTTPException
from pydantic import BaseModel, Field, model_validator

from identity_access_management_context.adapters.primary.fastapi.app_dependencies import (
    get_delete_user_usecase,
    get_user_deletion_preview_usecase,
)
from identity_access_management_context.application.commands import DeleteUserCommand, GetUserDeletionPreviewCommand
from identity_access_management_context.application.use_cases import DeleteUserUseCase, GetUserDeletionPreviewUseCase
from identity_access_management_context.domain.exceptions import (
    CannotDeleteSoleOwnerOfUsedGroupsException,
    GroupDecisionNotApplicableError,
    GroupHandOverFailedError,
    IdentityAccessManagementDomainError,
    UserNotFoundError,
)
from identity_access_management_context.domain.value_objects import (
    DeleteOrphanedGroup,
    HandOverGroup,
    OrphanedGroupDecision,
)
from shared_kernel.adapters.primary.dependencies import get_current_user
from shared_kernel.adapters.primary.exceptions import NotAdminError
from shared_kernel.domain.entities import ValidatedUser

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/users", tags=["User Management"])


class HandOverGroupDecision(BaseModel):
    group_id: UUID
    action: Literal["hand_over"]
    new_owner_id: UUID


class DeleteGroupDecision(BaseModel):
    group_id: UUID
    action: Literal["delete"]


class DeleteUserRequest(BaseModel):
    groups: list[Annotated[HandOverGroupDecision | DeleteGroupDecision, Field(discriminator="action")]] = []

    @model_validator(mode="after")
    def _one_decision_per_group(self) -> "DeleteUserRequest":
        group_ids = [decision.group_id for decision in self.groups]
        if len(group_ids) != len(set(group_ids)):
            raise ValueError("Each group takes a single decision")
        return self

    def decisions(self) -> dict[UUID, OrphanedGroupDecision]:
        return {
            decision.group_id: HandOverGroup(decision.new_owner_id)
            if isinstance(decision, HandOverGroupDecision)
            else DeleteOrphanedGroup()
            for decision in self.groups
        }


class OrphanedGroupPreviewResponse(BaseModel):
    id: UUID
    name: str
    owned_password_count: int
    shared_password_count: int


class UserDeletionPreviewResponse(BaseModel):
    personal_password_count: int
    groups: list[OrphanedGroupPreviewResponse]


@router.get(
    "/{user_id}/deletion-preview",
    response_model=UserDeletionPreviewResponse,
    status_code=200,
    summary="Preview what deleting a user removes",
)
def get_user_deletion_preview(
    user_id: UUID,
    current_user: ValidatedUser = Depends(get_current_user),
    usecase: GetUserDeletionPreviewUseCase = Depends(get_user_deletion_preview_usecase),
):
    """
    Tell what deleting this user removes, before doing it.

    - **Authentication**: Requires authentication via access_token cookie
    - **Authorization**: Requires admin role

    Returns how many passwords their personal space holds, and the groups they are the only
    owner of that still hold passwords, with how many they own and how many were shared with
    them. Each of these groups needs a decision when deleting the user.
    """
    try:
        preview = usecase.execute(
            GetUserDeletionPreviewCommand(requesting_user=current_user.to_authenticated_user(), user_id=user_id)
        )
        return UserDeletionPreviewResponse(
            personal_password_count=preview.personal_password_count,
            groups=[
                OrphanedGroupPreviewResponse(
                    id=group.id,
                    name=group.name,
                    owned_password_count=group.owned_password_count,
                    shared_password_count=group.shared_password_count,
                )
                for group in preview.groups
            ],
        )
    except NotAdminError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except UserNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except IdentityAccessManagementDomainError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.exception("Unexpected error in user deletion preview")
        raise HTTPException(status_code=500, detail="Internal server error") from e


@router.delete(
    "/{user_id}",
    status_code=204,
    summary="Delete a user by ID",
)
def delete_user(
    user_id: UUID,
    request: Annotated[DeleteUserRequest | None, Body()] = None,
    current_user: ValidatedUser = Depends(get_current_user),
    usecase: DeleteUserUseCase = Depends(get_delete_user_usecase),
):
    """
    Delete a user by its ID.

    - **Authentication**: Requires authentication via access_token cookie
    - **Authorization**: Requires admin role

    The groups the user is the only owner of and that still hold passwords each need a
    decision in the body, as listed by the deletion preview: `hand_over` makes `new_owner_id`
    their owner (neither the requesting admin nor the deleted user), `delete` deletes the group
    with the passwords it owns, their shares and one-time links. The answer is 409 when the
    decisions do not match these groups, one missing or one too many, as on a retry once some
    were applied: read the preview again. A group that gains another owner while the deletion
    runs is kept despite a `delete` decision; the deletion record lists the groups it deleted.
    Groups that are not in use are deleted along with their last owner.

    The passwords of the user's personal space are deleted, with their shares and
    one-time links. Returns status code 204 (No Content) on success.
    """
    try:
        command = DeleteUserCommand(
            requesting_user=current_user.to_authenticated_user(),
            user_id=user_id,
            group_decisions=request.decisions() if request else {},
        )
        usecase.execute(command)
    except UserNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except NotAdminError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except (
        CannotDeleteSoleOwnerOfUsedGroupsException,
        GroupDecisionNotApplicableError,
        GroupHandOverFailedError,
    ) as e:
        raise HTTPException(status_code=409, detail=str(e)) from e
    except IdentityAccessManagementDomainError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logger.exception("Unexpected error in delete user")
        raise HTTPException(status_code=500, detail="Internal server error") from e
