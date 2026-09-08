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

`/api/status.universe`는 `auto_trade.infra.config.CORE_SYMBOLS`에서 투영한다. UI의 고정 심볼 배열과
DOGE 포함 6종 배열은 제거했다. 주문·서명 경로, POST 허용목록, 봇/runtime, 데이터 원장은 변경하지 않았다.

## 1. 모듈 분할 지도

| 파일 | 크기 | 줄 | 소유 범위 | 의존 |
|---|---:|---:|---|---|
| `scripts/ops/desk/shell.html` | 101,821 B | 1,456 | 다크 토큰, 공통 포맷터, 결측·KST/ET, 셸, 5화면 DOM, hash/키보드/ESC, 상태·제어, 15초 폴링 | 서버 `/api/status`; 6 JS 모듈 로드 |
| `scripts/ops/desk/charts.js` | 36,657 B | 676 | lightweight-charts 5.2.1 SRI 로더, TradingView 귀속, 캔버스 폴백, 관찰·성과 차트 | `shell.html` 공통 포맷터 |
| `scripts/ops/desk/ops.js` | 20,602 B | 247 | 자산·시드%, KILL/봇, 포지션·보호선, 리스크/관리 원장, 성과·비용·최근 7 KST일 | `shell.html`, `charts.js` |
| `scripts/ops/desk/opportunity.js` | 94,602 B | 1,169 | 9축 깔때기, 활성 시나리오, gate, 심볼 도면/14축/레벨/호가, 시장·뉴스·일정·AI·인물·고래 근거 | `shell.html`, `charts.js` |
| `scripts/ops/desk/portfolio.js` | 5,567 B | 58 | 방향 노출 예산, 활성 예약, 코어 호가 압력, WS/REST 원천 건강도 | `shell.html` |
| `scripts/ops/desk/research.js` | 33,771 B | 409 | Replay Lab, 전략/번들, 실행·결과, 홀드아웃, 정량 성적, 다이얼 변주·비교 | `shell.html` |
| `scripts/ops/desk/learning.js` | 25,718 B | 308 | 전략 귀속, 졸업 승인, excursion, 오늘 성적/진입·놓친 것·반복 패턴, 규칙 진단, LLM 복기, 로그 | `shell.html` |

의존 그래프는 `shell → 모든 화면`, `charts → ops/opportunity` 두 축이다. 화면 모듈끼리 함수를 호출하지
않는다. 연구의 `genBundle`, 학습의 `loadLogs`·졸업 함수도 각 소유 파일로 분리했다.

## 2. 카드 귀속표

아래 행은 동적 반복 카드까지 포함하는 카드 family다. 기존 88~94개 실렌더 인스턴스는 family의 행 수에
따라 늘어나며, route/card 계약 검사는 고정 host와 동적 family marker를 함께 검사한다.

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
- `_DESK_ASSETS`의 정확한 6개 경로만 `GET /desk/<name>.js`로 제공한다. 경로 탐색과 임의 파일 서빙은 404다.
- HTML·JS·JSON 모두 기존 `_security_headers()`를 거쳐 `X-Frame-Options: DENY`,
  `Content-Security-Policy: frame-ancestors 'none'`, `X-Crypto-Desk-Server: 1`을 유지한다.
- POST `/api/ctl`의 `_ALLOWED_CTL`과 `/api/kill`·졸업·replay POST 경로는 변경하지 않았다.
- lightweight-charts URL·5.2.1 pin·SHA-384 SRI·anonymous CORS·캔버스 폴백을 `charts.js`에 그대로 이동했다.

## 4. 추가·갱신 테스트

- 신설 `tests/test_desk_route_contract.py`
  - 7파일 정확성, 5화면 route/loader, 셸·정적 모듈 보안 헤더, 정적 allowlist/path traversal 거부.
  - 5화면별 API→widget key 계약과 화면별 producer-key 삭제 mutation 검출.
  - `CORE_SYMBOLS → /api/status.universe → UI` 전달과 UI 심볼 배열 부재.
  - 375px DOM의 각 화면 첫 결정 host, native table 가로 접근, 44px touch target.
  - hash, 키보드 1~5, ESC, hidden 정지 15초 폴링, 카드 family, 금지 문자열.
- 갱신 `tests/test_crypto_desk.py`, `test_desk_time_axis.py`, `test_desk_active_plans.py`,
  `test_desk_direction_axes.py`, `desk_chart_harness.mjs`
  - 단일 HTML 직접 읽기를 7파일 source bundle로 전환.
  - 새 카드 소유·route 이름·동적 universe·화면 간 중복 제거 계약 반영.
  - 차트 하니스가 공통 셸+6 JS를 실제 서버 순서로 실행하도록 전환.

## 5. 검증

Windows 공용 pytest temp root는 기준선 첫 시도에서 접근 거부가 났다. 저장소 내부 전용 `TMP`/`TEMP`를
지정한 뒤 대표님 지정 pytest 명령을 그대로 실행했다.

```text
........................................................................ [ 35%]
........................................................................ [ 70%]
...........................................................              [100%]
203 passed in 21.55s
```

추가 정적 검증:

```text
py_compile=OK node_check=6/6 diff_check=OK
```

## 6. 경계·미해결

- 실행 중인 :9103은 이전 Python 프로세스이므로 새 `GET /desk/*.js` handler를 반영하려면 lead가 별도로
  재기동해야 한다. 이 세션은 지시대로 `ctl`, `--ensure`, `--teardown`, 봇/runtime을 호출하지 않았다.
- 375px 실브라우저 시각 검증은 lead 소관이며, 이 세션은 DOM·CSS·Node 하니스까지만 검증했다.
- S15의 margin/correlation/portfolio heat/partial-fill 및 S02 데이터 적격성은 producer가 생기는 후속
  슬라이스 소유다. S16-d는 값을 만들거나 가짜 빈 카드를 추가하지 않았다.
- S03 dirty worktree와 `00_auto_trade/**`, `tests/auto_trade/**`, `data/**`, `config/**`, `.env`는 무접촉이다.
- commit하지 않았다.

## 7. 사용 workflow

- `impeccable`: 5화면의 결정 우선순위, 같은 객체의 모바일 상세 접근, 장식보다 원장 판독을 우선하는
  정보구조 기준으로 적용했다.
- `executing-plans`: 설계 SSOT의 S16-d 행과 검증 명령을 체크포인트로 실행했다.
