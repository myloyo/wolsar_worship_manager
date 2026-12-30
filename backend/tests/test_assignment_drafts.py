from datetime import UTC, datetime, timedelta

from worship_bot.application.services.assignment_drafts import (
    Candidate,
    ScheduledDuty,
    VacantSlot,
    recommend_assignments,
)


def test_flexibly_reassigns_proposals_to_fit_multiple_roles() -> None:
    # Arrange
    month = datetime(2026, 12, 1, tzinfo=UTC)
    starts = month + timedelta(days=5)
    slots = [VacantSlot(role_id, 1, starts, role_id, "sunday") for role_id in range(1, 4)]
    candidates = [
        Candidate(1, 11, 1, [], "First"),
        Candidate(2, 21, 1, [], "Second"),
        Candidate(1, 12, 2, [], "First"),
        Candidate(3, 32, 2, [], "Third"),
        Candidate(1, 13, 3, [], "First"),
        Candidate(3, 33, 3, [], "Third"),
    ]

    # Act
    proposed = recommend_assignments(1, month, slots, candidates, [])

    # Assert
    assert len(proposed) == 3
    assert {candidate.user_id for candidate in proposed.values()} == {1, 2, 3}
    assert proposed[1].user_id == 2


def test_busy_people_and_ineligible_roles_leave_the_slot_vacant() -> None:
    # Arrange
    start = datetime(2026, 12, 1, tzinfo=UTC)
    starts = start + timedelta(days=5)
    slots = [VacantSlot(1, 1, starts, 1, "sunday")]
    candidates = [Candidate(1, 11, 1, [], "Busy"), Candidate(2, 21, 1, ["prayer"], "Prayer")]
    duties = [ScheduledDuty(1, 2, starts, 2)]

    # Act
    proposed = recommend_assignments(1, start, slots, candidates, duties)

    # Assert
    assert not proposed
