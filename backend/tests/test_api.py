from httpx import ASGITransport, AsyncClient
from worship_bot.main import app


async def test_health_endpoint_returns_healthy_status() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "healthy"}


async def test_retired_bot_and_assistant_routes_are_unavailable() -> None:
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        for path in (
            "/internal/bot/login",
            "/internal/bot/profile",
            "/auth/exchange",
            "/portal/me/telegram-link",
            "/portal/assistant/sessions",
        ):
            response = await client.post("/api/v1" + path, json={})
            assert response.status_code == 404
