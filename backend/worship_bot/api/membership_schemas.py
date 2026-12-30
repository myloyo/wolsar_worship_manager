from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints


class JoinRequest(BaseModel):
    role_ids: list[int] = Field(default_factory=list, max_length=30)
    message: str | None = Field(default=None, max_length=2000)


class JoinDecision(JoinRequest):
    approve: bool


class DirectoryRole(BaseModel):
    id: int
    name: str


class DirectoryTeam(BaseModel):
    id: int
    name: str
    roles: list[DirectoryRole]
    status: str
    decision_note: str | None = None


class DirectoryChurch(BaseModel):
    id: int
    name: str
    teams: list[DirectoryTeam]
    can_create_team: bool = False


class ChurchTeamCreate(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]


class ChurchTeamCreated(BaseModel):
    id: int


class MembershipRequestRead(BaseModel):
    id: int
    user_id: int
    name: str
    surname: str
    role_ids: list[int]
    message: str | None
    created_at: datetime
