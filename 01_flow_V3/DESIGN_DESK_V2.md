---
type: design
status: active
updated: 2026-09-10
tags: [crypto, v2-rebuild, desk, s16]
---

# Desk v2 (S16) — 정보구조와 구현 계약

> 권위: [DESIGN_V2_REBUILD.md](DESIGN_V2_REBUILD.md) §9(5화면)·§11 S16 행·§15(판정 반영)·§15.4(R4 리스크 수학).
> 배포·구현 이력은 **§13~22**, **다음 GOAL의 화면 목표는 §23**이다. §23은 계획이며 아직 배포되지 않았다.
> §10~12의 재요청·복원 경위를 현재 실행 화면의 증거와 혼동하지 않는다.
> 현 코드 주장은 전부 `file:line` 로 근거를 단다. 근거 없는 값은 `미확인` 으로 남긴다.
> 경로 약칭: `D/` = `scripts/ops/`, `P/` = `00_auto_trade/src/auto_trade/`, `T/` = `tests/`.

## 0. 현 자산 실측 (설계 입력)

| 항목 | 실측 | 근거 |
|---|---|---|
| UI 단일 파일 | 4,625행, `class="card` 88개(문서 §3 의 "94카드"와 6 차이 — 동적 생성 카드 포함 여부 `미확인`) | `D/desk_ui.html` |
| 화면 | hub + 5스크린(브리핑·관찰·자동매매·백테스트·자가발전) | `desk_ui.html:919,963,980,996,1046,1072` |
| 다크 전용 토큰 | `:root` 램프 3단 + 신호색 | `desk_ui.html:16-38` |
| 차트 스택 | lightweight-charts 5.2.1 핀 + SRI + 캔버스 폴백 + 증분 update | `desk_ui.html:2775,2776,3000` |
| 터치 타깃 | ≤36rem 에서 `min-height:2.75rem`(44px) | `desk_ui.html:285-287` |
| 라우팅 | 해시 라우터 `go()` + `LOADERS` + 페이지 폴링 회수 | `desk_ui.html:1335-1365,1571-1575` |
| 조회 route | GET 22 · POST 9 | `D/crypto_desk.py:1395~1808` |
| 상시 스레드 | 5개(notifier·direction·llm·hyperliquid·briefing) | `D/crypto_desk.py:1846-1861` |
| 심볼 | 서버 5(`BTC ETH SOL XRP BNB`), HTML 6(DOGE 잔존) | `P/infra/config.py:14-22` · `D/desk_data.py:78` vs `desk_ui.html:1101` |

## 1. 주 과업과 화면 5개

주 과업 = **① 지금 자산·보호가 어떤 상태인가 ② 왜 거래가 없거나 나쁜가 ③ 다음 검증·승격은 무엇인가.**
티어: **D=결정 임계**(이 값으로 사람이 개입한다) · **G=진단**(왜 그런지 파고든다) · **C=맥락**(배경, 접힘 허용).
상태: `가동`(생산자·소비자 모두 존재) · `배선`(생산자 있음·데스크 소비 0) · `미생산`(생산자 자체 없음 → **0 을 지어내지 않고 `미생산(S15)` 로 렌더**).

### 1-1. 운영

| 항상 먼저 | 티어 | 데이터 계약 | 상태 |
|---|---|---|---|
| 평가자산·시드 대비 %·오늘 실현손익(KST) | D | `GET /api/trade`(`crypto_desk.py:1585`) → `crypto_reader.v3_account:6050` `performance` | 가동 |
| kill 상태(사유·발동시각, 수동/자동 분리) | D | `GET /api/status`(`:1554`) `kill_active/kill_reason/kill_tripped_at` | 가동 |
| 재무 kill — 운용가치 UCB Δ·e-process E_T 누적 | D | 신설 `GET /api/risk_policy` (R4 §재무 kill) | **미생산(S17)** — `e_process`/`ucb` grep 0건. 현행은 고정 일손실(`P/risk/engine.py:193`·`P/risk/management.py:241`·`P/infra/kill.py:510`) |
| 자동매매 토글·봇 생존·하트비트 | D | `/api/status` `autotrade_enabled·bot_alive` · POST `/api/autotrade`(`:1722`)·`/api/ctl`(`:1714`)·`/api/kill`(`:1725`) | 가동 |
| 열린 포지션(방향·진행 R·SL/TP 거리·레버리지·마크 출처) | D | `/api/trade` `open_positions`(`:1600-1660`) | 가동 |
| 관측 지연(마지막 스캔·프레임 신선도) | D | `/api/trade` `liveness`·`stream_plane`(`desk_data.py:6560`) | 가동 |
| 청산까지 거리 / 증거금 최적점 c_M | D | 신설 `GET /api/risk_policy` | **미생산(S15)** — 현재는 보수 경계식만(`P/risk/liquidation.py:24`, R4) |
| **상세** | | | |
| 포지션별 비용·진입 근거·마지막 관리 결정 | G | `/api/trade` `open_positions[].plan_brief` · `desk_data.manage_decision_mix:6930` | 가동 |
| 성장 곡선·수중(underwater)·MTM 곡선 | G | `GET /api/perf_series`(`:1549`) → `desk_data.perf_series:4493` | 가동 |
| 90일 강건 성장 하한 G̲ · CVaR₀.₉₅ MDD | D | 신설 `GET /api/growth_policy` | **미생산(S15)** — 입력(일별 손익·곡선)은 `perf_series:4493` 에 있으나 추정기 없음. 현 화면값은 실현 MDD 단일값(`kpi.max_drawdown_pct`)이라 분포가 아니다 |
| 알림·로그 tail | C | `GET /api/logs`(`:1695`) → `desk_data.logs_tail:2016` | 가동 |

### 1-2. 기회

| 항상 먼저 | 티어 | 데이터 계약 | 상태 |
|---|---|---|---|
| 고유 시나리오 타임라인: 03 발화 → 04 물질화 → 05 대기(defer) → 06 승인 → 07 체결 | D | 신설 `GET /api/funnel`(§3). 축 생산자 = `scripts/analysis/daily_self_review.py:1231,1540`, 단계 카운트 = `desk_data.funnel_summary:1606` | 배선(생산자 2개·데스크 소비 0) |
| 살아 있는 시나리오·leg 상태 | D | `/api/trade` ← `desk_data.trade_extras:1236`·`_active_plans_from_store:2025` | 가동 |
| 막는 제약 상위 사유 + 임계까지 마진 | D | `desk_data._funnel_scan:1415`(`abstain_top`/`reject_top`)·`gate_reasons_kr:259` | 가동 |
| **상세** | | | |
| 심볼 도면(레벨·진입밴드·체결 마커) | G | `GET /api/observe`(`:1468`) → `desk_data.observe_payload:514`·`_fill_markers:2211` | 가동 |
| 방향 14축·AI 판독 | G | `GET /api/observe/ai`(`:1458`) → `desk_data.direction_panel:5077`·`direction_ai:5812` | 가동 |
| 재판정 이력(같은 `intent_id` 2회차 이후 06 판정) | G | 신설 `/api/funnel` `redecisions` | 배선 |
| 시장관·뉴스·GEX 가 그 결정에 영향을 줬으면 **그 결정 상세에** 표시(§9 규칙) | C | `desk_data.market_view_for_symbol:6310`·`markets_payload:1043`·`bot_news:3935` | 가동 |

### 1-3. 포트폴리오

| 항상 먼저 | 티어 | 데이터 계약 | 상태 |
|---|---|---|---|
| 방향 노출 예산(R)·현재 점유 | D | `/api/trade` `exposure` ← `desk_data.exposure_budget_payload:6449`·`exposure_from_claims:6414` | 가동 |
| 증거금 여유 | D | 신설 `GET /api/portfolio` | **미생산(S15)** — §9 가 지목한 현 맹점. `PositionRisk.initial_margin` 은 mark 기준이라 실배정과 다름(R4) |
| 5심볼 공동 배분 — 상관 ρ̂·공동 꼬리·1/(1+4ρ) 축소율 | D | 신설 `/api/portfolio` | **미생산(S15)** — 상관 생산자 0건 |
| 부분체결·취소 상태(승인 수량 대비 체결 잔량) | D | 신설 `/api/portfolio` | 배선(부분) — action 계수는 있으나(`desk_data._funnel_fills:1570`) 잔량 축은 미생산 |
| heat·클러스터 점유 | D | 신설 `/api/portfolio` | **미생산(S15)** — 현재는 거절 사유 라벨만 존재(`desk_data.py:214-218`) |
| **상세** | | | |
| 배분 이유·보류된 대안 후보 | G | `/api/trade` `market_view`(`desk_data.market_view_payload:6238`) | 가동 |
| 호가 압력·깊이 사다리 | G | `/api/trade` `order_books`(`order_book_board:6395`)·`/api/observe` `depth_ladder`(`depth_ladder_payload:6726`) | 가동 |
| 셀별 사이징 상태 4구분(미측정 / 불확실 / 음의 엣지 / 탐색 EVSI) | D | 신설 `GET /api/sizing_cells` | **미생산(S15)** — 현 `calibration.lookup` 이 미졸업을 n_eff=0 으로 지운다(R4: `learn/calibration.py:2086,2199`·`risk/edge_policy.py:53`). 그 전까지는 `졸업/미졸업` 2치만 표시(`desk_data.graduation_queue:5998`) |

### 1-4. 연구

| 항상 먼저 | 티어 | 데이터 계약 | 상태 |
|---|---|---|---|
| 실행 중 실험(진행률·대상 데이터셋) | D | `GET /api/replay/status`(`:1508`)·POST `/api/replay/run`(`:1801`) | 가동 |
| 데이터 적격성(coverage·결측 구간) | D | 신설 `GET /api/research` | **미생산(S02)** |
| 비교 기준(채점 축 `batch_version`)·유효 n | D | `/api/replay/entries`(`:1513`)·`/api/replay/compare`(`:1522`) → `desk_data.replay_entries:5674`·`replay_comparison:5691` | 가동 |
| **상세** | | | |
| trial 이력·holdout 사용·봉인 상태 | D | 신설 `GET /api/trials` ← `P/learn/trials.py:93,240,305`(봉인 이미 존재) | 배선(데스크 리더 0) |
| 홀드아웃 분할 성적(IS/OOS) | G | `desk_data._replay_scorecards:4309`(`holdout_*` `:4361-4367`) | 가동 |
| 다이얼 변주·번들 생성 | G | `/api/replay/dials`(`:1530`)·POST `/api/replay/variation`(`:1777`)·`/api/bundle_generate`(`:1735`) | 가동 |
| 비용 스트레스(수수료·슬리피지 가정별) | G | 신설 `/api/research` | **미생산(S05·S06)** |

### 1-5. 학습·관제

| 항상 먼저 | 티어 | 데이터 계약 | 상태 |
|---|---|---|---|
| 성과 귀속(전략·셀별 ΣR·유효 n·결측 n) | D | `GET /api/roster`(`:1537`) → `desk_data.strategy_roster:4420` + `exit_reviews.payload_json.cell_strategy_id`(S01 귀속 SSOT) | 가동 |
| 승격 상태(졸업 대기 큐·적용) | D | `GET /api/graduation`(`:1439`)·POST `/api/graduation_apply`(`:1767`) | 가동 |
| 작업 실패·다음 실행(상시 잡 상태) | D | 신설 `GET /api/jobs` ← control 오케스트레이터 실행 기록(§5-2) | **미생산(S16-c 이후)** |
| **상세** | | | |
| MFE/MAE·capture_ratio 분포(결측 보존) | G | `/api/trade` `excursion_census`(`desk_data.excursion_census_payload:6603`) | 가동 |
| LLM 복기·제안 | G | `/api/llm/reviews`(`:1418`)·`llm_review_panel:4185`·POST `/api/llm/refresh`(`:1731`) | 가동 |
| 규칙 기반 진단·다이얼 제안 | G | `GET /api/insights`(`:1543`) → `insights_payload:4059` | 가동 |
| 변경·검수·배포·복구 이력 | C | 신설 `/api/jobs` + `/api/logs`(`:1695`) | 부분(로그만 가동) |

### 1-6. 현 화면 → 신 화면 귀속 (카드 유실 금지)

| 현 화면 | 신 귀속 | 처분 |
|---|---|---|
| 브리핑(`pg-brief:963`) | 기회 C 접이식 + 학습·관제 C | 매크로·뉴스·인물·고래 카드는 **삭제하지 않는다**. 결정에 쓰인 근거는 그 결정 상세로 승격(§9) |
| 관찰(`pg-watch:980`) | 기회 상세(심볼 선택 시) | 차트·레벨·방향축 전량 이전 |
| 자동매매 ops(`pg-trade:996`) | 운영 + 포트폴리오로 분할 | `trade-market` 밴드(`:1010`)가 포트폴리오의 씨앗 |
| 자동매매 strat/perf | 학습·관제 / 운영 상세 | roster→학습, perf 곡선→운영 상세 |
| 백테스트(`pg-btest:1046`) | 연구 | 전량 이전 |
| 자가발전(`pg-grow:1072`) | 학습·관제 | 전량 이전 |

## 2. 시간 축 규칙 (§15.1)

1. **표시되는 모든 시각은 KST** 이며 라벨에 `KST` 를 붙인다. 현 시계는 이미 KST 단독(`desk_ui.html:1724`) — 이 계약을 전 화면 타임스탬프로 확장한다.
2. **미국 세션·지표 발표 위젯만** ET 시계를 병기하고 **DST 플래그**(`EST`/`EDT`)를 함께 낸다. 계산은 `America/New_York` 로 하고 "UTC−5 고정" 오프셋 산술을 쓰지 않는다. 대상 = 매크로 달력(`desk_ui.html:1809`)·미국 지수(`desk_data._us_indices:764`)·세션 거래량 비교.
3. **UTC 는 화면에 표시하지 않는다.** 저장·정렬의 내부 표현으로만 두고(원장 그대로), 디버그 접이식(`<details>` 1개, 기본 접힘) 안에서만 원문 ISO 를 노출한다.
4. **일 분모 = KST 달력일이며 무거래일도 포함**한다(S01). "N일 평균" 의 분모는 거래일 수가 아니라 달력일 수이고, 그 분모를 툴팁에 명시한다. KST 일 경계 소유자는 `P/risk/portfolio_reducer.py:341`·`desk_data.funnel_summary:1622-1627` — 데스크가 자기 경계를 새로 만들지 않는다.
5. 상대시각("3분 전")은 절대 KST 시각과 **병기**한다. 상대시각 단독은 멈춘 화면과 구분되지 않는다.

## 3. Funnel 위젯 스펙 (S01 축)

**`후보 수` 라벨 금지.** 현 위반 2곳 = `desk_ui.html:1256`("관측 → 후보 → 도면 → 06 → 체결")·`desk_ui.html:1290`(`row('후보', …)`). 리플레이 성적표의 `후보`(`desk_ui.html:1471-1472`)는 별개 축(데이터셋 내 조건 발생 수)이므로 **`조건 발생` 으로 개명해 분리**한다 — 한 단어로 두 축을 부르지 않는다.

| 축(라벨) | 정의 | 단위 | 생산자 |
|---|---|---|---|
| 03 의견 발화 | `scan_dispositions.opinion_fired` | 행 | `daily_self_review.py:1231` `opinion_firings` |
| 04 시나리오 물질화 | scan `candidate`(물질화 성공) | 행 | 동 `materializations` |
| 고유 시나리오 | `first_scenario_id` distinct | 시나리오 | 동 `unique_scenarios` |
| 05 대기/무효 | leg state 분포 | leg | `desk_data._funnel_scenarios:1481` `by_state` |
| 06 평가 | `risk_decisions` 행 | 행 | 동 `risk_evaluations` |
| 고유 인텐트 | `intent_id` distinct | 인텐트 | 동 `unique_intents` |
| 재판정 | 동일 `intent_id` 2회차 이후 평가 | 행 | 동 `redecisions` |
| 07 체결 | **ENTRY / ADD 분리** | 체결 | `desk_data._funnel_fills:1570` |
| 종결 | **완전 종결 / 부분청산 후 열림 분리** | 포지션 | `P/replay/driver.py:315,937`·`P/replay/report.py:551,1040` |

규칙 3:
- **단 사이 비율을 통과율이라 부르지 않는다** — 분모 단위가 셀·행·시나리오로 다르다(`desk_data.py:1651-1654` 의 `unit_note` 를 위젯 문구로 승격).
- 각 축은 **오늘(KST) / 전기간** 2열을 유지한다(현 `funnel_summary` 계약 유지).
- **이원화 해소**: 같은 깔때기를 `daily_self_review.decision_funnel`(축 정의 보유)과 `desk_data.funnel_summary`(단계 카운트 보유)가 따로 계산한다. S16 은 **축 정의를 `daily_self_review` 하나로 두고** `funnel_summary` 가 그것을 호출·확장하게 통합한 뒤, 데스크는 통합 결과 하나만 읽는다(세 번째 계산기 신설 금지).

## 4. 결측 표시 규칙

1. 값 없음 = **`— / 계측 없음`** + **유효 n·결측 n 병기**(예: `MAE — / 계측 없음 · 유효 5 / 결측 33`). MAE 결측은 S01 이 보존 대상으로 확정했다.
2. **`or 0` 로 값을 지어내지 않는다.** 근거 = S01 독립 검수 S2 accepted — `desk_data.py:4369` 의 `add_fills or 0` 이 `batch_version ≤ 7` 행에서 "추가 체결 0" 을 만들어냈다. 현행 교정형이 계약이다: `"adds": (row.get("add_fills") if "add_fills" in row else None)` + `"entries_include_adds"` 플래그(`desk_data.py:4371-4373`). **모든 신규 위젯이 이 형태를 따른다.**
3. **음수·이상치를 clamp 하지 않는다.** `capture_ratio` 음수 24/34 는 정상 산술(작은 양의 MFE 분모)이므로 값 그대로 + 분포 맥락으로 낸다.
4. 결측은 **왜 없는지**를 문자열로 낸다(`reason`/`*_blank_reason`). 기존 관례 = `_unavailable(key)`(`crypto_desk.py:573`)·`desk_data._mv_reason_kr:6214`.
5. **접기·숨기기는 처리가 아니다**(§3-O⑤). 빈 패널은 ①다른 저장소에 내용이 있는가 ②만들 수 있는가 ③정말 불가한가 순으로 판정하고, ③일 때만 사유를 표시한다.
6. `미생산(S15)`·`미생산(S17)` 은 결측과 **다른 라벨**을 쓴다 — "아직 만들지 않은 것"과 "만들었는데 값이 없는 것"이 구분돼야 다음 작업을 고를 수 있다.

## 5. 마이그레이션 계획

### 5-1. HTML 분할 (서버·차트 교체 없음)

| 유지 | 근거 |
|---|---|
| 다크 토큰 세트 | `desk_ui.html:16-38` — 라이트는 추가 구현·대비 검증 대상(§9), S16 범위 밖 |
| 차트 스택(핀 버전 + SRI + 캔버스 폴백 + 증분 update + primitive 밴드) | `:2775,2776,3000,3065` |
| 44px 터치 타깃·모바일 압축 표기 | `:285-287,1713-1723` |
| 해시 라우터·폴링 회수(`clearPageTimers`) | `:1335-1365` |
| 조회 API·POST 허용목록·안티프레이밍 헤더 | `crypto_desk.py:1714`(`_ALLOWED_CTL`) |

| 바뀌는 것 | 방법 |
|---|---|
| 단일 4,625행 파일 | 화면별 5 + 공용 2 모듈로 분할: `D/desk/shell.html`(토큰·셸·라우터·시계) · `ops.js` · `opportunity.js` · `portfolio.js` · `research.js` · `learning.js` · `lib.js`(esc·포맷·차트 래퍼·결측 렌더). 서버는 셸만 서빙하고 모듈은 정적 GET(`crypto_desk.py:1395` 핸들러 확장) |
| 5화면 라벨·순서 | 브리핑/관찰/자동매매/백테스트/자가발전 → 운영/기회/포트폴리오/연구/학습·관제. 구 해시(`#trade:perf` 등)는 리다이렉트 유지(`desk_ui.html:1336-1341` 선례) |
| 심볼 목록 | `desk_ui.html:1101` 의 `DOGEUSDT` 제거 — **하드코딩 배열 자체를 폐기**하고 `/api/status` 가 서버 유니버스(`P/infra/config.py:14-22`·`desk_data.py:78`)를 실어 보내 클라이언트는 그것만 쓴다 |
| `후보` 라벨 | §3 대로 축 분리 |

### 5-2. 상시 스레드 5 → control 잡

현행 5개는 데스크 프로세스 안에 산다(`crypto_desk.py:1846-1861`). 데스크를 껐다 켜면 관측 원장이 끊기므로 **소유권 이전이 서버 교체의 선행조건**(§9). 스키마 = `~/orca/control/ARCHITECTURE.md` §3.2 (B).

| 현 스레드 | 주기 | 정의 | 이전 |
|---|---|---|---|
| `direction-recorder` | 300s(`:1316`) | `:1319` | → job |
| `hyperliquid-cohort` | 15분 | `:319` | → job |
| `briefing-observations`(매크로) | 동적(`:412`) | `:388` | → job |
| `briefing-observations`(인물) | 300s(`:427`) | `:388` | → job(레인 분리) |
| `llm-scheduler` | 1800s(`:78`) | `:566` | → job |
| `desk-notifier` | 10s(`:66`) | `:1293` | **잡 불가**(cron 최소 1분) — 데스크 상주 유지 또는 봇 알림 계층(`P/infra/notify.py`)으로 이관. S16 은 상주 유지, 이관은 S17 판정 |

선행 조건: 잡의 `command` 는 **실측된 커맨드만** 등록한다(`jobs.json` 주석 계약). 따라서 S16-c 가 얇은 CLI `D/desk_jobs.py <lane> --once` 를 먼저 만들고 1회 실행을 실측한 뒤 아래를 append 한다.

```jsonc
// ~/orca/control/registry/jobs.json → jobs[] append (doctor 통과 후 발효)
{ "id":"crypto-direction-record", "project":"crypto",
  "label":"방향 14축 상시 기록(5분)",
  "command":[".venv-win/Scripts/python.exe","scripts/ops/desk_jobs.py","direction-record","--once"],
  "schedule":"*/5 * * * *", "timeout_sec":240,
  "concurrency":"exclusive-per-project", "approval":null,
  "on_failure":"record-and-continue" },
{ "id":"crypto-hyperliquid-cohort", "project":"crypto",
  "label":"Hyperliquid 검증 코호트 갱신(15분)",
  "command":[".venv-win/Scripts/python.exe","scripts/ops/desk_jobs.py","hyperliquid-cohort","--once"],
  "schedule":"*/15 * * * *", "timeout_sec":300,
  "concurrency":"exclusive-per-project", "approval":null,
  "on_failure":"record-and-continue" },
{ "id":"crypto-macro-releases", "project":"crypto",
  "label":"매크로 지표 발표 수집",
  "command":[".venv-win/Scripts/python.exe","scripts/ops/desk_jobs.py","macro-releases","--once"],
  "schedule":"*/10 * * * *", "timeout_sec":300,
  "concurrency":"exclusive-per-project", "approval":null,
  "on_failure":"record-and-continue" },
{ "id":"crypto-public-figures", "project":"crypto",
  "label":"공개 인물 발화 수집(5분)",
  "command":[".venv-win/Scripts/python.exe","scripts/ops/desk_jobs.py","public-figures","--once"],
  "schedule":"*/5 * * * *", "timeout_sec":240,
  "concurrency":"exclusive-per-project", "approval":null,
  "on_failure":"record-and-continue" },
{ "id":"crypto-llm-review", "project":"crypto",
  "label":"LLM 복기 사이클(30분)",
  "command":[".venv-win/Scripts/python.exe","scripts/ops/desk_jobs.py","llm-review","--once"],
  "schedule":"*/30 * * * *", "timeout_sec":900,
  "concurrency":"exclusive-per-project", "approval":null,
  "on_failure":"record-and-continue" }
```

- `requires_health`/`held_by_service` 는 **쓰지 않는다** — 이 레인들은 데스크가 꺼져 있어도 관측을 이어가는 것이 목적이다(`crypto-desk-keepalive` 가 `held_by_service:"dashboard"` 인 것과 대비).
- 발효 순서 = 레지스트리 append → `control doctor` → 통과 시 자동 반영(ARCHITECTURE §3.3). 잡 1회 성공 기록을 확인한 **뒤에** `serve()` 의 스레드를 제거한다(먼저 제거하면 관측이 끊긴다). 레인별 idempotency 는 `미확인` — 이전 전 실측 대상.
- 봇 keepalive(`staged_jobs.crypto-shadow-keepalive`)의 활성화는 §15.5 위임 범위이나 S16 대상이 아니다.

## 6. 테스트 계약

기존: `T/test_crypto_desk.py`(2,948행)·`T/test_desk_active_plans.py`·`T/test_desk_direction_axes.py`. 아래를 **추가**한다(기존 삭제 없음).

| # | 테스트 | 내용 | 파일 |
|---|---|---|---|
| 1 | **route 계약(뮤테이션)** | 위젯이 읽는 모든 키에 대해, 생산자에서 그 키를 지우면 화면이 값 대신 사유를 낸다 — "생산되지 않는 키를 읽는 위젯" 0 증명. 대상 = 신설 `/api/funnel`·`/api/portfolio`·`/api/trials` + 기존 `/api/trade` 서브섹션 | `T/test_desk_route_contract.py`(신설) |
| 2 | 결측 렌더 | `add_fills` 부재 행에서 `adds is None` + `entries_include_adds=True` 회귀 잠금(`desk_data.py:4371-4373`) · MAE 결측이 `— / 계측 없음` + 유효 n · 음수 capture 무clamp | `T/test_crypto_desk.py` |
| 3 | `미생산` vs `결측` | S15/S17 미생산 위젯이 `0` 대신 `미생산(S15)` 라벨을 낸다 | `T/test_desk_route_contract.py` |
| 4 | 금지 라벨 | 셸·모듈 소스에 `후보 수` 0건, 리플레이 축은 `조건 발생` | `T/test_crypto_desk.py` |
| 5 | KST/ET | 표시 타임스탬프 전부 KST 라벨 · 매크로 달력만 ET + DST 플래그 · UTC 문자열은 디버그 접이식 안에만 | `T/test_desk_time_axis.py`(신설) |
| 6 | KST 분모 | 무거래일 포함 달력일 분모 — 3일 창에 1일만 거래면 분모 3 | `T/test_desk_time_axis.py` |
| 7 | 심볼 유니버스 | 클라이언트 하드코딩 심볼 배열 0건 · `/api/status` 유니버스 = `P/infra/config.CORE_SYMBOLS` · `DOGE` 0건 | `T/test_crypto_desk.py` |
| 8 | 모바일 375px | 5화면 가로 스크롤 0 · 터치 타깃 ≥44px · 상세 접근 경로 보존 | `T/desk_chart_harness.mjs` 확장 |
| 9 | 키보드 | 1~5 단축키·ESC 인덱스·`:focus-visible` 도달 · 모듈 분할 후 라우터 계약 유지(`test_desk_hash_routes…` 확장) | `T/test_crypto_desk.py` |
| 10 | 잡 이전 | `serve()` 잔존 스레드 수 · 이전 레인 CLI `--once` 가 스레드와 같은 원장·스키마로 쓴다 | `T/test_crypto_desk.py` |

## 7. 구현 슬라이스 (S16 하위 5)

| # | 이름 | 파일 | 테스트 | 규모 |
|---|---|---|---|---|
| **S16-a** | 깔때기 축 통합 + 신설 `/api/funnel` — `daily_self_review.decision_funnel` 축 정의를 SSOT 로, `funnel_summary` 가 호출·확장, 데스크는 결과 하나만 소비. `후보` 라벨 제거, ENTRY/ADD·부분청산 분리 | `scripts/analysis/daily_self_review.py`(읽기 재사용) · `D/desk_data.py:1415-1657` · `D/crypto_desk.py:692,1585` · `D/desk_ui.html:1251-1300` | §6-1·§6-4 + 기존 회귀 | **M** |
| **S16-b** | 시간 축 + 결측 규칙 전면 적용 — KST 라벨 통일, 매크로 달력 ET+DST, UTC 디버그 접이식, `or 0` 잔존 전수 제거, `미생산` 라벨 도입 | `D/desk_ui.html`(시각 포맷터·`renderMacroCalendar:1809`) · `D/desk_data.py`(`_kst_iso:6768` 재사용) | §6-2·§6-3·§6-5·§6-6 | **M** |
| **S16-c** | 상시 레인 소유권 이전 — `D/desk_jobs.py` CLI(5레인 `--once`) 신설 → 1회 실행 실측 → `jobs.json` append → doctor 통과 → `serve()` 스레드 제거(notifier 제외) | `D/desk_jobs.py`(신설) · `D/crypto_desk.py:319,388,566,1319,1846-1861` · `~/orca/control/registry/jobs.json` | §6-10 + control doctor | **M** |
| **S16-d** | 화면 재편·모듈 분할 — 신 5화면 정보구조, 카드 귀속(§1-6), HTML 7분할, 심볼 하드코딩 폐기, 라우터·폴링 계약 보존 | `D/desk_ui.html` → `D/desk/*` · `D/crypto_desk.py:1395` | §6-4·§6-7·§6-8·§6-9 | **L** |
| **S16-e** | R4 위젯 자리 확보 — `/api/growth_policy`·`/api/portfolio`·`/api/sizing_cells`·`/api/risk_policy`·`/api/trials` 라우트 골격 + `미생산` 렌더. **값 계산은 하지 않는다**(S15·S17 이 생산자를 만들면 소비만 연결) | `D/crypto_desk.py` · `D/desk_data.py` · `D/desk/*` | §6-1·§6-3 | **S** |

착수 순서 = a → b → c → d → e. a·b 는 현 화면 위에서 끝나 즉시 효과가 나고, c 가 서버 교체의 선행조건을 풀고, d 가 정보구조를 갈아엎고, e 가 S15/S17 소비자를 미리 못박는다. 선행 = S01(완료) · S02·S03(미완 — 연구 화면의 데이터 적격성과 경제기하 좌표 표시는 그 뒤).

## 8. 미해결 · 설계가 정하지 못한 것

| # | 항목 | 상태 |
|---|---|---|
| 1 | notifier(10초) 최종 소유자 — 데스크 상주 vs 봇 알림 계층 | S17 판정 |
| 2 | 이전 레인들의 idempotency(잡 중복 실행 시 원장 중복 여부) | `미확인` — S16-c 착수 시 레인별 실측 |
| 3 | 라이트 테마 | §9 가 "추가 구현·대비 검증 대상" 으로 유보 — S16 범위 밖 |
| 4 | 카드 88 vs 문서 94 | 정적 grep 88(`class="card`), 동적 생성분 미포함 가능 — 재편 시 실측 확정 |

## 9. 09-10 사용자 지시 — 거래 근거 중심 전면 개편

기존 S16-d의 밀도 보완 위에, 실제 거래를 이해하는 과업으로 화면 구조를 바꾼다. GPT Web은
이미지 생성·아이디어 구체화·비평에 사용하고, 실제 구현·원장·테스트가 동작의 증거를 소유한다.
사용자는 약200GB 용량 확보를 진행할 예정이라고 알렸으며 조사·설계·구현은 즉시 진행한다.
원천 영상은 [DantaRang intake](../pipeline/material_intake/dantarang_shorts.md)에 축적한다.

### 사용 장면과 결정

- 장면: 야간 데스크톱에서 봇을 관찰하는 대표님이 특정 진입/청산을 보고 근거를 확인한다.
- 과업: 30초 안에 원래 가설·진입 확인 조건·무효화·스톱/목표의 출처와 마지막 결정을 읽는다.
- 정서: 차분하고 명료한 통제감. 화려한 금융 광고나 게임 HUD가 아니다.
- 증거: 같은 position identity의 당시 관측·결정·승인·집행·관리·청산 원장. 사후 복기는 별도다.

운영 상단 = 작은 상태 요약 → 보유/최근 거래 목록 + 선택 상세 → 성과/운영 진단. 중요한 내용을
긴 debug 문단에 묻지 않는다. 선택 상세는 결론 한 문장, 최초 계획, 당시 근거, 시간순 변화,
사후 복기의 순서다. 기록이 없으면 미기록, 조회가 실패하면 오류다. 현재 계획으로 과거 진입을
설명하거나 이후 가격으로 과거 근거를 만들어내지 않는다. 스톱·목표·무효화는 별개 좌표다.

### 화면·구현 계약

- 전5화면 공통 셸: 구분되는 차콜 표면·밝은 한국어 sans 본문·숫자 tabular·선택에 한정한 accent.
  180px 내비게이션, 52px 헤더, 본문13~14px 이상, 제목18~22px, 간격12~20px를 출발점으로 실제
  내용과 좁은 화면에 맞춘다. 기존 충돌하는 테마 CSS를 정리한다.
- 기존 ID·hash·폴링·원장 지표·제어 동작은 재사용한다. 데이터 산출이 없는 새 지표를 발명하지 않는다.
- `#trade-strip` 아래 `.decision-workspace`의 좌측 `.decision-list`에 `#trade-left`와
  `#trade-journal-list`, 우측 `#trade-evidence`를 둔다. 기존 성과와 `#trade-right` 진단은 하단이다.
- 모바일은 목록과 선택 상세를 순차 탐색하며 뒤로가기 시 선택·스크롤 맥락을 보존한다. 기존5화면
  탐색·44px 조작·키보드·reduced motion·부분 결측·긴 문자열·오류 복구를 검증한다.
- 영상 이론은 기존 전략/시나리오/관리의 공통 조건과 연결한다. 단일 영상명 전용 매매 경로를 만들지 않는다.

### 참조와 검증 범위

GPT Web에 목적·실제 판단 흐름·필드·예시 표시·시각 기준·모바일 상태를 담은 이미지 프롬프트를
전송했다(생성 결과 대조는 구현 검수에 기록). 사전 catalog 검색은
`designspells:real-time-dashboard-of-vercels-requests-over-the-bfcm-weekend`,
`uxsnaps:83a1059d-721f-44a3-93b6-7e127dc921b5`를 찾았으나 현재 live 열람은 각각403/도구 차단으로
`latest check unavailable`이다. 접근하지 못한 이미지를 봤다고 하지 않는다.
`SP-NAV-SHARED-TABS`는 선택 상태의 일관성만, `SP-LAYOUT-SHARED-VIEW`는 선택 객체 정체성 보존만
차용한다. 원본 glow·색·폰트·장식은 복제하지 않는다. 직접 확인한
[W3C Disclosure](https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/)의 Enter/Space·expanded 상태
계약을 적용한다. 기존 제품 원장과 이번 실제 GPT 시안·실브라우저 검수가 시각 판단의 주 증거다.

검증: 조회 계약과 PIT 경계 단위 테스트, 기존 Desk 회귀·차트 하니스, 5화면×320/375/720/1440/1920
렌더·선택/상세/뒤로가기·키보드·폴링 중 선택 유지·오류/빈/부분 상태. 샘플 데이터 시안과 실제
backend 렌더를 구분한다. 운영 파일에 테스트 데이터를 넣지 않는다.

### 실제 GPT Web 시안·비평 반영

[트레이딩 데스크 시안 생성 대화](https://chatgpt.com/c/6aa18d09-56d8-83ee-8055-ce82a84c0afe)에서
목적/실제 필드/사용 과업/예시 표시/과장 장식 배제를 상세히 지정해 이미지 생성 성공, 전체 화면을
직접 확인했다. `시안·예시 데이터` 표기가 있는 가상 화면이며 60:40 목록·근거 배치를 차용했다.
시안의 계좌 숫자·날짜·비허용 심볼·장식 차트는 실제 데이터로 사용하지 않는다.

추가 비평도 실제 응답을 확인했다: (1) 심볼보다 거래 ID·진입 시각·잔여 노출로 구분,
(2) 원래 논지/진입 트리거/승인 조건/이후 변화 분리, (3) 연속 HOLD만 압축하고 판단과 체결의
인과를 추정하지 않기. 이에 목록의 진입 시각·ID 말미와 상세의 전체ID 복사, 최초/현재 보호선 분리,
보존 원본·legacy 시각 미검증 표시, 연속 HOLD 펼침·개별 입력, 보호청산 인과 미확인 문구를 반영했다.
과거 시점 차트 재생은 현재 조회 계약에 OHLC 전체가 없어 시안처럼 만들어 넣지 않았다.

실제50거래/114이벤트로 검수한 뒤 최근 거래10건씩 더 보기·이전 기록 펼침·최근12이벤트 기본 표시로
조정했다. 체결 원장의 float 종결 규칙과 조회를 일치시키고, 심볼/방향 꼬리 대신 고유 ID 앞부분을
표시한다. 최종 배포 증거는 [09-10 통합 결과](../pipeline/results/session_20260910_decision_evidence_desk.md)다.


## 10. 09-10 재요청 — 과업별 다섯 화면과 고정 작업 영역

> 후속 사용자 검수에서 정보 밀도·공간·동선이 불충분하다고 판정됐다. 기능 검증 이력은 보존하되 시각/UX 완료 근거로 사용하지 않는다. 현행 재설계는 §11이 소유한다.

대표님이 제공한 긴 타임라인·누적 더보기·불균일한 성과 카드 스크린샷을 계기로 정보구조를 다시 구성한다.
상위 문제는 한 페이지에 서로 다른 과업을 쌓아 선택과 읽는 위치를 잃는 것이다. 기존 공통 원장과
생산자→조회→렌더 경로를 재사용하며, 화면은 아래 계약으로 교체한다. 기존 §9의 하단 성과 배치와
10건 더보기·최근12이벤트 절단은 폐기한다.

| 주 화면 | 하위 과업 | 실제 조회·표시 |
|---|---|---|
| 브리핑 | 시장 상황·주요 이벤트·보유 포지션·오늘 성과 | `/api/trade`, `/api/markets`, `/api/briefing`, `/api/overview`; 현금잔고와 평가자산을 혼동하지 않음, 계좌 실패는 포지션0이 아님 |
| 자동매매 | 성과·복기 / 거래내역 / 거절 사후 결과 | 4개 성과 차트 동일 높이, 최근 종결 분석; 10행 좌우 페이지+선택 상세; `/api/rejected`의 실제 risk root와 저장된 counterfactual 결과 |
| 관측 | 차트·심볼 / 거시·시장 흐름 / 진입 시나리오 / 수집 데이터 | 가격·수급 / 지지·저항 / 지표·방향 / LLM·판단 원본; 수집 데이터는 현재 심볼 응답 전체 필드 탐색 |
| 백테스트 | 기간·전략 실행 / 비교·변주 / 자연어 초안 | 실제 dataset 날짜 범위의 UTC 시작·종료일을 driver까지 전달; 선택 기간을 run/trial 정체성에 결속 |
| 자가발전 | 문제 진단 / 전략 통계 / 학습·배분 / 실행 상태 | 기존 insights·LLM복기·전략 통계·정책 근거; 로그 필터·읽는 맥락 유지 |

- 공통 셸 `scripts/ops/desk/shell.html`, 과업 조합 `workbench.js`, 기존 기능별 모듈을 소비한다.
  canonical hash는 `briefing`, `trading:performance|history|rejected`,
  `observe:symbol|context|scenarios|sources`, `backtest:run|compare|drafts`,
  `development:diagnosis|strategies|policy|health`. 구 해시는 해당 새 과업으로 정규화한다.
- 거래내역은 좌측 목록 / 우측 상세를 고정 높이 안에 둔다. 상세의 당시 결정·판단/체결·사후복기는
  독립 탭이며 원문·펼친 HOLD를 포함한 전체 내용을 박스 내부에서 스크롤한다. 선택을 바꾸면 이전
  거래의 접힘/스크롤을 지우고, 같은 거래 폴링은 읽던 위치와 초점을 보존한다.
- 페이지는 기존 목록에 붙이지 않고 교체한다. 첫 응답 `as_of`를 다음/이전 요청에 그대로 재사용한다.
  `has_next=null` 또는 incomplete는 마지막 페이지로 해석하지 않는다. 전체 수는 완전히 탐색했을 때만 표시한다.
- `trade_journal_page(page=0,page_size=10,as_of=None)`는 all-history 순서 커서를 RO 트랜잭션에서
  조회한다. position identity·PIT·실제 float 종결 규칙 유지, 2초/VM 예산, lookahead로 다음 페이지를 증명한다.
- 거절 결과는 `risk_decisions.row_digest`와 `counterfactual_outcomes_v1`의 root/source digest·시각을
  대조한다. 즉시 체결 비용/기간 추적·전체 거래/증분을 구분하고 수익 합계나 적중률을 새로 추정하지 않는다.
- 날짜 검증은 영구 trial/holdout 기록 이전이다. 기간을 바꿔도 dataset holdout 봉인은 바뀌지 않으며,
  전체 기간 생략과 명시적 전체 기간은 같은 실행이다. UI에서 입력한 날짜·전략·변주는 폴링에 유지한다.
- 심볼/TF 전환과 폴링은 요청 세대를 검증한다. 이전 심볼 응답·실패를 현재 화면으로 적용하지 않는다.
- 성과 차트의 내부 스크롤 원인 중 하나인 전역 table/td CSS가 Lightweight Charts 내부 table에
  적용되던 경로를 차단한다. 사용자 거래 표의 스크롤은 유지한다.

같은 GPT Web 대화에 새로운 5화면·10행 페이지·44:56 작업 영역·고정 상세·예시 표시·절제된 재질을
구체적으로 요청했다. 새 이미지 **SOLUSDT 자동매매 거래 복기 대시보드** 생성·직접 열람을 확인했다.
이미지의 레이아웃만 참고하고 가상 숫자·심볼은 데이터로 사용하지 않는다.

검증·실제 배포 근거: [과업형 Desk 재구성 세션](../pipeline/results/session_20260910_task_workbench.md).

## 11. 09-10 후속 재설계 — 밝은 HTS, 정보 밀도와 판단 흐름

상태: 조사·단계별 GPT Web 토론 진행. §9~10의 어두운 테마·큰 타이포·동일 고정 패널 높이를 대체한다.
대표님 요구는 작은 글자로 기존 박스를 축소하는 작업이 아니라 페이지→탭→데이터→표현→저장된 근거에 결속된 LLM 해석의 재설계다.

### 확인한 원인과 완료 기준

- 기존 body14/1.55, 표 td22px 수직 padding+1.6행간, timeline1.7~1.8행간, 패널340/380px 강제높이, 22px 제목/숫자, 176px rail, 3초 강제 boot 지연. 작고 비어 있는 데이터에도 같은 공간을 할당했다.
- 장면: 대표님이 밝은 데스크톱 화면에서 시장 변화→내 포지션 위험→어떤 근거로 대응할지 빠르게 판단한다. 1440×900에서 중요한 관련 데이터를 동시에 비교한다.
- 본문12~13px, 표 행28~32px, UI행간1.35~1.45, 해석문1.5 이내, 공간8~12px, 페이지 제목16~18px. 작은 정보는 내용 높이, 긴 목록/차트/선택 상세만 유한 공간. 가로 메인 탐색으로 작업폭 확보.
- 거래10행 교체·고정 as_of·내부 근거 스크롤·포커스/선택 유지 계약은 보존한다. 테스트 수/가로 overflow0만으로 UX 통과라고 하지 않는다.
- 빈0/1건·실제 긴 근거·부분 실패·오래된 해석·1440/1920/375/320px·200% 확대에서 정보가 차지하는 위치와 실제 접근 흐름을 확인한다.

### 초안: 페이지와 데이터의 역할 (GPT 비평 후 확정)

| 페이지 | 질문·탭 | 같은 문맥에 보여줄 내용 | 표현·다음 행동 |
|---|---|---|---|
| 브리핑 | 지금 무엇을 먼저 확인할까 | 시장 시세/방향, 가까운 일정, 보유 포지션 상태, 오늘 순손익, 저장된 시장 해석 | 작은 시세표/이벤트행/포지션행, 설명은 관련 사실 옆. 종목→관측, 포지션→당시 근거 |
| 자동매매 | 무슨 일이 있었고 왜 그랬나 · 성과/거래/거절 | 비용 차감 성과+비용 분해, 최근종결→선택거래 당시 판단/체결/사후복기, 거절root→모델결과 | 성과 비교 plot+행, 거래는 목록/상세. 사후 해석과 당시 기록 분리 |
| 관측 | 이 심볼의 방향 근거와 반증은 무엇인가 · 종합/시장/시나리오/원천 | 차트/구조 가격, 수급/방향 지표, 저장된 LLM 해석, source/시각 | 종합에 관련 차트·구조·해석 동시 배치. 원천은 상세 확인에서 접근 |
| 백테스트 | 어떤 가설을 어떤 기간으로 검증할까 · 실행/비교 | 기간/전략/데이터 설정, 실행 상태/이력, 비교 결과 | 설정 좌측+결과 우측. 초안은 연구에 해당하므로 자가발전으로 이동 검토 |
| 자가발전 | 무엇이 문제이고 어떤 검증이 필요한가 · 진단/전략/개선 | 저장된 복기·통계→가설→조건제안→검증, 정책은 관련 제안 상세 | 순서가 있는 진단/증거/개선 작업대. 일반 실행 로그는 공통 운영도구로 분리 검토 |

### 조사/차용 계약

agent-reach 경로를 읽고 제공된 Web 검색/열람으로 공식 원문을 대조했다.
- `LIVE-20260910-IBKR-LAYOUT`: https://www.interactivebrokers.com/campus/trading-lessons/ibkr-desktop-custom-layout/ — 심볼 선택에 따라 관련 pane이 함께 바뀌는 관계만 차용, 주문 UI/색/브랜드 복제 안 함.
- `LIVE-20260910-TV-WATCHLIST`: https://www.tradingview.com/support/solutions/43000745825-mastering-the-tradingview-watchlists/ — compact 목록→관련 상세, 원본 시각 자산 복제 안 함.
- `LIVE-20260910-KIWOOM`: https://download.kiwoom.com/hero4_help_new/i710-1.htm — 가로 도구/메인 작업영역/짧은 시세행의 역할, 중첩 창·주문 capability는 차용 안 함.
- `ui-ux-pro-max:styles-csv-28`는 데이터 밀도 계약 후보. `SP-NAV-SHARED-TABS`는 선택 문맥 보존. catalog latest 2026-08-25는 stale; live UXSnaps finance-dashboard는 열람 실패, 60fps GrowPal은 열람됐지만 거래 작업대 topology가 맞지 않아 미채택.
- W3C APG Tabs https://www.w3.org/WAI/ARIA/apg/patterns/tabs/ 키보드·선택·panel 연결 계약.

GPT Web native 에이전트 연결은 실패. 로그인된 브라우저의 실제 대화 https://chatgpt.com/c/6aa1b1f4-eacc-83ee-8acc-2a931e308e87 에서 전체 IA 비평을 요청했다. 답변과 페이지별/위젯별 후속 검토를 읽고 채택/기각을 여기에 기록한다. 요청 발송을 설계 검토 완료로 표기하지 않는다.


## 12. 09-10 사용자 정정 — 운영·기회 개편 전 화면 복원

현재 화면 기준은 `ed18c25b`(`a8687d18^`)의 기존 홈·브리핑·관찰·자동매매·백테스트·자가발전이다. §9~11과 S16-d 신형 화면은 현재 UI 기준에서 철회하며 이력으로 보존한다. 활성 파일은 `scripts/ops/desk/shell.html`, 옛 인라인 구현을 현 서버에서 그대로 제공한다. 이후 엔진/API/원장/리플레이/해석 기능은 보존하고, 현재 universe 및 S07 노출 표시 계약만 유지했다. UI 개선은 이 복원본에서 다시 시작한다. [복원·검증 증거](../pipeline/results/session_20260910_ui_only_restore.md).


## 13. 09-10 재개 — 5페이지 기능명세와 브리핑 읽기 순서

### 목적·범위
대표님은 복원된 다크 화면을 기준으로 5페이지의 세부 기능 전수 명세, 여백 축소·위젯 정렬, 접이식 사이드바, ATLAS 표기 제거, 전문 트레이더의 정보 확인 순서에 맞춘 브리핑 재구성을 요청했다. 스크린샷의 예시는 일반 문제(불균형한 2열, 고정폭 숫자 셀, 중복 시세, 정보 우선순위 부재)를 나타낸다. 기존 콘텐츠를 삭제하지 않고 같은 API/값을 새 위치에 배치한다. 이번 구현의 중심은 브리핑과 공통 shell/위젯이며 다른 4페이지의 도메인 조작은 유지한다.

- 장면: 자동매매를 운용하는 사용자가 기존 다크 데스크를 큰 모니터에서 열고 시장·보유 위험을 확인하며, 모바일에서도 동일 내용을 읽는다. 조명 환경은 미확인이므로 기존 테마를 유지한다.
- 과업: 첫 화면에서 AI 시장 요약의 유효 시점, 계좌·포지션 상태, 가까운 발표 일정을 찾고 필요한 근거로 이동한다.
- 정서: 눈에 띄는 장식보다 읽기 쉬운 수치와 조작의 예측 가능성.
- 증거: 실제 AI thesis/evidence/stale, paper 원장 성과와 SL/TP 거리, KST/ET 발표, 호가·RS·원천 상태. 생성되지 않은 예측을 UI에서 만들지 않는다.

### 배치 결정
| 읽는 질문 | 배치/행동 | 유지하는 내용·근거 |
|---|---|---|
| 지금 시장을 어떻게 읽나? | 첫 행 왼쪽 AI 방향 요약, 근거·상세 접기 | brief.ai 전체 문장/시점/오류, BTC·시장 서사 |
| 가까운 변동성 일정은? | 첫 행 오른쪽 다음 발표 목록·남은 시간, 전체 달력 링크 | markets.calendar/time_axis; 새 신호나 예측 없음 |
| 내 봇과 자본은 괜찮나? | 전폭 계좌 스트립 → 포지션과 주의사항 | perf_series.kpi, trade.performance/open_positions, kill/bot 상태 |
| 요약을 지지하는 시장 근거는? | 같은 행의 테이프·크립토 표, 그다음 BTC·미국 시장 | 기존 가격/거래대금/호가/RS/도미넌스/서사 모두 유지 |
| 봇이 무엇을 했고 왜 못 했나? | 깔때기·최근 결정, 성과·비용·섹션 진단 | 유효/결측 n을 숫자에서 분리; 이종 단계 간 전환율 금지 |
| 더 확인할 촉매와 원천은? | 뉴스·고래·달력·출처 | 현재 브리핑의 하위 렌즈/전체 콘텐츠 보존 |

좌/우 독립 긴 스택은 폐기하고 안정된 DOM 순서의 12열 그리드를 사용한다. 카드의 실제 높이에 맞춰 행 점유를 계산하고 ResizeObserver로 펼침·접힘과 폭 변화를 반영한다. dense 재정렬과 높이 늘리기는 하지 않으며, 계좌 스트립은 전폭 구분점이다. 375px는 한 열, 768px는 읽을 수 있는 최소 폭 기준, 1440/1920/2560px는 가용 폭 사용. 빈 공간을 채우기 위한 카드 높이 강제·큰 폰트·데이터 조작은 하지 않는다.

### 추가·이동·삭제 판단
- 적용: 다음 일정 카운트다운(등록된 UTC 시각), 원천 신선도/AI 지연 표시, 계좌/포지션 조회 실패를 0건으로 보여주지 않는 화면 상태, 접이식 메뉴와 선호 저장.
- 콘텐츠 유지: AI 전체 해석·포지션·테이프·크립토/미국·고래·뉴스·달력·깔때기·결정·최근7일·비용·sections·macro/people/whales/flow.
- 이동 제안만: 상세 깔때기·원장 저널은 자동매매, 긴 비용/분포 분석은 성과, 원천 수집 상태는 자가발전/관제. 이번에는 브리핑에서 삭제하지 않는다.
- 통합 제안만: 테이프와 크립토 시장 표의 중복 가격/24h. 호가·RS·거래대금·글로벌 지표를 단일 표로 통합 가능하나 기존 두 위젯을 우선 보존한다.
- 제거 적용: 화면의 ATLAS 브랜드 텍스트, 정보와 무관한 고정 페이지 최대폭, 숫자 셀의 과한 우측 정렬.

### 검증 가능한 AC
- NAV-01: 5페이지 메뉴와 기존 hash/키보드 이동 유지. 메뉴 버튼 aria-expanded/aria-controls, 접기 후 5페이지 접근 가능, 새로고침 선호 복원, 모바일 열기/닫기. 숨겨진 메뉴는 focus 대상 제외.
- LAYOUT-01: 375/768/1440/1920/2560px에서 가로 page overflow 0, 데스크톱 본문 좌우 여백 각 16px 이하, 좌우 열의 후반부 대형 빈 공간 제거.
- BRIEF-01: AI/다가오는 일정이 첫 읽기 순서, 계좌/포지션 다음, 원천 상세는 아래. 모든 기존 콘텐츠 종류가 오늘/하위 렌즈에서 접근 가능.
- DATA-01: 조회 실패/미생성/지연과 관측 0 구분. 날짜 KST/ET 계약, 숫자/단위/유효·결측 분리, 기존 R·수수료 산식 유지.
- UI-STATE-01: 갱신 뒤 접힘/포커스/메뉴 선호 보존, AI 실패만으로 나머지 화면 지우지 않음, 화면을 떠난 늦은 응답이 다른 렌즈를 덮지 않음.
- SCOPE-01: 엔진·서버API·원장·설정·의존성 무변경, 봇/collector 시작·제어 없음. 테스트 API는 memory fixture 또는 임시 DB로 격리.

### 레퍼런스·비복제 계약 (2026-09-10 확인)
- `projects-by-if:progressive-disclosure` → AI 요약/상세 근거 단계 → 원본 색·브랜드/문구는 복제하지 않음. https://catalogue.projectsbyif.com/patterns/progressive-disclosure/
- `designspells:interactive-empty-state-graphics-in-basedash` → 빈 상태를 해당 패널 맥락에 남기는 참고 → 장식 애니메이션은 채택하지 않음. https://designspells.com/spells/interactive-empty-state-graphics-in-basedash
- `LIVE-W3C-DISCLOSURE-20260910` → 메뉴와 근거 접기 button/state/keyboard 계약 → W3C disclosure 구현 기준. https://www.w3.org/WAI/ARIA/apg/patterns/disclosure/
- 카탈로그 최신 날짜는 08-25로 stale. 위 직접 페이지를 다시 확인했으며 새로운 디자인 트렌드의 완전성은 주장하지 않는다. 예전 S16-d/§9~11 미사용 JS는 실행 증거가 아니다.

### 현행 브리핑·공통 기능 전수 명세

#### 조사 기준

조사 담당: 읽기 전용 researcher. 기준: DESIGN_DESK_V2.md:406 §12. 활성 scripts/ops/desk/shell.html inline만 기능 권위로 조사. main/agents/AGENTS.md §1 먼저 읽음. 아래 F = scripts/ops/desk/shell.html, S = scripts/ops/crypto_desk.py, D = scripts/ops/desk_data.py, R = dashboard/crypto_reader.py. 라인은 이번 구현 전 복원본의 조사 시점 스냅샷입니다. 현재 배치의 함수·DOM은 아래 구현 매핑을 참조합니다.

#### 공통 shell / 상태 / 상호작용

- F:930 홈 허브 5목적지: 브리핑, 관찰, 자동매매, 백테스트, 자가발전. 공통 topbar(home 클릭, PAPER-SHADOW/BOT/KILL/POS, KST clock), rail 동일 5탭+상태, mode-banner. F:973 브리핑 toolbar/back/home/meta, 렌즈 tablist, 읽기순서 안내, strip, 좌우 col.
- F:1327 LOADERS 및 F:1333 go: hash navigation → 이전 watch/backtest timer 회수 → 활성 screen/rail 표시 → loader → page poll. F:1365 routeFromHash: brief 렌즈 canonical hash; trade ops/strat/perf; 구 #perf 호환; 알 수 없는 hash는 hub. F:1551 keyboard 1–5, Escape=hub. 입력/편집중·조합키에서는 무시.
- F:1584 boot: /api/status 조회→연결/원장/kill 진행로그→renderStatus→관찰 warm-up→최소 3초 부팅 연출 뒤 hash route. 서버나 봇 시작 명령 없음.
- F:1612 renderStatus: 서버 universe 수신·SYMS 동기화, 현재 심볼 보정, watch 심볼변경 시 reload. status 실패에도 마지막 universe는 보존하나 상단/허브/rail/배너는 연결실패 표시. null bot/kill/positions는 미확인. 자동매매 enabled와 프로세스 생존 불일치(ON인데 봇 정지)를 표시.
- F:1670 부근 mode-banner: kill 이유·유지기간·발동시각, 봇 정지, 게이트/체결/관리 모두 0+봇정지/kill이면 오늘 산출0 표시. 자동매매 이동, kill 해제 액션. 정상일 때 배너 숨김.
- F:1569 page poll 15s, hidden 문서에서는 skip. status refresh 함께 수행; 각 활성 페이지 loader 재실행. watch는 자체12s, backtest 진행 별도. 전역 status 7s(F:1707), KST clock 1s(F:1728), stale 20s/60s 기준은 실제 아래 소스참조.
- F:1747 ctl, autotrade, F:1774 killOp: confirm 후 X-Crypto-Desk 헤더를 넣은 POST /api/ctl /api/autotrade /api/kill; toast, 지연 status/trade refresh. 자동매매 toolbar에 restart/KILL/manual clear. 브리핑은 딥링크만, 배너는 clear 제공.
- F:1210 timeAxisText KST+ET+ET zone+DST 모두 있어야 정상시각. F:1216 timeAuditFold는 UTC 원문/KST/ET 감사 상세. F:1247 restoreFolds로 data-fold의 열림 상태를 폴링 뒤 복원. F:1788 safeLink는 URL scheme 제한. F:3651 setIfChanged 동일 HTML 재파싱 방지.

#### 브리핑 공통 데이터 / 갱신 / 오류

F:1912 loadBrief, F:1920 Promise.all GET 6개: /api/briefing, /api/markets, /api/llm/status, /api/hyperliquid/cohort, /api/trade, /api/perf_series. 첫 네 요청/JSON 오류 또는 brief.available false이면 brief-left retry 상태(dataFail)로 종료. trade/perf는 각각 요청/JSON 실패를 사유로 보존하면서 나머지 브리핑 계속. 시장 섹션 실패는 markets.section_failures에서 개별 이유 표시. F:1804 setBriefLens는 hash 변경→route loader 호출이므로 실제 렌즈 전환은 fetch가 발생함(하단의 재fetch 없다는 주석은 현재 호출경로와 다름). 이후 한 번 받은 응답으로 선택 렌즈 내용을 조립한다. 15s poll에서도 6요청. 마지막 markets를 저장하여 월 이동은 재fetch 없이 달력만 재렌더.

F:1940~1980 상단 6지표: 내 자산(시가평가 final_equity, seed 대비 %), 오늘 실현(quote 및 seed 대비 %), 열린 포지션 수+진행R 합계(결측 제외 합산건수, |R|>20 먼지배지), BTC 가격+24h%, KILL/봇 상태, 시장 데이터 나이(15분 초과 경고). metadata=brief.kst_day 및 markets.as_of_kst. 값 없는 것은 미확인/사유. 주의: 현재 pos header는 trade.available만 검사하므로 positions_available=false와 0건을 분리할 개선 후보(기능 소실 아닌 데이터 정직성 보완).

#### 렌즈 1 오늘 — 콘텐츠 전수

|위젯|소비 필드 / 행동·예외|실코드|
|---|---|---|
|지금 내 자리|각 open_positions symbol/direction/leverage/current_r+reason/per_unit_risk/sl_distance_r+reason/tp1_distance_r+reason/mfe_r+reason/hold_min; 보유 없음 또는 조회실패 이유, 거리 부호 설명|F:2100,2111|
|코어 심볼 테이프|SYMS(서버 universe)×markets.crypto symbol,last,change_pct + trade.order_books.symbols short,bid_share_pct,reason_kr/reason + market_view.symbols anchor/rank/rank_of; 편향 라벨; 시장관→#trade:ops. S07: 소속/선별 배지 없음|F:2134,2153|
|BTC 도면|brief.desk_view.btc 문장 전수·확정봉 구조 출처·시세시각, 없으면 구조 미수집|F:2115|
|크립토 시장|crypto 심볼/가격/24h/quote volume M, global BTC dominance/total mcap 24h, desk_view.crypto 서사; 섹션 실패 이유|F:2118|
|오늘의 촉매|calendar 중 d_days 0~1만 시간순, D-0/D-1 배지·label·KST/ET/DST·최초 이벤트 시간감사; 없으면 전체 달력 안내|F:2122|
|미국 시장|us_indices name/price/change_pct, 장중·마감 및 session_day, futures 부행; source_time 개별 감사, markets.us_market_time, desk_view.market 서사; finnhub/fred/yahoo/deribit capability 상태|F:1980,2129|
|AI 데스크 해석|thesis; crypto_state/structure_read/tactical_plan/catalyst_watch 또는 event_watch/risk_watch/us_impact; evidence_ids, last_error code/detail, model, evidence_as_of/generated_at/stale, caveats; 연결상태·blank_reason; 지금 갱신 POST /api/llm/refresh, 2.5초 뒤 loadBrief, disabled/finally 복구|F:2040,2057,1898|
|공개 지갑 모집단|cohort_counts whale/proven_trader; rows에서 xyz: 제외, 총명목 내림차순 상위8: asset/wallet_count/notional_long_ratio 및 long-short 순명목; attempted/successful wallets; 빈 이유; 관측전용·닉네임≠실명·매매신호아님|F:1999|
|오늘 깔때기|brief.funnel 공통 funnelCard: 각 축 실제 생산지표, 단위와 사유·결측, 오늘/전기간 계약|F:2179 및 funnelCard F:1288|
|봇 오늘|kill 이유·봇정지·체결0(06거절1위 또는03기권1위 이유)·채점청산0/미확인 경보; 자동매매·성과·자가발전 및 해당 census 딥링크|F:2064,2090|
|봇 결정 피드|trade.decisions 최근6: ts KST time/symbol/situation/action; 저널→#trade:ops; 무기록/조회실패 구분|F:2173|
|일일 원장 문장 sections|section.title/lines 전수: 오늘 성적·오늘 진입·놓친 것·반복 패턴·심볼별 성적. 기존 구현은 한줄이면서 없습니다/0건인 오늘 성적/진입만 생략함(복원 시 이 사실 명시; 콘텐츠 전체 보존 요청이면 재배치 가능)|F:2159|
|최근7 KST 달력일|recent_days date/count/net_r_sum, calendarMetricDisplay 관측0와 결측 분리; denominator.basis; 무거래일 포함|F:2021|
|비용|brief.costs를 공통 costsCard: 수수료/펀딩/수수료 전 실현손익/비용 후/손실 대비 비용 및 분모/사유|F:2179 및 costsCard F:1262|
|최근 뉴스|markets.news 상위5 title/link/source/published_time_axis; safeLink; 빈 상태|F:2165|
|경제지표 달력 접기|월 그리드+발표별 해설·시각감사; 아래 달력 세부|F:2170|

현재 좌열 순서=자리→테이프→BTC→크립토→촉매→미국→AI→지갑. 우열=깔때기→봇오늘→결정피드→원장sections→7일→비용→뉴스→달력. 이 순서는 기존 상태 인벤토리이며 신설 UX 명세의 고정 권위 아님.

#### 렌즈 2 지표 해석

- F:2184 releaseRows 상위12. F:2212 카드=kind/event_id, actual_source/url, 발표 time_axis, 실제/설문예상/모델예상/이전초기/이전수정/surprise/revision + 단위. 관측해석 analysis.what_changed, components array/object. 발표후 BTC/ETH/NQ/DXY 반응(T30M/t30m/return_30m_pct 지원), confirmation, counter_case, invalidates_at, missing_fields 한글 라벨, schedule mismatch 공식시각 대조, quality/reaction_quality/received_time_axis, 시간감사. 미생산값은 —·사유; 발표0은 blank_reason.
- 우측: 달력 전체→원천상태→calendar_guide 모든 kind. guide 카드=다음 미래일정, name/what/good/bad/assets/confirm/trap/note(F:2246). 현재 수치해석과 일반적인 지표 읽는 법이 별개 콘텐츠임을 유지.

#### 렌즈 3 인물 레이더

F:2260 public_figures.rows 상위20: display_name/person_id, platform, published_at_utc, verification, title/claim, excerpt, url 원문, mapped_assets, collected_at_utc. 검증게시물0은 blank_reason. 우측 sourceHealthCard+표시원칙(검증계정·HTTPS원문·자산매핑·감성점수로 주문하지 않음). sourceHealth=source/status/stale/row_count/last_success_at; 비밀키 비노출; receipt 없음은 빈 이유.

#### 렌즈 4 고래

동일 cohortCard를 좌측, 우측 모집단 읽는 법: 잔고/성과/활동성 분류, nickname≠실명, long/short 변화는 관측이지 복사매매 신호아님. 별도 API/필터 버튼은 이 활성 렌즈 inspected scope에 없음.

#### 렌즈 5 흐름

F:2272 좌측 크로스마켓 흐름(us_indices+futures)→크립토24h 테이블→deskCard 시장/크립토/BTC 서사 전수. 우측 확인순서=달러·미국지수→BTC도미→코어 등락→고래순명목→봇도면. 설명에 나온 도미/고래를 이 렌즈에 별도 데이터 위젯으로 렌더하지는 않음(오늘/고래 렌즈에서 접근 가능).

#### 달력 세부 공통

F:1820 renderMacroCalendar: KST 운영 월, 일~토 grid, 월 외 날짜·오늘 강조, 날짜당 이벤트 2개까지 짧은 라벨, D<=2 곧 배지. 전월/다음월/오늘 버튼(calOffset). 하단 해당월 모든 이벤트 시간순: label, D-day/지남/미확인, time_axis, 펼침. 설명=calendar_guide kind.what/good/bad/note + 실제/시장예상/모델예상/unit; schedule_status mismatch이면 공식시각+로컬hazard 유지; timeAuditFold. 이벤트 grid 2개 제한이어도 아래 전체 목록 보존. guide가 없으면 현재 detail은 해설없음(관측값 별도 렌더 위치는 원본 참고).

#### 생산자 → API → UI 배선

- R:6221 daily_review → S:928 _briefing (graded/entries/missed/repeat_patterns/by_symbol 및 한국어 sections, kst day/7일) → S:1734 /api/briefing → F:1912.
- R:6050 v3_account 및 S:789 _costs_block → S:1080 근처 _briefing.costs. S:_funnel → brief.funnel. D:1205 desk_view → S:1070 desk_view 필드(시장/크립토/BTC 서사).
- R:5301 _build_desk_brief → S:1035 AI 매핑 → brief.ai. S:595 _llm_status → /api/llm/status 및 brief.llm. AI 새 실행은 /api/llm/refresh 기존 producer 제어이며 UI 조회 자체와 구분.
- R:5866 briefing_observations → R:2694 _read_briefing_observations → D:1130 markets_payload: macro_releases/public_figures/source_health + 공개 시세·calendar/news → S:1765 /api/markets. cache TTL 실제 D:1167: us_indices120s, crypto30s, global300s, macro_calendar3600s, news300s. top as_of는 payload 조립시각, 개별 source_time/source_health는 원천 시각.
- R:5862 hyperliquid_cohort → R:2715 _read_hyperliquid_cohort → S:1775 /api/hyperliquid/cohort → F:1999 지갑.
- D:5124 perf_series(_reader) → S:1867 /api/perf_series → F:1941 kpi final_equity/seed. 내 자산은 현금잔고 아닌 평가자산.
- R:6050 v3_account(포지션/계좌) + S:1948 /api/trade performance/open_positions + S:2029 D:6900 market_view_payload + S:2031 order_book_board + trade_extras(**extras) → F:자리/테이프/봇결정/거절사유. 보호선 거리는 S:756 부근 producer에서 side·mark·stop/tp·per_unit_risk로 만들고 이유 동봉.
- S:1872 status admin/kill/bot/universe projection → 공통 renderStatus. 코드/원장/엔진 수정은 이 inventory 범위 밖.

#### 정보순서 설계에 줄 근거(기능 삭제 없이)

브리핑이 답할 일반 질문은 ①지금 시장에서 무슨 일이 일어나는가(코어가격·BTC 구조·크립토/미장) ②어떤 이벤트와 근거가 변화를 설명하는가(촉매/발표수치·뉴스·공개인물·고래) ③그 해석의 조건·반증·신뢰수준은 무엇인가(AI 증거·지표 surprise/confirmation/counter/invalidates·원천시각) ④내 포지션·봇 대응은 무엇인가(자리·gate·결정피드) ⑤누적 결과와 운영상 문제는 무엇인가(성과·비용·7일·복기)이다. 상단 상태와 경보는 모든 질문의 판단 전제로 공통 노출. 세부는 렌즈/읽기순서로 정리하되 현재 위젯/필드/빈이유/시각감사/딥링크/제어는 인벤토리 기준으로 추적하여 하나도 소실시키지 않는다.

#### 정확성 주의 및 검증 범위

정적 생산자/소비자 확인 완료, runtime 및 테스트 미실행. 비활성 분리 JS를 기능 권위로 사용하지 않음. 신규 backend journal/rejected/interpretation 등이 있다는 이유로 이 활성 inline에 표시된다고 주장하지 않음. 현 loadBrief의 positions_available 무시, markets.as_of가 원천최종갱신과 다름, 렌즈 전환 재fetch 주석과 실행 불일치, 접힌 calendar 이벤트 설명 일부의 가이드 종속은 명세 작성 시 현재사실/보완대상으로 구분해야 한다. repo files_changed:none; OS temp inventory만 작성.

### 현행 나머지 4페이지 기능 전수 명세

# 활성 화면 기능 inventory (read-only, 2026-09-10)

기준: scripts/ops/desk/shell.html 인라인 스크립트. 아래 `shell:L`은 이 파일의 line 번호입니다. 현재 HTML은 dormant desk/*.js를 로드하지 않습니다. 각 API는 UI 소비 계약만 조사했으며 실제 호출·mutation은 수행하지 않았습니다. 엔진/계산/동작은 수정하지 않았습니다.

#### 공통 상태와 갱신

| 기능 | 현 동작 | 근거 |
|---|---|---|
| 내비게이션 | #watch, #trade:ops/strat/perf, #btest, #grow; #perf는 #trade:perf로 정규화. 브라우저 hash back/forward 지원 | shell:1327,1333,1365,1405 |
| 페이지 갱신 | 15초 주기 status refresh + 현재 페이지 load. trade는 항상 loadTrade, 선택 뷰에 따라 loadPerf/loadRoster도 실행. 숨김 탭에서는 생략 | shell:1569 |
| 상태·KST 시계 | status 별도 7초 refresh, 상태 배너/rail/hub, 연결 지연·두절, KST 초 시계, visibility 복귀 갱신 | shell:1612,1709,1721,1731 |
| 페이지 타이머 소유 | 화면 이동 시 watch 12초/백테스트 5초 타이머 종료 | shell:1565 |
| 빈값·오류 | 수치 null을 미확인/사유로 표시, 데이터 실패 카드 재시도, 접힘 상태 복원 | shell:1188,1195,1247,1795 |

#### 관찰

| 위젯/동작 | 데이터·표시/상태·조작 | API와 근거 |
|---|---|---|
| 심볼 선택 | status.universe 서버 심볼만 사용. 유니버스 변경 시 재선택; 빈 유니버스는 관찰 대기·기존 타이머/자료 해제. 심볼 버튼 재조회 | GET /api/status; shell:1612,3457,3479 |
| 시간축 선택 | 1m/3m/5m/15m/1h/4h; 차트·관측 동시 교체 | GET /api/observe?symbol=&tf=; shell:1106,3461,3566 |
| 초기 예열·조회 | status 이후 현재 심볼 15m 사전 fetch; 15초 이내 동일 심볼/TF만 재사용. 관찰 12초 폴링, 숨김/빈 심볼 생략. 응답 적용 시 현재 page/symbol/tf 재확인 | shell:3465,3479,3521 |
| 실패 상태 | 초기 로딩 skeleton, 조회 오류 재시도, 폴링 실패 sticky 마지막 성공 시각 경고 | shell:3479,3538,3551 |
| 상단 KPI | 현재가·등락, 24h 고저, 거래대금, 8h 펀딩, OI, 실시간 구조/봇 저장 관측 시각 | observe.live/live_structure/observed; shell:3680,3704 |
| 방향 해석 | LONG_BIAS/SHORT_BIAS/ABSTAIN, 근거 균형, 독립 기여 그룹, 선두 근거. 접힘 전문에 나머지 근거·보류·모순·missing/stale·무효화·봇 의견(점수 제외)·calibration 안내 | observe.direction; shell:3717,3733 |
| 현재 구간 지도 | 최근 지지/저항 밴드·현재가격·구조 시각·역사근거·참조선 | observe.live_structure; shell:3751,3768 |
| 방향 14축 | 파생 6(basis/펀딩/LSR/top/OI×가격/청산), 옵션심리 4(DVOL/풋콜IV/김프/공포탐욕), 일봉구조 2(일목/돈치안), 현물수급 2(CVD/현선CVD괴리). 롱/숏/중립 tally, 값·미터·근거·원천 품질. 시간대 변동성30d는 별도 맥락 | observe.direction_panel; shell:3781,3786,3805,3854 |
| 관측 데이터 검증표 | 항목·용도/원천/창·시계/품질, forming·확정·수신시각만·stale·unusable·missing, 그룹별 details | observe.data_catalog; shell:3873,3897,3911 |
| 관찰 차트 | 공개봉 candlestick+거래량, 구조지지저항/참조/진입밴드/대기손절·익절, 진입청산 markers, 창 안 marker 건수·구조 시각·legend | observe.candles/markers/live_structure/plan; shell:2933,2971,3918,4067 |
| 차트 로더 | lightweight-charts CDN 로딩/실패 시 canvas fallback, 지연 로드 후 재그림, DPR 보정, pan/zoom/crosshair | shell:2809,2835,2933,3296 |
| TradingView | 접힘 TV iframe/위젯, 펼침 때 mount, 심볼별 재마운트 | observe.tradingview; shell:3597,3656,4159 |
| RSI(14) | 6TF 진행봉 preview+직전 확정 수치/시각, 과매수70/과매도30 라벨 | observe.momentum/momentum_meta; shell:3978 |
| 구조·단기 레벨 | 1h+ 구조 밴드/합류/확인시각/강도, 단기<=15m와24h/라운드 참조 별도. 표: 역할/가격/TF/종류/거리/강도 | observe.live_structure; shell:3938,3951,3971 |
| 현재 공개봉 수급·펄스 | TF/진행상태·진행률/체결delta/가격반응/직전확정delta/수신시각 | observe.live_bar_flow; shell:4000,4009 |
| 저장 수급 감사본 | 저장 관측 TF/순매수/z/CVD기울기/괴리, 현재 판단 미사용 안내 | observe.observed.bar_flow; shell:4019 |
| 저장 파생 팩트 | GK/RS/백분위/표본·기준·창, EMA·ATR기울기·기울기창/전체창 | observe.observed.range_vol/trend; shell:4026,4037 |
| 노리는 자리 | 전략/side/진입밴드/현재가거리/추가진입 leg/TTL. 포지션이 아닌 대기 도면 구분, 봇 정지 잔존 안내 | observe.plan; shell:4043,4049 |
| 현재 파생·호가·봇 근거 | OI/펀딩/마크지수괴리·원천수신 age; ±10bp bid/ask·OBI·ladder, 시장편향/상대강도; 저장 evidence 문장 | observe.live/order_book/market_view/observed.evidence; shell:2349,2376,4058 |
| AI 근거 설명 | 접힘 패널 side-ai(shell:3588), fillWatch가 loadWatchAi 호출(shell:3916). model/text/caveat, 생성중 최대1~2분, 다시확인/재시도 버튼. 심볼cache·요청dedup·10초 재확인; 접힘 상태와 무관하게 조회됨 | GET /api/observe/ai?symbol=; shell:3588,3603,3606,3625,3916 |

#### 자동매매 공통 조작

| 조작 | 계약/상태 | API·근거 |
|---|---|---|
| 자동매매 ON/OFF | confirm; status 버튼 dataset 기준 next enabled. 앱 종료와 봇 수명 분리 안내. 실행 toast/실패 이유, 1.5초 status/1.6초 trade 재조회 | POST /api/autotrade {enabled}; shell:1757 |
| 재시작 | confirm, 실행/실패 toast, 지연 refresh | POST /api/ctl {target:'bot',action:'restart'}; shell:1006,1747 |
| KILL/매매 ON | confirm; manual은 사유 prompt(default desk), clear는 빈 사유. 완료/실패 toast | POST /api/kill {op,reason}; shell:1007,1774 |

#### 자동매매 운영 뷰

| 위젯/조작 | 표시·계약 | API·근거 |
|---|---|---|
| KPI/실행상태 | 봇 verdict/오늘 실현/오늘 gate·fill·manage 건수/KILL 및 해제 힌트/오늘 산출0 구분 | GET /api/trade; shell:2394,2408,2428 |
| 시장관 밴드 | BTC편향/revision/age/stale/상대강도 rank/inputs_active; S07 폐기된 롱·숏 멤버십 표시 없음 | trade.market_view; shell:2314 |
| 방향 노출 | long/short/gross R, 1R 비율/현금·자본·청구; 고정R상한 없음/공동배분·heat 의미 | trade.exposure; shell:2330 |
| 호가·WS | 심볼별 ±10bp 매수압력, frames/s·누적·로컬북 동기율/미동기목록·관측시각 | trade.order_books/stream_plane; shell:2299,2338 |
| 포지션 탭 | 심볼/방향/배율/진입/마크/미실현/ROE/현재R/MFE·MAE/SL·거리/TP1·거리/판정/보유/스타일. 마크원천·표시합성·plan/add-plan·먼지 수치 사유 | trade.open_positions; shell:2440,2492 |
| 시나리오 탭 | 대기활성/전체(만료포함) 필터, 최근 최대12행. 심볼/방향/전략/진입밴드/손절/익절1/상태/TTL, state 건수 | trade.scenario_queue; shell:2477,2498 |
| 게이트 탭 | 최근 판정시각/결과/전략/레짐/사유 + 누적 top 이유. 최근/누적 집계범위 별도 | trade.gate; shell:2470,2507 |
| 비용 카드 | 수수료/펀딩/실현손실비율/net-after-costs/근거 | GET /api/overview.costs; shell:2398,1280,2600 |
| funnel | 단계별 측정·누락 이유; backend funnel 계산 소비 | trade.funnel; shell:1299,2601 |
| 재발 감사 | verdict/check label/detail/criterion/유지시간·kill_reason/note | trade.recurrence; shell:2544,2602 |
| 리스크 판정 | 오늘KST/전기간 전환; 진입/추매 승인거절수·거절코드/라벨; 최근 lane/판정/심볼/사유/사이징(명목·수량·risk cash·leverage·binding)·최초/최근시각 | trade.risk; shell:2554,2590,2605 |
| 관리 저널·heartbeat | 최근10 관리시각/심볼/상황/액션/처리; 레인별 마지막 산출시각/age/오류·무기록 | trade.decisions/liveness; shell:2537,2606 |
| 유동관리 표본 | 청산excursion 건수·스타일, 전략/레짐/side/n/n_eff/반납q75R/shrinkage k | trade.excursion_census; shell:2611 |
| 학습셀 졸업 큐 | 제안 셀·n_eff/netR/LCB/band, 이미반영/armed eligible/강등예정/비적격 구분 | GET /api/graduation; shell:2646 |
| 졸업 승인 | armed_tiered & eligible만 버튼; 즉시 tiered sizing 전환 confirm; 원본 apply_payload POST, 결과 alert/큐 재조회 | POST /api/graduation_apply; shell:2666,2679 |
| 실시간 로그 | 전체/경고+/오류만, 최대120줄, 실패/무로그. loadTrade 때 기본 전체로 새로 읽음 | GET /api/logs?name=runtime&lines=120&level=; shell:2623,2710 |

#### 자동매매 보유 전략

| 기능 | 표시/조작 | 근거 |
|---|---|---|
| roster KPI | 보유무기·가동·성적표본·기여1위·대기도면(누락 건수 미확인) | GET /api/roster; shell:1426 |
| 전략 행 | 이름/id/family/style/sides/regimes/n/승률/승패본전/netR/평균netR/payoff/기대값/queued/가동·관측전용·비활성 | shell:1519 |
| 행 펼치기 | 만든이유/진입/무효화손절/타깃/파라미터/실체결성적/평균승패·손익비·기대값 | shell:1482,1548 |
| 배치성적 | dataset/청산/승률/netR/PF/MDD/표본부족/playbook·채점모드/holdout IS·OOS; no_entry/no_condition 구분 | shell:1442 |
| 변천사 | 시각/source SHA/dataset/틱/성적/playbook·manage mode | shell:1469 |

#### 자동매매 성과

| 기능 | 표시/조작 | API·근거 |
|---|---|---|
| KPI | 누적수익률/잔고/누적·오늘실현/승률·평균R/수수료/펀딩/수수료손실비율/비용차감net + 시가평가자산/미실현/MDD/BTC알파/원장재구성 검증배지 | GET /api/overview, /api/perf_series; shell:2728,2753,3434 |
| 기간 | 전체/30일/7일, 로컬 시계열 slice 후 차트 rebuild. 계정/최근청산 카드 전체가 이 기간으로 바뀌는 동작은 아님 | shell:2771,3272,3391 |
| 차트4종 | KST일별 실현 USDT+누적; 성장vsBTC%; 시가평가자산%+실현%; underwater%. 폴링 데이터갱신은 host 보존(줌 유지), 기간변경만 재구성 | shell:3391 |
| 최근청산·복기 | 심볼/side/netR/봇 verdict/regret tooltip/사유·먼지/청산시각; 실·먼지·열림 건수 | overview.recent_exits/summary; shell:2734 |
| 오늘 아쉬운 청산·비용 | 실현R/후속markout/시각, 없으면 없음. 비용은 운영과 같은 producer 인용 | overview.regret_items/costs; shell:2739,2749 |

#### 백테스트

| 기능 | 표시/조작/상태 | API·근거 |
|---|---|---|
| setup/KPI | 실행중/완료/대기/실패, dataset/strategy/bundle(깨짐 구분)/초안 수 | GET /api/replay/setup + /api/bundle_drafts; shell:4195 |
| 자연어 초안 | textarea 빈입력 안내; 저장 성공 비우기/화면 reload, 서버 error 표시 | POST /api/bundle_draft {text}; shell:1057,4569 |
| 전략 해설 | 전략 select -> 만든이유/진입/무효화손절/타깃/핵심파라미터. 탐색 selection과 실제 실행 selection 구분 | shell:4218,4300 |
| 초안큐·번들생성 | text/id/status·생성완료 연결. 유효 정수draft만 생성. 생성중 disabled/최대1~2분 안내/실패사유/재조회 | POST /api/bundle_generate {draft_id}; shell:4221,2697 |
| 실행 선택 | dataset + strategy 또는 bundle. bundle 선택 시 strategy 제외; 깨진 bundle option disabled; 실행중 실행버튼 disabled | shell:4239,4255,4311 |
| 실행 | dataset 필수/confirm 후 request, 오류 toast·loadBtest | POST /api/replay/run {dataset,strategy,bundle}; shell:4311 |
| 진행표시 | 진행률/bar/시간·속도·잔여, 5초 status polling. 완료시 poll 종료/reload, 실패는 조회실패·재시도중 표시 | GET /api/replay/status; shell:4190,4242,4281 |
| 기본 성적 | run ID/dataset digest/체결등급/manage mode·억제관리 건수, 창/청산체결(부분포함)/포지션승률/실현손익/수익률/수수료/funnel | setup 결과; shell:4325 |
| 퀀트 성적 | 완전청산 표본, 기대값/PF/평균승패/MDD/최고최악/평균보유, 경고·구간 breakdown | shell:4367,4416 |
| 홀드아웃 | 가능/불가사유, 마지막OOS 비율/경계/진입시각배정/학습상태, IS·OOS n/승률/netR/기대값/PF/낙폭/일관성 | shell:4385,4405 |
| 파라미터변주 | strategy->서버 dials 현재값·제약->수치 overrides/저장중/결과. 동일strategy목록 시 폼 보존 | GET /api/replay/dials?strategy=; POST /api/replay/variation; shell:4435,4450,4474 |
| 성적표 A/B | 완료entries 목록, A/B선택(2건 필요), 원본 A/B 메타·축별수치·차이=B-A/사유, 목록 불변 시 선택 유지 | GET /api/replay/entries, /api/replay/compare?a=&b=; shell:4501,4532 |

#### 자가발전

| 위젯 | 표시/조작 | API·근거 |
|---|---|---|
| 진단 KPI | 주의/제안/정보 건수·성격 안내 | GET /api/insights; shell:4584 |
| 진단 카드 | severity/title/근거/evidence/제안action/관련dials; 무진단 상태. action은 텍스트, 실행버튼 없음 | shell:4598 |
| 전략 성적 | 전략ID/n/낮은표본/승률/netR, 실체결·먼지제외 | shell:4607,4615 |
| override | 현재 dial_overrides key/value+note, 없으면 runtime_tuning.json 없음/코드기본값. 편집 버튼 없음 | shell:4610,4618 |
| LLM 청산복기 | 전략별 n/신호/청산타이밍/netR, 최근 개별review·producer/blank/error | GET /api/llm/reviews; shell:4629,4639,4661 |
| AI 관리섀도우 | 표본수/봇동의율/clamp거절/by-action n·평균confidence·동의율/최근6건 symbol·action·tier·reason. 표시전용·제안실행0 | llm/reviews.manage_shadow; shell:4651,4666 |

#### 테스트 재정렬 최소 범위 (실행 아닌 코드조사)

1. `scripts/ops/crypto_desk.py:1590` `_desk_ui_source_bundle()`은 shell+미사용 모든modules를 이어 붙임. 활성 계약 검증 helper를 shell + 실제 script src 추적으로 재정렬해야 현재 UI 검증이 됩니다. dormant JS를 지우거나 서버 API를 되돌릴 이유는 없습니다.
2. `tests/desk_chart_harness.mjs:200`은 inline common 뒤 6개 dormant module을 붙여 실행하여 같은 함수 재정의/중복 선언 오염. 현재 shell inline 단독으로 load, 신규UI 전용 deskViews 주입/밝은테마 비교는 기존디자인용 assertions와 분리. 역사 ed18c25b 하니스는 현재 inline 대상으로 47/47 실제 통과한 검증 근거.
3. `tests/desk_watch_race_harness.cjs:9`은 opportunity.js 직접검사. fixture 개념은 재사용하되 활성 inline loadWatch/symTabs/status/타이머 추출 또는 전체 stub 실행으로 표적 변경; page는 observe 대신 watch. 빈유니버스·현재응답 보호 관련 기존 assertions 중 실제 계약 유지.
4. `tests/desk_backtest_harness.cjs:68`은 research.js 직접 주입하므로 inactive code 검증. inline 백테스트 함수/DOM을 대상으로 재연결. :181은 shell 실제 serve지만 신형 route/selectors 기대 여부 분리 필요.
5. `tests/desk_journal_harness.cjs:52`, `desk_workbench_harness.cjs:32`는 shell 로드 후 신형 전용 경로/widget 기대. 현재 inline 자동매매 포지션·시나리오·게이트/로스터/성과로 테스트 재명세가 필요하며, 사용되지 않는 신형backend API 테스트는 보존.
6. `tests/test_desk_route_contract.py:23` SCREENS=briefing/trading/observe/backtest/development와 RENDERER_MODULES 강제는 복원 이전의 계약. 현재 hub/brief/watch/trade/btest/grow 및 trade3뷰/브리핑lenses와 실제 runtime 실행 기준으로 UI항목만 재정렬. backend route/allowlist/reader 테스트는 유지.
7. bundle 소비 정적 검사: `tests/test_crypto_desk.py:1450`, `test_desk_active_plans.py:262`, `test_desk_direction_axes.py:1069,1122,1186`, `test_desk_time_axis.py:22`는 helper 재정렬 영향을 받음. 계산·payload 테스트는 그대로 두고 UI assertions 표적만 고침.

주의: 이 inventory는 현재 기능 보존 입력입니다. 신형 dormant modules의 workbench/opportunity timeline/journal 추가기능이 현재 활성 화면에도 있다고 주장하지 않았습니다. 관찰AI는 side-ai DOM(:3588)과 fillWatch 호출(:3916)까지 연결을 확인했습니다.


### 5페이지 배치 명세 — 이번 적용과 후속 제안

| 페이지 | 기능·정보 확인 순서 | 이번 적용 | 후속 제안 |
|---|---|---|---|
| 브리핑 | AI 시장 방향·다음 발표 → 계좌·오늘 성과 → 보유 포지션·주의 → 시장 근거 → 봇 활동·성과·비용 → 뉴스·고래·출처 | 전체 위젯 재배치, 상세 근거 접기, 일정 남은 시간, 오류 상태, 자연 높이 격자 | 가격·24h 중복은 테이프/시장표 통합 검토 |
| 관찰 | 심볼·시간축 → 가격/구조 차트 → 진입·손절·익절 도면 → 방향·수급·파생 근거 | 전체 가용폭·공통 글자/표·메뉴 개선, 기존 조작 보존 | 차트 중심 영역과 선택 근거 영역을 명확히 분리 |
| 자동매매 | 봇/kill 상태 → 현재 포지션·관리 → 후보 시나리오·게이트 → 전략 구성 → 기간 성과 | 공통 폭·위젯·깔때기 개선, 운영/전략/성과 뷰 유지 | 상세 깔때기와 결정 피드는 이 페이지를 주 소유 화면으로 정리 |
| 백테스트 | 데이터/기간/전략 설정 → 실행 상태 → 성과 비교 → 개별 진입·체결 근거 | 공통 폭·표·메뉴 개선, 기존 리플레이 조작 보존 | 설정과 결과를 단계로 구분하고 선택 런의 상세 영역 고정 |
| 자가발전 | 중요한 진단 → 실제 근거 → 변경 제안 → 전략별 성적 → LLM 복기·관리섀도우 | 공통 폭·표·메뉴 개선, 현재 제안/읽기전용 계약 보존 | 원천 상태 상세를 관제 영역으로 모으고 진단과 조작을 혼동하지 않게 정리 |

추가 가치 판단: 이번에는 이미 있는 데이터로 **다가오는 3개 발표와 남은 시간**, **AI 근거 시점·포지션 조회 상태·시장 응답 시점의 구분**, **관련 상세 페이지 바로가기**를 제공한다. 향후 계좌 집중위험·보호선 임박 요약을 추가한다면 기존 원장 필드와 분모를 먼저 명세해야 하며, UI가 매매점수나 신호를 임의 생성하지 않는다.

삭제/이동은 제안과 적용을 분리한다. ATLAS 표기만 제거했고 기존 브리핑 데이터 종류는 보존했다. 중복 가격 열은 통합 후보, 긴 깔때기/결정 저널은 자동매매 이동 후보, 세부 비용·분포는 성과 이동 후보다. 지금 단계에서는 해당 콘텐츠를 브리핑에서도 계속 읽을 수 있다.

### 구현 매핑·상태

- 공통 메뉴: `#sidebar-toggle`, `#desk-sidebar`, `setSidebar`, `initSidebar`. 데스크톱 기본 열림·모바일 기본 닫힘, 사용자가 고른 상태는 로컬 저장. 모바일은 페이지를 고르면 현재 메뉴만 닫고 저장 선호는 바꾸지 않는다.
- 배치: `#brief-left.brief-board`, `renderBriefPanels`, `layoutBriefPanels`, `briefLayoutObserver`. 카드 DOM 순서를 유지하며 자동 갱신 뒤 펼친 상세/키보드 포커스를 복원한다.
- 브리핑: `loadBrief`의 lens/sequence guard, `sourceFailures`/`positionsFailure`, `briefCountdown`, `openBriefCalendar`. AI는 기존 서버 산출물이며 새 모델/프롬프트/거래판단 로직을 추가하지 않았다.
- 표기: `funnelMetric`/`funnelCard`의 단계·오늘·전기간을 균등 폭으로 두고 수치 아래 유효·결측을 별도 줄로 표시. 표가 좁으면 표 내부에서만 가로 스크롤한다.
- 활성 테스트: `tests/desk_briefing_harness.cjs`, `tests/test_crypto_desk.py`, `tests/test_desk_route_contract.py`, `tests/desk_chart_harness.mjs`의 기본 ACTIVE inline 모드. 이전 모듈용 테스트는 호환 모드로 분리하며 현재 UI 검증 합계에 넣지 않는다.
- 검증 증거와 제한: [이번 세션 결과](../pipeline/results/session_20260910_briefing_layout.md). 위 inventory의 line 참조는 구현 전 조사 기록이며 함수/필드 의미는 이 절의 최종 변경으로 보완된다.


## 14. 09-10 후속 — 브리핑 통합·탐색·한국어 해석

사용자 확정 계약: ①AI 요약 바로 아래 전폭 시장 박스(크립토 가격/24h/대금/호가/RS + 미국시장, 중앙 세로구분, 양쪽 해석) ②그 아래 포지션 ③깔때기/결정/최근 KST일은 자동매매로 이동, 성과를 모음 ④뉴스·인물·고래에 원문근거 한국어 LLM 해석 ⑤기존 각진 외곽선 ⑥CPI 종류별 과거 시계열·실제/예상/이전 구분 ⑦인물 목록+페이지+선택 상세 ⑧흐름 렌즈는 오늘로 통합.

장면: 기존 다크 데스크를 사용하는 숙련 자동매매 운용자가 대형 모니터와 모바일에서 시장/계좌를 빠르게 확인한다. 조명은 미확인이므로 기존색 유지. 과업: 첫 30초 안에 양 시장 해석·보유위험·다음 이벤트를 비교. 정서: 각진 구분선과 정렬된 수치의 통제감. 증거: 기존 원장/공개 원문과 실제 LLM 출력, 모델이 만들지 않은 실제 시계열.

영향범위: shell + 표시용 데이터 projection/기존 LLM 해석 저장·소비 + 공식 CPI 월별 역사자료. 거래엔진·위험수치·주문경로·기존 실시간 macro release 의미는 변경하지 않는다. 테스트는 temp SQLite/fake model/API fixture. 공개 역사자료 확보는 사용자 요청 범위이며 봇·live collector 기동은 하지 않는다.

참고 계약: `LIVE-SHADCN-CHART-20260910`(https://ui.shadcn.com/docs/components/chart) → 명료한 범례·기간선택·툴팁, React/Recharts 설치나 기존 테마 복제 없음. ATLAS `trade-0016 Data-Dense Dashboard` → 행정렬·밀도; `trade-0001 Trading View Stock Graph` → 시계열 탐색; `uxsnaps:spending-plan` → 목록/상세 선택 연결. 로컬 정본은 `C:/Users/ddolm/orca/aibrain/apps/uiux-archive`의 index/catalog-store/specimens. ATLAS radius는6/10/16이므로 각진모서리는 사용자지시0~2px이며 ATLAS 원본이라고 주장하지 않음. 카탈로그08-25 stale, shadcn/W3C와 등록 Vercel dashboard/GrowPal 페이지를 직접 열어 확인했으나 최신전수 검증은 아님.

실행 순서: shell 통합/이동 → macro/whale history projection → 개별콘텐츠 저장→기존 Ollama drain→한국어 해석 → bounded 목록/상세/차트 → fixture browser·임시원장 tests·독립검수.

AC: 시장가격 중복0·단일전폭박스·AI아래/포지션위; 미국원천감사 전체접힘+문제한줄; flow탭0/옛hash today연결; macro월종류별1차트·범례/단위/기간/원문·예상결측 gap; 사람목록페이지별제한/선택보존; LLM ready/pending/error/previous와 raw명확구분; 모집단/시가변화≠자금유입; 375~1920 가로넘침0/키보드/긴본문; 거래함수 불변.


최종 구현: 스톡봇 `dashboard/templates/desk.html`의 지표 목록·실측 차트·다음 발표·선택 상세를 읽기 전용으로 참고했다. CPI NSA YoY/Core CPI SA MoM 단위를 분리하고, 현재 vintage와 당시 발표 근거를 혼합하지 않는다. CPI1913-01~2026-07, Core1957-01~2026-07 공식 월별 원지수를 별도 reference DB에 확보했다. 예상치가 없으면 미수집 표시. 개별 콘텐츠 해석은 기존 저장/모델 경로에 연결했고 실제 모델은 이번에 실행하지 않았다. 최종 코드·검증·한계는 [세션 증거](../pipeline/results/session_20260910_briefing_editorial.md).

## 15. 09-10 새 관점 검수 — 위계와 비교 동선

계약: 기능 추가보다 현재 정보를 먼저 읽고 비교하기 쉽게 만든다. 활성 `scripts/ops/desk/shell.html`의 표시만 변경하며 엔진·API·원장·LLM 생성은 변경하지 않는다. `impeccable` 제품 화면 기준의 시각 검수(A)와 정적 검출(B)을 독립 수행했다. 정적 경고 수를 디자인 품질 점수로 해석하지 않는다.

이번 수정: 브리핑 일반 설명의 외곽 박스와 전체 콘텐츠의 중첩 프레임 제거, 제목/구분선 중심으로 구분. 대표님이 요청한 크립토·미국 단일 박스와 중앙선은 보존. AI 요약 아래 반복되던 crypto_state는 시장 해석과 상세 근거에 보존. 본문 읽기 폭을 제한하고 제목·수치의 기본 UI 글꼴을 정돈. 성과 KPI는 자동 여러 행, 모바일 strip은 두 열로 표시하며 수치 말줄임을 해제. 호가 매수 비중과 imbalance의 가용성을 각각 검사하여 불균형 결측을 NaN%로 표시하지 않는다.

남은 우선순위(현재 fixture와 소스에서 확인한 범위):
1. 지표 모바일: 공통 헤더/계좌 요약 때문에 차트 진입이 늦다. 비오늘 렌즈의 계좌 정보를 축약하고 선택→최근 실제/예상/이전→차트가 먼저 보이게 구성한다.
2. 포지션: 문장 한 줄에 손익·손절/익절 거리·보유시간이 이어진다. 필드 기준선을 맞추고 위험 거리와 현재 손익을 먼저 비교하게 한다.
3. 백테스트: 자연어 제작/빈 초안 큐 뒤에 실행 입력이 있다. 실행과 전략 제작을 명확히 나눠 실행 입력을 기본 첫 영역으로 둔다.
4. 관찰·자가발전·성과의 무자료/실패 화면: 큰 차트/두 열의 빈 영역을 상태에 맞게 축약한다. fixture 무자료를 운영 원장 부재로 해석하지 않는다.
5. 시장 영역: 크립토/미국의 내용 길이 차이는 여전히 있다. 의미 없는 추가 정보로 채우지 않고 실제 긴/짧은 해석을 비교하여 비율과 공통 해석 위치를 재검토한다.

검증 기준: 관련 Python UI/API 계약, 활성 차트 하니스, 전체 API가 fixture로 대체된 375~1920px 브라우저에서 가로넘침·겹침·표시값·접힘/페이지 선택·결측 경로 검증. 완료 근거는 세션 결과에 기록한다.

## 16. 09-10 표시 디테일 — 금액·기준·상태·높이

대표님 추가 계약: 순서 변경을 넘어 얼마 이익/손실인지, 어떤 기준과 시각의 수치인지 전달하고 과도한 글자/고정 높이를 조정한다. 기존 생산자 계산을 인용하며 새 수익 계산이나 매매 동작은 만들지 않는다.

- 포지션: 미실현 USDT와 이익/손실/0/미확인 상태 → ROE·진입/마크·보호가격/거리 → 진행R/MFE/수량·배율/보유시간. 네 열/모바일 두 열의 필드 정렬. 합계는 전 포지션의 금액이 확인될 때만 합계, 일부 결측이면 확인분 소계와 확인 건수. 평가손익과 ROE는 수수료/펀딩 제외이며 ROE 분모는 진입가×현재 수량÷진입 배율이다.
- API 투영: `crypto_reader._enrich_position_pnl`의 기존 `qty`, `mark_observed_at`, `mark_age_min`을 `crypto_desk`의 `/api/trade` 정규화에서 보존. 현재 R 시각을 마크 시각으로 대체하지 않는다. 자동매매에도 실제 basis 원문 노출. `positions_available:false`를 무포지션으로 표시하지 않는다.
- 계좌: 현금 잔고 수익률/포지션 ROE/초기 시드 대비 실현 비율을 명명으로 구분. 과거 MTM 재구성 평가액은 펀딩 제외·마지막 시각·마크 누락 상태를 표시한다. 완전한 현재 총자산으로 주장하지 않는다. MTM 계산 자체는 수정하지 않았다.
- 밀도: 페이지 제목18px/AI 요약17px, 필드13px/설명12px. 모바일 헤더 행 합치기와 상태 글자 말줄임 제거. 비오늘 계좌는 접기/펼치기와 폴링 선택 보존. 성과 무자료 차트는 짧은 안내로 바꾸되 실제 0 값은 유효자료로 취급하고 데이터 복귀 시 차트 높이를 복구한다. 백테스트 실행은 제작보다 DOM 순서상 먼저다.

§15 남은 항목 중 지표 진입·포지션 정렬·백테스트 실행 우선·성과 빈 차트는 이 절에서 반영. 관찰/자가발전의 전체 빈 상태와 시장 영역의 길이 차이는 후속. 더 정확한 MTM 펀딩/마크 coverage 계산은 생산자 계약을 별도로 검토할 사안이며 이번 UI 변경에서 계산값을 대체하지 않는다.

## 17. 09-10 관찰 밀도·운영 분배

대표님 요청: 구조구간 축소, 실시간 관찰차트 바로 아래 TradingView 기본 표시, 자동매매 오른쪽 편중 해소와 제한 높이 목록 스크롤.

활성 shell의 기존 데이터/호스트를 유지한다. 관찰 왼쪽 차트 열 안에 실시간 차트→TradingView(기본 펼침, desktop360/mobile300px)를 연속 배치하고 오른쪽 보조 관찰 정보를 유지한다. 구조/단기 구간은 간격·글자 위계와 자동 여러 열로 압축, 각각 최대240px 내부 스크롤. 모든 근거와 원시 앵커는 보존한다.

자동매매의 기존 `trade-left/right`는 DOM 호스트로 유지하되 표시상 하나의 2열 격자에 참여시킨다. 포지션/시나리오/게이트 탭은 전체폭, 성적·KST일·깔때기·리스크·저널·상태는 양열에 순서대로 분배한다. 목록 최대340px와 sticky 제목, 모바일1열. 짧은 목록을 억지로 높이지 않는다. 데이터 갱신 시 동일 카드의 수직/수평 및 내부표 수평 스크롤 보존. 조작 버튼/탭/원천 데이터/매매 동작은 불변.

검증은 API와 TradingView 스크립트를 fixture로 대체한 Chromium에서 기본 펼침·심볼/시간봉 전달·다량 레코드·스크롤·갱신 보존·1920~375 배치를 확인한다. 외부 TradingView 서비스의 실제 렌더 성공은 별도 미확인이다.

최종 화면 보완: 상단 시장관 밴드도 기존3열의 오른쪽 호가 높이로 왼쪽이 비었다. 시장관/노출은 왼쪽에 적층하고 호가는 오른쪽 최대280px 목록으로 배치, 모바일1열. 호가 스크롤도 폴링을 넘겨 보존한다.

## 18. 자동매매 운영·분석 분리 설계 — 09-11 승인, 운영 배치는 §22로 정정

당초 지시: 설계 후 승인받고 착수. **09-11 대표님이 탭 내용을 승인했고 운영 세부 배치를 §22로 정정했다.** 관찰 3열 배치와 브리핑 수집/해석 수정은 별도로 승인된 실행 범위다.

추천 상위 탭: **운영 / 분석 / 전략**. `운영`은 지금 보유 위험과 결과, `분석`은 이미 일어난 매매의 이유와 개선점, `전략`은 봇에 등록된 전략의 설명·현재 상태를 담당한다.

| 탭 | 첫 화면과 순서 | 기존 구현 재사용 |
|---|---|---|
| 운영 | ①오늘 순실현 USDT/초기시드%, 현재 미실현 USDT/ROE의 정의, 누적 성과 요약 ②보유 포지션 상세 ③체결/관리 건수·봇/KILL·가격 관측 시각 ④시장관/노출/호가 ⑤현재 대기/차단 사유·최근 관리 이벤트 | `/api/trade`, `/api/overview`, 기존 포지션/상태/시장 위젯. 차트와 긴 누적통계는 분석으로 이동 |
| 분석 | 아래 5개 보기, 공통 선택 기간/심볼/전략과 실제 지원범위 명시 | 기존 성과/로스터/회고/거절 원장 API |
| 전략 | ACTIVE/대기 등 현재 상태, 전략 설명·계열·허용 방향/레짐, 백테스트/변경 이력. 성적 행 클릭은 분석의 동일 전략 선택으로 연결 | `/api/roster`와 현재 전략 렌더 |

분석의 세부 보기:

1. **성과:** 순실현·평가손익·비용·펀딩·낙폭·승률·R → 기존 자산/일별/벤치마크/낙폭 차트. KPI마다 금액 단위·기간·분모·원천 시각.
2. **전략 비교:** 전략별 표본·순손익·승률·평균 순R·손익비·기대R을 같은 열로 비교. 전략/심볼/레짐의 실제 산출 가능한 범위만 제공. 표본 부족·미집계 구분.
3. **매매 회고:** 종결 거래 페이지 목록(손익·진입/청산·보유시간) → 선택 거래의 판단/체결/관리/청산 타임라인과 LLM 회고. `아쉬운 청산`은 해당 거래로 연결. 요약과 원장 근거를 나란히 표시.
4. **거절 검토:** 거절 원인·후보 방향/시각 → 선택 후보의 사후 경로·측정기간·평가 모델·경제 기준. 미측정/분석불가/증거손상/조회불완전 분리. 실제 수익이 아닌 사후 가정임을 표시.
5. **판단 과정:** 누적 깔때기·거절 사유 분포·리스크/관리 표본·재발 감사. 운영에는 현재 차단 사유만 남긴다.

배치 계약: 목록+선택 상세(데스크톱 약35:65, 모바일 목록→상세), 목록 내부 스크롤/페이지, 선택/필터/스크롤 폴링 보존. 긴 원장 본문을 카드로 모두 펼치지 않는다. 수치/시각/근거 상세로 연결되는 링크를 유지한다. 로그·레인 상태는 운영 하단 `시스템 상태` 펼침, 학습 셀 승인/다이얼 제안은 자가발전으로 이동을 제안한다.

현재 코드 대조: `crypto_desk.py`의 `/api/trade/journal`·`/api/rejected`는 구현됐으나 활성 inline shell 소비는 미연결. dormant `ops.js/workbench.js`의 과거 UI를 현재 구현으로 주장하지 않는다. shell의 `/api/roster`·`/api/insights`·`/api/llm/reviews`·recent_exits/regret_items는 기존 연결을 재사용한다.

데이터 제약: roster는 `v3_account(150)` 기반으로 현재 요약이며 임의 기간/전체 역사 성과로 부르지 않는다. 전략 비교에 기간 필터를 제공하려면 동일 원장 범위의 집계 계약을 먼저 맞춘다. 거절 평가는 기본 최근50건이며 다른 지평/모델/경제 기준의 결과를 `놓친 수익 총액`으로 합산하지 않는다. 미실현은 현재 보유 평가액이지 `오늘 발생 미실현`이 아니다. MTM 재구성/현재 포지션 평가/현금 잔고를 한 숫자로 혼합하지 않는다.

승인 후 순서: ①공통 기간/단위/표본 계약 ②운영 축약·분석/전략 탭과 기존 링크 이동 ③거래/거절 목록·선택 상세 배선 ④전략 비교·회고 연결 ⑤실제 원장 읽기 전용 및 fixture의 손익/결측/페이지/선택/필터/스크롤 회귀. 주문·봇 제어 API/위험 계산은 변경 대상이 아니다.

## 19. 09-10 관찰3열·지표/인물 해석 보완

§17 관찰 배치 후속: 실시간 차트420px, 바로 아래 TradingView 전체폭420px(모바일340px), 다음 행 구조/단기참조/RSI 각420px(모바일 세로380px). 구간 목록은 한 열의 내부 스크롤. RSI를 차트 오른쪽 적층에서 분리하며 TV 옆 빈 영역도 제거한다. 달력은 오늘/지표 화면에서 상시 펼침이다.

수집→해석→화면 계약: BLS 실제값은 정확한 달력월로 전년/전월 비교한다. 결측 월을 배열 위치로 건너뛰지 않는다. `previous`는 동일 수집 vintage의 전월값이며 `previous_initial`로 위장하지 않는다. 기존 macro lane은 평소 최대1시간, 발표 주변120/60/30초로 기동하며 BLS 요청은 시간당1회, FRED 역사자료는 일1회다. 기존 먼 next_due는 마지막 실행+1시간으로 보정한다. 이는 갱신 시도 주기이며 원천 게시 지연·실패에도1시간 안에 실제값을 보장한다는 뜻이 아니다.

지표 해석은 실제 추세·예상 대비 차이·경제적 의미·관측 시장반응을 구분한다. CPI/근원/임금 상승률 둔화를 가격 수준 하락으로 표현하지 않는다. 고용 둔화는 금리 기대와 경기 우려 양면을 표시한다. 반응 바 미수집은 확정 방향이 아니다. 이력과 발표의 kind/기준월/단위를 맞추고 수집시각이 더 새로운 실제값만 기존 유효값을 대체한다. 같은 월 null은 호환 단위 발표로 보충하며 원본 이력을 보존한다. 최신 실제월과 해석월 일치를 브라우저로 검증한다.

인물 해석은 보존된 원문의 허용 refs만 모델 schema에 노출한다. 한국어·숫자·근거 검증 실패는 피드백으로1회 보정, 호출당90초·회당총5호출 예산. 신규와 실패 작업을 교차 선택해 재시도 기아를 줄인다. 고래는 자산별 최신 head만 큐에 올리되 과거 자료는 삭제하지 않는다. 실패 원문/응답 진단은 로컬 기록이며 화면 API에 노출하지 않는다.

코드·격리검증과 운영 배포를 구분한다. 실제 공개자료는 TEMP 수집, 실제 모델은 실패 원문1건을 TEMP에서 재생했다. 운영 원장 변경·collector/서버 재시작은 하지 않았다. 자동매매 탭 개편은 §18 승인 대기 상태다.

## 20. 09-10 전환 지연 최적화·TradingView 위치 정정

최신 캡처 지시가 §19의 TV전체폭보다 우선한다. TradingView는 왼쪽 실시간 관찰차트와 같은 열 안에 바로 이어서 넣으며 기본 펼침·높이420px/모바일340px를 유지한다. 구조/단기/RSI3열은 유지한다.

브리핑은 자료 수신과 렌더를 분리한다. 탭 이동 시 최근 snapshot을 바로 표시하고, 자료원별 완료를 프레임 단위로 모아 갱신한다. 고래/성과 응답 지연이 지표·뉴스·시장을 막지 않는다. 일반 이동/폴링은 진행 중 작업을 공유하며 완료10초 이내 재이동은 재요청하지 않는다. 명시적 다시시도는 새 요청을 만들며 sequence로 구응답 덮어쓰기를 막는다. 요청20초 초과는 실패 표시, 수신 중에는 갱신 중 표기. 원천 시각과 손익 기준은 변경하지 않는다.

자동매매 내부 전환은 선택한 하위 탭만 불러온다. 전략/성과 이동 중 운영의 포지션·저널·로그·졸업 데이터를 재요청하지 않는다. 일반 GET은 진행 중인 동일 URL만 공유하고 Response를 복제해 소비자 간 본문 소비 충돌을 막는다. 완료 응답을 전역 캐시로 보관하거나 POST 조작을 합치지 않는다. 상태7초 폴링과 페이지 폴링의 중복 status 요청을 제거한다. 관찰 재방문은 차트 DOM과 TradingView 인스턴스를 유지한다.

동일 오프라인 지연 조건(고래·성과1500ms)에서 탭표시1846→41ms, 전략/성과4회 이동의 운영요청4→0, 일반동시갱신 중복6→0, 관찰DOM재사용 확인. 이는 이미 열린 브리핑의 전환 시험이며 운영 cold boot 수치가 아니다.

## 21. 09-10 지표 예측·실제 LLM 운영 반영

§19의 코드/격리검증 이후 대표님이 재시작과 실제 수집을 승인했다. 활성 화면은 지표별 공식 역사 6종, 기본3년/300px 차트, 결측 월 분리, 가장 가까운 발표를 표시한다. 설문 예상·Cleveland Fed 동일 대상월 나우캐스트·통계 예측을 분리하며 공식 예측선에 다른 모델의 오차 범위를 붙이지 않는다. 통계 모델은 학습·모델 선택·오차 검증을 시계열 순으로 분리하고 현 수집 vintage의 한계를 표시한다.

인물/고래는 보존된 원문의 근거 검증을 유지하되 유효한 날짜 번역/시간 정밀도 생략을 허용한다. 현재 모집단의 규모 상위2자산·최신 뉴스/인물·오래 기다린 자료에 첫 호출을 배분하며 관측 이력·모집단·범위를 함께 전달한다. 직전 해석을 표시할 때는 시각과 이전 자료 기준임을 드러낸다. 같은 직렬lane에서 콘텐츠는5분마다 최대5호출, 전체 브리핑/관리shadow/회고는 기존30분 주기를 영속receipt로 유지한다. 원천 지연이나 모델 실패까지5분 이내 완료를 보장하지 않는다.

운영 수집 6종5,306개월, Desk 재시작 후 봇 별도 PID/ON/KILL 해제 유지. 실제 macro 화면의 9월11일 일정·8월 설문3.4/연은3.38/통계3.36 구분을 검증했다. 달력 공식 일정 대조는 UNRECONCILED 상태로 별개다. 세부 검증·운영 LLM 결과는 [세션 증거](../pipeline/results/session_20260910_macro_forecast_live_interpretation.md)가 소유한다. 자동매매 §18 제안은 여전히 승인 전이다.


## 22. 09-11 운영 6개 포지션·선택 상세 — 승인 구현

대표님 승인: 운영/분석/전략 탭 내용 채택. 운영은 상단 손익 요약 아래 왼쪽 보유 포지션 전부, 오른쪽 선택 포지션의 진입 이유·시나리오 하나. 보유 목록 내부 스크롤을 없애고 기본 6슬롯을 미리 배치한다.

- 데스크톱 왼쪽2열×3행: 심볼/방향/배율, 수량/추정 진입증거금, 평가손익/ROE, 1·2차 계획 밴드, 현재SL/TP. 폰트·수치 정렬과 얇은 선을 사용하며 과한 중첩 박스를 만들지 않는다. 빈 슬롯은 미보유로 유지한다. 6개 초과가 들어오면 예외를 표시하고 실제 보유분을 숨기지 않는다.
- 선택 identity는 position_id. 같은 심볼 복수 포지션을 합치지 않는다. 갱신 중 선택 유지, 선택 포지션 종료 시 남은 포지션으로 이동. 늦은 다른 상세 응답은 선택 화면을 덮지 못한다. 키보드 Enter/Space·선택 상태·모바일 읽기 순서를 보존한다.
- 우측은 기존 /api/trade/journal?position_id 의 원래 진입 원장: thesis.claim/조건/expected_path/disqualifiers, trigger/entry_band/invalidation/targets/risk. 원래 진입과 현재 도면·현재 관리 상태는 구분한다. invalid/legacy/미확인 증거를 확정된 원래 진입 사유로 포장하지 않는다.
- 생산자→소비자: crypto_reader._attach_position_plans → trade API 화이트리스트에 plan/plan_reason/plan_source/queue_state/live_tp_note 보존 → 활성 shell. 증거금은 잔량×평단÷진입 레버리지 추정, 현재 실제 담보금이 아니다. 손익/ROE는 기존 reader 값과 비용 제외 기준 유지. reserve_only는 2차 가격 미정, 현재SL/TP를 도면 가격으로 대신하지 않는다.
- 분석에는 기존 성과·비용·KST일별·깔때기/결정 자료를 옮긴다. 기존 전략 API/로스터 재사용. 분석·전략 이동으로 운영 요청을 불필요하게 재발행하지 않는다. 새로운 분석 알고리즘/주문 경로/설정 변경은 이번 범위가 아니다.

참고 확인: 09-11 designspells·uxsnaps 공개 페이지는 접근됐지만 상세 feed 실검수는 불가해 latest check unavailable. catalog 결과의 과장된 empty-state/animation 표본은 이 운영 화면에 no applicable reference로 채택하지 않았다. 기존 프로젝트 각진 표면과 master-detail 패턴을 우선한다. LIVE-APG-BUTTON(https://www.w3.org/WAI/ARIA/apg/patterns/button/)에서 선택 버튼의 Enter/Space와 aria-pressed만 차용하며 갤러리의 외형은 복제하지 않는다.


<a id="desk-image-20260911"></a>
## 23. 09-11 이미지·DOCX 기반 실데이터 Desk 실행 계약

상태: 다음 세션 구현 계획. 원문 `session_20260911_desk_scenario_exposure_bundle/source.docx`,
참조 `reference.png`, 문단 추출 `source_extract.md`는 `pipeline/results/` 아래 같은 bundle에 보존한다.
중앙 `PLAN.md#desk-exposure-goal` DX07과 DOCX §11/부록 C를 연결한다.

**사용 장면:** 대표님이 한 심볼의 현재 방향·반증·트리거와 보유 노출을 함께 비교하고,
판단이 바뀐 이유와 원천 데이터까지 같은 시점으로 내려가 확인한다. 이미지는 다크 색감·밀도·배치의 기준이며
그 안의 가격·확률·고래 잔고·기관 이름은 실제 데이터가 아니다.

### 현재 실행 파일과 재사용 경계

- 실제 shell은 `scripts/ops/desk/shell.html`의 인라인 `<script>`(1388), `loadWatch`(4307), `fillWatch`(4518),
  `loadTrade`(3186)다. `scripts/ops/crypto_desk.py:1608`이 이를 제공한다.
  `_desk_ui_source_bundle()`(:1623)은 **정적 테스트용**으로 별도 JS를 합치므로 그 문자열에 함수가 있다는 사실만으로
  브라우저 실행을 증명할 수 없다. 작업 전 실제 `<script src>`/요청 목록으로 활성 구현을 다시 확인한다.
- `charts.js`/`opportunity.js`/`workbench.js`에는 재사용할 구현이 있지만 현재 shell과 병렬로 수정하지 않는다.
  기존 인라인 경로에 필요한 변경을 먼저 적용한다. 모듈로 옮기는 경우 실제 script 연결과 중복 정의 제거를
  같은 변경으로 완료하고 `tests/test_desk_route_contract.py`·실 DOM에서 증명한다.
- API는 `/api/observe`, `/api/trade`, `/api/briefing`, `/api/hyperliquid/cohort`,
  `/api/hyperliquid/history`와 기존 시계열/원천 조회를 확장한다. 브라우저에서 vendor 키나 수집기를 소유하지 않는다.
  `scripts/ops/desk_data.py`, `dashboard/crypto_reader.py`, `dashboard/desk_interpretation.py`가 실제 원장을 읽는다.
- §22의 포지션6슬롯·position_id 선택·원래 진입근거·모바일·분석 탭 기능을 보존하며,
  새 Campaign은 상세 관계와 노출 집계로 추가한다. 같은 심볼 여러 position을 한 카드로 잘못 합치지 않는다.

### 관찰 페이지 배치

| 영역 | 표시 내용 | 데이터/상호작용 계약 |
|---|---|---|
| 공통 shell | 접이식 좌측5페이지, paper/bot/kill/position 상태, 시계 | 기존 안전 상태·라우트·선택 보존; 실패 시 '정상'으로 치환 금지 |
| 상단 시세 | 심볼/venue/TF, 가격·24h 고저·거래량·OI·funding·basis·신선도 | 각 단위·현재값 기준시각 표시; 24h와 KST당일 구별 |
| 1행3열 | 현재 Trend/Reversal·근거 비중 / Evidence Scoreboard·Counter-Evidence / 동시 시나리오 | 한 as_of/evidence digest. 가중치≠확률; 트리거·무효화·목표·RR의 미산출 상태 노출 |
| 2행 | 큰 candle/volume/구조가격 차트 + 우측 microstructure | 시간축/심볼 동기화; OBI·CVD·aggressor·spread·depth의 source·window·단위 표시 |
| 변화 행 | Evidence Change Timeline·Target vs Current Exposure | 이벤트별 원인→원천 근거 링크. 목표/체결/체결가능 잔량을 같은 단위로 비교 |
| 원천 표 | source/value/meaning/interpretation/direction/status | 설명 열은 실제 fact와 별개. 정렬·상세보기·실패/부분 coverage를 유지 |
| 시계열4칸 | 추정 청산 heatmap / OI·funding·basis / 거래소·stablecoin flow / 고래·코호트 변화 | 공통 시간 선택, 독립 Y단위. 청산 snapshot/호가 heatmap을 추정 청산으로 바꾸지 않음 |
| 하단 | 뉴스·이벤트, MTF 역할표, 레짐/전환, 관측 체크, source health, AI 해석, 자동매매 연결 | published/received/as_of/generated 시간 분리; 체크리스트는 실제 확인된 조건만 선택됨 |

1440×900와 1920×1080에서 시세·판단·시나리오·차트가 먼저 보이게 높이를 배분한다.
이미지 전체를 한 화면에 억지로 압축하지 않는다. 기본 본문12~13px 수준에서 실제 확대/가독성을 확인하며
단순 font 축소로 밀도를 채우지 않는다. narrow viewport는 판단→시나리오→차트→반증→원천 순으로 재배치한다.
375/320px의 표는 의미 있는 열을 고정하고 필요한 표 내부 수평 스크롤을 허용하되 페이지 overflow는 막는다.

### 다섯 페이지의 추가 계약

| 페이지 | 즉시 판단 | 상세 근거/검증 |
|---|---|---|
| 브리핑 | 시장·이벤트·보유 위험·오늘 순손익 | 현재 source health, 고래/flow는 관련 시장 근거 옆; 심볼→관찰 이동 |
| 관찰 | 두 축·동시 시나리오·트리거/무효화 | 위 배치, 근거/반증/변화/원천·AI source digest |
| 자동매매 | 기존 보유6슬롯·선택 상세 + Campaign state/목표대비 실제노출/예산 | Layer 역할·진입/부분청산/re-add/hedge·blocked add reason·주문/예약 상태·실제 비용 |
| 백테스트 | 조건·실행 상태·결과 증거 수준 | regime/scenario/family/layer 지표·비교·보정·cost/MC·hash/coverage; 기존 날짜/holdout 계약 |
| 자가발전 | drift·실패원인·실험 후보·승격 상태 | 동일 fact 반복 계수 금지, 실험/귀속/개선 로그; 자동 정책 변경을 LLM 산문으로 실행하지 않음 |

### 구현 단계·검증

- [ ] 1. `impeccable`로 현재 source와 참조 이미지를 보고 활성 경로·5페이지 inventory·누락 상태를 고정한다.
  provider fixture와 실제 긴 evidence/0·1·여러 position으로 레이아웃을 먼저 검증한다.
- [ ] 2. shell의 grid/표/차트/반응형을 재배치한다. 모든 panel은 symbol/venue/TF/as_of 변경 세대를 검증한다.
  poll 중 선택·포커스·접힘·읽던 위치 보존, 이전 응답이 새 심볼을 덮지 않음.
- [ ] 3. DX01 원천 identity/coverage를 price chart·heatmap·고래/flow tooltip과 legend에 연결한다.
  sparse heatmap의 빈 cell은 0과 다르게 렌더, 잘못된 index/순서/단위·권한 없음은 명시한다.
- [ ] 4. DX02/03 근거·반증·가설 이동과 DX04~06 캠페인/목표/예약/차단 이유를 저장된 값으로 연결한다.
  LLM은 근거 ID가 검증된 설명만 제공하고 주문 명령/예측 확률을 만들어 넣지 않는다.
- [ ] 5. 5페이지×1440/1920/375/320, 200% 확대, 키보드·포커스, 로딩/빈값/오류/stale/권한없음,
  심볼전환·poll·부분체결·캠페인 종료·6초과 포지션으로 검증한다. 25패널 단위 숫자를 완료 지표로 삼지 않는다.
- [ ] 6. 실제 렌더 screenshot, network/API payload digest, console/pageerror, key 노출0,
  legend·단위·시점·선택 유지의 assertion을 함께 보존한다. fixture와 실데이터 검증을 구분한다.

기존 오프라인 명령(서버·운영 collector를 기동하지 않는 하니스부터):
```powershell
node tests/desk_chart_harness.mjs
node tests/desk_navigation_harness.cjs
.venv/Scripts/python.exe -m pytest -q tests/test_crypto_desk.py tests/test_desk_direction_axes.py tests/test_desk_historical_series.py tests/test_desk_interpretation.py tests/test_desk_time_axis.py tests/test_desk_route_contract.py
```
브라우저 하니스의 `http://127.0.0.1:9103` 전제/POST 동작을 실행 전 확인하고 필요하면 격리 fixture origin으로
교체한다. dormant module 하니스 통과는 활성 UI 검증 수에 포함하지 않는다. 새 UI 반례는
`tests/desk_navigation_harness.cjs`와 `tests/desk_chart_harness.mjs`에 추가하며 실제 실행 함수에 도달해야 한다.

### 채택·수정·기각

이미지의 다크 밀도/판단→근거→원천 순서와 DOCX의 반증·변화·노출·캠페인은 채택한다.
이미지의 롱36%/신뢰도67%, 특정 청산가/고래잔고를 실제값으로 복제하는 것은 기각한다.
모든 source를 화면 GET마다 새로 수집하는 대안은 공급 속도·시점 정합성을 깨므로 기각한다.
다중 카드 대신 모든 자료를 한 표로 합치는 대안은 가격 시간축·시나리오 행동·원천 표의 서로 다른 비교를
분리하기 어려워 기각한다. 표는 비교 지표, 차트는 시간 변화, 선택 상세는 개별 캠페인에 사용한다.
