# 2026-09-10 관찰·자동매매 밀도

대표님 요청은 구조구간 크기 축소, 실시간 관찰차트 아래 TradingView 기본 표시, 자동매매 오른쪽 편중 해소와 긴 목록 높이 제한이다. 기존 inline shell과 browser 회귀만 수정. API/엔진/거래상태는 변경하지 않는다.

원인: `watch-chart-grid` 다음 구조구간 다음에 접힌 TV가 있어 읽기 순서가 어긋났다. 자동매매는 왼쪽 탭 한 개와 오른쪽 카드 전체 적층으로 구성돼 오른쪽만 길었다. 기존 DOM 소비자와 이벤트를 보존하며 표시 격자를 재조립했다.

반영: TV는 실시간차트와 같은 왼쪽 열에서 바로 다음, 기본open, 360/300px. 구조구간은 자동 여러 열의 짧은 행과240px 최대높이. 운영은 전체폭 탭+2열 카드, 모바일1열,340px 최대높이/내부스크롤/sticky제목. 카드에 키보드 포커스와 이름 부여. 폴링 시 카드/표 스크롤 복원(초기 미존재 위치는 복원하지 않음).

스킬: 이전 impeccable 제품 UI/레이아웃 기준을 이어 적용. 역할: lead 구현/통합, test_contracts 브라우저 회귀 배타 작성, qa TEMP 시각 독립검수. 외부 호출 없이 TradingView script/widget fixture를 사용해 symbol/interval 배선을 확인한다.

최종 이미지에서 lead가 상단 시장관3열의 빈 높이를 추가 발견했다. 시장관/노출 왼쪽 적층·호가 오른쪽280px 내부목록, 모바일1열로 보완하고 호가 스크롤을 갱신 후 보존했다.

검증:
- Python `tests/test_crypto_desk.py tests/test_desk_route_contract.py` **134 passed** (`--basetemp TEMP/desk-watch-grid-final-py`, cacheprovider off). 초기 스크롤의 `||0` 관례는 데이터0폴백 정적 규칙에 걸려, 미존재 시 복원 생략으로 수정 후 재검증했다.
- `node tests/desk_chart_harness.mjs`: **ACTIVE47/47**.
- lead 브라우저 실행: **24검사/40상태 오류0**, `TEMP/desk-briefing-tzSczp`. 최신 상단 밴드의 결과는 아래 최종 표적 검수에 추가한다.
- qa: 최신 구조1920은3열/375는1열,240px·10개 보존. 관리 저널339px/내용1375px, End로끝1036 도달. TV기본펼침과실시간차트아래확인. `TEMP/desk-watch-trade-qa-72b3f59f`. lead가 구조와자동매매1920직접 열어 확인.
- 상단 밴드 포함 최종 브라우저: **25검사/40상태 오류0**, `TEMP/desk-briefing-3rheCU/browser.json`. 호가5개/최대280px/아래까지스크롤/갱신위치보존/모바일1열. 최종 shell의 script parse·0폴백 정적 표적2통과, diff check 통과.
- 상단 밴드 qa 최종2폭: `TEMP/desk-market-final-99831d82`, 호가279px/내용453px·scrollTop80 갱신 보존, console/예상밖요청0. lead 최종1920이미지 확인.

실제 운영 API/TradingView 원격 렌더는 미확인. 봇/서버/collector 시작·재시작, control POST, 데이터 변경 없음.
