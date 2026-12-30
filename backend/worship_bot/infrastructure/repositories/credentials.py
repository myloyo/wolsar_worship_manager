import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from worship_bot.application.exceptions import AccessDeniedError
from worship_bot.infrastructure.models import (
    ChurchMembershipRecord,
    MinistryMembershipRecord,
    PasswordResetRecord,
    UserRecord,
    WebCredentialRecord,
)
from worship_bot.infrastructure.repositories.ministries import SqlMinistryRepository


async def lock_user(session: AsyncSession, user_id: int) -> UserRecord | None:
    return await session.scalar(
        select(UserRecord)
        .where(UserRecord.id == user_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


async def require_member_recovery_permission(
    session: AsyncSession, actor_id: int, ministry_id: int, target: UserRecord
) -> None:
    access = await SqlMinistryRepository(session).access_level(actor_id, ministry_id)
    if access not in {"admin", "developer"}:
        raise AccessDeniedError("Ссылку может выдать администратор команды")
    membership = await session.scalar(
        select(MinistryMembershipRecord.id).where(
            MinistryMembershipRecord.church_ministry_id == ministry_id,
            MinistryMembershipRecord.user_id == target.id,
        )
    )
    if membership is None:
        raise LookupError("Участник не найден в этой команде")
    if access == "developer":
        return
    church_admin = await session.scalar(
        select(ChurchMembershipRecord.id)
        .where(
            ChurchMembershipRecord.user_id == target.id,
            ChurchMembershipRecord.access_level != "member",
        )
        .limit(1)
    )
    team_manager = await session.scalar(
        select(MinistryMembershipRecord.id)
        .where(
            MinistryMembershipRecord.user_id == target.id,
            MinistryMembershipRecord.access_level != "member",
        )
        .limit(1)
    )
    if target.system_role != "member" or church_admin or team_manager:
        raise AccessDeniedError("Для этого аккаунта ссылку может выдать администратор сайта")


async def issue_password_reset(
    session: AsyncSession,
    user_id: int,
    web_url: str,
    *,
    actor_id: int | None = None,
    ministry_id: int | None = None,
) -> tuple[str, datetime]:
    user = await lock_user(session, user_id)
    if user is None:
        raise LookupError("Пользователь не найден")
    if actor_id is not None and ministry_id is not None:
        await require_member_recovery_permission(session, actor_id, ministry_id, user)
    code = secrets.token_urlsafe(32)
    expires = datetime.now(UTC) + timedelta(hours=1)
    record = await session.get(PasswordResetRecord, user_id)
    if record is None:
        record = PasswordResetRecord(user_id=user_id)
        session.add(record)
    record.code_hash = hashlib.sha256(code.encode()).hexdigest()
    record.expires_at = expires
    record.issued_by_user_id = actor_id
    record.church_ministry_id = ministry_id
    params = {"reset": code}
    if await session.get(WebCredentialRecord, user_id) is None:
        params["setup"] = "1"
    await session.commit()
    return f"{web_url.rstrip('/')}/#{urlencode(params)}", expires
