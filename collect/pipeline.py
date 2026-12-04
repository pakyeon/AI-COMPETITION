"""Daily collection, merge, review and publication data."""

import argparse
import hashlib
import json
import os
import re
import tempfile
import unicodedata
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
from zoneinfo import ZoneInfo

from .network import canonical, comparison_source
from .openai_client import OpenAI
from . import korea, korean_feeds, social_search, sources

ROOT = Path(__file__).resolve().parent.parent
SEOUL = ZoneInfo("Asia/Seoul")
DATE_FIELDS = ("application_deadline", "submission_deadline", "event_start", "event_end")
LABELS = {"hackathon", "competition", "challenge"}
MODES = {"online", "onsite", "hybrid", "unknown"}
STATUSES = {"open", "upcoming", "scheduled", "ended", "cancelled"}
DOMESTIC_SOURCES = korea.DOMESTIC_SOURCES | korean_feeds.NAMES


def today():
    return datetime.now(SEOUL).date()


def read(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        json.dump(value, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    temporary.chmod(0o644)
    temporary.replace(path)


def identifier(event):
    return event.get("id") or "event-" + hashlib.sha256(event["official_url"].encode()).hexdigest()[:16]


def key_title(event):
    normalized = unicodedata.normalize("NFKC", event["title"]).casefold()
    return re.sub(r"[^\w]", "", normalized)


def local_day(value):
    if len(value) == 10:
        return date.fromisoformat(value)
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(SEOUL).date()


def event_status(event, current):
    if event["status"] in {"cancelled", "ended"}:
        return event["status"]
    deadlines = [event[key] for key in ("application_deadline", "submission_deadline") if event.get(key)]
    if event.get("event_end"):
        deadlines.append(event["event_end"])
    elif event.get("event_start"):
        deadlines.append(event["event_start"])
    local_days = [local_day(value) for value in deadlines]
    if local_days and max(local_days) < current:
        return "ended"
    if deadline := event.get("application_deadline"):
        if opening := event.get("application_start"):
            if current < local_day(opening):
                return "upcoming"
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
    for field in DATE_FIELDS:
        event[field] = sources.iso(event.get(field))
    if not any(event[key] for key in DATE_FIELDS):
        raise ValueError("missing verifiable schedule")
    if event["event_start"] and event["event_end"] and event["event_start"][:10] > event["event_end"][:10]:
        raise ValueError("event ends before it starts")
    if event.get("application_start"):
        event["application_start"] = sources.iso(event["application_start"])
    country = (event.get("country") or "").strip().upper()
    event["country"] = country if re.fullmatch("[A-Z]{2}", country) else ""
    if event.get("source") in DOMESTIC_SOURCES and event["mode"] == "online":
        event["country"] = ""
    if event.get("korea_eligible") is not None and not isinstance(event["korea_eligible"], bool):
        raise ValueError("invalid Korean eligibility")
    event["scale"] = scale(event)
    return event


def merge(events, incoming, review, current, overrides):
    event = normalize(incoming)
    aliases = overrides["aliases"]
    names = {key_title(previous): previous for previous in events.values() if previous.get("official_url")}
    same_url = next((previous for previous in events.values() if previous["official_url"] == event["official_url"]), None)
    lookup = aliases.get(event["official_url"], event["id"])
    previous = events.get(lookup) or same_url
    source = event.get("source", "")
    discovered = source in DOMESTIC_SOURCES or source == "EvalAI" or source.startswith("OpenAI 웹 검색") or social_search.platform_for(event.get("discovery_url", ""))
    if not previous and discovered and event_status(event, current) == "ended":
        return None
    if not previous and (same_name := names.get(key_title(event))):
        if same_name["status"] != "ended":
            review.append({"url": event["official_url"], "matched_url": same_name["official_url"], "message": "같은 이름의 대회가 다른 주소에 있습니다."})
            return None
    day = current.isoformat()
    if previous:
        event["id"] = previous["id"]
        expected = previous["official_url"]
        if expected != event["official_url"]:
            dates_conflict = any(
                previous.get(k) and event.get(k) and previous[k] != event[k] for k in DATE_FIELDS
            )
            if dates_conflict and event["id"] not in overrides["events"]:
                review.append({"url": event["official_url"], "matched_url": expected, "message": "공식 출처 간 일정이 다릅니다."})
                return None
            event = {**event, **previous}
        # Keep richer fields if a lightweight refresh omits them.
        for key in (*DATE_FIELDS, "application_start", "organizer", "country", "location", "eligible_regions", "eligibility", "prize", "participants", "korea_eligible"):
            if event.get(key) in ("", None) and previous.get(key) not in ("", None):
                event[key] = previous[key]
        event["discovery_url"] = previous.get("discovery_url") or event.get("discovery_url")
        if previous.get("source") in DOMESTIC_SOURCES:
            event["source"] = previous["source"]
        event["first_seen"] = previous.get("first_seen", day)
    else:
        event["first_seen"] = day
    event["last_verified"] = day
    event = normalize({**event, **overrides["events"].get(event["id"], {})})
    event["status"] = event_status(event, current)
    comparable = {"last_verified"}
    different = not previous or {k: v for k, v in previous.items() if k not in comparable} != {
        k: v for k, v in event.items() if k not in comparable
    }
    events[event["id"]] = event
    return "new" if not previous else "changed" if different else "unchanged"


def rotating(items, count, day):
    if not items or count <= 0:
        return []
    offset = day.toordinal() * count
    return [items[(offset + index) % len(items)] for index in range(min(count, len(items)))]


def source_jobs(config, day, smoke):
    jobs = [("Devpost", sources.devpost, ""), ("MLH", sources.mlh, ""), ("DrivenData", sources.drivendata, "")]
    if smoke:
        return jobs
    searches = config["searches"]
    for name in korea.PLATFORMS:
        jobs.append((name, lambda name=name: korea.listing(name), ""))
    jobs.extend(korea.organizer_jobs())
    jobs.extend(korean_feeds.jobs(day))
    if social_search.available():
        for template in rotating(searches.get("korean_index", []), 3, day):
            query = template.format(year=day.year, month=day.month)
            jobs.append((korea.INDEX, lambda query=query: korea.indexed(query, day), query))
    jobs.append(("EvalAI", lambda: sources.evalai(day), ""))
    if os.getenv("KAGGLE_API_TOKEN"):
        jobs.append(("Kaggle", sources.kaggle, ""))
    for feed in config["feeds"]:
        if feed["name"] != "DrivenData":
            jobs.append((feed["name"], lambda feed=feed: sources.listing(feed), ""))
    for account in config["x_accounts"]:
        jobs.append(("X", lambda account=account: sources.x_posts(account), ""))
    for account in config["instagram_accounts"]:
        if os.getenv("ENABLE_INSTALOADER") == "1":
            jobs.append(("Instagram", lambda account=account: sources.instagram_posts(account), ""))
    limit = config["social_daily_queries"]
    for platform in social_search.PLATFORMS:
        queries = rotating(searches["social"][platform], min(1, limit), day)
        queries.extend(rotating(searches["regional"], limit - len(queries), day))
        for query in queries:
            if platform == "Threads":
                jobs.append(("Threads", lambda query=query: sources.threads_posts(query), query))
            if social_search.available():
                jobs.append((social_search.indexed_name(platform),
                             lambda platform=platform, query=query: social_search.indexed_posts(platform, query, day), query))
    return jobs


def discovery_jobs(config, ai, day, stats):
    limit = min(10, config["discovery_daily_queries"])
    if not ai.key or limit <= 0:
        return []
    missing = tuple(platform for platform in social_search.PLATFORMS if not (
        stats.get(platform, {}).get("found") or stats.get(social_search.indexed_name(platform), {}).get("found")
    ))
    searches = config["searches"]
    jobs = []
    for label, kind in (("경진대회", "competition"), ("해커톤", "hackathon")):
        for query in rotating(searches[kind], int(len(jobs) < limit), day):
            name = "OpenAI 웹 검색 · " + label
            jobs.append((name, lambda query=query, kind=kind: ai.discover(query, kind=kind, day=day), query))
    for query in rotating(searches.get("korean_web", []), int(len(jobs) < limit), day):
        query = query.format(year=day.year, month=day.month)
        jobs.append((korea.OPENAI, lambda query=query: ai.discover(query, korean=True, day=day), query))
    if missing and len(jobs) < limit:
        query = "AI hackathon registration or machine learning competition submission deadline"
        jobs.append(("OpenAI 소셜 검색", lambda: ai.discover(query, missing, day=day), query))
    for query in rotating(searches["regional"], limit - len(jobs), day):
        jobs.append(("OpenAI 웹 검색 · 지역", lambda query=query: ai.discover(query, day=day), query))
    return jobs


def collect_job(job):
    name, run, query = job
    found = []
    error = None
    try:
        for candidate in run():
            found.append(candidate)
    except (OSError, ValueError, KeyError, TypeError, StopIteration, RuntimeError) as exc:
        error = failure(exc)
    except Exception as exc:
        # Integrations include external subprocesses and libraries with their own exception types.
        error = type(exc).__name__
    return name, found, error, query


def collect_jobs(executor, jobs, stats, candidates):
    for name, found, error, query in executor.map(collect_job, jobs):
        summary = stats.setdefault(name, {"found": 0, "new": 0, "changed": 0, "verified": 0, "errors": [], "successful_jobs": 0})
        if query:
            summary.setdefault("queries", {})[query] = {"found": len(found), "verified": 0, "new": 0, "error": error}
            found = [{**candidate, "source": name, "keyword": query} for candidate in found]
        summary["found"] += len(found)
        if error:
            summary["errors"].append(error)
        else:
            summary["successful_jobs"] += 1
        candidates.extend(found)


def failure(exc):
    return f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__ + (
        f" ({exc})" if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else ""
    )


def work(state_dir, site_dir, smoke=False):
    config = read(ROOT / "config/sources.json", {})
    overrides = read(ROOT / "config/overrides.json", {"aliases": {}, "events": {}})
    published = read(site_dir / "events.json", {"events": []})
    review_state = read(state_dir / "review.json", [])
    previous_report = read(state_dir / "report.json", {})
    previous_failure_days = previous_report.get("failure_days", {})
    events = {event["id"]: event for event in published["events"]}
    previous_catalog = json.dumps(published["events"], sort_keys=True)
    cache = read(state_dir / "cache.json", {})
    ai = OpenAI()
    day = today()
    review = []
    stats = {}
    candidates = []
    with ThreadPoolExecutor(max_workers=8) as executor:
        collect_jobs(executor, source_jobs(config, day, smoke), stats, candidates)
        if not smoke:
            collect_jobs(executor, discovery_jobs(config, ai, day, stats), stats, candidates)
    structured = [candidate for candidate in candidates if "event" in candidate]
    discovered = [candidate for candidate in candidates if "event" not in candidate]
    priority = []
    if ai.key and not smoke:
        # First cover each reporting channel, then work through their remaining links.
        korean_searches = {korea.INDEX, korea.OPENAI}
        direct_urls = {candidate["url"] for candidate in discovered
                       if candidate["source"] in DOMESTIC_SOURCES - korean_searches}
        known_urls = {event["official_url"] for event in events.values()}
        groups = {}
        for candidate in discovered:
            key = (candidate["source"], candidate.get("keyword", ""))
            groups.setdefault(key, []).append(candidate)
        for key, group in groups.items():
            if key[0] in DOMESTIC_SOURCES:
                count = 2 if key[0] in {*korea.PLATFORMS, korea.OPENAI} else 1
                if key[0] == korean_feeds.NAME_DIRECTORY:
                    count = 3
                fresh, known = [], []
                for candidate in group:
                    (known if candidate["url"] in known_urls else fresh).append(candidate)
                if key[0] in korean_searches:
                    fresh.sort(key=lambda candidate: candidate["url"].split("?", 1)[0].rstrip("/") in direct_urls)
                priority.extend(fresh[:count])
                groups[key] = fresh[count:] + known
            elif key[0] == "OpenAI 웹 검색 · 경진대회":
                priority.extend(group[:3])
                groups[key] = group[3:]
            elif key[0] == "EvalAI":
                priority.extend(group[:2])
                groups[key] = group[2:]
            elif not key[1]:
                offset = (day.toordinal() * 3) % len(group)
                groups[key] = group[offset:] + group[:offset]
        ranked = []
        names = list(groups)
        start = day.toordinal() % max(1, len(names))
        names = names[start:] + names[:start]
        for index in range(max(map(len, groups.values()), default=0)):
            ranked.extend(groups[name][index] for name in names if index < len(groups[name]))
        discovered = ranked
    prior = [
        {"source": event["source"], "url": event["official_url"], "kind": event["kind"],
         "discovery_url": event.get("discovery_url")}
        for event in sorted(events.values(), key=lambda item: (item.get("last_verified", ""), item["id"]))
        if event["status"] not in {"ended", "cancelled"} and event["source"] in stats
    ][:3]
    normalized_urls = set()
    checked = set()
    social_checks = {}
    consumed = 0
    limit = min(40, config["detail_daily_limit"])
    queue = deque(structured + priority + prior + discovered)
    while queue:
        candidate = queue.popleft()
        name = candidate["source"]
        try:
            url = canonical(candidate["url"])
            if comparison_source(url) or comparison_source(candidate.get("discovery_url") or ""):
                continue
            context = candidate.get("discovery_url", "") if candidate.get("match_social_context") else ""
            link_key = (url, context)
            if url in checked or link_key in normalized_urls:
                continue
            normalized_urls.add(link_key)
            if candidate.get("social_page"):
                platform = social_search.platform_for(url)
                if ai.key and consumed < limit and social_checks.get(platform, 0) < 2:
                    social_checks[platform] = social_checks.get(platform, 0) + 1
                    discovered_links = list(social_search.official_links(candidate))
                    # Later extraction uses the exact linked official page.
                    queue.extendleft(reversed(discovered_links))
                continue
            if "event" in candidate:
                event = {**candidate["event"], "official_url": url}
            else:
                if not ai.key or consumed >= limit or smoke:
                    continue
                consumed += 1
                event = ai.extract(candidate, cache)
                if not event:
                    continue
            event = {**event, "source": name, "discovery_url": candidate.get("discovery_url") or url}
            outcome = merge(events, event, review, day, overrides)
            if outcome:
                checked.add(event["official_url"])
                summary = stats[name]
                summary["verified"] += 1
                if outcome in {"new", "changed"}:
                    summary[outcome] += 1
                if keyword := candidate.get("keyword"):
                    row = summary["queries"][keyword]
                    row["verified"] += 1
                    row["new"] += int(outcome == "new")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            stats[name]["errors"].append(failure(exc))
            if isinstance(exc, ValueError) and str(exc) == "official date evidence needs review":
                review.append({"url": candidate["url"], "message": "공고 일정의 근거를 확인해 주세요."})
            elif candidate.get("korean_notice") and isinstance(exc, (URLError, TimeoutError)):
                if not isinstance(exc, HTTPError) or exc.code >= 500:
                    if not any(event["official_url"] == url for event in events.values()):
                        review.append({"url": url, "message": "발견한 공식 공고에 접속할 수 없습니다. 원문과 일정을 확인해 주세요."})
    for event_id, event in events.items():
        patch = overrides["events"].get(event_id, {})
        events[event_id] = normalize({**event, **patch}) if patch else event
        events[event_id]["status"] = event_status(events[event_id], day)

    # Hold pending discrepancies across source outages and clear only after a successful refresh or explicit acknowledgement.
    resolved = set(overrides.get("resolved_review_urls", []))
    accumulated = {item["url"]: item for item in review_state if item["url"] not in checked and item["url"] not in resolved}
    accumulated.update({item["url"]: item for item in review if item["url"] not in resolved})
    failure_days = {}
    for name, summary in stats.items():
        if summary["errors"]:
            first = previous_failure_days.get(name, {})
            count = first.get("count", 0)
            if first.get("date") != day.isoformat():
                count += 1
            failure_days[name] = {"date": day.isoformat(), "count": count}
    report = {
        "date": day.isoformat(), "sources": stats, "confirmed": len(events),
        "openai_enabled": bool(ai.key), "openai_model": ai.model if ai.key else None,
        "searxng_enabled": social_search.available(),
        "detail_checks": consumed, "openai_extraction_requests": ai.extraction_requests, "failure_days": failure_days,
        "review_count": len(accumulated), "verified_today": len(checked),
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    output = sorted(events.values(), key=lambda event: event["id"])
    changed = json.dumps(output, sort_keys=True) != previous_catalog
    save(state_dir / "cache.json", cache)
    save(state_dir / "review.json", list(accumulated.values()))
    save(state_dir / "report.json", report)
    if changed or not (site_dir / "events.json").exists():
        save(site_dir / "events.json", {
            "updated_at": datetime.now(SEOUL).isoformat(timespec="seconds"),
            "events": output,
        })
    if not checked and not any(item["successful_jobs"] for item in stats.values()):
        raise SystemExit("Every source failed. The previous confirmed catalogue has been retained.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--site-dir", type=Path, default=ROOT / "site")
    parser.add_argument("--smoke", action="store_true", help="Only use direct, unauthenticated event data.")
    options = parser.parse_args()
    work(options.state_dir, options.site_dir, options.smoke)


if __name__ == "__main__":
    main()
