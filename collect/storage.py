"""Store stable competition records independently from daily collection state."""

import json
import tempfile
from datetime import date, timedelta
from pathlib import Path

from .catalogue import event_status, scale
from .schedule import local_day
from .verify import validate_catalogue

VERIFICATION = {"first_seen", "last_verified"}
METRICS = {"participants", "status"}
STATE_FIELDS = VERIFICATION | METRICS | {"scale"}
HISTORY_DAYS = 30


def read(path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def encode(value, *, compact=False):
    options = {"separators": (",", ":")} if compact else {"indent": 2}
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, **options) + "\n").encode()


def replace(path, content):
    if content is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        handle.write(content)
    try:
        temporary.chmod(0o644)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def save(path, value, *, compact=False):
    replace(path, encode(value, compact=compact))


def write_changes(files):
    # Actions serializes refreshes and commits the full set together. Roll back
    # interrupted local writes as well, including files removed by retention.
    previous = {}
    try:
        for path, content in files.items():
            old = path.read_bytes() if path.exists() else None
            if old != content:
                replace(path, content)
                previous[path] = old
    except BaseException:
        for path, content in reversed(previous.items()):
            replace(path, content)
        raise


def load_catalogue(root):
    verification = read(root / "state/verification.json", None)
    metrics = read(root / "state/metrics.json", None)
    if verification is None or metrics is None:
        raise ValueError("missing catalogue state")
    history = verification["events"]
    as_of = local_day(verification["updated_at"])
    files = {p.stem: p for p in (root / "events").glob("*.json")}
    if files.keys() != history.keys() or files.keys() != metrics.keys():
        raise ValueError("event IDs differ between records, verification and metrics")
    events = []
    for event_id, path in sorted(files.items()):
        record = read(path, None)
        if record["id"] != event_id or STATE_FIELDS.intersection(record):
            raise ValueError(f"invalid event record in {path.name}")
        if set(history[event_id]) != VERIFICATION or set(metrics[event_id]) not in (METRICS, {"status"}):
            raise ValueError(f"invalid state fields for {event_id}")
        event = {**record, **history[event_id], **metrics[event_id]}
        event["scale"] = scale(event)
        event["status"] = event_status(event, as_of)
        events.append(event)
    catalogue = {"updated_at": verification["updated_at"], "events": events}
    validate_catalogue(catalogue)
    return catalogue


def catalogue_files(root, catalogue):
    validate_catalogue(catalogue)
    history, metrics, files = {}, {}, {}
    for event in catalogue["events"]:
        event_id = event["id"]
        history[event_id] = {key: event[key] for key in VERIFICATION}
        metrics[event_id] = {key: event[key] for key in METRICS if key in event}
        record = {key: value for key, value in event.items() if key not in STATE_FIELDS}
        files[root / "events" / f"{event_id}.json"] = encode(record)
    for path in (root / "events").glob("*.json"):
        if path.stem not in history:
            files[path] = None
    files[root / "state/verification.json"] = encode({"updated_at": catalogue["updated_at"], "events": history})
    files[root / "state/metrics.json"] = encode(metrics)
    return files


def save_refresh(root, site, catalogue, cache, review, report, previous_report):
    files = catalogue_files(root, catalogue)
    files[root / "state/cache.json"] = encode(cache)
    files[root / "cache.json"] = None
    files[root / "review.json"] = encode(review)
    # The latest report is always available at the original path. Archive the
    # final run of each prior day once, irrespective of manual reruns.
    current = date.fromisoformat(report["date"])
    cutoff = current - timedelta(days=HISTORY_DAYS)
    archive = root / "reports"
    if previous_report:
        previous = date.fromisoformat(previous_report["date"])
        if cutoff < previous < current:
            files[archive / f"{previous}.json"] = encode(previous_report)
    for path in archive.glob("????-??-??.json"):
        if date.fromisoformat(path.stem) <= cutoff:
            files[path] = None
    files[root / "report.json"] = encode(report)
    files[site / "events.json"] = encode(catalogue, compact=True)
    write_changes(files)
