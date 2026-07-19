# 03 전략 · 신호엔진 · 시나리오 · 반응형

> **이 파일이 답하는 질문:** 어떤 전략(레시피)들이 존재하고 각 신호엔진이 무슨 조건에서 발화하는가 → 그 발화가 어떻게 계획형 시나리오(WATCH→APPROACH→ENTER)로 큐잉·감시·fire 되는가 → 반응형(WS 급변) 경로가 어떻게 **같은 단일 주문경로**로 합류하는가. 전략별 발화귀속(`strategy_id` · `fire_mode` E/S/R) 체계 포함.
>
> flow 대응 = `flow/04_strategy` + `flow/05_scenario` + `flow/06_reactive`. 상류 = 01 관측 · 02 심볼 · 03 레벨(좌표). 하류 = 04_entry(07)로 fire.
>
> **불변식(재설계에서도 위반 금지):** 실거래 절대 차단(mainnet raise) · kill_switch 우회 금지 · **주문 단일경로**(전략=의견 생산자, 주문엔진 아님) · regime/macro = 소프트 prior(방향 hard-veto 금지) · lookahead 금지.

---

## Part 1 — 기존 매매 시스템

### 1.0 3층 구조와 단일 주문경로 개관

이 컴포넌트는 **"언제·어디서·어떤 근거로 진입 후보를 만드는가"** 만 담당한다. 방향(side)은 신호(setup)가 소유하고, 좌표(SR·피보·swing)는 03이 계산하며, 최종 검증·등급·사이징·발주는 04(07 executor)가 한다. 세 개의 하위 층으로 나뉜다:

| 층 | 파일 SSOT | 역할 | 산출 |
|---|---|---|---|
| **전략 번들(04)** | `config/strategies.py` | 국면별 매매 레시피 선택 + 발화 귀속 태깅 | `strategy_id` · `fire_mode`(E/S/R) |
| **신호 엔진 무기군(05 재료)** | `trade/strategy/engines/*` (약 51 논리엔진 = runtime core 20 + entry plugin 31; §1.2) | setup 기반 방향 발화(지지→롱 / 저항→숏) | `TradeSignal`(side·entry·sl·tp) |
| **시나리오(05)** | `trade/strategy/scenario/*` + `trade/strategy/scenario/zone_scenario.py` | 계획형 진입 시나리오 조립·큐잉·생애주기·fire 재검증 | `ZoneScenario` → fire 시 `TradeSignal` |
| **반응형(06)** | `trade/infra/ws/fast_path_runner.py` + Tier1 3엔진 | WS 급변 이벤트 → 동일 경로 합류 | enqueue-only |

**단일 주문경로(A-2 실증 — 우회/병렬 주문경로 없음):**

```
[관측] LiveMarketDataClient → MarketSnapshot (REST 30s + WS fast-path)
   │
[신호] 엔진 evaluate() → 후보(candidates) → chosen = argmax(analysis_score)
   │
[전략] resolve_signal_owner(engine, ctx) → strategy_id·fire_mode 태깅
   │
[시나리오 조립] build_entry_decision(engine_profile.py:1320)
   → maybe_enqueue_scenario(pipeline.py:730) → build_zone_scenario(zone_scenario.py:58)
   → enqueue_scenario(scenario_queue.py:292) → data/state/scenario_queue.json (디스크 영속)
   │
[반응형] WS 급변 → route_fast_path_signal_to_scenario(loops.py:574) → 위 build_entry_decision 으로 합류(enqueue-only)
   │
[감시] scan 스레드(30s) evaluate_scenario_pass → WATCH→APPROACH_CONFIRM→ENTER_1/ENTER_2
   │  (가격이 zone 좌표 enter1/enter2 도달 시 fire)
[fire 재검증] build_scenario_fire_callback._fire → 좌표 재앵커 + 전략 재판정 + thesis(D1~D7)
   → build_scenario_signal(scenario_fire.py:69) → executor.execute_signal(07 — full gate)
```

**핵심 도리 3가지:**
1. **전략 = 참고 의견 생산자**(번들 정책). 주문 엔진이 아니다. 롤백 = 레지스트리 비우기.
2. **방향은 setup 이 소유** — regime/macro 는 소프트 가중(사이징·등급·귀속)만 조절, 방향 hard-veto ZERO(2026-06-15 방향 재설계 site1~3에서 confluence·regime_side_gate·thesis D3 전부 폐기 confirmed).
3. **끝물 FOMO 재진입 차단** — 계획형·반응형 **양쪽 모두** `born_pct` 불변식(진입가가 현재가로 *되돌아옴* 강제)으로 추격 진입을 원천 차단한다. 좌표는 `build_zone_scenario`가 산출하고 born_pct는 그 안에서 강제되므로(long `enter1<mark` `zone_scenario.py:238-239` / short `enter1>mark` `:265-266`), enqueue를 경유하는 **반응형도 면제되지 않는다** — 반응형의 즉시발주(dormant `Tier1Dispatcher`)는 미채택이고 WS 신호도 `route_fast_path_signal_to_scenario`로 enqueue-only 합류하며 fire 좌표는 zone 구조좌표다("즉시발주 미채택 = 끝물추격(born_pct) 방지", `bot_app/loops.py:582-584`; §1.7 참조). 반응형이 면제받는 것은 되돌림 강제가 아니라 *발화 지연*(WS 급변 즉시 신호 생성)뿐이다.

---

### 1.1 전략 번들층 — `config/strategies.py`

전략은 `{엔진셋 + 국면 조건 + 진입/사이징/관리 정책}` 번들을 선언한다. **`StrategySpec`**(frozen dataclass) 필드:

| 필드 | 의미 |
|---|---|
| `strategy_id` / `label` | 전략 식별자 / 표시명 |
| `engines: FrozenSet[str]` | 소속 엔진 **논리명**(catchall=전략R만 빈 셋 허용) |
| `regime_condition: RegimeCond` | 적용 시장상황(trend_phase alignment/stages · macro · vol). None=조건없음(통과) |
| `trade_style` | scalp / day / swing |
| `entry_condition: EntryCond` | 허용 진입방식(seq_modes · min_rr · scenario_types) |
| `gate_overrides: Mapping[str,float]` | threshold_resolver 키(rsi·vol_mult·grade_min·adx 등, S4) |
| `sizing_policy: SizingCond` | grade_curve(default/scout_only) · kelly_fraction · max_concurrent |
| `manage_policy: ManageCond` | tp_profile · trail_profile(S6 defer, 현재 소비처 0=dead) |
| `fire: FireCond` | S-fire K-of-N 선언(k_of_n · lookback_cycles). None=E-fire 전용 |
| `state` | ACTIVE(default) / DISABLED_MAINTENANCE(정비용 일시 OFF) |
| `priority` | 복수 소속 시 소유권 tie-break(높을수록 우선) |
| `is_catchall` | 전략R 전용(무소속 흡수 R-fire) |

**초기 로스터(실측 6, `config/strategies.py:127-196`):**

| strategy_id | trade_style | engines | regime_condition | entry_condition | priority | state |
|---|---|---|---|---|---|---|
| **A_pullback_swing** | swing | TrendPullback · FibonacciPullback · SupportDipLong · VWAPReclaim | trend_phase_alignment=True(역국면 dip 차단) | seq QUEUE_PULLBACK · min_rr 1.3 | 60 | ACTIVE |
| **B_breakout_day** | day | _BREAKOUT_RETEST 10종(Donchian·SessionRange·RangeBreakout·Asc/SymTriangle·BullFlag·FallingWedge·CupHandle·DoubleBottom·InvH&S) | alignment=True · stages{markup·bottoming·markdown_early·markdown_mid} | scenario_types{breakout_retest_long·support_breakdown_short} | 55 | ACTIVE |
| **S_sweep_reversal_swing** | swing | WyckoffSpring · WyckoffUTAD · HTFSwingFailure | (없음 — 거짓돌파 반전은 국면무관) | scenario_types{sweep_reclaim_long/short} | 58 | ACTIVE |
| **S_sweep_reversal_scalp** | scalp | LiquidationRecover · Tier1LiquidationReentry | (없음) | scenario_types{sweep_reclaim_long/short} | 58 | ACTIVE |
| **Z_counter_extreme_fade** | scalp | FearGreedExtreme · LongShortRatioExtreme · MaxPainPin | (없음) | — | 40 | **DISABLED_MAINTENANCE**(paper −12R) |
| **R_research** | scalp | ∅ (동적 여집합) | — | — | 10 | ACTIVE (`scout_only` 0.25× · max_concurrent 1 · is_catchall) |

priority 순위 = A(60) > S_swing/S_scalp(58) > B(55) > Z(40) > R(10). 스윕반전은 style로 2분할(엔진이 style 소유 — swing 엔진은 swing 전략, scalp 엔진은 scalp 전략; 미래 manage_policy 주입 시 swing 관리가 scalp 엔진에 걸리는 꼬임 예방, §3-J 사전 분리).

**발화 3모드(§1.5 SSOT — `resolve_signal_owner`, `config/strategies.py:401`):**

- **E-fire**(엔진 트리거·전략 소유): 엔진 1개 신호 → 소속 ACTIVE 전략 중 `regime_condition`(S3)+`entry_condition`(S4) 충족 전략의 priority 최상위가 소유. 전략은 컨텍스트 게이트·파라미터·귀속만 얹는다.
- **S-fire**(전략 합성): 엔진셋 K-of-N 합의(같은 심볼·side, 동시성 윈도우 내) 충족 시 전략 자신이 발화 = multi_tf_confluence 일반화. **S7 잔여(미구현)** — `FireCond` 계약만 선언, 라이브 발화 없음.
- **R-fire**(탐사): 무소속 엔진 신호 또는 소속 전략 조건 전멸(예: 역국면 dip의 전략A, MR 기하로 발화한 전략B 엔진) → catchall(전략R)로 scout 0.25× 흡수. 신호는 살리고 위험은 사이즈로 캡.

**국면 조건 판정(`regime_condition_met`, S3):** 실패 사유를 전부 누적 반환(첫 실패 단락 없음 → journal 가시성). fail-open 규약 — trend_phase 미산출·side 미상·관측불가는 통과("역국면임을 입증 못하면 억제하지 않는다"). alignment는 국면 라벨의 base-bias 부호로 판정(long×{markdown_early·markdown_mid} / short×{markup·bottoming} = 역국면 강등, conf 무관). 강등은 **차단이 아니라 소유권 강등**(A→R scout, 방향 hard-veto 아님 — HARD_SL −49.5R 직격 봉합).

**진입 조건 판정(`entry_condition_met`, S4):** scenario_types 멤버십 · min_rr(전역 게이트보다 엄격한 쪽만) · seq_modes(**라이브 소비 §5.6 defer — 항상 None=통과**, executor seq 게이트와 의미론 충돌로 보류). NaN rr은 관측불가로 통과.

**선언 무결성:** `validate_registry()`가 상태/style/phase/scenario_type/seq_mode/gate_override 키·형상·범위, kelly∈(0,1], k_of_n∈[2,len(engines)], catchall 1개 유일성, `strategy_id`에 'untagged'/`|` 금지(rollup 키 충돌)를 강제(테스트가 실행).

---

### 1.2 신호 엔진 무기군 — 발화 조건 전수 카탈로그

엔진은 세 풀로 조립된다(`crypto_engine_taxonomy.py`): **runtime core**(`_CRYPTO_RUNTIME_ENGINE_CLASSES` 20종 `:136-159`, 항상 등록) · **entry plugin**(`_CRYPTO_ENTRY_PLUGIN_SPECS` 31종 `:160-197`, `default_enabled` 플래그로 on/off) · **backtest-only**(`_CRYPTO_BACKTEST_ONLY_ENGINE_CLASSES` 3종 `:211-215`, plugin과 일부 중복). 논리 클래스 총계 ≈ runtime 20 + plugin 31 = 51. 라이브 roster SSOT = `engine_roster.live_engine_logical_names()`(main scan 풀 ∪ WS fast-path Tier1 3종). lifecycle 필터 `active_subset`(`engine_registry.py:39`, env `CRYPTO_ENGINE_LIFECYCLE_FILTER_ENABLED` default 1)가 DISABLED_MAINTENANCE 엔진을 평가에서 제외.

**⚠️ "구현 51" ≠ "라이브 실평가 N" — 조립·필터 퍼널.** `live_engine_logical_names()`는 *구현·등록된* coverage 집합이지 **현재 env로 켜진 active subset이 아니다**(`engine_roster.py:61-68` 명시 — "C-5 folklore(default_enabled=False)도 coverage엔 포함"). 실제 매 scan에서 `evaluate`되는 엔진은 51에서 아래 4단 퍼널로 줄어든다:
1. **plugin default_enabled/ env 게이트** — folklore·−EV 6 plugin이 env 미설정 시 미로드(FearGreed + 차트 folklore 5종, `crypto_engine_taxonomy.py`, §1.2.5·1.2.6). MTF는 엔진 내부 env 게이트로 OFF(§1.2.8).
2. **backtest-only 3 제외** — `_CRYPTO_BACKTEST_ONLY_ENGINE_CLASSES`(LongShortRatioExtreme·HTFSwingFailure·FearGreed)는 main scan 라이브 roster에서 빠진다(해당 표 env "백테-only 명시").
3. **lifecycle `active_subset`** — DISABLED_MAINTENANCE 엔진을 평가에서 제외(예: 전략 Z 정비 OFF −12R 계열). env OFF 또는 예외 시 fail-safe로 원본 전량 통과(매매 우선).
4. **`partition_shadow`**(`engine_registry.py:64`) — shadow_only(EXPERIMENTAL/AUTO_SUPPRESSED) 엔진은 *평가는 되나 실발주 금지*(executable에서 제외).

정확한 라이브 활성 수는 env 프로파일 의존이라 정적 단정 불가하나, **골격은 "구현 51 → default-ON plugin + runtime core → lifecycle·shadow 필터 → 실발주 executable"** 순의 좁아지는 퍼널이다(folklore·backtest·정비 OFF가 상시 공제). WS fast-path Tier1 3종은 별도 스레드에서 dispatcher 게이트(`CRYPTO_TIER1_ENABLED`)로 추가.

**엔진 공통 계약(전 엔진 관통):**
- `evaluate(snapshot) → TradeSignal | None`. 방향 소유(지지→롱 / 저항→숏 / 극단→역행).
- **방향 차단 = `analyze_snapshot`의 `block_long`/`block_short`**(confluence 게이트, per-side). 발화 side가 차단되면 미발화(reversal/contrarian 엔진은 면제 케이스 존재).
- **임계 동적 해소** = `threshold_resolver.resolve(symbol, style, regime, vol_state)` → `atr_sl_mult`·`rsi_long/short`·`vol_mult`·`adx_min`·`ema_pullback_pct`·`funding_extreme`. 미해소 시 in-code fallback(아래 표의 default).
- **SL/TP 변동성 조정** = `apply_sltp_multiplier`(대부분 엔진; 일부 fib/vwap/htf/mtf는 raw 좌표 보존).
- **scalp fee floor** = scalp 스타일 TP는 `_MIN_SCALP_TP_FACTOR=0.003`(수수료 하한, 2026-07-06 L2 SSOT resolver 통일).
- **저TF HTF 정렬 게이트(L1, 2026-07-06)** = Scalp1m·Scalp1mAlma·Day5m는 `_common.htf_trend_bias`(1h EMA20/50) 역행 진입 차단(env `CRYPTO_LOWTF_HTF_ALIGN_ENABLED` default ON, 1h<50봉 fail-open).

> **표 읽기:** default = threshold_resolver 미해소 시 in-code 값(0-A verbatim). "미확인" = 조사 스코프 밖. env 플래그 없는 엔진은 registry `default_enabled`가 on/off 결정. 표는 좌우 스크롤될 수 있다.

#### 1.2.1 순추세 눌림 / 돌파 (전략A·B 재료 · trend-following)

| 엔진(논리명) | side | TF | 핵심 지표 | 발화 조건(AND) | SL / TP · RR | style · env(default) |
|---|---|---|---|---|---|---|
| **TrendPullback** | long | 1h추세·15m진입·4h필터 | EMA20/50 · RSI14 · ATR14 | 1h close≥ema20 · 15m ema20 눌림(|Δ|≤2.5%) · 반등 close>ema20 · RSI≤70 · funding≤0.0005 · 4h 역추세 아님 · vol≠strong_sell | SL=close−sl_mult·ATR(swing 1.80/scalp 1.50); TP=risk×(tp/sl mult) swing 3.5/6.0·scalp 1.8/3.0 | swing(4h정렬·score≥60시)/scalp · env 없음(항상 ON) |
| **Breakdown** | short | 1h추세·15m진입·4h필터 | EMA20/50 · RSI14 · ATR14 | 1h close≤ema20 · 15m ema20 하향눌림 · breakdown close<ema20 · RSI≥30 · funding gate(mode current) · 4h 역추세 아님 · orderly gate(panic 차단) | 미러(SL=close+sl_mult·ATR) · TP 동일 배수 | swing/scalp · `CRYPTO_BREAKDOWN_FUNDING_MODE`(current) · `_ORDERLY_GATE_MODE`(enforce) |
| **FibonacciPullback** | 양방향 | 1h추세·15m | EMA20/50 · Fib 0.5–0.618 골든포켓 · ADX14 · ATR14 | 골든포켓 진입 · vol≥1.2×avg · ADX≥25 · 반전캔들 · 추세+DI 정합 · RR≥0.5 | SL=fib 0.786/swing 너머−ATR·0.3; TP1=swing HH, TP2=1.618 ext(fib 구조) | swing · env 없음 |
| **MomentumBurst** | 양방향 | 1h추세·15m | MACD(12,26,9) 히스토그램 0-cross · Stoch(14,3,3) · ADX14 | MACD 0교차 · Stoch 교차(20≤%K≤80) · vol≥1.3×avg · ADX≥20 · DI 정합 | **SL 고정 1.5·ATR**; TP=risk×(tp/sl) 1.30/2.50 · fee floor | scalp · env 없음 |
| **VWAPReclaim** | 양방향 | 1h추세·15m | 세션 VWAP±2σ · EMA20/50 · ADX14 | VWAP 재탈환/거부 · vol≥1.5×avg · ADX≥25 · 추세+DI 정합 | SL=1.0·ATR; TP1=1.5R, TP2=max(2σ밴드, 2.5R) | scalp · env 없음 |
| **VWAPBandReversion** | 양방향(fade) | 15m | VWAP±1σ/±2σ · ADX14 · climax vol · ATR14 | **레인지 게이트 ADX<20** · vol≠panic · 밴드 σ 하한 0.15% · climax vol≥2.0×avg · 2σ 터치 · 반전캔들 | SL=2σ밴드±(atr_sl·0.5); TP1=VWAP, TP2=max(1σ,2.5R) | scalp · `CRYPTO_VWAP_BAND_REVERSION_ENABLED`(ON)·`_ADX_MAX`(20)·`_CLIMAX_MULT`(2.0) |
| **DonchianVolumeBreakout** | 양방향 | 15m·1h추세 | Donchian(20) · vol baseline · RSI14 · EMA20/50 | close>상단/<하단 · 추세 정합 · vol≥1.4×baseline · RSI long<78/short>22 | SL=max(채널경계, entry−1.2·ATR); TP1=1.6R, TP2=2.6R | scalp · `CRYPTO_DONCHIAN_VOLUME_ENABLED`(**코드 ON**, docstring "0" stale) |
| **SessionRangeBreakout** | 양방향 | 15m·1h추세 | UTC 세션레인지(00-06 빌드/07-16 거래) · vol · RSI14 | 거래창 내 · range/ATR∈[0.35,3.0] · vol≥1.3×baseline · 레인지±buffer 돌파 · RSI 78/22 | SL=max(range_mid, entry−1.1·ATR); TP1=1.5R, TP2=2.4R | scalp · `CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED`(**코드 ON**, docstring stale) |
| **VolatilityContraction** | 양방향 | 15m·1h추세 | Bollinger(20,2σ) squeeze · vol baseline · RSI14 | BB 폭<0.55×avg(수축) · vol≥1.5×baseline · 추세 정합 · RSI 78/22 | SL=max(recent_low, entry−sl_mult·ATR, BB_mid); TP1=1.5R, TP2=3.5R(per-symbol sl_mult) | scalp · env 없음(항상 ON) |
| **TrendInitiation** | 양방향 | 1h(trend_phase 소비) | TrendPhase CHoCH/BOS 확정반전 · phase_bias · ATR14 | reversal_kind=CONFIRMED · 3중 정렬(방향×phase×bias 부호) | risk=1.5·ATR; TP1=1.5R, TP2=2.5R | swing · `CRYPTO_TREND_INITIATION_ENABLED`(ON)·`_SL_ATR`(1.5) · score=55+30·conf |

#### 1.2.2 구조 스윕 / 반전 (전략S_swing 재료)

| 엔진 | side | TF | 핵심 지표 | 발화 조건(AND) | SL / TP · RR | env |
|---|---|---|---|---|---|---|
| **WyckoffSpring** | long | 15m | swing_low(TF적응 20/30/50) · vol20 · ATR14 | spring low<swing_low(2봉내) · 종가 reclaim≥swing_low · close>swing_low · spring vol≥1.5×avg · reclaim vol<spring vol | SL=swing_low−0.30·ATR; TP1=1.5R, TP2=3.0R | 없음(정비 OFF 대상 아님, 항상 ON) |
| **WyckoffUTAD** | short | 15m | swing_high · vol20 · ATR14 | 미러(upthrust>swing_high · reclaim≤swing_high · close<swing_high · vol≥1.5×avg) | SL=swing_high+0.30·ATR; TP1=1.5R, TP2=3.0R | 없음 |
| **HTFSwingFailure** | 양방향 | **4h**+15m RSI | 4h swing hi/lo(20봉) · 15m RSI14 · 4h ATR14 | 4h 직전봉이 swing 관통 후 종가 실패 · 15m RSI(short<65 / long>35) · 4h봉 쿨다운 | SL=swing±0.3·ATR4h; TP1=1.5R, TP2=2.5R | `CRYPTO_HTF_SWING_FAILURE_ENABLED`(백테-only 명시) |
| **AlBrooks2ndEntry** | 양방향 | 15m(내부엔진 래핑) | 손절아웃 이력 deque · 내부 신호 | 심볼∈{BTC·ETH·SOL·XRP} · 20봉 내 동방향 손절아웃 · 내부신호 score≥60 · 내부 RR≥1.5 | 내부 신호 좌표 + RR 재정규화(1.5R/3.0R) | 없음(내부 style 상속) |

#### 1.2.3 청산 / 유동성 (전략S_scalp 재료 + 반응형)

| 엔진 | side | TF/소스 | 핵심 지표 | 발화 조건 | SL / TP · RR | env |
|---|---|---|---|---|---|---|
| **LiquidationRecover** | 양방향 | 15m + `liquidation_usdt` | 청산금액(부호) · 10봉 레인지 · vol20 · ATR14 | \|liq\|≥$200k · sweep(직전봉 레인지 관통) · 회복(종가 sweep 너머) · vol≥1.2×avg | SL=sweep 너머−mult·ATR(per-sym); TP1=1R, TP2=2R | 없음(항상 ON) |
| **LiquidityGap** | 양방향 | 오더북 | detect_liquidity_gap · OBI(5레벨) · spread | spread≤30bps · gap≥5bps · OBI 정합(\|obi\|≥0.15) | SL=entry−gap_frac·0.5; TP1=1R gap, TP2=2R(RR 1:2) | `CRYPTO_LIQUIDITY_GAP_ENABLED`(**코드 ON**, docstring "0" stale)·`_MIN_BPS`(5)·`_MAX_SPREAD_BPS`(30)·`_MIN_OBI`(0.15) |
| **NakedPOCRevisit** | 양방향 | 1h POC + 15m | 볼륨프로파일 POC(36봉) · ATR14 · 반전캔들 | naked POC(최근12봉 미관통) · 접근 0.3~1.5·ATR · 반전캔들 | SL=entry∓(atr_sl·0.6); TP1=POC(자석), TP2=±2R | `CRYPTO_NAKED_POC_ENABLED`(ON)·`_APPROACH_ATR`(1.5)·`_MIN_ATR`(0.3) |

#### 1.2.4 펀딩 / 포지셔닝 fade (전략Z 재료 · 대부분 contrarian)

| 엔진 | side | 소스 | 핵심 지표(default) | 발화 조건 | SL / TP · RR | env(default) |
|---|---|---|---|---|---|---|
| **FundingContrarian** | 양방향 fade | funding+15m/1h | funding 극단 0.0005 · ADX<25 · RSI 게이트 | funding≥+thr→short(1h 추세약화)/≤−thr→long · ADX<25 · RSI 25~75 | SL=1.2·ATR; TP1=1.5R, TP2=2.5R | 없음(항상 ON) |
| **FundingFlow** | 양방향 **추세추종** | funding+OI+15m/1h | funding 중립<0.0001 · OI확장≥3% | 중립 펀딩 + OI≥3% + 돌파방향 + vol≥0.7×avg + RSI 28~72 | SL=sl_mult·ATR(per-sym); TP1=1R, TP2=2R | 없음 |
| **LongShortRatioExtreme** | 양방향 fade | LSR(global) | LSR≥2.5→short / ≤0.4→long(절대임계) · ADX<28 | LSR 극단 · ADX<28 · RSI 28~72 | SL=1.0·ATR; TP1=1.5R, TP2=2.5R | `CRYPTO_LONG_SHORT_RATIO_ENABLED`(백테-only 명시) |
| **LongShortRatioFlatFunding** | 양방향 fade | LSR+funding | 위 로직 + funding_flat(±0.00005) 게이트 | LSR극단 × funding flat(유일 +EV 포켓 +0.010R) | 동일 | `CRYPTO_LSR_FLAT_FUNDING_ENABLED` |
| **CrowdFade** | 양방향 fade | crowd LSR vs smart LSR | robust z-score(div=ln(crowd/top)) · \|z\|≥2.0 · taker 전환 | \|z\|≥2.0 · div·z 동부호 · non-panic · taker 정합 · 반전캔들 | `fade_sl_tp` SSOT(SL 1.30·ATR; TP1≈1.38R, TP2≈2.31R) | `CRYPTO_CROWD_FADE_ENABLED`(ON)·`_Z`(2.0) |
| **CrowdedSqueeze** | 양방향 squeeze(돌파편승) | funding+LSR+OI+15m | funding\|≥0.0003 · LSR 편향 · OI≥2% · vol≥1.2× | 반대편 군집 + 돌파방향 진입 · RSI 25~75 | SL=1.1·ATR; TP1=1.6R, TP2=2.6R | `CRYPTO_CROWDED_SQUEEZE_ENABLED`(**코드 ON**, docstring stale) + 7개 세부 env |
| **CVDDivergence** | 양방향 추세추종 | 15m CVD+1h | CVD-가격 divergence(lookback50) · ADX≥20 · +DI/−DI | regular divergence + 추세 정합 + ADX≥20 + vol≥mult | SL=1.2·ATR; TP1=1.5R, TP2=3.0R | swing · 없음 |
| **SpotPerpCVD** | 양방향 fade | 선·현물 taker | robust z(spot-perp div) · \|z\|≥2.0 · perp 추격확인 | \|z\|≥2.0 · div·z 동부호 · non-panic · perp 정합 · 반전캔들 | `fade_sl_tp` SSOT | `CRYPTO_SPOT_PERP_CVD_ENABLED`(ON)·`_Z`(2.0)·`_LOOKBACK`(20) |
| **BasisExtremeFade** | 양방향 fade | basis_pct+OI | basis\|≥0.30% · OI≥2% · 반전캔들 | \|basis\|≥0.30% · OI≥2% · non-panic · 반전캔들 | `fade_sl_tp` SSOT | `CRYPTO_BASIS_EXTREME_FADE_ENABLED`(ON)·`_THRESHOLD`(0.30)·`_OI_MIN`(2.0) |

#### 1.2.5 극단 / 자석 / 밴드 / 패턴 (전략Z 일부 · 잡다)

| 엔진 | side | TF | 핵심 지표 | 발화 조건 | SL / TP · RR | env(default) |
|---|---|---|---|---|---|---|
| **FearGreedExtreme** | 양방향 fade | 15m/1h | F&G 지수 ≤20→long / ≥80→short · ADX<30 | 극단 지수 · 1h 추세 완화 · ADX<30 | SL=1.5·ATR; TP1=2.0R, TP2=3.5R | `CRYPTO_FEAR_GREED_ENABLED` **default-OFF**(부검 −EV n51 −0.267R) |
| **MaxPainPin** | 양방향 fade | 15m(BTC·ETH만) | Deribit max-pain 자석 · OI · ATR14 | spot>maxpain→short/<→long · OI≥100 · non-panic · 반전캔들 | `fade_sl_tp`(RR 미확인 — setup_primitives) | `CRYPTO_MAX_PAIN_PIN_ENABLED`(ON)·`_MIN_OI`(100) |
| **KeltnerRSI** | 양방향 | 5m(우선)/15m | Keltner(20,2.0) · RSI14(70/30) | 하단터치+RSI 50상향돌파→long(미러 short) | SL=1.0·ATR; TP1=1.5R, TP2=2.5R | `CRYPTO_KELTNER_RSI_ENABLED`(**코드 ON**, docstring "0" stale) |
| **FVGSignal** | 양방향 | 5m/15m | ICT 3봉 Fair Value Gap · mid 재방문 | 미채운 gap · mid 터치 · 유리한 종가 | SL=gap 경계∓0.3·ATR; TP1=1.5R, TP2=2.0R | day · `CRYPTO_FVG_SIGNAL_ENABLED`(ON)·`_LOOKBACK`(50) |
| **ElliottWave** | 양방향 | 15m+1h | wave 패턴(wave2 zone) · ADX≥25 · RSI divergence(보너스) | wave 감지·1h 추세정렬·ADX≥25·vol≥mult·재개캔들·RR≥1 | SL=wave1_start±0.3·ATR; TP1=1.618ext, TP2=2.618ext | swing · 없음 |

#### 1.2.6 차트 패턴 (전략B 재료 · 공통 base)

13종 전부 `ChartPatternEngine`(base.py) 상속 — 공통 `evaluate()`: **15m 40봉+ · ATR14 · anti-FOMO 과돌파 거부(\|entry−neckline\|>0.5·ATR)** · TP=측정이동(TP1=0.6·height, TP2=1.0·height) · **swing** · score+3. `requires_trend=True`(지속형)이면 ADX14≥20 요구.

| 패턴 | side | 기하 | ADX게이트 | default_enabled |
|---|---|---|---|---|
| DoubleBottom / DoubleTop | long / short | 2 swing 저점/고점 ≈ + neckline 돌파 | No | **ON** |
| Head&Shoulders / InverseH&S | short / long | 3 swing, head 최고/최저 + neckline | No | **ON** |
| AscendingTriangle / DescendingTriangle | long / short | 평탄 저항+상승 지지 / 평탄 지지+하락 저항 | Yes(≥20) | **ON** |
| RangeBreakout | 양방향 | 양쪽 평탄 레인지 돌파 | No | **ON** |
| CupAndHandle | long | U형 base(깊이≥2·ATR)+handle | No | **ON** |
| **SymmetricalTriangle** | 양방향 | 수렴 삼각(돌파방향) | Yes | **OFF(folklore)** |
| **BullFlag / BearFlag** | long / short | pole≥2.5·ATR + 얕은 flag≤1.5·ATR(TP=pole 측정이동) | Yes | **OFF(folklore)** |
| **RisingWedge / FallingWedge** | short / long | 수렴 wedge(0.03·ATR) | No | **OFF(folklore)** |

folklore 5종(대칭삼각·플래그·wedge) = Lo-Mamaysky-Wang 2000 근거 "순수 geometry 방향 edge 없음" → default-OFF weapon-toggle(env=1 가역).

#### 1.2.7 반응형 Tier1 이벤트 엔진 (WS 구동 · 전략S_scalp 일부)

WS 프레임(`forceOrder`·`depth`·`markPrice`)을 소비하는 저지연 이벤트 엔진. 라이브 배선은 enqueue-only(§1.7).

| 엔진 | side | 이벤트 | 임계(default) | 발화 조건 | SL / TP · RR | env |
|---|---|---|---|---|---|---|
| **Tier1LiquidationReentry** | 양방향 역행 | forceOrder | min $1M · delay 60s · pending TTL 300s | 청산≥$1M → queue → delay 후 poll fire(SELL청산→long) | TP +2%/SL −1% = **RR 2.0** · score 70 | `CRYPTO_LIQUIDATION_MIN_USD`(1e6)·`_REENTRY_DELAY_SEC`(60)·`_TP_PCT`(0.02)·`_SL_PCT`(0.01) |
| **Tier1OBIExtreme** | 양방향 추종 | depth+trade flow | OBI\|≥0.5 · TFI age≤500ms | \|OBI\|≥0.5 + TFI 동부호 confluence | TP +0.7%/SL −0.4% = **RR 1.75** · score 68 | `CRYPTO_OBI_EXTREME_THRESHOLD`(0.5)·`_TFI_MAX_AGE_MS`(500) |
| **Tier1FundingCliff** | 양방향 fade | markPrice | funding\|≥0.0005 · 정산 600s 전 | \|rate\|≥thr + 정산창 내(rate>0→short) | TP +0.6%/SL −0.4% = **RR 1.5** · score 65 | `CRYPTO_FUNDING_CLIFF_THRESHOLD`(0.0005)·`_PRE_SETTLEMENT_SEC`(600) |

3엔진 공통 dispatcher 게이트 = `CRYPTO_TIER1_ENABLED`(default 1) · per-symbol 쿨다운 `CRYPTO_TIER1_COOLDOWN_SEC`(300s) · 우선순위 liquidation>obi>funding.

#### 1.2.8 multi_tf 분봉 scalp / day 엔진 (반응형 + 계획형 걸침)

공통 `_common.py`: 심볼 allowlist(BTC·ETH·SOL·XRP) · `htf_trend_bias`(1h EMA20/50) · L1 정렬 게이트.

| 엔진 | side | TF | 핵심 지표 | 발화 조건 | SL / TP · RR | env |
|---|---|---|---|---|---|---|
| **Scalp1m** | 양방향 | 1m(fallback 15m) | EMA9/21 cross · Stoch(14,3,3) · vol5 | EMA cross · **L1 정렬** · Stoch 방향 · vol≥1.5×avg5 | SL=1.0·ATR; TP1=1.5R, TP2=2.5R | `CRYPTO_SCALP_1M_ENABLED`(ON)·`_VOL_MULT`(1.5)·`_RR_TARGET`(1.5) |
| **Scalp1mAlma** | 양방향 | 1m | ALMA(9,0.85,6) breakout · Stoch | ALMA 돌파 · **L1 정렬** · Stoch 골든/데드크로스 · vol≥1.5× | SL=1.0·ATR; TP1=1.5R, TP2=2.5R | `CRYPTO_ALMA_STOCH_ENABLED`(**코드 ON**, docstring stale) |
| **Scalp3m** | 양방향 fade | 3m | BB(20,2σ) · RSI14(35/65) | 하단BB 터치+RSI<35→long(미러) · **L1 게이트 없음**(MR) | SL=1.5·ATR; TP1=1.5R, TP2=2.5R | `CRYPTO_SCALP_3M_ENABLED`(ON)·RSI 35/65 |
| **Day5m** | 양방향 | 5m | Supertrend(10,3) flip · vol10 | Supertrend flip · **L1 정렬** · vol≥1.2×avg10 | SL=min(ST선, entry−0.5·ATR); TP1=1.5R, TP2=2.5R | day · `CRYPTO_DAY_5M_ENABLED`(ON) |
| **Day15m** | 양방향 | 15m+1h | 1h EMA20/50 정렬 · 15m ema20 눌림 · 돌파 | HTF 정렬(intrinsic) · 눌림±1.0% · 돌파 트리거 | SL=swing±0.5·ATR; TP1=2.0R, TP2=3.5R | day · `CRYPTO_DAY_15M_ENABLED`(ON) |
| **MTFConfluenceSwing** | 양방향 | 1h+4h | 4h·1h EMA20/50 정렬 · RVOL≥1.5 · RS 백분위 | **K-of-N 다인자**: 4h+1h 정렬·눌림±1.5%·RVOL≥1.5·트리거·RS≥60 | SL=1.8·ATR(1h); TP1=2.5R, TP2=3.5R | swing · `CRYPTO_MTF_SWING_ENABLED` **default-OFF**(엔진 내부 게이트 `env_flag(...,default=False)` `mtf_confluence_swing.py:138`) — 단 plugin **registry** 상으로는 default-ON임(`crypto_engine_taxonomy.py:181` spec `default_enabled=True`). 즉 MTF의 OFF는 plugin default가 아니라 엔진 자체 env 게이트다. taxonomy에서 `default_enabled=False`인 plugin은 **6개**(FearGreed `:173` + folklore 차트 5종: SymTriangle `:190`·BullFlag `:192`·BearFlag `:193`·RisingWedge `:194`·FallingWedge `:195`) |

---

### 1.3 스캔 경로 — 신호에서 enqueue까지

scan-loop(`loops.py:998 _scan_loop`, 30s)가 심볼별로:
1. 활성 엔진 전부 `evaluate(snapshot)` → 발화 후보 `candidates` 수집(lifecycle 필터·shadow 분리 적용).
2. `chosen = argmax(analysis_score)` — 최고 점수 신호 선택.
3. `build_entry_decision(chosen, candidates, snapshot)`(`engine_profile.py:1320`):
   - **conviction** = 후보 근거를 TF 독립성(√N_eff)으로 결합(`compute_conviction`; ⚠️ AUC≈0.49 무변별 — veto 아닌 순위신호로만).
   - **effective_breadth tilt(④-D′)** = C-slice 증거(sq_score·scenario_pa·of_state·zstr) + conviction을 결합해 `analysis_score`에 ±5점 tilt 실교체(`entry_evidence.apply_evidence_tilt`; env `CRYPTO_ENTRY_EVIDENCE_TILT` default ON, =0시 byte-identical). Tier1 등 profile-unverified 엔진은 conviction 제외.
   - **전략 태깅** = `resolve_signal_owner(engine, regime_ctx)` → `carry["strategy_id"]`·`carry["fire_mode"]`. 실패해도 enqueue 비차단(fail-soft, 단 무로그 침묵 금지 — logger.warning).
   - `maybe_enqueue_scenario(snapshot, side, engine, carry=...)` 호출.

`analysis_score_raw`(엔진 원점수)는 학습 귀속 분리용으로 별도 carry.

---

### 1.4 시나리오 조립 — zone 좌표 geometry

`build_zone_scenario`(`zone_scenario.py:58`)는 엔진이 준 **방향만** 받아 03의 SR band 경계에서 진입 좌표를 산출한다(ATR 배수 아님 — 구조가 좌표를 정한다).

**scenario_type 라우팅(`_route_scenario_type`):**
- `_BREAKOUT_RETEST_ENGINES` + long → `breakout_retest_long`(S1)
- `_SWEEP_RECLAIM_ENGINES`(Spring/UTAD/HTFSwingFailure/LiquidationRecover/Tier1LiquidationReentry) + long/short → `sweep_reclaim_long/short`(S2)
- `_BREAKDOWN_SHORT_ENGINES` + short → `support_breakdown_short`(S3)
- 그 외(SupportBounce/TrendPullback·AlBrooks/MaxPain carve-out·미등록) → `""`(legacy MR 폴백)

named 시나리오는 전부 **동일 MR retest 기하 + tight SL**(broken/swept zone 바로 너머 = single-leg). anti-FOMO 도리상 event-entry(돌파 즉시) 대신 retest-entry로 통일 → **7-상태기계 불요 확정**(엔진 firing이 이벤트 검출 수행).

**geometry(long; short 미러):**
- `target` = nearest_support(스타일 TF), `opposite` = nearest_resistance. 스타일→TF: scalp(1m·5m·15m) / day(15m·1h) / swing(4h·1d·1w).
- `enter1 = target.hi`, `enter2 = cross-TF 더 깊은 지지.hi`(평단; tight 모드는 None), `structural_sl = floor_zone.lo − buffer·ATR`(buffer default 0.25×ATR), `tp = enter1 위 최근접 구조`(overhead min).

**하드 게이트(순서):**
1. **side/engine/mark/srmap/style 유효성** → 무효 시 None + block_reason 기록.
2. **straddle 차단** — target이 현재가 관통 band거나 target=opposite → None(즉발 추격 차단).
3. **born_pct 불변식(S0 최고위험)** — long `enter1<mark` / short `enter1>mark` 아니면 None. 진입가가 현재가로 *되돌아옴* 강제 = 끝물 FOMO 재진입(−18.5R) 원천 차단.
4. **좌표 불변** — long `structural_sl<enter1<tp`(∧ enter2면 sl<enter2<enter1); short 미러.
5. **최소 SL 거리** — `|enter1−structural_sl| < min_sl_pct·enter1`(stop_floor 노이즈 플로어 재사용, default 0.0035)이면 None(즉시손절 위험).
6. **room 게이트** — `compute_expected_net_r`로 room 산출 시 부족(room_fav_r≤2×fee)이면 None.
7. **-EV 게이트(EV Stage-1)** — `is_negative_ev(entry_rr, p_win)`이면 None. EV = `p_win×RR − (1−p_win)×1R`.
   - 2-leg는 계획 평단(정적 0.6/0.4 blended)으로 RR 평가(leg1→deep-SL 과소평가 교정, enqueue↔fire 동일 SSOT).
   - `p_win` = `resolve_entry_p_win(engine, style)` — engine_health TTL 캐시 shrunk 승률. 회귀형 prior `CRYPTO_EV_PRIOR_REVERT`=0.55, 추세형 `CRYPTO_EV_PRIOR_TREND`=**0.505(임시 baseline)**, shrink_k=5000(현 default). 문헌값 0.40·k150/70은 env override로 즉시 복귀 가능 — **추세형 EV 차단은 알고리즘 미완성으로 임시 un-gate**(대표님 판정; Stage-2 봇 paper 실측 후 재도입). SEQ_RR_ABS_MIN=1.0(p_win 미설정 시 breakeven 0.5 유도 = 현행 RR<1 컷 byte-identical).

산출된 `ZoneScenario`는 carry(conviction·entry_evidence·analysis_score·regime_verdict·strategy_id·fire_mode 등)를 실어 큐로 간다.

---

### 1.5 시나리오 큐 생애주기 — 2-pass 비동기 상태기계

`scenario_queue.py`(P0 backbone)가 `pullback_queue` 패턴을 차용(cross-process fcntl lock · atomic save · TTL evict · decision_id join). 디스크 SSOT = `data/state/scenario_queue.json`.

**상태 전이(`_next_state_meanreversion`):**
```
WATCH            ── mark가 target zone 근접(≤ approach_k·ATR, k=0.5) ──▶ APPROACH_CONFIRM
APPROACH_CONFIRM ── mark가 enter1 터치 ──▶ ENTER_1  (leg1 fire)
ENTER_1          ── enter2(더 깊은 zone) 터치 ∧ SL 미돌파 ∧ 대기창 내 ──▶ ENTER_2  (leg2 평단 fire)
ENTER_1/ENTER_2  ──▶ MANAGE  (position_monitor 인계 — terminal, evict)
진입 전(WATCH/APPROACH) ── SL 돌파=INVALIDATED | thesis 반대 R배수 달아남=RUNAWAY | TTL 만료=EXPIRED ──▶ ABORT
```

**임계(env, style-aware):**
- `approach_k`=0.5×ATR · `runaway_k`=1.5×R(style 무관 — R이 이미 정규화) · `leg2_window`=30분.
- **TTL(진입 대기 수명)** style-aware: scalp 60분 / day 240분 / swing 1440분(`CRYPTO_SCENARIO_TTL_MIN` global override).
- **진입 후 SL 소유권은 position_monitor** — ENTER_1/2에서 SL 돌파는 abort-evict 금지(무보호 고아 차단), MANAGE로 인계.

**dedup / replace / cooldown:**
- dedup 키 = `(symbol, side, trade_style)`(engine 제거 — argmax 흔들림 다중적재 방지). 같은 키 active 존재 시: 새 후보 score가 active+margin(5) 우월 ∧ 진입 전이면 **replace**(좌표·engine 갱신, 식별/상태/TTL/fire_block 보존), 아니면 suppress.
- **zone cooldown** — terminal ABORT(runaway/invalidated) 후 동일 zone(±0.4% 버킷) 재적재 차단: scalp 15분 / day 60분 / swing 240분(`CRYPTO_SCENARIO_FAIL_COOLDOWN_MIN`). structure 변화(enter1 이동→다른 버킷)면 자동 우회.

**fire-block abort** — fire가 N회(`CRYPTO_SCENARIO_FIRE_BLOCK_ABORT_N`=3) *연속* 확정차단(blocked/skipped/rejected)이면 구조적 doomed로 terminal evict. 1~2회는 drift로 revert+재시도. leg2 확정차단 시 leg1 포지션은 MANAGE 인계(고아 0), leg1은 ABORT.

**fire-after-save 멱등** — ENTER 전이 시 fire를 defer해 `_save` 커밋 *후*에만 발주. save 실패 시 fire 안 함(state·fired_legs 미커밋 = double-fire 차단). `fired_legs`로 crash/재실행 중복 발주 방지. corrupt record는 per-record 격리 evict.

**pre-ENTER 안전게이트** = `entry_gate_fn`(news 등) — ENTER 전이 시점에 방향무관 안전 차단. 차단이면 전이 보류(churn 0), 예외는 보류(fail-CLOSED). 미제공=게이트 없음.

**approach observe** — WATCH→APPROACH 전이 시 `classify_approach_character`(orderly/panic·thesis_aligned)를 transition에 기록(observe-only, 게이트 안 함).

---

### 1.6 fire 재검증 — 좌표 재앵커 + 전략 재판정 + thesis

watcher-pass가 ENTER 전이 시 `_fire(rec, leg, mark)`(`pipeline.py:425`) 콜백을 호출한다. 순서:

1. **좌표 재앵커/free-fall**(`refresh_fire_coords`, `zone_scenario.py:407`) — fire 시점 fresh snapshot으로: ① free-fall(진입측 구조 전무 = 칼받기) → skip. ② stale 낙관 TP(enter1↔frozen_tp 사이 새 반대구조) → 그 구조로 TP 재앵커(binary block 폐기). SL/TP 나머지는 frozen 유지(R_unit 불변 → blow-out 경로 없음). lookahead 없음(현재 mark만).

2. **전략 fire-time 재판정(S3, `pipeline.py:475`)** — 큐 체류 중 국면 뒤집힌 dip을 여기서 강등(역국면 dip HARD_SL 실제 발화 경로). `resolve_signal_owner` 재실행 → 태그 변경 시 rec 사본 갱신 + 원본 write-back(block-revert/재시작 후 '마지막 증거 기반 판정' 유지) + journal. **증거 기반 한정(safety F1)**: trend_phase 미산출이면 full re-resolve skip(fail-open이 birth-강등 R을 무증거 E 복권시키는 경로 차단) — 단 birth owner의 entry_condition/state는 demote-only 검사. 강등/승격 모두 신호는 산다(도리#1 보존).

3. **build_scenario_signal**(`scenario_fire.py:69`) — rec→MARKET 진입 `TradeSignal`. entry=현재 mark(가격이 zone 도달 = 끝물 추격 아님), SL=structural_sl, TP1=tp, TP2=tp+0.5×(tp−mark). `engine_name="ZoneScenario"`(학습 격리 — scenario-timed 성과가 원엔진 net-R 오염 방지), 원엔진은 `source_engine` 보존. **결정론 coid**(`sc-<sha1(scenario_id|symbol|side|leg)>`) — lost-response 후 재발주 중복체결 차단(거래소 dedup -4116). `strategy_id`·`fire_mode` carry.

4. **thesis 재검증(`build_thesis`, `thesis_builder.py:189`)** — fire-time fresh veto:
   - **D1 좌표 무결성** = long `sl<mark<tp` / short 미러. 위반 → None(발주 금지).
   - **D2 EV(활성 HARD)** = `is_negative_ev(rr, p_win)`. 2-leg는 blended 평단 RR. **enqueue와 동일 EV SSOT**(이원화 제거).
   - **D3 regime** = **hard-veto 폐기**(도리#1 site3). 추세추종 counter-trend도 발화. regime_verdict_fire는 journal/observe만.
   - **D4 eligibility** = observe-only(veto 아님, defer). **D5 conviction** = OFF(AUC 0.49 무변별).
   - **D6 approach_panic** = **SOFT**(차단 대신 score_penalty 감점 → executor classify_grade 합류). 유일 SOFT disqualifier.
   - **D7 over_extension** = thesis 미평가(executor SSOT, 이중평가 회피 · default OFF dormant).
   - 미지 disqualifier = HARD(fail-closed). thesis build 예외 = fail-CLOSED skip.
   - `is_valid` = HARD disqualifier 없음 ∧ symbol ∧ side 정합. False면 "blocked" → scenario_queue leg revert+retry(무발주).

5. **zone_aux 품질/adx 게이트**(`evaluate_zone_aux_gates`) = binary block 폐기 → score_penalty 합류(S4b). thesis soft penalty + zone_aux penalty 합산 → executor로 전달(단일 classify_grade 차감).

6. **executor.execute_signal**(07) — full gate(kill/duplicate/fee_edge/SEQ/regime_side/risk). risk_submit 직행 금지(게이트 우회 차단).

---

### 1.7 반응형 경로 — WS 급변의 단일경로 합류

WS fast-path runner(`fast_path_runner.py`, 별도 스레드, env `CRYPTO_WS_FAST_PATH_ENABLED`; paper 모드 skip)가 4개 스트림을 소비:
- `depth`(OBI) → Tier1OBIExtreme · `markPrice`(funding) → Tier1FundingCliff · `forceOrder`(청산) → Tier1LiquidationReentry(delay poll) · `aggTrade`(TFI) → OBI confluence.
- 별도로 WS-scalp(multi_tf) 신호도 이 스레드에서 처리.

**핵심 실증(06_reactive plan.md slice-1 probe 확정):** 발화한 Tier1/scalp 신호는 `_fast_path_signal_handler`(`bot.py:990`) → **`route_fast_path_signal_to_scenario`(`loops.py:574`) → build_entry_decision → maybe_enqueue_scenario 로 enqueue-only** 합류한다. 즉 **반응형도 시나리오 큐를 경유**하며, fire 좌표는 zone 구조좌표라 fast_path 신호의 mid±pct SL/TP는 fire에 무관(★메타발견: signal SL ≠ fire 권위).

- **즉시발주 경로는 dormant** — `Tier1Dispatcher`(`tier1_dispatcher.py`, executor 직결·큐 우회)는 라이브 코드 어디에서도 인스턴스화되지 않는다(grep 0건, test-only). 06_reactive structure.md의 "tier1_dispatcher→execute_signal 직행" 서술은 dormant 클래스 계약을 가리키며, 실 배선은 enqueue-only. 이유 = 끝물추격(born_pct) 방지 + 단일경로 도리.
- 반응형 안전 불변(scan/WS-scalp 정합): kill_switch(우회 절대금지)·event/session guard·grade C·orphan 진입차단 전부 적용(fail-CLOSED). full snapshot 미조달(최초 scan 전)·봇 OFF = fail-soft skip. dedup = scenario_queue 키 + duplicate_guard.
- (dormant) Tier1Dispatcher 계약: per-symbol 쿨다운 300s · 우선순위 liquidation>obi>funding · `asyncio.to_thread` offload(WS 루프 미차단).

---

### 1.8 발화 귀속 — strategy_id · fire_mode 영속

`carry`의 `strategy_id`/`fire_mode`가 enqueue→journal(`enqueue`/`strategy_reresolve` 이벤트)→scenario record→fire 시 TradeSignal→**OrderRequest seam**(`executor.py:960` 조립·`:985` `strategy_id=` 주입, 생성자 주입 d636e29, leg2 관통 211ed33)→Position으로 영속된다. 이 태그 2줄이 max_concurrent 캡·S5 by_strategy 성적표·재시작 영속을 동시 해결.

- **E-fire** = 엔진 소속 전략 존재 + 조건 충족. **R-fire** = 무소속/조건 전멸 → 전략R scout 0.25×. **S-fire** = S7 미구현.
- **S5 by_strategy rollup**(2026-07-07) = 태그 학습층 관통(`by_strategy` guarded 코호트, untagged 격리). TrendInitiation 로스터 등재, BREAKOUT 등재+HTF-veto 면제.
- catchall(전략R) 정비 OFF 시 무소속 신호는 drop이 아니라 `(None,"R")` 태깅만 되고 소비층이 scout 캡을 무발동한 채 진행(§6 빈 레지스트리 parity — 비권장 구성).

**선언 ≠ 실권한(근본 미완):** 전략층은 선언은 하나 실권한이 빔 — ① engines 미소유(엔진이 사실상 단독 발화, S-fire=S7 잔여) ② gate 14키 중 일부만 라이브 소비 ③ manage_policy 소비처 0(dead). "엔진 최하류 발화 → 전략 상류 소유" 방향 역전이 04·05 공동 미완.

////

## Part 2 — 진단과 정점 재설계

### 2-1 진단

전면 감사(SYSTEM_FLOW_MAP Part B, 4렌즈)와 본 백서 실코드 정독 결과, **골격(전략→시나리오→반응형, 단일경로)은 외부 합의와 정합하며 S0=0**이다. 재설계는 골격 폐기가 아니라 아래 6개 결함의 **완결**이다.

**(A) 전략 라이브러리 커버리지 구멍 — 국면×스타일 매트릭스가 반쪽.**

현 6전략을 국면×스타일로 배치하면 공백이 드러난다:

| 국면 \ 스타일 | scalp | day | swing |
|---|---|---|---|
| **추세(markup/markdown)** | (WS scalp — 발화만) | **B_breakout** | **A_pullback** |
| **레인지/chop** | Scalp3m·VWAPBandRev(엔진만) | **∅ 전략 없음** | **∅** |
| **극단/역행** | S_scalp(청산) · **Z(정비 OFF −12R)** | ∅ | S_swing(스윕) |

- **레인지/chop 전략 부재** — chop에서 도는 유일한 것은 fade 엔진들인데 전략 소속이 Z(정비 OFF)뿐. 레인지 국면을 커버하는 ACTIVE 전략이 없어, chop 시 추세 전략(A/B)이 역국면 강등되면 R-fire scout로만 흐른다.
- **숏 edge 미검증** — `_BREAKDOWN_SHORT_ENGINES`·Breakdown·UTAD는 short-edge-unproven([[feedback_short_edge_unproven]]). setup-driven이라 방향철학엔 부합하나 cohort 실측 전.
- **추세 스캘핑 승률 ~36%** — HTF 미정렬 chop + RR 1:1 breakeven 미달이 근본(L1 게이트로 부분 봉합, 과거 데이터 오프라인 백테 실측으로 확정 대기).
- **Z 정비 OFF의 공백** — 극단 fade의 day/swing 커버리지가 통째로 비어 있음(Z는 scalp만).

**(B) 엔진 중복·과잉 — fade family가 N_eff를 붕괴시킨다.**

contrarian/fade 엔진이 8종(FundingContrarian·LSR·LSRFlatFunding·CrowdFade·SpotPerpCVD·BasisExtremeFade·MaxPain·FearGreed) — 모두 "군중 과포지션 → 역행"의 변주다. ρ̄가 높아 `N_eff≈1.9`(SIGNAL_SCENARIO_REDESIGN), conviction AUC 0.49(무변별). 이들이 동시 발화하면 argmax가 하나만 뽑지만 근거 독립성은 착시다. 반면 이 다양성 자체는 [[feedback_signal_diversity]] 도리상 통합 금지 대상 — **문제는 엔진 수가 아니라 결합기가 상관을 이중카운트**하는 것.

**(C) 발화 품질 결함.**

- **born-runaway** — 라이브 관측 reach_rate 0.093, runaway 96%(born_pct 0.963). momentum 엔진 신호가 이미 enter1+runaway_k·R 너머에서 태어나 zone 풀백 도달 불가. **zone-풀백 진입 모델이 momentum 엔진 대부분에 부적합**(planner가 먼 구조 zone을 배정한 결과).
- **style/label 불일치(§3-J latent coupling)** — Spring/UTAD/Elliott/NakedPOC는 `trade_style="swing"`을 방출하면서 threshold_resolver를 `"scalp"` 리터럴로 호출. 현재 무해하나 style별 resolver 튜닝 시 swing 엔진이 scalp 임계를 받는다.
- **doc/code default 표류(6건)** — LiquidityGap·CrowdedSqueeze·Donchian·SessionRange·Scalp1mAlma·KeltnerRSI의 docstring "default 0"이 코드 default ON과 상충. 운영자가 "꺼져있다"고 오판할 위험.
- **선언≠실권한** — 전략 engines 미소유로 엔진이 사실상 단독 발화(E-fire는 사후 태그). S-fire(K-of-N 합의)는 미구현(S7).

**(D) EV 게이트 임시 un-gate** — 추세형 PRIOR_TREND=0.505·k5000는 문헌값(0.40·k150/70)을 우회한 임시값. 과거 데이터 오프라인 백테 실측으로 문헌값 복귀·교체하기 전까지 추세 신호의 진짜 −EV가 통과 가능.

**(E) 시나리오 상태기계의 정직한 미봉합** — reclaim/sweep wick 깊이·retest 깊이·approach_k·enter2 도달률이 전부 placeholder(env). 데이터 결정 대기(0-A).

**(F) 백테-라이브 패리티 부재(F2)** — 시뮬레이터가 scenario/thesis/EV/risk를 미경유(P4에서 부분 봉합). 전략 EV·승률 prior를 백테로 검증 불가.

---

### 2-2 자료조사

**(가) flow research 흡수(다출처 교차, 각 research.md):**
- **다전략 allocation = risk budgeting > 순수 성과가중**(학술 주류; ERC — 순수 성과가중은 집중·과최적화). 단 ERC는 닫힌 해 없음 + 스트레스 시 상관→1 수렴(분산 소멸). [arXiv 2603.15511] · [AQR Risk Parity].
- **Meta-labeling = 조건부 유효**(만능 아님) — 규칙기반 primary의 오탐 청소에만 도움, end-to-end ML primary엔 개선 불가. 우리 EV 게이트+shrinkage-Kelly가 이미 **meta-labeling의 결정론적 등가물**(방향=엔진, 실행여부·크기=게이트). → **ML meta-model 신설 = 과설계(기각)**. [Hudson&Thames] · [QuantConnect].
- **차트패턴 = 정보 운반하나 정보≠수익**(Lo-Mamaysky-Wang 2000) — edge는 확인조건(volume·location·HTF). folklore 방향 trigger 차단이 정당. Mt.Gox 실증(Springer 2025): 패턴 edge는 2011-14 비효율 초기시장 한정 → 오늘날 BTC/ETH 선물 edge 가정 금지.
- **시나리오 FSM** — Nautilus FillModel(prob_fill_on_limit Bernoulli) · triple-barrier/first-hitting-time(López de Prado) 시나리오 terminal 3-set 동형 · Freqtrade timeout/doomed-evict/cooldown/dedup — 현 구현이 이미 자체 재발명. **이벤트버스 전면 전환 = 복잡도 대비 edge 이득 없음(기각·기술 재판정)** — 현 2-pass 상태기계가 FillModel·triple-barrier terminal 3-set·timeout/doomed-evict/cooldown/dedup을 이미 동등 구현하고 단일 주문경로 불변식이 충족돼 있어, 전면 재작성은 지연·신규 장애 모드·배선 복잡도만 더하고 예측 edge를 늘리지 않는다(자원 제약이 아니라 이득 부재가 기각 근거).
- **LLM 알파 = hype 실증**(Profit Mirage·Alpha Illusion, cutoff 이후 Sharpe 51~62% 붕괴) → LLM은 확장이 아니라 가드 완결.

**(나) WebSearch 신규 보강(2026-07):**
- **국면 적응 배분이 현행 best practice** — trend-following in trending / mean-reversion in ranging / scalping in high-vol / 저변동성=장기(regime-switching으로 노출 동적 조정). 우리 국면×전략 매트릭스와 정합. [luxalgo · alphaarchitect · quantinsti HMM+RF].
- **momentum + mean-reversion 50/50 블렌드가 국면 전반 스무딩** — 등가중 블렌드 Sharpe 1.71/연 56%, BTC-neutral residual mean reversion Sharpe ~2.3(post-2021). → **단일 스타일 편중보다 국면-직교 전략 조합**이 우월(우리 fade family를 하나의 "레인지 전략"으로 묶고 추세 전략과 직교화할 근거). [Medium/briplotnik systematic crypto].
- **조건부/시나리오 주문 = 사전 규칙 자동실행**(WATCH/APPROACH 명시 프레임워크는 업계 표준 용어 아니나, "conditional area가 true일 때만 알고리즘 active" = 우리 2-pass 상태기계와 동형). 우리 born_pct 되돌림 강제는 업계 conditional order보다 엄격한 anti-FOMO 계약. [algotradinglib OMS · iongroup multi-venue conditional].

> 근거 검증 유의(§7-2): 위 SNS/블로그 Sharpe 수치는 단일출처·미검증 — load-bearing 파라미터로 쓰지 않고 방향 근거로만. 파라미터는 문헌/실측만.

---

### 2-3 정점 재설계

**재설계 원칙:** 골격 유지, 6결함 완결. 불변식(단일경로·kill·소프트 regime·no-lookahead) 위에서.

#### 2-3-1 전략 포트폴리오 매트릭스 — 국면×스타일 커버리지 완결

전략을 **국면(추세/레인지/역행) × 스타일(scalp/day/swing)** 9셀 매트릭스로 재정의하고, 각 셀에 정확히 하나의 상호배타 ACTIVE 전략을 배치(catchall R 제외):

| 국면 \ 스타일 | scalp | day | swing |
|---|---|---|---|
| **추세** | T_scalp(WS: Scalp1m/Alma·Day5m — L1 정렬 필수) | B_breakout_day(현행) | A_pullback_swing(현행) |
| **레인지** | **R_range_scalp(신설)** = Scalp3m·VWAPBandRev·KeltnerRSI·Keltner (ADX<20 게이트) | R_range_day(신설, 후속) | — |
| **역행** | S_sweep_scalp(현행)·**Z 재설계** = fade family(risk-budget 캡) | — | S_sweep_swing(현행) |

핵심 = **fade family(8엔진)를 하나의 "레인지/역행 전략"으로 번들**하고 전략-레벨 risk budget으로 캡(개별 엔진 독립 유지 = 다양성 보존, 단 합산 리스크는 하나의 예산). Z 부활은 capitulation 확증 재설계로만(reversal 엔진 흡수).

**전략-레벨 risk budget 층(P3-4, risk budgeting 학술 정합):**
```
각 StrategySpec 에 risk_budget_pct 필드 추가(성과가중 아님 — 리스크 기여 배분).
08 risk_engine 소비: heat 계산 시 strategy_id 별 Σrisk ≤ strategy.risk_budget_pct·equity.
  스트레스(상관→1) 인지: 동방향 바스켓은 correlation-adjusted heat(F4)로 예산 조기 소진.
데이터 선행: S5 by_strategy 성적표(백테 패리티 F2가 생성하는 오프라인 net-R 포함, 정비 on/off 근거) → budget 배정.
```

#### 2-3-2 엔진 계약 표준화

모든 엔진이 준수하는 단일 `EngineContract`(현재 암묵) 명문화:
```
evaluate(snapshot) -> Optional[SignalOpinion]
  SignalOpinion = { side, setup_type, confidence[0,1], native_style, native_coords(관측용) }
  - side: setup 소유(지지→롱). 방향 veto ZERO.
  - native_style ≡ threshold_resolver 호출 style (label/resolver 불일치 원천 제거, §3-J).
  - fire 좌표 권위는 zone_scenario(엔진 coords는 관측/reactive 참조만).
  - default_enabled 는 taxonomy SSOT 단일 소스(docstring drift 6건 정정 = 코드값으로 통일).
```
- **결합기 상관 할인** — conviction/effective_breadth를 `IR=IC·√N_eff`, `N_eff=N/(1+(N−1)ρ̄)` 실측 ρ로(현 Equal 가중 위 side_corr 실측). fade family 이중카운트 해소. conviction AUC는 **과거 데이터 오프라인 백테로 검증** → >0.55 통과 시 배선(미통과 시 순위신호로만, veto 승격 금지 — 라이브 병행 관측 아님).
- **born-runaway 처방** — momentum 엔진(reach_rate 낮음)은 zone-풀백 부적합 판정 → 엔진별 라우팅: 구조-레벨 엔진만 zone retest, momentum-impulse 엔진은 reactive 즉시좌표(단 단일경로 enqueue 유지) 또는 reachability filter. 이것이 zone 모델의 근본 미스핏 해소. **⚠️ 선결 계약(현 코드와의 모순):** "momentum-impulse 엔진 즉시좌표"는 진입가가 현재가 근처/추격 방향이 되므로 **현행 born_pct 불변식(`zone_scenario.py:238-239`/`265-266`, 되돌아옴 강제)과 정면 충돌**한다 — 현 코드는 모든 enqueue 경로에 born_pct를 무차별 적용하므로 즉시좌표는 그대로면 `_blk("born_pct")`로 전량 차단돼 **구현 불가**하다. 따라서 이 처방은 **zone 적합성 라우팅의 정식 계약**으로 설계한다(이행용 임시 플래그 아님): 엔진을 born_pct-적합(구조-레벨 retest)과 born_pct-부적합(momentum-impulse 즉시좌표)으로 라우팅하고, 후자에는 `born_pct` 되돌림 강제 대신 momentum-impulse 전용 좌표 계약을 항구 규칙으로 부여한다. 단 즉시좌표는 끝물추격(−18.5R) 재발 위험을 여는 S0-인접 변경이라, ⓐ reachability filter(도달 불가 신호를 애초 억제 — 면제 없이 도리#3 보존)를 기본 채택하고 ⓑ 즉시좌표 라우팅을 쓸 경우 스코프를 momentum-impulse 엔진으로 명시 한정 + 별도 게이트 캡한다. 어느 쪽이든 교체 전 과거 데이터 오프라인 백테로 reach_rate·born_pct 분포를 검증한다.

#### 2-3-3 시나리오 상태기계 재설계(의사코드 수준)

현 2-pass(scan enqueue ↔ watcher fire)는 유지(이벤트버스 기각). 재설계 = **파라미터 데이터 결정 + S-fire 물질화 + one-path-two-clocks**.

```
# S-fire (S7) — 엔진 단독발화 소멸의 종점
def resolve_fire(candidates_window, strategy):
    if strategy.fire.k_of_n:                       # 전략 합성 발화
        agree = [c for c in candidates_window       # 같은 symbol·side, 동시성 윈도우 내
                 if c.engine in strategy.engines and c.side == side]
        if len(distinct_engines(agree)) >= strategy.fire.k_of_n:
            return SFire(strategy, evidence=agree)  # S-fire > E-fire (합의=강한 증거)
    return EFire_or_RFire(...)                       # 현행 경로

# named-scenario 좌표 정밀화 (Stage-2, 데이터 결정 — 하드코딩 금지)
approach_k   = calibrate_from_backtest(reach_rate_distribution)  # 과거 캔들 replay, 현 0.5 placeholder
runaway_k    = calibrate_from_backtest(missed_vs_stopped)        # 오프라인, 현 1.5
enter2_reach = calibrate_from_backtest(leg2_fill_distribution)   # 오프라인 enter2 도달율

# EV 게이트 정상화 (과거 데이터 오프라인 백테 실측 후 즉시 교체)
p_win_trend  = 0.40   # 문헌값 복귀 (현 임시 0.505)
shrink_k     = {swing:150, scalp:70}                            # 현 임시 5000
# → is_negative_ev 가 추세형 −EV 재차단 (enqueue·fire·seq 3점 동일 SSOT)

# one-path-two-clocks (F2 — 백테 패리티)
simulator.replay(candles):
    signal = engine.evaluate(snap)                 # 동일 함수
    scenario = build_zone_scenario(snap, side, engine, p_win=setup_prior)  # 결정론 p_win 주입
    transition = evaluate_scenario_pass(...)       # 동일 상태기계, 캔들 클록
    thesis = build_thesis(rec, leg, mark, snap)    # 동일 EV/게이트
    → EV·grade·risk 패리티 (라이브 함수 직접 호출, 클록만 교체)
```

**상태기계 자체는 재설계 불요**(7-상태기계 불요 확정 유지 — 엔진 firing이 이벤트 검출 수행). 재설계 대상은 (1)파라미터를 placeholder→과거 데이터 오프라인 백테값으로 교체, (2)S-fire 배선, (3)엔진별 zone 적합성 라우팅.

---

### 2-4 이행 경로

의존성 순(SYSTEM_FLOW_MAP 로드맵 P2~P6 정합). 업그레이드는 구 로직을 살려둔 관측 병행이 아니라 **전면 교체**로 완결한다 — 각 단계는 검증(과거 데이터 오프라인 백테·백테 패리티 replay·적대 REFUTE·pytest)을 **교체 전 오프라인에서 완료**한 뒤 기존 로직을 수정/삭제 교체하고 이행용 플래그를 남기지 않는다. 의존 순서는 유지하되 각 단계는 관측 단계가 아니라 교체 슬라이스다.

| 단계 | 교체 작업 | 교체 전 오프라인 검증 | 선결 |
|---|---|---|---|
| **1. default drift 정정** | docstring "default 0"→코드값 통일(6건), style/resolver label 정합(§3-J 4엔진) | 문서 diff·pytest(라벨 정합) | 없음(문서·저위험) |
| **2. S5 by_strategy 성적표** | 태그→journal→rollup 완주 → 전략별 net-R(백테 패리티 F2가 오프라인 생성) | 백테 패리티 회귀 pytest | OrderRequest seam ✅ · F2 |
| **3. 국면×스타일 매트릭스** | R_range_scalp 신설(fade family 번들) + Z 재설계, 전략-레벨 risk_budget 필드 배선 | S5 오프라인 net-R로 budget 근거 검증 + validate_registry pytest | 2 · 08 heat 소비 |
| **4. EV 게이트 정상화** | PRIOR_TREND 0.40·k150/70 복귀 = 추세형 −EV 재차단(임시 un-gate 교체) | 과거 데이터 오프라인 백테로 추세형 승률 실측(교체 전) | 백테 패리티(P4) |
| **5. named-scenario 좌표 정밀화** | approach_k·runaway_k·enter2 도달율·wick 깊이를 placeholder→백테값 교체 | 과거 캔들 replay 오프라인 분포 결정(라이브 관측 아님) | P4 백테 패리티 |
| **6. S-fire(S7) 물질화** | K-of-N 합의 평가기(multi_tf_confluence 일반화) 배선 → 엔진 단독발화 소멸, engines 실소유 | 오프라인 백테로 합의-발화 net-R 검증 + pytest | 3·5 안착 |
| **7. 결합기 상관 할인** | conviction/effective_breadth ρ 실측 반영, AUC 통과 시 veto 승격 검토 | ρ·AUC를 과거 데이터 오프라인 백테로 실측(>0.55 통과 시 교체) | P4 백테 패리티 |

**불변식 재확인(전 단계):** 실거래 차단 · kill 우회금지 · 주문 단일경로(전략=의견 생산자) · regime 소프트 prior · lookahead 금지. 재설계도 이 위에서 — 어느 단계도 born_pct 불변식·fail-CLOSED 안전레인·발주 seam 단일성을 건드리지 않는다.

**via-negativa 폐기 목록:** ML meta-model 신설 · multi-agent LLM 확장 · event-bus 전환 · 7-상태기계 · fade 엔진 통합(다양성 보존, 번들만) — 전부 현 단계 과설계 판정(기각).
