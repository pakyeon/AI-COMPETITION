"""Discover event links and read platform data exposed in public pages."""

import json
import os
import re
import shutil
import subprocess
from datetime import date, datetime, timedelta, timezone
from html import unescape
from itertools import islice
from urllib.error import HTTPError
from urllib.parse import urlencode, urljoin, urlsplit

from .network import Page, canonical, request

AI = re.compile(r"\b(?:ai|genai|llm|machine learning|data science|computer vision|neural network)\b|인공지능|기계학습|머신러닝|人工知能|生成AI|機械学習|人工智能|inteligencia artificial|intelligence artificielle|inteligência artificial", re.I)
MONTH = r"[A-Za-z]{3}"
ENGLISH_DATE = r"(?:January|February|March|April|May|June|July|August|September|October|November|December) \d{1,2}(?:st|nd|rd|th)?,? \d{4}"
DEVPOST_RANGE = re.compile(
    rf"({MONTH})\s+(\d{{1,2}})(?:,\s*(\d{{4}}))?\s*[–-]\s*(?:({MONTH})\s+)?(\d{{1,2}}),\s*(\d{{4}})"
)
EVALAI_SUBMISSION_START = re.compile(
    rf"({ENGLISH_DATE})\s*[:–—-]\s*(?:submissions?\s+(?:open|start|begin)\b|"
    r"evaluation phase opens?\s*:[^.\n]{0,120}\b(?:can|may)\s+(?:start|begin)\s+submitting\b)",
    re.I,
)


def clean(text):
    return unescape(re.sub(r"<[^>]+>", "", text or "")).strip()


def iso(value):
    if not value:
        return None
    if len(value) == 10:
        return date.fromisoformat(value).isoformat()
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("datetime requires an explicit offset")
    return parsed.isoformat()


def devpost_submission_dates(value):
    value = (value or "").strip()
    try:
        if match := DEVPOST_RANGE.fullmatch(value):
            start_month, start_day, start_year, end_month, end_day, end_year = match.groups()
            deadline = datetime.strptime(f"{end_month or start_month} {end_day} {end_year}", "%b %d %Y").date()
            month = datetime.strptime(start_month, "%b").month
            year = int(start_year) if start_year else deadline.year - (month > deadline.month)
            opening = date(year, month, int(start_day))
            if opening <= deadline:
                return {"submission_start": opening.isoformat(), "submission_deadline": deadline.isoformat()}
            return {}
        deadline = datetime.strptime(value, "%b %d, %Y").date()
        return {"submission_deadline": deadline.isoformat()}
    except ValueError:
        return {}


def devpost():
    for status in ("open", "upcoming"):
        for page in range(1, 5):
            query = urlencode({"status[]": status, "themes[]": "Machine Learning/AI", "page": page})
            payload = json.loads(request("https://devpost.com/api/hackathons?" + query)[0])
            rows = payload["hackathons"]
            for row in rows:
                if not AI.search(row["title"] + " " + " ".join(theme["name"] for theme in row["themes"])):
                    continue
                dates = devpost_submission_dates(row.get("submission_period_dates"))
                if not dates:
                    yield {"source": "Devpost", "url": row["url"], "kind": "hackathon"}
                    continue
                location = row.get("displayed_location") or {}
                yield {
                    "source": "Devpost",
                    "url": row["url"],
                    "event": {
                        "id": f"devpost-{row['id']}",
                        "title": row["title"],
                        "organizer": row.get("organization_name") or "",
                        "kind": "hackathon",
                        "mode": "online" if location.get("icon") == "globe" else "onsite" if location.get("location") else "unknown",
                        "location": location.get("location") or "",
                        "status": "upcoming" if status == "upcoming" else "open",
                        **dates,
                        "prize": clean(row.get("prize_amount")),
                        "participants": row.get("registrations_count"),
                    },
                }
            if not rows or page * payload["meta"]["per_page"] >= payload["meta"]["total_count"]:
                break


def mlh():
    today = date.today()
    season = today.year + int(today.month >= 7)
    url = f"https://www.mlh.com/seasons/{season}/events"
    raw, final = request(url)
    props = next((item["props"] for attrs, item in Page(raw, final).scripts if attrs.get("data-page") == "app"), None)
    if not props:
        raise ValueError("MLH event data missing")
    for row in props["upcomingEvents"]:
        official = urljoin(final, row["url"])
        topic = row["name"] + " " + " ".join(row.get("customFields", {}).get("hackathon_focus") or [])
        if AI.search(topic):
            yield {
                "source": "MLH",
                "url": official,
                "event": {
                    "id": "mlh-" + row["id"],
                    "title": row["name"],
                    "organizer": row.get("organizationName") or "",
                    "kind": "hackathon",
                    "mode": {"digital": "online", "virtual": "online", "physical": "onsite", "hybrid": "hybrid"}.get(row.get("formatType"), "unknown"),
                    "country": (row.get("venueAddress") or {}).get("country") or "",
                    "location": row.get("location") or "",
                    "event_start": iso(row["startsAt"]),
                    "event_end": iso(row.get("endsAt")),
                },
            }
        elif row.get("websiteUrl"):
            yield {"source": "MLH", "url": row["websiteUrl"], "kind": "hackathon", "discovery_url": official}


def listing_links(feed, final, links):
    host = urlsplit(final).hostname.removeprefix("www.")
    seen = set()
    for url, text in links:
        parsed = urlsplit(url)
        domain = (parsed.hostname or "").removeprefix("www.")
        if domain != host and not (feed.get("subdomains") and domain.endswith("." + host)):
            continue
        if not re.search(feed["path"], parsed.path):
            continue
        url = canonical(url)
        if url not in seen:
            seen.add(url)
            yield {"source": feed["name"], "url": url, "kind": feed.get("kind"), "discovery_url": final}, text


def listing(feed):
    if feed["name"] == "DACON":
        from .korea import dacon_listing
        yield from dacon_listing(feed["url"])
        return
    raw, final = request(feed["url"])
    found = list(listing_links(feed, final, Page(raw, final).links))
    if not found and feed.get("render"):
        from .korea import browser_page
        hosts = {urlsplit(final).hostname, urlsplit(feed["url"]).hostname}
        _, links = browser_page(final, hosts, feed["render"], link_pattern=feed["path"])
        found = list(listing_links(feed, final, links))
    if not found:
        raise ValueError("no matching public event links")
    for candidate, title in found:
        slug_words = urlsplit(candidate["url"]).path.replace("-", " ")
        if not feed.get("ai_title") or AI.search(title + " " + slug_words):
            yield candidate


def zindi():
    # These are the public listing and detail payloads used by the competition pages.
    index = "https://api.zindi.world/v1/competitions"
    rows = json.loads(request(index)[0])["data"]
    failed = []
    for item in rows[:10]:
        slug = item["id"]
        if not re.fullmatch(r"[A-Za-z0-9-]{1,180}", slug) or not item.get("open") or item.get("kind") != "competition":
            continue
        if item.get("is_access_restricted") or item.get("secret_code_required"):
            continue
        try:
            row = json.loads(request(f"{index}/{slug}")[0])["data"]
            if row.get("entries_closed") or row.get("is_access_restricted") or row.get("secret_code_required"):
                continue
            deadline = iso(row.get("submissions_closed_at"))
            if not deadline:
                failed.append("missing structured submission deadline")
                continue
            organization = row.get("organization")
            if isinstance(organization, dict):
                organization = organization.get("name")
            yield {
                "source": "Zindi",
                "url": "https://zindi.world/competitions/" + slug,
                "event": {
                    "title": row["title"],
                    "organizer": organization or "",
                    "kind": "competition",
                    "mode": "online",
                    "status": "open",
                    "application_deadline": iso(row.get("entries_close_at")),
                    "submission_deadline": deadline,
                    "participants": row.get("participations_count"),
                    "prize": re.sub(r"(?<=\d) (?=\d)", ",", row.get("reward") or ""),
                },
            }
        except (OSError, ValueError, KeyError, TypeError) as exc:
            failed.append(f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__)
    if failed:
        raise ValueError(f"{len(failed)} Zindi detail responses need review ({', '.join(sorted(set(failed)))})")


def drivendata():
    raw, final = request("https://www.drivendata.org/competitions/")
    active = re.search(r'<section id="prize">(.*?)</section>', raw, flags=re.S)
    if not active:
        raise ValueError("DrivenData active prize section is missing")
    cards = re.split(r'(?=<h3 class="[^"]*panel-competition-title")', active[1])
    for card in cards[1:]:
        link = next(((url, title) for url, title in Page(card, final).links
                     if title and re.match(r"/competitions/[0-9]+/", urlsplit(url).path)), None)
        deadline = re.search(r'<span class="end-date"(?: title="([^"]+)")?>(.*?)</span>', card, flags=re.S)
        if not link or not deadline:
            continue
        text = deadline[1] or clean(deadline[2]).removeprefix("Until ").strip()
        text = re.sub(r"\b([ap])\.m\.", r"\1m", text, flags=re.I)
        text = re.sub(r"([A-Za-z]{3})\.", r"\1", text)
        parsed = None
        for pattern in ("%b %d, %Y, %I:%M %p UTC", "%b %d, %Y, %I %p UTC", "%B %d, %Y, %I:%M %p UTC", "%b %d, %Y", "%B %d, %Y"):
            try:
                parsed = datetime.strptime(text, pattern)
                break
            except ValueError:
                continue
        if not parsed:
            continue
        prize = re.search(r'<span class="prize">\s*<strong>(.*?)</strong>', card, flags=re.S)
        yield {"source": "DrivenData", "url": link[0], "event": {
            "title": link[1], "kind": "competition", "mode": "online", "status": "open",
            "submission_deadline": parsed.replace(tzinfo=timezone.utc).isoformat() if text.endswith("UTC") else parsed.date().isoformat(),
            "prize": clean(prize[1]) if prize else "",
        }}


def kaggle():
    raw, _ = request(
        "https://api.kaggle.com/v1/competitions/list?group=general&sortBy=latestDeadline&page=1",
        headers={"Authorization": "Bearer " + os.environ["KAGGLE_API_TOKEN"]},
    )
    rows = json.loads(raw)
    for row in rows:
        url = row.get("url") or row.get("ref")
        if url and not url.startswith("https://"):
            url = urljoin("https://www.kaggle.com/", url if "/" in url else "competitions/" + url)
        deadline = row.get("deadline")
        if not url or not deadline or date.fromisoformat(deadline[:10]) < date.today():
            continue
        if row.get("category", "").lower() == "getting started":
            continue
        # The public listing supplies a UTC deadline and a formatted reward.
        if "T" in deadline and not re.search(r"(Z|[+-]\d\d:\d\d)$", deadline):
            deadline += "Z"
        yield {"source": "Kaggle", "url": url, "event": {
            "title": row["title"], "kind": "competition", "mode": "online",
            "submission_deadline": iso(deadline), "prize": row.get("reward") or "",
        }}


def evalai(day):
    base = "https://eval.ai"
    for stage in ("present", "future"):
        for index in range(1, 4):
            endpoint = f"{base}/api/challenges/challenge/{stage}/approved/public?page={index}"
            page = json.loads(request(endpoint)[0])
            for row in page["results"]:
                if not row.get("end_date") or not row.get("description"):
                    continue
                end_day = date.fromisoformat(row["end_date"][:10])
                if not day <= end_day <= day + timedelta(days=366):
                    continue
                url = f"{base}/web/challenges/challenge-page/{int(row['id'])}/overview"
                # Platform dates can include post-competition phases. Use the organizer's public rules for deadlines.
                description = "\n".join(Page(row[field], url).content for field in
                                        ("description", "submission_guidelines") if row.get(field))
                final = re.search(rf"({ENGLISH_DATE})\s*[:–—-]\s*final submission deadline\b", description, re.I)
                if final:
                    entry = re.search(rf"\bregister\b[^.\n]{{0,120}}?\bby (?:the end of )?({ENGLISH_DATE})", description, re.I)
                    opening = EVALAI_SUBMISSION_START.search(description)
                    start_day = english_date(opening[1]) if opening else None
                    submission_day = english_date(final[1])
                    if submission_day:
                        if submission_day >= day:
                            entry_day = english_date(entry[1]) if entry else None
                            yield {"source": "EvalAI", "url": url, "event": {
                                "title": row["title"], "kind": "competition", "mode": "online",
                                "status": "upcoming" if stage == "future" else "open" if row.get("is_registration_open") else "scheduled",
                                "application_deadline": entry_day.isoformat() if entry_day else None,
                                "submission_start": start_day.isoformat() if start_day and start_day <= submission_day else None,
                                "submission_deadline": submission_day.isoformat(),
                            }}
                        continue
                yield {"source": "EvalAI", "url": url, "kind": "competition",
                       "official_text": row["title"] + "\n" + description}
            if not page.get("next"):
                break


def english_date(value):
    plain = re.sub(r"(?<=\d)(?:st|nd|rd|th)\b", "", value).replace(",", "")
    try:
        return datetime.strptime(plain, "%B %d %Y").date()
    except ValueError:
        return None


class SocialError(RuntimeError):
    """Public, bounded error codes. Never forward CLI output to the report."""


def tool_json(binary, args):
    if not shutil.which(binary):
        raise SocialError("tool_unavailable")
    try:
        result = subprocess.run([binary, *args], text=True, capture_output=True, timeout=30)
    except subprocess.TimeoutExpired as exc:
        raise SocialError("timeout") from exc
    if result.returncode:
        code = {3: "content_unavailable", 4: "login_required", 5: "rate_limited", 6: "network_error"}
        raise SocialError(code.get(result.returncode, f"exit_{result.returncode}"))
    output = result.stdout.strip()
    if not output:
        return []
    try:
        value = json.loads(output)
    except ValueError:
        value = [json.loads(line) for line in output.splitlines() if line.strip()]
    if isinstance(value, dict):
        for key in ("posts", "tweets", "items", "data"):
            if isinstance(value.get(key), list):
                return value[key]
        return [value]
    if not isinstance(value, list):
        raise SocialError("unexpected_output")
    return value


def social_hosts(url):
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    return any(host == name or host.endswith("." + name) for name in (
        "x.com", "twitter.com", "threads.net", "threads.com", "instagram.com", "t.co",
        "facebook.com", "linkedin.com", "youtube.com",
    ))


def social_records(name, rows, origin):
    from .social_search import EVENT_HINT, platform_for
    for row in rows:
        text = str(row.get("text") or row.get("full_text") or row.get("caption") or "")
        links = re.findall(r"https?://[^\s<>\]\)\"']+", text)
        entities = row.get("entities") or {}
        attachments = row.get("urls") or entities.get("urls") or []
        for field in ("link_attachment_url", "link_url", "external_url"):
            if row.get(field):
                attachments = [*attachments, row[field]]
        for link in attachments:
            if isinstance(link, dict):
                links.append(link.get("expanded_url") or link.get("url") or "")
            elif isinstance(link, str):
                links.append(link)
        social_url = row.get("permalink") or row.get("url") or origin
        external = list(dict.fromkeys(link.rstrip(".,;") for link in links if link.startswith("https://")
                                      and (not social_hosts(link) or urlsplit(link).hostname == "t.co")))
        if platform_for(social_url) == name:
            if EVENT_HINT.search(text) and (AI.search(text) or re.search(
                r"바이브\s*코딩|생성형|(?<![a-z])AI(?![a-z])", text, re.I
            )):
                yield {"source": name, "url": social_url, "discovery_url": social_url, "social_page": True,
                       "social_context": text[:600], "social_links": external[:2]}
        elif AI.search(text) and EVENT_HINT.search(text):
            for link in external[:2]:
                yield {"source": name, "url": link, "discovery_url": social_url}


def public_posts(platform, term):
    if platform == "X":
        origin = f"https://x.com/{term}"
        rows = tool_json("x", ["timeline", term, "-n", "10", "-o", "json"])
    else:
        origin = "https://www.threads.com/"
        rows = tool_json("th", ["search", term, "-n", "10", "-o", "json"])
    if not all(isinstance(row, dict) for row in rows):
        raise SocialError("unexpected_output")
    if platform == "X":
        for row in rows:
            if row.get("id") and not row.get("url"):
                row["url"] = f"{origin}/status/{row['id']}"
    return len(rows), list(social_records(platform, rows, origin))


def instagram_posts(account):
    if os.getenv("ENABLE_INSTALOADER") != "1":
        return
    import instaloader
    loader = instaloader.Instaloader(sleep=False, max_connection_attempts=1, request_timeout=10, quiet=True)
    profile = instaloader.Profile.from_username(loader.context, account)
    rows = [{"caption": post.caption, "url": f"https://www.instagram.com/p/{post.shortcode}/"} for post in islice(profile.get_posts(), 5)]
    yield from social_records("Instagram", rows, f"https://www.instagram.com/{account}/")
