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
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError

from .network import canonical, comparison_source
from .openai_client import OpenAI
from .schedule import SEOUL, SCHEDULE_FIELDS, in_window, local_day, retention_window
from . import korea, korean_feeds, social_search, sources

ROOT = Path(__file__).resolve().parent.parent
LABELS = {"hackathon", "competition", "challenge"}
MODES = {"online", "onsite", "hybrid", "unknown"}
STATUSES = {"open", "upcoming", "scheduled", "ended", "cancelled"}
DOMESTIC_SOURCES = korea.DOMESTIC_SOURCES | korean_feeds.NAMES | {"DACON"}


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


def key_name(value):
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[^\w]", "", normalized)


def alternate_title(event):
    title = unicodedata.normalize("NFKC", event["title"]).casefold()
    return re.sub(r"[^\w]", "", re.sub(r"(ai|인공지능)\s*활용(?=\s|$)", r"\1 ", title))


def event_status(event, current):
    if event["status"] in {"cancelled", "ended"}:
        return event["status"]
    opening = event.get("application_start")
    if opening and current < local_day(opening):
        return "upcoming"
    deadlines = [event[key] for key in ("application_deadline", "submission_deadline") if event.get(key)]
    if event.get("event_end"):
        deadlines.append(event["event_end"])
    elif event.get("event_start"):
        deadlines.append(event["event_start"])
    local_days = [local_day(value) for value in deadlines]
    if local_days and max(local_days) < current:
        return "ended"
    if deadline := event.get("application_deadline"):
        if opening:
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
    for field in SCHEDULE_FIELDS:
        event[field] = sources.iso(event.get(field))
    if not any(event[key] for key in SCHEDULE_FIELDS):
        raise ValueError("missing verifiable schedule")
    if event["event_start"] and event["event_end"] and event["event_start"][:10] > event["event_end"][:10]:
        raise ValueError("event ends before it starts")
    if event["application_start"] and event["application_deadline"] and local_day(event["application_start"]) > local_day(event["application_deadline"]):
        raise ValueError("applications close before they open")
    if event["submission_start"] and event["submission_deadline"] and local_day(event["submission_start"]) > local_day(event["submission_deadline"]):
        raise ValueError("submissions close before they open")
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
    same_url = next((previous for previous in events.values() if previous["official_url"] == event["official_url"]), None)
    lookup = aliases.get(event["official_url"], event["id"])
    previous = events.get(lookup) or same_url
    day = current.isoformat()
    if previous:
        event["id"] = previous["id"]
        expected = previous["official_url"]
        if expected != event["official_url"]:
            dates_conflict = any(
                previous.get(k) and event.get(k) and previous[k] != event[k] for k in SCHEDULE_FIELDS
            )
            if dates_conflict and event["id"] not in overrides["events"]:
                review.append({"url": event["official_url"], "matched_url": expected, "message": "공식 출처 간 일정이 다릅니다."})
                return None
            # Keep the canonical URL and known details while accepting additional confirmed fields.
            event = {**event, **{key: value for key, value in previous.items() if value not in ("", None)}}
        # A date-only listing can confirm the day without repeating the official time.
        for key in SCHEDULE_FIELDS:
            value, previous_value = event[key], previous.get(key)
            if previous_value and (not value or previous_value.startswith(value + "T")):
                event[key] = previous_value
        for key in ("organizer", "country", "location", "eligible_regions", "eligibility", "prize", "participants", "korea_eligible"):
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
    window = retention_window(current)
    if not in_window(event, window):
        if previous:
            events[event["id"]] = event
        return "outside_window"
    if not previous:
        source = event.get("source", "")
        discovered = source in DOMESTIC_SOURCES or source == "EvalAI" or source.startswith("OpenAI 웹 검색") or social_search.platform_for(event.get("discovery_url", ""))
        if discovered and event["status"] == "ended":
            return None
        active = [
            item for item in events.values()
            if item["status"] not in {"ended", "cancelled"} and in_window(item, window)
        ]
        names = {key_name(item["title"]): item for item in active}
        same_name = names.get(key_name(event["title"]))
        if not same_name and event.get("organizer"):
            organizer = key_name(event["organizer"])
            alternate = alternate_title(event)
            same_name = next((item for item in active if key_name(item.get("organizer") or "") == organizer
                              and alternate_title(item) == alternate), None)
        if same_name:
            review.append({"url": event["official_url"], "matched_url": same_name["official_url"], "message": "같은 이름의 대회가 다른 주소에 있습니다."})
            return None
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
    jobs.append(("Zindi", sources.zindi, ""))
    if os.getenv("KAGGLE_API_TOKEN"):
        jobs.append(("Kaggle", sources.kaggle, ""))
    for feed in config["feeds"]:
        if feed["name"] != "DrivenData":
            jobs.append((feed["name"], lambda feed=feed: sources.listing(feed), ""))
    if config["x_accounts"]:
        jobs.append(("X", lambda: sources.x_timelines(config["x_accounts"]), ""))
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
        summary = stats.setdefault(name, {"found": 0, "new": 0, "changed": 0, "verified": 0, "errors": [], "successful_jobs": 0,
                                          "detail_checks": 0, "detail_deferred": 0, "detail_no_event": 0, "date_review": 0})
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


def prioritize_details(discovered, events, day):
    korean_searches = {korea.INDEX, korea.OPENAI}
    global_competitions = "OpenAI 웹 검색 · 경진대회"
    reserve = {korea.INDEX: 2, korea.OPENAI: 2, global_competitions: 2}
    known_urls = {event["official_url"] for event in events.values()}
    groups = {}
    invalid = []
    direct_urls = set()
    for candidate in discovered:
        try:
            url = canonical(candidate["url"])
        except ValueError:
            invalid.append(candidate)
            continue
        name = candidate["source"]
        if name in DOMESTIC_SOURCES - korean_searches:
            direct_urls.add(url)
        key = (name, candidate.get("keyword", ""))
        groups.setdefault(key, []).append({**candidate, "url": url})
    for key, group in groups.items():
        if key[0] in reserve:
            group.sort(key=lambda candidate: (
                candidate["url"] in known_urls,
                candidate["url"] in direct_urls,
            ))
        elif key[0] in DOMESTIC_SOURCES:
            group.sort(key=lambda candidate: candidate["url"] in known_urls)
        elif not key[1]:
            offset = (day.toordinal() * 3) % len(group)
            groups[key] = group[offset:] + group[:offset]

    names = list(groups)
    start = day.toordinal() % max(1, len(names))
    names = names[start:] + names[:start]
    ranked = [groups[name][index] for index in range(max(map(len, groups.values()), default=0))
              for name in names if index < len(groups[name])]
    priority, direct = [], []
    selected = set()
    for candidate in ranked:
        name = candidate["source"]
        url = candidate["url"]
        if url in selected or url in known_urls:
            continue
        if reserve.get(name, 0) and url not in direct_urls:
            priority.append(candidate)
            reserve[name] -= 1
        elif name in DOMESTIC_SOURCES - korean_searches and len(direct) < 8:
            direct.append(candidate)
        else:
            continue
        selected.add(url)
    return priority + direct, ranked + invalid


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
    window = retention_window(day)
    review = []
    stats = {}
    candidates = []
    with ThreadPoolExecutor(max_workers=8) as executor:
        collect_jobs(executor, source_jobs(config, day, smoke), stats, candidates)
        if not smoke:
            collect_jobs(executor, discovery_jobs(config, ai, day, stats), stats, candidates)
    structured = [candidate for candidate in candidates if "event" in candidate]
    discovered = [candidate for candidate in candidates if "event" not in candidate]
    priority, discovered = prioritize_details(discovered, events, day) if ai.key and not smoke else ([], discovered)
    prior = [
        {"source": event["source"], "url": event["official_url"], "kind": event["kind"],
         "discovery_url": event.get("discovery_url")}
        for event in sorted(events.values(), key=lambda item: (item.get("last_verified", ""), item["id"]))
        if event["status"] not in {"ended", "cancelled"} and event["source"] in stats and in_window(event, window)
    ][:3]
    normalized_urls = set()
    checked = set()
    excluded = set()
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
                if not ai.key or smoke:
                    continue
                if consumed >= limit:
                    stats[name]["detail_deferred"] += 1
                    continue
                consumed += 1
                stats[name]["detail_checks"] += 1
                event, unverified = ai.extract(candidate, cache)
                if unverified:
                    stats[name]["date_review"] += 1
                    review.append({"url": url, "fields": unverified, "message": "공고 일정의 근거를 확인해 주세요."})
                if not event:
                    stats[name]["detail_no_event"] += 1
                    continue
            event = {**event, "source": name, "discovery_url": candidate.get("discovery_url") or url}
            outcome = merge(events, event, review, day, overrides)
            if outcome == "outside_window":
                excluded.add(url)
            elif outcome:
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
            if candidate.get("korean_notice") and isinstance(exc, (URLError, TimeoutError)):
                if not isinstance(exc, HTTPError) or exc.code >= 500:
                    if not any(event["official_url"] == url for event in events.values()):
                        review.append({"url": url, "message": "발견한 공식 공고에 접속할 수 없습니다. 원문과 일정을 확인해 주세요."})
    count_before_pruning = len(events)
    outside_urls = excluded.copy()
    for event_id, event in list(events.items()):
        patch = overrides["events"].get(event_id, {})
        event = normalize({**event, **patch}) if patch else event
        if not in_window(event, window):
            outside_urls.add(event["official_url"])
            del events[event_id]
            continue
        event["status"] = event_status(event, day)
        events[event_id] = event
    for url, result in list(cache.items()):
        if result.get("event") and not in_window(result["event"], window):
            outside_urls.add(url)
            del cache[url]
    outside_urls.difference_update(event["official_url"] for event in events.values())

    # Hold unresolved notices across source outages while no verified date places them outside the window.
    resolved = {canonical(url) for url in overrides.get("resolved_review_urls", [])}
    accumulated = {}
    for item in review_state + review:
        url = canonical(item["url"])
        if url in checked or url in resolved or url in outside_urls:
            continue
        accumulated[url] = {**item, "url": url}
    # A successful partial extraction can still leave another field unresolved.
    accumulated.update({item["url"]: item for item in review
                        if "fields" in item and item["url"] not in resolved and item["url"] not in outside_urls})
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
        "retention": {
            "start": window[0].isoformat(), "end": window[1].isoformat(),
            "excluded_candidates": len(excluded & outside_urls), "removed_events": count_before_pruning - len(events),
        },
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
