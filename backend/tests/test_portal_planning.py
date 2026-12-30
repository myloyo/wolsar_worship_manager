from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from io import BytesIO
from urllib.parse import parse_qs, urlsplit

import pytest
from httpx import ASGITransport, AsyncClient
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from worship_bot.api.security import create_access_token
from worship_bot.application.exceptions import AccessDeniedError
from worship_bot.config import Settings, get_settings
from worship_bot.domain.calendar_dates import SERVICE_TIMEZONE, as_utc
from worship_bot.domain.portal import permissions_for
from worship_bot.infrastructure.database import get_session
from worship_bot.infrastructure.event_notifications import (
    event_notification_enabled,
    event_recipients,
)
from worship_bot.infrastructure.models import (
    Base,
    ChurchMembershipRecord,
    ChurchMinistryRecord,
    ChurchRecord,
    EventNotificationPreferenceRecord,
    EventRecord,
    EventRoleSlotRecord,
    EventSeriesRecord,
    MinistryMembershipRecord,
    MinistryRoleRecord,
    MinistryTypeRecord,
    NotificationJobRecord,
    UserMinistryRoleRecord,
    UserRecord,
)
from worship_bot.infrastructure.notification_queue import queue_event_reminders
from worship_bot.infrastructure.repositories.events import SqlEventCalendarRepository
from worship_bot.infrastructure.repositories.portal import SqlPortalRepository
from worship_bot.main import app


def authenticate(client: AsyncClient, user_id: int) -> None:
    settings = Settings(jwt_secret=SecretStr("test-secret-with-at-least-32-characters"))
    client.cookies.clear()
    client.cookies.set("access_token", create_access_token(user_id, settings), domain="test.local")


@pytest.fixture
def upcoming_month() -> datetime:
    future = datetime.now(SERVICE_TIMEZONE) + timedelta(days=65)
    return future.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


async def test_batch_templates_keep_team_time_and_skip_existing_dates(
    portal_http: AsyncClient, portal_session: AsyncSession, upcoming_month: datetime
) -> None:
    # Arrange
    authenticate(portal_http, 1)
    path = "/api/v1/portal/ministries/1/templates"
    assert (await portal_http.get(path)).json() == []
    template = await portal_http.post(
        path,
        json={
            "name": "Утренняя молитва",
            "start_time": "10:30",
            "event_kind": "prayer",
            "additional_info": "Собираемся у входа",
            "rehearsal_offset_minutes": 30,
            "role_slots": [{"ministry_role_id": 1, "slot_number": 1}],
        },
    )
    assert template.status_code == 201
    dates = [upcoming_month.date(), upcoming_month.date() + timedelta(days=7)]
    payload = {
        "month": upcoming_month.strftime("%Y-%m"),
        "templates": [{"template_id": template.json()["id"], "dates": [str(day) for day in dates]}],
    }

    # Act
    created = await portal_http.post(path + "/month", json=payload)
    replay = await portal_http.post(path + "/month", json=payload)
    events = list(
        await portal_session.scalars(select(EventRecord).order_by(EventRecord.event_date))
    )
    slots = list(await portal_session.scalars(select(EventRoleSlotRecord)))

    # Assert
    assert created.status_code == 201 and created.json() == {"created": 2, "skipped": 0}
    assert replay.status_code == 201 and replay.json() == {"created": 0, "skipped": 2}
    assert len(events) == len(slots) == 2
    for event, date in zip(events, dates, strict=True):
        starts = event.event_date.replace(tzinfo=event.event_date.tzinfo or UTC).astimezone(
            SERVICE_TIMEZONE
        )
        assert starts.date() == date and starts.strftime("%H:%M") == "10:30"
        assert event.event_kind == "prayer" and event.additional_info == "Собираемся у входа"
        assert event.rehearsal_at == event.event_date - timedelta(minutes=30)
    assert all(slot.user_ministry_role_id is None for slot in slots)


async def test_assignment_draft_uses_rotation_and_leaves_existing_assignments(
    portal_http: AsyncClient, portal_session: AsyncSession, upcoming_month: datetime
) -> None:
    # Arrange
    portal_session.add(UserRecord(id=3, name="Another", surname="Singer", church_id=1))
    await portal_session.flush()
    portal_session.add_all(
        [
            ChurchMembershipRecord(id=3, church_id=1, user_id=3),
            MinistryMembershipRecord(id=3, church_ministry_id=1, user_id=3),
        ]
    )
    await portal_session.flush()
    portal_session.add(
        UserMinistryRoleRecord(
            id=2,
            church_membership_id=3,
            ministry_membership_id=3,
            ministry_role_id=1,
            allowed_event_kinds=["sunday"],
        )
    )
    start = upcoming_month.astimezone(UTC)
    events = [
        EventRecord(
            event_name=name,
            event_kind=kind,
            event_date=start + timedelta(days=offset, hours=12),
            church_id=1,
            church_ministry_id=1,
        )
        for name, kind, offset in (
            ("Previous", "sunday", -7),
            ("First", "sunday", 0),
            ("Second", "sunday", 7),
            ("Prayer", "prayer", 14),
        )
    ]
    portal_session.add_all(events)
    await portal_session.flush()
    slots = [EventRoleSlotRecord(event_id=event.id, ministry_role_id=1) for event in events]
    slots[0].user_ministry_role_id = 1
    slots[0].confirmation_status = "confirmed"
    portal_session.add_all(slots)
    await portal_session.commit()
    authenticate(portal_http, 1)
    path = "/api/v1/portal/ministries/1/assignment-draft"
    month = upcoming_month.strftime("%Y-%m")

    # Act
    draft = await portal_http.get(path, params={"month": month})
    assert draft.status_code == 200, draft.text
    proposed = draft.json()
    assert [item["user_ministry_role_id"] for item in proposed] == [2, 1, 1]
    assert slots[1].user_ministry_role_id is None
    assignments = [
        {key: item[key] for key in ("slot_id", "user_ministry_role_id", "revision")}
        for item in proposed
    ]
    applied = await portal_http.put(path, json={"month": month, "assignments": assignments})
    replay = await portal_http.put(path, json={"month": month, "assignments": assignments})

    # Assert
    assert applied.status_code == 200 and applied.json() == {"assigned": 3}
    assert replay.status_code == 409
    assert slots[0].confirmation_status == "confirmed"
    assert slots[1].user_ministry_role_id == 2
    assert slots[1].confirmation_status == "pending"
    jobs = list(await portal_session.scalars(select(NotificationJobRecord)))
    assert len([job for job in jobs if job.notification_type == "assignment"]) == 3


async def test_recovery_link_resets_existing_account_and_revokes_old_sessions(
    portal_http: AsyncClient,
) -> None:
    # Arrange
    authenticate(portal_http, 2)
    credentials = {"login": "member.person", "password": "old-example-password"}
    configured = await portal_http.put("/api/v1/auth/credentials", json=credentials)
    old_token = portal_http.cookies.get("access_token")
    assert configured.status_code == 200 and old_token
    path = "/api/v1/portal/ministries/1/members/2/password-reset"
    denied = await portal_http.post(path)
    authenticate(portal_http, 1)
    link = await portal_http.post(path)
    assert link.status_code == 200, link.text
    code = parse_qs(urlsplit(link.json()["url"]).fragment)["reset"][0]
    payload = {"code": code, "password": "new-example-password"}

    # Act
    portal_http.cookies.clear()
    changed = await portal_http.post("/api/v1/auth/reset-password", json=payload)
    profile = await portal_http.get("/api/v1/portal/me")
    replay = await portal_http.post("/api/v1/auth/reset-password", json=payload)
    stale = await portal_http.get(
        "/api/v1/portal/me", headers={"Authorization": "Bearer " + old_token}
    )
    old_password = await portal_http.post("/api/v1/auth/login", json=credentials)
    new_password = await portal_http.post(
        "/api/v1/auth/login",
        json={
            **credentials,
            "password": payload["password"],
        },
    )

    # Assert
    assert denied.status_code == 403
    assert link.headers["Cache-Control"] == "no-store"
    assert changed.status_code == 200 and profile.json()["id"] == 2
    assert profile.json()["ministries"][0]["id"] == 1
    assert replay.status_code == 400
    assert stale.status_code == old_password.status_code == 401
    assert new_password.status_code == 200


async def test_profile_images_are_validated_and_visible_in_the_team(
    portal_http: AsyncClient, portal_session: AsyncSession
) -> None:
    # Arrange
    portal_session.add(UserRecord(id=3, name="Outside", surname="Member"))
    await portal_session.commit()
    authenticate(portal_http, 2)
    with BytesIO() as data:
        Image.new("RGB", (800, 600), "blue").save(data, format="PNG")
        image = data.getvalue()
    path = "/api/v1/portal/me/images/avatar"

    # Act
    invalid = await portal_http.put(path, files={"file": ("file.png", b"<svg></svg>", "image/png")})
    saved = await portal_http.put(path, files={"file": ("avatar.png", image, "image/png")})
    assert saved.status_code == 200, saved.text
    url = saved.json()["avatar_url"]
    authenticate(portal_http, 1)
    members = await portal_http.get("/api/v1/portal/ministries/1/members")
    shared = await portal_http.get(url)
    authenticate(portal_http, 3)
    blocked = await portal_http.get(url)
    authenticate(portal_http, 2)
    removed = await portal_http.delete(path)

    # Assert
    assert invalid.status_code == 422
    assert next(item for item in members.json() if item["id"] == 2)["avatar_url"] == url
    assert shared.status_code == 200 and shared.headers["Content-Type"] == "image/webp"
    with Image.open(BytesIO(shared.content)) as exported:
        assert exported.size == (480, 360)
    assert blocked.status_code == 404
    assert removed.status_code == 200 and removed.json()["avatar_url"] is None


@pytest.mark.parametrize("access", ["admin", "coordinator"])
async def test_manager_deletes_only_selected_event_and_related_data(
    portal_session: AsyncSession, portal_http: AsyncClient, content_event: EventRecord, access: str
) -> None:
    # Arrange
    membership = await portal_session.get(MinistryMembershipRecord, 1)
    assert membership is not None
    membership.access_level = access
    series = EventSeriesRecord(
        church_ministry_id=1, event_name="Weekly", starts_at=content_event.event_date
    )
    portal_session.add(series)
    await portal_session.flush()
    content_event.event_series_id = series.id
    next_event = EventRecord(
        event_name="Next week",
        event_date=content_event.event_date + timedelta(days=7),
        church_id=1,
        church_ministry_id=1,
        event_series_id=series.id,
    )
    portal_session.add_all(
        [
            next_event,
            EventNotificationPreferenceRecord(event_id=content_event.id, user_id=2, enabled=True),
            NotificationJobRecord(
                event_id=content_event.id,
                user_id=2,
                notification_type="event",
                scheduled_at=datetime.now(UTC),
                deduplication_key="delete-test",
            ),
        ]
    )
    await portal_session.commit()
    await portal_session.execute(text("PRAGMA foreign_keys=ON"))
    authenticate(portal_http, 1)
    deleted_id = content_event.id

    # Act
    response = await portal_http.delete(f"/api/v1/portal/events/{deleted_id}")
    missing = await portal_http.get(f"/api/v1/portal/events/{deleted_id}")
    remaining = await portal_http.get(f"/api/v1/portal/events/{next_event.id}")

    # Assert
    assert response.status_code == 204
    assert missing.status_code == 404
    assert remaining.status_code == 200
    for model in (EventRoleSlotRecord, NotificationJobRecord, EventNotificationPreferenceRecord):
        assert (
            await portal_session.scalar(
                select(func.count()).select_from(model).where(model.event_id == deleted_id)
            )
            == 0
        )


async def test_member_can_open_event_but_cannot_delete_it(
    portal_session: AsyncSession, portal_http: AsyncClient, content_event: EventRecord
) -> None:
    # Arrange
    authenticate(portal_http, 2)

    # Act
    details = await portal_http.get(f"/api/v1/portal/events/{content_event.id}")
    deleted = await portal_http.delete(f"/api/v1/portal/events/{content_event.id}")

    # Assert
    assert details.status_code == 200
    assert details.json()["role_slots"][0]["user_ministry_role_id"] == 1
    assert deleted.status_code == 403


@pytest.mark.parametrize("status", ["pending", "confirmed"])
async def test_replacement_retains_assignment_and_notifies_scoped_managers_once(
    portal_session: AsyncSession, portal_http: AsyncClient, content_event: EventRecord, status: str
) -> None:
    # Arrange
    slot = await portal_session.scalar(
        select(EventRoleSlotRecord).where(EventRoleSlotRecord.event_id == content_event.id)
    )
    assert slot is not None
    slot.confirmation_status = status
    portal_session.add_all(
        [
            UserRecord(id=3, name="Coordinator", surname="Three", church_id=1),
            UserRecord(id=4, name="Other admin", surname="Four", church_id=1),
            MinistryTypeRecord(id=2, code="youth", name="Youth"),
            ChurchMinistryRecord(id=2, church_id=1, ministry_type_id=2),
        ]
    )
    await portal_session.flush()
    portal_session.add_all(
        [
            MinistryMembershipRecord(user_id=3, church_ministry_id=1, access_level="coordinator"),
            MinistryMembershipRecord(user_id=4, church_ministry_id=2, access_level="admin"),
            EventNotificationPreferenceRecord(event_id=content_event.id, user_id=1, enabled=False),
        ]
    )
    await portal_session.commit()
    authenticate(portal_http, 2)
    listed = (await portal_http.get("/api/v1/portal/me/assignments")).json()
    payload = {"accept": False, "revision": listed[0]["revision"]}

    # Act
    requested = await portal_http.put(f"/api/v1/portal/me/assignments/{slot.id}", json=payload)
    repeated = await portal_http.put(f"/api/v1/portal/me/assignments/{slot.id}", json=payload)
    jobs = list(
        await portal_session.scalars(
            select(NotificationJobRecord).where(
                NotificationJobRecord.notification_type == "replacement"
            )
        )
    )

    # Assert
    assert requested.status_code == repeated.status_code == 204
    assert slot.user_ministry_role_id == 1
    assert slot.confirmation_status == "replacement"
    assert {job.user_id for job in jobs} == {1, 3}
    assert len(jobs) == 2
    admin_job = next(job for job in jobs if job.user_id == 1)
    assert await event_notification_enabled(portal_session, admin_job)
    body = str(admin_job.payload["text"])
    assert "Member Two" in body
    assert "Vocal" in body


async def test_event_notification_opt_out_suppresses_reminders_content_and_delivery(
    portal_session: AsyncSession, portal_http: AsyncClient, content_event: EventRecord
) -> None:
    # Arrange
    content_event.event_reminder_at = content_event.event_date - timedelta(days=1)
    await queue_event_reminders(portal_session, content_event.id)
    job = NotificationJobRecord(
        event_id=content_event.id,
        user_id=2,
        notification_type="assignment",
        scheduled_at=datetime.now(UTC),
        deduplication_key="muted-assignment",
    )
    portal_session.add(job)
    await portal_session.commit()
    authenticate(portal_http, 2)
    default = await portal_http.get(f"/api/v1/portal/events/{content_event.id}/notifications")

    # Act
    saved = await portal_http.put(
        f"/api/v1/portal/events/{content_event.id}/notifications", json={"enabled": False}
    )
    content = await portal_http.put(
        f"/api/v1/portal/events/{content_event.id}/content",
        json={"revision": 0, "songs_text": "New song", "clothing_text": "Blue"},
    )
    recipients = await event_recipients(portal_session, content_event.id)

    # Assert
    assert default.json() == {"enabled": True}
    assert saved.status_code == content.status_code == 204
    assert recipients == set()
    assert not await event_notification_enabled(portal_session, job)
    assert (
        await portal_session.scalar(
            select(func.count())
            .select_from(NotificationJobRecord)
            .where(NotificationJobRecord.notification_type == "event_content")
        )
        == 0
    )
    assert (
        await portal_session.scalar(
            select(func.count())
            .select_from(NotificationJobRecord)
            .where(
                NotificationJobRecord.notification_type.in_(("event", "event_2h")),
                NotificationJobRecord.status == "cancelled",
            )
        )
        == 2
    )


async def test_unassigned_member_can_subscribe_to_event_and_receive_updates(
    portal_session: AsyncSession, portal_http: AsyncClient, content_event: EventRecord
) -> None:
    # Arrange
    content_event.event_reminder_at = content_event.event_date - timedelta(days=1)
    await portal_session.commit()
    authenticate(portal_http, 1)
    default = await portal_http.get(f"/api/v1/portal/events/{content_event.id}/notifications")

    # Act
    subscribed = await portal_http.put(
        f"/api/v1/portal/events/{content_event.id}/notifications", json={"enabled": True}
    )
    recipients = await event_recipients(portal_session, content_event.id)
    jobs = list(
        await portal_session.scalars(
            select(NotificationJobRecord).where(NotificationJobRecord.user_id == 1)
        )
    )

    # Assert
    assert default.json() == {"enabled": False}
    assert subscribed.status_code == 204
    assert recipients == {1, 2}
    assert {job.notification_type for job in jobs} == {"event", "event_2h"}


async def test_member_sees_events_without_personal_assignments(
    portal_session: AsyncSession,
    portal_http: AsyncClient,
    content_event: EventRecord,
) -> None:
    # Arrange
    unassigned = EventRecord(
        event_name="Open service",
        church_id=1,
        church_ministry_id=1,
        event_date=datetime.now(UTC) + timedelta(days=6),
    )
    portal_session.add(unassigned)
    await portal_session.commit()
    authenticate(portal_http, 2)

    # Act
    response = await portal_http.get(
        "/api/v1/portal/ministries/1/events",
        params={
            "start": datetime.now(UTC).isoformat(),
            "end": (datetime.now(UTC) + timedelta(days=10)).isoformat(),
        },
    )

    # Assert
    assert response.status_code == 200
    assert {event["event_id"] for event in response.json()} == {content_event.id, unassigned.id}


async def test_worship_event_starts_with_nine_default_unassigned_slots(
    portal_session: AsyncSession,
    portal_http: AsyncClient,
) -> None:
    # Arrange
    from worship_bot.domain.worship_roles import WORSHIP_ROLES

    portal_session.add_all(
        MinistryRoleRecord(church_ministry_id=1, code=code, name=name)
        for code, name in WORSHIP_ROLES
        if code != "lead_vocal"
    )
    await portal_session.commit()
    authenticate(portal_http, 1)

    # Act
    templates = await portal_http.get("/api/v1/portal/ministries/1/templates")
    created = await portal_http.post(
        "/api/v1/portal/ministries/1/events",
        json={
            "event_name": "Воскресное собрание",
            "starts_at": (datetime.now(UTC) + timedelta(days=3)).isoformat(),
        },
    )

    # Assert
    assert templates.status_code == 200
    assert all(len(template["role_slots"]) == 9 for template in templates.json())
    assert created.status_code == 200
    slots = created.json()[0]["role_slots"]
    assert len(slots) == 9
    assert all(slot["user_ministry_role_id"] is None for slot in slots)
    back_id = await portal_session.scalar(
        select(MinistryRoleRecord.id).where(MinistryRoleRecord.code == "back_vocal")
    )
    assert sorted(slot["slot_number"] for slot in slots if slot["ministry_role_id"] == back_id) == [
        1,
        2,
    ]


@pytest.fixture
async def content_event(portal_session: AsyncSession) -> EventRecord:
    event = EventRecord(
        event_name="Воскресное собрание",
        event_kind="sunday",
        event_date=datetime.now(UTC) + timedelta(days=5),
        church_id=1,
        church_ministry_id=1,
    )
    portal_session.add(event)
    await portal_session.flush()
    portal_session.add(
        EventRoleSlotRecord(event_id=event.id, ministry_role_id=1, user_ministry_role_id=1)
    )
    await portal_session.commit()
    return event


async def test_assigned_lead_saves_content_and_notifies_once_per_recipient(
    portal_session: AsyncSession,
    portal_http: AsyncClient,
    content_event: EventRecord,
) -> None:
    # Arrange
    authenticate(portal_http, 2)
    payload = {
        "revision": 0,
        "songs_text": "1. Песня\n2. Другая песня",
        "clothing_text": "Белый верх",
    }

    # Act
    response = await portal_http.put(
        f"/api/v1/portal/events/{content_event.id}/content", json=payload
    )
    repeated = await portal_http.put(
        f"/api/v1/portal/events/{content_event.id}/content", json={**payload, "revision": 1}
    )
    jobs = list(
        await portal_session.scalars(
            select(NotificationJobRecord).where(
                NotificationJobRecord.notification_type == "event_content"
            )
        )
    )

    # Assert
    assert response.status_code == repeated.status_code == 204
    assert content_event.songs_text == payload["songs_text"]
    assert content_event.clothing_text == "Белый верх"
    assert content_event.content_revision == 1
    assert [job.user_id for job in jobs] == [2]


async def test_admin_without_assigned_lead_cannot_edit_event_content(
    portal_session: AsyncSession,
    portal_http: AsyncClient,
    content_event: EventRecord,
) -> None:
    # Arrange
    authenticate(portal_http, 1)

    # Act
    response = await portal_http.put(
        f"/api/v1/portal/events/{content_event.id}/content",
        json={"revision": 0, "songs_text": "New", "clothing_text": "New"},
    )

    # Assert
    assert response.status_code == 403
    assert content_event.songs_text == ""
    assert content_event.content_revision == 0


async def test_event_content_rejects_stale_revision(
    portal_session: AsyncSession,
    portal_http: AsyncClient,
    content_event: EventRecord,
) -> None:
    # Arrange
    authenticate(portal_http, 2)
    content_event.content_revision = 1
    content_event.songs_text = "Already updated"
    await portal_session.commit()

    # Act
    response = await portal_http.put(
        f"/api/v1/portal/events/{content_event.id}/content",
        json={"revision": 0, "songs_text": "Overwrite", "clothing_text": ""},
    )

    # Assert
    assert response.status_code == 422
    assert content_event.songs_text == "Already updated"


async def test_restricting_role_rejects_existing_incompatible_assignments(
    portal_session: AsyncSession,
    portal_http: AsyncClient,
    content_event: EventRecord,
) -> None:
    # Arrange
    authenticate(portal_http, 1)

    # Act
    response = await portal_http.put(
        "/api/v1/portal/ministries/1/members/2/roles/1/event-kinds",
        json={"allowed_event_kinds": ["prayer"]},
    )
    role = await portal_session.get(UserMinistryRoleRecord, 1)

    # Assert
    assert response.status_code == 422
    assert role is not None and role.allowed_event_kinds == []


@pytest.mark.parametrize("path", ["/role-slots", ""])
async def test_restricted_participant_cannot_be_assigned_to_other_event_kind(
    portal_session: AsyncSession,
    portal_http: AsyncClient,
    path: str,
) -> None:
    # Arrange
    role = await portal_session.get(UserMinistryRoleRecord, 1)
    assert role is not None
    role.allowed_event_kinds = ["prayer"]
    event = EventRecord(
        event_name="Sunday",
        event_kind="sunday",
        church_id=1,
        church_ministry_id=1,
        event_date=datetime.now(UTC) + timedelta(days=3),
    )
    portal_session.add(event)
    await portal_session.commit()
    authenticate(portal_http, 1)

    # Act
    response = await portal_http.post(
        f"/api/v1/portal/events/{event.id}/role-slots"
        if path
        else "/api/v1/portal/ministries/1/events",
        json={"ministry_role_id": 1, "user_ministry_role_id": 1}
        if path
        else {
            "event_name": "Sunday",
            "event_kind": "sunday",
            "starts_at": (datetime.now(UTC) + timedelta(days=5)).isoformat(),
            "role_slots": [{"ministry_role_id": 1, "user_ministry_role_id": 1}],
        },
    )

    # Assert
    assert response.status_code == 422
    assert await portal_session.scalar(select(func.count()).select_from(EventRoleSlotRecord)) == 0


async def test_member_cannot_change_event_kind_restrictions(
    portal_session: AsyncSession,
    portal_http: AsyncClient,
) -> None:
    # Arrange
    authenticate(portal_http, 2)

    # Act
    response = await portal_http.put(
        "/api/v1/portal/ministries/1/members/2/roles/1/event-kinds",
        json={"allowed_event_kinds": ["sunday"]},
    )

    # Assert
    assert response.status_code == 403


async def test_back_vocalist_cannot_edit_content_even_when_assigned(
    portal_session: AsyncSession,
    portal_http: AsyncClient,
    content_event: EventRecord,
) -> None:
    # Arrange
    role = await portal_session.get(MinistryRoleRecord, 1)
    assert role is not None
    role.code = "back_vocal"
    await portal_session.commit()
    authenticate(portal_http, 2)

    # Act
    permission = await portal_http.get(
        f"/api/v1/portal/events/{content_event.id}/content-permission"
    )
    response = await portal_http.put(
        f"/api/v1/portal/events/{content_event.id}/content",
        json={"revision": 0, "songs_text": "New", "clothing_text": "New"},
    )

    # Assert
    assert permission.json() == {"can_edit": False}
    assert response.status_code == 403


@pytest.mark.parametrize("access", ["coordinator", "admin"])
async def test_manager_saves_allowed_event_kinds_per_role(
    portal_session: AsyncSession,
    portal_http: AsyncClient,
    access: str,
) -> None:
    # Arrange
    membership = await portal_session.get(MinistryMembershipRecord, 1)
    assert membership is not None
    membership.access_level = access
    await portal_session.commit()
    authenticate(portal_http, 1)

    # Act
    response = await portal_http.put(
        "/api/v1/portal/ministries/1/members/2/roles/1/event-kinds",
        json={"allowed_event_kinds": ["prayer", "sunday"]},
    )
    people = await portal_http.get("/api/v1/portal/ministries/1/members")

    # Assert
    assert response.status_code == 204
    person = next(person for person in people.json() if person["id"] == 2)
    assert person["roles"][0]["allowed_event_kinds"] == ["prayer", "sunday"]


async def test_changing_event_kind_respects_assigned_roles(
    portal_session: AsyncSession,
    portal_http: AsyncClient,
    content_event: EventRecord,
) -> None:
    # Arrange
    role = await portal_session.get(UserMinistryRoleRecord, 1)
    assert role is not None
    role.allowed_event_kinds = ["sunday"]
    await portal_session.commit()
    authenticate(portal_http, 1)

    # Act
    response = await portal_http.put(
        f"/api/v1/portal/events/{content_event.id}/kind", json={"event_kind": "praise"}
    )

    # Assert
    assert response.status_code == 422
    assert content_event.event_kind == "sunday"


@pytest.mark.parametrize("access", ["admin", "coordinator"])
async def test_manager_adds_role_to_self_idempotently(
    portal_http: AsyncClient, portal_session: AsyncSession, access: str
) -> None:
    # Arrange
    membership = await portal_session.get(MinistryMembershipRecord, 1)
    assert membership is not None
    membership.access_level = access
    await portal_session.commit()
    authenticate(portal_http, 1)

    # Act
    first = await portal_http.post(
        "/api/v1/portal/ministries/1/members/1/roles", json={"ministry_role_id": 1}
    )
    repeated = await portal_http.post(
        "/api/v1/portal/ministries/1/members/1/roles", json={"ministry_role_id": 1}
    )

    # Assert
    assert first.status_code == 204
    assert repeated.status_code == 204
    assert membership.access_level == access
    assert (
        await portal_session.scalar(
            select(func.count())
            .select_from(UserMinistryRoleRecord)
            .where(
                UserMinistryRoleRecord.ministry_membership_id == 1,
                UserMinistryRoleRecord.ministry_role_id == 1,
            )
        )
        == 1
    )


async def test_member_cannot_assign_self_a_role(
    portal_http: AsyncClient, portal_session: AsyncSession
) -> None:
    # Arrange
    authenticate(portal_http, 2)

    # Act
    response = await portal_http.post(
        "/api/v1/portal/ministries/1/members/2/roles", json={"ministry_role_id": 1}
    )

    # Assert
    assert response.status_code == 403


@pytest.fixture
async def portal_session() -> AsyncIterator[AsyncSession]:
    engine = create_async_engine("sqlite+aiosqlite://")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with async_sessionmaker(engine, expire_on_commit=False)() as session:
        session.add_all(
            [
                ChurchRecord(id=1, name="Test church"),
                MinistryTypeRecord(id=1, code="worship", name="Worship"),
            ]
        )
        await session.flush()
        session.add_all(
            [
                UserRecord(id=1, name="Admin", surname="One", church_id=1),
                UserRecord(id=2, name="Member", surname="Two", church_id=1),
                ChurchMinistryRecord(id=1, church_id=1, ministry_type_id=1),
            ]
        )
        await session.flush()
        session.add_all(
            [
                ChurchMembershipRecord(id=1, user_id=1, church_id=1),
                ChurchMembershipRecord(id=2, user_id=2, church_id=1),
                MinistryMembershipRecord(
                    id=1, user_id=1, church_ministry_id=1, access_level="admin"
                ),
                MinistryMembershipRecord(
                    id=2, user_id=2, church_ministry_id=1, access_level="member"
                ),
                MinistryRoleRecord(id=1, church_ministry_id=1, name="Vocal", code="lead_vocal"),
            ]
        )
        await session.flush()
        session.add(
            UserMinistryRoleRecord(
                id=1, church_membership_id=2, ministry_membership_id=2, ministry_role_id=1
            )
        )
        await session.commit()
        yield session
    await engine.dispose()


async def test_church_admin_creates_team_and_can_manage_it(
    portal_http: AsyncClient, portal_session: AsyncSession
) -> None:
    # Arrange
    membership = await portal_session.get(ChurchMembershipRecord, 1)
    assert membership is not None
    membership.access_level = "admin"
    await portal_session.commit()
    authenticate(portal_http, 1)
    url = "/api/v1/portal/churches/1/teams"

    # Act
    response = await portal_http.post(url, json={"name": " Молитва на собраниях "})
    duplicate = await portal_http.post(url, json={"name": "МОЛИТВА НА СОБРАНИЯХ"})
    profile = await portal_http.get("/api/v1/portal/me")
    directory = await portal_http.get("/api/v1/portal/directory")

    # Assert
    assert response.status_code == 201, response.text
    assert duplicate.status_code == 409
    team_id = response.json()["id"]
    team = next(item for item in profile.json()["ministries"] if item["id"] == team_id)
    assert team["name"] == "Молитва на собраниях"
    assert "manage_members" in team["permissions"]
    church = directory.json()[0]
    assert church["can_create_team"] is True
    assert any(item["id"] == team_id for item in church["teams"])


async def test_team_admin_cannot_create_team_without_church_access(
    portal_http: AsyncClient, portal_session: AsyncSession
) -> None:
    # Arrange
    authenticate(portal_http, 1)

    # Act
    response = await portal_http.post("/api/v1/portal/churches/1/teams", json={"name": "Молитва"})
    directory = await portal_http.get("/api/v1/portal/directory")

    # Assert
    assert response.status_code == 403
    assert directory.json()[0]["can_create_team"] is False


async def test_admin_profile_has_scoped_permissions(portal_session: AsyncSession) -> None:
    # Arrange
    repository = SqlPortalRepository(portal_session)

    # Act
    profile = await repository.profile(1)
    members = await repository.members(1)

    # Assert
    assert profile.ministries[0].permissions == permissions_for("admin")
    assert members[1].roles[0].user_ministry_role_id == 1


@pytest.fixture
async def portal_http(portal_session: AsyncSession) -> AsyncIterator[AsyncClient]:
    previous = dict(app.dependency_overrides)
    settings = Settings(
        jwt_secret=SecretStr("test-secret-with-at-least-32-characters"),
    )

    async def session_override() -> AsyncIterator[AsyncSession]:
        yield portal_session

    app.dependency_overrides[get_session] = session_override
    app.dependency_overrides[get_settings] = lambda: settings
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


async def test_member_cannot_access_another_ministry(portal_http: AsyncClient) -> None:
    # Arrange
    token = create_access_token(
        2, Settings(jwt_secret=SecretStr("test-secret-with-at-least-32-characters"))
    )

    # Act
    response = await portal_http.get(
        "/api/v1/portal/ministries/999/members", headers={"Authorization": "Bearer " + token}
    )

    # Assert
    assert response.status_code == 403


async def test_reminder_queue_has_day_and_two_hour_jobs(portal_session: AsyncSession) -> None:
    # Arrange
    start = datetime.now(UTC) + timedelta(days=3)
    event = EventRecord(
        event_name="Service",
        event_date=start,
        event_reminder_at=start - timedelta(days=1),
        rehearsal_at=start - timedelta(hours=12),
        rehearsal_reminder_at=start - timedelta(hours=36),
        church_id=1,
        church_ministry_id=1,
    )
    portal_session.add(event)
    await portal_session.flush()
    portal_session.add(
        EventRoleSlotRecord(
            event_id=event.id, ministry_role_id=1, slot_number=1, user_ministry_role_id=1
        )
    )
    await portal_session.flush()

    # Act
    await queue_event_reminders(portal_session, event.id)
    jobs = list(await portal_session.scalars(select(NotificationJobRecord)))

    # Assert
    assert {job.notification_type for job in jobs} == {
        "event",
        "event_2h",
        "rehearsal",
        "rehearsal_2h",
    }
    assert len({job.deduplication_key for job in jobs}) == 4


async def test_calendar_preserves_rehearsal_settings(portal_session: AsyncSession) -> None:
    # Arrange
    start = datetime.now(UTC) + timedelta(days=3)
    event = EventRecord(
        event_name="Service",
        event_date=start,
        rehearsal_at=start - timedelta(hours=12),
        event_reminder_at=start - timedelta(days=1),
        church_id=1,
        church_ministry_id=1,
    )
    portal_session.add(event)
    await portal_session.flush()
    repository = SqlEventCalendarRepository(portal_session)

    # Act
    items = await repository.load_calendar_items((event.id,))

    # Assert
    assert items[0].event.rehearsal_at == event.rehearsal_at
    assert items[0].event.event_reminder_at == event.event_reminder_at


async def test_ministry_admin_can_promote_member(portal_session: AsyncSession) -> None:
    # Arrange
    from worship_bot.application.services import MinistryService
    from worship_bot.infrastructure.repositories.churches import SqlChurchRepository
    from worship_bot.infrastructure.repositories.ministries import SqlMinistryRepository

    service = MinistryService(
        SqlMinistryRepository(portal_session), SqlChurchRepository(portal_session)
    )

    # Act
    await service.set_member_access_level(1, 1, 2, "admin")

    # Assert
    assert await SqlMinistryRepository(portal_session).access_level(2, 1) == "admin"


async def test_member_cannot_promote_self(portal_session: AsyncSession) -> None:
    # Arrange
    from worship_bot.application.services import MinistryService
    from worship_bot.infrastructure.repositories.churches import SqlChurchRepository
    from worship_bot.infrastructure.repositories.ministries import SqlMinistryRepository

    service = MinistryService(
        SqlMinistryRepository(portal_session), SqlChurchRepository(portal_session)
    )

    # Act / Assert
    with pytest.raises(AccessDeniedError):
        await service.set_member_access_level(2, 1, 2, "admin")
    assert await SqlMinistryRepository(portal_session).access_level(2, 1) == "member"


async def test_last_admin_cannot_be_demoted(portal_session: AsyncSession) -> None:
    # Arrange
    from worship_bot.infrastructure.repositories.ministries import SqlMinistryRepository

    repository = SqlMinistryRepository(portal_session)

    # Act / Assert
    with pytest.raises(ValueError, match="администратора"):
        await repository.set_access_level(1, 1, "member")
    assert await repository.access_level(1, 1) == "admin"


async def test_push_subscription_tracks_status_and_is_owned(portal_session: AsyncSession) -> None:
    # Arrange
    from fastapi import HTTPException
    from worship_bot.api.push_schemas import PushKeys, PushRegistration, PushState
    from worship_bot.api.routers.web_push import subscribe, sync_push_state

    settings = Settings(vapid_private_key=SecretStr("not-a-real-key"), vapid_public_key="public")
    registration = PushRegistration(
        endpoint="https://fcm.googleapis.com/fcm/send/sample",
        keys=PushKeys(p256dh="a" * 87, auth="b" * 22),
    )

    # Act
    await subscribe(registration, 2, portal_session, settings)
    members = await SqlPortalRepository(portal_session).members(1)

    # Assert
    assert next(member for member in members if member.id == 2).notification_status == "enabled"
    with pytest.raises(HTTPException) as error:
        await subscribe(registration, 1, portal_session, settings)
    assert error.value.status_code == 409

    # Act
    await sync_push_state(
        PushState(endpoint=registration.endpoint, permission="denied"), 2, portal_session
    )
    members = await SqlPortalRepository(portal_session).members(1)

    # Assert
    assert next(member for member in members if member.id == 2).notification_status == "needs_setup"


async def test_accounts_cannot_be_created_without_self_registration(
    portal_http: AsyncClient, portal_session: AsyncSession
) -> None:
    # Arrange
    authenticate(portal_http, 1)

    # Act
    response = await portal_http.post(
        "/api/v1/portal/ministries/1/members",
        json={"name": "New", "surname": "Participant", "role_ids": [1]},
    )
    count = await portal_session.scalar(select(func.count()).select_from(UserRecord))

    # Assert
    assert response.status_code == 405
    assert count == 2


@pytest.mark.parametrize(
    "endpoint",
    [
        "https://localhost/push",
        "https://127.0.0.1/push",
        "https://fcm.googleapis.com.evil.example/push",
        "http://fcm.googleapis.com/push",
        "https://fcm.googleapis.com:bad/push",
        "https://user:password@fcm.googleapis.com/push",
    ],
)
def test_push_endpoint_rejects_arbitrary_destinations(endpoint: str) -> None:
    # Arrange
    from worship_bot.infrastructure.push_sender import valid_push_endpoint

    # Act
    valid = valid_push_endpoint(endpoint)

    # Assert
    assert not valid


async def test_web_push_worker_retries_without_duplicating_success(
    portal_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Arrange
    from contextlib import asynccontextmanager
    from unittest.mock import Mock

    import worship_bot.push_worker as worker
    from worship_bot.infrastructure.models.web_push import (
        PushDeliveryRecord,
        PushSubscriptionRecord,
    )

    now = datetime.now(UTC)
    event = EventRecord(
        event_name="Service", event_date=now + timedelta(days=1), church_id=1, church_ministry_id=1
    )
    portal_session.add(event)
    await portal_session.flush()
    portal_session.add(
        PushSubscriptionRecord(
            user_id=2,
            endpoint="https://fcm.googleapis.com/fcm/send/sample",
            p256dh="a" * 87,
            auth="b" * 22,
            created_at=now - timedelta(days=1),
        )
    )
    portal_session.add(
        NotificationJobRecord(
            event_id=event.id,
            user_id=2,
            notification_type="event",
            scheduled_at=now - timedelta(seconds=1),
            payload={"event_name": "Service"},
            deduplication_key="push-check",
        )
    )
    await portal_session.commit()

    @asynccontextmanager
    async def sessions() -> AsyncIterator[AsyncSession]:
        yield portal_session

    sender = Mock(side_effect=["retry", "sent"])
    monkeypatch.setattr(worker, "session_factory", sessions)
    monkeypatch.setattr(worker, "send_push", sender)
    monkeypatch.setattr(
        worker,
        "get_settings",
        lambda: Settings(vapid_private_key=SecretStr("fake"), vapid_public_key="fake"),
    )

    # Act
    await worker.deliver_pending()
    delivery = await portal_session.scalar(select(PushDeliveryRecord))

    # Assert
    assert delivery is not None and delivery.attempts == 1 and delivery.status == "pending"
    assert sender.call_count == 1

    # Arrange
    delivery.retry_at = now - timedelta(seconds=1)
    await portal_session.commit()

    # Act
    await worker.deliver_pending()
    await worker.deliver_pending()

    # Assert
    assert delivery.status == "sent"
    assert sender.call_count == 2


async def test_birthday_push_reaches_shared_ministries_once(
    portal_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Arrange
    from contextlib import asynccontextmanager
    from unittest.mock import Mock

    import worship_bot.push_worker as worker
    from worship_bot.infrastructure.models.web_push import PushSubscriptionRecord

    now = datetime(2026, 12, 12, 5, tzinfo=UTC)
    celebrant = await portal_session.get(UserRecord, 1)
    assert celebrant is not None
    celebrant.birthday_date = now.date().replace(year=1994)
    portal_session.add_all(
        [
            MinistryTypeRecord(id=2, code="prayer", name="Prayer"),
            UserRecord(id=3, name="Other", surname="Member", church_id=1),
        ]
    )
    await portal_session.flush()
    portal_session.add(ChurchMinistryRecord(id=2, church_id=1, ministry_type_id=2))
    await portal_session.flush()
    portal_session.add_all(
        [
            MinistryMembershipRecord(user_id=1, church_ministry_id=2),
            MinistryMembershipRecord(user_id=2, church_ministry_id=2),
        ]
    )
    for user_id in (1, 2, 3):
        portal_session.add(
            PushSubscriptionRecord(
                user_id=user_id,
                endpoint=f"https://fcm.googleapis.com/fcm/send/{user_id}",
                p256dh="a" * 87,
                auth="b" * 22,
                created_at=now - timedelta(days=1),
            )
        )
    await portal_session.commit()

    @asynccontextmanager
    async def sessions() -> AsyncIterator[AsyncSession]:
        yield portal_session

    clock = Mock(wraps=datetime)
    clock.now.return_value = now - timedelta(minutes=1)
    sender = Mock(return_value="sent")
    monkeypatch.setattr(worker, "datetime", clock)
    monkeypatch.setattr(worker, "session_factory", sessions)
    monkeypatch.setattr(worker, "send_push", sender)
    monkeypatch.setattr(
        worker,
        "get_settings",
        lambda: Settings(vapid_private_key=SecretStr("fake"), vapid_public_key="fake"),
    )

    # Act
    await worker.deliver_pending()

    # Assert
    sender.assert_not_called()

    # Act
    clock.now.return_value = now
    await worker.deliver_pending()
    await worker.deliver_pending()

    # Assert
    messages = {call.args[0].rsplit("/", 1)[-1]: call.args[3] for call in sender.call_args_list}
    assert sender.call_count == 2 and messages.keys() == {"1", "2"}
    assert messages["1"]["title"] == "С днём рождения!"
    assert "Admin One" in messages["2"]["body"]
    assert "1994" not in messages["2"]["body"] and "1994" not in messages["1"]["body"]
    jobs = list(await portal_session.scalars(select(NotificationJobRecord)))
    assert len(jobs) == 2 and all(job.event_id is None for job in jobs)


async def test_templates_are_scoped_and_admin_managed(portal_session: AsyncSession) -> None:
    # Arrange
    from fastapi import HTTPException
    from worship_bot.api.routers.event_templates import (
        create_template,
        list_templates,
        update_template,
    )
    from worship_bot.api.schemas import EventRoleSlotCreate
    from worship_bot.api.template_schemas import EventTemplateData

    payload = EventTemplateData(
        name="  Evening  ",
        rehearsal_offset_minutes=120,
        additional_info="Song one\n\nSong two 🎵",
        role_slots=[EventRoleSlotCreate(ministry_role_id=1, user_ministry_role_id=1)],
    )

    # Act
    saved = await create_template(1, payload, 1, portal_session)
    templates = await list_templates(1, 2, portal_session)

    # Assert
    assert len(templates) == 1
    assert saved.name == "Evening"
    assert templates[-1].additional_info == "Song one\n\nSong two 🎵"
    assert templates[-1].role_slots[0].user_ministry_role_id == 1
    with pytest.raises(HTTPException) as error:
        await create_template(1, payload, 2, portal_session)
    assert error.value.status_code == 403
    with pytest.raises(HTTPException):
        await update_template(2, saved.id, payload, 1, portal_session)


async def test_template_rejects_foreign_roles(portal_session: AsyncSession) -> None:
    # Arrange
    from fastapi import HTTPException
    from worship_bot.api.routers.event_templates import create_template
    from worship_bot.api.schemas import EventRoleSlotCreate
    from worship_bot.api.template_schemas import EventTemplateData

    payload = EventTemplateData(
        name="Invalid", role_slots=[EventRoleSlotCreate(ministry_role_id=999)]
    )

    # Act / Assert
    with pytest.raises(HTTPException) as error:
        await create_template(1, payload, 1, portal_session)
    assert error.value.status_code == 422


async def test_create_event_preserves_notes_rehearsal_and_assignments(
    portal_session: AsyncSession,
) -> None:
    # Arrange
    from worship_bot.api.routers.portal import create_calendar_event
    from worship_bot.api.schemas import EventRoleSlotCreate, EventSeriesCreate

    starts_at = datetime.now(UTC).replace(second=0, microsecond=0) + timedelta(days=5)
    notes = "Song one F\n\nSong two G 🎵\nC: G Em D | |"
    payload = EventSeriesCreate(
        event_name="Evening",
        starts_at=starts_at,
        rehearsal_at=starts_at - timedelta(hours=2),
        reminders_enabled=True,
        additional_info=notes,
        role_slots=[EventRoleSlotCreate(ministry_role_id=1, user_ministry_role_id=1)],
    )

    # Act
    created = await create_calendar_event(1, payload, 1, portal_session)

    # Assert
    assert len(created) == 1
    assert created[0].additional_info == notes
    assert created[0].rehearsal_at is not None
    assert created[0].rehearsal_at == starts_at - timedelta(hours=2)
    assert created[0].role_slots[0].user_ministry_role_id == 1
    jobs = list(await portal_session.scalars(select(NotificationJobRecord)))
    assert {job.notification_type for job in jobs} == {
        "event",
        "event_2h",
        "rehearsal",
        "rehearsal_2h",
    }


def test_event_rejects_rehearsal_after_start() -> None:
    # Arrange
    from pydantic import ValidationError
    from worship_bot.api.schemas import EventSeriesCreate

    starts_at = datetime(2026, 11, 1, tzinfo=UTC)

    # Act / Assert
    with pytest.raises(ValidationError):
        EventSeriesCreate(
            event_name="Service", starts_at=starts_at, rehearsal_at=starts_at + timedelta(hours=1)
        )


def event_edit_payload(event: EventRecord) -> dict[str, object]:
    return {
        "revision": as_utc(event.updated_at).isoformat(),
        "event_name": event.event_name,
        "event_kind": event.event_kind,
        "starts_at": as_utc(event.event_date).isoformat(),
        "rehearsal_at": as_utc(event.rehearsal_at).isoformat() if event.rehearsal_at else None,
        "additional_info": event.additional_info,
        "remind_event": event.event_reminder_at is not None,
        "remind_rehearsal": event.rehearsal_reminder_at is not None,
    }


async def test_edit_event_preserves_assignment_and_updates_reminders(
    portal_http: AsyncClient, portal_session: AsyncSession, content_event: EventRecord
) -> None:
    # Arrange
    content_event.songs_text = "Список песен"
    content_event.clothing_text = "Белый верх"
    content_event.content_revision = 3
    content_event.additional_info = "Старая заметка"
    content_event.rehearsal_at = content_event.event_date - timedelta(hours=1)
    content_event.event_reminder_at = content_event.event_date - timedelta(hours=6)
    content_event.rehearsal_reminder_at = content_event.rehearsal_at - timedelta(days=1)
    slot = await portal_session.scalar(
        select(EventRoleSlotRecord).where(EventRoleSlotRecord.event_id == content_event.id)
    )
    assert slot is not None
    slot.confirmation_status = "confirmed"
    await queue_event_reminders(portal_session, content_event.id)
    await portal_session.commit()
    authenticate(portal_http, 1)
    path = f"/api/v1/portal/events/{content_event.id}"
    before = (await portal_http.get(path)).json()
    new_start = content_event.event_date + timedelta(days=8)
    new_rehearsal = new_start - timedelta(hours=2)
    payload = event_edit_payload(content_event) | {
        "revision": before["revision"],
        "event_name": "Встреча команды",
        "event_kind": "other",
        "starts_at": new_start.isoformat(),
        "rehearsal_at": new_rehearsal.isoformat(),
        "additional_info": "Новая заметка\nВторая строка",
    }

    # Act
    response = await portal_http.put(path, json=payload)
    jobs = list(await portal_session.scalars(select(NotificationJobRecord)))

    # Assert
    assert response.status_code == 200
    updated = response.json()
    assert updated["event_id"] == before["event_id"]
    assert updated["revision"] != before["revision"]
    assert updated["event_name"] == "Встреча команды"
    assert updated["event_kind"] == "other"
    assert updated["additional_info"] == "Новая заметка\nВторая строка"
    assert updated["role_slots"] == before["role_slots"]
    assert updated["songs_text"] == before["songs_text"]
    assert updated["clothing_text"] == before["clothing_text"]
    assert updated["content_revision"] == before["content_revision"]
    assert datetime.fromisoformat(updated["starts_at"]) == as_utc(new_start)
    assert datetime.fromisoformat(updated["rehearsal_at"]) == as_utc(new_rehearsal)
    assert {job.notification_type: as_utc(job.scheduled_at) for job in jobs} == {
        "event": as_utc(new_start) - timedelta(hours=6),
        "event_2h": as_utc(new_start) - timedelta(hours=2),
        "rehearsal": as_utc(new_rehearsal) - timedelta(days=1),
        "rehearsal_2h": as_utc(new_rehearsal) - timedelta(hours=2),
    }


@pytest.mark.parametrize(
    ("actor_id", "changes", "status"),
    [
        (2, {"additional_info": "Новая заметка"}, 403),
        (1, {"event_kind": "praise"}, 422),
        (1, {"starts_at": "2000-01-01T10:00:00+04:00"}, 422),
    ],
)
async def test_event_edit_validates_permissions_kind_and_date(
    portal_http: AsyncClient,
    portal_session: AsyncSession,
    content_event: EventRecord,
    actor_id: int,
    changes: dict[str, str],
    status: int,
) -> None:
    # Arrange
    role = await portal_session.get(UserMinistryRoleRecord, 1)
    assert role is not None
    role.allowed_event_kinds = ["sunday"]
    await portal_session.commit()
    authenticate(portal_http, actor_id)
    path = f"/api/v1/portal/events/{content_event.id}"
    payload = event_edit_payload(content_event) | {"event_name": "Новое название"} | changes

    # Act
    response = await portal_http.put(path, json=payload)

    # Assert
    assert response.status_code == status
    assert content_event.event_name == "Воскресное собрание"
    assert content_event.additional_info is None


async def test_event_edit_rejects_stale_revision(
    portal_http: AsyncClient, content_event: EventRecord
) -> None:
    # Arrange
    authenticate(portal_http, 1)
    path = f"/api/v1/portal/events/{content_event.id}"
    original = event_edit_payload(content_event)
    edited = await portal_http.put(path, json=original | {"additional_info": "Новая заметка"})
    assert edited.status_code == 200

    # Act
    response = await portal_http.put(path, json=original | {"additional_info": "Старая правка"})

    # Assert
    assert response.status_code == 409
    assert content_event.additional_info == "Новая заметка"


async def test_edit_can_clear_note_on_past_event(
    portal_http: AsyncClient, portal_session: AsyncSession, content_event: EventRecord
) -> None:
    # Arrange
    starts_at = datetime.now(UTC) - timedelta(days=2)
    content_event.event_date = starts_at
    content_event.additional_info = "Заметка в прошлом событии"
    await portal_session.commit()
    authenticate(portal_http, 1)
    path = f"/api/v1/portal/events/{content_event.id}"
    payload = event_edit_payload(content_event) | {"additional_info": ""}

    # Act
    response = await portal_http.put(path, json=payload)

    # Assert
    assert response.status_code == 200
    assert response.json()["additional_info"] is None
    assert datetime.fromisoformat(response.json()["starts_at"]) == starts_at


async def test_password_login_preserves_existing_identity(
    portal_http: AsyncClient,
    portal_session: AsyncSession,
) -> None:
    # Arrange
    from worship_bot.infrastructure.models import WebCredentialRecord
    from worship_bot.infrastructure.passwords import verify_password

    payload = {"login": "Admin.Person", "password": "a-long-local-password-42"}
    authenticate(portal_http, 1)

    # Act
    configured = await portal_http.put("/api/v1/auth/credentials", json=payload)
    await portal_http.post("/api/v1/auth/logout")
    wrong = await portal_http.post("/api/v1/auth/login", json={**payload, "password": "wrong"})
    login = await portal_http.post("/api/v1/auth/login", json=payload)
    profile = await portal_http.get("/api/v1/portal/me")
    record = await portal_session.get(WebCredentialRecord, 1)

    # Assert
    assert configured.status_code == 200
    assert configured.json()["login"] == "admin.person"
    assert wrong.status_code == 401
    assert login.status_code == 200
    assert "HttpOnly" in login.headers["set-cookie"]
    assert "SameSite=strict" in login.headers["set-cookie"]
    assert profile.json()["id"] == 1
    assert profile.json()["ministries"][0]["access_level"] == "admin"
    assert await portal_session.scalar(select(func.count()).select_from(UserRecord)) == 2
    assert record is not None and record.password_hash != payload["password"]
    assert verify_password(payload["password"], record.password_hash)


async def test_credentials_require_login_and_current_password(
    portal_http: AsyncClient,
    portal_session: AsyncSession,
) -> None:
    # Arrange
    payload = {"login": "admin.person", "password": "a-long-local-password-42"}

    # Act
    anonymous = await portal_http.put("/api/v1/auth/credentials", json=payload)
    authenticate(portal_http, 1)
    await portal_http.put("/api/v1/auth/credentials", json=payload)
    change = await portal_http.put(
        "/api/v1/auth/credentials", json={**payload, "password": "a-new-local-password-43"}
    )

    # Assert
    assert anonymous.status_code == 401
    assert change.status_code == 403


async def test_password_login_throttles_repeated_failures(
    portal_http: AsyncClient,
    portal_session: AsyncSession,
) -> None:
    # Arrange
    from worship_bot.infrastructure.models import WebCredentialRecord

    authenticate(portal_http, 1)
    payload = {"login": "admin.person", "password": "a-long-local-password-42"}
    await portal_http.put("/api/v1/auth/credentials", json=payload)
    await portal_http.post("/api/v1/auth/logout")

    # Act
    for attempt in range(5):
        response = await portal_http.post(
            "/api/v1/auth/login", json={**payload, "password": "wrong"}
        )
        assert response.status_code == 401, f"Failed attempt {attempt + 1}"
    blocked = await portal_http.post("/api/v1/auth/login", json=payload)

    # Assert
    assert blocked.status_code == 429

    # Arrange
    record = await portal_session.get(WebCredentialRecord, 1)
    assert record is not None
    record.locked_until = datetime.now(UTC) - timedelta(seconds=1)
    await portal_session.commit()

    # Act
    success = await portal_http.post("/api/v1/auth/login", json=payload)

    # Assert
    assert success.status_code == 200
    assert record.failed_attempts == 0


async def test_login_is_unique_between_accounts(
    portal_http: AsyncClient,
    portal_session: AsyncSession,
) -> None:
    # Arrange
    payload = {"login": "same-login", "password": "a-long-local-password-42"}
    authenticate(portal_http, 1)
    await portal_http.put("/api/v1/auth/credentials", json=payload)
    authenticate(portal_http, 2)

    # Act
    duplicate = await portal_http.put("/api/v1/auth/credentials", json=payload)

    # Assert
    assert duplicate.status_code == 409
    assert (await portal_http.get("/api/v1/portal/me")).json()["id"] == 2


def test_password_hashes_use_distinct_salts() -> None:
    # Arrange
    from worship_bot.infrastructure.passwords import hash_password, verify_password

    password = "another-long-local-password"

    # Act
    first, second = hash_password(password), hash_password(password)

    # Assert
    assert first != second
    assert verify_password(password, first)
    assert not verify_password("incorrect", first)
    assert not verify_password(password, None)


async def test_site_registration_does_not_join_a_church(
    portal_http: AsyncClient,
    portal_session: AsyncSession,
) -> None:
    # Arrange
    payload = {
        "name": "New",
        "surname": "Person",
        "login": "new.person",
        "password": "a-long-local-password-42",
        "consent_approved": True,
        "church_id": 1,
        "system_role": "developer",
    }

    # Act
    response = await portal_http.post("/api/v1/auth/register", json=payload)
    profile = await portal_http.get("/api/v1/portal/me")
    duplicate = await portal_http.post("/api/v1/auth/register", json=payload)
    user = await portal_session.get(UserRecord, profile.json()["id"])

    # Assert
    assert response.status_code == 201
    assert profile.json()["ministries"] == []
    assert user is not None and user.church_id is None and user.system_role == "member"
    assert duplicate.status_code == 409
    assert await portal_session.scalar(select(func.count()).select_from(UserRecord)) == 3


async def test_membership_requires_admin_approval(
    portal_http: AsyncClient,
    portal_session: AsyncSession,
) -> None:
    # Arrange
    payload = {
        "name": "New",
        "surname": "Person",
        "login": "new.person",
        "password": "a-long-local-password-42",
        "consent_approved": True,
    }
    await portal_http.post("/api/v1/auth/register", json=payload)
    user_id = (await portal_http.get("/api/v1/portal/me")).json()["id"]

    # Act
    applied = await portal_http.post(
        "/api/v1/portal/ministries/1/applications",
        json={"role_ids": [1], "message": "I serve here"},
    )
    hidden = await portal_http.get("/api/v1/portal/ministries/1/members")
    listed = (await portal_http.get("/api/v1/portal/directory")).json()
    authenticate(portal_http, 1)
    requests = (await portal_http.get("/api/v1/portal/ministries/1/applications")).json()
    decided = await portal_http.put(
        f"/api/v1/portal/ministries/1/applications/{requests[0]['id']}",
        json={"approve": True, "role_ids": [1], "access_level": "admin"},
    )
    await portal_http.post(
        "/api/v1/auth/login", json={"login": payload["login"], "password": payload["password"]}
    )
    profile = (await portal_http.get("/api/v1/portal/me")).json()
    people = (await portal_http.get("/api/v1/portal/ministries/1/members")).json()

    # Assert
    assert applied.status_code == 204
    assert hidden.status_code == 403
    assert listed[0]["teams"][0]["status"] == "pending"
    assert requests[0]["user_id"] == user_id
    assert decided.status_code == 204
    assert profile["id"] == user_id and profile["ministries"][0]["access_level"] == "member"
    assert next(person for person in people if person["id"] == user_id)["roles"][0]["id"] == 1
    assert (await portal_http.get("/api/v1/portal/ministries/1/applications")).status_code == 403


async def test_application_rejects_foreign_roles(
    portal_http: AsyncClient, portal_session: AsyncSession
) -> None:
    # Arrange
    authenticate(portal_http, 2)

    # Act
    response = await portal_http.post(
        "/api/v1/portal/ministries/999/applications", json={"role_ids": [1]}
    )
    cross_scope = await portal_http.get("/api/v1/portal/ministries/999/applications")

    # Assert
    assert response.status_code == 404
    assert cross_scope.status_code == 403


async def test_admin_can_extend_roles_but_member_cannot(
    portal_http: AsyncClient, portal_session: AsyncSession
) -> None:
    # Arrange
    authenticate(portal_http, 1)

    # Act
    created = await portal_http.post("/api/v1/portal/ministries/1/roles", json={"name": "Танцы"})
    duplicate = await portal_http.post("/api/v1/portal/ministries/1/roles", json={"name": "Танцы"})
    catalog = await portal_http.get("/api/v1/portal/ministries/1/roles")
    authenticate(portal_http, 2)
    forbidden = await portal_http.post("/api/v1/portal/ministries/1/roles", json={"name": "Свет"})

    # Assert
    assert created.status_code == 201
    assert duplicate.status_code == 409
    assert any(role["name"] == "Танцы" for role in catalog.json())
    assert forbidden.status_code == 403


async def test_admin_adds_first_event_participant_and_notification(
    portal_http: AsyncClient, portal_session: AsyncSession
) -> None:
    # Arrange
    event = EventRecord(
        event_name="Service",
        event_date=datetime.now(UTC) + timedelta(days=2),
        church_id=1,
        church_ministry_id=1,
    )
    portal_session.add(event)
    await portal_session.commit()
    event_id = event.id
    authenticate(portal_http, 1)

    # Act
    created = await portal_http.post(
        f"/api/v1/portal/events/{event_id}/role-slots",
        json={"ministry_role_id": 1, "user_ministry_role_id": 1},
    )
    duplicate = await portal_http.post(
        f"/api/v1/portal/events/{event_id}/role-slots",
        json={"ministry_role_id": 1, "user_ministry_role_id": 1},
    )
    slots = list(
        await portal_session.scalars(
            select(EventRoleSlotRecord).where(EventRoleSlotRecord.event_id == event_id)
        )
    )
    notifications = list(
        await portal_session.scalars(
            select(NotificationJobRecord).where(NotificationJobRecord.event_id == event_id)
        )
    )

    # Assert
    assert created.status_code == 201
    assert duplicate.status_code == 409
    assert len(slots) == 1 and slots[0].user_ministry_role_id == 1
    assert any(job.user_id == 2 and job.notification_type == "assignment" for job in notifications)


async def test_participant_assignment_rejects_unauthorized_and_foreign_roles(
    portal_http: AsyncClient, portal_session: AsyncSession
) -> None:
    # Arrange
    event = EventRecord(
        event_name="Service",
        event_date=datetime.now(UTC) + timedelta(days=2),
        church_id=1,
        church_ministry_id=1,
    )
    portal_session.add(event)
    await portal_session.commit()
    event_id = event.id
    authenticate(portal_http, 2)

    # Act
    denied = await portal_http.post(
        f"/api/v1/portal/events/{event_id}/role-slots",
        json={"ministry_role_id": 1, "user_ministry_role_id": 1},
    )
    authenticate(portal_http, 1)
    invalid = await portal_http.post(
        f"/api/v1/portal/events/{event_id}/role-slots",
        json={"ministry_role_id": 999, "user_ministry_role_id": 1},
    )
    count = await portal_session.scalar(
        select(func.count())
        .select_from(EventRoleSlotRecord)
        .where(EventRoleSlotRecord.event_id == event_id)
    )

    # Assert
    assert denied.status_code == 403
    assert invalid.status_code == 422
    assert count == 0


async def test_assignment_confirmation_and_replacement_use_the_current_revision(
    portal_http: AsyncClient, portal_session: AsyncSession
) -> None:
    # Arrange
    event = EventRecord(
        event_name="Service",
        event_date=datetime.now(UTC) + timedelta(days=2),
        church_id=1,
        church_ministry_id=1,
    )
    portal_session.add(event)
    await portal_session.flush()
    slot = EventRoleSlotRecord(event_id=event.id, ministry_role_id=1, user_ministry_role_id=1)
    portal_session.add_all(
        [
            slot,
        ]
    )
    await portal_session.commit()
    slot_id = slot.id
    authenticate(portal_http, 2)

    # Act
    listed = (await portal_http.get("/api/v1/portal/me/assignments")).json()
    stale = await portal_http.put(
        f"/api/v1/portal/me/assignments/{slot_id}", json={"accept": True, "revision": "0" * 20}
    )
    accepted = await portal_http.put(
        f"/api/v1/portal/me/assignments/{slot_id}",
        json={"accept": True, "revision": listed[0]["revision"]},
    )
    updated = (await portal_http.get("/api/v1/portal/me/assignments")).json()
    declined = await portal_http.put(
        f"/api/v1/portal/me/assignments/{slot_id}",
        json={"accept": False, "revision": updated[0]["revision"]},
    )
    remaining = (await portal_http.get("/api/v1/portal/me/assignments")).json()

    # Assert
    assert listed[0]["role_name"] == "Vocal" and listed[0]["status"] == "pending"
    assert stale.status_code == 409
    assert accepted.status_code == 204 and updated[0]["status"] == "confirmed"
    assert declined.status_code == 204 and remaining[0]["status"] == "replacement"
    assert slot.user_ministry_role_id == 1


async def test_my_events_cannot_respond_for_another_person(
    portal_http: AsyncClient, portal_session: AsyncSession
) -> None:
    # Arrange
    from worship_bot.domain.notifications import assignment_revision

    event = EventRecord(
        event_name="Service",
        event_date=datetime.now(UTC) + timedelta(days=2),
        church_id=1,
        church_ministry_id=1,
    )
    portal_session.add(event)
    await portal_session.flush()
    slot = EventRoleSlotRecord(event_id=event.id, ministry_role_id=1, user_ministry_role_id=1)
    portal_session.add(slot)
    await portal_session.commit()
    slot_id = slot.id
    revision = assignment_revision(slot.updated_at)
    authenticate(portal_http, 1)

    # Act
    listed = await portal_http.get("/api/v1/portal/me/assignments")
    response = await portal_http.put(
        f"/api/v1/portal/me/assignments/{slot_id}", json={"accept": True, "revision": revision}
    )

    # Assert
    assert listed.json() == []
    assert response.status_code == 404
    assert slot.confirmation_status == "pending"
