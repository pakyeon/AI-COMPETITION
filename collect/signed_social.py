"""Run one signed-in search in an isolated Actions step, before the public collector.

Only candidate permalinks and external HTTPS links cross the step boundary in
runner-local temporary files. Neither session state nor post text is exported.
"""
import argparse
import json
import logging
import os
import re
import shutil
import time
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

from . import social_search, sources
from .network import excluded_source
from .schedule import SEOUL
from .storage import read

ROOT = Path(__file__).resolve().parent.parent
PLATFORMS = ("X", "Threads")
ERRORS = {"login_required", "access_denied", "rate_limited", "network_error", "unexpected_output",
          "tool_unavailable", "timeout", "invalid_session"}


def name(platform):
    return platform + " · 로그인"


def queries(platform, config, day):
    """One Korean and one rotating global search, with no event-specific terms."""
    terms = config["searches"]["social"]
    local, global_ = terms["Threads"], terms["Threads_global"]
    i = day.toordinal()
    if platform == "X":
        local, global_ = terms["X_ko"], terms["X_signed_global"]
    return [local[i % len(local)], global_[i % len(global_)]]


def session(platform, raw):
    try:
        host = "x.com" if platform == "X" else "threads.com"
        now = time.time()
        cookies = [c for c in json.loads(raw)["cookies"]
                   if c["domain"].lstrip(".") in {host, "www." + host} and c["value"]
                   and (c.get("expires", -1) <= 0 or c["expires"] > now)]
        required = {"auth_token", "ct0"} if platform == "X" else {"sessionid"}
        if not required <= {c["name"] for c in cookies}:
            raise sources.SocialError("login_required")
        return {"cookies": cookies, "origins": []}
    except (ValueError, AttributeError, TypeError, KeyError):
        raise sources.SocialError("invalid_session") from None


@contextmanager
def x_client(state, day):
    # Explicit client construction avoids all browser/profile auto-discovery.
    from twitter_cli.client import TwitterClient
    from twitter_cli.search import build_search_query

    values = {c["name"]: c["value"] for c in state["cookies"]}
    client = TwitterClient(values["auth_token"], values["ct0"],
                           rate_limit_config={"maxRetries": 0, "maxCount": 10})

    def search(term):
        query = build_search_query(term, since=(day - timedelta(days=7)).isoformat(),
                                   has=["links"], exclude=["retweets", "replies"])
        tweets = client.fetch_search(query, count=10, product="Latest")
        return [{"url": f"https://x.com/{t.author.screen_name}/status/{t.id}", "text": t.text, "urls": t.urls}
                for t in tweets if not (t.is_subscriber_only or t.is_promoted or t.is_retweet)]
    yield search


# Same public search page and permalink approach as threads-toolkit. Keep
# the session in one local Playwright context, without a remote actor or dataset.
THREAD_ROWS = r"""
anchors => {
    const rows = new Map();
    for (const a of anchors) {
        if (!/^\/@[\w.]+\/post\/[\w-]+\/?$/.test(a.pathname)) continue;
        const url = a.origin + a.pathname;
        if (rows.has(url)) continue;
        let card = a.closest('article, [role="article"], [data-pressable-container]');
        if (!card) {
            for (let el = a.parentElement; el && el !== document.body; el = el.parentElement) {
                const posts = new Set([...el.querySelectorAll('a[href*="/post/"]')].map(x => x.pathname));
                if (posts.size > 1 || el.matches('main,[role="main"]')) break;
                if (el.querySelector('[dir="auto"]') && el.innerText.length > 15) card = el;
            }
        }
        if (!card || card.querySelector('[aria-label*="Private profile" i]')) continue;
        rows.set(url, {url, text:card.innerText.slice(0,3000),
                       time:card.querySelector('time')?.dateTime,
                       urls:[...card.querySelectorAll('a[href^="https://"]')].map(x => x.href)});
        if (rows.size === 10) break;
    }
    return [...rows.values()];
}
"""


def threads_page(page, term, day):
    from playwright.sync_api import TimeoutError as PageTimeout

    query = urlencode({"q": term, "serp_type": "default", "filter": "recent"})
    response = page.goto("https://www.threads.com/search?" + query, wait_until="domcontentloaded", timeout=25000)
    if response and response.status == 429:
        raise sources.SocialError("rate_limited")
    if response and response.status == 403:
        raise sources.SocialError("access_denied")
    if response and response.status >= 500:
        raise sources.SocialError("network_error")
    if (response and response.status == 401) or urlsplit(page.url).path.startswith(("/login", "/accounts", "/challenge")):
        raise sources.SocialError("login_required")
    posts = page.locator('a[href*="/post/"]')
    login = page.locator('a[href^="/login"]:visible, input[type="password"]:visible').first
    try:
        posts.first.or_(login).first.wait_for(state="visible", timeout=12000)
    except PageTimeout:
        pass
    if login.is_visible() or urlsplit(page.url).hostname not in {"www.threads.com", "threads.com"}:
        raise sources.SocialError("login_required")
    # A stale session can silently return the public page with HTTP 200.
    if not page.locator('a[href="/activity"], a[href="/settings"], a[href^="/settings/"], '
                        '[aria-label="Create"], [aria-label="만들기"]').count():
        raise sources.SocialError("unexpected_output")
    if not posts.count():
        if page.get_by_text(re.compile(r"No results|검색 결과가 없", re.I)).first.is_visible():
            return []
        raise sources.SocialError("unexpected_output")
    rows = posts.evaluate_all(THREAD_ROWS)
    if not rows:
        raise sources.SocialError("unexpected_output")
    return [row for row in rows if not row.get("time") or row["time"][:10] >= (day - timedelta(days=7)).isoformat()]


@contextmanager
def threads_client(state, day):
    from playwright.sync_api import sync_playwright
    with sync_playwright() as driver:
        browser = driver.chromium.launch(executable_path=shutil.which("google-chrome") or shutil.which("chromium"))
        try:
            context = browser.new_context(storage_state=state, service_workers="block", accept_downloads=False)
            page = context.new_page()
            page.route("**/*", lambda route: route.abort() if route.request.resource_type in
                       {"image", "media", "font"} else route.continue_())
            yield lambda term: threads_page(page, term, day)
        finally:
            browser.close()


def public_link(link):
    """Unwrap external links without opening them under the signed-in session."""
    try:
        parts = urlsplit(link)
        if parts.hostname in {"l.threads.com", "l.threads.net", "l.instagram.com"}:
            parts = urlsplit(parse_qs(parts.query).get("u", [""])[0])
        if (parts.scheme != "https" or not parts.hostname or parts.username or parts.password
                or parts.port not in (None, 443) or len(link) > 2048):
            return None
        # Never hand token-bearing invitation or login links to public collectors.
        if any(re.search(r"token|password|secret|signature|session|auth|api_key", key, re.I)
               for key in parse_qs(parts.query, keep_blank_values=True)):
            return None
        url = urlunsplit(parts._replace(fragment=""))
        if not excluded_source(url) and (not sources.social_hosts(url) or parts.hostname == "t.co"):
            return url
    except (AttributeError, TypeError, ValueError):
        pass
    return None


def leads(platform, rows):
    # Prefer the expanded URL supplied by the search tool to a short link
    # embedded in the body, and unwrap Threads redirects before filtering.
    mapped = [{**row, "urls": [u for link in row.get("urls", []) if (u := public_link(link))]} for row in rows]
    expanded = {row["url"]: row["urls"] for row in mapped}
    for item in sources.social_records(platform, mapped, ""):
        if not item.get("social_page") or social_search.is_recap(item):
            continue
        url = urlsplit(item["url"])
        permalink = urlunsplit(url._replace(query="", fragment=""))
        if social_search.platform_for(permalink) != platform or url.port not in (443, None):
            continue
        links = list(dict.fromkeys(expanded.get(item["url"], []) +
                                 [link for raw in item.get("social_links", []) if (link := public_link(raw))]))
        links.sort(key=lambda link: urlsplit(link).hostname == "t.co")
        yield {"url": permalink, "links": links[:2]}


def error_code(exc):
    if isinstance(exc, sources.SocialError) and str(exc) in ERRORS:
        return str(exc)
    if isinstance(exc, ImportError):
        return "tool_unavailable"
    if type(exc).__name__ == "TimeoutError":
        return "timeout"
    if getattr(exc, "status_code", None) == 403:
        return "access_denied"
    return {"not_authenticated": "login_required", "rate_limited": "rate_limited",
            "network_error": "network_error", "query_id_error": "unexpected_output"}.get(
                getattr(exc, "error_code", ""), "network_error")


def run(platform, raw, day, config, previous, probe=False):
    result = {"status": "not_configured", "queries": 0, "rows": 0, "posts": []}
    if not raw:
        return result
    prior = previous.get("sources", {}).get(name(platform), {})
    if prior.get("retry_on", "") > day.isoformat():
        return dict(result, status="paused", retry_on=prior["retry_on"], limit_streak=prior.get("limit_streak", 1))
    client = x_client if platform == "X" else threads_client
    found = {}
    try:
        with client(session(platform, raw), day) as search:
            for term in queries(platform, config, day)[:1 if probe else 2]:
                rows = search(term)
                result["queries"] += 1
                result["rows"] += len(rows)
                for post in leads(platform, rows):
                    found.setdefault(post["url"], post)
        result["status"] = "ok" if result["rows"] else "empty"
    except Exception as exc:
        # Never include exception strings, response payloads, or browser logs.
        result["status"] = error_code(exc)
        if result["status"] == "rate_limited":
            count = min(3, prior.get("limit_streak", 0) + 1)
            result.update(limit_streak=count, retry_on=(day + timedelta(days=2 ** (count - 1))).isoformat())
    result["posts"] = sorted(found.values(), key=lambda p: not p["links"])
    return result


def results(directory, platform):
    """Read once. The public pipeline gets no browser state or search text."""
    path = directory / (platform + ".json")
    try:
        report = read(path, {})
        status = report.get("status")
        if status not in ERRORS | {"paused", "ok", "empty", "not_configured"}:
            raise ValueError
        posts = []
        for row in report["posts"][:20]:
            if social_search.platform_for(row["url"]) != platform:
                continue
            posts.append({"url": row["url"], "source": name(platform), "social_page": True,
                          "signed": True, "social_links": [u for link in row["links"] if (u := public_link(link))][:2]})
        stats = {"session_status": status, "successful_jobs": int(report["queries"]),
                 "rows": int(report["rows"]), "found": len(posts),
                 "errors": [status] if status in ERRORS else []}
        if status == "paused":
            stats["paused"] = True
        if "retry_on" in report:
            stats.update(retry_on=datetime.fromisoformat(report["retry_on"]).date().isoformat(),
                         limit_streak=int(report["limit_streak"]))
        return stats, posts
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        return {"session_status": "unexpected_output", "errors": ["unexpected_output"]}, []
    finally:
        path.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("platform", choices=(*PLATFORMS, "summary"))
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    raw = os.environ.pop("CALENDAR_SESSION", "")
    logging.disable(logging.CRITICAL)
    directory = Path(os.environ["SOCIAL_RESULTS_DIR"])
    if args.platform == "summary":
        for platform in PLATFORMS:
            stats, posts = results(directory, platform)
            links = sum(bool(item["social_links"]) for item in posts)
            print(f"- {platform} · {stats['session_status']} · 검색 결과 {stats.get('rows', 0)}건 "
                  f"· 대회 후보 {len(posts)}건 · 외부 링크 포함 {links}건")
        return
    day = datetime.now(SEOUL).date()
    result = run(args.platform, raw, day, read(ROOT / "config/sources.json", {}),
                 read(ROOT / "data/report.json", {}), args.probe)
    directory.mkdir(mode=0o700, exist_ok=True)
    target = directory / (args.platform + ".json")
    with open(target, "x", opener=lambda file, flags: os.open(file, flags, 0o600)) as f:
        json.dump(result, f)


if __name__ == "__main__":
    main()
