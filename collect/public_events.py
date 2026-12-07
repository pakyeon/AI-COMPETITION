"""Read public event listings and verify schedules against individual announcements."""

import re
from datetime import date, datetime, timedelta, timezone
from itertools import islice
from urllib.parse import urlsplit
from xml.etree import ElementTree

from . import korea, sources
from .network import Page, canonical, comparison_source, request

CEREBRAL = "Cerebral Valley"
OKKY = "OKKY"
CEREBRAL_EVENTS = "https://cerebralvalley.ai/events"
CEREBRAL_SITEMAP = "https://cerebralvalley.ai/sitemap.xml"
OKKY_EVENTS = "https://okky.kr/events/it"
CEREBRAL_PATH = re.compile(r"/e/[a-z0-9-]+")
COMPETITIVE = re.compile(r"\bhackathon\b|\bdatathon\b|\b(?:competition|build challenge)\b", re.I)
AI_TOPIC = re.compile(r"\b(?:ChatGPT|Claude Code|DeepMind|post-training|AI agents?)\b", re.I)
PRIVATE_EVENT = re.compile(r"\b(?:invite|invitation)[ -]only\b|\bthis is a private event\b", re.I)
EVENT_MODES = {
    "OfflineEventAttendanceMode": "onsite",
    "OnlineEventAttendanceMode": "online",
    "MixedEventAttendanceMode": "hybrid",
}
ENGLISH_SCHEDULE = re.compile(r"^([A-Za-z]{3,9})\.?\s+(\d{1,2}),?\s+(20\d\d)\s*[:–—-]\s*(.+)$")
PHASE = re.compile(
    r"(?:^|[.!?]\s+)\s*(applications?|registration|submissions?)\s+"
    r"(opens?(?:\s+up)?|begins?|closes?|ends?|due|deadline)\b", re.I,
)
CLOCK = re.compile(r"^\s*(?:(?:at|by)\s+)?(\d{1,2}):(\d{2})\s*(AM|PM)?\s*(AoE|UTC|GMT)(?![\w+-])", re.I)
OKKY_OFFICIAL = re.compile(r"(?:공식|주최|대회|공모전|해커톤|행사).{0,10}(?:홈페이지|공고|사이트|페이지)|홈페이지\s*바로가기")
OKKY_APPLY = re.compile(r"참가.{0,7}(?:신청|접수)|(?:신청|접수)\s*(?:바로가기|하기)")
FORM_HOSTS = {"forms.gle", "docs.google.com", "form.naver.com", "naver.me", "tally.so", "typeform.com"}


def json_ld(page):
    for attrs, document in page.scripts:
        if attrs.get("type") == "application/ld+json" and isinstance(document, dict):
            yield document


def native_cerebral(url):
    link = urlsplit(url)
    return link.scheme == "https" and link.hostname == "cerebralvalley.ai" and bool(CEREBRAL_PATH.fullmatch(link.path.rstrip("/")))


def competition_kind(event):
    title = event.get("name") or ""
    types = event.get("@type") or []
    if types == "Hackathon" or (isinstance(types, list) and "Hackathon" in types) or re.search(r"\bhackathon\b", title, re.I):
        return "hackathon"
    if COMPETITIVE.search(title):
        return "competition"
    return None


def ai_competition(event):
    text = " ".join(str(event.get(key) or "") for key in ("name", "description", "keywords"))
    return competition_kind(event) and (sources.AI.search(text) or korea.AI.search(text) or AI_TOPIC.search(text))


def local_day(value):
    if len(value) == 10:
        return date.fromisoformat(value)
    return datetime.fromisoformat(value).astimezone(korea.SEOUL).date()


def published_phase_times(content):
    """Only accept dated lines that explicitly label a registration or submission milestone."""
    options = {}
    for line in content.splitlines():
        match = ENGLISH_SCHEDULE.fullmatch(line.strip())
        if not match:
            continue
        month, day, year, label = match.groups()
        try:
            when = datetime.strptime(f"{month[:3]} {day} {year}", "%b %d %Y")
        except ValueError:
            continue
        for phase in PHASE.finditer(label):
            prefix = "submission" if phase[1].lower().startswith("submission") else "application"
            suffix = "start" if phase[2].lower().startswith(("open", "begin")) else "deadline"
            value = when.date().isoformat()
            clock = CLOCK.match(label[phase.end():])
            if clock:
                hour, minute = map(int, clock.groups()[:2])
                meridiem, zone_name = clock.groups()[2:]
                if meridiem and not 1 <= hour <= 12:
                    continue
                if meridiem:
                    hour = hour % 12 + (12 if meridiem.upper() == "PM" else 0)
                try:
                    tz = timezone(timedelta(hours=-12 if zone_name.lower() == "aoe" else 0))
                    value = when.replace(hour=hour, minute=minute, tzinfo=tz).isoformat()
                except ValueError:
                    continue
            options.setdefault(f"{prefix}_{suffix}", set()).add(value)
    # Repeated or amended instructions can publish conflicting dates for the same phase.
    schedule = {key: next(iter(values)) for key, values in options.items() if len(values) == 1}
    for prefix in ("application", "submission"):
        opening, closing = schedule.get(f"{prefix}_start"), schedule.get(f"{prefix}_deadline")
        if opening and closing and local_day(opening) > local_day(closing):
            del schedule[f"{prefix}_start"]
            del schedule[f"{prefix}_deadline"]
    return schedule


def cerebral_detail(url, day):
    raw, final = request(url)
    if not native_cerebral(final):
        return None
    official_url = canonical(final)
    page = Page(raw, final)
    content = page.content
    for event in json_ld(page):
        event_url = event.get("url", "")
        if not native_cerebral(event_url) or canonical(event_url) != official_url or not ai_competition(event):
            continue
        if str(event.get("eventStatus", "")).endswith(("EventCancelled", "EventPostponed")):
            continue
        if PRIVATE_EVENT.search(content):
            continue
        start = sources.iso(event.get("startDate"))
        end = sources.iso(event.get("endDate"))
        if not start or (end and local_day(end) < local_day(start)):
            continue
        schedule = published_phase_times(content)
        if max(local_day(value) for value in (end or start, *schedule.values())) < day:
            continue
        location = event.get("location") or {}
        if isinstance(location, list):
            location = next((place for place in location if place.get("@type") == "Place"), {})
        address = location.get("address") or {}
        organizers = event.get("organizer") or []
        if isinstance(organizers, dict):
            organizers = [organizers]
        mode = EVENT_MODES.get(str(event.get("eventAttendanceMode", "")).rsplit("/", 1)[-1], "unknown")
        return official_url, {
            "title": event["name"],
            "kind": competition_kind(event),
            "mode": mode,
            "status": "scheduled",
            "organizer": " · ".join(dict.fromkeys(host["name"] for host in organizers if host.get("name"))),
            "location": location.get("name", ""),
            "country": address.get("addressCountry", "") if isinstance(address, dict) and mode != "online" else "",
            "event_start": start,
            "event_end": end,
            **schedule,
        }
    return None


def cerebral_valley(day):
    native, external, errors = {}, set(), []
    try:
        raw, final = request(CEREBRAL_EVENTS)
        for document in json_ld(Page(raw, final)):
            for row in document.get("itemListElement", []):
                event = row.get("item") or {}
                url = event.get("url", "")
                if not ai_competition(event) or comparison_source(url) or sources.social_hosts(url):
                    continue
                try:
                    url = canonical(url)
                    end = sources.iso(event.get("endDate") or event.get("startDate"))
                except ValueError:
                    continue
                if str(event.get("eventStatus", "")).endswith(("EventCancelled", "EventPostponed")) or (end and local_day(end) < day):
                    continue
                if native_cerebral(url):
                    native[url] = CEREBRAL_EVENTS
                elif urlsplit(url).hostname != "cerebralvalley.ai" and url not in external and len(external) < 5:
                    external.add(url)
                    yield {"source": CEREBRAL, "url": url, "kind": competition_kind(event),
                           "discovery_url": CEREBRAL_EVENTS, "discovery_only": True}
    except (OSError, ValueError) as exc:
        errors.append("listing " + type(exc).__name__)
    try:
        raw, _ = request(CEREBRAL_SITEMAP)
        recent = []
        for node in ElementTree.fromstring(raw):
            values = {child.tag.rsplit("}", 1)[-1]: child.text or "" for child in node}
            url, lastmod = values.get("loc", ""), values.get("lastmod", "")
            if not native_cerebral(url) or not COMPETITIVE.search(urlsplit(url).path):
                continue
            try:
                changed = date.fromisoformat(lastmod[:10])
            except ValueError:
                continue
            if day - timedelta(days=14) <= changed <= day:
                recent.append((changed, url))
        for _, url in sorted(recent, reverse=True):
            native.setdefault(canonical(url), CEREBRAL_SITEMAP)
    except (OSError, ValueError, ElementTree.ParseError) as exc:
        errors.append("sitemap " + type(exc).__name__)
    verified = set()
    for url, origin in islice(native.items(), 8):
        try:
            detail = cerebral_detail(url, day)
            if detail:
                official_url, event = detail
                if official_url not in verified:
                    verified.add(official_url)
                    yield {"source": CEREBRAL, "url": official_url, "discovery_url": origin, "event": event}
        except (OSError, ValueError, TypeError, KeyError) as exc:
            errors.append("event " + type(exc).__name__)
    if errors:
        raise ValueError(f"{len(errors)} Cerebral Valley requests or records need review ({', '.join(sorted(set(errors)))})")


class OkkyArticle(Page):
    def __init__(self, raw, url):
        self.body_links = []
        self.body_depth = 0
        super().__init__(raw, url)

    def handle_starttag(self, tag, attrs):
        if tag == "div" and (self.body_depth or "okky-readable-body" in dict(attrs).get("class", "").split()):
            self.body_depth += 1
        super().handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        length = len(self.links)
        super().handle_endtag(tag)
        if self.body_depth and len(self.links) > length:
            self.body_links.append(self.links[-1])
        if tag == "div" and self.body_depth:
            self.body_depth -= 1


def okky_announcements():
    raw, final = request(OKKY_EVENTS)
    articles, seen, errors = {}, set(), []
    for link, label in Page(raw, final).links:
        parsed = urlsplit(link)
        if parsed.hostname not in {"okky.kr", "www.okky.kr"} or not re.fullmatch(r"/articles/\d+", parsed.path):
            continue
        if korea.AI.search(label) and korea.EVENT.search(label) and not korea.RECAP.search(label):
            articles.setdefault(canonical(link), label)
    for article, title in islice(articles.items(), 6):
        try:
            raw, final = request(article)
        except (OSError, ValueError) as exc:
            errors.append(type(exc).__name__)
            continue
        if urlsplit(final).hostname not in {"okky.kr", "www.okky.kr"}:
            continue
        ranked = []
        for link, label in OkkyArticle(raw, final).body_links:
            parsed = urlsplit(link)
            if not parsed.hostname or parsed.hostname in FORM_HOSTS or parsed.hostname == "okky.kr" or parsed.hostname.endswith(".okky.kr"):
                continue
            if comparison_source(link) or sources.social_hosts(link):
                continue
            rank = 0 if OKKY_OFFICIAL.search(label) else 1 if OKKY_APPLY.search(label) else 2
            if rank == 2:
                continue
            try:
                ranked.append((rank, canonical(link)))
            except ValueError:
                continue
        if not ranked:
            continue
        _, url = min(ranked, key=lambda item: item[0])
        if url in seen:
            continue
        seen.add(url)
        yield {"source": OKKY, "url": url, "discovery_url": article, "listing_title": title[:250],
               "korean_notice": True, "discovery_only": True}
    if errors:
        raise ValueError(f"{len(errors)} OKKY articles need review ({', '.join(sorted(set(errors)))})")
