---
type: design
status: active
updated: 2026-09-10
tags: [crypto, v2-rebuild, desk, s16]
---

# Desk v2 (S16) — 정보구조와 구현 계약

> 권위: [DESIGN_V2_REBUILD.md](DESIGN_V2_REBUILD.md) §9(5화면)·§11 S16 행·§15(판정 반영)·§15.4(R4 리스크 수학).
> 현행 화면 계약은 **§10**이다. §0~9는 설계·이전 구현 이력이며, 화면명·배치는 §10이 대체한다.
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
