import asyncio
import hashlib
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, HTTPException, Response
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from worship_bot.api.credential_schemas import (
    CredentialsRead,
    CredentialsUpdate,
    PasswordLogin,
    PasswordReset,
    PasswordResetLink,
    SiteRegistration,
)
from worship_bot.api.routers.portal import Configuration, CurrentUser, Session
from worship_bot.api.security import set_session_cookie
from worship_bot.application.exceptions import AccessDeniedError
from worship_bot.infrastructure.models import (
    ConsentAcceptanceRecord,
    PasswordResetRecord,
    UserRecord,
    WebCredentialRecord,
)
from worship_bot.infrastructure.passwords import hash_password, verify_password
from worship_bot.infrastructure.repositories.credentials import (
    issue_password_reset,
    lock_user,
    require_member_recovery_permission,
)

router = APIRouter(prefix="/auth", tags=["web login"])
recovery_router = APIRouter(tags=["web login"])


@router.get("/credentials", response_model=CredentialsRead)
async def credentials(user_id: CurrentUser, session: Session) -> CredentialsRead:
    record = await session.get(WebCredentialRecord, user_id)
    return CredentialsRead(login=record.login if record else None, has_password=record is not None)


@router.put("/credentials", response_model=CredentialsRead)
async def set_credentials(
    payload: CredentialsUpdate,
    user_id: CurrentUser,
    session: Session,
    settings: Configuration,
    response: Response,
) -> CredentialsRead:
    user = await lock_user(session, user_id)
    if user is None:
        raise HTTPException(401, "Войдите в аккаунт заново")
    record = await session.get(WebCredentialRecord, user_id)
    if record is not None:
        current = payload.current_password.get_secret_value() if payload.current_password else ""
        if not await asyncio.to_thread(verify_password, current, record.password_hash):
            raise HTTPException(403, "Текущий пароль указан неверно")
    hashed = await asyncio.to_thread(hash_password, payload.password.get_secret_value())
    await session.execute(delete(PasswordResetRecord).where(PasswordResetRecord.user_id == user_id))
    if record is None:
        record = WebCredentialRecord(user_id=user_id, login=payload.login, password_hash=hashed)
        session.add(record)
    else:
        record.login, record.password_hash = payload.login, hashed
        record.failed_attempts, record.locked_until = 0, None
    user.auth_version += 1
    await commit_credentials(session)
    set_session_cookie(response, user_id, settings, user.auth_version)
    return CredentialsRead(login=record.login, has_password=True)


@router.post("/login")
async def password_login(
    payload: PasswordLogin,
    session: Session,
    settings: Configuration,
    response: Response,
) -> dict[str, str]:
    user_id = await session.scalar(
        select(WebCredentialRecord.user_id).where(WebCredentialRecord.login == payload.login)
    )
    user = await lock_user(session, user_id) if user_id is not None else None
    record = await session.get(WebCredentialRecord, user.id) if user else None
    if record is not None and record.login != payload.login:
        record = None
    now = datetime.now(UTC)
    if record is not None and record.locked_until is not None:
        if record.locked_until.replace(tzinfo=UTC) > now:
            raise HTTPException(429, "Слишком много попыток. Повторите вход через 5 минут")
        record.failed_attempts, record.locked_until = 0, None
    valid = await asyncio.to_thread(
        verify_password,
        payload.password.get_secret_value(),
        record.password_hash if record else None,
    )
    if not valid or record is None or user is None:
        if record is not None:
            record.failed_attempts += 1
            if record.failed_attempts >= 5:
                record.locked_until = now + timedelta(minutes=5)
            await session.commit()
        raise HTTPException(401, "Неверный логин или пароль")
    record.failed_attempts, record.locked_until = 0, None
    await session.commit()
    set_session_cookie(response, user.id, settings, user.auth_version)
    return {"status": "authenticated"}


@router.post("/register", status_code=201)
async def register(
    payload: SiteRegistration, session: Session, settings: Configuration, response: Response
) -> dict[str, str]:
    hashed = await asyncio.to_thread(hash_password, payload.password.get_secret_value())
    user = UserRecord(
        name=payload.name,
        surname=payload.surname,
        church_id=None,
        consent_approved=True,
        system_role="member",
    )
    session.add(user)
    try:
        await session.flush()
        session.add(WebCredentialRecord(user_id=user.id, login=payload.login, password_hash=hashed))
        session.add(
            ConsentAcceptanceRecord(
                user_id=user.id,
                provider="web",
                policy_version=settings.registration_consent_version,
            )
        )
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(409, "Этот логин уже занят") from error
    set_session_cookie(response, user.id, settings)
    return {"status": "registered"}


async def commit_credentials(session: Session) -> None:
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(409, "Этот логин уже занят") from error


@recovery_router.post(
    "/portal/ministries/{ministry_id}/members/{member_id}/password-reset",
    response_model=PasswordResetLink,
)
async def create_password_reset(
    ministry_id: int,
    member_id: int,
    user_id: CurrentUser,
    session: Session,
    settings: Configuration,
    response: Response,
) -> PasswordResetLink:
    try:
        url, expires = await issue_password_reset(
            session, member_id, settings.web_url, actor_id=user_id, ministry_id=ministry_id
        )
    except AccessDeniedError as error:
        raise HTTPException(403, str(error)) from error
    except LookupError as error:
        raise HTTPException(404, str(error)) from error
    response.headers["Cache-Control"] = "no-store"
    return PasswordResetLink(url=url, expires_at=expires)


@router.post("/reset-password")
async def reset_password(
    payload: PasswordReset, session: Session, settings: Configuration, response: Response
) -> dict[str, str]:
    code_hash = hashlib.sha256(payload.code.get_secret_value().encode()).hexdigest()
    user_id = await session.scalar(
        select(PasswordResetRecord.user_id).where(PasswordResetRecord.code_hash == code_hash)
    )
    user = await lock_user(session, user_id) if user_id is not None else None
    reset = await session.get(PasswordResetRecord, user.id) if user is not None else None
    invalid = HTTPException(400, "Ссылка устарела или уже использована")
    if (
        user is None
        or reset is None
        or reset.code_hash != code_hash
        or reset.expires_at.replace(tzinfo=UTC) <= datetime.now(UTC)
    ):
        raise invalid
    if reset.issued_by_user_id is not None and reset.church_ministry_id is not None:
        try:
            await require_member_recovery_permission(
                session, reset.issued_by_user_id, reset.church_ministry_id, user
            )
        except (AccessDeniedError, LookupError) as error:
            raise invalid from error
    record = await session.get(WebCredentialRecord, user.id)
    if record is None:
        if payload.login is None:
            raise HTTPException(422, "Придумайте логин для входа")
        record = WebCredentialRecord(user_id=user.id, login=payload.login)
        session.add(record)
    record.password_hash = await asyncio.to_thread(
        hash_password, payload.password.get_secret_value()
    )
    record.failed_attempts, record.locked_until = 0, None
    user.auth_version += 1
    await session.delete(reset)
    await commit_credentials(session)
    set_session_cookie(response, user.id, settings, user.auth_version)
    return {"status": "authenticated"}
