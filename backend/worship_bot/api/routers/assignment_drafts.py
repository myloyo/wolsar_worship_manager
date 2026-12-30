from fastapi import APIRouter, HTTPException

from worship_bot.api.assignment_draft_schemas import AssignmentDraftApply, AssignmentSuggestion
from worship_bot.api.routers.portal import CurrentUser, Session, require_portal_permission
from worship_bot.api.template_schemas import MonthKey
from worship_bot.domain.calendar_dates import month_bounds
from worship_bot.infrastructure.repositories.assignment_drafts import SqlAssignmentDraftRepository

router = APIRouter(prefix="/portal/ministries/{ministry_id}/assignment-draft", tags=["assignments"])


@router.get("", response_model=list[AssignmentSuggestion])
async def preview(
    ministry_id: int,
    month: MonthKey,
    user_id: CurrentUser,
    session: Session,
) -> list[AssignmentSuggestion]:
    await require_portal_permission(session, user_id, ministry_id, "manage_assignments")
    try:
        previous, start, end = month_bounds(month)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    rows = await SqlAssignmentDraftRepository(session).preview(ministry_id, previous, start, end)
    return [AssignmentSuggestion.model_validate(row, from_attributes=True) for row in rows]


@router.put("")
async def apply(
    ministry_id: int,
    payload: AssignmentDraftApply,
    user_id: CurrentUser,
    session: Session,
) -> dict[str, int]:
    await require_portal_permission(session, user_id, ministry_id, "manage_assignments")
    try:
        previous, start, end = month_bounds(payload.month)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    selections = {
        item.slot_id: (item.user_ministry_role_id, item.revision) for item in payload.assignments
    }
    if len(selections) != len(payload.assignments):
        raise HTTPException(422, "Каждое место можно назначить только один раз")
    try:
        assigned = await SqlAssignmentDraftRepository(session).apply(
            ministry_id, start, end, selections
        )
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return {"assigned": assigned}
