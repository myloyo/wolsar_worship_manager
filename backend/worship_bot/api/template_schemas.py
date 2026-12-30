from datetime import date
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, field_validator

from worship_bot.api.schemas import EventRoleSlotCreate
from worship_bot.domain.event_kinds import EventKind

MonthKey = Annotated[str, StringConstraints(pattern=r"^[0-9]{4}-(0[1-9]|1[0-2])$")]


class EventTemplateData(BaseModel):
    name: str = Field(min_length=1, max_length=150)
    start_time: str | None = Field(default=None, pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    event_kind: EventKind | None = None
    reminders_enabled: bool = True
    additional_info: str | None = Field(default=None, max_length=10000)
    rehearsal_offset_minutes: int | None = Field(default=None, ge=0, le=10080)
    role_slots: list[EventRoleSlotCreate] = Field(default_factory=list, max_length=100)

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Укажите название шаблона")
        return value.strip()


class EventTemplateRead(EventTemplateData):
    id: str


class TemplateDates(BaseModel):
    template_id: str = Field(min_length=1, max_length=36)
    dates: list[date] = Field(min_length=1, max_length=31)


class TemplateMonthCreate(BaseModel):
    month: MonthKey
    templates: list[TemplateDates] = Field(min_length=1, max_length=100)


class TemplateMonthCreated(BaseModel):
    created: int
    skipped: int
