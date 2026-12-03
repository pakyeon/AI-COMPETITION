"""Find indexed social posts and follow public links to event announcements."""

import json
import os
import re
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

from .network import MAX_BYTES, NoRedirect, Page, request
from .sources import clean, social_hosts

LOCAL_SEARCH = "http://127.0.0.1:9320"
PLATFORMS = {
    "X": (("x.com", "twitter.com"), re.compile(r"/(?:[^/]+/status|i/web/status)/\d+(?=/|$)")),
    "Threads": (("threads.com", "threads.net"), re.compile(r"/@[^/]+/post/[\w-]+(?=/|$)")),
    "Instagram": (("instagram.com",), re.compile(r"/(?:[\w.]+/)?(?:p|reel|tv)/[\w-]+(?=/|$)")),
}
EVENT_HINT = re.compile(
    r"hackath[oó]n|hackat[oó]n|competition|challenge|registration|해커톤|경진대회|모집|"
    r"ハッカソン|コンペ|黑客松|竞赛|concours|competiç|هاكاثون", re.I,
)
EXTERNAL_LINK = re.compile(r"https://[^\s<>\]\)\"']+")


def available():
    return bool(os.getenv("SEARXNG_URL") or os.getenv("SEARXNG_LOCAL") == "1")


def platform_for(url):
    parsed = urlsplit(url)
    host = (parsed.hostname or "").lower().removeprefix("www.").removeprefix("mobile.")
    if parsed.scheme != "https" or parsed.username or parsed.password:
        return None
    for platform, (domains, path) in PLATFORMS.items():
        if host in domains and path.match(parsed.path):
            return platform
    return None


def indexed_name(platform):
    return platform + " · SearXNG"


def search(query):
    suffix = "/search?" + urlencode({"q": query, "format": "json", "language": "auto"})
    external_base = os.getenv("SEARXNG_URL", "").rstrip("/")
    if external_base:
        raw, _ = request(external_base + suffix, timeout=18)
        return json.loads(raw)
    if os.getenv("SEARXNG_LOCAL") != "1":
        return {"results": []}
    # The bundled service runs on a fixed port bound to IPv4 loopback. External targets still go through request().
    req = Request(LOCAL_SEARCH + suffix, headers={"Accept": "application/json"})
    with build_opener(NoRedirect()).open(req, timeout=18) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("SearXNG response exceeds size limit")
    return json.loads(raw)


def indexed_posts(platform, queries):
    domains, _ = PLATFORMS[platform]
    site_query = " OR ".join(f"site:{domain}" for domain in domains)
    found = set()
    finishes = 0
    for query in queries:
        restriction = f"({site_query})" if len(domains) > 1 else site_query
        result = search(f"{restriction} {query}")
        rows = result.get("results", [])
        if rows or not result.get("unresponsive_engines"):
            finishes += 1
        for row in rows[:20]:
            url = row.get("url") or ""
            if platform_for(url) != platform or url in found:
                continue
            title = clean(row.get("title"))
            snippet = clean(row.get("content"))
            if not EVENT_HINT.search(title + " " + snippet):
                continue
            found.add(url)
            yield {"source": indexed_name(platform), "url": url, "social_page": True,
                   "discovery_url": url, "social_title": title[:250], "social_context": (title + "\n" + snippet)[:600]}
            if len(found) >= 8:
                return
    if not finishes:
        raise ValueError("SearXNG upstream engines were unavailable")


def official_links(candidate):
    links = {}
    context = candidate.get("social_context") or ""
    for link in EXTERNAL_LINK.findall(context):
        if not social_hosts(link):
            links[link.rstrip(".,;")] = None
    try:
        raw, final = request(candidate["url"])
    except (OSError, ValueError):
        # The public search snippet can remain available when the post page is unavailable.
        pass
    else:
        page = Page(raw, final)
        for url, label in page.links[:120]:
            if EVENT_HINT.search(url + " " + label) and url.startswith("https://") and not social_hosts(url):
                links[url] = None
        if not context.strip():
            context = " ".join(page.content[:900].split())
    if links:
        for url in list(links)[:2]:
            yield {**candidate, "url": url, "social_page": False,
                   "social_context": context, "match_social_context": False}
        return
    if not available() or not EVENT_HINT.search(context):
        return
    # Use the visible caption as a search lead and require the downstream verifier to match the named event.
    lines = context.splitlines()
    lead = next((line for line in lines if re.search(r"hackath[oó]n|hackat[oó]n|해커톤|ハッカソン|黑客松", line, re.I)), lines[0])
    match = EVENT_HINT.search(lead)
    if match:
        lead = lead[max(0, match.start() - 78):match.end() + 84]
    words = re.findall(r"[^\s\"'<>]+", lead)
    words = [word for word in words if not word.lower().startswith(("http", "instagram", "threads"))]
    if len(words) < 4:
        return
    query = " ".join(words[:14])
    results = search(query).get("results", [])
    for row in results[:3]:
        url = row.get("url") or ""
        if url.startswith("https://") and not social_hosts(url):
            yield {**candidate, "url": url, "social_page": False,
                   "social_context": context, "match_social_context": True}
