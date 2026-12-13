"""Produce the public calendar from a checked-out, verified snapshot."""

import argparse
from pathlib import Path

from .storage import load_catalogue, save

ROOT = Path(__file__).resolve().parent.parent


def build(state_dir, site_dir):
    catalogue = load_catalogue(state_dir)
    save(site_dir / "events.json", catalogue, compact=True)
    print(f"Built {len(catalogue['events'])} events as of {catalogue['updated_at']}.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--site-dir", type=Path, default=ROOT / "site")
    options = parser.parse_args()
    build(options.state_dir, options.site_dir)
