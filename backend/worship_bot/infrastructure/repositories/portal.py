from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from worship_bot.application.exceptions import AccessDeniedError, ParticipantNotFoundError
from worship_bot.domain.portal import (
    Member,
    MemberRole,
    MinistrySummary,
    Profile,
    permissions_for,
)
from worship_bot.infrastructure.models import (
    ChurchMinistryRecord,
    ChurchRecord,
    MinistryMembershipRecord,
    MinistryRoleRecord,
    MinistryTypeRecord,
    ProfileImageRecord,
    UserMinistryRoleRecord,
    UserRecord,
)
from worship_bot.infrastructure.models.web_push import PushSubscriptionRecord
from worship_bot.infrastructure.repositories.ministries import SqlMinistryRepository


def profile_image_url(user_id: int, kind: str, updated_at: datetime) -> str:
    return f"/api/v1/portal/users/{user_id}/images/{kind}?v={updated_at.isoformat()}"


class SqlPortalRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def require_permission(self, user_id: int, ministry_id: int, permission: str) -> None:
        access = await SqlMinistryRepository(self.session).access_level(user_id, ministry_id)
        if permission not in permissions_for(access):
            raise AccessDeniedError("Недостаточно прав в этом служении")

    async def profile(self, user_id: int) -> Profile:
        user = await self.session.get(UserRecord, user_id)
        if user is None:
            raise ParticipantNotFoundError(user_id)
        query = (
            select(
                ChurchMinistryRecord.id,
                MinistryTypeRecord.name,
                ChurchRecord.name.label("church_name"),
                MinistryMembershipRecord.access_level,
            )
            .select_from(ChurchMinistryRecord)
            .join(
                MinistryTypeRecord, MinistryTypeRecord.id == ChurchMinistryRecord.ministry_type_id
            )
            .join(ChurchRecord, ChurchRecord.id == ChurchMinistryRecord.church_id)
            .outerjoin(
                MinistryMembershipRecord,
                (MinistryMembershipRecord.church_ministry_id == ChurchMinistryRecord.id)
                & (MinistryMembershipRecord.user_id == user_id),
            )
        )
        if user.system_role != "developer":
            query = query.where(MinistryMembershipRecord.user_id == user_id)
        rows = await self.session.execute(query.order_by(ChurchMinistryRecord.id))
        ministries = []
        for row in rows:
            access = "developer" if user.system_role == "developer" else row.access_level
            ministries.append(
                MinistrySummary(row.id, row.name, row.church_name, access, permissions_for(access))
            )
        images = await self.session.execute(
            select(ProfileImageRecord.kind, ProfileImageRecord.updated_at).where(
                ProfileImageRecord.user_id == user_id
            )
        )
        urls = {kind: profile_image_url(user_id, kind, updated_at) for kind, updated_at in images}
        return Profile(
            user.id,
            user.name,
            user.surname,
            user.birthday_date,
            ministries,
            avatar_url=urls.get("avatar"),
            cover_url=urls.get("cover"),
        )

    async def members(self, ministry_id: int) -> list[Member]:
        rows = await self.session.execute(
            select(UserRecord, MinistryMembershipRecord)
            .join(MinistryMembershipRecord, MinistryMembershipRecord.user_id == UserRecord.id)
            .where(MinistryMembershipRecord.church_ministry_id == ministry_id)
            .order_by(UserRecord.name)
        )
        role_rows = await self.session.execute(
            select(
                MinistryMembershipRecord.user_id,
                MinistryRoleRecord,
                UserMinistryRoleRecord.id,
                UserMinistryRoleRecord.allowed_event_kinds,
            )
            .select_from(MinistryMembershipRecord)
            .join(
                UserMinistryRoleRecord,
                UserMinistryRoleRecord.ministry_membership_id == MinistryMembershipRecord.id,
            )
            .join(
                MinistryRoleRecord, MinistryRoleRecord.id == UserMinistryRoleRecord.ministry_role_id
            )
            .where(MinistryMembershipRecord.church_ministry_id == ministry_id)
        )
        roles: dict[int, list[MemberRole]] = {}
        for user_id, role, user_role_id, allowed_kinds in role_rows:
            roles.setdefault(user_id, []).append(
                MemberRole(role.id, role.name, user_role_id, allowed_kinds)
            )
        push_rows = await self.session.execute(
            select(PushSubscriptionRecord.user_id, func.max(PushSubscriptionRecord.checked_at))
            .where(PushSubscriptionRecord.enabled.is_(True))
            .group_by(PushSubscriptionRecord.user_id)
        )
        push_checks = {user_id: checked_at for user_id, checked_at in push_rows}
        people = list(rows)
        avatars = await self.session.execute(
            select(ProfileImageRecord.user_id, ProfileImageRecord.updated_at).where(
                ProfileImageRecord.kind == "avatar",
                ProfileImageRecord.user_id.in_(user.id for user, membership in people),
            )
        )
        avatar_urls = {
            user_id: profile_image_url(user_id, "avatar", updated_at)
            for user_id, updated_at in avatars
        }
        return [
            Member(
                user.id,
                user.name,
                user.surname,
                membership.access_level,
                roles.get(user.id, []),
                (
                    "needs_check"
                    if push_checks[user.id].replace(tzinfo=UTC)
                    < datetime.now(UTC) - timedelta(days=30)
                    else "enabled"
                )
                if user.id in push_checks
                else "needs_setup",
                push_checks.get(user.id),
                avatar_urls.get(user.id),
            )
            for user, membership in people
        ]
