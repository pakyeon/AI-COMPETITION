"""Competition identity, classification and validation shared by collection and publication."""

import hashlib
import re

from . import korea, korean_feeds, sources
from .network import canonical
from .schedule import SCHEDULE_FIELDS, local_day

LABELS = {"hackathon", "competition", "challenge"}
MODES = {"online", "onsite", "hybrid", "unknown"}
STATUSES = {"open", "upcoming", "scheduled", "ended", "cancelled"}
DOMESTIC_SOURCES = korea.DOMESTIC_SOURCES | korean_feeds.NAMES | {"DACON"}


def identifier(event):
    event_id = event.get("id") or "event-" + hashlib.sha256(event["official_url"].encode()).hexdigest()[:16]
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,199}", event_id):
        raise ValueError("invalid event ID")
    return event_id


def event_status(event, current):
    if event["status"] in {"cancelled", "ended"}:
        return event["status"]
    opening = event.get("application_start")
    if opening and current < local_day(opening):
        return "upcoming"
    deadlines = [event[key] for key in ("application_deadline", "submission_deadline") if event.get(key)]
    if event.get("event_end"):
        deadlines.append(event["event_end"])
    elif event.get("event_start"):
        deadlines.append(event["event_start"])
    local_days = [local_day(value) for value in deadlines]
    if local_days and max(local_days) < current:
        return "ended"
    if deadline := event.get("application_deadline"):
        if opening:
            return "open" if current <= local_day(deadline) else "scheduled"
        if event["status"] == "open" and local_day(deadline) < current:
            return "scheduled"
    return event["status"]


def scale(event):
    """Published registrations or USD prize bracket. Other currencies stay in the original prize field."""
    people = event.get("participants")
    prize = event.get("prize") or ""
    dollars = re.fullmatch(r"(?:US\$|USD\s*|\$)\s*([0-9][0-9,]*)(?:\.\d\d)?\+?(?:\s*USD)?", prize, re.I)
    amount = int(dollars[1].replace(",", "")) if dollars else None
    if people is not None and people <= 0:
        people = None
    if people is None and amount is None:
        return "unknown"
    if (people or 0) >= 1000 or (amount or 0) >= 50_000:
        return "large"
    if (people or 0) >= 100 or (amount or 0) >= 5_000:
        return "medium"
    return "small"


def normalize(event):
    event = event.copy()
    event["official_url"] = canonical(event["official_url"])
    if sources.social_hosts(event["official_url"]):
        raise ValueError("official event URL must point to a competition or organizer site")
    event["title"] = event["title"].strip()
    if not event["title"] or len(event["title"]) > 250:
        raise ValueError("missing or invalid title")
    event["id"] = identifier(event)
    event.setdefault("mode", "unknown")
    event.setdefault("status", "scheduled")
    if event["kind"] not in LABELS or event["mode"] not in MODES or event["status"] not in STATUSES:
        raise ValueError("invalid classification")
    for field in SCHEDULE_FIELDS:
        event[field] = sources.iso(event.get(field))
    if not any(event[key] for key in SCHEDULE_FIELDS):
        raise ValueError("missing verifiable schedule")
    if event["event_start"] and event["event_end"] and event["event_start"][:10] > event["event_end"][:10]:
        raise ValueError("event ends before it starts")
    if event["application_start"] and event["application_deadline"] and local_day(event["application_start"]) > local_day(event["application_deadline"]):
        raise ValueError("applications close before they open")
    if event["submission_start"] and event["submission_deadline"] and local_day(event["submission_start"]) > local_day(event["submission_deadline"]):
        raise ValueError("submissions close before they open")
    if "entry_submission_deadline" in event:
        entry = event["entry_submission_deadline"] = sources.iso(event["entry_submission_deadline"])
        if entry and event["submission_deadline"] and local_day(entry) > local_day(event["submission_deadline"]):
            raise ValueError("first submissions close after final submissions")
    country = (event.get("country") or "").strip().upper()
    event["country"] = country if re.fullmatch("[A-Z]{2}", country) else ""
    if event.get("source") in DOMESTIC_SOURCES and event["mode"] == "online":
        event["country"] = ""
    if event.get("korea_eligible") is not None and not isinstance(event["korea_eligible"], bool):
        raise ValueError("invalid Korean eligibility")
    event["scale"] = scale(event)
    return event
