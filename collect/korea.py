"""Discover public Korean competition listings and organizer announcements."""

import re
import shutil
from datetime import date, datetime, timedelta
from socket import gaierror
from threading import BoundedSemaphore
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from . import social_search, sources
from .network import RETIRED_BOARDS, Page, canonical, excluded_source, request

EVENT = re.compile(r"해커톤|경진\s*대회|공모(?:전|\s|$)|데이터톤|챌린지|아이디어톤|hackathon|datathon|build\s*challenge", re.I)
AI = re.compile(r"(?<![A-Za-z0-9])(?:AI|LLM)(?![A-Za-z0-9])|생성형|인공지능|머신러닝|자율\s*드론|바이브\s*코딩", re.I)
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
INDEX = "한국어 검색 · SearXNG"
OPENAI = "OpenAI 웹 검색 · 한국어"
DOMESTIC_SOURCES = {*PLATFORMS, *ORGANIZERS, INDEX, OPENAI, "YAPP 공고"}
RENDER_SLOTS = BoundedSemaphore(2)
SEOUL = ZoneInfo("Asia/Seoul")
NOTICE_STAMP = r"(?:['’‘]?(?P<{tag}year>20\d{{2}}|\d{{2}})\s*[.년/-]\s*)?(?P<{tag}month>\d{{1,2}})\s*[.월/-]\s*(?P<{tag}day>\d{{1,2}})\s*[.일]?(?:\s*\([^)]*\))?(?:\s*(?P<{tag}time>\d{{1,2}}:\d{{2}}))?"
NOTICE_RANGE = re.compile(
    r"(?:(?:접수|신청|응모|모집|등록)\s*기간\s*[:：]?|접수일\s*:|[（(](?:공모|참가)\s*접수[）)]|(?m:^신청\s*\n))\s*"
    + NOTICE_STAMP.format(tag="start_")
    + r"\s*[~–∼-]\s*" + NOTICE_STAMP.format(tag="end_")
)
COMPETITION_RANGE = re.compile(
    r"^[^\w\n]*(?:[가-하\d][.)]\s*)?대회\s*(?:진행(?:\s*기간)?|기간\s*및\s*장소)\s*[:：]\s*"
    + NOTICE_STAMP.format(tag="start_")
    + r"\s*[~–∼-]\s*(?:" + NOTICE_STAMP.format(tag="end_")
    + r"|(?P<same_month_day>\d{1,2})[일.])", re.M
)
COMPETITION_DAY = re.compile(
    r"[^\w]*(?:[가-하\d][.)]\s*)?(?:경진\s*대회|해커톤|본선|결선|대회)(?:\s*(?:일자|일시|개최일))?\s*[:：]\s*"
    r"['’‘]?(20\d{2}|\d{2})\s*[.년/-]\s*(\d{1,2})\s*[.월/-]\s*(\d{1,2})\s*[.일]?"
    r"(?:\s*\(\s*([월화수목금토일])(?:요일)?\s*\))?"
)
INVITE_ONLY = "초대받은 사용자만 참여할 수 있습니다"
DACON_PATH = re.compile(r"^/((?:competitions/(?:official|open)|competition)/\d+)(?:/|$)")
DACON_CLOSED = re.compile(r"^\s*(?:마감|종료|연습)\s*$", re.M)
DACON_HOSTS = {"dacon.io", "www.dacon.io", "app.dacon.io", "newapi.dacon.io",
               "r2-library.dacon.co.kr", "dacon.s3.ap-northeast-2.amazonaws.com"}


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
            for target, label in page.links:
                if not target.startswith("https://") or urlsplit(target).hostname == host or excluded_source(target):
                    continue
                if urlsplit(target).hostname in {"forms.gle", "docs.google.com", "form.naver.com", "naver.me"}:
                    continue
                marker = r"공식 홈페이지|대회 홈페이지|참가 신청|대회 안내 및 참가 접수"
                if re.search(marker, label) or re.search(rf"(?:{marker})[^\n]*\n\s*{re.escape(target)}", page.content):
                    url = canonical(target)
                    break
            yield {"source": name, "url": url, "discovery_url": canonical(link), "official_text": page.content}
        else:
            yield {"source": name, "url": url}
        if len(seen) == 6:
            break


def organizer_jobs():
    for name in ORGANIZERS:
        yield name, lambda name=name: listing(name), ""


def indexed(query, day):
    exclusions = (
        " -site:devevent.app -site:dev-event.vercel.app"
        " -site:github.com/brave-people/Dev-Event -site:github.com/chanyeong-dev/Dev-Event"
    )
    exclusions += "".join(f" -site:{host}" for host in RETIRED_BOARDS)
    results = social_search.search(query + exclusions + social_search.SOCIAL_EXCLUSIONS, language="ko-KR")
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
        if not url.startswith("https://") or sources.social_hosts(url) or excluded_source(url):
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


def browser_page(url, hosts, ready, *, link_pattern=None):
    try:
        from playwright.sync_api import Error, sync_playwright
    except ImportError as exc:
        raise ValueError("Korean public page renderer is unavailable") from exc
    try:
        with RENDER_SLOTS, sync_playwright() as playwright:
            browser = playwright.chromium.launch(executable_path=shutil.which("chromium") or shutil.which("google-chrome"))
            try:
                page = browser.new_page(locale="ko-KR", timezone_id="Asia/Seoul", service_workers="block")
                def route_resource(route):
                    target = urlsplit(route.request.url)
                    host = target.hostname or ""
                    allowed = host in hosts or (
                        hosts == DACON_HOSTS and host.endswith(".token.awswaf.com")
                        and route.request.resource_type in {"script", "xhr", "fetch"}
                    )
                    if allowed and target.scheme == "https" and route.request.resource_type not in {"image", "font", "media"}:
                        route.continue_()
                    else:
                        route.abort()

                page.route("**/*", route_resource)
                page.goto(url, wait_until="domcontentloaded", timeout=18_000)
                page.wait_for_function("pattern => document.body && new RegExp(pattern, 'm').test(document.body.innerText)", arg=ready,
                                       timeout=25_000 if hosts == DACON_HOSTS else 12_000)
                if link_pattern:
                    page.wait_for_function(
                        """pattern => [...document.links].some(link => new RegExp(pattern).test(new URL(link.href).pathname))""",
                        arg=link_pattern, timeout=8000,
                    )
                content = page.title() + "\n" + page.locator("body").inner_text()
                links = page.locator("a[href]").evaluate_all("links => links.map(a => [a.href, a.innerText])")
            finally:
                browser.close()
    except Error as exc:
        raise ValueError("public Korean event schedule did not render") from exc
    return content, links


def dacon_listing(index):
    _, links = browser_page(index, DACON_HOSTS, r"대회", link_pattern=DACON_PATH.pattern)
    results = list(dacon_links(links, index))
    if not results:
        raise ValueError("no public DACON competition links")
    yield from results


def dacon_links(links, index):
    seen = set()
    for url, label in links:
        parsed = urlsplit(url)
        match = DACON_PATH.match(parsed.path)
        if parsed.hostname not in {"dacon.io", "www.dacon.io"} or not match or match[1] in seen:
            continue
        seen.add(match[1])
        yield {
            "source": "DACON", "url": f"https://dacon.io/{match[1]}/overview", "kind": "competition",
            "discovery_url": index, "listing_title": label.splitlines()[0] if label else "",
            "closed": bool(DACON_CLOSED.search(label)),
        }


def closed_detail(url, text):
    """Indexed links can point straight to a finished DACON contest."""
    parsed = urlsplit(url)
    if parsed.hostname not in {"dacon.io", "www.dacon.io"} or not DACON_PATH.match(parsed.path):
        return False
    # Only the status above the navigation bar is authoritative. The schedule
    # below it includes closed stages even when submissions are still open.
    header, nav, _ = text.partition("대회안내")
    return bool(nav and DACON_CLOSED.search(header))


def rendered_detail(url):
    """Read the browser-visible public detail for known client-rendered providers."""
    parsed = urlsplit(url)
    if parsed.hostname in {"dacon.io", "www.dacon.io"} and (match := DACON_PATH.match(parsed.path)):
        schedule = f"https://dacon.io/{match[1]}/overview/schedule"
        content, _ = browser_page(schedule, DACON_HOSTS, r"상세\s*일정|대회 주요 일정")
        # Exclude the site's login and policy dialogs, which also contain dates.
        return content.rsplit("확인\n", 1)[-1].split("AI 해커톤 플랫폼")[0].strip()
    if parsed.hostname == "daker.ai" and re.fullmatch(PLATFORMS["DAKER"][2], parsed.path.rstrip("/")):
        ready = r"^상세 일정\s*\n20\d\d\.|" + INVITE_ONLY
        hosts = {"daker.ai"}
    elif parsed.hostname in {"www.yapp.co.kr", "yapp.co.kr"} and re.match(r"/(hackathon|events)(/|$)", parsed.path):
        ready = r"^행사 일시\s*\n20\d\d\."
        hosts = {"yapp.co.kr", "www.yapp.co.kr"}
    elif parsed.hostname == "bigtori.kalis.or.kr" and parsed.path.startswith("/contest/"):
        ready = r"공모 접수|접수 방법|접수 기간"
        hosts = {"bigtori.kalis.or.kr"}
    else:
        return None
    content, _ = browser_page(url, hosts, ready)
    if INVITE_ONLY in content:
        raise ValueError("event is invitation-only")
    # An on-page countdown changes every second. Keep the official rules and schedule stable for the cache.
    if parsed.hostname == "daker.ai":
        content = re.sub(r"(?s)현재 시간\n.*?(?=주요 일정|참가 신청|대회 개요\n)", "", content, count=1)
    return content


def local_timestamp(day, clock):
    if clock == "24:00":
        day, clock = day + timedelta(days=1), "00:00"
    return datetime.fromisoformat(f"{day.isoformat()}T{clock.zfill(5)}").replace(tzinfo=SEOUL).isoformat()


def labelled_window(content, pattern, start_field, end_field):
    for match in pattern.finditer(content):
        parts = match.groupdict()
        if not parts["start_year"]:
            continue
        year = int(parts["start_year"])
        year += 2000 if year < 100 else 0
        start_month = int(parts["start_month"])
        end_month = int(parts["end_month"] or start_month)
        end_year = int(parts["end_year"]) if parts["end_year"] else year + (end_month < start_month)
        end_year += 2000 if end_year < 100 else 0
        try:
            opening = date(year, start_month, int(parts["start_day"]))
            closing = date(end_year, end_month, int(parts["end_day"] or parts["same_month_day"]))
            if opening > closing:
                continue
            return {start_field: local_timestamp(opening, parts["start_time"]) if parts["start_time"] else opening.isoformat(),
                    end_field: local_timestamp(closing, parts["end_time"]) if parts["end_time"] else closing.isoformat()}
        except ValueError:
            continue
    return {}


def application_window(content):
    return labelled_window(content, NOTICE_RANGE, "application_start", "application_deadline")


def university_event_window(content):
    period = labelled_window(content, COMPETITION_RANGE, "event_start", "event_end")
    if period:
        return period
    # Only accept a complete, explicitly labelled single date. A partial
    # range, announcement of results or two separate rounds is ambiguous.
    days = set()
    for line in content.splitlines():
        match = COMPETITION_DAY.fullmatch(line.strip())
        if not match:
            continue
        year, month, day, weekday = match.groups()
        try:
            stamp = date(int(year) + (2000 if len(year) == 2 else 0), int(month), int(day))
        except ValueError:
            return {}
        if weekday and weekday != "월화수목금토일"[stamp.weekday()]:
            return {}
        days.add(stamp.isoformat())
    if len(days) != 1:
        return {}
    only_day, = days
    return {"event_start": only_day, "event_end": only_day}


def daker_schedule(content):
    """Use labelled stages. The overall range supplies the years for the rows."""
    table = re.search(r"^상세 일정\s*\n(20\d\d\.\d\d\.\d\d)\s*~\s*(20\d\d\.\d\d\.\d\d)([\s\S]*?)^상금 및 혜택", content, re.M)
    if not table:
        return {}
    start, end = (date.fromisoformat(value.replace(".", "-")) for value in table.groups()[:2])
    schedule = {}
    submissions = []
    sessions = []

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
        r"^(기타|제출|평가|최종)\n#\d+\n([^\n]+)\s*\n\s*(\d{1,2}/\d{1,2} \d\d:\d\d)\s*~\s*(\d{1,2}/\d{1,2} \d\d:\d\d)",
        table[3], re.M,
    )
    for kind, label, opening, closing in rows:
        if kind == "기타" and "참가 접수" in label and (deadline := stage_time(closing)):
            schedule["application_start"] = stage_time(opening)
            schedule["application_deadline"] = deadline
        elif kind == "제출" and (deadline := stage_time(closing)):
            submissions.append((stage_time(opening), deadline))
        elif kind in ("평가", "최종") and re.search(r"발표\s*평가|오프라인\s*발표|본선\s*개최", label):
            begins, ends = stage_time(opening), stage_time(closing)
            if begins and ends:
                sessions.append((begins, ends))
    if submissions:
        openings = [opening for opening, _ in submissions if opening]
        if openings:
            schedule["submission_start"] = min(openings)
        schedule["submission_deadline"] = max(deadline for _, deadline in submissions)
    if sessions:
        schedule["event_start"] = min(begins for begins, _ in sessions)
        schedule["event_end"] = max(ends for _, ends in sessions)
    return schedule if schedule.get("application_deadline") and submissions else {}


def aifactory_schedule(content):
    """Read registration and submission rows separately from the event's overall dates."""
    stamp = r"20\d\d\.\d{2}\.\d{2} \d{2}:\d{2}"
    rows = re.findall(rf"^([^\n]+)\n({stamp})\s*~\s*({stamp})(?=\n([^\n]+)|$)", content, re.M)
    schedule = {}
    submissions = []
    for label, start, end, detail in rows:
        opening, closing = [datetime.strptime(value, "%Y.%m.%d %H:%M").replace(tzinfo=SEOUL).isoformat()
                            for value in (start, end)]
        if label == "참가 접수":
            schedule.update(application_start=opening, application_deadline=closing)
        elif "제출" in label or (label == "대회 기간" and "제출 가능" in detail):
            submissions.append((opening, closing))
    if submissions:
        schedule["submission_start"] = min(start for start, _ in submissions)
        schedule["submission_deadline"] = max(end for _, end in submissions)
    return schedule


def bdai_schedule(content):
    """Resolve the schedule tab's month/day rows within the dated listing range."""
    span = re.search(r"(20\d\d\.\d\d\.\d\d)\s*[-~]\s*(20\d\d\.\d\d\.\d\d)", content)
    if not span:
        return {}
    start, end = (date.fromisoformat(value.replace(".", "-")) for value in span.groups())
    if not 0 <= (end - start).days < 365:
        return {}
    labels = {
        "참가 신청 및 팀 빌딩 시작": "application_start",
        "참가 신청 및 팀 빌딩 마감": "application_deadline",
        "해커톤 시작": "event_start",
        "과제 수행 및 최종 산출물 제출 마감": "submission_deadline",
        "최종 발표 및 시상식": "event_end",
    }
    schedule = {}
    for month, day, label in re.findall(r"^(\d\d)\.(\d\d)\n([^\n]+)", content, re.M):
        field = next((key for prefix, key in labels.items() if label.startswith(prefix)), None)
        if field:
            year = start.year + int((int(month), int(day)) < (start.month, start.day))
            stamp = date(year, int(month), int(day))
            if start <= stamp <= end:
                schedule[field] = stamp.isoformat()
    return schedule


def notice_schedule(candidate, content):
    """Read separately labelled published deadlines on official Korean pages."""
    url = urlsplit(candidate["url"])
    if url.hostname == "bdai.co.kr" and re.fullmatch(r"/lectures/contest/\d+/?", url.path):
        return bdai_schedule(content)
    if url.hostname in {"dacon.io", "www.dacon.io"} and DACON_PATH.match(url.path):
        schedule = application_window(content.replace("참가 기간", "접수 기간"))
        deadline = re.search(
            r"리더보드 제출 마감\s*[:：]\s*(20\d\d)년\s*(\d{1,2})월\s*(\d{1,2})일(?:\([^)]*\))?\s*(\d{1,2}:\d\d)", content,
        )
        if deadline:
            closing = date(*map(int, deadline.groups()[:3]))
            schedule["submission_deadline"] = local_timestamp(closing, deadline[4])
        return schedule
    if url.hostname == "aifactory.space" and re.fullmatch(PLATFORMS["AI Factory"][2], url.path):
        return aifactory_schedule(content)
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
                schedule["submission_start"] = local_timestamp(opening, start_clock)
                schedule["submission_deadline"] = local_timestamp(closing, end_clock)
        return schedule
    # Rechecks of known events carry the official URL but no listing flags.
    university = (url.hostname or "").endswith(".ac.kr")
    notice = university or candidate.get("korean_notice") or candidate["source"] in DOMESTIC_SOURCES
    schedule = application_window(content) if notice else {}
    if university:
        schedule.update(university_event_window(content))
    return schedule
