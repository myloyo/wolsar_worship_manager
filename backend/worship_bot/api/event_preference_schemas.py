from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from worship_bot.domain.event_kinds import EventKind


class RoleEventKinds(BaseModel):
    allowed_event_kinds: list[EventKind] = Field(max_length=5)


class EventContentUpdate(BaseModel):
    revision: int = Field(ge=0)
    songs_text: str = Field(max_length=10000)
    clothing_text: str = Field(max_length=4000)


class EventKindUpdate(BaseModel):
    event_kind: EventKind


class EventDetailsUpdate(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    revision: AwareDatetime
    event_name: str = Field(min_length=1, max_length=150)
    event_kind: EventKind
    starts_at: AwareDatetime
    rehearsal_at: AwareDatetime | None
    additional_info: str | None = Field(max_length=10000)
    remind_event: bool
    remind_rehearsal: bool


class EventNotificationUpdate(BaseModel):
    enabled: bool
