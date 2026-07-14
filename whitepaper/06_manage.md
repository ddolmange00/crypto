# 06 포지션 관리 (Position Management)

> **답하는 질문:** 보유 포지션을 5초 주기 모니터가 무엇을·언제·왜 하는가 — 청산 판정의 우선순위 체인, TP/SL 갱신·트레일 규칙, 부분청산·승격(사이즈 증가 시 리스크 재검증 되먹임), LLM 관리 제안의 역할과 결정론 가드. flow 대응 = 09_manage.
>
> **불변식(재설계에서도 위반 금지):** ①실거래 절대 차단 ②kill_switch 우회 금지(exit 차단 계약 포함) ③주문 단일경로(`submit_order_with_risk_gate`) ④사이즈 증가는 반드시 리스크 게이트 재통과 ⑤SL = no-retreat ratchet(절대 안 넓힘).

---

## Part 1 — 기존 매매 시스템

### 1-0. 관리 루프의 위치와 골격

포지션 관리는 진입(04_entry)이 끝난 뒤 시작되어 청산까지 지속되는 별도 배경 스레드다.

- **스레드 기동:** `bot.py:643-644` 가 `position-monitor` 데몬 스레드를 띄우고 `bot_app/loops.py:1239 _monitor_loop(interval_seconds)` 을 돈다. 주기 = `settings.monitor_interval_seconds` **기본 5초**(`config/settings.py:118`, env `MONITOR_INTERVAL_SECONDS`, `config/settings.py:556`).
- **매 틱 실행 순서(`bot_app/loops.py`):**
  1. mark price·ATR·trend·vol_state·MSS·closed_close·candles·news_verdict·divergence 상태를 심볼별로 수집.
  2. `monitor.check_and_act(...)` 호출(`bot_app/loops.py:1505-1518`) — **정적 룰 출구머신**(이 문서 Part 1의 본체).
  3. `check_and_act` 로 flat 된 심볼의 leg2(resting/working)를 즉시 취소(`bot_app/loops.py:1528-1530`, 마틴게일 고아 fill 차단).
  4. paper resting LIMIT cross-check(`:1538-1549`).
  5. 상태 변화 시 즉시 디스크 영속(`broker._save_positions_to_disk()`, `:1556-1560`).
  6. **AI-Native LLM 관리 hook**(`:1571-1679`) — 정적 룰 *뒤*에서 LLM 동적 제안 보충(1-9절).

즉 관리 알파는 **두 층**이다: (a) 결정론 출구머신 `PositionMonitor.check_and_act` — 매 틱 엄격 우선순위로 SL/TP/트레일/타임스톱/승격/불타기를 집행, (b) 그 위에 얹히는 LLM proposer + 결정론 가드. 두 층 모두 **청산 = `reduce_only` 주문, 증액 = 리스크 게이트 재통과, 직접 broker 금지**의 계약을 공유한다.

`PositionMonitor` 클래스 = `engine/manage/manage/position_monitor.py:215`. `__init__(broker, settings, risk_engine, on_sl_hit, notifier, trade_logger)`(`:218`). `check_and_act` = `:265`(약 1300줄의 단일 메서드).

**범위 선언(이 문서가 다루지 않는 것)**: 이 06_manage 는 **런타임 관리 루프(check_and_act)**만 다룬다. **부팅 시 보호 SL 재무장(boot protective re-arm)**과 **resting leg2 revalidation**(재시작 후 거래소 native STOP 재설치·leg2 재검증)은 **08_risk(리스크·부팅 경로) 담당**이다. ⚠️ 관리 로직을 재구현·리팩터할 때 이 경계를 넘어 boot re-arm 을 06 으로 끌어오면 **재시작 직후 거래소 native STOP 이 재무장되지 않은 공백**(포지션이 SL 없이 노출)이 생길 수 있으니, native STOP 재무장 책임은 08 에 두고 06 은 그 결과(이미 무장된 SL)를 소비만 한다.

**⚠️ 문서 vs 코드 드리프트:** `flow_V2/SYSTEM_FLOW_MAP.md`(44-45, 66행)와 `flow_V2/_legacy_from_flow/09_manage/structure.md §3`(23-32행)의 출구 우선순위 서술은 2026-07-04 시점이라, 이후 두 차례의 "손익비대칭 수술"(`31bb98b` 2026-07-08, `6edbf69` 2026-07-09)이 삽입한 EARLY_LOSS_CUT·W2 이익러너 부분전환·불타기 default-ON 을 반영하지 못한다. **아래 우선순위 체인은 실코드(`position_monitor.py` 현재)를 전수 정독해 재구성한 것**이며, flow 문서보다 이 Part 1이 최신이다.

---

### 1-1. `check_and_act` 판정 체인 (전수 · 순서대로)

`check_and_act(mark_prices, atr_by_symbol, trend_by_symbol, divergence_state_by_symbol, vol_state_by_symbol, mss_4h_by_symbol, closed_close_by_symbol, candles_by_symbol, news_verdict)`(`:265-276`). 반환 = 집행 액션 설명 리스트(텔레그램 알림용).

#### 루프 진입 전 — 유령 포지션 정합 (`:321-350`)
`broker.reconcile_runtime()` 로 거래소에서 이미 청산된 유령 포지션을 감지·제거해 reduce-only 재발사 무한루프를 차단한다. 배경 reconciler(`CRYPTO_BG_RECONCILE_ENABLED` 기본 ON)가 켜지면 monitor 는 캐시만 읽어(`allow_fetch=False`) SL/TP hot path 가 REST 429 sleep 에 막히지 않게 한다. 드롭된 심볼은 `_notify_external_close`(추정 청산가·실현손익, 1회 알림) + `_account_external_close`(userTrades SSOT 회계, 루프 끝에서 일괄). 거래소 native STOP(disaster_stop)·외부·수동 청산이 `_close_full` 을 안 거치는 침묵 갭을 봉합한다.

이후 `for symbol, position in self._broker.positions.items()`(`:352`)로 심볼별 판정. 각 반복은 `try/except`로 격리(`:1542-1551`) — 한 포지션의 결함이 같은 틱 다른 포지션의 SL/TP 집행을 막지 않는다(예외 시 그 틱만 skip, 다음 틱 재시도 = anti-trapping).

**공통 전처리(`:354-469`):** `stop_loss` None 이면 관리 skip(`:354-360`); mark None/≤0 skip(`:362-364`); `is_long`·`hold_minutes`(`:436-439`)·`unrealized_pnl_pct`(`:442-448`) 산출; MFE/MAE 갱신(`:452-460`, divergent tick freeze 시 skip); 관리액션 join 키 캡처(`:464-469`).

아래는 **집행 우선순위 순서**다. `continue`가 붙은 단계는 그 틱의 나머지 관리를 종료한다.

| # | 단계 | 조건·임계 | 동작 | 근거 file:line |
|---|---|---|---|---|
| 1 | **MAX_LOSS_R 백스톱** | `compute_r_multiple ≤ −cap`, cap 기본 **2.5R**(env `CRYPTO_MAX_LOSS_R_CAP`) | `_close_full(protective_sl=True)` → continue. **should_block_exit 위**(ALL_BLOCK 에서도 발화, F3 carve-out 으로 risk gate 면제) | `:366-383`, cap `:107-116` |
| 2 | **ALL_BLOCK 킬스위치** | `should_block_exit()` True | 자동청산 차단. 단 `protective_exit_carveout_enabled()` ON 이고 SL 이 실제 breach 됐으면 **보호 SL 만** 발화(파산선 사수, `protective_sl=True`). 그 외 관리·TP·신규진입 전부 차단 → continue | `:386-409` |
| 3 | **would_thesis_exit observe** | `invalidated_by_scenario`(4H MSS flip 반대 OR 종가 구조이탈), mark 폴백 허용 | **기록만**(journal, dedup). 실청산 안 함 | `:471-527` |
| 4 | **⑤-S4 thesis 무효화 청산(enforce)** | `_wte_enforce` = 종가확인 필수(`require_closed_close=True`, wick 과발화 차단) | `_close_full("THESIS_INVALIDATED")` → continue. reduce_only+risk gate. **마틴게일 차단점** | `:529-543` |
| 5 | **⑤-S5 구조 SL backstop** | `structural_invalidation ∓ buffer×ATR`, buffer 기본 **0.5×ATR**(env `CRYPTO_STRUCTURAL_SL_BUFFER_ATR`) | `set_stop_loss`(no-retreat) — SL **좌표만** 이동(주문 발주 아님). intrabar catastrophe backstop. S4 직후·SL-hit 前 | `:545-570`, buffer `:66-75` |
| 6 | **TIME_STOP due 판정** | max_hold 산출(집행은 아님) | triple_barrier + adaptive extension + vol_state 적응 + fill grace. `time_stop_due` 만 세팅 | `:572-650` (1-2절 상술) |
| 7 | **MFE peak 갱신** | `max_favorable_r = max(prev, fav_r)` | giveback·early_loss_cut·재시작 보존용 | `:651-659` |
| 8 | **would_manage_route observe** | archetype 라우팅 | **기록만** | `:661-715` |
| 9 | **tp_downward(TP 하향)** | EXHAUSTION(추세죽음 OR peak 대비 giveback 큼), `fav_r ≥ lock_min_r`(기본 1.0R) | TP1/TP2 를 mark 쪽으로 당김(조기익절). RUNNER 금지. SL geometry 가드 | `:717-749` (1-4절) |
| 10 | **_sl_hit_now 선계산** | side별 mark vs stop_loss | 아래 SL 블록과 공유(정합) | `:751-755` |
| 11 | **MFE-path observe** | throttle 기록 | classify_runner_state 등 | `:757-796` |
| 12 | **TIME_STOP LLM defer** | due AND not sl_hit | LLM exit sanity REJECT 시 1 cycle 지연 | `:798-807` (1-9절) |
| 13 | **L1 EARLY_LOSS_CUT** | hold≥10min AND peak<0.1R AND TP1 미체결 AND 현재 fav_r≤0 | `_close_full("EARLY_LOSS_CUT")` → continue. 손실 조기 salvage | `:809-855` (1-3절) |
| 14 | **BE-R** | `fav_r ≥ trigger`(기본 1.0R, 프로파일별) | SL→entry±fee-aware offset(no-retreat). idempotent | `:857-897` (1-3절) |
| 15 | **BTC fast SL** | BTC 전용 regime ratchet | SL tighten only(주문 X) | `:899-941` |
| 16 | **pre-TP 이익트레일 + trail_defer** | TP1 前, `fav_r ≥ trigger`(swing/day 1.0R, scalp 0.5R). RUNNER 면 defer(skip) | 최근 스윙로우∓ATR버퍼로 SL ratchet(구조 트레일) | `:943-995` (1-5절) |
| 17 | **pre-TP giveback** | TP1 前, peak≥0.5R AND 되돌림(절대 0.3R OR 50%) | SL 을 locked-profit(peak×0.5) 로 ratchet | `:997-1028` (1-5절) |
| 18 | **SL hit 집행** | `_sl_hit_now` | `_close_full(HARD/TRAIL/BE)` → continue. H3 divergent bounded defer | `:1030-1088` |
| 19 | **dynamic TP2 reanchor** | tp1_hit AND partial_tp1_done AND BE-secured AND chandelier ON AND trend intact AND `r≥2.0` | TP2 를 바깥으로만 ratchet(구조목표 S3 우선) | `:1090-1116` (1-4절) |
| 20 | **TP2 집행** | tp1_hit AND mark≥TP2 | `_close_full("TP2_HIT")` → continue | `:1118-1152` |
| 21 | **TIME_STOP 집행** | `time_stop_due` | W2: 이익러너면 부분익절+SL→BE+트레일, 아니면 전량컷 → continue | `:1154-1252` (1-2절) |
| 22 | **TP1 부분익절** | not tp1_hit AND mark≥TP1 | 부분청산(scalp 50%/swing 33%)+SL→BE atomic → continue | `:1254-1377` (1-4절) |
| 23 | **SCALP/DAY→SWING 승격** | check_promotion 통과 | SL/TP 재계산(no-retreat SL·secure floor) → continue | `:1379-1426` (1-6절) |
| 24 | **불타기(pyramiding)** | evaluate_addon 통과(4조건) | 동방향 add-on(risk gate 재통과) | `:1428-1514` (1-7절) |
| 25 | **Chandelier 트레일** | tp1_hit AND ATR 가용 | recent_extreme−ATR×mult 로 SL ratchet | `:1516-1541` (1-5절) |

핵심 설계 규율(대표님, structure.md §3): **불타기 = 되돌림 트리거**(1% 이익방향 아님) · **승격 손절 = 익절분 방어+구조**(본절 당김 아님) · **축소 = 즉시** · **단타↔스윙 양방향 전환**.

---

### 1-2. 타임스톱 — Triple Barrier + 적응형 연장 + vol_state

**Triple Barrier**(`triple_barrier.py`, Lopez de Prado 2018). env `CRYPTO_TRIPLE_BARRIER_ENABLED` 기본 **ON**(`:68-69`).

- **스타일별 max_hold**(분): scalp **60**(`CRYPTO_MAX_HOLD_SCALP_MIN`), day **240**(`CRYPTO_MAX_HOLD_DAY_MIN`), swing **1440**(`CRYPTO_MAX_HOLD_SWING_MIN`) — `get_max_hold_minutes`(`:246-260`).
- **엔진별 세분**(`CRYPTO_TB_PER_ENGINE_ENABLED` 기본 ON, `:72-74`): Scalp1m **2**, Scalp3m **10**, Day5m **20**, Day15m **60**(`_PER_ENGINE_DEFAULTS`, `:41-46`). 매핑 실패 시 스타일 폴백.
- **IMP-289 입증 확장**(`CRYPTO_TB_EXTEND_ON_PROOF` 기본 ON): SWING 이 native(짧은) horizon 으로 시작하되 tp1_hit / promoted_at / `fav_r ≥ CRYPTO_TB_PROOF_R`(0.5R) 로 입증되면 swing horizon 으로 확장(`resolve_max_hold`, `:166-192`).
- **fill grace**(`CRYPTO_TB_FILL_GRACE_ENABLED` 기본 ON): 체결 후 `CRYPTO_TB_FILL_GRACE_MIN`(기본 **3분**, 상한 60) 미만이면 TIME_STOP 유예(`within_fill_grace`, `:99-112`).

**적응형 시간제한(RUNNER 연장)**(`adaptive_time_stop.py`). env `CRYPTO_ADAPTIVE_TIME_STOP_ENABLED` 기본 **ON**(`:22-27`).
- **RUNNER 판정** = `trend_aligned AND favorable_r ≥ proof_r(0.5) AND (peak − fav) ≤ giveback_cap(0.5)`(env `CRYPTO_ATS_PROOF_R`/`CRYPTO_ATS_GIVEBACK_R`, `:161-162`).
- RUNNER 이면 native → **엔진별 연장 cap** 까지 연장. cap 테이블(`_ENGINE_EXTEND_CAP`, `:54-83`): 추세형(Breakdown/TrendPullback/MomentumBurst/Donchian/SessionRange **240**, VWAPReclaim 180), 진짜 스윙(MTFConfluenceSwing/Day15m **1440**), 초단타(Scalp1m/3m **0**=연장금지), 역추세/평균회귀(CounterScalp/ScalpRevert/Keltner/Funding 등 **0**). 미등재 엔진 = **0**(allowlist only).
- **W1 scalp 러너 연장 복원**(`CRYPTO_SCALP_RUNNER_EXTEND_ENABLED` 기본 ON, `:30-35`): S4-b style-0 clamp 이 scalp 스타일의 추세엔진(Breakdown 등) 연장을 항상 0으로 죽이던 dead-code 를 봉합 — scalp-runner 연장상한 = 그 엔진 native cap(초단타 Scalp1m 은 여전히 cap 0 유지).
- peak 미상(`max_favorable_r=None`)이면 연장 보류(`unknown_peak`, 가짜 RUNNER 방지, `:177-178`).

**vol_state max_hold 적응**(`apply_vol_state_to_max_hold`, `:212-243`). env `CRYPTO_EXIT_VOL_MAXHOLD_ENABLED` 기본 ON(**downside-only** = panic/elevated 단축만; calm 연장은 `CRYPTO_EXIT_VOL_MAXHOLD_LENGTHEN_ENABLED` + 엔진캡 min 합성 시에만).

**TIME_STOP 집행(W2 이익러너 부분전환)**(`:1154-1252`): `time_stop_due` 이고 —
- **이익러너**(`CRYPTO_TIMESTOP_PROFIT_PARTIAL_ENABLED` 기본 ON, `fav_r > be_offset_r floor` AND not tp1_hit): 전량컷 대신 **부분익절**(TP1 partial SSOT 비율 재사용: swing `swing_tp1_qty_pct`=0.33, 그 외 `scalp_tp1_qty_pct`=0.50) + **SL→BE ratchet** + 잔량은 트레일에 이양. 포지션당 1회(`time_stop_partial_done` 영속 필드, F1). continue.
  - **F2 하한**: 게이트 하한 = `be_offset_r(position)`(BE offset 의 R 환산). fav_r 이 이 값 미만이면 BE ratchet SL 이 현재가 너머 → 즉시 스톱아웃(잔량이 SL 라벨로 오염) → 이 구간은 기존 전량컷 유지(`:1170-1184`).
- **손실 중**(`fav_r ≤ 0`) 또는 플래그 OFF: **전량 시간컷**(`_close_full("TIME_STOP")`, 거동 불변 — 손실측 방치 금지). continue.

---

### 1-3. 손실측 관리 — MAX_LOSS_R · EARLY_LOSS_CUT · BE-R

**MAX_LOSS_R 백스톱**(`:366-383`): SL 가격과 **독립**한 절대 R-cap. `compute_r_multiple(position, mark) ≤ −2.5R`(기본, env `CRYPTO_MAX_LOSS_R_CAP`)이면 강제 protective 청산. **`should_block_exit()` 위**에 있어 ALL_BLOCK 에서도 발화(`protective_sl=True` → F3 carve-out 으로 risk gate 면제) = 파산선 사수.

**L1 EARLY_LOSS_CUT**(`early_loss_cut.py` + `:809-855`). 2026-07-08 "손익비대칭 수술" 신설(`31bb98b`). env `CRYPTO_EARLY_LOSS_CUT_ENABLED` 기본 **ON**.
- **발동 조건(전부 AND)**: not tp1_hit AND `peak_favorable_r < 0.1R`(env `CRYPTO_EARLY_LOSS_CUT_PEAK_R`) AND `hold_minutes ≥ 10`(env `..._MIN_HOLD_MIN`) AND `current_favorable_r ≤ 0`(`should_early_loss_cut`, `:50-91`).
- **데이터 근거**(mfe_path 73포지션 캘리브레이션): "진입 10분까지 peak favorable_r < 0.1R → 컷"이 순EV **+0.243R/트리거**(n=24: 패자 20을 −1.05R 전 ~−0.24R 서 salvage, 오컷 승자 4 비용 상회). X≥0.2R 은 순EV 음수라 금지.
- 삽입점 = BE-R **직전**·SL/TIME_STOP **前**(`not _sl_hit_now`·`not _freeze` 가드로 SL 라벨 오염·divergent 재량컷 방지).
- **⚠️ peak-feed 의존성(§3-J)**: 입력 peak/current favorable_r 는 monitor 가 `_tb.is_enabled()`(기본 ON) 블록 안에서만 산출 → triple_barrier OFF 면 peak=None → 항상 False(컷 안 함). giveback/W2 도 동일 커플링 공유(기존 구조).

**BE-R(break-even ratchet)**(`breakeven_r.py` + `:857-897`). env `CRYPTO_BREAKEVEN_R_ENABLED` 기본 ON(`:66-69`).
- **트리거**: `compute_r_multiple ≥ trigger`, 기본 **1.0R**(env `CRYPTO_BREAKEVEN_R_MULTIPLE`). 진입유형별 프로파일(`resolve_be_trigger_r`): 추세형 늦은 BE 1.0R / scalp·역추세 빠른 BE — **W3 수술로 scalp 0.4→0.8R 상향**(소폭눌림 러너킬 방지).
- **fee-aware offset**(`CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED` 기본 ON): SL 을 exact entry 가 아니라 `entry ± max(fee_offset, r_offset)` 로. `fee_offset = round_trip_cost_pct × entry × mult`(왕복 taker fee+slippage 커버), `r_offset = CRYPTO_BREAKEVEN_BUFFER_R(0.2) × initial_risk_dist`. "한 틱 본절로스"(wick+왕복fee → breakeven 이 소손실) 방지(`compute_be_offset`, `:144-163`).
- **no-retreat**: `ratchet_breakeven_stop`(`:203-224`) = 롱 SL 상향만·숏 하향만. `be_moved_by_r` idempotency flag.

---

### 1-4. 익절측 — tp_downward · dynamic TP2 reanchor · TP1/TP2 집행

**tp_downward(EXHAUSTION TP 하향)**(`tp_downward.py` + `:717-749`). env `CRYPTO_TP_DOWNWARD_ENABLED` 기본 **ON**.
- **조건**: `fav_r ≥ lock_min_r`(1.0R, env `CRYPTO_TP_DOWN_LOCK_MIN_R`) AND EXHAUSTION(추세 미정렬 OR peak 대비 giveback > `giveback_cap` 0.5R). **RUNNER**(`trend_aligned AND giveback ≤ cap`)이면 no-op(승자컷 방지).
- **동작**: TP1/TP2 를 `mark ± atr×0.5`(env `CRYPTO_TP_DOWN_ATR_MULT`)로 당김. 현재가 안쪽 금지(즉시청산성 차단) + **SL geometry 가드**(ratchet-SL 너머 손실측 TP 차단, Codex 적발 S2, `:94-103`).

**dynamic TP2 reanchor**(`dynamic_tp_reanchor.py` + `:1090-1116`). env `CRYPTO_DYNAMIC_TP2_REANCHOR_ENABLED` 기본 **ON**.
- **게이팅(전부)**: mode ∈ {binance_virtual, paper}(실거래 차단) AND tp1_hit AND partial_tp1_done AND **BE-secured**(SL 이 진입가 이상 이익측) AND **Chandelier ON**(보호층 전제) AND `execution_r ≥ 2.0`(env `..._MIN_R`) AND trend intact(롱 bullish/숏 bearish) AND 정적 TP2 가 실제 도전받는 중.
- **동작**: `offset = clamp(atr×1.5, risk×0.25, risk×1.25)`. TP2 를 **바깥으로만** ratchet(현재가 안쪽 이동 절대 금지). **⑤-S3**: `structural_exit_target`(ZoneScenario.tp, S0a carry)이 ATR candidate 보다 바깥이면 그 구조 목표까지 확장(구조 목표 너머 안 감).

**TP2 집행**(`:1118-1152`): tp1_hit AND mark≥TP2(롱) → `_close_full("TP2_HIT")`. H2 거짓익절 차단(divergent+mainnet 미도달 → skip).

**TP1 부분익절**(`:1254-1377`):
- **비율**: swing `swing_tp1_qty_pct`=**0.33**, 그 외(scalp/day) `scalp_tp1_qty_pct`=**0.50**(`config/settings.py:239-240`). DAY 는 의도적으로 scalp 측 0.50 사용(절반확보 후 넓은 트레일 추격).
- **vol_state 적응**(`apply_vol_state_to_partial_pct`, env `CRYPTO_EXIT_VOL_PARTIAL_ENABLED` 기본 ON): panic 더 잠금/calm 덜. 하드코딩 clamp [0.10, 0.99](전량청산 masquerade 차단).
- **SL→BE atomic**(IMP-367): `ratchet_breakeven_stop` 을 partial *前* 계산해 broker 에 `be_stop_loss` 로 전달 → broker 가 체결 성공 시 lock 안에서 qty/flag(`tp1_hit`, `partial_tp1_done`)와 함께 원자 영속(crash 후 'tp1_hit=True + old SL' 유실 차단). 안전 가드: `tp1_ratio` NaN/≤0 → 0.30, ≥1.0 → 0.99(runner 보존).

---

### 1-5. 트레일 스택 — pre-TP 구조 트레일 · giveback · Chandelier

TP1 도달 여부로 트레일 담당이 갈린다: **TP1 前 = pre-TP 트레일/giveback**, **TP1 後 = Chandelier**.

**pre-TP 이익트레일**(`pre_tp_profit_trail.py` + `:943-995`). env `CRYPTO_PRE_TP_PROFIT_TRAIL_ENABLED` 기본 ON. 매 틱·LLM 무관.
- **트리거**: TP1 前 AND `fav_r ≥ trigger`(swing/day **1.0R** `CRYPTO_PRE_TP_TRAIL_TRIGGER_R_SWING`, scalp **0.5R** `CRYPTO_PRE_TP_TRAIL_TRIGGER_R`).
- **방식(2026-07-08 교체, `6edbf69` B-0)**: 구 `mark ∓ ATR×mult`("팍 쪼임" = 정상 눌림/반등에 winner 조기절단)를 삭제하고 **최근 스윙로우(구조 지지선) ∓ ATR버퍼**로만 끌어올림(`compute_structural_trail_candidate`, 진입 structural_stop 과 동일 SSOT). candles(15m) 미공급/부족 시 no-op(mark-추종 폴백 없음).
- `allow_sl_tighten` 게이트 통과 + ratchet-only(단방향).
- **trail_defer(RUNNER 보류)**(`pre_tp_trail_defer.py`, env `CRYPTO_PRE_TP_TRAIL_DEFER_ENABLED` 기본 ON): 트레일 tighten 直前, RUNNER(`trend_aligned AND fav≥0.5 AND giveback≤0.5`)면 이번 cycle tighten skip(러너 room). 데이터 근거: Day15m swing TRAILING_SL 14/18 이 TP1 전 winner 컷(MFE 1.40%→실현 +0.33%, 청산 후 +0.89% 지속). defer = 보호 tighten 생략(SL 후퇴 아님).

**pre-TP giveback**(`pre_tp_giveback.py` + `:997-1028`). env `CRYPTO_PRE_TP_MFE_GIVEBACK_ENABLED` 기본 ON.
- **트리거**: TP1 前 AND `peak_r ≥ 0.5R`(`CRYPTO_GIVEBACK_TRIGGER_R`) AND 되돌림(절대 `peak−fav ≥ 0.3R` `CRYPTO_GIVEBACK_R` OR 비율 `≥ 50%` `CRYPTO_GIVEBACK_FRAC`).
- **동작**: `would_sl = entry ± (peak × keep_fraction 0.5) × risk` 로 SL ratchet. fee-aware 하한(`locked_r < 0.1R` skip). crossed-stop 방지(would_sl 이 현재가 너머면 NONE). no-retreat.
- pre_tp_profit_trail(ATR 거리)이 저변동/range 에서 못 챙기는 중간이익을 peak 대비 되돌림 비율로 포착.

**Chandelier 트레일**(`chandelier_stop.py` + `:1516-1541`). env `CRYPTO_CHANDELIER_ENABLED` 기본 ON.
- **활성**: **tp1_hit 後에만**(TP1 前엔 entry SL 유지). ATR 없으면 no-op.
- **공식**: 롱 SL = `recent_high − atr×mult`(ratchet UP only), 숏 SL = `recent_low + atr×mult`(ratchet DOWN only). mult 기본 **3.0**(`CRYPTO_CHANDELIER_ATR_MULT`).
- **ER 동적 mult**(`6edbf69`): `resolve_dynamic_trail_mult`(candles) — 강추세→와이드/chop→타이트(Kaminski-Lo). candles 부족 시 engine/style dict prior 폴백.
- **vol_state 적응**(D6, `CRYPTO_EXIT_VOL_CHANDELIER_ENABLED` 기본 ON): panic wider/calm tighter. ER 동적 mult 적용 시 vol 곱 skip(단일 적응축, curve-fit 방지). 하드코딩 clamp [1.0, 4.0](env-immune fail-open 차단).
- **LLM 동적 mult**(`CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED` 기본 ON): LLM TRAIL action 이 setattr 한 `position.trail_atr_mult` 우선(bound clamp).

모든 SL write 는 `update_position_sl_ratchet`(`:174-209`) → `set_stop_loss`(no-retreat lock, `sl_mutation_lock_enabled` 기본 ON) 단일 경로.

---

### 1-6. 승격 (SCALP/DAY → SWING)

`style_manager.py` + `:1379-1426`. "역추세 스캘프가 추세를 내 편으로 전환시키면 스윙으로 키운다"(대표님 시그니처 전략).

**check_promotion 게이트(`:112-163`, 전부 AND)**:
1. 현재 스타일 ∈ {SCALP, DAY}(S4-b: DAY 도 대상). AND tp1_hit=False.
2. `profit_pct ≥ scalp_to_swing_min_profit_pct`(**1.5%**, `config/settings.py:241`).
3. **타점 게이트(E, `6edbf69`)**: `entry_score ≥ promotion_min_score`(env `CRYPTO_PROMOTION_MIN_SCORE`, **기본 0 = 무효**, 대표님이 env 로 상향 예: 70=A급).
4. **추세전환 게이트**(`CRYPTO_PROMOTION_REQUIRE_TREND_FLIP` 기본 ON): trend 가 포지션 방향과 일치(롱 bullish/숏 bearish)해야. trend None → 보류.
5. **최소 R 게이트(IMP-374)**(`CRYPTO_PROMOTION_SECURE_FLOOR_ENABLED` 기본 ON): `execution_r ≥ promotion_floor_min_r`(**0.5R**) — 보호 floor 를 설치할 만큼 R 이 쌓였을 때만.

**promote_to_swing 재계산(`:165-354`)**:
- **geometry**: SWING SL = entry ∓ risk×**1.5**(`_SWING_SL_ATR_MULT`), TP1 = entry ± risk×**1.5**(`_SWING_TP1_RR`), TP2 = entry ± risk×**3.5**(`_SWING_TP2_RR`). risk 기준선 = **initial_stop_loss**(`CRYPTO_PROMOTE_RISK_BASIS_INITIAL` 기본 ON — 숏 TP2 손실영역 버그 수정, 라이브 stop_loss 는 BE/trail 로 이동해 부호반전 위험).
- **loss-side basis 검증**: 기준선이 손실측이 아니면 승격 보류(fail-closed, `:195-212`).
- **SL 안전 클램프**: 즉시청산 방지(롱 SL≥mark → mark×0.99), TP geometry 강제(TP2 가 TP1/mark/entry 너머).
- **⭐ no-retreat 정합(P0)**: SWING SL 은 ×1.5 **넓힘** = SL 후퇴. `set_stop_loss`(no-retreat lock 기본 ON)가 이를 **거부** → 기존 타이트 SL 유지(TP 확대·style 전환·promoted_at 만 적용). "수익 단타를 swing 목표로 끌되 SL 은 타이트 유지".
- **IMP-374 secure floor**: `fav_r ≥ 0.5R` 이면 넓은 SL 대신 **본절 floor**(`compute_be_offset_raw`, BE-R 동일 SSOT)를 set_stop_loss 에 넘김 → 더 타이트하므로 수락 → SL 이 본절로 ratchet(보호 공백 봉합, IMP-359 교훈).
- **IMP-366 scalp TP1 보존**(`CRYPTO_SCALP_PROMOTION_GUARD_MODE` 기본 `observe`): enforce 모드면 승격이 가까운 scalp TP1 을 먼 swing TP1 로 덮지 않고 유지(스캘핑이었다면 먹었을 익절 놓침 방지). default observe = 기록만.

**⚠️ latent coupling(§3-J, structure.md §7 line 79)**: `style_manager.py:288`(구 269)이 `position.trade_style = TradeStyle.SWING` 으로 in-place 덮어씀 → 진입 태그(SCALP) 소실 시 10_learn 성적표가 "SWING 진입"으로 오귀속(실제 SCALP→승격). 진입 태그 보존 + 보유 스타일 별도 필드가 필요(개편 6, 미봉합).

---

### 1-7. 불타기 (Pyramiding / Add-on)

`pyramiding_engine.py` + `:1428-1514`. **default ON**(`CRYPTO_ADDON_ENABLED` 기본 1, 2026-07-09 `6edbf69` [D] 활성 — 구 flag OFF 해제). "수익측 불타기만"(anti-martingale).

**evaluate_addon 게이트(`:119-246`, 순서)**:
1. 같은 방향 확인(반대면 block).
2. **페르소나 정책**(`_POLICY`, `:47-59`): SWING_TREND = max **3 legs**, R triggers `[1.0, 2.0, 3.0]`, qty ratios `[0.5, 0.3, 0.2]`(anti-martingale 테이퍼); SCALP_BURST = max **1 leg**, R `[1.0]`, qty `[0.5]`; **SCALP_REVERT/COUNTER_SCALP = 금지**(키 부재).
3. **persona leg cap**: `pyramid_legs ≥ max_legs` block.
4. **tier authority cap**(`resolve_tier_policy`): `allows_action("ADD_PARTIAL")` + `max_pyramid_legs`(BTC **2**/MAJOR **1**/SMALL **0**, `tier_policy_resolver.py:53-57`).
5. **대표님 4조건 게이트(2026-07-08)**: `news_adverse=True` block(악재면 차단만, positive 요구 아님); `trend_aligned=False` block; `rebound_confirmed=False` block(monitor 전용 트리거, scan 재발화는 None=면제).
6. **R-multiple 트리거**: `execution_r < r_triggers[current_legs]` block(①수익중 조건을 이걸로 강제).
7. tp1_hit / partial_tp1_done 이면 block(감량 국면).
8. **수량**: `qty_ratio = clamp_addon_ratio(policy_ratio)`(tier `max_addon_qty_ratio`: BTC 0.50/MAJOR 0.35/SMALL 0.0), `add_qty = base_qty × qty_ratio`.
9. **총 누적 한도(hard-cap)**: `projected_total > base_qty × 2.0`(`CRYPTO_ADDON_MAX_TOTAL_QTY_MULT`) block.
10. **SL raise(no-retreat)**: 새 SL = 직전 평균진입가(롱 max(SL, entry)/숏 min(SL, entry)) — 추매 후 평단 이동분 반영.

**rebound_confirmed("살짝 꺾였다 반등확인", `:256-291`)**: peak(max_favorable_r) 대비 되돌림 ∈ [0.2R, 1.0R](env `CRYPTO_ADDON_REBOUND_RETRACE_MIN/MAX_R`, 소폭=추세유지) AND 반등 캔들(`detect_reversal_candles`: 해머/도지/인글러핑/모닝스타). cur = execution_r(peak 와 동일 좌표계). triple_barrier OFF 면 peak stale → False(fail-closed).

**집행(`:1459-1514`)**: `_pyramid_policy_qty`(tier 재검, qty cap) → `_pyramid_add`(`:1988-2075`): pending maker/leg2 working 있으면 fail-closed skip; `reduce_only=False` 신규 주문을 **`submit_order_with_risk_gate` 경유**(사이즈 증가 → risk gate 재통과). fill 성공 시 `pyramid_legs++`, SL-raise ratchet, **재영속**(Grok S1: 재시작 전 legs undercount·SL unraised 방지). `merge_addon_entry`(가중평단 회계).

**⚠️ 이원화(감사 S2)**: 구 `style_manager.check_pyramid`(%-profit 트리거)는 **DEPRECATED**(`:356-394`) — 프로덕션 미호출(monitor 는 evaluate_addon 만 사용). 죽은 config `swing_pyramid_pullback_pct`(0.5%, `config/settings.py:244`)는 engine 소비처 0(개편 대상, 되돌림 트리거로 배선 예정).

---

### 1-8. 청산 집행 공통 — 단일 주문 경로 · reduce_only · risk gate

모든 실제 청산·증액은 **하나의 choke point** 를 통과한다.

- **`_close_full`**(`:1594-1657`): `OrderRequest(reduce_only=True, protective_sl_exit=protective_sl, ...)` → `submit_order_with_risk_gate(broker, risk_engine, req, mark)`. fill 성공 시 `record_trade_result`(실현손익) + `_log_exit`(trade_logger) + 텔레그램 알림(closed). `protective_sl=True`(MAX_LOSS_R·ALL_BLOCK 보호SL)만 risk gate 면제(F3 carve-out).
- **`_close_partial`**(`:1882-1936`): `OrderRequest(reduce_only=True, partial_tp1=mark_partial_tp1, be_stop_loss=...)` → 동일 risk gate. IMP-367 원자 영속.
- **`_pyramid_add`**(`:1988-2075`): `reduce_only=False` → 동일 risk gate(**증액도 리스크 재검**).
- 세 경로 모두 `submit_order_with_risk_gate`(`risk_submit.py`) = RiskEngine 평가 후 `submit_order` — **직접 broker 호출 없음**.
- **exit vol_state**(D6): 청산시점 vol_state 를 close 레코드에 관측 패스스루(사이징/실행 무영향).

---

### 1-9. LLM 동적관리 (AI-Native) — proposer + 결정론 가드

정적 룰 출구머신 **뒤**에 얹히는 보충층. `check_and_act` 내부의 `CRYPTO_AI_NATIVE_ENABLED`/`CRYPTO_AINC_POSITION_MGR_HOOK` 참조(`:311-316`)는 **debug 로그 stub**(실제 호출 X). **라이브 배선은 `bot_app/loops.py:1571-1679`**(5초 monitor 루프, `check_and_act` 직후).

**활성 상태 = 기본 ON**: `ai_native_enabled()`(`CRYPTO_AI_NATIVE_ENABLED` 기본 "1"), `position_mgr_hook_enabled()`(`CRYPTO_AINC_POSITION_MGR_HOOK` 기본 "1"), `CRYPTO_AINC_ASYNC_LLM_ENABLED`(기본 "1"=async), `CRYPTO_AINC_GBNF_SCHEMA_ENABLED`(기본 ON), `CRYPTO_AINC_NEWS_CONTEXT_ENABLED`(기본 ON), `CRYPTO_AINC_DRY_RUN`(기본 "0"=live).

**출력 제약(GBNF/JSON schema)**: `.gbnf` 파일 없음 — llama.cpp/Ollama schema-constrained decoding. `_mgmt_schema`(`llm_reviewer.py:102-124`): `action` = **enum(10종 하드제약)**: `HOLD, ADD_PARTIAL, TIGHTEN_SL, TRAIL_LOOSE, TRAIL_TIGHT, PARTIAL_EXIT, FULL_EXIT, EXTEND_HORIZON, DOWNGRADE_HORIZON, HEDGE_SMALL`(`schemas.py:13-24`). `confidence`·`reasoning`·`next_review_in_min`·`risk_flags` + `params`(**free-form** — 액션별 키 상이, 런타임 검증은 서버측). **schema 는 syntax 만 보장, runtime safety 아님**(명시).

**제안 생성(orchestrator.py)**: trigger scoring → `should_call_llm` 게이트 → `dual_review` → `propose_price` 기록. news 주입(snapshot.news 재사용, 무-추가fetch, UNTRUSTED 렌더·url strip). async 큐: `enqueue_position_eval`(queue.Full 드롭) → `pop_ready_proposal`(enqueue-age > max_age 드롭, `opened_at` 불일치 시 드롭).

**staleness / drift 캡(apply 측)**: `CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC` 기본 **15.0s**, `CRYPTO_AINC_PROPOSAL_PRICE_DRIFT_CAP` 기본 **0.005(0.5%)**. `apply_proposal`: HOLD 면제; `current_price≤0` → non-HOLD 드롭; `|apply−propose|/propose > cap` → price_drift 드롭.

**결정론 가드 체인(`ActionExecutor.execute`)** — 실행 前 순서:
1. **kill_switch**(`:282-308`): ADD_PARTIAL/HEDGE_SMALL → `should_block_entry`; PARTIAL/FULL_EXIT → `should_block_exit`; 관리(TIGHTEN/TRAIL/EXTEND/DOWNGRADE) → `should_block_exit AND protective_exit_carveout_enabled`. **예외 시 fail-direction**: entry-like fail-CLOSED(차단), exit-like fail-OPEN(허용).
2. **tier 정책 block**(`resolve_tier_policy.block_reason_for_action`).
3. **confidence 게이트**(tier별 액션 min confidence: BTC ADD_PARTIAL 0.60/HEDGE 0.80, MAJOR ADD 0.75).
4. **dry_run**(`CRYPTO_AINC_DRY_RUN` 기본 0=live).
5. dispatch.

**액션별 검증·리스크 재통과**:
- **관리성(SL/TP/horizon)**: 주문 발주 없음(dataclass mutation). TIGHTEN_SL — 라이브 가격 없으면 fail-closed, IMP-330 stale-retreat block(no-retreat), IMP-SLLOCK set_stop_loss. TRAIL_TIGHT clamp [1.0,1.5]/TRAIL_LOOSE [2.5,4.0]. EXTEND/DOWNGRADE = style 한 rung 이동.
- **ADD_PARTIAL(사이즈 증가)**: is_addon_enabled + tier max_pyramid_legs + **anti-martingale**(`invalidated_by_scenario` → thesis_invalidated_no_addon) + clamp_addon_ratio + SL no-retreat guards + **reduce_only=False → `submit_order_with_risk_gate` 재통과** + post-call SL write-back no-retreat guard.
- **HEDGE_SMALL(사이즈 증가)**: **tier == "btc" 만 허용**(그 외 hedge_disabled) + reduce_only=False → **risk gate 재통과**. (현재 one-way venue 서 의미 제한 — G3 보류.)
- **PARTIAL_EXIT/FULL_EXIT**: reduce_only=True → risk gate.
- **단일 경로**: 네 주문 액션 전부 `_call_broker` → `submit_order_with_risk_gate` — 정적 룰과 동일 choke point. **두 증액 액션 모두 리스크 게이트 재통과**.

`sanitize_response`(L2, `llm_reviewer.py:134+`): `SafetyConstraints`(max_addon_qty_mult 2.0, max_sl_pct 0.05, no_sl_retreat True, max_tp_distance_pct 0.15)로 SL-retreat 드롭·TIGHTEN→HOLD 강등·SL distance>5% 드롭·addon 누적 캡.

**정리**: LLM = syntactically-constrained proposer(enum 10액션), 모든 수치는 서버측 clamp, 모든 주문은 단일 risk gate 통과, 사이즈 증가는 반드시 재검증. **LLM 은 리스크 한도·포지션 상태를 절대 소유하지 않는다**(read-only) — 집행은 결정론 코드가 독점.

////

## Part 2 — 진단과 정점 재설계

### 2-1 진단

#### (a) 손익비대칭 — 실측된 근본 병리 (2026-07-07 4-렌즈 부검)

관리 알파의 가장 큰 빈 곳은 아키텍처가 아니라 **payoff 비대칭**이다. 실측(reconstructor SSOT, n=379):

- **손익 방정식**: WR 33%(7월 45.8%) × 평균익 **+0.45R** vs 평균손 **−0.60R**(7월 −0.79R) → payoff **0.76** → EV **−0.25R/건**. 7월 역설 = 승률은 올랐는데 손실 tail 이 승률 개선분을 상쇄.
- **손실 극대화 = HARD_SL 단일 채널**: 전체 순손실 −95.3R 중 **HARD_SL 혼자 −97.9R**(109건, meanR −0.898) — 나머지 exit 합산 ≈ 본전. 즉 **패자는 full SL 까지 무개입**이었다: BE/트레일/giveback/tp_downward 관리 장치가 **전부 `favorable_r > 0` 게이트**라 손실측 관리 장치가 **0개**였다.
- **스톱 1회 실현비용 −1.12R**(중앙값, 71%가 −1R 초과): 역행 자체는 −1R 안 넘음. 초과 12.4% = **회계적 필연** — 왕복 taker fee 8bp ÷ 중앙 스톱거리 **0.70%**(타이트 scalp 스톱이 증폭기) = fee_R 11.4% + 슬리피지 2.8%. 슬리피지 쫓을 문제 아님, 구조 레버 = 스톱거리 확대 or maker 라우팅 or R 정의 fee-inclusive.
- **수익 쥐꼬리**: 승자 MFE capture **50%**(peak 0.917R → 실현 0.486R). 지배 패턴 = "애초에 얕게 끝남"(MFE>1R 후 loss 는 0건 = 반납 아님). **패자는 초반부터 식별 가능**(peak favorable 중앙값 0.11R = 녹색을 못 밟음) — L1 조기 손실컷의 데이터 근거.

이 진단이 낳은 수술(W1~W3·L1·F1/F2·B-0~E)은 Part 1에 이미 반영됐다: EARLY_LOSS_CUT 신설(손실측 첫 능동 장치), W2 이익러너 부분전환(전량 시간컷의 MFE 유실 회수), W3 scalp BE 0.4→0.8R(러너킬 완화), 구조 트레일 교체("팍 쪼임" 제거).

**자기 비판:** 수술은 개별 병소를 정확히 지혈했으나 **정책들이 여전히 파편**이다. 아래 (b)~(e)가 남은 구조적 결함이다.

#### (b) 관리 정책의 파편화 — 통합 상태기계 부재

`check_and_act` 는 25단계의 순차 게이트인데, RUNNER/EXHAUSTION 판정이 **최소 5곳에서 독립 재계산**된다: `adaptive_time_stop.evaluate_time_stop_extension`, `tp_downward`(runner), `pre_tp_trail_defer`, `pre_tp_giveback`, `classify_runner_state`(observe). 각자 `proof_r`/`giveback_cap` 임계(대부분 0.5R)를 **개별 env** 로 들고 있어 same-tick 모순(한 모듈은 RUNNER, 다른 모듈은 EXHAUSTION)과 임계 drift 가 구조적으로 가능하다. research.md 생성 아이디어 2("RUNNER/EXHAUSTION SSOT 통합")가 이 지점.

#### (c) 불타기 ON / 물타기 미구현 / 헤지 보류의 타당성 재평가

- **불타기(default ON, 타당)**: anti-martingale(수익측·R트리거·Σrisk 캡·SL no-retreat)이라 방향이 맞다. 단 **되돌림 트리거가 반쪽**(rebound_confirmed 는 monitor 트리거로만, 죽은 `swing_pyramid_pullback_pct` 미배선). "이익 중 되돌림 지점 추가"(대표님 규율)가 완결되지 않음.
- **물타기 미구현(타당)**: 반응적 손실측 추가는 마틴게일 = 영구금지. 단 **사전계획 resting leg2(P2)** 는 anti-martingale 이므로 허용 가능한데(enter1>enter2>SL 좌표 불변식), duplicate guard carve-out 이 08_risk 와 미조율.
- **헤지 보류(타당)**: one-way venue blocker(binance_virtual·paper 둘 다 one-way) + 상시헤지 = 양쪽 펀딩 손실 2배 = procrastination. HEDGE_SMALL 은 BTC tier 만·의미 제한. 매매 안정화 후 재개가 옳다.

#### (d) exit 품질 — 조기컷 opportunity cost vs 손실 tail 의 긴장

관리의 근본 긴장은 **"let winners run"(early exit 기회비용) ↔ 손실 tail 절단**이다. 현 시스템은 이 둘을 서로 다른 게이트로 나눠 처리하나(TIME_STOP·trail_defer 는 러너 보호, EARLY_LOSS_CUT·MAX_LOSS_R 는 손실 절단), 둘 사이의 **전이(transition) 정책이 명시적 상태로 표현되지 않아** 판정이 게이트 순서에 암묵 의존한다.

#### (e) 문서-코드 드리프트 (거버넌스)

`flow_V2/SYSTEM_FLOW_MAP.md`(G3 "불타기 플래그 OFF")·`structure.md §3`(우선순위 리스트)가 수술 2커밋만큼 뒤처져 SSOT 가 실코드를 오기술한다. 백서가 이 문서를 인용하면 라이브 거동을 오판한다. → 이 06_manage.md 가 최신 SSOT 역할.

### 2-2 자료조사

flow/09_manage/research.md 흡수분(R-multiple scale-out·constant-max-loss·시나리오 라우팅·최적정지 이론 Ekström/MDPI·불타기 테이퍼 QuantStrategy·스타일별 생애주기 §d)에 더해, **신규 WebSearch(2026-07)** 로 보강:

**① MAE/MFE 기반 exit 최적화** ([QuantifiedStrategies](https://www.quantifiedstrategies.com/maximum-adverse-excursion-and-maximum-favorable-excursion/), [TradesViz](https://www.tradesviz.com/blog/mfe-mae-charts/), [SpreadsheetsHub](https://spreadsheetshub.com/blogs/articles/how-to-track-mfe-and-mae-to-optimize-exit-strategies)):
- MAE/MFE = John Sweeney(1990s, TASC) 도입 → Van Tharp(1998) 대중화. 우리 `mfe_path_observer`·`max_favorable_r` 가 정확히 이 계보.
- **exit efficiency 65~80% 가 well-optimized**, <60% = 체계적 조기청산. **평균 MFE vs 평균 실현익 비교가 단일 최대·최고비용 문제**("80 pips MFE → 35 pips 실현" = 절반 미만 포착). → 우리 실측 capture 50% 는 정확히 이 병리.
- 표본: setup 당 최소 30~40건, **영구 파라미터 변경 전 80~100건**. → 파라미터 교체 전 과거 체결 오프라인 검증의 표본 하한 근거.

**② 부분익절 vs 러너(EV 구조)** ([Metriclan](https://www.metriclan.com/blog/partial-profit-taking), [TradersSecondBrain](https://traderssecondbrain.com/guides/take-profit-methods), [arXiv 2604.27150](https://arxiv.org/pdf/2604.27150)):
- **edge 의 출처가 결정**: 승률형 edge → full exit, 비대칭 러너형 edge → trailing. 매 거래 부분익절 = 설계 R/R 을 사후 변경(expectancy 저하). → 우리 payoff 0.76 은 **러너형인데 부분익절이 러너를 죽이는** 미스매치 의심.
- 트레이딩 에이전트 연구서 **75% partial take-profit fraction 반복 출현** = "작은 조기 de-risk 로 부족, 첫 임계서 더 많이 제거". → W2/TP1 비율(scalp 50%/swing 33%) 재검 근거.

**③ 트레일 정책(ATR/Chandelier vs fixed/structural)** ([VolatilityBox](https://volatilitybox.com/research/volatility-adjusted-stop-losses/), [QuantifiedStrategies](https://www.quantifiedstrategies.com/chandelier-exit-strategy/)):
- 200 S&P swing(2020-2024): Chandelier 최고 expectancy($0.81)·최저 MDD(10.2%). BTC/USDT 일봉: Chandelier(22,3.0) PF **1.61** vs 고정 10% 트레일 1.28 vs 5% 1.09. ATR-adaptive 가 실질 우월.
- 595+ 심볼(2018-2025): **ATR 배수 스톱이 고정-달러 스톱 대비 조기 stopout 34% 감소**(동등 downside). → 우리 Chandelier(3.0)·ER 동적 mult 방향 지지. 단 문헌은 **TP1 후 트레일**에 집중 — 우리 pre-TP 구조 트레일(스윙로우)은 문헌보다 앞선 실험적 층(검증 필요).

**④ LLM-in-the-loop 관리 + 결정론 가드** ([arXiv 2605.19337 Agentic Trading](https://arxiv.org/html/2605.19337v1), [arXiv 2604.01483 Type-Checked Compliance/Lean4](https://arxiv.org/html/2604.01483v1), [arXiv 2601.13770 Look-Ahead-Bench](https://arxiv.org/pdf/2601.13770)):
- **결정론 가드가 학술 주류**: LLM 은 확률적이라 "single deviation → catastrophic depletion" 도메인서 rigid constraint 없는 확률적 집행은 architecturally untenable. Lean4 정리증명으로 액션을 사전공리 대조 후에만 허용하는 프레임까지 등장. → 우리 proposer + 결정론 가드(action_executor) 구조가 **정확히 이 합의**. multi-agent debate 확장 기각·가드 완결성 강화 방향 재확인.
- **lookahead bias 벤치마크**(point-in-time LLM): news publish-time vs ingest-time 정합이 표준 검수 대상. → 우리 P2 probe(S0 후보)의 외부 근거.
- ⚠️ **LLM 알파 백테 수치 인용 금지**(research.md 2026-07-05): cutoff 이후 재평가 시 Sharpe 51~62% 붕괴(Profit Mirage), 마찰비용 반영 시 buy-and-hold 이하(Alpha Illusion). 우리는 메인넷-가격 페이퍼 실측이라 memorization leakage 에 구조적 면역.

**⑤ disposition effect(손익비대칭 행동편향)** ([CoinMarketCap](https://coinmarketcap.com/academy/article/the-crypto-disposition-effect-why-you-never-maximize-your-profits-or-minimize-your-losses), [arXiv 2010.12415](https://arxiv.org/pdf/2010.12415)):
- 손실은 오래·승리는 짧게 보유(prospect theory). crypto 는 "violent recovery" 서사로 증폭. → 흥미롭게도 우리 실측은 disposition 을 **기각**(손실이 승리보다 *짧게* 보유, 0.71×) — 우리 병리는 행동편향이 아니라 **구조적 손실측 관리 부재 + fee 증폭**. 알고리즘이 disposition 을 이미 회피했다는 방증.

### 2-3 정점 재설계 — 포지션 상태기계 (Position Lifecycle State Machine)

**핵심 재설계 결정: 25단계 순차 게이트 → 명시적 4상태 상태기계.** 관리 정책을 게이트 순서의 암묵 의존에서 꺼내, 포지션의 **생애 단계(state)** 를 SSOT 로 삼고 각 상태가 자기 정책(트레일·타임스톱·BE·추가·컷)을 소유한다. 신규 출구 수학은 없다 — 기존 primitive(BE-R·Chandelier·giveback·early_loss_cut·pyramiding)를 **상태별로 라우팅**하는 소비/조정 층이다(research.md "신규 출구수학 아님, 라우팅 층" 원칙 준수).

#### 상태 정의

| 상태 | 진입 조건 | 지배 관심 | 정책 |
|---|---|---|---|
| **S0 SEED**(진입 직후) | fill ~ hold<grace | "진입 노이즈 흡수" | fill grace(3~5min) 내 TIME_STOP 유예 · SL=structural(넓은 초기) · 관리 액션 최소 · **EARLY_LOSS_CUT 무장**(peak<0.1R 감시) |
| **S1 PROOF**(입증 대기) | grace~ AND peak<proof_r(0.5R) AND not tp1 | "패자 조기 식별" | **손실측 능동**: EARLY_LOSS_CUT(10min·peak<0.1R·fav≤0) · MAX_LOSS_R backstop · pre-TP 구조 트레일 미가동(아직 이익 부족) |
| **S2 TREND-ALIVE**(러너) | fav≥proof AND giveback≤cap AND trend_aligned | "러너 room 보존 + 이익 floor" | trail_defer(tighten 보류) · pre-TP giveback(floor lock) · dynamic TP2 reanchor(바깥) · adaptive time-stop 연장 · 불타기(되돌림 트리거) · 승격 자격 |
| **S3 EXHAUSTION**(소진) | trend 죽음 OR giveback>cap(peak 후 되돌림) | "이익 확정" | tp_downward(TP 당김) · TIME_STOP 이익러너 부분전환(W2) · BE-secured 확정 · (TP1 後면 Chandelier defer 해제해 tighten) |

**트레일 = TP1 이벤트 축(상태 직교)**: TP1 도달은 상태 축과 직교하는 이벤트(부분익절+SL→BE)이고, **트레일 담당은 상태가 아니라 TP1 도달 여부로 갈린다**(Part 1 #16·#25·1-5절). TP1 **前** = pre-TP 구조 트레일/giveback(TREND-ALIVE에서만 유효), TP1 **後** = **Chandelier가 트레일 SSOT**(TREND-ALIVE·EXHAUSTION 공통으로 tp1 이후 인계 — EXHAUSTION 전용 아님). EXHAUSTION은 Chandelier의 러너 defer를 해제해 tighten을 허용할 뿐, Chandelier 자체를 소유하지 않는다.

#### 파라미터 근거 (문헌 prior + 실측 보정 대상)

| 파라미터 | 값 | 근거 | 오프라인 검증 데이터(교체 전) |
|---|---|---|---|
| proof_r(S1→S2) | 0.5R | ats/giveback/trail_defer 일관(현 SSOT) + "패자 peak 중앙 0.11R" 실측 = 0.5R 은 명확 분리선 | 과거 체결 mfe_path peak 분포 p50/p75 |
| early_loss_cut(peak<0.1R, 10min) | +0.243R/트리거(n=24) | 실측 캘리브레이션(reconstructor). X≥0.2R 음수 | 과거 체결 cohort 오프라인 재캘리 |
| giveback_cap(S2→S3) | 0.5R | trail_defer/ats 일관 + Chandelier(22,3.0) 문헌 | 과거 체결 engine×regime cell |
| BE trigger | 추세 1.0R/scalp 0.8R | W3 실측(0.4R 역효과 확정: 되눌림 승자:패자 3.5:1) | — |
| Chandelier mult | 3.0(ER 동적) | BTC 일봉 PF 1.61 vs 고정, ATR stopout −34% | 과거 데이터 ER 보간 검증 |
| TP1 partial | scalp 50%/swing 33% | 문헌 "75% fraction" 은 더 공격적 — 재검 후보 | 과거 체결 payoff cohort |
| **스톱거리 하한** | **재설계 핵심** | fee_R 증폭(0.70% 스톱 → −1.12R). 구조 레버 = **min_sl_pct 상향**(주축) + maker 라우팅(보완). ~~R fee-inclusive~~ = cost_R 이중반영으로 기각 | 과거 체결 fee identity(오프라인) |

**⭐ 손익비대칭 근본 레버(Part 1 미반영 = 재설계 신규)**: 실현 −1.12R 은 "타이트 스톱이 왕복 fee 를 증폭"하는 회계적 필연이다. 근본 레버 = **최소 스톱거리 하한(왕복 fee 대비)**: 스톱거리 하한을 `min_sl_pct`(현 0.70% 중앙)에서 문헌 MAE 분포·왕복 fee 배수 기준으로 상향해 fee_R(11.4%)을 구조적으로 축소한다(maker 라우팅은 보완축).
- **⚠️ fee-inclusive R 재정의 = 기각(lead 판정 2026-07-10, 기록만)**: "risk 분모에 왕복 fee 를 포함해 R 을 재정의"하는 대안은 **04 EV 의 `cost_R` 항과 이중반영**되므로 채택하지 않는다(교차계약 1). fee/funding 비용의 단일 반영 지점은 04 EV 의 `cost_R` 하나이며, **회계 R 좌표계는 SL-거리 기반(현행) 유지**한다. 06 의 근본 레버는 R 재정의가 아니라 **스톱거리 하한**으로 확정한다. 이는 04_entry(사이징 min_sl_pct)·08_risk 공동 슬라이스이되, R 좌표계 자체는 건드리지 않는다.

#### 의사코드 (상태 라우팅)

```
def manage(position, ctx):  # ctx = mark, atr, trend, candles, vol_state, mss, closed_close
    # ── 불변 안전층(상태 무관, 항상 최우선) ──
    if fav_r(position, ctx.mark) <= -MAX_LOSS_R_CAP:      # 2.5R
        return close_full(protective_sl=True)             # risk gate 면제(파산선)
    if should_block_exit():
        return protective_sl_only_if_breached()           # kill_switch carve-out
    if thesis_invalidated(position, ctx, require_closed_close=True):  # S4
        return close_full("THESIS_INVALIDATED")           # reduce_only + gate
    structural_sl_backstop(position, ctx)                 # S5, no-retreat 좌표만

    peak = update_mfe_peak(position, ctx.mark)
    state = classify_state(position, peak, ctx)           # ← 단일 SSOT(RUNNER/EXHAUSTION 중복 제거)

    # ── SL/TP 절대 이벤트(상태 무관) ──
    if sl_hit(position, ctx.mark):   return close_full(sl_reason(position))
    if tp2_hit(position, ctx.mark):  return close_full("TP2_HIT")
    if tp1_hit_event(position, ctx.mark):
        return partial_exit(scalp=0.50, swing=0.33) + ratchet_sl_to_BE_atomic()

    # ── BE-R(break-even ratchet, Part 1 #14 :857+) — fav_r≥trigger(1.0R/프로파일별)이면 SL→entry±fee-aware ──
    breakeven_ratchet(position, ctx.mark)                 # idempotent(be_moved_by_r), no-retreat. 상태 진입 전 상시 무장

    # ── 상태별 정책 라우팅(신규 수학 아님, 기존 primitive 소비) ──
    if   state == SEED:        # grace 내
        maybe_early_loss_cut(position)                    # peak<0.1R·10min·fav<=0
    elif state == PROOF:
        if early_loss_cut(position): return close_full("EARLY_LOSS_CUT")
    elif state == TREND_ALIVE:
        extend_time_stop(position, ctx)                   # 러너 연장
        dynamic_tp2_reanchor(position, ctx)               # 바깥 ratchet
        if rebound_confirmed(position, ctx): pyramid_addon(position, ctx)  # risk gate 재통과
        if promotable(position, ctx): promote_to_swing(position)           # no-retreat SL
    elif state == EXHAUSTION:
        tp_downward(position, ctx)                        # TP 당김(러너 아님 확정)
        if time_stop_due(position):
            return timestop_profit_partial_or_full(position)  # W2

    # ── 트레일은 TP1 도달 이벤트로 담당이 갈림(상태 축과 직교, Part 1 #16·#25·1-5절) ──
    if not tp1_hit(position):                             # TP1 前 트레일: TREND_ALIVE에서만 유효(이익 필요)
        if state == TREND_ALIVE:
            if not trail_defer(position, ctx):            # RUNNER면 tighten 보류
                pre_tp_structural_trail(position, ctx.candles)   # 최근 스윙로우∓ATR버퍼
            pre_tp_giveback_lock(position, peak)          # floor lock
    else:                                                 # TP1 後 트레일 SSOT = Chandelier(TREND_ALIVE·EXHAUSTION 공통)
        chandelier_trail(position, ctx)                   # recent_extreme∓ATR×mult, EXHAUSTION서 defer 해제

    # 사이즈 증가(pyramid/promote)는 반드시 submit_order_with_risk_gate 재통과
    # 모든 청산은 reduce_only, 모든 SL write 는 set_stop_loss(no-retreat)
```

`classify_state` 가 **RUNNER/EXHAUSTION 판정의 단일 SSOT**(현재 5곳 중복 제거) — same-tick 모순·임계 drift 원천 봉합. 상태 전이는 매 틱 재산출(fresh-recompute, stale 저장 안 함).

**⚠️ 위 의사코드 = 교체 목표 구조(모호성 제거)**: 위 상태별 라우팅은 25단계 순차 게이트를 대체할 **최종 상태기계 구조**다. 이행은 거동보존 중간 관측 층을 두지 않고, **과거 포지션 replay 회귀 검증**(같은 입력 → 같은 집행 액션·SL/TP write 시퀀스 패리티 + same-tick 모순·임계 drift 제거)을 **교체 전 오프라인 완료**한 뒤, Part 1 §1-1의 25단계 체인 파일을 **수정/삭제하고 상태기계로 전면 교체**한다. `classify_state` 단일 SSOT 추출과 상태별 라우팅 재배치는 분리된 관측 슬라이스가 아니라, replay 패리티가 오프라인 확인되면 한 번에 교체되는 단일 교체분이다(§2-4).

**불변식 준수 확인**: ①실거래 차단(mode 게이트 유지) ②kill_switch carve-out(보호 SL 만, 관리·TP·진입 차단) ③주문 단일경로(close_full/close_partial/pyramid_add 전부 risk_submit) ④사이즈 증가 risk gate 재통과(pyramid/promote/ADD_PARTIAL) ⑤SL no-retreat(set_stop_loss lock). regime/macro 는 soft(사이즈/선별만, 방향 hard-veto 없음).

#### 교차 계약 (04·05·06 공통 SSOT — lead 판정 2026-07-10)

1. **R 좌표계 SSOT**: 회계 R = **SL-거리 기반(현행) 유지**. fee/funding 비용의 단일 반영 지점은 **04 EV 의 `cost_R` 항 하나**다. 위 §2-3 의 "fee-inclusive R 재정의"는 `cost_R` 와의 **이중반영으로 기각**(기록만) — 06 의 손익비대칭 근본 레버는 **최소 스톱거리 하한(왕복 fee 대비, min_sl_pct 상향)**으로 확정한다(04_entry 사이징·08_risk 공동, R 좌표계 불변).
2. **사이징 캡 단일 계약**: 관리 루프의 증액(pyramid/promote/ADD_PARTIAL)도 `submit_order_with_risk_gate` 로 **04·05 의 `apply_caps` 단일 계약**(min(Kelly f_frac[cap 5%], per-trade 1.5%, heat 6%, margin budget))을 재통과한다 — 증액이 별도 사이징 경로를 갖지 않는다(05 §2-3 교차계약 참조).
3. **combined_mult 정본 = 10-factor**(04 §1.10 SSOT; 05 §1-7 의 "8-factor·lev" 는 drift·오기).

### 2-4 이행 경로

정책급/민감(진입·사이징·리스크·청산) 변경은 **교체 전 오프라인 검증 완료 → 전면 교체**(기존 파일 수정/삭제 후 신규, 이행용 관측 층·플래그 잔존 금지). 검증+2-lens 적대 REFUTE(청산·SL 거동변경분 고위험 적대검수)는 교체 전 오프라인. 순서 고정(의존 순서 유지, 각 = 교체 슬라이스):

1. **[교체] 25단계 게이트 체인 → 4상태 상태기계 전면 교체**: `classify_state` 를 RUNNER/EXHAUSTION 판정 단일 SSOT로 삼고 상태별 라우팅으로 교체(현 5곳 ats/tp_downward/trail_defer/giveback/classify_runner_state의 중복 판정 삭제). **교체 전 오프라인 검증** = 과거 포지션 replay 회귀(같은 입력 → 같은 집행 액션·SL/TP write 시퀀스 패리티) 확인 + same-tick 모순·임계 drift 제거 확인 → 확정 후 Part 1 §1-1의 25단계 체인 파일을 수정/삭제하고 상태기계 배선. 거동보존 관측 층·순서 불변 중간 슬라이스를 두지 않는다(replay 패리티가 그 역할을 오프라인에서 대체).
2. **[교체, 2-lens] min 스톱거리 하한**: 손익비대칭 근본 레버. 04_entry(사이징 min_sl_pct)·08_risk 공동. 과거 체결 fee identity(−1.12R = fee_R 11.4%)를 **오프라인 검증**한 뒤 **min_sl_pct 상향**(주축) + maker 라우팅(보완)으로 교체. ~~R fee-inclusive 재정의~~는 04 EV `cost_R` 이중반영으로 **기각**(교차계약 1) — R 좌표계는 SL-거리 기반 불변. **최고위험 = safety+quant REFUTE + 대표님 승인 게이트(모두 교체 전 오프라인).**
3. **[교체] 불타기 되돌림 트리거 완결**: 죽은 `swing_pyramid_pullback_pct`(0.5%) 배선 + rebound_confirmed 를 scan·monitor 양경로 통일. 과거 체결 오프라인 검증(anti-martingale·Σrisk 캡·SL no-retreat 불변 확인) 후 교체. §d 스타일별 add 캡·테이퍼는 과거 데이터 오프라인 보정(F1→F9→ADDON 순서 이미 잠금해제).
4. **[교체] 승격 성적표 봉합**: 진입 태그 보존 필드 추가(진입 SCALP ≠ 보유 SWING 오귀속 제거, §3-J latent). 과거 코호트 오프라인 재귀속 검증 후 교체. 10_learn by_style·승격 코호트 무결성.
5. **[문서] SSOT 드리프트 해소**: `SYSTEM_FLOW_MAP.md`·`structure.md §3` 를 수술 후 실코드에 정합(이 06_manage.md 를 정본으로).
6. **[보류 유지] 물타기 사전계획 leg2 / 헤지**: duplicate guard carve-out 08_risk 조율(사전계획/anti-martingale 한정) · 헤지 = one-way venue 해소 후 재개.

각 슬라이스는 완료 게이트(검증 명령 실행·출력 인용) + `[원인][수정][영향][검증][잔여위험]` 보고. 파라미터 셀 수치는 문헌 prior 위에 **과거 체결·replay 데이터 오프라인 검증으로 확정한 뒤 교체**한다(라이브 cohort 축적을 기다리지 않는다).

////

## 정오표 (Wave 3 실측, 2026-07-12)

> 본문(Part 1·Part 2)은 2026-07-10 Grok 검수 스냅샷 그대로 **무수정**(고정 스냅샷 원칙). 아래는 Wave 3 실측·구현이 갱신한 사실만 append 기록한다. 판정 SSOT = `flow_V2/06_manage/{research,plan}.md`(판정을 요약 전재, 재해석 없음).

| # | 구 서술(백서 위치) | 실측 판정 | 근거 |
|---|---|---|---|
| 1 | §2-3 파라미터표·§2-4-2 "min 스톱거리 하한 상향 = **재설계 핵심**"(min_sl_pct 상향이 fee_R 축소의 주축 레버) | **기각 확정(2026-07-12 오프라인 반사실 백테)**: paper 251건 CLOSED 포지션 × Binance 1m klines 전량(판정불가 0건)으로 static-stop 재판정. 후보 floor 0.35/0.50/0.55/0.70% **전부 ΔEV band가 0을 관통**(0.35%=no-op·0.50~0.70%는 [−9.4,+13.0]R까지 폭만 넓고 부호 불확정). fee 꼬리는 실제 압축(p90 21.3%→11.4%, +1.74R)하나 승자 R 축소(−9.70R)가 상회해 **순손실**. 패자 회복도 34%뿐(2/3은 스톱-헌트가 아니라 방향 오류). **손익비대칭의 fee 축은 04_entry E3의 `cost_R`(EV 항, slippage 포함)·selectivity로 이관** — 06 단독의 스톱거리 상향 레버는 폐기, maker 라우팅만 보완축으로 잔존(별도 판정 대기). | research.md §C-2("⭐floor 상향 기각") · plan.md M-C 행("기각 확정") |
| 2 | §2-3 상태표의 게이트별 상태 스코프(S0 SEED "EARLY_LOSS_CUT 무장" · S1 PROOF "손실측 능동: EARLY_LOSS_CUT" · S2 TREND-ALIVE "pre-TP giveback(floor lock)" · S3 EXHAUSTION "tp_downward(TP 당김)") | M-B2 오프라인 반사실 백테(2026-07-12) 판정 3건: ① **giveback → TREND_ALIVE 한정 = 기각(−EV)**. giveback 발동 순간 자체가 되돌림이라 fav<proof인 경우가 56~67%(TREND_ALIVE 밖)이고, 억제 대상은 peak 0.6~0.85R sub-러너의 **유일한 이익 floor**(tp_downward는 fav≥1.0R 요구라 그 공백을 보상 못 함) → **현행처럼 상태 무관 발화를 유지**(상태 스코프 제한을 배선하지 않는다). ② early_loss_cut → SEED/PROOF 한정 = predicate(`peak<0.1R`)가 이미 구조적으로 그 밖 발동을 막아 **무효 no-op**(라이브 10/10 확인). ③ tp_downward → EXHAUSTION 한정 = M-B의 runner 주입 + `fav≥1.0R` 요구로 **이미 배선 성립(no-op)**. 즉 4상태 기계 골격(§2-3 표) 자체는 채택됐으나 게이트별 상태 재제한은 giveback 1건만 거부되고 나머지 2건은 이미 무해(교체 불필요)였다. `classify_state`(4상태 단일 SSOT)는 구 `classify_runner_state` RUNNER/EXHAUSTION 판정 코어에 **byte-identical 위임**(중복 5곳 제거, 기본 임계 proof_r/giveback_cap=0.5R 불변 = 골든마스터 패리티 유지)으로 구현 완료(커밋 `3ef9277`). | research.md §B-2(M-B2 행) · plan.md M-B2 행("판정 종결(거동 변경 0)") · `trade/manage/lifecycle_state.py` docstring("byte-identical...5번째 중복 제거") |
| 3 | §1-7/§2-4-3 "죽은 config `swing_pyramid_pullback_pct`(개편 대상, 되돌림 트리거로 배선 예정)" | M-D 판정(커밋 `d52f4a4`) = **배선 대신 삭제**. `is_rebound_confirmed`가 이미 R-좌표 되돌림 깊이 `[0.2R, 1.0R]`로 판정 중(대표님 규율 이미 충족) — %-키(`pullback_pct`) 배선은 **좌표계 이원화**가 됐을 것이라 기각. `pullback_pct` dead 키 + `style_manager.check_pyramid`(DEPRECATED) + 테스트 7건 청산, scan·monitor 양경로 모두 `evaluate_addon` 단일 SSOT로 이미 통일돼 있음을 확인(런타임 byte-identical, 발동 이력 n=2 전수 검증). | plan.md M-D 행("판정 b=삭제") · research.md §B-6-3 |
| 4 | §1-6 "latent coupling — 승격이 `trade_style`을 in-place 덮어써 진입 태그(SCALP) 소실 → 10_learn 성적표 오귀속(개편 6, 미봉합)" | **완료.** `entry_trade_style` 필드로 진입 태그를 별도 보존하도록 배선(커밋 `d1c9d90`, `style_manager.py:293-294` — 최초 1회만 설정 후 보존, 승격이 `trade_style`을 SWING으로 덮어써도 `entry_trade_style`은 SCALP로 남는다). SCALP→승격 시 보유 스타일과 진입 태그가 분리돼 성적표 오귀속이 제거됐다. | plan.md M-E 행 · `trade/manage/style_manager.py:293-294` |
