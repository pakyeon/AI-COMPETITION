"""Daily collection, merge, review and publication data."""

import argparse
import json
import os
import re
import unicodedata
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError, URLError

from .catalogue import DOMESTIC_SOURCES, event_status, identifier, normalize, scale
from .network import canonical, excluded_source, index_only_source
from .openai_client import OpenAI
from .schedule import SEOUL, SCHEDULE_FIELDS, in_window, retention_window
from .storage import load_catalogue, read, save, save_refresh
from . import genrank, korea, korean_feeds, signed_social, social_search, sources

ROOT = Path(__file__).resolve().parent.parent
RECHECK_INTERVAL = timedelta(days=30)
PUBLICATION_CHECK = timedelta(days=7)


def today():
    return datetime.now(SEOUL).date()


def key_name(value):
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return re.sub(r"[^\w]", "", normalized)


def alternate_title(event):
    title = unicodedata.normalize("NFKC", event["title"]).casefold()
    return re.sub(r"[^\w]", "", re.sub(r"(ai|인공지능)\s*활용(?=\s|$)", r"\1 ", title))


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
        jobs.append((genrank.INDEX, lambda: genrank.indexed(day), genrank.QUERY))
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
    for account in config["instagram_accounts"]:
        if os.getenv("ENABLE_INSTALOADER") == "1":
            jobs.append(("Instagram", lambda account=account: sources.instagram_posts(account), ""))
    limit = config["social_daily_queries"]
    for platform in social_search.PLATFORMS:
        queries = rotating(searches["social"][platform], min(1, limit), day)
        languages = searches["social"].get(platform + "_global", searches["regional"])
        queries.extend(rotating(languages, limit - len(queries), day))
        for i, query in enumerate(queries):
            if platform == "Threads":
                jobs.append(("Threads", lambda query=query: sources.public_posts(query), query))
            if social_search.available():
                domain = "threads.com" if platform == "Threads" and i == 0 else None
                job = (social_search.indexed_name(platform),
                       lambda platform=platform, query=query, domain=domain: social_search.indexed_posts(
                           platform, query, day, domain=domain), query)
                if domain:
                    jobs.insert(0, job)
                else:
                    jobs.append(job)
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
    threads = stats.get("Threads", {})
    for label, kind in (("경진대회", "competition"), ("해커톤", "hackathon")):
        for query in rotating(searches[kind], int(len(jobs) < limit), day):
            if kind == "hackathon" and "Threads" in missing and (threads.get("errors") or threads.get("paused")):
                query += (". Include events announced on Threads where possible. "
                          "Follow leads to the organizer and cite the official event page only.")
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


def source_stats():
    return {"found": 0, "new": 0, "changed": 0, "verified": 0, "errors": [], "successful_jobs": 0,
            "detail_checks": 0, "detail_deferred": 0, "detail_no_event": 0, "date_review": 0}


def collect_direct(jobs, stats, candidates, day, previous):
    """Isolate query errors but respect platform-wide anonymous limits."""
    for name, run, term in jobs:
        row = stats.setdefault(name, source_stats())
        last = previous.get("sources", {}).get(name, {})
        if last.get("retry_on", "") > day.isoformat():
            for key in ("retry_on", "limit_streak"):
                if key in last:
                    row[key] = last[key]
            row["paused"] = True
        if "retry_on" in row:
            row.setdefault("skipped", []).append(term)
            continue
        query = {"found": 0, "new": 0, "verified": 0, "error": None}
        row.setdefault("queries", {})[term] = query
        try:
            count, found = run()
        except (sources.SocialError, ValueError, OSError, KeyError, TypeError, AttributeError) as exc:
            reason = str(exc) if isinstance(exc, sources.SocialError) else type(exc).__name__
            query["error"] = reason
            row["errors"].append(reason)
            if reason in {"rate_limited", "login_required", "tool_unavailable"}:
                wait = 1
                if reason == "rate_limited":
                    streak = min(3, last.get("limit_streak", 0) + 1)
                    row["limit_streak"] = streak
                    wait = 2 ** (streak - 1)
                row["retry_on"] = (day + timedelta(days=wait)).isoformat()
            continue
        query.update(rows=count, found=len(found), result="matched" if found else "irrelevant" if count else "empty")
        row["successful_jobs"] += 1
        row["found"] += len(found)
        candidates.extend({**item, "keyword": term} for item in found)


def collect_jobs(executor, jobs, stats, candidates):
    for name, found, error, query in executor.map(collect_job, jobs):
        summary = stats.setdefault(name, source_stats())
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
    if isinstance(exc, URLError) and not isinstance(exc, HTTPError):
        return f"URLError ({type(exc.reason).__name__})"
    return f"HTTP {exc.code}" if isinstance(exc, HTTPError) else type(exc).__name__ + (
        f" ({exc})" if isinstance(exc, ValueError) and not isinstance(exc, json.JSONDecodeError) else ""
    )


def recover_discovery(stats, candidates, day):
    """Keep direct errors visible and record the alternative that actually supplied coverage."""
    for name in ("DACON", "Threads"):
        summary = stats.get(name)
        if not summary:
            continue
        if name == "Threads":
            if summary["found"] and not summary["errors"]:
                continue
        elif not summary["errors"] or summary["successful_jobs"]:
            continue
        try:
            if name == "DACON" and social_search.available():
                found = list(korea.indexed("site:dacon.io/competitions AI 경진대회 참가 접수", day))
                links = [(row["url"], "") for row in found]
                for item in korea.dacon_links(links, "https://dacon.io/competitions"):
                    candidates.append(item)
                    summary["found"] += 1
                if summary["found"]:
                    summary["fallback"] = {"route": korea.INDEX, "found": summary["found"]}
            elif social_search.available():
                route = social_search.indexed_name(name)
                index = stats.setdefault(route, source_stats())
                if not index["found"]:
                    posts = social_search.fallback_posts(day)
                    candidates.extend(posts)
                    index["found"] += len(posts)
                    index["successful_jobs"] += 1
                if index["found"]:
                    summary["fallback"] = {"route": route, "found": index["found"]}
        except (OSError, ValueError) as exc:
            summary["errors"].append(failure(exc))


def listing_urls(config):
    """Directories lead to announcements but never identify a particular event."""
    return {canonical(feed["url"]) for feed in config["feeds"]} | {
        canonical(feed[0]) for feed in (*korea.PLATFORMS.values(), *korean_feeds.FEEDS.values())
    } | {canonical(url) for url in korean_feeds.BOARDS.values()} | {
        "https://aifactory.page/en/community", "https://aifactory.page/ko/community", korean_feeds.DIRECTORY}


def unresolved_fields(url, event, fields, overrides):
    # The evidence checker retains a verified date even when the advertised time
    # cannot be confirmed. Only a missing calendar day needs manual review.
    event_id = overrides["aliases"].get(url) or identifier(event or {"official_url": url})
    manual = overrides["events"].get(event_id, {})
    return [key for key in fields if key not in manual and not (event or {}).get(key)]


def prioritize_details(discovered, events, day):
    korean_searches = {korea.INDEX, korea.OPENAI}
    global_competitions = "OpenAI 웹 검색 · 경진대회"
    reserve = {korea.INDEX: 2, korea.OPENAI: 2, global_competitions: 2}
    # Follow one result from each public social index before the detail
    # budget fills up with ordinary listing pages.
    reserve.update({social_search.indexed_name(platform): 1 for platform in social_search.PLATFORMS})
    reserve.update({"Threads": 1, "OpenAI 소셜 검색": 1})
    reserve.update({signed_social.name(p): 1 for p in signed_social.PLATFORMS})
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
        if candidate.get("signed") and not candidate.get("social_links"):
            # Without a public link we cannot verify this post independently.
            continue
        if reserve.get(name, 0) and url not in direct_urls:
            priority.append(candidate)
            reserve[name] -= 1
        elif name in DOMESTIC_SOURCES - korean_searches and len(direct) < 8:
            direct.append(candidate)
        else:
            continue
        selected.add(url)
    # Use at most one signed and one public result per platform before
    # considering a second anonymous source. Do not raise the detail limit.
    if any(item.get("signed") for item in priority):
        priority.sort(key=lambda item: not item.get("signed"))
    return priority + direct, ranked + invalid


def load_cache(state_dir, day):
    path = state_dir / "state/cache.json"
    cache = read(path if path.exists() else state_dir / "cache.json", {})
    for url, item in list(cache.items()):
        if not item.get("event"):
            cached_on = date.fromisoformat(item.setdefault("cached_on", day.isoformat()))
            if day - cached_on >= RECHECK_INTERVAL:
                del cache[url]
    return cache


def due_reviews(pending, resolved, events, day, stats):
    # One normal recheck plus one retry after a failed request, within the
    # existing detail budget. A broken link must not stall all other rechecks.
    selected = []
    for item in sorted(pending, key=lambda row: (bool(row.get("last_error")), row["review_after"])):
        if date.fromisoformat(item["review_after"]) > day:
            continue
        url = canonical(item["url"])
        if (url in resolved or excluded_source(url) or index_only_source(url)
                or (selected and not item.get("last_error"))):
            continue
        existing = next((event for event in events.values() if event["official_url"] == url), {})
        source = existing.get("source") or item.get("source") or "공고 재검증"
        stats.setdefault(source, source_stats())
        selected.append({"source": source, "url": url, "kind": existing.get("kind"), "recheck": True})
        if len(selected) == 2:
            break
    return selected


def work(state_dir, site_dir, smoke=False):
    config = read(ROOT / "config/sources.json", {})
    overrides = read(ROOT / "config/overrides.json", {"aliases": {}, "events": {}})
    if (state_dir / "state").exists() or (state_dir / "events").exists():
        published = load_catalogue(state_dir)
    else:
        # Import the old monolithic catalogue only on the first refresh.
        published = read(site_dir / "events.json", {"events": []})
    review_state = [item for item in read(state_dir / "review.json", []) if not excluded_source(item["url"])]
    previous_report = read(state_dir / "report.json", {})
    previous_failure_days = previous_report.get("failure_days", {})
    superseded = {canonical(url) for url in overrides.get("superseded_notice_urls", [])}
    events = {event["id"]: event.copy() for event in published["events"]
              if canonical(event["official_url"]) not in superseded}
    ai = OpenAI()
    day = today()
    window = retention_window(day)
    cache = load_cache(state_dir, day)
    directories = listing_urls(config)
    resolved = directories | superseded | {canonical(url) for url in overrides.get("resolved_review_urls", [])}
    next_review = (day + RECHECK_INTERVAL).isoformat()
    for item in review_state:
        item.setdefault("review_after", next_review)
    review = []
    stats = {}
    candidates = []
    with ThreadPoolExecutor(max_workers=8) as executor:
        jobs = source_jobs(config, day, smoke)
        direct = [job for job in jobs if job[0] == "Threads"]
        collect_jobs(executor, [job for job in jobs if job[0] != "Threads"], stats, candidates)
        if not smoke:
            collect_direct(direct, stats, candidates, day, previous_report)
            recover_discovery(stats, candidates, day)
            if directory := os.getenv("SOCIAL_RESULTS_DIR"):
                for platform in signed_social.PLATFORMS:
                    row, signed = signed_social.results(Path(directory), platform)
                    stats[signed_social.name(platform)] = {**source_stats(), **row}
                    candidates.extend(signed)
            collect_jobs(executor, discovery_jobs(config, ai, day, stats), stats, candidates)
    progress = social_search.PostProgress()
    candidates = list(progress.select(candidates))
    for candidate in candidates:
        if candidate.get("closed"):
            summary = stats[candidate["source"]]
            summary["closed"] = summary.get("closed", 0) + 1
    candidates = [candidate for candidate in candidates if not candidate.get("closed")]
    structured = [candidate for candidate in candidates if "event" in candidate]
    discovered = [candidate for candidate in candidates if "event" not in candidate]
    index_only = [candidate for candidate in discovered if index_only_source(candidate["url"])]
    discovered = [candidate for candidate in discovered if not index_only_source(candidate["url"])]
    official_texts = {item["url"]: item["official_text"] for item in discovered if item.get("official_text")}
    priority, discovered = prioritize_details(discovered, events, day) if ai.key and not smoke else ([], discovered)
    prior = [
        {"source": event["source"], "url": event["official_url"], "kind": event["kind"],
         "discovery_url": event.get("discovery_url")}
        for event in sorted(events.values(), key=lambda item: (item.get("last_verified", ""), item["id"]))
        if event["status"] not in {"ended", "cancelled"} and event["source"] in stats and in_window(event, window)
        and not excluded_source(event["official_url"]) and not index_only_source(event["official_url"])
    ][:3]
    verified_editions = {
        match[1] for event in events.values()
        if index_only_source(event["official_url"])
        if (match := genrank.announcement(event["official_url"], day, genrank.edition_hint(event["title"])))
    }
    indexed_notices = verified_editions.copy()
    normalized_urls = set()
    checked = set()
    redirects = set()
    excluded = set()
    social_checks = {}
    consumed = 0
    limit = min(40, config["detail_daily_limit"])
    rechecks = due_reviews(review_state, resolved, events, day, stats) if ai.key and not smoke and limit else []
    review_dates = {canonical(item["url"]): item["review_after"] for item in review_state}
    pending = {canonical(item["url"]): item for item in review_state}
    queue = deque(index_only + structured + rechecks + priority + prior + discovered)
    while queue:
        candidate = queue.popleft()
        name = candidate["source"]
        try:
            url = canonical(candidate["url"])
            if url in directories or excluded_source(url) or excluded_source(candidate.get("discovery_url") or ""):
                continue
            if url in superseded:
                progress.mark(candidate, "duplicate")
                continue
            if index_only_source(url):
                # An undated landing page needs an explicit edition from search;
                # it is not a separate event from the dated notice.
                match = genrank.announcement(url, day, candidate.get("index_edition"))
                if match:
                    notice, edition = match
                    if notice not in resolved and edition not in resolved and edition not in indexed_notices:
                        indexed_notices.add(edition)
                        review.append({"url": notice, "source": name, "index_edition": edition,
                                       "message": "검색에서 발견한 젠랭크 공식 공고입니다. 원문과 일정을 확인해 주세요."})
                continue
            context = candidate.get("discovery_url", "") if candidate.get("match_social_context") else ""
            link_key = (url, context)
            if url in checked or link_key in normalized_urls:
                if not candidate.get("social_page"):
                    progress.mark(candidate, "duplicate")
                continue
            normalized_urls.add(link_key)
            if candidate.get("social_page"):
                platform = social_search.platform_for(url)
                if candidate.get("signed") and not candidate.get("social_links"):
                    continue
                if ai.key and consumed < limit and social_checks.get(platform, 0) < 2:
                    social_checks[platform] = social_checks.get(platform, 0) + 1
                    stats[name]["posts_checked"] = stats[name].get("posts_checked", 0) + 1
                    progress.mark(candidate, "checked")
                    direct_paused = bool(stats.get(platform, {}).get("retry_on") or candidate.get("signed"))
                    discovered_links = list(social_search.official_links(candidate, allow_direct=not direct_paused))
                    if discovered_links:
                        progress.mark(candidate, "linked")
                    if platform:
                        queue.extend(discovered_links[1:])
                        discovered_links = discovered_links[:1]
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
                progress.mark(candidate, "detailed")
                if candidate.get("recheck"):
                    review_dates[url] = (day + timedelta(days=1)).isoformat()
                if url in official_texts:
                    candidate = {**candidate, "official_text": official_texts[url]}
                waiting = pending.get(url, {}).get("awaiting_schedule")
                if waiting:
                    candidate = {**candidate, "awaiting_schedule": True}
                previous_result = cache.get(url)
                event, unverified = ai.extract(candidate, cache)
                if candidate.get("recheck"):
                    review_dates[url] = next_review
                    pending[url].pop("last_error", None)
                if waiting and previous_result is not None and previous_result is cache.get(url) and not event:
                    # A reviewer confirmed the organizer has not published exact
                    # dates. Revisit the page without re-buying the same extraction.
                    if candidate.get("recheck"):
                        review_dates[url] = (day + PUBLICATION_CHECK).isoformat()
                    continue
                unverified = unresolved_fields(url, event, unverified, overrides)
                if unverified:
                    stats[name]["date_review"] += 1
                    review.append({"url": url, "source": name, "fields": unverified, "message": "공고 일정의 근거를 확인해 주세요."})
                if not event:
                    stats[name]["detail_no_event"] += 1
                    # A fresh, definitive ineligible result supersedes a
                    # previous lead. Network failures and partial dates do not.
                    if ((candidate.get("recheck") or waiting) and not unverified and url in cache and previous_result is not cache[url]
                            and not cache[url].get("event") and not pending[url].get("matched_url")
                            and not any(row["official_url"] == url for row in events.values())):
                        resolved.add(url)
                    continue
            if canonical(event["official_url"]) in superseded:
                progress.mark(candidate, "duplicate")
                continue
            event = {**event, "source": name, "discovery_url": candidate.get("discovery_url") or url}
            outcome = merge(events, event, review, day, overrides)
            progress.mark(candidate, "dated")
            if outcome == "outside_window":
                excluded.add(url)
            elif outcome:
                progress.mark(candidate, "verified")
                progress.mark(candidate, "new" if outcome == "new" else "duplicate")
                checked.add(event["official_url"])
                if event["official_url"] != url:
                    redirects.add(url)
                summary = stats[name]
                summary["verified"] += 1
                if outcome in {"new", "changed"}:
                    summary[outcome] += 1
                if keyword := candidate.get("keyword"):
                    row = summary["queries"][keyword]
                    row["verified"] += 1
                    row["new"] += int(outcome == "new")
        except (OSError, ValueError, KeyError, TypeError) as exc:
            progress.mark(candidate, "error")
            stats[name]["errors"].append(failure(exc))
            if candidate.get("recheck"):
                pending[canonical(candidate["url"])]["last_error"] = failure(exc)
            if candidate.get("korean_notice") and isinstance(exc, (URLError, TimeoutError)):
                if not isinstance(exc, HTTPError) or exc.code >= 500:
                    if not any(event["official_url"] == url for event in events.values()):
                        review.append({"url": url, "message": "발견한 공식 공고에 접속할 수 없습니다. 원문과 일정을 확인해 주세요."})
    if not checked and not any(item["successful_jobs"] for item in stats.values()):
        raise SystemExit("Every source failed. The previous confirmed catalogue has been retained.")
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
        if not result.get("event"):
            result.setdefault("cached_on", day.isoformat())
        elif not in_window(result["event"], window):
            outside_urls.add(url)
            del cache[url]
    outside_urls.difference_update(event["official_url"] for event in events.values())

    # Hold unresolved notices across source outages while no verified date places them outside the window.
    accumulated = {}
    for item in review_state + review:
        url = canonical(item["url"])
        if url in checked or url in redirects or url in resolved or url in outside_urls:
            continue
        edition = item.get("index_edition")
        if edition:
            if edition in resolved or edition in verified_editions:
                continue
            previous = next((key for key, row in accumulated.items() if row.get("index_edition") == edition), None)
            if previous is not None and previous != url:
                if genrank.preference(url, edition) <= genrank.preference(previous, edition):
                    continue
                del accumulated[previous]
        accumulated[url] = {**item, "url": url}
    # A successful partial extraction can still leave another field unresolved.
    accumulated.update({item["url"]: item for item in review
                        if "fields" in item and item["url"] not in resolved and item["url"] not in outside_urls})
    for url, item in accumulated.items():
        item["review_after"] = review_dates.get(url, next_review)
    failure_days = {}
    for name, summary in stats.items():
        if summary.get("paused") and name in previous_failure_days:
            failure_days[name] = previous_failure_days[name]
        elif summary["errors"]:
            first = previous_failure_days.get(name, {})
            count = first.get("count", 0)
            if first.get("date") != day.isoformat():
                count += 1
            failure_days[name] = {"date": day.isoformat(), "count": count}
    waiting_count = sum(1 for item in accumulated.values() if item.get("awaiting_schedule") and not item.get("last_error"))
    report = {
        "date": day.isoformat(), "sources": stats, "confirmed": len(events),
        "social_posts": progress.counts(),
        "openai_enabled": bool(ai.key), "openai_model": ai.model if ai.key else None,
        "searxng_enabled": social_search.available(),
        "detail_checks": consumed, "openai_extraction_requests": ai.extraction_requests, "failure_days": failure_days,
        "review_count": len(accumulated) - waiting_count, "awaiting_schedule": waiting_count, "verified_today": len(checked),
        "retention": {
            "start": window[0].isoformat(), "end": window[1].isoformat(),
            "excluded_candidates": len(excluded & outside_urls), "removed_events": count_before_pruning - len(events),
        },
    }
    print(json.dumps(report, indent=2, ensure_ascii=False))
    output = sorted(events.values(), key=lambda event: event["id"])
    updated_at = published.get("updated_at")
    if not updated_at or output != published["events"]:
        updated_at = datetime.now(SEOUL).isoformat(timespec="seconds")
    catalogue = {"updated_at": updated_at, "events": output}
    save_refresh(state_dir, site_dir, catalogue, cache, list(accumulated.values()), report, previous_report)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state-dir", type=Path, default=ROOT / "data")
    parser.add_argument("--site-dir", type=Path, default=ROOT / "site")
    parser.add_argument("--smoke", action="store_true", help="Only use direct, unauthenticated event data.")
    options = parser.parse_args()
    work(options.state_dir, options.site_dir, options.smoke)


if __name__ == "__main__":
    main()
