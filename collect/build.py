"""Produce the public calendar from a checked-out, verified snapshot."""

import argparse
from pathlib import Path

from .storage import load_catalogue, read, save

ROOT = Path(__file__).resolve().parent.parent


def build(state_dir, site_dir, *, check=False):
    catalogue = load_catalogue(state_dir)
    path = site_dir / "events.json"
    if check:
        if catalogue != read(path, None):
            raise ValueError("stored events differ from the collected catalogue")
        print(f"Matched all {len(catalogue['events'])} collected events.")
    else:
        save(path, catalogue, compact=True)
        print(f"Built {len(catalogue['events'])} events as of {catalogue['updated_at']}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--site-dir", type=Path, default=ROOT / "site")
    parser.add_argument("--check", action="store_true", help="Compare all fields with the latest refresh output.")
    options = parser.parse_args()
    build(options.state_dir, options.site_dir, check=options.check)
