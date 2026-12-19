# AI 대회 캘린더

전 세계 AI 해커톤·경진대회의 **접수·제출 시작과 마감, 행사 일정**을 한국 시간 기준으로 확인할 수 있습니다. GitHub Actions가 매일 공개 공고를 확인하고 캘린더를 갱신합니다.

**[캘린더 열기](https://pakyeon.github.io/AI-COMPETITION/)** · [공고 제보하기](https://github.com/pakyeon/AI-COMPETITION/issues/new)

## 일정 찾기

| 하고 싶은 일 | 보기 |
| --- | --- |
| 오늘부터 이어지는 일정을 날짜순으로 확인 | [타임라인](https://pakyeon.github.io/AI-COMPETITION/) |
| 특정 날짜의 접수·제출·행사 일정 확인 | [달력](https://pakyeon.github.io/AI-COMPETITION/?view=calendar&stage=all) |
| 대회별 접수 마감을 비교 | [접수 마감 목록](https://pakyeon.github.io/AI-COMPETITION/?view=list&stage=application) |
| 대회별 제출 마감을 비교 | [제출 마감 목록](https://pakyeon.github.io/AI-COMPETITION/?view=list&stage=submission) |

대회명이나 주최사를 검색하고 상세 필터에서 **개최 국가, 참가 지역 조건, 대회 유형, 기술 주제, 참가 방식, 규모**를 조합할 수 있습니다. 검색과 필터를 적용한 화면은 페이지 주소로 공유할 수 있습니다.

개최 국가에는 공고에서 확인한 개최지가 표시됩니다. 국적과 거주 요건은 참가 지역 조건에서 확인하세요. 일정은 한국 표준시 기준 날짜로 표시합니다. 접수 전 공식 공고에서 정확한 시각을 확인하세요.

## 수집 출처

- **국내 대회 플랫폼** [DACON](https://dacon.io/competitions) · [DAKER](https://deck.daker.ai/) · [AI Factory](https://aifactory.space/ko/competition) · [BDAI](https://bdai.co.kr/lectures/contest/) · [HACK:ON](https://hackon.kr/hackathons)
- **해외 대회 플랫폼** [Devpost](https://devpost.com/hackathons) · [MLH](https://www.mlh.com/) · [DrivenData](https://www.drivendata.org/competitions/) · [EvalAI](https://eval.ai/) · [Zindi](https://zindi.world/competitions) · [AIcrowd](https://www.aicrowd.com/challenges) · [Unstop](https://unstop.com/hackathons)
- **대학 공고** [서울대 공과대학](https://eng.snu.ac.kr/communication/notice/notice) · [서울대 창업지원단](https://startup.snu.ac.kr/bbs/board.php?bo_table=sub5_1) · [세종사이버대 AI학과](https://cms.sjcu.ac.kr/artificial-intelligence/community/data.do) · [상지대](https://www.sangji.ac.kr/prog/bbsArticle/BBSMSTR_000000000031/list.do)
- **공공기관·창업 공고** [K-Startup](https://www.k-startup.go.kr/web/contents/bizpbanc-ongoing.do) · [기업마당](https://www.bizinfo.go.kr/sii/siia/selectSIIA200View.do) · [NIPA](https://www.nipa.kr/home/2-1) · [K-water](https://m.kwater.or.kr/kiwe/news/notiList.do?brdId=KW17&s_mid=2034) · [한전KPS](https://www.kps.co.kr/web/communication/kpsnews/notice.do) · [국토안전관리원](https://bigtori.kalis.or.kr/contest/list)
- **행사 플랫폼** [Luma 서울](https://luma.com/seoul) · [connpass](https://connpass.com/search/?q=AI)
- **공개 웹·소셜** OpenAI 웹 검색 · SearXNG · Threads · Instagram

### 검색으로 찾는 젠랭크 공고

젠랭크는 [이용약관](https://www.genrank.com/terms?hl=ko)에 따라 사이트를 직접 스크래핑하지 않습니다.
기존 SearXNG에서 연도가 확인되는 공식 해커톤 공고를 찾아 [검토 목록](data/review.json)에 넣습니다.
검색 요약으로 날짜를 추정하거나 자동 게시하지 않으며, 검색에 아직 색인되지 않은 공고는 찾지 못할 수 있습니다.

## 데이터와 제보

한 대회에 공식 트랙이 여러 개면 트랙마다 별도 일정으로 표시합니다. 같은 트랙을 다시 소개하는 종합 공지는 [정정 설정](config/overrides.json)에 정확한 공고 주소를 지정해 수집 대상에서 제외할 수 있습니다. 접수와 1차 제출 마감이 같은 시각이어도 두 단계는 따로 표시합니다.

일정은 주최사가 공개한 날짜를 기준으로 게시합니다. 정정이나 새 대회 제보에는 **대회명, 공식 공고 주소, 확인할 일정**을 함께 남겨주세요. [제보와 수정 요청](https://github.com/pakyeon/AI-COMPETITION/issues/new)

- [공개 일정 데이터](https://pakyeon.github.io/AI-COMPETITION/events.json) · [대회별 원본](data/events)
- [최근 수집 결과](data/report.json) · [이전 수집 기록](data/reports) · [검토 중인 공고](data/review.json)
