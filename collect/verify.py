"""Verify a persisted catalogue before deployment."""

import json
import re
import sys
from pathlib import Path

from .pipeline import normalize
from .network import canonical, comparison_source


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
    manifest_path = path.with_name("posters.json")
    if manifest_path.is_file():
        manifest = json.loads(manifest_path.read_text())
        for event_id, poster in manifest.items():
            if event_id not in ids or not re.fullmatch(r"posters/[a-f0-9]{24}\.webp", poster["file"]):
                raise ValueError("invalid published poster path or event ID")
            if not (path.parent / poster["file"]).is_file() or not poster["credit"].strip():
                raise ValueError("published poster requires a file and credit")
            for link in ("source", "original", "rights"):
                canonical(poster[link])
                if comparison_source(poster[link]):
                    raise ValueError("comparison source is excluded from poster publication")
    print(f"Verified {len(ids)} unique catalogue entries.")


if __name__ == "__main__":
    validate(Path(sys.argv[1]))
