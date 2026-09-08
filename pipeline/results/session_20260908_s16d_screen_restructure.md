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
