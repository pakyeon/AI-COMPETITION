"""GitHub Actions summary and an automatically maintained operations issue."""

import json
import os
import subprocess
import sys
from pathlib import Path

TITLE = "AI 대회 달력 운영 확인"
ROOT = Path(__file__).resolve().parent.parent
REPORT = ROOT / "data/report.json"
REVIEW = ROOT / "data/review.json"


def read(path, default):
    return json.loads(path.read_text()) if path.exists() else default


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
        print(f"| {name} | {row['found']} | {row.get('detail_checks', 0)} | {row.get('detail_deferred', 0)} |"
              f" {row['new']} | {row['changed']} | {row.get('date_review', 0)} | {len(row['errors'])} |")
    for name, row in sorted(report["sources"].items()):
        if backup := row.get("fallback"):
            print(f"\n- {name} 직접 조회 실패 · {backup['route']}에서 후보 {backup['found']}건 확인")
        if row.get("closed"):
            print(f"\n- {name} 마감·연습 대회 {row['closed']}건 제외")
    model = report.get("openai_model")
    print("\nOpenAI API " + ((model or "활성") if report["openai_enabled"] else "미설정"))
    print("\nSearXNG " + ("활성" if report["searxng_enabled"] else "미설정"))


def gh(*args):
    return subprocess.run(["gh", *args], text=True, capture_output=True, check=True).stdout


def issue_link(url):
    return url.replace("<", "%3C").replace(">", "%3E").replace("\n", "").replace("\r", "")


def error_description(error):
    return {
        "gaierror": "도메인 주소를 찾을 수 없음",
        "URLError (gaierror)": "도메인 주소를 찾을 수 없음",
        "URLError (SSLCertVerificationError)": "서버 인증서 검증 실패",
        "ValueError (X public timeline rate-limited)": "공개 타임라인 요청 제한",
        "ValueError (Threads public search returned no available posts)": "공개 검색에서 게시물을 조회할 수 없음",
    }.get(error, error)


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
        if failure["count"] < 3:
            continue
        row = report["sources"][name]
        detail = f"- {name} · {failure['count']}일 · " + ", ".join(dict.fromkeys(map(error_description, row["errors"])))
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
        body.extend(["### 3일 이상 일부 요청이 실패한 출처", *repeated, ""])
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
