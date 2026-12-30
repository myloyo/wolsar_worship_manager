from fastapi import APIRouter, HTTPException
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from worship_bot.api.membership_schemas import (
    ChurchTeamCreate,
    ChurchTeamCreated,
    DirectoryChurch,
    DirectoryRole,
    DirectoryTeam,
    JoinDecision,
    JoinRequest,
    MembershipRequestRead,
)
from worship_bot.api.routers.portal import CurrentUser, Session, require_portal_permission
from worship_bot.application.exceptions import AccessDeniedError
from worship_bot.application.services import MinistryService
from worship_bot.infrastructure.models import (
    ChurchMembershipRecord,
    ChurchMinistryRecord,
    ChurchRecord,
    MembershipRequestRecord,
    MinistryMembershipRecord,
    MinistryRoleRecord,
    MinistryTypeRecord,
    UserRecord,
)
from worship_bot.infrastructure.repositories.churches import SqlChurchRepository
from worship_bot.infrastructure.repositories.membership_requests import (
    SqlMembershipRequestRepository,
)
from worship_bot.infrastructure.repositories.ministries import SqlMinistryRepository

router = APIRouter(prefix="/portal", tags=["membership applications"])


@router.get("/directory", response_model=list[DirectoryChurch])
async def directory(user_id: CurrentUser, session: Session) -> list[DirectoryChurch]:
    churches = list(await session.scalars(select(ChurchRecord).order_by(ChurchRecord.name)))
    rows = (
        await session.execute(
            select(ChurchMinistryRecord, MinistryTypeRecord.name)
            .join(
                MinistryTypeRecord, MinistryTypeRecord.id == ChurchMinistryRecord.ministry_type_id
            )
            .order_by(MinistryTypeRecord.name)
        )
    ).all()
    memberships = set(
        await session.scalars(
            select(MinistryMembershipRecord.church_ministry_id).where(
                MinistryMembershipRecord.user_id == user_id
            )
        )
    )
    applications = {
        record.church_ministry_id: record
        for record in await session.scalars(
            select(MembershipRequestRecord).where(MembershipRequestRecord.user_id == user_id)
        )
    }
    roles = list(await session.scalars(select(MinistryRoleRecord)))
    available = set(
        await session.scalars(
            select(MinistryMembershipRecord.church_ministry_id).where(
                MinistryMembershipRecord.access_level == "admin"
            )
        )
    )
    developer = await session.scalar(
        select(UserRecord.id).where(UserRecord.system_role == "developer").limit(1)
    )
    managed_church_ids = set(
        await session.scalars(
            select(ChurchMembershipRecord.church_id).where(
                ChurchMembershipRecord.user_id == user_id,
                ChurchMembershipRecord.access_level.in_(("admin", "developer")),
            )
        )
    )
    is_developer = (
        await session.scalar(
            select(UserRecord.id).where(
                UserRecord.id == user_id, UserRecord.system_role == "developer"
            )
        )
        is not None
    )

    result = []
    for church in churches:
        can_create_team = is_developer or church.id in managed_church_ids
        teams = []
        for team, name in rows:
            if team.church_id != church.id or (team.id not in available and developer is None):
                continue
            application = applications.get(team.id)
            status = (
                "member"
                if team.id in memberships
                else (
                    application.status
                    if application and application.status in {"pending", "rejected"}
                    else "none"
                )
            )
            teams.append(
                DirectoryTeam(
                    id=team.id,
                    name=name,
                    status=status,
                    decision_note=application.decision_note if application else None,
                    roles=[
                        DirectoryRole(id=role.id, name=role.name)
                        for role in roles
                        if role.church_ministry_id == team.id
                    ],
                )
            )
        if teams or can_create_team:
            result.append(
                DirectoryChurch(
                    id=church.id, name=church.name, teams=teams, can_create_team=can_create_team
                )
            )
    return result


@router.post("/churches/{church_id}/teams", status_code=201)
async def create_team(
    church_id: int, payload: ChurchTeamCreate, user_id: CurrentUser, session: Session
) -> ChurchTeamCreated:
    service = MinistryService(SqlMinistryRepository(session), SqlChurchRepository(session))
    try:
        team = await service.create_church_team(user_id, church_id, payload.name)
    except AccessDeniedError as error:
        raise HTTPException(403, str(error)) from error
    except LookupError as error:
        raise HTTPException(404, "Церковь не найдена") from error
    except (ValueError, IntegrityError) as error:
        await session.rollback()
        raise HTTPException(409, "В этой церкви уже есть команда с таким названием") from error
    return ChurchTeamCreated(id=team.id)


@router.post("/ministries/{ministry_id}/applications", status_code=204)
async def apply(
    ministry_id: int, payload: JoinRequest, user_id: CurrentUser, session: Session
) -> None:
    try:
        await SqlMembershipRequestRepository(session).apply(
            user_id, ministry_id, payload.role_ids, payload.message
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/ministries/{ministry_id}/applications", response_model=list[MembershipRequestRead])
async def applications(
    ministry_id: int, user_id: CurrentUser, session: Session
) -> list[MembershipRequestRead]:
    await require_portal_permission(session, user_id, ministry_id, "manage_members")
    rows = await session.execute(
        select(MembershipRequestRecord, UserRecord)
        .join(UserRecord, UserRecord.id == MembershipRequestRecord.user_id)
        .where(
            MembershipRequestRecord.church_ministry_id == ministry_id,
            MembershipRequestRecord.status == "pending",
        )
        .order_by(MembershipRequestRecord.created_at)
    )
    return [
        MembershipRequestRead(
            id=record.id,
            user_id=user.id,
            name=user.name,
            surname=user.surname,
            role_ids=record.role_ids,
            message=record.message,
            created_at=record.created_at,
        )
        for record, user in rows
    ]


@router.put("/ministries/{ministry_id}/applications/{request_id}", status_code=204)
async def decide(
    ministry_id: int, request_id: int, payload: JoinDecision, user_id: CurrentUser, session: Session
) -> None:
    await require_portal_permission(session, user_id, ministry_id, "manage_members")
    try:
        await SqlMembershipRequestRepository(session).decide(
            user_id, ministry_id, request_id, payload.approve, payload.role_ids, payload.message
        )
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
