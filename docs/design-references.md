# AI 대회 캘린더 디자인 레퍼런스

[웹닷 가이드](https://webdot.co.kr/guide/%EC%9B%B9%EB%94%94%EC%9D%B8-%EC%B0%B8%EA%B3%A0-%EC%82%AC%EC%9D%B4%ED%8A%B8-10%EC%84%A0)의 목록에서 Designus, GDWEB, DBCUT을 직접 비교하고, 일정 탐색을 비교할 행사·아카이브 화면 7곳을 추가했습니다. 점수는 현재 캘린더에 적용할 수 있는 정도를 각각 5점 만점으로 평가한 값입니다. 동적 UI 항목은 아래에서 제안한 동작을 기준으로 평가했습니다. [평가 기준](2026-12-06-improvement-plan.md#2-디자인-레퍼런스와-선택용-시안)

| 시안 | 참고 화면과 눈여겨본 구조 | 캘린더에서의 탐색 | 적절성 / 구조 / 동적 UI | 가중 점수 |
| --- | --- | --- | --- | ---: |
| 마감 인덱스 | [Linear Changelog](https://linear.app/changelog)의 날짜 열과 본문 열 | 날짜별 묶음과 마감 종류를 고정한 채 다음 공고로 이동 | 5 / 5 / 4 | 95 |
| 서울에서 세계로 | [Luma Seoul](https://luma.com/seoul)의 도시와 일정 연결 | 도시·온라인 선택이 주 일정과 함께 바뀌며 선택을 주소에 저장 | 5 / 4 / 5 | 93 |
| 일정 데스크 | [GitHub Universe](https://githubuniverse.com/)의 메뉴 위계와 명확한 행동 버튼 | 월 달력과 선택 날짜의 공고를 나란히 표시 | 5 / 4 / 4 | 88 |
| 마감 콘솔 | [Raycast Changelog](https://www.raycast.com/changelog)의 보기 전환과 어두운 시각 위계 | 키보드로 검색 결과를 이동하고 상세를 오른쪽에서 열기 | 4 / 4 / 5 | 85 |
| 대회 아카이브 | [Apple WWDC26 Videos](https://developer.apple.com/videos/wwdc2026/)의 검색·필터·카드 구조 | 유형과 지역을 바꾸고 결과 수와 선택 조건을 확인 | 4 / 5 / 5 | 92 |
| 한국어 공고판 | [GDWEB 선정작](https://www.gdweb.co.kr/sub/list.asp?Txt_fgbn=1)의 한국어 데이터 목록과 열 정렬 | 마감일·규모 열을 정렬하고 좁은 화면에서는 날짜를 맨 앞에 배치 | 5 / 4 / 3 | 83 |
| 필터 중심 탐색 | [Designus 웹 레퍼런스](https://ko.designus.design/web-reference)의 필터 묶음과 탐색 격자 | 접수 상태·국가·주제 조합을 칩으로 확인하고 하나씩 해제 | 5 / 4 / 5 | 93 |
| 대회 편집실 | [DBCUT Fresh Cut](https://www.dbcut.com/)의 목록, 분류, 검색의 위치 | 주간 주요 마감과 전체 목록을 한 화면에 열고 같은 필터를 공유 | 4 / 4 / 4 | 80 |
| 주간 트랙 | [Stripe Sessions](https://stripesessions.com/)의 큰 제목과 별도 날짜 영역 | 가로 주간 달력에서 접수·제출·행사별 진행을 확인 | 5 / 5 / 4 | 95 |
| 세션 시간표 | [Next.js Conf](https://nextjs.org/conf)의 세션 정보와 이름 열 | 날짜 안에서 시각순으로 탐색하고 공고별 세부 일정을 펼치기 | 5 / 4 / 4 | 88 |

공통 표기는 한국 표준시, 접수 마감, 제출 마감, 행사 일정입니다. 모바일에서는 필터를 필요할 때 펼치고 상세를 별도 영역에서 엽니다. 날짜와 필터를 변경할 때 초점과 현재 위치가 유지돼야 합니다. 애니메이션은 변경된 영역을 찾는 데 쓰고, 시스템에서 모션 감소를 선택하면 즉시 전환합니다.
