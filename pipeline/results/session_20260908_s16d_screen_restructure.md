---
type: session-result
status: completed
updated: 2026-09-08
tags: [crypto, v2-rebuild, s16d, desk-v2, information-architecture, modular-ui]
branch: feature/v2-rebuild
base_head: ed18c25b
---

# S16-d — 화면 재편·모듈 분할

## 결과

Desk 단일 HTML을 운영·기회·포트폴리오·연구·학습/관제 5화면으로 재편하고, 공통 셸 1개·화면
5개·차트 스택 1개의 정확히 7파일로 분할했다. 운영 중복 카드는 소유 화면으로 통합했고, 시장·뉴스·
GEX/파생·AI/인물·고래는 기회 판단의 근거 위치에 남겼다. 표시 전용 AI·인물·고래 표면에는 봇 미소비
경계를 유지했다.

`/api/status.universe`는 `auto_trade.infra.config.CORE_SYMBOLS`에서 투영한다. UI의 실행 유니버스와 코어
테이프는 이 동적 목록을 사용하며, 실행 유니버스를 복제한 티커 리터럴 배열은 남기지 않았다. 주문·서명
경로, POST 허용목록, 봇/runtime, 데이터 원장은 변경하지 않았다.

## 1. 모듈 분할 지도

| 파일 | 크기 | 줄 | 소유 범위 | 의존 |
|---|---:|---:|---|---|
| `scripts/ops/desk/shell.html` | 101,846 B | 1,476 | 다크 토큰, 공통 포맷터·렌더 helper, 결측·KST/ET, 셸, 5화면 DOM, hash/키보드/ESC, 상태·제어, 15초 화면 폴링·12초 관찰 폴링 계약 | 서버 `/api/status`; 6 JS 모듈 로드 |
| `scripts/ops/desk/charts.js` | 42,243 B | 772 | lightweight-charts 5.2.1 SRI 로더, TradingView 귀속, 캔버스 폴백, 관찰·성과 차트와 차트 공용 렌더 | `shell.html` 공통 포맷터 |
| `scripts/ops/desk/ops.js` | 20,473 B | 243 | 자산·시드%, KILL/봇, 포지션·보호선, 리스크/관리 원장, 성과·비용·최근 7 KST일 | `shell.html`, `charts.js` |
| `scripts/ops/desk/opportunity.js` | 89,360 B | 1,089 | 9축 깔때기, 활성 시나리오, gate, 심볼 도면/14축/레벨/호가, 시장·뉴스·일정·AI·인물·고래 근거 | `shell.html`, `charts.js` |
| `scripts/ops/desk/portfolio.js` | 5,691 B | 61 | 방향 노출 예산, 활성 예약, 코어 호가 압력, WS/REST 원천 건강도 | `shell.html` |
| `scripts/ops/desk/research.js` | 33,750 B | 409 | Replay Lab, 전략/번들, 실행·결과, 홀드아웃, 정량 성적, 다이얼 변주·비교 | `shell.html` |
| `scripts/ops/desk/learning.js` | 25,718 B | 308 | 전략 귀속, 졸업 승인, excursion, 오늘 성적/진입·놓친 것·반복 패턴, 규칙 진단, LLM 복기, 로그 | `shell.html` |

공용 소유자는 `shell.html`과 `charts.js`뿐이다. 화면 모듈은 셸 공용 함수와 필요한 차트 함수만 호출하며,
다른 화면 모듈이 정의한 함수는 참조하지 않는다. 이 경계는 함수 정의·참조를 대조하는 정적 테스트로
잠갔다. 연구의 `genBundle`, 학습의 `loadLogs`·졸업 함수도 각 소유 파일로 분리했다.

## 2. 카드 귀속표

`ed18c25b`의 단일 `desk_ui.html`과 현재 7파일 source bundle을 같은 규칙(리터럴 `<h3>`)으로 다시 세면
**94 → 94**다. `tests/test_desk_route_contract.py`가 최종 94를 잠근다. 검수에서 지목된 구 이름 6개의
귀속은 다음과 같다.

| 구 카드 이름 | 최종 판정 | 현재 귀속·증거 |
|---|---|---|
| 봇 결정 피드 | 통합 | 같은 `j.decisions`를 운영의 `관리 판정 저널`로 단일화 (`scripts/ops/desk/ops.js:94`, `:161`) |
| 봇 오늘 | 통합 | 봇/KILL·오늘 gate/fill/manage·0건 경보를 운영 첫 스트립으로 단일화 (`scripts/ops/desk/ops.js:38-49`) |
| 시장관 | 복원 | 기회 결정 근거 카드의 명칭을 `시장관`으로 복원 (`scripts/ops/desk/opportunity.js:1084`) |
| 유동 관리 표본 | 이름 변경 | 같은 `excursion_census` 소비를 `MFE·MAE·포착률 근거`로 명확화 (`scripts/ops/desk/learning.js:298-303`) |
| 지금 내 자리 | 복원 | 열린 포지션·보호선 카드 명칭을 복원 (`scripts/ops/desk/ops.js:92`) |
| 학습 셀 졸업 승인 큐 | 복원·경계 명시 | 큐를 학습 화면에 유지하고 `사람 승인 경계`를 명시 (`scripts/ops/desk/shell.html:918`, `scripts/ops/desk/learning.js:131-159`) |

아래 행은 동적 반복 카드까지 포함하는 카드 family다. route/card 계약 검사는 고정 host와 동적 family
marker를 함께 검사한다.

| 카드/family | 화면 | 영역 | 티어 | 이동·통합·제거 |
|---|---|---|---|---|
| 평가 자산·시드 대비·오늘 실현 | 운영 | 항상 먼저 | D | 브리핑/성과 중복을 운영 첫 스트립으로 통합 |
| 봇·KILL·오늘 gate/fill/manage·신선도 | 운영 | 항상 먼저 | D | 구 자동매매 KPI와 mode banner 통합 |
| 열린 포지션·배율·현재 R·MFE/MAE·SL/TP 거리 | 운영 | 항상 먼저 | D | 구 자동매매 운영 카드 유지, 브리핑 복제 제거 |
| 재발 감사·리스크 판정·사이징 인과 | 운영 | 상세 | G | 구 자동매매 우열에서 이동 |
| 관리 판정 저널·레인 심장박동 | 운영 | 상세 | G | 구 자동매매 우열 유지; 브리핑 피드 복제 제거 |
| 성과 차트 4종·최근 청산·아쉬운 청산 | 운영 | 상세 | G | 구 성과 subview를 운영 상세로 통합 |
| 최근 7 KST 달력일·비용 축 | 운영 | 상세 | G | 구 브리핑/성과 중복을 운영 상세 단일 표면으로 통합 |
| 오늘→전기간 9축 깔때기 | 기회 | 항상 먼저 | D | 구 브리핑/자동매매 중복을 `/api/funnel` 단일 카드로 통합 |
| 활성 시나리오·진입밴드·SL/TP·TTL | 기회 | 항상 먼저 | D | 구 자동매매 시나리오 탭에서 이동 |
| gate 최근 판정·상위 사유 | 기회 | 항상 먼저 | D | 구 자동매매 gate 탭에서 이동 |
| 심볼 가격/상태·실시간 차트 | 기회 | 상세 | G | 구 관찰 화면에서 이동 |
| RSI·구조 구간·단기 구간·방향 14축 | 기회 | 상세 | G | 구 관찰 화면에서 이동 |
| 공개봉 수급·호가 사다리·파생·저장 감사본 | 기회 | 상세 | G | 구 관찰 화면에서 이동 |
| 도면/무효화·데이터 건강도·AI 근거 설명 | 기회 | 상세 | G | AI는 읽기 전용·봇 미소비 표기 유지 |
| 시장관(BTC 편향·상대강도·롱/숏 universe) | 기회 | 결정 근거 | C | 구 자동매매 시장 band를 결정 맥락으로 이동 |
| 코어 테이프·BTC 도면·크립토 24h | 기회 | 결정 근거 | C | 구 브리핑에서 이동 |
| 오늘 촉매·경제지표·미국시장·뉴스 | 기회 | 결정 근거 | C | KST+ET/EST·EDT 및 원천 감사 유지 |
| AI 데스크 해석 | 기회 | 결정 근거 | C | 표시 전용·매매 미사용 유지 |
| 인물 레이더·공개 지갑 모집단 | 기회 | 결정 근거 | C | 검증 링크·관측 전용·복사매매 아님 유지 |
| 크로스마켓 흐름·원천 상태 | 기회 | 결정 근거 | C | 해당 렌즈의 근거 위치 유지 |
| 방향 노출 예산·점유·예약 | 포트폴리오 | 항상 먼저 | D | 구 자동매매 시장 band에서 분리 |
| 코어 호가 압력 ±10bp | 포트폴리오 | 상세 | G | 구 자동매매 시장 band에서 분리 |
| WS 동기·침묵 스트림·REST 폴백 | 포트폴리오 | 상세 | G | 구 자동매매 시장 band에서 분리 |
| replay 진행·dataset/전략/번들·실행 | 연구 | 항상 먼저 | D | 구 백테스트 화면 재명명·유지 |
| 자연어 초안·초안 큐 | 연구 | 상세 | G | 구 백테스트 좌열 유지 |
| 결과·정량 성적·홀드아웃·비용 스트레스 | 연구 | 상세 | G | 구 백테스트 결과 카드 유지 |
| 파라미터 변주·성적표 비교 | 연구 | 상세 | G | 구 백테스트 하단 유지 |
| 전략 roster·기여/표본/상태 | 학습·관제 | 항상 먼저 | D | 구 자동매매 보유전략 subview에서 이동 |
| 학습 셀 졸업 승인 큐 | 학습·관제 | 항상 먼저 | D | 구 자동매매 우열에서 이동; 사람 승인 경계 유지 |
| MFE/MAE·반납 q75·유효 표본 | 학습·관제 | 상세 | G | 구 자동매매 유동관리 표본에서 이동 |
| 오늘 성적·오늘 진입·놓친 것·반복 패턴·심볼별 성적 | 학습·관제 | 상세 | G | 구 브리핑 section을 학습 원장으로 이동 |
| 규칙 진단·전략별 성적·다이얼 | 학습·관제 | 상세 | G | 구 자가발전 화면에서 이동 |
| LLM 청산 복기·AI 관리 섀도우 | 학습·관제 | 상세 | G | 표시 전용·제안 실행 0 유지 |
| 실시간 로그 | 학습·관제 | 상세 | G | 구 자동매매 우열에서 이동 |

삭제한 정보 카드는 0개다. 같은 원장을 반복 표시하던 운영 복제만 소유 화면에 통합했고, 해당 결정과 무관한
운영 정보가 기회 맥락에 다시 나타나지 않게 했다.

## 3. 서버 조립 방식

- `GET /`와 `/index*`는 `scripts/ops/desk/shell.html`을 요청마다 읽는다.
- `_DESK_ASSETS`의 정확한 6개 path만 `GET /desk/<name>.js`로 제공한다. cache-busting query는 path
  판정에서 제외해 `/desk/<name>.js?v=...`도 같은 파일을 주며, 경로 탐색과 임의 파일 서빙은 404다.
- HTML·JS·JSON 모두 기존 `_security_headers()`를 거쳐 `X-Frame-Options: DENY`,
  `Content-Security-Policy: frame-ancestors 'none'`, `X-Crypto-Desk-Server: 1`을 유지한다.
- POST `/api/ctl`의 `_ALLOWED_CTL`과 `/api/kill`·졸업·replay POST 경로는 변경하지 않았다.
- lightweight-charts URL·5.2.1 pin·SHA-384 SRI·anonymous CORS·캔버스 폴백을 `charts.js`에 그대로 이동했다.

## 4. 추가·갱신 테스트

- 신설 `tests/test_desk_route_contract.py`
  - 7파일 정확성, 5화면 route/loader, 셸·정적 모듈 보안 헤더, query 포함 정적 allowlist/path traversal 거부.
  - 수기 JSON 없이 실제 JS 렌더 함수의 속성 접근에서 5화면 API→widget 키 계약을 추출.
  - `exposure_budget_payload` monkeypatch로 `unit_r_fraction`을 제거한 뒤 서버 응답의 키 부재와 실제
    `portfolio.js` 렌더의 `— / 계측 없음 · 1R 비율 미산출`을 연속 검증.
  - `CORE_SYMBOLS → /api/status.universe → UI` 전달, 티커 리터럴 배열 부재, status 실패 시 마지막 성공
    유니버스·탭 유지, 7초 status 갱신 시 탭 재렌더, 빈 심볼 observe 요청 0건.
  - 화면 모듈 간 함수 교차 참조 0, 공용 helper의 셸·차트 소유, 셸 소유 top-level 상태를 정적 검증.
  - 375px DOM의 각 화면 첫 결정 host, native table 가로 접근, 44px touch target.
  - hash, 키보드 1~5, ESC, hidden 정지, 15초 화면/12초 관찰 폴링, 카드 family·`<h3>` 94개,
    결정-critical 카드 명칭, 금지 문자열.
- 갱신 `tests/test_crypto_desk.py`, `test_desk_time_axis.py`, `test_desk_active_plans.py`,
  `test_desk_direction_axes.py`, `desk_chart_harness.mjs`
  - 단일 HTML 직접 읽기를 7파일 source bundle로 전환.
  - 새 카드 소유·route 이름·동적 universe·화면 간 중복 제거 계약 반영.
  - 차트 하니스가 공통 셸+6 JS를 실제 서버 순서로 실행하도록 전환.

## 5. 검증

Windows 공용 pytest temp root는 기준선 첫 시도에서 접근 거부가 났다. 저장소 내부 전용 `TMP`/`TEMP`를
지정한 뒤 대표님 지정 pytest 명령을 그대로 실행했다.

```text
........................................................................ [ 34%]
........................................................................ [ 69%]
..............................................................           [100%]
206 passed in 25.85s
```

추가 정적 검증:

```text
py_compile=OK node_check=6/6 chart_harness=47/47 diff_check=OK
```

## 6. 경계·미해결

- 실행 중인 :9103은 `a8687d18` Python 프로세스다. HTML/JS는 요청마다 읽으므로 이번 파일 수정이 다음
  요청에 반영되지만, Python handler의 query 처리와 `desk_data.py`의 배치 판 9는 재기동 전까지 프로세스
  메모리에 반영되지 않는다. 이 세션은 지시대로 재기동·`ctl`·`--ensure`·`--teardown`을 호출하지 않았다.
- 375px 실브라우저 5화면은 lead가 `a8687d18` 기준으로 확인했다. 이번 검수 반영분은 DOM·정적 계약·Node
  렌더·pytest로 검증했고 실브라우저를 다시 열지 않았다.
- `https://s3.tradingview.com/tv.js` 동적 로드는 선존치이며 SRI가 없다. 이번 범위에서는 교체하지 않은
  알려진 한계다. lightweight-charts 5.2.1 로더의 SRI·anonymous CORS는 그대로 유지한다.
- S15의 margin/correlation/portfolio heat/partial-fill 및 S02 데이터 적격성은 producer가 생기는 후속
  슬라이스 소유다. S16-d는 값을 만들거나 가짜 빈 카드를 추가하지 않았다.
- S03의 `00_auto_trade/**`, `tests/auto_trade/**`와 `data/**`, `config/**`, `.env`는 이 작업에서 수정하지
  않았다. 병행 S03 작업으로 배치 SSOT가 9가 된 뒤 허용 범위인 `desk_data.py`의 읽기 전용 투영 상수만
  9로 맞췄다.
- commit하지 않았다.

## 7. 사용 workflow

- `impeccable`: 5화면의 결정 우선순위, 같은 객체의 모바일 상세 접근, 장식보다 원장 판독을 우선하는
  정보구조 기준으로 적용했다.
- `executing-plans`: 설계 SSOT의 S16-d 행과 검증 명령을 체크포인트로 실행했다.

## 8. 검수 반영

| # | 판정 | 반영 내용·사유 |
|---:|---|---|
| 1 | 반영 | `setIfChanged`·`symTabs`와 차트 재렌더 bridge를 셸로, `drawCandles`·`paintPerfStrip`을 `charts.js`로 이동했다. 화면 모듈 간 함수 참조 0을 정적 테스트로 잠갔다. |
| 2 | 반영 | 코어 테이프를 `SYMS.map(s => s.replace('USDT', ''))`로 바꾸고, 다중 티커 리터럴 배열을 전 source bundle에서 거부한다. |
| 3 | 반영 | 수기 route JSON을 삭제했다. 실제 JS 렌더 속성 접근에서 키를 추출하며, 생산자 monkeypatch→HTTP 응답 키 부재→실제 `portfolio.js` 결측 렌더까지 검증한다. |
| 4 | 반영 | status 실패 시 마지막 성공 유니버스·현재 심볼을 유지하고 매 status 갱신마다 `symTabs()`를 다시 그린다. 빈 심볼이면 warm/load/AI observe fetch를 보내지 않고 사유를 표시한다. |
| 5 | 반영 | 리터럴 `<h3>`를 `94 → 94`로 대조했다. 6개 구 카드 이름의 복원·통합·이름 변경은 §2 표에 파일:행으로 기록했다. |
| 6 | 반영 | 구 Desk 관찰 주기 12초를 `WATCH_POLL_MS=12000`으로 복원했다. 화면 status/page 주기는 15초로 유지해 주석·값의 역할을 분리했다. |
| 7 | 반영 | `unit_r_fraction` 결측은 `NaN%` 대신 `— / 계측 없음 · 1R 비율 미산출`을 표시한다. |
| 8 | 반영 | 정적 asset allowlist는 URL query를 제외한 path에 정확 일치시켜 `/desk/x.js?v=...`를 제공하고 미등록 path는 계속 404다. |
| 9 | 반영 | `briefLens`·`btPollTimer`를 셸 top-level 상태로 이동해 모듈 로드 순서 TDZ 위험을 없앴다. |
| 10 | 기록 | `s3.tradingview.com/tv.js` 무-SRI 동적 로드는 선존치 알려진 한계로 §6에 기록했다. 교체는 범위 밖이라 수행하지 않았다. |

변경 파일: `scripts/ops/desk/{shell.html,charts.js,ops.js,opportunity.js,portfolio.js,research.js}`,
`scripts/ops/crypto_desk.py`, `scripts/ops/desk_data.py`, `tests/test_desk_route_contract.py`, 이 세션 결과.

## 9. 2026-09-09~10 Desk 밀도·실화면 검수 (UI 후속)

**범위:** `scripts/ops/desk/*` UI와 기존 UI 테스트만. Python 앱/백엔드·계획·환경·의존성·거래 상태를 수정하지 않았고 commit하지 않았다. 기존 A/B 격리 감사(정적 layout / scoped detector)를 이어받았다. S12는 이 UI 작업으로 완료 승격하지 않는다.

**장면·과업:** 기존 다크 paper-shadow Desk에서 운영자는 자산·보호·기회와 그 원장 근거를 빠르게 비교한다. 기존 Atlas 색·타입·레일을 보존하고, 불필요한 빈 영역을 줄이되 긴 사유와 결측·0의 구분을 보존한다. 표는 자기 가로 스크롤, 본문은 줄바꿈, 작은 화면의 버튼은 44px를 유지한다.

**참조와 적용:** 대표님이 제공한 기존 GPT Web 샘플(`https://chatgpt.com/c/6aa16e93-a218-83e8-9a85-4aefd900f103`)의 좁은 감사 열·비교표·48~64px 빈 알림만 방향으로 사용했다. GPT 탭 조작·추가 생성은 하지 않았다. `ui-ux-pro-max:styles-csv-28`은 12px 패딩과 읽을 수 있는 데이터 밀도, `LIVE-20260909-W3C-REFLOW`는 본문 reflow와 표의 국소 가로 스크롤 기준을 차용했다. 원천 색·폰트·브랜드·장식은 복제하지 않는다. 기존 specimen 10건 중 이 정적 밀도 수정에 추가 적용할 적합 표본은 없음.

`impeccable`의 layout/polish/product·encyclopedia router/catalog/specimens/anti-ai/implementation을 읽고 scoped catalog latest/search를 실행했다. catalog는 2026-08-25 기준으로 stale. Live 확인: [60fps Flighty](https://60fps.design/shots/flighty-aircraft-stats-page)는 열람했으나 모션·외형은 채택하지 않았고, [UXSnaps Finance](https://www.uxsnaps.com/finance-dashboard)는 도구의 non-retryable safe-open 오류로 **latest check unavailable**. [W3C Reflow](https://www.w3.org/WAI/WCAG22/Understanding/reflow.html)는 열람했다. 카탈로그 전수 최신화·원본 영상 실검수라고 주장하지 않는다.

**실제 baseline 및 격리:** `safe-probe` 후 기존 `127.0.0.1:9103`의 정적 응답(200, Desk server header)과 읽기 전용 GET 화면 응답을 캡처했다. 별도 headless Chrome에서 코드의 실제 DOM/CSS/JS를 실행했다. POST·제어·AI 생성·외부 차트/CDN 요청을 차단했다. 이후 모든 비교·fixture는 캡처 JSON과 로컬 UI 파일로만 재생하며 추가 runtime GET=0. 봇/collector/Desk를 시작·재시작하지 않았다. 운영 중의 데이터 mtime 자체는 계속 변할 수 있으므로 이를 불변이라고 주장하지 않는다.

증거 디렉터리(비추적): `C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/`.
`qa.cjs`, `responses.json`, `shell-before.html` 및 원본 JS 사본, `baseline-*.png`, `baseline-matrix.json`, `final-*.png`, `final-matrix.json`에 동일 응답 전후 비교가 있다. 초기 live 캡처 `before-ops-1440.png`는 요청 대기 화면이므로 완료 화면 비교에서는 제외하고, 응답을 고정해 재실행한 `baseline-*`를 사용한다.

| 동일 캡처 응답 실측 | 변경 전 | 변경 후 1차 확인 |
|---|---:|---:|
| 1440px 깔때기 grid 높이 | 740px | 463px |
| 1440px 운영 성과 시작 y | 2085px | 826px |
| 1920px 콘텐츠 폭 | 1406px | 1718px |
| TV 스크립트 실패 영역 | 480px | 58px |

5경로 × 1440/1920/720/375/320 CSS px 렌더를 실행했고, 720×500은 1440×1000의 200% 확대와 같은 CSS viewport를 사용하는 **등가 reflow 검사**다(실브라우저 zoom 조작·실기기 검사가 아님). 1차 matrix는 전 화면 가로 넘침 0, pageerror 0. 표·strip·nav의 의도적 국소 가로 스크롤은 별도다. 기본 화면뿐 아니라 각 화면 하단·차트·폼·긴 원장도 스크롤 후 캡처·직접 이미지 검수했다.

독립 후속 검수(`aibrain_code_reviewer`, Ohm): 1200px 구 selector 우선순위, 최근 청산 긴 문자열 표 overflow, `available:true` 부분 노출 결측 사유 누락 3건을 accepted하여 UI에 반영했다. 추가 실화면에서 호가 사다리에 비해 빈 차트 좌열이 커서 기존 RSI·파생 패널을 차트 아래로 이동했다. 이 보완분·오류·빈 상태의 최종 검증은 아래 후속 결과에 기록한다.

### 최종 post-Ohm 검증·UI 동결

대표님 요청에 따라 UI와 관련 테스트 파일을 동결했다. 통합 전체 suite 착수 가능 상태이며, 이후 이 결과 문단만 append했다. Ohm 재검수는 신규 actionable 0, CRITICAL 0, 정적 검수 기준 PROVISIONAL이었다. 아래 실제 렌더 검증은 작성자가 별도로 실행했다. 기존 A/B 감사도 재시작하지 않았다.

이번 후속 변경 파일은 정확히 8개다. 앞선 §1~8의 Python 변경 목록은 이전 작업 기록이며 이번 후속 소유 범위가 아니다.

| 파일 | 최종 변경 |
|---|---|
| `scripts/ops/desk/shell.html` | 12px 카드 리듬, wide 폭 활용, 운영 성과를 주 열로 이동·감사 열 최대 384px, 표의 국소 스크롤, 긴 사유 줄바꿈, 모바일 최소 44px 조작 영역과 자동 높이, textarea 포커스 복원 |
| `scripts/ops/desk/opportunity.js` | 기존 RSI·파생 패널을 차트 아래로 이동. TV 식별자 없음·로딩·실패는 내용 높이, 장착 시 480px. 스크립트 15초 타임아웃·재시도·늦은 응답의 다른 화면 덮어쓰기 방지 |
| `scripts/ops/desk/ops.js` | 포지션 긴 근거를 표의 컨테이너 폭 안에서 읽을 수 있게 줄바꿈 |
| `scripts/ops/desk/portfolio.js` | 반복되는 상단 결측 사유는 방향 노출 상세로 안내. 부분 결측도 상세 사유 보존, 실제 0R와 구분 |
| `tests/desk_chart_harness.mjs` | TV 9개 상태·비동기 회귀 assertion 추가 |
| `tests/test_crypto_desk.py` | 기존 Atlas UI 계약의 폭·운영 열 구조 기대값 갱신 |
| `tests/test_desk_route_contract.py` | 부분 노출 결측의 긴 사유 escape·0.00R 보존 검증 |
| `pipeline/results/session_20260908_s16d_screen_restructure.md` | 이 후속 증거 append |

최종 캡처 응답 matrix는 아래 25조합 전부 렌더됐다. 각 화면의 `scrollWidth == clientWidth`, pageerror 0, 추가 runtime 요청 0이다. `final-matrix.json`의 26번째 객체는 별도 TV 58px 실측이다. 720px 열은 위에서 명시한 200% 등가 reflow다.

| 경로 | 1440 | 1920 | 720 | 375 | 320 | 빈 상태 / API 오류 확인 |
|---|---|---|---|---|---|---|
| ops | 통과 | 통과 | 통과 | 통과 | 통과 | 열린 포지션 없음·기회 CTA / 조회 실패·재시도 |
| opportunity | 통과 | 통과 | 통과 | 통과 | 통과 | 활성 시나리오 없음 / 기회·관찰 실패 |
| portfolio | 통과 | 통과 | 통과 | 통과 | 통과 | 노출 계측 없음·호가북 미확인 / 조회 실패 |
| research | 통과 | 통과 | 통과 | 통과 | 통과 | 데이터셋·초안 큐 없음 / replay·trial 조회 실패 |
| learning | 통과 | 통과 | 통과 | 통과 | 통과 | 보유 전략 0종 / 원장·정책 조회 실패 |

`final-{route}-{width}.png`가 위 matrix의 원본 화면이다. `final-*-detail*.png` 등 하단 캡처도 같은 증거 디렉터리에 보관했다. 빈 상태는 해당 목록·입력만 비운 격리 응답이며 주변 카드는 캡처 응답을 유지한다. 전체 서버가 빈 DB라는 의미가 아니다. 상태 fixture 화면에는 **SAMPLE** 표시를 넣었다. 정상·빈 상태·오류에서 페이지 전체의 남는 바닥 공간을 가짜 수치나 카드로 채우지 않았고, 긴 근거 문장은 최대 72ch 판독 폭을 유지했다.

대표 화면 직접 이미지 검수 및 lead 독립 검수용 링크:

| 화면 | 대표 렌더 | 빈 상태 | API 오류 |
|---|---|---|---|
| 운영 | [1440](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/final-ops-1440.png) | [375](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-empty-ops-375.png) | [1440](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-error-ops-1440.png) |
| 기회 | [1440](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/final-opportunity-1440.png) · [320](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/final-opportunity-320.png) | [375](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-empty-opportunity-375.png) | [1440](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-error-opportunity-1440.png) |
| 포트폴리오 | [1920](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/final-portfolio-1920.png) | [375](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-empty-portfolio-375.png) | [1440](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-error-portfolio-1440.png) |
| 연구 | [720](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/final-research-720.png) | [375](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-empty-research-375.png) | [1440](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-error-research-1440.png) |
| 학습·관제 | [1440](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/final-learning-1440.png) | [375](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-empty-learning-375.png) | [1440](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-error-learning-1440.png) |

최종 실측은 깔때기 740→463px, 운영 성과 y=2085→826px, wide 콘텐츠 1406→1718px, TV 스크립트 오류 480→58px로 유지됐다. 1440 기회 전체 콘텐츠 높이는 RSI·파생 이동까지 반영해 5962→5321px다. 기본 matrix 최종 이미지 이후 화면에 영향을 주지 않는 미사용 spacing token만 제거했으며, 포커스 CSS는 아래 최종 상태 실행에서 재확인했다.

실행 결과:

- `node C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/qa.cjs final`: 위 25조합 + TV 실측, pageerror 0, runtime GET 0. `final-matrix.json`과 PNG 저장.
- `node C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/states.cjs`: **60/60 통과, pageErrors 0**. 기존 55개 검사를 유지하고 5경로 빈 상태 문구의 명시적 assertion을 추가했다. 1440/1200/720/375/320 reflow, 1200 감사 열 384px, 375/320 버튼·select·input 최소 44×44px, 긴 문자열 표의 국소 스크롤, 긴 관측 축 자동 높이, 깔때기 전기간 열 도달, 부분 결측 사유, TV 없음/로딩/15초 timeout/재시도 오류/장착 fixture, API 오류 5경로, 빈 상태 CTA, Escape·숫자 4 이동, textarea 포커스를 검사했다. 결과는 `states-results.json`이다.
- 상태 확대 증거: [부분 결측 320](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-portfolio-partial-320.png), [긴 표 1200](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-ops-long-1200.png), [긴 관측 축 375](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-axis-long-375.png), [TV timeout](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-tv-timeout.png), [포커스](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/state-focus-research-1440.png).
- `node tests/desk_chart_harness.mjs`: **56/56 통과**. `node --check`는 기존 Desk JS 6개 모두 exit 0.
- `.venv/Scripts/python.exe -m pytest tests/test_desk_route_contract.py tests/test_crypto_desk.py tests/test_desk_direction_axes.py tests/test_desk_time_axis.py tests/test_desk_active_plans.py -o addopts='' -q --basetemp=C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/pytest-final`: **194 passed, 3 failed, 28.07s**. 전체 통과가 아니다. [전체 출력](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/pytest-final.txt).
- 실패 3건은 `test_funnel_counts_all_nine_ssot_axes_in_both_windows`, `test_funnel_accounts_post_intent_leg_states_instead_of_reporting_zeroes`, `test_funnel_separates_entry_add_full_close_and_partial_open`의 Python 깔때기 집계 assertion이다. UI 후속에서 이 함수들은 수정하지 않았다. 테스트 helper(`tests/test_crypto_desk.py:2150~2153`)는 당일 00:30 KST 데이터를 만들고 `funnel_summary()`는 `end=now`(`scripts/ops/desk_data.py:1551`)를 전달한다. 실행 출력 시각은 00:12 KST이므로 fixture가 미래인 점을 확인했다. 이것이 세 실패 원인이라는 판단은 코드 기반 추정이며 별도 고정시각 재실행은 하지 않았다. 통합 소유자가 확인할 항목으로 넘긴다.
- scoped layout detector: 기존 숫자 section marker advisory만 유지. 1~5 실제 nav 단축키이므로 기각; 새 밀도·layout 경고 없음. scoped `git diff --check` exit 0.

검증 한계: 캡처 응답에는 기존 실행 프로세스의 `DEFAULT_MAX_GROSS_R`·`EvidenceStatus` ImportError 사유와 빈 roster가 포함되어 있다. 이를 숨기거나 backend를 재기동하지 않았다. API 오류 fixture는 503 비JSON 응답으로 catch 경로를 검사한 것이며, 모든 종류의 서버 오류 계약을 검증한 것은 아니다. TV ready는 **생성자 장착 fixture**로 높이 480px만 확인했고 실제 외부 iframe 성공·서비스 내부 실패는 미확인이다. 외부 CDN 차트는 차단되어 실제 fallback canvas를 검수했다. 브라우저는 설치된 Chrome 한 종류이며 실기기·Firefox/WebKit·물리적 200% zoom은 미실시다. 대표님 기존 GPT 샘플의 작은 글꼴이나 새 비용 수치를 만들지 않았다. 새 metric/cost widget backend 연결과 실제 replay는 이 UI 결과에 포함되지 않으며, **S12 partial 유지**다. commit·staging·계획 파일 수정 없음.

### 2026-09-10 테스트 시계 flake 재현·수정 (대표님 추가 지시)

앞선 **194 passed / 3 failed**는 이 후속의 **197 passed**로 갱신한다. `tests/test_crypto_desk.py`만 재개하여 수정했고 backend·UI asset·다른 테스트 파일은 건드리지 않았다. 사용 workflow는 `root-cause-trace`와 `safe-probe`이며, 생성·조회한 SQLite 원장은 모두 명시적 임시 경로다.

**근본 원인 실증:** 비추적 [clock-proof.py](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/clock-proof.py)가 pytest 각 호출 동안 테스트 모듈·`desk_data`·`dashboard.crypto_reader`의 시각을 **2026-09-10 KST 00:00:01**로 강제했다. 수정 전 기존 3개 테스트가 **3 failed / 107 deselected, 1.11s**로 그대로 실패했다. 로그에 실제 임시 DB 행과 소비자 시각을 출력했다. SQL은 해당 임시 DB의 `mode=ro` 연결로 읽었다.

| 수정 전 실측 | KST 시각 | 집계 시각과의 관계 |
|---|---|---|
| producer `now` | 09-10 00:00:01 | 오늘 창 종료 |
| scan first/last | 09-10 00:01 / 00:02 | 미래 |
| watch bucket | 09-10 00:03 / 00:04 | 미래 |
| risk evaluated | 09-10 00:05 / 00:06 | 미래 |
| ENTRY fill·scenario | 09-10 00:30 | 미래 |

실제 전달 경로는 `_seed_v3_stores`의 `day_start + offset` → 임시 SQLite → `funnel_summary(end=now)` → `daily_self_review.decision_funnel_window`의 시간 창 조회다. 수정 전 opinion 수가 0, approved/working/filled가 (0,0,0), ENTRY/ADD가 (0,0)으로 떨어져 기존 assertion이 실패했다. 따라서 backend 누락이 아니라 **wall clock에 따라 fixture가 미래 행을 생성하는 테스트 결함**임을 재현으로 확정했다. 00:30 이후 호스트 시각을 기다리지 않았다.

**최소 수정:** [helper](C:/Users/ddolm/orca/crypto/tests/test_crypto_desk.py:2150)의 로컬 `FixtureDateTime`을 **2026-09-03 KST 12:00**로 고정하고 seed와 두 소비자(`desk_data`, `dashboard.crypto_reader`)에 같은 시계를 적용했다. pytest `monkeypatch`가 각 테스트 종료 시 원복한다. 기존 행의 00:01~00:30 순서·과거 날짜 간격·집계 assertion·생산자 구현은 그대로다. [캐시 테스트](C:/Users/ddolm/orca/crypto/tests/test_crypto_desk.py:2645)의 명시적 `now`도 같은 시계를 사용한다. 검색 범위 `tests/test_crypto_desk.py` 내 `day_start + timedelta(minutes=...)`는 이 helper 9곳이며 모두 같은 고정일을 사용한다. helper 호출 테스트는 14개다.

검증 명령과 결과(증거 디렉터리는 위와 동일):

- 수정 전·후 동일 명령: `.venv/Scripts/python.exe <evidence>/clock-proof.py tests/test_crypto_desk.py -k 'funnel_counts_all_nine_ssot_axes_in_both_windows or funnel_accounts_post_intent_leg_states_instead_of_reporting_zeroes or funnel_separates_entry_add_full_close_and_partial_open' -o addopts='' -q -s --basetemp=<evidence>/midnight-{before|after}`. [수정 전 3 실패](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/midnight-before.txt) → [수정 후 3 통과, 1.50s](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/midnight-after.txt). 후자도 외부 강제 시각은 KST 00:00:01이고, helper·소비자만 고정 KST 정오를 사용한 사실이 출력된다.
- 같은 강제 자정 runner에서 `-k 'open_position_row_carries or short_position_distances or absent_protection or costs_axis_surfaces or cost_share_is_undefined or risk_census_carries or unlabeled_deny or (funnel_ and not costs_funnel_and_roster)'`: [**14 passed, 96 deselected, 1.53s**](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/midnight-related.txt). R·보호거리·비용·risk·깔때기·watch override·캐시·결측·mutation 계약을 포함한다.
- `.venv/Scripts/python.exe -m pytest tests/test_desk_route_contract.py tests/test_crypto_desk.py tests/test_desk_direction_axes.py tests/test_desk_time_axis.py tests/test_desk_active_plans.py -o addopts='' -q --basetemp=C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/pytest-clock-final`: [**197 passed in 25.18s**](C:/Users/ddolm/AppData/Local/Temp/desk-density-20260909/pytest-clock-final.txt).
- `git diff --check -- tests/test_crypto_desk.py`: exit 0. 기존 UI 변경과 병행 작업을 보존했다. 테스트 추가로 수를 늘리거나 assertion을 약화하지 않았다.

이 시계 수정으로 실제 replay나 backend 통합을 완료한 것은 아니다. 앞선 실제 화면 QA 60/60·차트 56/56 및 그 검증 한계는 유지하며 S12 partial은 그대로다. UI·테스트·보고서는 이 결과를 기록한 뒤 다시 동결한다. commit·staging 없음.

독립 정적 검수 `aibrain_test_auditor` Herschel: 신규 finding 없음(PROVISIONAL). monkeypatch 원복, 임시 경로별 funnel 캐시, 하위 집계의 명시적 start/end 전달, 실시간 monotonic TTL 유지, 기존 의미 assertion 보존을 대조했다. 별도 테스트 실행은 하지 않았으며 수정 파일 없음.

### 후속 Desk 반영 검증 (2026-09-10 01:26 KST)

UI 커밋 `e40a3bee`와 통합 `44e7c817`은 feature branch에 push했다. 기존 Desk backend를 소유 확인된
`--teardown`/`--ensure`로 갱신한 뒤 실제 GET5개(`/api/status`, `/api/trade`, `/api/overview`,
`/api/funnel`, `/api/portfolio`)에서 HTTP200, 기존 `DEFAULT_MAX_GROSS_R`/`EvidenceStatus` 오류0을
확인했다. paper runtime PID47544는 Desk 갱신 전후 동일하다.

실제 응답으로 기회1440·운영1440·포트폴리오320을 렌더해 직접 검수했다. pageerror0, 각 화면의
scrollWidth=clientWidth로 page 가로 overflow0이다. 기회·운영은 갱신된 원장 내용이 표시되고,
320 포트폴리오는 세로 배치와 미생산 사유를 유지한다. 외부 chart CDN/non-GET은 차단했으므로
외부 차트 장착 성공을 뜻하지 않는다. 기존25조합 fixture QA와 이 실제 backend QA를 구분한다.
증거 = `%TEMP%/crypto-s12-boot-final-20260910/{desk-http-results.json,desk-live-browser.json,
desk-live-opportunity-1440.png,desk-live-ops-1440.png,desk-live-portfolio-320.png}`.
