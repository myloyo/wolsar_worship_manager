from collections import Counter, defaultdict, deque
from dataclasses import dataclass
from datetime import datetime
from itertools import groupby

from worship_bot.domain.event_kinds import role_allows_event


@dataclass(frozen=True)
class Candidate:
    user_id: int
    user_role_id: int
    ministry_role_id: int
    allowed_event_kinds: list[str]
    name: str


@dataclass(frozen=True)
class VacantSlot:
    slot_id: int
    event_id: int
    starts_at: datetime
    ministry_role_id: int
    event_kind: str


@dataclass(frozen=True)
class ScheduledDuty:
    user_id: int
    event_id: int
    starts_at: datetime
    ministry_id: int | None


def fill_slot(
    slot_id: int,
    choices: dict[int, list[Candidate]],
    proposals: dict[int, Candidate],
    assigned_slots: dict[int, int],
) -> None:
    queue = deque([slot_id])
    parents: dict[int, tuple[int, Candidate] | None] = {slot_id: None}
    while queue:
        current = queue.popleft()
        for candidate in choices[current]:
            occupied = assigned_slots.get(candidate.user_id)
            if occupied is None:
                # Move earlier proposals only when that makes room for another participant.
                destination = current
                while True:
                    assigned_slots[candidate.user_id] = destination
                    proposals[destination] = candidate
                    parent = parents[destination]
                    if parent is None:
                        return
                    destination, candidate = parent
            elif occupied not in parents:
                parents[occupied] = (current, candidate)
                queue.append(occupied)


def recommend_assignments(
    ministry_id: int,
    month_start: datetime,
    slots: list[VacantSlot],
    candidates: list[Candidate],
    duties: list[ScheduledDuty],
) -> dict[int, Candidate]:
    candidates_by_role: dict[int, list[Candidate]] = defaultdict(list)
    for candidate in candidates:
        candidates_by_role[candidate.ministry_role_id].append(candidate)

    busy: dict[datetime, set[int]] = defaultdict(set)
    last_dates: dict[int, list[datetime]] = defaultdict(list)
    previous_load: Counter[int] = Counter()
    current_load: Counter[int] = Counter()
    seen: set[tuple[int, int]] = set()
    for duty in duties:
        busy[duty.starts_at].add(duty.user_id)
        key = (duty.user_id, duty.event_id)
        if duty.ministry_id != ministry_id or key in seen:
            continue
        seen.add(key)
        workload = previous_load if duty.starts_at < month_start else current_load
        workload[duty.user_id] += 1
        last_dates[duty.user_id].append(duty.starts_at)

    def priority(candidate: Candidate, starts_at: datetime) -> tuple[int, int, float, int]:
        user_id = candidate.user_id
        last = max(
            (date.timestamp() for date in last_dates[user_id] if date < starts_at),
            default=float("-inf"),
        )
        return current_load[user_id], previous_load[user_id], last, user_id

    proposed: dict[int, Candidate] = {}
    ordered = sorted(slots, key=lambda slot: (slot.starts_at, slot.event_id, slot.slot_id))
    for starts_at, group in groupby(ordered, key=lambda slot: slot.starts_at):
        choices = {
            slot.slot_id: sorted(
                (
                    candidate
                    for candidate in candidates_by_role[slot.ministry_role_id]
                    if candidate.user_id not in busy[starts_at]
                    and role_allows_event(candidate.allowed_event_kinds, slot.event_kind)
                ),
                key=lambda candidate: priority(candidate, starts_at),
            )
            for slot in group
        }
        assigned_slots: dict[int, int] = {}
        for slot_id in sorted(choices, key=lambda slot_id: (len(choices[slot_id]), slot_id)):
            fill_slot(slot_id, choices, proposed, assigned_slots)
        for user_id in assigned_slots:
            current_load[user_id] += 1
            last_dates[user_id].append(starts_at)
    return proposed
