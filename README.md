# AI 대회 캘린더

전 세계 AI 해커톤·경진대회의 접수 마감, 제출 마감, 행사 일정을 모아 GitHub Pages에 게시합니다. 달력은 한국 시간으로 표시하며, 날짜만 공개된 공고는 해당 날짜를 그대로 사용합니다.

기본 화면은 날짜별 타임라인입니다. 달력에서 날짜를 선택하면 그날의 일정을 볼 수 있고, 목록에서는 전체 기간의 대회를 마감이나 행사 시작일로 정렬할 수 있습니다. 접수 마감·제출 마감·행사 일정은 각각 선택할 수 있습니다. 상세 필터는 접수 상태, 대회 형태, 기술 주제, 참가 방식, 개최 국가, 참가 지역 조건, 규모를 지원합니다. 기술 주제는 대회명에 명시된 용어에서 분류하며, 검색어와 필터는 페이지 주소로 공유할 수 있습니다.

## 실행과 배포

- **Actions → AI competition calendar → Run workflow → refresh**에서 수집·검증·배포를 실행합니다. **deploy**는 현재 저장된 데이터만 배포합니다.
- 예약은 매일 **08:20 KST**(전날 23:20 UTC)입니다. [GitHub Actions 예약 실행](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule)
- GitHub **Settings → Pages → Build and deployment → Source**를 **GitHub Actions**로 지정합니다. 기본 브랜치는 `main`입니다.
- **Settings → Secrets and variables → Actions**에 `OPENAI_API_KEY`를 등록하면 새 공고 발굴과 상세 필드 추출이 활성화됩니다. 기본 모델은 `gpt-6-luna`이며, 변수 `OPENAI_MODEL`로 변경할 수 있습니다. 실행 보고서에 모델을 표시합니다.
- GitHub Actions는 워크플로 실행 중에만 러너 내부에서 SearXNG를 띄워 X·Threads·Instagram의 공개 게시물을 검색합니다. 별도 서버를 사용할 때는 JSON 출력을 허용하는 HTTPS 주소를 시크릿 `SEARXNG_URL`에 등록합니다. Instagram의 지정 공개 계정도 읽으려면 Actions 변수 `ENABLE_INSTALOADER=1`을 지정합니다.

일정·공고 출처는 [config/sources.json](config/sources.json)에서 수정합니다. Devpost, MLH, DrivenData의 구조화된 일정은 API 키 없이도 갱신됩니다. EvalAI의 공개 목록에서는 주최사 안내문으로 제출 일정을 확인합니다. DACON, AIcrowd, Zindi, Unstop, connpass는 공개 응답에서 확인되는 범위에서 조회합니다. Kaggle은 `KAGGLE_API_TOKEN` 시크릿이 있으면 대회 API를 호출하며, 미설정 시 웹 검색에서 공식 공고를 찾습니다. 공개 목록 차단이나 클라이언트 렌더링으로 링크를 얻기 어려운 플랫폼은 다국어 웹 검색에서 찾은 공식 공고를 보완 출처로 사용합니다.

국내 대회는 DAKER·AI Factory의 목록, DAKER의 최근 모집 공지, Luma 서울, BDAI·HACK:ON과 대학·공공기관의 공개 공고 목록을 확인합니다. 출처 목록은 [collect/korean_feeds.py](collect/korean_feeds.py)와 [collect/korea.py](collect/korea.py)에 있습니다. Chromium은 목록이나 일정이 브라우저에서 표시되는 출처에 사용합니다. SearXNG는 행사 유형과 공고 도메인별 국내 검색어를 하루 세 개씩 순환합니다. `개최 국가`는 확인된 개최지를, 참가 지역 조건의 `한국 대상 명시`는 국적·거주지 등 공고에 명시된 참가 조건을 기준으로 합니다.

기본 일일 OpenAI 웹 검색 요청은 3회이며, 요청당 검색 도구 호출은 1회입니다. 모델·데이터 경진대회와 해커톤을 각각 검색하고, 세 번째 요청은 한국어 전용 검색에 씁니다. X·Threads·Instagram은 SearXNG로 계속 검색합니다. 출처와 검색어별로 발견, 공식 검증, 신규 게시 건수를 `data/report.json`에 기록합니다.

게시물의 링크나 대회명으로 주최사 공고를 찾습니다. 별도로 검색한 공식 페이지는 게시물과 대회명이 일치하는 경우에만 반영합니다. 상세 페이지 확인은 기본 16회로 제한하며, 아직 확인하지 않은 공식 공고와 모델·데이터 경진대회 후보를 우선합니다. 공식 구조화 일정은 직접 검증하고 확인 내용과 모델이 같으면 추출 결과를 재사용합니다. `openai_extraction_requests`에는 상세 확인 중 실제로 요청한 유료 추출 횟수를 기록합니다. Dev-Event는 수집 대상에서 제외합니다.

## 데이터와 검토

- `site/events.json`은 공개 달력의 확정 데이터이며 Actions가 갱신합니다. 이미 확인된 공고를 수집하지 못한 날에는 마지막으로 확인한 일정을 유지합니다.
- `data/report.json`은 최근 실행의 출처별 집계입니다. 실패가 연속 3일 기록되거나 확인이 필요한 공고가 있으면 운영 Issue 하나를 업데이트합니다.
- `data/review.json`은 일정 근거가 부족하거나 공식 공고에 접속할 수 없는 새 후보의 주소를 유지합니다. `config/overrides.json`의 `aliases`에 `"공식 URL": "기존 이벤트 ID"`를 추가하면 동일 대회로 연결합니다. `events`에 `"이벤트 ID": {"submission_deadline": "2027-01-31"}`처럼 확인한 필드를 추가하면 이후 자동 갱신에도 적용됩니다. 확인을 마친 주소는 `resolved_review_urls` 배열에 기록합니다.
- 대회 규모는 공개 참가 등록 수 또는 USD 상금을 기준으로 합니다. 1,000명 또는 $50,000 이상은 대규모, 100명 또는 $5,000 이상은 중규모입니다. 공개 기준이 그보다 낮으면 소규모이며, 사용할 수 있는 수치가 없으면 미공개입니다. 다른 통화로 공고된 상금은 원문으로 보여줍니다.

## 배포 실패 확인

Actions에서 단계가 시작되기 전에 실패하면 실행 페이지의 **Annotations**를 먼저 확인합니다. GitHub 계정 결제 문제로 실행이 잠긴 경우 소유자 계정의 **Billing and licensing**에서 잠금을 해결한 다음, Pages 출처와 시크릿을 확인하고 `refresh`를 다시 실행합니다.

## 로컬 확인

```sh
python -m collect.pipeline --smoke
python -m collect.verify site/events.json
python -m unittest discover -s tests
node --test tests/calendar-model.test.mjs
python -m http.server 3000 --directory site
```
