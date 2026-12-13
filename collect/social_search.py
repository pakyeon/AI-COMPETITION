"""Find indexed social posts and follow public links to event announcements."""

import json
import os
import re
from datetime import date, datetime, timedelta
from threading import BoundedSemaphore
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, build_opener

from .network import MAX_BYTES, NoRedirect, Page, excluded_source, request
from .sources import clean, social_hosts

LOCAL_SEARCH = "http://127.0.0.1:9320"
SEARCH_SLOTS = BoundedSemaphore(3)
PLATFORMS = {
    "X": (("x.com", "twitter.com"), re.compile(r"/(?:[^/]+/status|i/web/status)/\d+(?=/|$)")),
    "Threads": (("threads.com", "threads.net"), re.compile(r"/@[^/]+/post/[\w-]+(?=/|$)")),
    "Instagram": (("instagram.com",), re.compile(r"/(?:[\w.]+/)?(?:p|reel|tv)/[\w-]+(?=/|$)")),
}
EVENT_HINT = re.compile(
    r"hackath[oó]n|hackat[oó]n|datathon|competition|challenge|shared task|registration|"
    r"해커톤|경진\s*대회|바이브\s*코딩\s*대회|데이터톤|챌린지|공모전|모집|접수|ハッカソン|コンペ|参加募集|締切|黑客松|竞赛|报名|"
    r"concours|competiç|convocatoria|هاكاثون|مسابقة", re.I,
)
SIGNUP = re.compile(r"regist(?:er|rations?)(?: are| is)? (?:now )?open|apply now|submission deadline|"
                    r"참가 모집|접수 마감|参加募集|応募締切|报名|截止|inscri[cçp]", re.I)
RECAP = re.compile(r"a wrap|winner(?:s)? (?:announced|revealed)|recap|results are in|수상작|수상자 발표|結果発表", re.I)
POST_DATE = re.compile(r"^([A-Z][a-z]{2} \d{1,2}, \d{4})(?:\b| ·)")
EVENT_NAME = re.compile(r"\b(?:(?:[A-Z][\w.-]*|[0-9]{2,4})\s+){1,4}(?:Hackathon|Datathon|Challenge|Competition)\b")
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


def post_id(url):
    """Collapse host aliases and tracking parameters without storing post text."""
    platform = platform_for(url)
    if not platform:
        return None
    path = PLATFORMS[platform][1].match(urlsplit(url).path)[0]
    return platform, path.rsplit("/", 1)[-1]


def is_recap(item):
    context = item.get("social_context", "")
    return bool(RECAP.search(context) and not SIGNUP.search(context))


class PostProgress:
    """Each post contributes at most once per stage, even if it has several links."""
    stages = ("found", "relevant", "checked", "linked", "detailed", "dated", "verified", "new",
              "duplicate", "error")

    def __init__(self):
        self.posts = {platform: {stage: set() for stage in self.stages} for platform in PLATFORMS}
        self.channels = {platform: {"signed": set(), "public": set()} for platform in PLATFORMS}

    def select(self, candidates):
        selected = {}
        for item in candidates:
            if not item.get("social_page"):
                yield item
                continue
            key = post_id(item["url"])
            if not key:
                continue
            platform, ref = key
            row = self.posts[platform]
            row["found"].add(ref)
            if is_recap(item):
                continue
            self.channels[platform]["signed" if item.get("signed") else "public"].add(ref)
            if key in selected:
                if item.get("social_links"):
                    old = selected[key].get("social_links", [])
                    selected[key]["social_links"] = list(dict.fromkeys(item["social_links"] + old))[:2]
                continue
            row["relevant"].add(ref)
            selected[key] = {**item, "post_key": key}
        yield from selected.values()

    def mark(self, item, stage):
        if key := item.get("post_key"):
            platform, ref = key
            self.posts[platform][stage].add(ref)

    def counts(self):
        counts = {}
        for name, stages in self.posts.items():
            totals = {key: len(values) for key, values in stages.items()}
            totals["unchecked"] = len(stages["relevant"] - stages["checked"])
            totals["no_link"] = len(stages["checked"] - stages["linked"] - stages["error"])
            totals["unconfirmed"] = len(stages["detailed"] - stages["dated"] - stages["error"])
            signed, public = self.channels[name]["signed"], self.channels[name]["public"]
            for channel, ids in (("signed_only", signed - public), ("public_only", public - signed),
                                 ("both", signed & public)):
                totals[channel] = len(ids)
                totals[channel + "_new"] = len(ids & stages["new"])
            counts[name] = totals
        return counts


def search(query, *, language="auto"):
    suffix = "/search?" + urlencode({"q": query, "format": "json", "language": language})
    external_base = os.getenv("SEARXNG_URL", "").rstrip("/")
    if external_base:
        with SEARCH_SLOTS:
            raw, _ = request(external_base + suffix, timeout=18)
        return json.loads(raw)
    if os.getenv("SEARXNG_LOCAL") != "1":
        return {"results": []}
    # The bundled service runs on a fixed port bound to IPv4 loopback. External targets still go through request().
    req = Request(LOCAL_SEARCH + suffix, headers={"Accept": "application/json"})
    with SEARCH_SLOTS, build_opener(NoRedirect()).open(req, timeout=18) as response:
        raw = response.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("SearXNG response exceeds size limit")
    return json.loads(raw)


def publication_date(row, snippet):
    iso_date = row.get("publishedDate")
    if isinstance(iso_date, str):
        try:
            return date.fromisoformat(iso_date[:10])
        except ValueError:
            pass
    if match := POST_DATE.match(snippet):
        try:
            return datetime.strptime(match[1], "%b %d, %Y").date()
        except ValueError:
            pass
    return None


def query_language(query):
    if re.search(r"[가-힣]", query):
        return "ko-KR"
    if re.search(r"[\u3040-\u30ff]", query):
        return "ja-JP"
    if re.search(r"[\u4e00-\u9fff]", query):
        return "zh-CN"
    return "en-US" if query.isascii() else "auto"


def indexed_posts(platform, query, day, *, domain=None):
    domains, _ = PLATFORMS[platform]
    if domain:
        if domain not in domains:
            raise ValueError("unexpected social search domain")
        domains = (domain,)
    site_query = " OR ".join(f"site:{domain}" for domain in domains)
    found = set()
    restriction = f"({site_query})" if len(domains) > 1 else site_query
    result = search(f"{restriction} {query}", language=query_language(query))
    rows = result.get("results", [])
    if not rows and result.get("unresponsive_engines"):
        raise ValueError("SearXNG upstream engines were unavailable")
    candidates = []
    for row in rows[:30]:
        url = row.get("url") or ""
        if platform_for(url) != platform or url in found:
            continue
        title = clean(row.get("title"))
        snippet = clean(row.get("content"))
        text = title + "\n" + snippet
        if not EVENT_HINT.search(text):
            continue
        found.add(url)
        posted = publication_date(row, snippet)
        recency = posted or date.min
        signup = bool(SIGNUP.search(text))
        rank = (bool(RECAP.search(text)) and not signup, bool(posted and posted < day - timedelta(days=90)),
                not signup, -recency.toordinal())
        candidates.append((rank, {"source": indexed_name(platform), "url": url, "social_page": True,
                                  "discovery_url": url, "social_title": title[:250], "social_context": text[:600]}))
    for _, candidate in sorted(candidates, key=lambda pair: pair[0])[:4]:
        yield candidate


def fallback_posts(platform, day, accounts):
    """Use one-domain queries when a search engine ignores compound site filters."""
    if platform == "X":
        queries = [("AI hackathon", "x.com")]
        if accounts:
            account = accounts[day.toordinal() % len(accounts)]
            queries.append((f'"{account}" "AI" competition', "x.com"))
    elif platform == "Threads":
        queries = [("AI 해커톤", "threads.com"), ("AI hackathon", "threads.com")]
    else:
        raise ValueError("unsupported social fallback")
    error = None
    found = []
    for query, domain in queries:
        try:
            posts = list(indexed_posts(platform, query, day, domain=domain))
        except (OSError, ValueError) as exc:
            error = exc
            continue
        found.extend(posts)
        if any(not is_recap(item) for item in posts):
            break
    if error and not found:
        raise error
    return found


def official_links(candidate, *, allow_direct=True):
    links = dict.fromkeys(candidate.get("social_links", []))
    context = candidate.get("social_context") or ""
    for link in EXTERNAL_LINK.findall(context):
        if not social_hosts(link) and not excluded_source(link):
            links[link.rstrip(".,;")] = None
    if not links and allow_direct:
        try:
            raw, final = request(candidate["url"])
        except (OSError, ValueError):
            # A public index snippet can survive a temporary outage.
            pass
        else:
            page = Page(raw, final)
            for url, label in page.links[:120]:
                if EVENT_HINT.search(url + " " + label) and url.startswith("https://") and not social_hosts(url):
                    links[url] = None
            if not context.strip():
                context = " ".join(page.content[:900].split())
    links = {url: None for url in links if not excluded_source(url)}
    if links:
        for url in list(links)[:2]:
            yield {**candidate, "url": url, "social_page": False,
                   "social_context": context, "match_social_context": False}
        return
    if not available() or not EVENT_HINT.search(context):
        return
    # Prefer the event's name to generic captions when finding the organizer's announcement.
    names = EVENT_NAME.findall(context)
    specific = max(names, key=lambda title: (bool(re.search(r"\d", title)), len(title)), default="")
    lines = context.splitlines()
    lead = next((line for line in lines if re.search(r"hackath[oó]n|hackat[oó]n|해커톤|ハッカソン|黑客松", line, re.I)), lines[0])
    match = EVENT_HINT.search(lead)
    if match:
        lead = lead[max(0, match.start() - 78):match.end() + 84]
    words = re.findall(r"[^\s\"'<>]+", lead)
    words = [word for word in words if not word.lower().startswith(("http", "instagram", "threads"))]
    if not specific and len(words) < 4 and not (len(words) >= 2 and re.search(r"[가-힣]", lead)):
        return
    query = f'"{specific}"' if specific else " ".join(words[:14])
    results = search(query, language=query_language(query)).get("results", [])
    for row in results[:3]:
        url = row.get("url") or ""
        if url.startswith("https://") and not social_hosts(url) and not excluded_source(url):
            yield {**candidate, "url": url, "social_page": False,
                   "social_context": context, "match_social_context": True}
