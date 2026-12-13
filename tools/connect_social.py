# /// script
# requires-python = ">=3.10"
# dependencies = ["playwright==1.62.0"]
# ///
"""Interactive, local-only setup for the owner's AI-COMPETITION repository.

Run with `uv run tools/connect_social.py` or Python with Playwright installed.
Requires GitHub CLI and a local Chrome, Edge or Playwright Chromium browser.
Never run this script in Actions or on an untrusted machine.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
from urllib.parse import urlsplit

REPO = "pakyeon/AI-COMPETITION"
SITES = {
    "X": ("https://x.com/i/flow/login", "x.com", "CALENDAR_X_STATE"),
    "Threads": ("https://www.threads.com/login", "threads.com", "CALENDAR_THREADS_STATE"),
}


class SetupError(Exception):
    pass


def github(*args, data=None):
    # gh encrypts secrets on the client. Nothing sensitive is passed in argv.
    result = subprocess.run(["gh", *args], input=data, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, timeout=45)
    return result.returncode == 0


def open_browser(playwright):
    from playwright.sync_api import Error
    for channel in ("chrome", "msedge", None):
        try:
            return playwright.chromium.launch(channel=channel, headless=False)
        except Error:
            continue
    raise SetupError("Chrome 또는 Edge를 설치하거나 playwright install chromium 을 실행하세요.")


def connect(playwright, platform):
    url, domain, secret = SITES[platform]
    print(f"\n{platform} 전용 새 창이 열립니다. 기존 브라우저 프로필은 읽지 않습니다.")
    print(f"로그인 후 {domain} 홈 화면으로 이동하세요. 추가 인증도 브라우저에서 직접 마치세요.")
    browser = open_browser(playwright)
    try:
        context = browser.new_context(accept_downloads=False)
        page = context.new_page()
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        answer = input(f"로그인 완료 후 {REPO}의 {secret}에 이 세션을 등록하려면 YES를 입력하세요. 그 외에는 건너뜁니다. ").strip()
        if answer != "YES":
            return False
        if not any(urlsplit(tab.url).hostname in {domain, "www." + domain}
                   and urlsplit(tab.url).scheme == "https" for tab in context.pages):
            raise SetupError(f"{domain}에 돌아온 후 다시 시도하세요.")
        # Only this new context's site-specific session is used. Never save
        # browser storage, Instagram/SSO cookies or a raw state file to disk.
        allowed = {"auth_token", "ct0"} if platform == "X" else {"sessionid", "csrftoken", "ds_user_id", "mid", "ig_did"}
        cookies = [c for c in context.storage_state()["cookies"]
                   if c["domain"].lstrip(".") in {domain, "www." + domain} and c["name"] in allowed and c["value"]]
        required = {"auth_token", "ct0"} if platform == "X" else {"sessionid"}
        if not required <= {c["name"] for c in cookies}:
            raise SetupError("로그인이 확인되지 않아 저장하지 않았습니다. 홈 화면이 열린 후 다시 시도하세요.")
        state = json.dumps({"cookies": cookies, "origins": []}, separators=(",", ":")).encode()
        if not github("secret", "set", secret, "--repo", "github.com/" + REPO, data=state):
            raise SetupError("GitHub 등록 실패. 계정 권한과 연결을 확인하세요.")
        print(f"{platform} 등록 완료")
        return True
    finally:
        browser.close()


def main():
    parser = argparse.ArgumentParser(description="AI 대회 달력 로그인 연결")
    parser.add_argument("platform", choices=["X", "Threads", "both"], nargs="?", default="both")
    args = parser.parse_args()
    if os.getenv("CI") or not sys.stdin.isatty() or os.getenv("DEBUG") or os.getenv("GH_DEBUG"):
        sys.exit("디버그 로그를 끄고 본인의 로컬 터미널에서 실행하세요.")
    if not shutil.which("gh") or not github("api", "--hostname", "github.com", f"repos/{REPO}/actions/secrets/public-key"):
        sys.exit("GitHub CLI(gh)를 설치하고 gh auth login --hostname github.com --web 으로 저장소 관리자 계정에 로그인하세요.")
    from playwright.sync_api import sync_playwright
    print(f"대상은 https://github.com/{REPO} 의 Actions Secrets입니다.")
    print("세션은 계정 접근 권한이 있습니다. 신뢰하는 저장소에서만 등록하세요. 기존 같은 이름의 값은 교체됩니다.")
    print("비밀번호나 인증 코드는 공식 로그인 화면에만 입력하세요. 이 터미널이나 채팅에는 입력하지 마세요.")
    sites = list(SITES) if args.platform == "both" else [args.platform]
    success = 0
    with sync_playwright() as playwright:
        for platform in sites:
            try:
                success += int(connect(playwright, platform))
            except SetupError as error:
                print(str(error))
            except Exception:
                print(f"{platform} 연결 실패. 브라우저와 GitHub 로그인 상태를 확인하세요.")
    print(f"연결 완료 {success}/{len(sites)}")
    return int(success != len(sites))


if __name__ == "__main__":
    sys.exit(main())
