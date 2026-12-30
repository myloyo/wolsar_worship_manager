from fastapi import APIRouter

from worship_bot.api.routers import (
    assignment_drafts,
    credentials,
    event_lifecycle,
    event_preferences,
    event_templates,
    membership_requests,
    ministries,
    my_events,
    portal,
    profile_images,
    web_push,
)

router = APIRouter(prefix="/api/v1")
router.include_router(ministries.router)
router.include_router(event_lifecycle.router)
router.include_router(event_preferences.router)
router.include_router(portal.router)
router.include_router(web_push.router)
router.include_router(event_templates.router)
router.include_router(assignment_drafts.router)
router.include_router(credentials.router)
router.include_router(credentials.recovery_router)
router.include_router(membership_requests.router)
router.include_router(profile_images.router)
router.include_router(my_events.router)
