import logging
from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from password_management_context.adapters.primary.fastapi.app_dependencies import (
    get_list_password_events_usecase,
)
from password_management_context.application.commands import (
    ListPasswordEventsCommand,
)
from password_management_context.application.use_cases import (
    ListPasswordEventsUseCase,
)
from password_management_context.domain.exceptions import (
    PasswordAccessDeniedError,
    PasswordEncryptionUnavailableError,
    PasswordManagementDomainError,
    PasswordNotFoundError,
)
from shared_kernel.adapters.primary.dependencies import get_current_user
from shared_kernel.adapters.primary.event_actor import EventActorResponse
from shared_kernel.domain.entities import ValidatedUser

router = APIRouter(prefix="/passwords", tags=["Password Management"])


class PasswordEventResponse(BaseModel):
    event_id: str
    event_type: str
    occurred_on: str
    actor_principal_id: str
    actor: EventActorResponse | None = Field(description="Who acted, as shown to humans. Null once deleted.")
    event_data: dict


class ListPasswordEventsResponse(BaseModel):
    events: list[PasswordEventResponse]


@router.get(
    "/{password_id}/events",
    response_model=ListPasswordEventsResponse,
    status_code=200,
    summary="List events for a password",
    responses={503: {"description": "Vault is locked"}},
)
def list_password_events(
    password_id: UUID,
    event_type: list[str] | None = Query(None, description="Filter by event types"),
    start_date: datetime | None = Query(None, description="Filter events from this date (inclusive)"),
    end_date: datetime | None = Query(None, description="Filter events until this date (inclusive)"),
    current_user: ValidatedUser = Depends(get_current_user),
    usecase: ListPasswordEventsUseCase = Depends(get_list_password_events_usecase),
):
    """
    Retrieve the event history for a specific password.

    Admins can list events for any password. Owners and members can list events
    for passwords they have access to through their groups: the owner group sees
    the whole history, a group the password is shared with sees the shares of its
    own groups and its own actions.

    - **password_id**: The ID of the password
    - **event_type**: Optional filter by event types
    - **start_date**: Optional filter from this date
    - **end_date**: Optional filter until this date
    - **Authentication**: Requires authentication via access_token cookie
    """
    try:
        command = ListPasswordEventsCommand(
            password_id=password_id,
            requesting_user=current_user.to_authenticated_user(),
            event_types=event_type,
            start_date=start_date,
            end_date=end_date,
        )
        response = usecase.execute(command)

        return ListPasswordEventsResponse(
            events=[
                PasswordEventResponse(
                    event_id=event.event_id,
                    event_type=event.event_type,
                    occurred_on=event.occurred_on,
                    actor_principal_id=event.actor_principal_id,
                    actor=None
                    if event.actor is None
                    else EventActorResponse(kind=event.actor.kind, display_name=event.actor.display_name),
                    event_data=event.event_data,
                )
                for event in response.events
            ]
        )
    except PasswordNotFoundError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    except PasswordAccessDeniedError as e:
        raise HTTPException(status_code=403, detail=str(e)) from e
    except PasswordEncryptionUnavailableError as e:
        raise HTTPException(status_code=503, detail=str(e)) from e
    except PasswordManagementDomainError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        logging.error(e)
        raise HTTPException(status_code=500, detail="Internal server error") from e
