from datetime import UTC, datetime
from zoneinfo import ZoneInfo

SERVICE_TIMEZONE = ZoneInfo("Europe/Saratov")


def as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def month_bounds(month: str) -> tuple[datetime, datetime, datetime]:
    try:
        start = datetime.strptime(month, "%Y-%m").replace(tzinfo=SERVICE_TIMEZONE)
        end = (
            start.replace(month=start.month + 1)
            if start.month < 12
            else start.replace(year=start.year + 1, month=1)
        )
        previous = (
            start.replace(month=start.month - 1)
            if start.month > 1
            else start.replace(year=start.year - 1, month=12)
        )
    except ValueError as error:
        raise ValueError("Укажите месяц в формате ГГГГ-ММ") from error
    return previous, start, end
