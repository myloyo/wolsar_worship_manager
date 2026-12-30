import asyncio
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Response, UploadFile
from sqlalchemy import select

from worship_bot.api.routers.portal import CurrentUser, Session
from worship_bot.domain.portal import Profile
from worship_bot.infrastructure.models import (
    MinistryMembershipRecord,
    ProfileImageRecord,
    UserRecord,
)
from worship_bot.infrastructure.profile_images import MAX_PROFILE_IMAGE_BYTES, resize_profile_image
from worship_bot.infrastructure.repositories.credentials import lock_user
from worship_bot.infrastructure.repositories.portal import SqlPortalRepository

router = APIRouter(prefix="/portal", tags=["profile images"])
ImageKind = Literal["avatar", "cover"]


@router.put("/me/images/{kind}", response_model=Profile)
async def upload_profile_image(
    kind: ImageKind, file: UploadFile, user_id: CurrentUser, session: Session
) -> Profile:
    content = await file.read(MAX_PROFILE_IMAGE_BYTES + 1)
    if len(content) > MAX_PROFILE_IMAGE_BYTES:
        raise HTTPException(413, "Изображение должно занимать до 8 МБ")
    try:
        content = await asyncio.to_thread(resize_profile_image, content, kind)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    if await lock_user(session, user_id) is None:
        raise HTTPException(401, "Войдите в аккаунт заново")
    image = await session.get(ProfileImageRecord, (user_id, kind))
    if image is None:
        image = ProfileImageRecord(user_id=user_id, kind=kind)
        session.add(image)
    image.content = content
    image.updated_at = datetime.now(UTC)
    await session.commit()
    return await SqlPortalRepository(session).profile(user_id)


@router.delete("/me/images/{kind}", response_model=Profile)
async def remove_profile_image(kind: ImageKind, user_id: CurrentUser, session: Session) -> Profile:
    if await lock_user(session, user_id) is None:
        raise HTTPException(401, "Войдите в аккаунт заново")
    image = await session.get(ProfileImageRecord, (user_id, kind))
    if image is not None:
        await session.delete(image)
    await session.commit()
    return await SqlPortalRepository(session).profile(user_id)


@router.get("/users/{owner_id}/images/{kind}")
async def profile_image(
    owner_id: int, kind: ImageKind, user_id: CurrentUser, session: Session
) -> Response:
    if owner_id != user_id:
        system_role = await session.scalar(
            select(UserRecord.system_role).where(UserRecord.id == user_id)
        )
        shared_team = await session.scalar(
            select(MinistryMembershipRecord.id)
            .where(
                MinistryMembershipRecord.user_id == owner_id,
                MinistryMembershipRecord.church_ministry_id.in_(
                    select(MinistryMembershipRecord.church_ministry_id).where(
                        MinistryMembershipRecord.user_id == user_id
                    )
                ),
            )
            .limit(1)
        )
        if system_role != "developer" and shared_team is None:
            raise HTTPException(404, "Изображение не найдено")
    image = await session.get(ProfileImageRecord, (owner_id, kind))
    if image is None:
        raise HTTPException(404, "Изображение не найдено")
    return Response(
        image.content,
        media_type="image/webp",
        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"},
    )
