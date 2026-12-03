"""Discover public Korean competition listings and organizer announcements."""

import re
import shutil
from datetime import date, datetime
from socket import gaierror
from threading import BoundedSemaphore
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import social_search, sources
from .network import Page, canonical, request

EVENT = re.compile(r"해커톤|얍커톤|경진\s*대회|공모전|데이터톤|챌린지|hackathon|datathon", re.I)
AI = re.compile(r"(?<![A-Za-z0-9])(?:AI|LLM)(?![A-Za-z0-9])|생성형|인공지능|머신러닝", re.I)
RECAP = re.compile(r"수상(작|자|팀)\s*(발표|소개)|결과\s*발표|수상작 선정|선착 마감으로 인한 조기 종료|\[연습용\]")
SIGNUP = re.compile(r"참가.{0,6}(모집|신청|접수)|접수.{0,6}마감|제출.{0,6}마감")
PLATFORMS = {
    "DAKER": ("https://deck.daker.ai/", "daker.ai", r"/public/hackathons/[\w-]+", r"모집중|진행중"),
    "AI Factory": ("https://aifactory.space/ko/competition", "aifactory.space", r"/ko/competitions/\d+", r"접수\s*중|진행\s*중|접수\s*예정"),
}
ORGANIZERS = {
    "NIPA 공고": ("https://www.nipa.kr/home/2-1", r"/home/2-1/\d+"),
    "K-water 공고": ("https://m.kwater.or.kr/kiwe/news/notiList.do?brdId=KW17&s_mid=2034", r"/kiwe/news/notiView\.do"),
}
YAPP = "https://www.yapp.co.kr/hackathon"
INDEX = "한국어 검색 · SearXNG"
OPENAI = "OpenAI 웹 검색 · 한국어"
DOMESTIC_SOURCES = {*PLATFORMS, *ORGANIZERS, "YAPP 공고", INDEX, OPENAI}
RENDER_SLOTS = BoundedSemaphore(2)
SEOUL = ZoneInfo("Asia/Seoul")


def public_page(url):
    try:
        raw, final = request(url)
    except gaierror:
        raw, final = request(url)
    return Page(raw, final)


def listing(name):
    if name in PLATFORMS:
        index, host, path, active = PLATFORMS[name]
    else:
        index, path = ORGANIZERS[name]
        host = urlsplit(index).hostname
        active = None
    seen = set()
    for link, label in public_page(index).links:
        parsed = urlsplit(link)
        if parsed.hostname != host or not re.fullmatch(path, parsed.path.rstrip("/")) or RECAP.search(label):
            continue
        if active and not re.search(active, label):
            continue
        if not active and not (EVENT.search(label) and AI.search(label)):
            continue
        url = canonical(link)
        if url in seen:
            continue
        seen.add(url)
        # These government notice boards also carry general institutional announcements.
        if not active:
            page = public_page(link)
            hosts = {"hackathon.imaginationgroup.co.kr"} if name == "K-water 공고" else {"smartcity-ai.kr"}
            url = next((canonical(target) for target, _ in page.links if urlsplit(target).hostname in hosts), url)
            yield {"source": name, "url": url, "discovery_url": canonical(link), "official_text": page.content}
        else:
            yield {"source": name, "url": url}
        if len(seen) == 6:
            break


def organizer_jobs():
    for name in ORGANIZERS:
        yield name, lambda name=name: listing(name), ""
    yield "YAPP 공고", lambda: ({"source": "YAPP 공고", "url": YAPP},), ""


def comparison_source(url):
    parsed = urlsplit(url)
    return parsed.hostname in {"devevent.app", "www.devevent.app"} or (
        parsed.hostname in {"github.com", "raw.githubusercontent.com"}
        and parsed.path.lower().startswith("/brave-people/dev-event")
    )


def indexed(query, day):
    results = social_search.search(query, language="ko-KR")
    rows = results.get("results", [])
    if not rows and results.get("unresponsive_engines"):
        raise ValueError("SearXNG upstream engines were unavailable")
    candidates = {}
    for row in rows[:30]:
        url = row.get("url") or ""
        title = sources.clean(row.get("title"))
        content = title + " " + sources.clean(row.get("content"))
        if not (EVENT.search(content) and AI.search(content)) or RECAP.search(title):
            continue
        if not url.startswith("https://") or sources.social_hosts(url) or comparison_source(url):
            continue
        try:
            url = canonical(url)
        except ValueError:
            continue
        path = urlsplit(url).path.lower()
        if re.search(r"(?:^|/)(?:download|attachments?)(?:/|$)|\.(?:pdf|hwp|hwpx|docx?)$", path):
            continue
        if path in {"/ko", "/en", "/ko/competition", "/public/hackathons"} or (path == "/" and not SIGNUP.search(content)):
            continue
        posted = social_search.publication_date(row, content)
        rank = (not bool(EVENT.search(title) and AI.search(title)), not SIGNUP.search(content),
                str(day.year) not in content, -(posted.toordinal() if posted else 0))
        candidates.setdefault(url, rank)
    for url in sorted(candidates, key=candidates.get)[:4]:
        yield {"source": INDEX, "url": url}


def rendered_detail(url):
    """Read the browser-visible public detail for providers that serve HTML shells."""
    parsed = urlsplit(url)
    if parsed.hostname == "daker.ai" and re.fullmatch(PLATFORMS["DAKER"][2], parsed.path):
        ready = "상세 일정"
        schedule = r"^상세 일정\n20\d\d\."
        hosts = {"daker.ai"}
    elif canonical(url) == canonical(YAPP):
        ready = "행사 일시"
        schedule = r"^행사 일시\n20\d\d\."
        hosts = {"yapp.co.kr", "www.yapp.co.kr"}
    else:
        return None

    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as exc:
        raise ValueError("Korean public page renderer is unavailable") from exc
    try:
        with RENDER_SLOTS, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=shutil.which("chromium") or shutil.which("google-chrome"))
            try:
                page = browser.new_page(locale="ko-KR", timezone_id="Asia/Seoul", service_workers="block")
                page.route("**/*", lambda route: route.continue_() if (
                    urlsplit(route.request.url).hostname in hosts
                    and route.request.resource_type not in {"image", "font", "media"}
                ) else route.abort())
                page.goto(url, wait_until="domcontentloaded", timeout=18_000)
                page.get_by_text(ready, exact=True).first.wait_for(timeout=12_000)
                page.wait_for_function("pattern => new RegExp(pattern, 'm').test(document.body.innerText)", arg=schedule, timeout=10_000)
                content = page.title() + "\n" + page.locator("body").inner_text()
            finally:
                browser.close()
    except Error as exc:
        raise ValueError("public Korean event schedule did not render") from exc
    # An on-page countdown changes every second. Keep the official rules and schedule stable for the cache.
    if parsed.hostname == "daker.ai":
        content = re.sub(r"(?s)현재 시간\n.*?(?=주요 일정|참가 신청|대회 개요\n)", "", content, count=1)
    return content


def local_timestamp(day, clock):
    return datetime.fromisoformat(f"{day.isoformat()}T{clock}").replace(tzinfo=SEOUL).isoformat()


def daker_schedule(content):
    """Use the public stage table, including the event's published year range."""
    table = re.search(r"^상세 일정\s*\n(20\d\d\.\d\d\.\d\d)\s*~\s*(20\d\d\.\d\d\.\d\d)([\s\S]*?)^상금 및 혜택", content, re.M)
    if not table:
        return {}
    start, end = (date.fromisoformat(value.replace(".", "-")) for value in table.groups()[:2])
    schedule = {"event_start": start.isoformat(), "event_end": end.isoformat()}
    submissions = []

    def stage_time(value):
        month_day, clock = value.split()
        month, day = map(int, month_day.split("/"))
        for year in range(start.year, end.year + 1):
            try:
                actual = date(year, month, day)
            except ValueError:
                continue
            if start <= actual <= end:
                return local_timestamp(actual, clock)
        return None

    rows = re.findall(
        r"^(기타|제출)\n#\d+\n([^\n]+)\s*\n\s*(\d{1,2}/\d{1,2} \d\d:\d\d)\s*~\s*(\d{1,2}/\d{1,2} \d\d:\d\d)",
        table[3], re.M,
    )
    for kind, label, opening, closing in rows:
        if kind == "기타" and "참가 접수" in label and (deadline := stage_time(closing)):
            schedule["application_start"] = stage_time(opening)
            schedule["application_deadline"] = deadline
        elif kind == "제출" and (deadline := stage_time(closing)):
            submissions.append(deadline)
    if submissions:
        schedule["submission_deadline"] = max(submissions)
    return schedule if schedule.get("application_deadline") and submissions else {}


def notice_schedule(candidate, content):
    """Read separately labelled published deadlines on official Korean pages."""
    url = urlsplit(candidate["url"])
    if url.hostname == "daker.ai" and re.fullmatch(PLATFORMS["DAKER"][2], url.path.rstrip("/")):
        return daker_schedule(content)
    if candidate["source"] == "K-water 공고":
        schedule = {}
        rows = re.findall(
            r"^\s*(참가 신청|리더보드 제출)\s+(20\d\d)년\s+(\d{1,2})월\s+(\d{1,2})일(?:\([^)]*\))?\s+(\d\d:\d\d)\s*~\s*"
            r"(\d{1,2})월\s+(\d{1,2})일(?:\([^)]*\))?\s+(\d\d:\d\d)", content, re.M,
        )
        for label, year, start_month, start_day, start_clock, end_month, end_day, end_clock in rows:
            opening = date(int(year), int(start_month), int(start_day))
            closing = date(int(year) + (int(end_month) < opening.month), int(end_month), int(end_day))
            if label == "참가 신청":
                schedule["application_start"] = local_timestamp(opening, start_clock)
                schedule["application_deadline"] = local_timestamp(closing, end_clock)
            else:
                schedule["event_start"] = local_timestamp(opening, start_clock)
                schedule["event_end"] = schedule["submission_deadline"] = local_timestamp(closing, end_clock)
        return schedule
    if candidate["source"] == "NIPA 공고" and url.hostname == "smartcity-ai.kr":
        match = re.search(r"접수 기간:\s*(20\d\d)\.\s*(\d{1,2})\.\s*(\d{1,2})\.\([^)]*\)\s*~\s*(\d{1,2})\.\s*(\d{1,2})\.\([^)]*\)\s*(\d\d:\d\d)", content)
        if match:
            year, start_month, start_day, end_month, end_day = map(int, match.groups()[:5])
            deadline = local_timestamp(date(year + (end_month < start_month), end_month, end_day), match[6])
            return {"application_start": date(year, start_month, start_day).isoformat(),
                    "application_deadline": deadline, "submission_deadline": deadline}
    if canonical(candidate["url"]) == canonical(YAPP):
        match = re.search(r"모집 기간\s+(20\d\d)\.(\d{1,2})\.(\d{1,2})\s*~\s*(\d{1,2})\.(\d{1,2})", content)
        if match:
            year, start_month, start_day, end_month, end_day = map(int, match.groups())
            return {"application_start": date(year, start_month, start_day).isoformat(),
                    "application_deadline": date(year + (end_month < start_month), end_month, end_day).isoformat()}
    return {}
