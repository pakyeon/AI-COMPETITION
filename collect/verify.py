"""Verify a persisted catalogue before deployment."""

import json
import sys
from pathlib import Path

from .pipeline import normalize


def validate(path):
    catalogue = json.loads(path.read_text())
    if not isinstance(catalogue["events"], list) or not catalogue.get("updated_at"):
        raise ValueError("invalid catalogue envelope")
    ids = set()
    urls = set()
    for record in catalogue["events"]:
        event = normalize(record)
        if event["id"] in ids or event["official_url"] in urls:
            raise ValueError("duplicate event ID or official URL")
        if not event.get("last_verified") or not event.get("first_seen"):
            raise ValueError("missing verification history")
        ids.add(event["id"])
        urls.add(event["official_url"])
    print(f"Verified {len(ids)} unique catalogue entries.")


if __name__ == "__main__":
    validate(Path(sys.argv[1]))
