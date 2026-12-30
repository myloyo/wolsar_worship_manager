import json
import logging
import sys

import httpx
import pytest
from fastapi import FastAPI
from worship_bot.api.request_logging import RequestLoggingMiddleware
from worship_bot.observability import JsonLogFormatter, request_id_context


def test_json_logs_keep_stack_locations_but_omit_secrets() -> None:
    # Arrange
    try:
        raise RuntimeError("password=private-secret https://example.test/#code=private")
    except RuntimeError:
        record = logging.LogRecord(
            "application",
            logging.ERROR,
            __file__,
            1,
            "operation.failed",
            ("private-token",),
            sys.exc_info(),
        )
    record.password = "private-secret"

    # Act
    output = JsonLogFormatter("service").format(record)
    data = json.loads(output)

    # Assert
    assert data["event"] == "operation.failed"
    assert data["error_type"] == "RuntimeError"
    assert data["stack"][0]["function"] == "test_json_logs_keep_stack_locations_but_omit_secrets"
    assert "private" not in output
    assert "https://" not in output


async def test_http_logs_template_and_safe_error_without_request_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Arrange
    application = FastAPI()
    application.add_middleware(RequestLoggingMiddleware)

    @application.post("/example/{item_id}")
    async def example(item_id: int) -> None:
        raise RuntimeError(f"private-secret for {item_id}")

    caplog.set_level(logging.INFO, logger="worship_bot.api.request_logging")

    # Act
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=application), base_url="http://test"
    ) as client:
        response = await client.post(
            "/example/42?code=private-secret",
            json={"password": "private-secret"},
            headers={"Authorization": "Bearer private-secret", "X-Request-ID": "a" * 32},
        )
    records = [
        record for record in caplog.records if record.name == "worship_bot.api.request_logging"
    ]
    output = "\n".join(JsonLogFormatter("api").format(record) for record in records)

    # Assert
    assert response.status_code == 500
    assert response.headers["X-Request-ID"] == "a" * 32
    assert response.json() == {"detail": "Внутренняя ошибка сервера"}
    assert "private-secret" not in output
    assert '"route": "/example/{item_id}"' in output
    assert any(getattr(record, "status_code", None) == 500 for record in records)
    assert request_id_context.get() == ""
