from datetime import UTC, datetime, time
from uuid import uuid4

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from worship_bot.api.routers.portal import CurrentUser, Session, require_portal_permission
from worship_bot.api.schemas import EventRoleSlotCreate
from worship_bot.api.template_schemas import (
    EventTemplateData,
    EventTemplateRead,
    TemplateMonthCreate,
    TemplateMonthCreated,
)
from worship_bot.application.commands import EventRoleSlotRequest, NewEventSeries
from worship_bot.application.services import EventCalendarService
from worship_bot.domain.calendar_dates import SERVICE_TIMEZONE, month_bounds
from worship_bot.domain.event_kinds import infer_event_kind
from worship_bot.infrastructure.models import ChurchMinistryRecord, EventRecord, EventTemplateRecord
from worship_bot.infrastructure.repositories.event_preferences import require_role_eligible
from worship_bot.infrastructure.repositories.events import SqlEventCalendarRepository

router = APIRouter(prefix="/portal/ministries/{ministry_id}/templates", tags=["event templates"])


async def require_template_permission(
    session: Session, user_id: int, ministry_id: int, permission: str
) -> None:
    await require_portal_permission(session, user_id, ministry_id, permission)
    if await session.get(ChurchMinistryRecord, ministry_id) is None:
        raise HTTPException(404, "Служение не найдено")


async def validate_template(payload: EventTemplateData, ministry_id: int, session: Session) -> None:
    try:
        await EventCalendarService(SqlEventCalendarRepository(session)).validate_role_slots(
            ministry_id,
            template_slots(payload),
        )
        kind = payload.event_kind or infer_event_kind(payload.name)
        role_ids = sorted(
            {
                slot.user_ministry_role_id
                for slot in payload.role_slots
                if slot.user_ministry_role_id is not None
            }
        )
        for role_id in role_ids:
            await require_role_eligible(session, role_id, kind)
    except (ValueError, LookupError) as error:
        raise HTTPException(422, str(error)) from error


def template_slots(template: EventTemplateData) -> tuple[EventRoleSlotRequest, ...]:
    return tuple(
        EventRoleSlotRequest(slot.ministry_role_id, slot.slot_number, slot.user_ministry_role_id)
        for slot in template.role_slots
    )


async def read_template(
    row: EventTemplateRecord, service: EventCalendarService
) -> EventTemplateRead:
    template = EventTemplateRead.model_validate({"id": row.id, **row.details})
    slots = await service.complete_role_slots(row.church_ministry_id, template_slots(template))
    template.role_slots = [EventRoleSlotCreate(**vars(slot)) for slot in slots]
    return template


@router.get("", response_model=list[EventTemplateRead])
async def list_templates(
    ministry_id: int, user_id: CurrentUser, session: Session
) -> list[EventTemplateRead]:
    await require_template_permission(session, user_id, ministry_id, "view_schedule")
    rows = await session.scalars(
        select(EventTemplateRecord)
        .where(EventTemplateRecord.church_ministry_id == ministry_id)
        .order_by(EventTemplateRecord.created_at)
    )
    service = EventCalendarService(SqlEventCalendarRepository(session))
    return [await read_template(row, service) for row in rows]


@router.get("/default-slots", response_model=list[EventRoleSlotCreate])
async def default_slots(
    ministry_id: int, user_id: CurrentUser, session: Session
) -> list[EventRoleSlotCreate]:
    await require_template_permission(session, user_id, ministry_id, "view_schedule")
    slots = await SqlEventCalendarRepository(session).default_role_slots(ministry_id)
    return [EventRoleSlotCreate(**vars(slot)) for slot in slots]


@router.post("", response_model=EventTemplateRead, status_code=201)
async def create_template(
    ministry_id: int, payload: EventTemplateData, user_id: CurrentUser, session: Session
) -> EventTemplateRead:
    await require_template_permission(session, user_id, ministry_id, "manage_members")
    await validate_template(payload, ministry_id, session)
    record = EventTemplateRecord(
        id=str(uuid4()), church_ministry_id=ministry_id, details=payload.model_dump(mode="json")
    )
    session.add(record)
    await session.commit()
    return await read_template(record, EventCalendarService(SqlEventCalendarRepository(session)))


@router.post("/month", response_model=TemplateMonthCreated, status_code=201)
async def create_template_month(
    ministry_id: int, payload: TemplateMonthCreate, user_id: CurrentUser, session: Session
) -> TemplateMonthCreated:
    await require_template_permission(session, user_id, ministry_id, "manage_events")
    repository = SqlEventCalendarRepository(session)
    if not await repository.lock_ministry(ministry_id):
        raise HTTPException(404, "Служение не найдено")
    try:
        previous, start, end = month_bounds(payload.month)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error
    template_ids = {item.template_id for item in payload.templates}
    rows = await session.scalars(
        select(EventTemplateRecord).where(
            EventTemplateRecord.church_ministry_id == ministry_id,
            EventTemplateRecord.id.in_(template_ids),
        )
    )
    templates = {row.id: EventTemplateData.model_validate(row.details) for row in rows}
    if templates.keys() != template_ids:
        raise HTTPException(404, "Шаблон не найден в этой команде")
    existing = await session.execute(
        select(EventRecord.event_name, EventRecord.event_date).where(
            EventRecord.church_ministry_id == ministry_id,
            EventRecord.event_date >= start.astimezone(UTC),
            EventRecord.event_date < end.astimezone(UTC),
        )
    )
    scheduled = {
        (name.casefold(), starts.replace(tzinfo=UTC) if starts.tzinfo is None else starts)
        for name, starts in existing
    }
    service = EventCalendarService(repository)
    created = skipped = 0
    for selection in payload.templates:
        template = templates[selection.template_id]
        if template.start_time is None:
            raise HTTPException(422, f"Укажите время в шаблоне «{template.name}»")
        selected_time = time.fromisoformat(template.start_time)
        dates: list[datetime] = []
        for day in sorted(set(selection.dates)):
            if not start.date() <= day < end.date():
                raise HTTPException(422, "Все даты должны быть в выбранном месяце")
            starts = datetime.combine(day, selected_time, SERVICE_TIMEZONE).astimezone(UTC)
            key = (template.name.casefold(), starts)
            if key in scheduled:
                skipped += 1
                continue
            if starts <= datetime.now(UTC):
                raise HTTPException(422, "Дата и время события должны быть в будущем")
            dates.append(starts)
            scheduled.add(key)
        if not dates:
            continue
        series = NewEventSeries(
            church_ministry_id=ministry_id,
            event_name=template.name,
            starts_at=dates[0],
            timezone=SERVICE_TIMEZONE.key,
            recurrence_rule=None,
            repeats_until=None,
            additional_info=template.additional_info,
            song_ids=(),
            role_slots=template_slots(template),
            rehearsal_offset_minutes=template.rehearsal_offset_minutes,
            reminders_enabled=template.reminders_enabled,
            event_kind=template.event_kind,
        )
        try:
            prepared = await service.prepare_series(series)
            await repository.stage_event_series(prepared, tuple(dates))
        except (ValueError, LookupError) as error:
            raise HTTPException(422, f"Шаблон «{template.name}»: {error}") from error
        created += len(dates)
    await session.commit()
    return TemplateMonthCreated(created=created, skipped=skipped)


@router.put("/{template_id}", response_model=EventTemplateRead)
async def update_template(
    ministry_id: int,
    template_id: str,
    payload: EventTemplateData,
    user_id: CurrentUser,
    session: Session,
) -> EventTemplateRead:
    await require_template_permission(session, user_id, ministry_id, "manage_members")
    record = await session.scalar(
        select(EventTemplateRecord).where(
            EventTemplateRecord.id == template_id,
            EventTemplateRecord.church_ministry_id == ministry_id,
        )
    )
    if record is None:
        raise HTTPException(404, "Шаблон не найден")
    await validate_template(payload, ministry_id, session)
    record.details = payload.model_dump(mode="json")
    await session.commit()
    return await read_template(record, EventCalendarService(SqlEventCalendarRepository(session)))


@router.delete("/{template_id}", status_code=204)
async def delete_template(
    ministry_id: int, template_id: str, user_id: CurrentUser, session: Session
) -> None:
    await require_template_permission(session, user_id, ministry_id, "manage_members")
    record = await session.scalar(
        select(EventTemplateRecord).where(
            EventTemplateRecord.id == template_id,
            EventTemplateRecord.church_ministry_id == ministry_id,
        )
    )
    if record is None:
        raise HTTPException(404, "Шаблон не найден")
    await session.delete(record)
    await session.commit()
