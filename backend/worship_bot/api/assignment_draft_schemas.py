from datetime import datetime

from pydantic import BaseModel, Field

from worship_bot.api.template_schemas import MonthKey


class DraftAssignment(BaseModel):
    slot_id: int = Field(gt=0)
    user_ministry_role_id: int = Field(gt=0)
    revision: str = Field(pattern=r"^[0-9]{20}$")


class AssignmentDraftApply(BaseModel):
    month: MonthKey
    assignments: list[DraftAssignment] = Field(min_length=1, max_length=1000)


class AssignmentSuggestion(BaseModel):
    event_id: int
    event_name: str
    starts_at: datetime
    slot_id: int
    role_name: str
    slot_number: int
    revision: str
    user_ministry_role_id: int | None
    participant_name: str | None
