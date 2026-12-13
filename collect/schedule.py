"""Seoul dates and the rolling collection window for published schedules."""

from calendar import monthrange
from datetime import date, datetime
from zoneinfo import ZoneInfo

SEOUL = ZoneInfo("Asia/Seoul")
PERIOD_FIELDS = (
    ("application_start", "application_deadline"),
    ("submission_start", "submission_deadline"),
    ("event_start", "event_end"),
)
SCHEDULE_FIELDS = tuple(field for period in PERIOD_FIELDS for field in period)


def local_day(value):
    if len(value) == 10:
        return date.fromisoformat(value)
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(SEOUL).date()


def shift_months(day, months):
    year, month_index = divmod(day.year * 12 + day.month - 1 + months, 12)
    month = month_index + 1
    return date(year, month, min(day.day, monthrange(year, month)[1]))


def retention_window(day):
    return shift_months(day, -6), shift_months(day, 6)


def in_window(event, window):
    first, last = window
    for start_field, end_field in PERIOD_FIELDS:
        start, end = event.get(start_field), event.get(end_field)
        if start or end:
            if local_day(start or end) <= last and local_day(end or start) >= first:
                return True
    return False
