from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from worship_bot.application.services.assignment_drafts import (
    Candidate,
    ScheduledDuty,
    VacantSlot,
    recommend_assignments,
)
from worship_bot.domain.event_kinds import role_allows_event
from worship_bot.domain.notifications import assignment_revision
from worship_bot.infrastructure.models import (
    EventRecord,
    EventRoleSlotRecord,
    MinistryMembershipRecord,
    MinistryRoleRecord,
    UserMinistryRoleRecord,
    UserRecord,
)
from worship_bot.infrastructure.notification_queue import queue_event_reminders
from worship_bot.infrastructure.repositories.assignments import stage_slot_assignment


@dataclass(frozen=True)
class SlotSuggestion:
    event_id: int
    event_name: str
    starts_at: datetime
    slot_id: int
    role_name: str
    slot_number: int
    revision: str
    user_ministry_role_id: int | None
    participant_name: str | None


class SqlAssignmentDraftRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def candidates(
        self,
        ministry_id: int,
        role_ids: set[int] | None = None,
    ) -> list[Candidate]:
        statement = (
            select(UserMinistryRoleRecord, UserRecord.id, UserRecord.name, UserRecord.surname)
            .select_from(UserMinistryRoleRecord)
            .join(
                MinistryMembershipRecord,
                MinistryMembershipRecord.id == UserMinistryRoleRecord.ministry_membership_id,
            )
            .join(UserRecord, UserRecord.id == MinistryMembershipRecord.user_id)
            .join(
                MinistryRoleRecord, MinistryRoleRecord.id == UserMinistryRoleRecord.ministry_role_id
            )
            .where(
                MinistryMembershipRecord.church_ministry_id == ministry_id,
                MinistryRoleRecord.church_ministry_id == ministry_id,
            )
        )
        if role_ids is not None:
            statement = (
                statement.where(UserMinistryRoleRecord.id.in_(role_ids))
                .order_by(UserMinistryRoleRecord.id)
                .with_for_update(of=UserMinistryRoleRecord)
            )
        return [
            Candidate(
                user_id,
                role.id,
                role.ministry_role_id,
                role.allowed_event_kinds,
                f"{name} {surname}",
            )
            for role, user_id, name, surname in await self.session.execute(statement)
        ]

    async def duties(
        self, user_ids: set[int], start: datetime, end: datetime
    ) -> list[ScheduledDuty]:
        if not user_ids:
            return []
        rows = await self.session.execute(
            select(
                MinistryMembershipRecord.user_id,
                EventRecord.id,
                EventRecord.event_date,
                EventRecord.church_ministry_id,
            )
            .select_from(EventRoleSlotRecord)
            .join(EventRecord, EventRecord.id == EventRoleSlotRecord.event_id)
            .join(
                UserMinistryRoleRecord,
                UserMinistryRoleRecord.id == EventRoleSlotRecord.user_ministry_role_id,
            )
            .join(
                MinistryMembershipRecord,
                MinistryMembershipRecord.id == UserMinistryRoleRecord.ministry_membership_id,
            )
            .where(
                MinistryMembershipRecord.user_id.in_(user_ids),
                EventRecord.event_date >= start.astimezone(UTC),
                EventRecord.event_date < end.astimezone(UTC),
                EventRoleSlotRecord.confirmation_status != "declined",
            )
            .distinct()
        )
        return [
            ScheduledDuty(user_id, event_id, date.replace(tzinfo=date.tzinfo or UTC), ministry_id)
            for user_id, event_id, date, ministry_id in rows
        ]

    async def preview(
        self, ministry_id: int, previous: datetime, start: datetime, end: datetime
    ) -> list[SlotSuggestion]:
        rows = (
            await self.session.execute(
                select(EventRecord, EventRoleSlotRecord, MinistryRoleRecord.name)
                .join(EventRoleSlotRecord, EventRoleSlotRecord.event_id == EventRecord.id)
                .join(
                    MinistryRoleRecord,
                    MinistryRoleRecord.id == EventRoleSlotRecord.ministry_role_id,
                )
                .where(
                    EventRecord.church_ministry_id == ministry_id,
                    EventRecord.event_date >= max(start.astimezone(UTC), datetime.now(UTC)),
                    EventRecord.event_date < end.astimezone(UTC),
                    EventRoleSlotRecord.user_ministry_role_id.is_(None),
                )
                .order_by(EventRecord.event_date, EventRecord.id, EventRoleSlotRecord.id)
            )
        ).all()
        vacancies = [
            VacantSlot(
                slot.id,
                event.id,
                event.event_date.replace(tzinfo=event.event_date.tzinfo or UTC),
                slot.ministry_role_id,
                event.event_kind,
            )
            for event, slot, role_name in rows
        ]
        if not vacancies:
            return []
        candidates = await self.candidates(ministry_id)
        duties = await self.duties({candidate.user_id for candidate in candidates}, previous, end)
        proposals = recommend_assignments(ministry_id, start, vacancies, candidates, duties)
        result = []
        for event, slot, role_name in rows:
            candidate = proposals.get(slot.id)
            result.append(
                SlotSuggestion(
                    event.id,
                    event.event_name,
                    event.event_date.replace(tzinfo=event.event_date.tzinfo or UTC),
                    slot.id,
                    role_name,
                    slot.slot_number,
                    assignment_revision(slot.updated_at),
                    candidate.user_role_id if candidate else None,
                    candidate.name if candidate else None,
                )
            )
        return result

    async def apply(
        self,
        ministry_id: int,
        start: datetime,
        end: datetime,
        selections: dict[int, tuple[int, str]],
    ) -> int:
        conflict = ValueError("Расписание или состав изменились. Сформируйте черновик заново")
        requested_times = await self.session.scalars(
            select(EventRecord.event_date)
            .join(EventRoleSlotRecord)
            .where(
                EventRecord.church_ministry_id == ministry_id,
                EventRoleSlotRecord.id.in_(selections),
            )
            .distinct()
        )
        # Serialize changes to events starting at the same time, including in other teams.
        await self.session.execute(
            select(EventRecord.id)
            .where(EventRecord.event_date.in_(requested_times))
            .order_by(EventRecord.id)
            .with_for_update()
        )
        rows = (
            await self.session.execute(
                select(EventRecord, EventRoleSlotRecord)
                .join(EventRoleSlotRecord)
                .where(
                    EventRecord.church_ministry_id == ministry_id,
                    EventRoleSlotRecord.id.in_(selections),
                )
                .order_by(EventRoleSlotRecord.id)
                .with_for_update(of=EventRoleSlotRecord)
            )
        ).all()
        if len(rows) != len(selections):
            raise conflict
        candidates = await self.candidates(
            ministry_id, {role_id for role_id, revision in selections.values()}
        )
        by_role = {candidate.user_role_id: candidate for candidate in candidates}
        duties = await self.duties({candidate.user_id for candidate in candidates}, start, end)
        busy = {(duty.user_id, duty.starts_at) for duty in duties}
        events = set()
        now = datetime.now(UTC)
        for event, slot in rows:
            role_id, revision = selections[slot.id]
            candidate = by_role.get(role_id)
            starts = event.event_date.replace(tzinfo=event.event_date.tzinfo or UTC)
            if (
                not start <= starts < end
                or starts <= now
                or slot.user_ministry_role_id is not None
                or assignment_revision(slot.updated_at) != revision
                or candidate is None
                or candidate.ministry_role_id != slot.ministry_role_id
                or not role_allows_event(candidate.allowed_event_kinds, event.event_kind)
                or (candidate.user_id, starts) in busy
            ):
                raise conflict
            busy.add((candidate.user_id, starts))
            events.add(event.id)
            await stage_slot_assignment(self.session, slot, event, role_id)
        await self.session.flush()
        for event_id in sorted(events):
            await queue_event_reminders(self.session, event_id)
        await self.session.commit()
        return len(selections)
