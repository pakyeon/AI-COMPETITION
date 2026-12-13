"""Reusable Korean competition indexes, notice boards, and public event metadata."""

import re
from datetime import date, timedelta
from urllib.parse import urljoin, urlsplit
from xml.etree import ElementTree

from . import korea, social_search, sources
from .network import canonical, comparison_source, request

FEEDS = {
    "서울대 ANCHOR": ("https://rise.snu.ac.kr/boards/notice", r"/boards/notice\?bbsidx=\d+&md=v"),
    "계명대 창업지원단": ("https://kubic.kmu.ac.kr/kubic2025/35015/subview.do", r"/bbs/[^/]+/\d+/\d+/artclView\.do"),
    "세종사이버대 AI학과": ("https://cms.sjcu.ac.kr/artificial-intelligence/community/data.do", r"/artificial-intelligence/community/data\.do\?articleNo=\d+&mode=view"),
    "상지대 일반공지": ("https://www.sangji.ac.kr/prog/bbsArticle/BBSMSTR_000000000031/list.do", r"/prog/bbsArticle/[^/]+/view\.do\?nttId=\w+"),
    "한전KPS 공고": ("https://www.kps.co.kr/web/communication/kpsnews/notice.do", r"/web/Board/\d+/detailView\.do\?menu=\d+"),
    "국토안전관리원 공모": ("https://bigtori.kalis.or.kr/contest/list", r"/contest/[\w-]+"),
    "BDAI": ("https://bdai.co.kr/lectures/contest/", r"/lectures/contest/\d+"),
    "HACK:ON": ("https://hackon.kr/", r"/e/[\w-]+"),
}
NAME_DAKER = "DAKER 공지"
NAME_LUMA = "Luma 서울"
NAME_DIRECTORY = "HACK:ON 주최사 링크"
UNIVERSITY_INDEXES = {
    "서울대 ANCHOR": ("snu.ac.kr", "서울대학교 ANCHOR 사업단 AI 경진대회", r"ANCHOR|앵커|RISE"),
    "계명대 창업지원단": ("kmu.ac.kr", "계명대학교 창업지원단 AI 경진대회", r"창업지원단|KUBIC"),
}
DIRECTORY = "https://hackon.kr/hackathons"
NAMES = {*FEEDS, NAME_DAKER, NAME_LUMA, NAME_DIRECTORY}
DATE_RANGE = re.compile(r"(20\d\d\.\d\d\.\d\d)\s*[-~]\s*(20\d\d\.\d\d\.\d\d)")
DAKER_COMMUNITY = re.compile(r"(?:^|[-/])(?:apply|application|registration|signup|proposal-submission)(?:-|$)", re.I)


def listing(name, day):
    index, path = FEEDS[name]
    if name == "국토안전관리원 공모":
        _, links = korea.browser_page(index, {urlsplit(index).hostname}, r"접수일\s*:")
    else:
        page = korea.public_page(index)
        links = page.links.copy()
        for action, label in page.link_actions:
            if name == "한전KPS 공고" and (match := re.fullmatch(r"pf_DetailMove\('(\d+)'\);?", action)):
                links.append((urljoin(index, f"/web/Board/{match[1]}/detailView.do?menu=2467"), label))
            if name == "상지대 일반공지" and (match := re.search(r"fn_search_detail\('(\w+)'\)", action)):
                links.append((index.replace("/list.do", "/view.do") + "?nttId=" + match[1], label))
    seen = set()
    for link, label in links:
        if not (korea.AI.search(label) and korea.EVENT.search(label)) or korea.RECAP.search(label):
            continue
        if not link.startswith("https://") or urlsplit(link).hostname != urlsplit(index).hostname:
            continue
        url = canonical(link)
        key = urlsplit(url).path + ("?" + urlsplit(url).query if urlsplit(url).query else "")
        if not re.fullmatch(path, key) or url in seen:
            continue
        if span := DATE_RANGE.search(label):
            if date.fromisoformat(span[2].replace(".", "-")) < day:
                continue
        if name == "BDAI" and "참가신청중" not in label and "참가신청 예정" not in label:
            continue
        seen.add(url)
        candidate = {"source": name, "url": url, "listing_title": label[:250], "korean_notice": True}
        if name == "BDAI" and span:
            # The organizer's schedule tab lists distinct registration and delivery milestones.
            schedule = korea.public_page(url + "/?section=schedule&tab=overview").content
            candidate["official_text"] = label + "\n" + schedule
        yield candidate
        if len(seen) >= 3:
            break


def directory_rows():
    page = korea.public_page(DIRECTORY)
    data = next((value for attrs, value in page.scripts if attrs.get("id") == "hk-data"), {})
    if not data.get("rows"):
        raise ValueError("no public hackathon directory rows")
    return data["rows"]


def directory_links(day):
    """Use public directory links as leads and verify dates on the linked organizer page."""
    seen = set()
    for row in directory_rows():
        title, url = row.get("t", ""), row.get("url", "")
        if row.get("abroad") or row.get("state") or (row.get("until") or "")[:10] < day.isoformat():
            continue
        if not (korea.EVENT.search(title) and korea.AI.search(title)) or not url.startswith("https://") or comparison_source(url):
            continue
        try:
            url = canonical(url)
        except ValueError:
            continue
        if url not in seen:
            seen.add(url)
            yield {"source": NAME_DIRECTORY, "url": url, "discovery_url": DIRECTORY,
                   "listing_title": title, "korean_notice": True}
        if len(seen) >= 12:
            break


def university_backup(name, day):
    """Check campus notices and public indexes for links back to the same university."""
    domain, query, department = UNIVERSITY_INDEXES[name]
    board_host = urlsplit(FEEDS[name][0]).hostname
    links = []
    routes = []
    if name == "서울대 ANCHOR":
        try:
            page = korea.public_page("https://www.snu.ac.kr/snunow/notice/genernal")
            notices = [(u, label) for u, label in page.links if "bbsidx=" in u]
            if notices:
                links.extend(notices)
                routes.append("서울대학교 일반공지")
        except (OSError, ValueError):
            pass
    else:
        try:
            rows = [row for row in directory_rows() if urlsplit(row.get("url") or "").hostname == board_host]
            if rows:
                routes.append("HACK:ON 대학 공고 링크")
                links.extend((row["url"], row.get("t", "")) for row in rows
                             if not row.get("state") and (row.get("until") or "")[:10] >= day.isoformat())
        except (OSError, ValueError):
            pass
    if social_search.available():
        try:
            result = social_search.search(f"site:{domain} {query}", language="ko-KR")
            for row in result.get("results", [])[:30]:
                url = row.get("url") or ""
                host = urlsplit(url).hostname or ""
                if host == domain or host.endswith("." + domain):
                    links.append((url, sources.clean(row.get("title")) + " " + sources.clean(row.get("content"))))
                    if "SearXNG" not in routes:
                        routes.append("SearXNG")
        except (OSError, ValueError):
            pass
    if not routes:
        raise ValueError("no alternative university listing available")
    candidates = {}
    for url, label in links:
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or not (
            parsed.hostname == domain or parsed.hostname.endswith("." + domain)
        ):
            continue
        if re.search(r"/(?:download|attachments?)(?:/|$)|\.(?:pdf|hwp|hwpx|docx?)$", parsed.path, re.I):
            continue
        if parsed.hostname != board_host and not re.search(department, label, re.I):
            continue
        if not (korea.AI.search(label) and korea.EVENT.search(label)) or korea.RECAP.search(label):
            continue
        official = canonical(url)
        if official == FEEDS[name][0] or parsed.path in {"", "/"}:
            continue
        candidates[official] = {"source": name, "url": official, "listing_title": label[:250], "korean_notice": True}
    return " + ".join(routes), list(candidates.values())[:3]


def daker_announcements(day):
    raw, _ = request("https://daker.ai/sitemap.xml")
    candidates = []
    for row in ElementTree.fromstring(raw):
        fields = {child.tag.rsplit("}", 1)[-1]: child.text for child in row}
        url = fields.get("loc", "")
        link = urlsplit(url)
        if link.hostname != "daker.ai" or not link.path.startswith("/community/") or not DAKER_COMMUNITY.search(link.path):
            continue
        try:
            modified = date.fromisoformat(fields.get("lastmod", "")[:10])
        except ValueError:
            continue
        if day - timedelta(days=45) <= modified <= day:
            candidates.append((modified, url))
    seen = set()
    for _, url in sorted(candidates, key=lambda row: row[0], reverse=True)[:5]:
        try:
            _, links = korea.browser_page(url, {"daker.ai"}, r"목록으로")
        except ValueError:
            continue
        for target, label in links:
            parsed = urlsplit(target)
            if parsed.hostname != "daker.ai" or not re.fullmatch(korea.PLATFORMS["DAKER"][2], parsed.path.rstrip("/")):
                continue
            official = canonical(target)
            if official in seen or not korea.EVENT.search(label):
                continue
            seen.add(official)
            try:
                content = korea.rendered_detail(official) or ""
            except ValueError:
                continue
            schedule = korea.daker_schedule(content)
            if not any(schedule.get(field, "")[:10] >= day.isoformat() for field in ("application_deadline", "submission_deadline")):
                continue
            yield {"source": NAME_DAKER, "url": official, "discovery_url": url, "official_text": content}


def luma_seoul(day):
    index = "https://luma.com/seoul"
    for _, document in korea.public_page(index).scripts:
        if not isinstance(document, dict):
            continue
        for row in document.get("itemListElement", []):
            event = row.get("item", {})
            title = event.get("name", "")
            url = event.get("url", "")
            if event.get("@type") != "Event" or urlsplit(url).hostname != "luma.com" or comparison_source(url):
                continue
            if not (korea.EVENT.search(title) and korea.AI.search(title)) or korea.RECAP.search(title):
                continue
            start = sources.iso(event.get("startDate"))
            end = sources.iso(event.get("endDate"))
            if not start or (end or start)[:10] < day.isoformat() or event.get("eventStatus", "").endswith("EventCancelled"):
                continue
            if not any(offer.get("availability", "").endswith("InStock") for offer in event.get("offers", [])):
                continue
            location = event.get("location", {})
            mode = {"OfflineEventAttendanceMode": "onsite", "MixedEventAttendanceMode": "hybrid",
                    "OnlineEventAttendanceMode": "online"}.get(event.get("eventAttendanceMode", "").rsplit("/", 1)[-1], "unknown")
            hosts = list(dict.fromkeys(person["name"] for person in event.get("organizer", []) if person.get("name")))
            yield {"source": NAME_LUMA, "url": url, "discovery_url": index, "event": {
                "title": title, "organizer": " · ".join(hosts),
                "kind": "hackathon" if re.search(r"해커톤|hackathon", title, re.I) else "competition",
                "status": "scheduled", "mode": mode, "country": location.get("address", {}).get("addressCountry", ""),
                "location": location.get("name", ""), "event_start": start, "event_end": end,
            }}


def jobs(day):
    yield NAME_DAKER, lambda: daker_announcements(day), ""
    yield NAME_LUMA, lambda: luma_seoul(day), ""
    for name in FEEDS:
        yield name, lambda name=name: listing(name, day), ""
    yield NAME_DIRECTORY, lambda: directory_links(day), ""
