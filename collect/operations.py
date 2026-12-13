"""GitHub Actions summary and an automatically maintained operations issue."""

import json
import os
import subprocess
import sys
from datetime import date, timedelta
from pathlib import Path

from .network import RETIRED_BOARDS, RETIRED_SOCIAL
from . import signed_social

TITLE = "AI 대회 달력 운영 확인"
ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "data/report.json"
REVIEW = ROOT / "data/review.json"


def read(path, default):
    return json.loads(path.read_text()) if path.exists() else default


def social_summary(report):
    if not report.get("social_posts"):
        return
    print("\n### 소셜 게시물별 수집 결과\n")
    print("| 플랫폼 | 후보 | 후기 제외 후 | 게시물 확인 | 원문 후보 연결 | 상세 조회 | 일정 확인 | 반영 | 신규 | 중복 | 오류 | 신규 전환율 |")
    print("|---|" + "---:|" * 11)
    for name, row in sorted(report["social_posts"].items()):
        keys = ("found", "relevant", "checked", "linked", "detailed", "dated", "verified", "new", "duplicate", "error")
        rate = f"{100 * row['new'] / row['found']:.1f}%" if row["found"] else "—"
        print(f"| {name} | " + " | ".join(str(row[k]) for k in keys) + f" | {rate} |")
    print("\n하루에 같은 게시물은 단계별로 한 번만 셉니다. 한 게시물의 여러 링크에서 중복과 신규가 함께 나올 수 있습니다.")
    # A standalone authentication probe has no per-post overlap with the daily run.
    compared = []
    for platform in signed_social.PLATFORMS:
        signed = report.get("sources", {}).get(signed_social.name(platform))
        if signed and not signed.get("probe_run") and "signed_only" in report["social_posts"].get(platform, {}):
            compared.append(platform)
    if compared:
        print("\n### 로그인 검색과 공개 검색 비교\n")
        print("| 플랫폼 | 로그인 상태 | 로그인에서만 | 공개 검색에서만 | 양쪽 모두 |")
        print("|---|---|---:|---:|---:|")
        for platform in compared:
            state = report["sources"].get(signed_social.name(platform), {}).get("session_status", "not_configured")
            row = report["social_posts"][platform]
            cells = [f"{row[key]} / {row[key + '_new']}" for key in ("signed_only", "public_only", "both")]
            print(f"| {platform} | {error_description(state)} | " + " | ".join(cells) + " |")
        print("\n각 칸은 후기와 중복을 뺀 게시물 수 / 신규 대회로 이어진 게시물 수입니다.")
    print("\n### 공개 검색 색인 비교\n")
    print("| 기간 | 플랫폼 | 기록 일수 | 후보 누계 | 상세 조회 | 반영 | 신규 | 후보 대비 신규 비율 |")
    print("|---|---|---:|---:|---:|---:|---:|---:|")
    today = date.fromisoformat(report["date"])
    for offset in (0, 7):
        end = today - timedelta(days=offset)
        start = end - timedelta(days=6)
        days = [start + timedelta(days=index) for index in range(7)]
        records = [report if day == today else read(REPORT.parent / "reports" / f"{day}.json", {}) for day in days]
        for name in sorted(report["social_posts"]):
            source = name + " · SearXNG"
            rows = [r["sources"][source] for r in records if source in r.get("sources", {})]
            found, checks, verified, new = [sum(row.get(k, 0) for row in rows)
                                            for k in ("found", "detail_checks", "verified", "new")]
            rate = f"{100 * new / found:.1f}%" if found else "—"
            print(f"| {start} ~ {end} | {name} | {len(rows)}/7 | {found} | {checks} | {verified} | {new} | {rate} |")
    print("\n비교 표는 검색어 간 중복을 포함한 출처별 누계입니다. 기록 일수가 7일 미만이면 일부 날짜만 반영됩니다.")


def summary():
    report = read(REPORT, {})
    if not report:
        print("수집 보고서를 생성하지 못했습니다.")
        return
    print(f"## AI 대회 달력 · {report['date']} (KST)")
    print(f"\n확인한 대회 {report['verified_today']}건 · 전체 {report['confirmed']}건 · 검토 {report['review_count']}건")
    if report.get("awaiting_schedule"):
        print(f"\n주최 측 일정 발표 대기 {report['awaiting_schedule']}건 · 주간 자동 재확인")
    if retention := report.get("retention"):
        print(f"\n보관 범위 {retention['start']} ~ {retention['end']} · "
              f"범위 밖 후보 {retention['excluded_candidates']}건 · 기존 목록에서 정리 {retention['removed_events']}건")
    print("\n| 출처 | 발견 | 상세 확인 | 한도 이월 | 신규 | 변경 | 일정 검토 | 오류 |")
    print("|---|---:|---:|---:|---:|---:|---:|---:|")
    for name, row in sorted(report["sources"].items()):
        if row.get("probe_run"):
            name += " (별도 연결 진단)"
        print(f"| {name} | {row['found']} | {row.get('detail_checks', 0)} | {row.get('detail_deferred', 0)} |"
              f" {row['new']} | {row['changed']} | {row.get('date_review', 0)} | {len(row['errors'])} |")
    for name, row in sorted(report["sources"].items()):
        if backup := row.get("fallback"):
            print(f"\n- {name} 대체 조회 · {backup['route']}에서 후보 {backup['found']}건 확인")
        if row.get("retry_on"):
            print(f"\n- {name} 다음 직접 조회 가능일 {row['retry_on']} (KST)")
        if row.get("closed"):
            print(f"\n- {name} 마감·연습 대회 {row['closed']}건 제외")
    model = report.get("openai_model")
    print("\nOpenAI API " + ((model or "활성") if report["openai_enabled"] else "미설정"))
    print("\nSearXNG " + ("활성" if report["searxng_enabled"] else "미설정"))
    social_summary(report)


def gh(*args):
    return subprocess.run(["gh", *args], text=True, capture_output=True, check=True).stdout


def issue_link(url):
    return url.replace("<", "%3C").replace(">", "%3E").replace("\n", "").replace("\r", "")


def error_description(error):
    return {
        "ok": "조회 성공",
        "empty": "검색 결과 없음",
        "not_configured": "세션 미등록",
        "paused": "재시도 대기",
        "invalid_session": "세션 형식 오류 · 재연결 필요",
        "access_denied": "접근 거부 · 계정 상태 확인 필요",
        "gaierror": "도메인 주소를 찾을 수 없음",
        "URLError (gaierror)": "도메인 주소를 찾을 수 없음",
        "URLError (SSLCertVerificationError)": "서버 인증서 검증 실패",
        "rate_limited": "요청 제한",
        "login_required": "로그인 필요",
        "content_unavailable": "콘텐츠가 없거나 공개 조회 불가",
        "network_error": "네트워크 오류",
        "timeout": "응답 시간 초과",
        "tool_unavailable": "검색 프로그램 사용 불가",
        "unexpected_output": "검색 결과 형식 변경",
        "ValueError (university notice list unavailable)": "대학 게시판 목록 확인 실패",
        "ValueError (Threads public search returned no available posts)": "공개 검색에서 게시물을 조회할 수 없음",
    }.get(error, error)


def signed_search_covered(name, sources):
    """Only supersede public search failures, never downstream detail errors."""
    if name not in signed_social.PLATFORMS or sources[name].get("detail_checks"):
        return False
    signed = sources.get(signed_social.name(name), {})
    return (signed.get("session_status") in {"ok", "empty"}
            and signed.get("successful_jobs", 0) > 0 and not signed.get("errors"))


def issue():
    report = read(REPORT, {})
    if not report:
        return
    queue = read(REVIEW, [])
    review = [item for item in queue if not item.get("awaiting_schedule") or item.get("last_error")]
    waiting = [item for item in queue if item.get("awaiting_schedule") and not item.get("last_error")]
    repeated = []
    recovered = []
    for name, failure in report.get("failure_days", {}).items():
        # An earlier run's report can outlive a feed. Keep its metrics but stop alerting on it.
        if name in RETIRED_BOARDS.values() or name.partition(" · ")[0] in RETIRED_SOCIAL.values():
            continue
        if signed_search_covered(name, report["sources"]):
            continue
        row = report["sources"][name]
        needs_login = row.get("session_status") in {"login_required", "invalid_session", "access_denied"}
        if failure["count"] < 3 and not needs_login:
            continue
        reason = "직접 조회 대기" if row.get("paused") else ", ".join(dict.fromkeys(map(error_description, row["errors"])))
        detail = f"- {name} · {failure['count']}일 · {reason}"
        if row.get("retry_on"):
            detail += f" · 다음 직접 조회 {row['retry_on']}"
        backup = row.get("fallback")
        if backup:
            detail += f" · {backup['route']} 후보 {backup['found']}건"
        if backup and backup["found"] and not row.get("detail_checks"):
            recovered.append(detail)
        else:
            repeated.append(detail)
    body = [f"최근 확인일 {report['date']} (KST)", "",
            f"수동 검토 {len(review)}건 · 일정 발표 대기 {len(waiting)}건", ""]
    if review:
        body.extend(["### 공고 검토", ""])
        for row in review[:30]:
            url = issue_link(row["url"])
            reason = f" · {row['last_error']}" if row.get("last_error") else ""
            fields = ", ".join(row.get("fields", []))
            if fields:
                reason += f" · {fields}"
            body.append(f"- {row['message']}{reason} <{url}>")
        if len(review) > 30:
            body.append(f"- 나머지 {len(review) - 30}건은 `data/review.json`에서 확인할 수 있습니다.")
        body.append("")
    if repeated:
        body.extend(["### 로그인 확인이 필요하거나 3일 이상 요청이 실패한 출처", *repeated, ""])
    if recovered:
        body.extend(["### 직접 조회 실패 후 대체 경로에서 공고 후보를 찾은 출처", *recovered, ""])
    if waiting:
        body.extend(["### 주최 측 일정 발표 대기", ""])
        for row in waiting[:10]:
            body.append(f"- 다음 자동 확인일 {row['review_after']} <{issue_link(row['url'])}>")
        body.append("")
    repo = os.environ["GITHUB_REPOSITORY"]
    issues = json.loads(gh("issue", "list", "--repo", repo, "--state", "open", "--search", f'"{TITLE}" in:title', "--json", "number,title,author"))
    previous = next((str(item["number"]) for item in issues if item["title"] == TITLE and item["author"].get("is_bot")), None)
    if not (review or repeated or recovered):
        if previous:
            gh("issue", "close", previous, "--repo", repo)
        return
    run = f"https://github.com/{repo}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
    body.append(f"[최근 실행 기록]({run})")
    if previous:
        gh("issue", "edit", previous, "--repo", repo, "--body", "\n".join(body))
    else:
        gh("issue", "create", "--repo", repo, "--title", TITLE, "--body", "\n".join(body))


if __name__ == "__main__":
    if sys.argv[1] == "summary":
        summary()
    else:
        issue()
