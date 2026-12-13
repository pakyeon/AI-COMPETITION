"""Verify a persisted catalogue before deployment."""

import json
import sys
from datetime import date
from pathlib import Path

from .catalogue import normalize
from .schedule import local_day


def validate_catalogue(catalogue):
    if not isinstance(catalogue["events"], list) or not catalogue.get("updated_at"):
        raise ValueError("invalid catalogue envelope")
    local_day(catalogue["updated_at"])
    ids = set()
    urls = set()
    for record in catalogue["events"]:
        event = normalize(record)
        if not record.get("id"):
            raise ValueError("missing event ID")
        if event["id"] in ids or event["official_url"] in urls:
            raise ValueError("duplicate event ID or official URL")
        if not event.get("last_verified") or not event.get("first_seen"):
            raise ValueError("missing verification history")
        if date.fromisoformat(event["first_seen"]) > date.fromisoformat(event["last_verified"]):
            raise ValueError("verification predates first discovery")
        ids.add(event["id"])
        urls.add(event["official_url"])


def validate(path):
    catalogue = json.loads(path.read_text())
    validate_catalogue(catalogue)
    print(f"Verified {len(catalogue['events'])} unique catalogue entries.")


if __name__ == "__main__":
    validate(Path(sys.argv[1]))
