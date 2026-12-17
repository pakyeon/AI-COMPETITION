"""Find GenRank contest announcements through the public search index only."""

import re
from urllib.parse import urlsplit

from . import social_search, sources
from .network import canonical
from .schedule import retention_window

INDEX = "젠랭크 공고 · SearXNG"
QUERY = "site:genrank.com GenRank (공모전 OR 해커톤) 참가 등록"
HOSTS = {"www.genrank.com", "genrank.com"}
CONTEST = "https://www.genrank.com/ko-kr/contest"
PREFIX = "https://www.genrank.com/ko-kr/hackathon/"
EDITION = re.compile(r"(?:공모전|해커톤|hackathon)\s*[:·-]?\s*(20\d{2})(?!\d)", re.I)


def edition_hint(text):
    years = set(EDITION.findall(text))
    return next(iter(years)) if len(years) == 1 else None


def preference(url, edition):
    return 2 if url == CONTEST else 1 if url == edition else 0


def announcement(url, day, edition_hint=None):
    """Return the observed URL and a stable edition key, not a verified event."""
    try:
        parsed = urlsplit(canonical(url))
    except ValueError:
        return None
    if parsed.hostname not in HOSTS:
        return None
    edition = re.fullmatch(r"/ko-kr/hackathon/(20\d{2})", parsed.path)
    if edition:
        url, year = PREFIX + edition[1], edition[1]
    elif parsed.path in {"/hackathon", "/ko-kr/hackathon", "/ko-kr/contest"} and isinstance(edition_hint, str):
        url, year = "https://www.genrank.com" + parsed.path, edition_hint
    else:
        return None
    if not re.fullmatch(r"20\d{2}", year) or not day.year <= int(year) <= retention_window(day)[1].year:
        return None
    return url, PREFIX + year


def indexed(day):
    payload = social_search.search(QUERY, language="ko-KR")
    rows = payload.get("results", [])
    if not rows and payload.get("unresponsive_engines"):
        raise ValueError("SearXNG upstream engines were unavailable")
    by_edition = {}
    for row in rows[:30]:
        text = sources.clean(row.get("title")) + " " + sources.clean(row.get("content"))
        match = announcement(row.get("url") or "", day, edition_hint(text))
        if match:
            url, edition = match
            if edition not in by_edition or preference(url, edition) > preference(by_edition[edition], edition):
                by_edition[edition] = url
    for edition, url in by_edition.items():
        yield {"url": url, "source": INDEX, "index_edition": edition.rsplit("/", 1)[1]}
