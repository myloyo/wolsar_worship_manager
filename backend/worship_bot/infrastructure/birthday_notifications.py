from datetime import date, datetime

from sqlalchemy import Select, and_, extract, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from worship_bot.domain.calendar_dates import SERVICE_TIMEZONE
from worship_bot.infrastructure.models import (
    MinistryMembershipRecord,
    NotificationJobRecord,
    UserRecord,
)

BIRTHDAY_HOUR = 9


def birthday_on(day: date) -> ColumnElement[bool]:
    return and_(
        UserRecord.birthday_date <= day,
        extract("month", UserRecord.birthday_date) == day.month,
        extract("day", UserRecord.birthday_date) == day.day,
    )


def teammates_of(user_id: int) -> Select[int]:
    ministries = select(MinistryMembershipRecord.church_ministry_id).where(
        MinistryMembershipRecord.user_id == user_id
    )
    return select(MinistryMembershipRecord.user_id).where(
        MinistryMembershipRecord.church_ministry_id.in_(ministries)
    )


async def queue_birthdays(session: AsyncSession, now: datetime) -> None:
    local_now = now.astimezone(SERVICE_TIMEZONE)
    if local_now.hour < BIRTHDAY_HOUR:
        return
    today = local_now.date()
    celebrants = list(
        await session.scalars(
            select(UserRecord.id)
            .where(birthday_on(today))
            .with_for_update(of=UserRecord, key_share=True, skip_locked=True)
        )
    )
    if not celebrants:
        return
    prefix = f"birthday:{today}:"
    queued_keys = set(
        await session.scalars(
            select(NotificationJobRecord.deduplication_key).where(
                NotificationJobRecord.deduplication_key.startswith(prefix)
            )
        )
    )
    for celebrant_id in celebrants:
        recipients = set(await session.scalars(teammates_of(celebrant_id).distinct()))
        recipients.add(celebrant_id)
        for recipient_id in recipients:
            key = f"{prefix}{celebrant_id}:{recipient_id}"
            if key not in queued_keys:
                session.add(
                    NotificationJobRecord(
                        user_id=recipient_id,
                        notification_type="birthday",
                        scheduled_at=now,
                        payload={"birthday_user_id": celebrant_id},
                        deduplication_key=key,
                    )
                )


async def birthday_push_message(
    session: AsyncSession, job: NotificationJobRecord, today: date
) -> dict[str, str] | None:
    celebrant_id = job.payload.get("birthday_user_id")
    if not isinstance(celebrant_id, int):
        return None
    own_birthday = celebrant_id == job.user_id
    query = select(UserRecord.name, UserRecord.surname).where(
        UserRecord.id == celebrant_id, birthday_on(today)
    )
    if not own_birthday:
        query = query.where(
            teammates_of(celebrant_id)
            .where(MinistryMembershipRecord.user_id == job.user_id)
            .exists()
        )
    celebrant = (await session.execute(query)).one_or_none()
    if celebrant is None:
        return None
    if own_birthday:
        title = "С днём рождения!"
        body = "Спасибо за твоё служение и вклад в жизнь церкви. Пусть сегодня будет много радости!"
    else:
        title = "День рождения в команде"
        body = f"{celebrant.name} {celebrant.surname} сегодня празднует день рождения. Поздравь!"
    return {"title": title, "body": body, "url": "/schedule", "tag": f"birthday-{job.id}"}
