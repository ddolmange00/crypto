> ⚖️ 대표님 결정 확정 (2026-06-13):
> 1. P6 진입타이밍(scenario_queue P5: last.close→zone 지정가) = **이번 재설계에 포함** (born_pct 97% 근본치료)
> 2. 블리더(FG/LSR) = **EngineHealth + 포켓추출 후 정비OFF** (LSR funding_flat +EV 포켓 보존)
> 3. RS·BTC다중TF = **측정·가중치만** (리더십 보너스=FOMO재발 → 제외, 방향 게이트 절대 안 함)
> 4. 착수 = **Phase 1(데이터·계측, 행동변화 0)부터**

---

# §0. FINAL DESIGN v2 (2026-06-13 — 대표님 정밀화 + 외부AI 5보강) ⭐ 권위본

> 본 §0 이 **현재 권위 설계**다. 아래 v1 본문(§1~)은 배경/검증 근거로 보존. 충돌 시 §0 우선.
> v1 대비 추가된 것: ①분봉 단기추세 독립 ②S/R 기준·청산맵 활용 구체화 ③신호=예측(즉시vs대기)·실시간 시나리오·동적관리 가시화 + **외부AI 5보강** ④EQS ⑤Liquidity Trap Risk ⑥MSS 독립계층 ⑦확률형 A/B/C 시나리오 ⑧시간청산 엔진우선+LLM override.

## §0.1 최종 작동 흐름 (상태기반 트레이딩)

```
인식(3계층) → 맥락 → 방향가중치 → 자리품질(EQS) → 확률시나리오(A/B/C) → 진입 → 동적청산 → 학습 → 가시화
```

1. **인식 = 3 독립 계층**
   - **Trend Layer**: BTC 거시(월/주/일/4h/1h) + **분봉 단기(15m/5m/3m/1m)** 2층
   - **Structure Layer (MSS)**: LL·LH→HL·HH 전환을 *독립 감지* (추세보다 추세전환이 돈)
   - **Liquidity Layer**: 청산맵 = 자석(TP) + **함정위험(진입필터)** 양쪽
2. **맥락**: 외부 뉴스·지표 + 큰 S/R(고TF 2회+터치·박스경계·매물대 POC confluence)
3. **방향 = 가중치, 게이트 아님**: 하락장 반등 롱·상승장 거부 숏 보존. 리더십 보너스 금지.
4. **자리품질 = EQS (born_pct 직접 치료제)**: `EQS = f(거리_to_SL, 거리_to_TP, RR, 유동성위치, 현재위치)`. 엔진은 "신호발생"이 아니라 **"신호발생 + EQS 통과"**. RR 나쁘면(예 0.67) 신호 좋아도 차단. + **Liquidity Trap Risk(0~100)**: 청산 클러스터 위치로 진입위험 평가 → 높으면 size↓/보류.
5. **진입 = 확률형 시나리오 A/B/C**: 단일 시나리오 금지. `A 지지반등 55% / B 유동성스윕 30% / C 붕괴 15%` 실시간 갱신. 신호는 예측 — 즉시진입/추매대기/근거완성까지대기 판단. **이 A/B/C 확률 변화 = 대표님이 원한 "LLM의 생각 과정".**
6. **청산 = 동적**: SL 구조추종 트레일(눌림목 래칫) · TP **저항구간**(TF·스타일별) · **승격 정량조건**(돌파후 15m종가 2봉+·거래량1.5배+·상위TF저항 3R+) · 단타/스윙 경계 애매→들고가며 hold/cut · **시간청산 = 엔진 우선 + LLM override(연장승인만)** · MAX_LOSS_R 백스톱.
7. **엔진 무기고**: 정비용 on/off, 블리더 EngineHealth 적발→포켓추출→격리.
8. **학습**: 단원(regime)→유형→풀이→채점→복습, net-R SSOT.
9. **대시보드 = 상태기반 가시화 창**: 진입근거·추매/손절예정·**A/B/C확률·EQS·Trap Risk·승격가능성·EV·건강도**·BTC멀티TF·알트칸. "왜 들고 있는지"가 보여야 함.

## §0.2 현재 구현 갭 (코드 대조 2026-06-13, 추정 아님)

| # | 구성요소 | 상태 | 코드 위치 / 갭 |
|---|---|---|---|
| 1 | BTC 거시 멀티-TF | ✅ EXISTS | `engine/observe/analysis/btc_multitf_state.py` (15m~1mo 7TF, trend_confidence) |
| 2 | 분봉 단기추세 *통합* | 🟡 PARTIAL | 신호엔진 내장(`multi_tf/scalp_*`,`day_*`), 글로벌 통합상태 없음 → 단기 trend aggregator 필요 |
| 3 | MSS 독립계층 | 🟡 PARTIAL | `trend_reversal.py:188 _swing_structure_flip` (reversal 서브) → 독립 Structure Layer 승격 필요 |
| 4 | 청산맵 ingestion | 🟡 PARTIAL | `engine/observe/analysis/liquidation_map.py`(추정)+`taker_flow_client` → 실시간 heatmap 없음(추정으로 동작은 함) |
| 5 | 큰 S/R 기준 | ✅ EXISTS | `engine/observe/analysis/confluence_zone_map.py`(key_levels/fib/volume_profile confluence) |
| 6 | EQS (RR 자리품질) | ✅ EXISTS(분산) | `seq_quality.py`(4축)+`entry_quality.py`(expected_net_R)+`over_extension_gate.py` → 단일 EQS 게이트로 통합·zone경로 명시배선 필요 |
| 7 | Liquidity Trap Risk 필터 | 🟡 PARTIAL | 청산 계산 있으나 진입 size/block 연계 없음 → 게이트 신설 |
| 8 | 확률형 시나리오 A/B/C | ❌ MISSING | `scenario_queue.py`/`zone_scenario.py` 단일경로·확률없음 → A/B/C 다중확률 신설 (최대 신규작업) |
| 9 | 신호 즉시vs대기 | ✅ EXISTS | `seq_quality.py:409`(4-mode)+`over_extension_gate.py`(2-factor) |
| 10 | SL 구조추종 트레일 | ✅ EXISTS | `engine/execute/execution/structural_stop.py`(swing low, widen-only) |
| 11 | TP 저항구간 동적 | 🟡 PARTIAL | `scripts/analyze_dynamic_tp.py`(분석기만), zone_scenario tp=구조TP는 있음 → 실시간 enforce 엔진 |
| 12 | 승격 정량 규칙 | ✅ EXISTS | `engine/execute/execution/style_manager.py:99`(1.5%+trend flip+R floor) |
| 13 | 시간청산+LLM override | ✅ EXISTS | `position_monitor.py`(엔진 TIME_STOP 우선 + LLM defer 연장) — 역할 방향 정확 |
| 14 | MAX_LOSS_R 백스톱 | ✅ EXISTS | `position_monitor.py:39,288`(ALL_BLOCK 관통, protective_sl) |
| 15 | 대시보드 가시화 | 🟡 부분 | `engine/infra/ops/crypto_dashboard_state.py` — 6있음/5없음(추매·손절예정·A/B/C·EQS·TrapRisk·승격) |

**요약: 코어 ~70% EXISTS.** 진짜 신규=**A/B/C 확률시나리오(8)** + **Liquidity Trap Risk(7)**. 보강=분봉통합(2)·MSS독립(3)·EQS통합(6)·TP enforce(11)·대시보드(15).

## §0.3 작업 순서 (logic first, dashboard LAST)

- **Phase A — 자리품질 (born_pct 직접 치료):** A1 EQS 단일 게이트 통합(seq/over_ext/entry_quality → EQS score) + zone경로 명시배선 + observe. A2 Liquidity Trap Risk 게이트(0~100 → size/보류) observe.
- **Phase B — 인식 강화:** B1 분봉 단기추세 통합상태. B2 MSS 독립 Structure Layer.
- **Phase C — 시나리오:** C1 확률형 A/B/C 시나리오 엔진(지지반등/스윕/붕괴 + 실시간 확률 갱신).
- **Phase D — 청산 보강:** D1 TP 저항구간 동적 enforce(분석기 gate 통과 시).
- **Phase E — 대시보드 (마지막):** A/B/C·EQS·TrapRisk·승격·추매/손절예정 surface + BTC멀티TF/알트칸 강화 + 엔진인벤토리 이동.

> 각 Phase: 최소diff·플래그·observe 우선·회귀0·codex_required(7·8·11=order/sizing/learning 인접 → Codex S0/S1 게이트). 행동변화 enforce 는 forward net-R cohort(n≥30)+/codex-quant 후.

---

All key claims verified. The component sections are accurate modulo path details (which I now have correct). I have enough ground truth to synthesize. The blueprint is the deliverable — I'll return it as my final response (not write a file, per output discipline).

The verified ground truth that anchors corrections:
- `apply_regime_direction_policy` confirms soft-DEMOTE preserves MTF/market_bias/safety blocks (confluence.py:110).
- `combined_mult` is an 8-factor product at executor.py:1280 with no btc/thesis/density/tier term — confirmed.
- `direction_block.py` is at **engine/decide/signal/**, has `is_directional_block_long` but NOT `_short` (real gap).
- `scenario_queue` fire path is observe-only (`fire_fn=None` at bot.py:1006); P5 unwired — confirmed.
- Dashboard schema `crypto_dashboard.v2`, dual keys `entry_algorithms`/`entry_algorithm_meta` confirmed.
- Moved paths: `engine/suppression.py`, `engine/execute/execution/position_state.py`, `engine/execute/execution/breakeven_r.py`, `engine/decide/signal/multi_tf/mtf_confluence_swing.py`.

---

# CRYPTO Trading System — Master Redesign Blueprint

*Synthesis of 10 verified component blueprints. Ground-truth re-verified against live code this session. Honest, implementable, no hard directional gate.*

---

## 1. North-Star Architecture (one page)

The system is a **measurement-first, soft-weighted, plug-in engine pipeline**. Direction is never gated — it emerges from price LOCATION × APPROACH CHARACTER × follow-through, and BTC/regime context is always a continuous weight, never an on/off switch.

```
┌─ DATA SPINE (read-only public GET — mainnet boundary preserved) ─────────────┐
│  MarketSnapshot + candles_30m/1w/1mo (NEW) · funding/taker z-scores (NEW)     │
│  precomputed scalars: trend_15m/1h/4h/1d/1w · rvol · atr · regime · vol_state │
└──────────────────────────────────────────────────────────────────────────────┘
                                    │
┌─ BTC MULTI-TF CONTEXT CORE (the anchor) ─────────────────────────────────────┐
│  BtcMultiTFState (frozen, computed ONCE before alt loop, TTL+Lock cached)     │
│  → per-TF trend reports · trend_confidence (float) · nearest S/R zones        │
│  → EMA200_1d / EMA200_1w (monthly EMA impossible → None)                      │
│  EMITS: a CONTINUOUS FLOAT + structural Zones. NEVER a verdict string,         │
│         NEVER a gate. Passed immutably to every engine as optional plugin arg. │
└──────────────────────────────────────────────────────────────────────────────┘
                                    │
┌─ PER-TF SOFT WEIGHTING (no hard gate) ───────────────────────────────────────┐
│  per-TF alignment measured separately (alignment_score = aligned/total)       │
│  relative_strength emitted per TF (rs_1h/4h/1d) — RS = soft score, not gate    │
│  All inputs → WEIGHTS into combined_mult [floor 0.5 … cap ~1.15], never 0/1   │
└──────────────────────────────────────────────────────────────────────────────┘
                                    │
┌─ MODULAR INVOKABLE ENGINES (plug-in, maintenance on/off) ────────────────────┐
│  EngineRegistry (SSOT) + Protocol + @register_engine                          │
│  · entry engines (TrendPullback, SupportDip, Breakdown, FearGreed, LSR, …)     │
│  · chart-pattern engines (NEW: DoubleTop/Bottom, H&S, flag, triangle, wedge)   │
│  · lifecycle: ACTIVE | DISABLED_MAINTENANCE | EXPERIMENTAL | AUTO_SUPPRESSED   │
│  on/off is MAINTENANCE-ONLY (low-WR engine OFF → 보완 offline → ON). Diversity. │
└──────────────────────────────────────────────────────────────────────────────┘
                                    │
┌─ ZONE-ANCHORED LADDERED ENTRY ───────────────────────────────────────────────┐
│  build_zone_scenario → enter1/enter2/structural_sl/tp (REUSE, already built)   │
│  scenario_queue WATCH→APPROACH_CONFIRM→ENTER_1→ENTER_2 (REUSE, wire P5 fire)   │
│  APPROACH gate: panic+not-aligned → ABORT (the FOMO fix, NOT a side gate)      │
└──────────────────────────────────────────────────────────────────────────────┘
                                    │
┌─ STRUCTURAL EXIT ────────────────────────────────────────────────────────────┐
│  structural_sl → live Position.stop_loss (REUSE coords, wire consumer)        │
│  unified RUNNER state (classify_runner_state SSOT) · max-loss-R backstop        │
│  fee-aware breakeven · per-engine exit_profile · zone-reclaim exit             │
└──────────────────────────────────────────────────────────────────────────────┘
                                    │
┌─ ENGINE-HEALTH LOOP (reconstructor net-R SSOT) ──────────────────────────────┐
│  build_learning_positions + fill-artifact hygiene → engine_health.json        │
│  suggests maintenance lifecycle (NEVER auto-kills; operator turns OFF)         │
└──────────────────────────────────────────────────────────────────────────────┘
                                    │
┌─ DASHBOARD (LAST — pure surfacing, no V3 schema change) ──────────────────────┐
│  MOVE 진입 엔진 인벤토리 → 크립토 자세한 진단                                       │
│  ADD BTC 관찰 + 메이저 알트 관찰 panel · _FORBIDDEN_KEYS guard (no side/weight)   │
└──────────────────────────────────────────────────────────────────────────────┘
```

**Three invariants enforced mechanically, not by reviewer attention:**
1. **No hard directional gate** — `apply_regime_direction_policy(soft=…)` (confluence.py:110, verified) releases only regime's *standalone* direction block; MTF/market_bias/safety stay. Every BTC/RS/regime input is a `combined_mult` factor with a floor, never 0/1.
2. **No FOMO recreation** — location precondition + approach-character gate kill end-of-move chases while preserving orderly reversals.
3. **Build-correct-NOW, live-activate-by-evidence** — finished logic is never hidden in permanent observe; LIVE-ACTIVATION of any behavioral change is gated on forward reconstructor-net-R cohort (n≥30) + `/codex-quant`.

---

## 2. How This Kills −18.5R FOMO While Preserving Reversals

**Root cause (verified, n=98):** every engine enters at `last.close`; 97% of zone-scenario fires are already past enter1; median MFE 0.31R, 70% MFE<0.5R; FearGreed −6.64R + LSR −5.28R + Breakdown −3.19R = 82% of losses. These are **blind-extreme-fade and momentum-chase entries with no location/approach precondition**, not "we failed to predict BTC direction."

| Failure mechanism | The kill (component) | Reversal preserved? |
|---|---|---|
| Enter at `last.close` already extended | **Zone-anchored placement**: limit at `enter1`, or downsize/queue_pullback when `born_runaway` (entry-method §A1, exit §Stage1) | Yes — orderly approach to a *support* band fires the limit |
| Blind extreme-fade (FearGreed/LSR) | **Location precondition**: fade-long needs `at_support OR price_in_zone`; fade-short needs `at_resistance OR price_in_zone` (directional-philosophy §5) — surgical, preserves LSR×funding_flat +0.01R pocket (n=11) | Yes — fade only at structure = a reversal setup |
| Momentum-chase past structure | **Approach gate at APPROACH_CONFIRM→ENTER_1**: `panic + not-thesis-aligned → ABORT` (entry-method §B7) | Yes — `orderly` approach (74% hold rate) is the reversal-long signature; `panic` (69% break) is the falling-knife it blocks |
| No follow-through (median MFE 0.31R) | **Structural exit + max-loss-R backstop** bounds the −0.546R loser tail; fee-aware BE stops the −174 fee bleed (exit §Stage3/4) | Yes — structural SL is wider where structure justifies, tighter on chops |
| Counter-trend chase in adverse regime | **regime soft-DEMOTE** (already `apply_regime_direction_policy`) + reversal bypass for both sides | **This IS reversal preservation**: support-bounce longs in bear (+0.315% 5Y) and resistance-reject shorts in bull survive |

**The preservation mechanism, concretely:** `support_dip_long_signal._bypass_bear_block` (verified live, default ON) already fires reversal longs through a *directional* bear block while keeping `has_safety_block` intact. `wyckoff_spring`/`liquidation_recover` do the same in shadow. **The one real gap: `is_directional_block_short` does not exist** (verified — `direction_block.py:53 __all__` has only `_long`). Building it + binding it to the location/approach precondition is what lets reversal *shorts* survive without recreating the end-of-move chase.

---

## 3. REUSE vs NEW

| Concern | REUSE (exists, build ON) | NEW (genuinely missing) |
|---|---|---|
| Trend primitive | `technical.py:65 trend_direction_from_candles` (1h/4h wired) | wire 15m/1d/1w; min-bars guard (≥51 for EMA50) |
| S/R + zones | `key_levels.analyze_key_levels`, `confluence_zone_map.build_zone_map` (Zone/ZoneMap, G22 slot reserved) | weekly/monthly/VWAP/EMA/liquidation families in `_collect_levels` |
| Entry coordinates | `zone_scenario.build_zone_scenario` (enter1/enter2/structural_sl/tp + room_fav_r, **verified signature `(snapshot, side, engine, *, …)`**) | nothing — pure reuse |
| Laddered execution | `scenario_queue.py` (WATCH→…→ENTER_2, fire-after-save idempotency) | **P5 `fire_fn`** mapping rec→OrderRequest (verified `fire_fn=None` at bot.py:1006) |
| Directional bypass | `direction_block.is_directional_block_long`, `support_dip_long_signal._bypass_bear_block`, `reversal_bypass_shadow.py` (all verified live) | **`is_directional_block_short`** + symmetric short bypass |
| Regime soft policy | `confluence.apply_regime_direction_policy(soft=…)` (verified pure/tested) | nothing — flip env when evidence supports |
| Sizing | `combined_mult` 8-factor product (executor.py:1280, verified), `_resolve_combined_mult_clamp`, `kelly_sizing`, `engine_eligibility.classify_eligibility` | btc/thesis/density/tier factors INTO the product (soft) |
| Approach character | `approach_character.classify_approach_character` (emitted, observe-only) | wire as gate precondition + size multiplier |
| Liquidation | `liquidation_map.estimate_liquidation_zones` (verified DEAD, 0 prod callers) | wire as **down-weighted G22 observe label** (synthetic — never a real cluster) |
| Net-R SSOT | `build_learning_positions` + fill-artifact guard, `eligibility_map.json` | `engine_health_registry.py` (lifecycle), `engine_health.json` |
| Engine dispatch | `crypto_engine_taxonomy` scope tuples, `_opt_on` if-soup | `EngineRegistry` + Protocol + `@register_engine` (SSOT for 7 hand-synced touch-points) |
| RS | `relative_strength.compute_relative_strength` (TF-parameterized) | `relative_strength_4h/_1d` snapshot fields, per-TF emit, `rs_agreement_score` |
| Chart patterns | shared fractal base (`key_levels._detect_swings`, `indicators.find_swing_highs/lows`) | `ChartPatternEngine` base + detectors (DoubleTop/Bottom → H&S → flag → triangle → wedge) |
| Exit | `position_state.classify_runner_state` (SSOT, observe-wired), `breakeven_r`, `triple_barrier`, `protective_sl_exit` carveout | unify RUNNER state; max-loss-R backstop; zone-reclaim exit; STRUCTURAL_SL vs NOISE_SL tag |
| Dashboard | `crypto_dashboard_state.build_crypto_dashboard_state` (schema `crypto_dashboard.v2`, V3 passthrough), `entry_algorithms`/`entry_algorithm_meta` keys | `btc_observation` key, `_FORBIDDEN_KEYS` guard, `snapshot_cache.json` producer |
| Suppression | — | **REWRITE** `engine/suppression.py` (verified gross/fee-blind, 0 prod callers) on net-R, observe-only |
| Risk protective | `max_portfolio_heat_pct`, `drawdown_damper`, `CRYPTO_COMBINED_MULT_CAP` (all verified exist, disabled) | activate (heat 5%, damper observe, cap 2.0) |

**MISSING entirely (must build new):** classic chart patterns; real `candles_1w`/`1mo`/`30m`; liquidation→zone integration; trend↔news conflict label; `is_directional_block_short`; per-TF RS fields; EngineRegistry; engine_health lifecycle; scenario P5 fire path.

---

## 4. Per-Component Final Design (concise)

### 4.1 Data spine
- Add `candles_30m`/`candles_1w`/`candles_1mo` to `MarketSnapshot` (`default=()`), `'1M':43200` to `_INTERVAL_MINUTES`, fetch gated by `CRYPTO_BTC_HIGH_TF_CANDLES_ENABLED` / `CRYPTO_30M_CANDLES_ENABLED` / `CRYPTO_MONTHLY_CANDLES_ENABLED` (default ON for observe). **Monthly = LEVELS-only** (12 bars < 50-bar EMA — no monthly trend label; PMH/PML only). Weekly EMA200 feasible; monthly EMA200 impossible → `None`.
- Keep `_closed_candles` for lookahead safety. **Forming-bar split rule** (OPEN DECISION): forming weekly bar OK for `trend_confidence`, forbidden for pattern triggers.
- Baseline-aware `funding_rate_z` / `taker_buy_sell_ratio_z` (copy `get_long_short_ratio_percentile` pattern — fixes the same baseline-blind defect the LSR percentile fix corrected).
- All fetches unauth public GET → mainnet read-only boundary preserved.

### 4.2 BTC multi-TF context core
- `@dataclass(frozen=True) BtcMultiTFState`, computed once before the alt loop, TTL-cached behind a `threading.Lock` (scan runs in ThreadPoolExecutor). Fields: `per_tf` reports, `dominant_trend`, `trend_confidence = (bull_tfs − bear_tfs)/valid_tfs` (count-based, more discriminating than weight-only), `nearest_support`/`resistance` (Zone), `reversal` state, `ema200_1d`/`ema200_1w`.
- Wire into alts via **optional `btc_context: Optional[BtcMultiTFState]=None` plugin parameter** — soft prior only. Replace `alt_gate._get_btc_direction_from_snapshot` (15m last-2-close) with the 9-TF score that **adjusts selectivity** (raises rvol/score bar when BTC opposes), never pass/block. `alt_gate`'s current `btc_misalign` is already score+RS-conditional — upgrade quality, do not let it tighten into a hard gate.
- **Live-activation** as asymmetric soft multiplier with hard floor: `size_mult = max(0.5, 1.0 + btc_trend_confidence*weight)` — larger penalty when BTC opposes (floor 0.5), smaller bonus when aligned (cap ~+15%). **Reversal longs in BTC downtrends stay ≥50% size.** Weights cohort-validated before live.

### 4.3 Per-TF relative strength (alt observation)
- **Correction folded in:** `MTFConfluenceSwing` is a TREND-CONTINUATION engine (requires `htf_bull`), NOT reversal — soften its `_rs_confirms` for diversity + null-safety, return a bounded float addend (not bool), `RS None → 0 (neutral, never block)`. Keep a meaningful low/mid-RS penalty so softening does not admit MORE end-of-move continuation FOMO.
- Add `relative_strength_4h`/`_1d` snapshot fields; emit `rs_percentile_4h/_1d`, `rs_bucket`, `rs_agreement_score = (#TFs outperforming BTC)/(TFs available)` — record-only.
- **RS FOMO-risk flags (record-only):** `rs_fomo_risk` when `rs_percentile>85 AND long_short_ratio_pct>80`. High+accelerating RS *is* the FOMO signature → the only correct use of high RS is a **warning, not a chase**. Every RS-streak/velocity sizing boost is DROPPED (re-affirmed).

### 4.4 Modular engine architecture
- `EngineRegistry` (SSOT for instances + metadata + lifecycle) + Protocol + `@register_engine`, routing **both** bot.py and main.py (kills the 13-vs-19 engine divergence) plus the 7 hand-synced touch-points. `EventEngineProtocol` for tier1 event engines (don't flatten).
- **Composite selection (soft, symmetric):** replace raw `max(analysis_score)` with `composite = analysis_score × weapon_weight × eligibility_mult × group_diversity_bonus`, cross-engine normalized so a niche bad engine can't win on raw score. `suppress` → small floor, not 0, until forward cohort authorizes 0.
- **Lifecycle = maintenance on/off (the mission's core):** `data/engine_lifecycle.json` states ACTIVE | DISABLED_MAINTENANCE | EXPERIMENTAL | AUTO_SUPPRESSED. **Asymmetric transitions:** `active→caution` automated on net-R; `caution→maintenance` (engine OFF for offline 보완) requires **explicit operator action** — the machine never silently kills an engine (protects diversity). EXPERIMENTAL engines still `evaluate()` but route to shadow, never to kill_switch/record_trade_result.
- New: `ChartPatternEngine` base; `MarketSnapshot.candles_1w/1mo`; liquidation→G22; `safe_eval` wrapper; `TradeSignal.engine_group` propagation.

### 4.5 Chart-pattern engines (NEW)
- Phase 0 shared geometry: `_detect_peaks_and_troughs` (alternating pivots, `equal_ok` flag defaulting to `==` for flat tops), NaN-safe OHLC extractor. Exclude last `half` bars (right-confirm) for lookahead safety.
- Build order (reuse-maximizing): DoubleTop/Bottom → H&S/iH&S → flag → triangle → wedge → cup&handle (deferred, rounded-base lookahead). Broadening/rounding = documented `ENABLED=0` stubs (no silent `pass`).
- **Anti-FOMO by construction:** fire only on closed candle (`[-1]` vs `[-2]`), tight neckline-proximity, SKIP if price >0.5·ATR past, fire-once keyed on formation timestamp. Structure-relative SL/TP from `build_zone_scenario` (reuse `room_fav_r>=1.0` as R:R gate — don't build a parallel one). `tp_basis` does NOT exist on TradeSignal → use `entry_factors` tuple, don't add a field.
- **Inverse-H&S/double-bottom = reversal-long-at-support; H&S/double-top = reversal-short-at-resistance** — preserves mandated reversal behavior, not trend-continuation FOMO. Volume-confirm applies to CONTINUATION patterns (flags) only, never reversals.
- Ship **default-OFF** (new+unverified) → shadow-log every detected pattern → flip ON per-engine after forward cohort n≥30 + `/codex-safety`. House convention is default-ON for *verified* features; new detectors are the legitimate exception.

### 4.6 Entry method (zone-anchored, laddered, BTC-weighted)
- **~90% built and dormant** — this is wiring + gating + soft-sizing, not building.
- **P5 fire_fn** (bot.py:1006, gate `CRYPTO_SCENARIO_EXECUTE_ENABLED`): `fire_fn(rec,leg,mark)` maps zone coords → OrderRequest (`stop_loss=rec['structural_sl']`, `take_profit=rec['tp']`, `price=rec['enter1'/'enter2']`). Reuse existing double-fire guard.
- **Engine whitelist:** enroll reversal/pullback engines (TrendPullback, SupportDipLong, WyckoffSpring, FibonacciPullback, MTFConfluenceSwing); **EXCLUDE FearGreed/LSR/Breakdown** (their setup IS momentum — 82% of losses).
- **Approach gate at APPROACH_CONFIRM→ENTER_1** (scenario_queue.py TODO): re-classify at touch; `panic + not-thesis-aligned (+ capitulation_1h) → ABORT`. THIS is the FOMO fix, not a directional gate.
- **Soft sizing into combined_mult:** per-TF BTC weight `∈[~0.85,1.15]` (replace binary 5-min `get_btc_direction`; **must also neutralize the existing hard `alt_gate` block** so it doesn't persist upstream — never 0/1); + thesis_aligned (`True→×1.1, False→×0.7, None→×1.0 explicitly`), density, tier factors. Atomic `combined_mult_breakdown` journal line.
- `scenario_id` provenance + cross-path dedup (3 concurrent paths: immediate executor, pullback_queue, scenario_queue). `is_zone_sl` flag so structural SL does not parallel-shift in `entry_reprice`.

### 4.7 Exit method
- **Stage 1 (keystone):** wire `zone_scenario.structural_sl` → live `Position.stop_loss` via `set_stop_loss()` (no-retreat-safe). Gates: `room_fav_r ≥ 0.8R` AND `|entry − structural_sl| ≥ 0.5×ATR`, else fixed-ATR fallback. **Frame `room_fav_r` as an over-extension/thin-room guard, NOT a "born-runaway cure"** (Codex correction). Stamp `sl_basis`/`sl_distance_atr`/`room_fav_r` for cohorts.
- **Stage 2 (prerequisite):** collapse `adaptive_time_stop` + `pre_tp_trail_defer` onto single `classify_runner_state()` SSOT (already observe-wired). Same defaults → zero behavior change. Eliminates the RUNNER∧EXHAUSTION same-tick contradiction.
- **Stage 3:** per-position max-loss-R backstop (close at R ≤ −X·R, respecting min_hold 180s, reuse `protective_sl_exit` carveout); structural zone-reclaim exit (2 closes back through entry band). Observe-first.
- **Stage 4:** enable fee-aware breakeven (BE-that-loses-money is a bug — fees −174 are the largest drag); per-engine `exit_profile` (lands AFTER Stage 2); add `Breakdown=120m` to `triple_barrier._PER_ENGINE_DEFAULTS`.
- **Wick-trap filter — REVISE:** `within_fill_grace()` is a TIME-skip for TIME_STOP only, NOT a bar-close primitive → build new, restricted to first 1-2 bars AND only at a structural zone boundary, composed with the max-loss-R backstop, mandatory `/codex-safety`. Delaying HARD_SL is stoploss-bug-class risk.

### 4.8 Risk, sizing & engine-health
- **One SSOT:** all metrics from `build_learning_positions` with fill-artifact hygiene (stale-fill 0-min fake-win EXCLUDED; external-close estimates EXCLUDED) — never gross (named lesson: gross +3.44 → net −0.34).
- **Sizing chain (no double-count):** `eligibility (condition-aware candidate-select) → regime (portfolio context, observe) → Kelly (global size)`. Eligibility preserves the LSR×funding_flat +0.01R pocket that global Kelly would kill — this non-overlap is the whole justification. ⚠️ The "40/49 regime-overlap, 9 P1-only" premise is **UNVERIFIED in code** (CLAUDE.md prose only) → measure it with a script before using it to set enforce order.
- **수치-vs-알고리즘 rule:** 0 +EV pockets across all dims = edge absent = ALGORITHM broken → maintenance (FearGreed: pockets=0). Global suppress BUT isolated sink cells = CONTEXT → tune filter, engine stays active (Breakdown: not edgeless).
- **Activate-NOW safe protective layers** (real-money-zero, no direction): `CRYPTO_COMBINED_MULT_CAP=2.0` (byte-identical <2.0), `max_portfolio_heat_pct=5%`, `drawdown_damper` observe.
- `normalize_engine_key()` SSOT + consistency test (eligibility keys SHORT labels, Kelly keys `signal_name` — mismatch → empty history → 2% fallback → −EV engines never downsized).

### 4.9 Dashboard reorg (LAST)
- **Stage 1 producer** (bot-side, no JSON/V3 change): write derived scalars only (never raw OHLCV) to `snapshot_cache.json` via atomic tmp→replace, holding `_last_snapshots_lock`, wrapped in try/except→warning. Both-side `build_zone_scenario` (engine positional-required). Soft labels only.
- **Stage 2 backend** (schema STAYS `crypto_dashboard.v2`): dual-write `engine_inventory` (same list reference, zero recompute, **KEEP `status.entry_algorithms`** — key removal silently breaks V3); add `bleeder` badge (`avg_r ≤ −0.3 and n≥10`, net-R SSOT); `build_btc_observation` pure consumer. **`_FORBIDDEN_KEYS` hard guard** (`allowed_direction`/`should_enter`/`recommended_weight`/`weight`/`size_pct`/…) asserted absent with a unit test — the mechanical wall that makes alignment_score/soft-labels safe.
- **Stage 3 V3 render** (separate repo, pure render): MOVE 진입 엔진 인벤토리 → 크립토 자세한 진단; render BTC 관찰 + 메이저 알트 관찰 in the vacated slot. `비중 W%` DROPPED (weight is forbidden in the panel — it lives in the engine).

---

## 5. Phased Implementation Roadmap (strict order: logic first, dashboard LAST)

| Phase | Goal | Files touched | Observe vs Live | Evidence gate to go live | Rollback | codex_required |
|---|---|---|---|---|---|---|
| **P0 — Data spine** | real 30m/1w/1mo candles, baseline z-scores | `market_data.py`, `binance_live_client.py`, `static` client | observe (default-ON fields) | n/a (read-only data) | env flag → `()` byte-identical | no (read-only GET) |
| **P1 — Measurement SSOT + analyzers** | `price_in_zone`, `entry_context_type`, per-TF trend/RS/alignment, `rs_agreement_score`, run `analyze_*` on `entry_decisions.jsonl` | `engine_profile._build_decision_context`, `relative_strength`, new `scripts/analyze_rs_cohort.py` / `analyze_scenario_queue.py` | observe (record-only) | n/a (measurement) | env flag → keys unrecorded | **YES** (learning_loop context) |
| **P2 — EngineRegistry + spine** | Protocol, `@register_engine`, route bot.py+main.py, `engine_group`, `safe_eval` | new `engine_registry.py`, `bot.py`, `main.py`, `crypto_engine_taxonomy.py` | structural refactor (byte-identical dispatch) | regression 0 + import parity | revert to hardcoded lists | **YES** (touches dispatch) |
| **P3 — BtcMultiTFState core** | frozen state, TTL+Lock cache, optional `btc_context` plugin param, observe fields | new `btc_multitf.py`, `market_data.py`, `alt_gate.py`, `engine_profile.py` | observe (fields only, no sizing) | forward cohort n≥30 + `/codex-quant` to flip size_mult live | `btc_context=None` everywhere | **YES** (learning_loop) |
| **P4 — Engine-health lifecycle** | `engine_health_registry.py`, `engine_lifecycle.json`, net-R suppression rewrite (observe), maintenance states | new `engine_health_registry.py`, REWRITE `engine/suppression.py`, `bot.py` | dashboard-suggest only (never auto-kill) | `/codex-quant` before any auto-transition | delete json → no consumer | **YES** (learning_loop) |
| **P5 — Bleeder lifecycle action** | FearGreed/LSR → DISABLED_MAINTENANCE or EXPERIMENTAL(shadow); extract LSR×funding_flat pocket (shadow-first); Breakdown 수치-vs-알고리즘 diagnosis BEFORE any demote | `.env`, `engine_lifecycle.json`, new `LongShortRatioFlatFundingEngine` | live disable (stops the −11.9R bleed) | pocket live needs n≥30 forward (currently n=11) | re-enable env flag | **YES** (short-side / learning) |
| **P6 — Per-engine location/approach gates** | fade engines require location proximity; directional engines get approach gates; soft `thesis_aligned` multiplier; `is_directional_block_short` + symmetric bypass (shadow) | `engine_profile.py`, `executor.py`, new `direction_block.is_directional_block_short`, fade/breakdown engines | build correct, **observe** | forward reconstructor-net-R cohort n≥30 + `/codex-quant` per gate | env flag per gate → no precondition | **YES** (signal logic / gate_policy) |
| **P7 — Soft sizing weights** | btc/thesis/density/tier factors into `combined_mult`; activate `weapon_weights` + eligibility soft; composite selection | `executor.py:1280`, `engine_registry.py` | observe-log would-apply | forward cohort + `/codex-quant` per factor | factor=1.0 each | **YES** (position_sizing) |
| **P8 — Structural exit** | wire `structural_sl`→Position.stop_loss; unify RUNNER SSOT; max-loss-R backstop; fee-aware BE; exit_profile; wick-trap (revised) | `executor.py`, `position_monitor.py`, `position_state.py`, `triple_barrier.py`, `breakeven_r.py` | observe per stage | forward net-R cohort n≥30 + `/codex-safety` (wick-trap) + `/codex-quant` | per-stage env flag / fixed-ATR fallback | **YES** (stop_loss / liquidation) |
| **P9 — Chart-pattern engines** | DoubleTop/Bottom → H&S → flag → triangle → wedge; shared geometry; liquidation→G22 observe | new `engine/decide/signal/chart_patterns/`, `confluence_zone_map._collect_levels` | default-OFF, shadow-log | per-engine n≥30 + `/codex-safety`, S0/S1=0 | `ENABLED=0` per engine | **YES** (stop_loss/order on flip) |
| **P10 — Zone-anchored laddered entry (capstone)** | P5 fire_fn, engine whitelist, room filter, approach gate, scenario_id dedup, is_zone_sl | `bot.py:1006`, `scenario_queue.py`, `engine_profile.maybe_enqueue_scenario`, new `tests/test_scenario_fire.py` | observe (fire_fn=None) | N≥30 forward scenarios + `/codex-safety` before `CRYPTO_SCENARIO_EXECUTE_ENABLED=1` | `CRYPTO_SCENARIO_ENTRY_ENABLED=0` → byte-identical | **YES** (order_execution + broker_adapter) |
| **P11 — Activate-now protective layers** | `COMBINED_MULT_CAP=2.0`, heat 5%, damper observe | `.env`, `settings.py` | live (real-money-zero) | none (downside-only, byte-identical <2.0) | unset env | no (caps only) |
| **P12 — Dashboard reorg (LAST)** | producer cache, dual-write `engine_inventory`, `_FORBIDDEN_KEYS` guard, V3 render move + BTC/alt panel | `bot.py`, `crypto_dashboard_state.py`, STOCKBOT_V3 (separate repo) | observe-only by construction | n/a (surfacing) | additive keys; schema unchanged → V3 ignores | no (no V3 schema edit) |

**Ordering rationale:** measurement (P1) sequences every enforce below it; EngineRegistry (P2) is the spine everything plugs into; bleeder action (P5) stops the bleed early but only after diagnosis; the deepest fix (zone-anchored entry P10) is the capstone before dashboard; protective layers (P11) are real-money-zero so can land anytime. Dashboard is strictly last (mission: building it now = patchwork = forbidden).

---

## 6. Global Risks + Consolidated OPEN DECISIONS for 대표님

### Global risks
- **Soft-weight tightening into a hard gate.** Several soft layers (alt_gate selectivity, BTC penalty, RS penalty) can drift toward an effective block if weights/floors are set too aggressively. Mitigation: hard floors (combined_mult ≥0.5, suppress→small floor not 0) + the `_FORBIDDEN_KEYS` mechanical wall on the dashboard. **Audit at each enforce: does any factor reach 0/∞?**
- **Thin cohorts (~98 closes).** Every enforce gate rests on small n. The pocket is n=11. Honest n thresholds (n≥30 forward/OOS, never in-sample — the 98 trades that BUILT eligibility_map can't validate it). Don't enforce on in-sample.
- **Cross-path attribution pollution.** 3 concurrent entry paths → `scenario_id` provenance + cross-path dedup is mandatory before any path goes live (fill-artifact hygiene).
- **Sequencing dependencies are real, not optional:** exit_profile AFTER RUNNER-SSOT unification; chart engines need scenario P5 for retest mode; soft sizing needs measurement first.
- **Component conflict flagged:** the entry-method's "neutralize alt_gate hard block" (§C8) and the RS-component's "leave `total_score<40` block unchanged" must be reconciled — they touch the same alt_gate path. Decision: BTC influence softens, but the alt_gate score-floor block is a separate (non-directional) quality gate that can stay. **Confirm these don't collide** (resolvable, but must be explicit).

### Consolidated OPEN DECISIONS (direction/relative-strength first — the critical ones)

**DIRECTION / RELATIVE-STRENGTH (highest stakes):**
1. **regime-soft go-live status.** `CRYPTO_REGIME_DIRECTION_SOFT` — the directional-philosophy section claims `.env=soft` already loaded (19:23 restart). Confirm this was intentional go-live and that we now monitor forward long-block-rate, not treat it as pending. *(I could not verify the running .env value this session — needs confirmation.)*
2. **`is_directional_block_short` + short bypass scope.** Building it is required to preserve reversal shorts (real gap — verified absent). Confirm it ships **shadow-only** (detection/bypass enabled, no live short size-up) until regime-conditional short edge is proven (short-edge-unproven lesson). It MUST bind to the location/approach precondition or it becomes the exact end-of-move chase.
3. **MTFConfluenceSwing RS softening aggressiveness.** It's trend-continuation, not reversal. Keep a real negative penalty for `<20 pct` (anti-FOMO) or only reward high RS and never penalize? 대표님's FOMO-tolerance call for continuation entries.
4. **alt_gate RS source.** Keep 15m `AltBtcRsResult.trend` as primary band + add 1h `vs_btc_pct` as a soft nudge, OR migrate the gate to 1h universe RS entirely? They're two independent computations — mixing without a decision risks double-counting.
5. **BTC size-multiplier weight/floor.** The `float→size_mult` mapping (weight magnitude, +15% cap, 0.5 floor) must be cohort-validated before live. 대표님 sets the evidence bar (forward n + `/codex-quant`).

**BLEEDER / ENGINE LIFECYCLE:**
6. **Disable FearGreed + LSR now** (stop the −11.9R bleed) vs keep firing for a controlled A/B baseline while the Registry is built? Recommend EXPERIMENTAL(shadow ON) — stops live bleed, keeps the signal.
7. **Breakdown demotion.** It's a CORE always-on structural-short engine. Confirm 수치-vs-알고리즘 diagnosis runs BEFORE any demote, and whether short-side demotion is acceptable given short edge is unproven.
8. **LSR×funding_flat pocket (n=11, +0.01R).** Ships shadow-only first (n≥30 forward) even though it's the one +EV pocket? Recommend yes.
9. **Re-enable promote bar.** Forward n≥10 net_r>0 — is n=10 intended (vs n≥30 elsewhere)? n=10 may be noise-prone for a re-enable.

**FADE / EXIT THRESHOLDS (0-A: don't hardcode by intuition):**
10. **Fade-engine location precondition.** Build correct now but keep observe until forward cohort, vs activate immediately given −11.9R / 64%-of-losses evidence is strong (but the pocket is only n=11)?
11. **max-loss-R backstop ceiling.** −1.5R vs tighter (−1.2R) vs engine-specific, given avg loss is already −0.546R?
12. **structural-SL room gate (0.8R) + min-distance (0.5×ATR)** — confirmed by Stage-5 cohort, or accepted as observe-stage starters?
13. **Wick-trap HARD_SL delay.** Accept ANY 1-2 bar delay on the genuine-stop path, or keep HARD_SL instantaneous and rely solely on structural placement + max-loss-R backstop? (Survival-floor tradeoff.)

**DATA / SCOPE:**
14. **Forming weekly/monthly bar:** split rule (forming OK for trend_confidence, forbidden for pattern triggers) vs uniform drop?
15. **Monthly EMA200 impossible** (~95 bars) — drop it and rely on weekly EMA200 as macro anchor, or accept a shorter monthly EMA labeled "macro"?
16. **`trend_1w` (52 bars)** barely clears the ≥51 EMA50 guard — keep as weakest soft-prior, or exclude weekly from alignment until ≥60 bars?
17. **BTC high-TF fetch scope:** BTC-only (cheapest) vs BTC + major alts (9-TF × ThreadPool multiplies API calls)?

**ARCHITECTURE / DASHBOARD:**
18. **Registry refactor scope:** refactor `main.py:217 _base_engines` to consume the loader now (cleaner, mission's plug-in vision) vs append as interim?
19. **weapon_weights/eligibility activation:** activate live now or gate composite on a forward cohort? (Both currently inactive/observe.)
20. **Suppression fate:** rebuild on net-R as observability-only (shadow), OR delete now that engine_eligibility owns the net-R suppression concept? (Two net-R suppression paths risk SSOT drift.)
21. **The "40/49 regime-overlap" premise is UNVERIFIED in code** — build a script to MEASURE eligibility-suppress vs regime-block overlap on the 98 closes BEFORE using it to set enforce layering order? Recommend yes (otherwise the layering rests on an unsourced number).
22. **caution→maintenance operator surface:** Telegram command vs env flag vs both?
23. **drawdown_damper enforce timing:** stays observe until calibrated on streak distribution, or activate enforce immediately as pure downside protection?
24. **Chart-pattern default state:** all ship `CRYPTO_<NAME>_ENABLED` default-OFF, flip ON per-engine after n≥30 + `/codex-safety`? Recommend OFF-first (genuinely new+unverified).
25. **Dashboard Stage 3 (V3 render) timing:** land in the same effort or defer until the new entry method is live (mission "dashboard LAST" implies deferring)? `CRYPTO_OBSERVATION_SYMBOLS` set (BTC+ETH/SOL/XRP/BNB) + cap?

---

**Honesty notes (verified this session):** `direction_block.py` is at `engine/decide/signal/`, not `engine/observe/analysis/` as several sections cited; `is_directional_block_short` is genuinely absent (real build, not reuse); moved-file paths are `engine/suppression.py`, `engine/execute/execution/position_state.py`, `engine/execute/execution/breakeven_r.py`, `engine/decide/signal/multi_tf/mtf_confluence_swing.py`. `apply_regime_direction_policy` soft-DEMOTE, the 8-factor `combined_mult` product, `build_zone_scenario` signature, scenario `fire_fn=None` observe-state, and dashboard `crypto_dashboard.v2` dual keys are all confirmed accurate. **No hard directional gate is introduced anywhere in this blueprint** — every BTC/regime/RS input is a soft weight with a hard floor, and the one mechanism that removes a hard gate (short bypass) is bound to the location/approach precondition so it cannot become an end-of-move chase. I could not confirm the live running `.env` value of `CRYPTO_REGIME_DIRECTION_SOFT` (OPEN DECISION #1) — flagged as needing 대표님 confirmation rather than asserted.

---

# APPENDIX — 컴포넌트별 검증 설계

## [directional-philosophy]
## Directional Philosophy & Anti-FOMO (CORE) — Verified Blueprint

### Governing principle (unchanged, codebase-confirmed)
DIRECTION emerges from **price LOCATION × APPROACH CHARACTER × follow-through**, never from a regime label. Regime/BTC context = SOFT, PER-TF WEIGHT (score nudge / size multiplier), never a binary on/off gate. This is the operational answer to the verified −19% / PF 0.40 root cause: every engine enters at `last.close` (trend_pullback.py:230-238) and 97% of zone-scenario fires are already past enter1 by median 1.83R (SYSTEM_DIAGNOSIS:41), so 70% die with no follow-through (TIME_STOP 43% MFE≈0.43%, HARD_SL 27%).

**Decisive architectural fact (re-confirmed by reading code):** the entire anti-FOMO toolkit already EXISTS but is UNWIRED. `classify_approach_character` is consumed only by engine_profile.py:585 logging. `build_zone_map`/`zone_scenario` run observe. LSR engine (long_short_ratio_signal.py) has ZERO location check. `direction_block.has_safety_block` cleanly separates SAFETY blocks (never bypass) from DIRECTIONAL regime blocks (bypassable). The work is WIRING + one new SSOT label, not new edge invention.

### Build order (revised after verification)

**Phase EARLY — measure + soft, zero behavioral risk**
1. **Build `price_in_zone` + `entry_context_type` SSOT label** (NEW — genuinely absent). Compute in `_build_decision_context` (engine_profile.py:~530, alongside the existing zone_map block). `price_in_zone` = `any(z.lo <= mark <= z.hi for z in _zm.zones)` — **iterate ALL zones, NOT nearest_support/resistance** (those split at the price line and a band containing price is neither). `entry_context_type ∈ {structural_reversal | trend_follow | breakout | fomo_chase}`: `fomo_chase = (not price_in_zone) and appr_character=='panic'`; `structural_reversal = price_in_zone and appr_thesis_aligned and appr_character=='orderly'`. Log only.
2. **Verify regime-soft is working (already live).** `CRYPTO_REGIME_DIRECTION_SOFT=soft` is set in `.env` (18:40) and the bot restarted after (19:23, PID 96682) → already loaded. This is NOT a future task. Action = confirm the long-block rate collapses in B1 observe logs forward; keep MTF/market_bias/safety hard blocks intact (apply_regime_direction_policy already guarantees this — pure/tested, confluence.py:110-124).
3. **Run analyzers FIRST** on `data/entry_decisions.jsonl` (appr_* already recorded since CRYPTO_APPROACH_CHAR_OBSERVE_ENABLED ON): per-engine panic%, thesis_aligned net-R, price_in_zone net-R. Use reconstructor net-R (`build_learning_positions`, apply_fill_guard) — never gross; exclude stale-fill fake-wins + external-close estimates. Expect thin cells (~96 closes) — set honest n thresholds. This sequences every enforce below.
4. **Wire `thesis_aligned` as a SOFT size multiplier.** Slot a new factor into the multiplicative product at executor.py:1280-1283 (already guarded by `_resolve_combined_mult_clamp`): True→×1.1, False→×0.7, **None→×1.0 explicitly** (thesis_aligned is nullable, approach_character.py:117). Hold the exact weights until step-3 cohort justifies them (don't hardcode intuition — 0-A).

**Phase MID — surgical per-engine gates (the 64%-of-losses fix)**
5. **FADE engines (FearGreed/LSR) require location proximity** as precondition: long needs `at_support OR price_in_zone`, short needs `at_resistance OR price_in_zone` (key_levels.at_support/at_resistance, 0.5%, or zone band). Surgical — preserves the LSR×funding_flat +0.01R pocket (n=11, engine_eligibility SSOT) vs blanket-disabling. **Behavioral → gate live-activation on forward cohort + /codex-quant** (codex_required, learning-adjacent); build correct now.
6. **Directional engines get approach gates** (NEW wiring — breakdown/support_dip have none today): Breakdown short at resistance requires `approach=='orderly'` (panic→breakout 69% = skip); reversal longs skip when `predicts=='break'` (panic→breakdown 69% = falling knife); TrendPullback long requires `character != 'panic'`. Thresholds are study-derived. CAUTION: study is daily/weekly; 15m intraday capitulation is ~35% near-noise — validate on live 15m cohort before enforce.
7. **BTC per-TF context + RS as additive weights** (REVISED): the existing alt_gate block (alt_gate.py:506-527) is already score×RS-conditioned, not pure binary — layer additive per-TF nudges (BTC trend via trend_direction_from_candles on 1h/4h, weighted by TIMEFRAME_WEIGHTS) that can OVERCOME adverse BTC, and extend relative_strength to emit rs_1h/rs_4h (currently single CRYPTO_RS_TF).
8. **Mirror the short bypass** — add `is_directional_block_short` (only `_long` exists, direction_block.py:53). **Bind it to #5/#6**: a reversal short must also pass orderly+price_in_zone or it becomes the exact end-of-move chase. Per short-edge-unproven lesson, enable bypass + shadow-log only; no live size-up until regime-conditional evidence.
9. **Engine-type taxonomy** (REVISED → lightweight registry, deferred): a dict mapping engine→{reversal|continuation|fade} consumed by the soft layers above, NOT a new gating chokepoint (avoid blast-radius + diversity erosion). After per-engine gates prove out.

**Phase LATE — zone-anchored entry placement (the deepest fix, capstone before dashboard)**
10. When a zone exists and price already chased past enter1 (born_runaway), emit a limit at zone enter1 (zone_scenario.enter1, already computed) or downsize/queue_pullback, reusing scenario_queue WATCH→APPROACH_CONFIRM. Touches order placement → codex_required (order_execution + broker_adapter), forward-cohort gated. Wiring, not rebuild.

### Anti-recurrence guarantees
- **No hard directional gate**: every layer is soft-prior or location/approach precondition; regime stays soft (already live); short bypass REMOVES a hard gate.
- **No FOMO recreation**: location precondition + approach gate are precisely what kill end-of-move chases while preserving orderly reversals (support-bounce longs +EV in downtrends, resistance-reject shorts in uptrends).
- **observe→enforce discipline**: logic built correct NOW; LIVE-ACTIVATION of any behavioral change (#5,#6,#8,#10) gated on forward reconstructor-net-R cohort + /codex-quant. Nothing hidden in permanent observe.

**OPEN DECISIONS:**
- Point #2 regime-soft is ALREADY LIVE (.env=soft, bot restarted 19:23). 대표님: confirm this was intentional go-live (CLAUDE.md says go-live=운영 판단) and that we should now monitor forward long-block-rate rather than treating it as a pending task.
- thesis_aligned size-multiplier weights (×1.1 / ×0.7): ship as placeholder-neutral (all ×1.0) until step-3 cohort justifies, or ship with the proposed asymmetric weights immediately on the strength of the M1.6 study file (which is a separate offline study, NOT the live bot's reconstructor cohort)? Recommend neutral-first per 0-A.
- FADE-engine location precondition (#5) is behavioral and learning-adjacent — confirm we build it correct now but keep it OFF (observe) until forward cohort, vs activating immediately given the −11.9R / 64%-of-losses evidence is already strong. The pocket (LSR×funding_flat) is only n=11.
- Short-bypass (#8) fomo_risk: confirm it ships shadow-only (no live short size-up) until regime-conditional short edge is proven, per the short-edge-unproven lesson — i.e. enable detection/bypass but not sizing.
- Engine-type taxonomy (#9) scope: confirm the lightweight registry-as-input approach (not a new gating chokepoint / not an engine-merge) to protect signal diversity.

## [engine-architecture]
## Verified Blueprint — Modular Invokable Engine Architecture

### Core decision
Build a single **EngineRegistry** (SSOT for instances + metadata + lifecycle) plus a structural **Protocol** + **@register_engine** decorator, collapsing today's 7 hand-synced touch-points (dual pool bot.py:2162/1039, dedup pass bot.py:1157, `_ENGINE_GROUP` cross_engine_confluence.py:28, `SL_BASIS_BY_ENGINE` sl_basis_registry.py:36, engine_profile profiles, backtest presets, main.py:171-184). All 10 candidate points survive verification (8 keep, 2 revise, 0 drop). No hard directional gate, no FOMO re-creation.

### What is TRUE today (verified, build ON these)
- `build_zone_scenario` (zone_scenario.py:37) already emits enter1/enter2/structural_sl/tp with the enter1>enter2>sl invariant — chart-pattern engines reuse it for geometry.
- `shadow_runner.log_blocked_opportunity` (:186) / `refresh_open_shadow_signals` (:305) are live and carry **zero** kill_switch / record_trade_result refs — EXPERIMENTAL shadow-fire isolation is structurally true and MUST be preserved.
- `kill_switch.py` atomic-disk pattern → reuse for `data/engine_lifecycle.json`.
- `classify_eligibility` (engine_eligibility.py:334) returns eligible/downsize/suppress; the **+EV pocket is verbatim** at engine_eligibility.py:8 (LSR×funding_flat +0.010R n=11 win54.5%).
- `get_stats_by_engine` (trade_logger.py:712) → Telegram `/engines` control plane.
- Tier1 event engines (tier1_funding_cliff.py:108, tier1_obi_extreme.py:124) take `evaluate(event)` — model an explicit **EventEngineProtocol**, do not flatten.

### What is NOT live (corrections — these need ACTIVATION, not "reuse of live")
1. **weapon_weights is DEFAULT OFF** (bot.py:2600, `CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED` unset = no-op). Composite scoring must *activate* it, not claim it is already applied.
2. **eligibility verdict is OBSERVE-ONLY** (engine_profile.py:668-671 ctx record, no sizing consumer). Using it as a soft multiplier is a new wiring gated by forward cohort.
3. **build_zone_scenario is OBSERVE-only** — chart engines consuming it for live SL/TP is new activation.
4. **suppression.py is DEAD + gross/fee-blind** (`_compute_pair_pnl_pct` :109 docstring "수수료 미반영"). REWRITE on `build_learning_positions` net-R; never wire the gross version.

### Architectural reality the Registry must NOT erase
Between the engine pool and `max(analysis_score)` selection (bot.py:2610) sit: preset-filter (`_engines_for_preset`), regime-adjusted preset (`get_regime_adjusted_preset`), per-symbol pools (`_engines_per_symbol`), and the AlBrooks `second_entry_engine` meta-engine (`attach_inner_engines`). `Registry.active_instances()` replaces the pool *construction*, not this downstream filtering chain. main.py:171-184 builds only ~13 engines (no Scalp/Day/Wyckoff/optional) vs bot.py's 19 core + optional — routing both through the Registry kills that divergence.

### Selection scoring (soft, symmetric — the critical guard)
Replace raw `max(analysis_score)` with `composite = analysis_score × weapon_weight × eligibility_mult × group_diversity_bonus`. MTF already inflates via combined_score replace (bot.py:2521-2548) — composite must normalize cross-engine so a niche bad engine cannot win on raw score. **Every regime/BTC/group/direction input is a WEIGHT (penalty/multiplier), never a binary block.** `suppress` maps to a small floor, not 0, until a forward cohort (n>=30) + /codex-quant authorizes 0. Per-TF alignment is a soft prior; BTC multi-TF context is a weight.

### Lifecycle (the mission's on/off-as-maintenance)
`data/engine_lifecycle.json`: states ACTIVE | DISABLED_MAINTENANCE | EXPERIMENTAL | AUTO_SUPPRESSED + disabled_at/reason/net_r/n/history. AUTO_SUPPRESSED fires ONLY off reconstructor net-R (fill-artifact-cleaned: exclude 0-min stale-fill fake-wins and external-close estimates) with n>=20 min-sample. EXPERIMENTAL engines still `evaluate()` but route to shadow (source='engine_experimental'), never to kill_switch/record_trade_result. Re-enable gate: forward n>=10 net_r>0 + /codex-quant (learning-loop codex_required).

### Immediate evidence-backed action (with guards)
FearGreed + LSR are LIVE in .env (=1) and produced the n=98 losses → set DISABLED_MAINTENANCE/EXPERIMENTAL (shadow ON). Extract LongShortRatioFlatFundingEngine for the +EV pocket but **shadow-first** (n=11 too small to live-activate). Breakdown is CORE (bot.py:2165) → EXPERIMENTAL downsize 0.5 only after 수치(threshold)-vs-알고리즘(logic) diagnosis — do not blanket-kill (it carries structural-short potential and short edge is regime-conditional, unproven).

### New build (MISSING)
ChartPatternEngine base (H&S, DoubleBottom=reversal-long-in-downtrend, Triangle/Flag=breakout-direction) reusing build_zone_scenario; cup&handle deferred (rounded-base lookahead risk). Add MarketSnapshot.candles_1w/1mo via public unauth Binance klines (policy-allowed). Integrate dead liquidation_map.py into the reserved G22 zone slot (confluence_zone_map.py:15, family down-weighted for spoof risk). Per-engine `safe_eval` wrapper at bot.py:2511 (defense-in-depth — the network-crash vector is mostly already mitigated at the client layer, so justify on engine-body robustness). Propagate TradeSignal.engine_group from _ENGINE_GROUP for group-level cohort/suppression.

### Build order
Early: Protocol+Registry+metadata consolidation+SSOT unification (route bot.py AND main.py)+safe_eval+engine_group. Mid: lifecycle store+net-R suppression(rewrite)+shadow-experimental+composite scoring (activate weapon_weights & eligibility soft)+chart engines+1w/1mo+liquidation/G22. LAST: Telegram control plane + dashboard reorg (engine inventory -> 크립토 자세한 진단; BTC/major-alt observation panel in its place).

**OPEN DECISIONS:**
- weapon_weights and eligibility are both currently INACTIVE (default-OFF / observe-only). The composite scoring point depends on activating them as soft multipliers. Confirm: activate weapon_weights live (CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED=1) now, or keep observe and gate composite activation on a forward cohort? (Past lesson: observe->enforce only after evidence, but don't hide finished logic in permanent observe.)
- Bleeder engines FearGreed + LSR are currently LIVE in .env (=1). Confirm immediate disable to DISABLED_MAINTENANCE (stop the bleed now), vs keep firing while the Registry/lifecycle machinery is built. Disabling now stops -EV but loses the controlled A/B baseline.
- Breakdown is a CORE always-on engine. Demoting it to EXPERIMENTAL/downsize-0.5 is a real behavior change on a structural-short engine. Confirm the 수치(threshold) vs 알고리즘(logic) diagnosis should run BEFORE any demotion, and whether short-side demotion is acceptable given short edge is unproven/regime-conditional.
- The new LongShortRatioFlatFundingEngine (+EV pocket) rests on n=11 (win 54.5%, +0.010R). This is below any safe live-activation sample. Confirm it ships shadow-only first (forward cohort n>=30) rather than live, even though it is the one +EV pocket.
- Re-enable promote gate is forward n>=10 net_r>0 + /codex-quant. Confirm n>=10 is the intended bar (vs the n>=30 used elsewhere for enforce gates) — n=10 may be noise-prone for a re-enable decision.

## [btc-multitf-core]
## btc-multitf-core — Verified Blueprint (the anchor)

**Architectural invariant (non-negotiable):** the BTC anchor is a *measured-then-weighted soft prior*. It emits a CONTINUOUS float and structural Zones — it NEVER emits a directional verdict string into the decision path and NEVER becomes an on/off gate. This is enforced because confluence.py already stacks THREE long-side hard blocks (MTF verdict `BEAR_ALIGNED/DEAD_CAT` at :355 + :401-402 + :421; regime direction policy at :365; market_bias.block_long) — that stack is the verified 100%-short FOMO root cause. Adding a fourth gate is forbidden.

### Layer 1 — Ingestion (early)
- Add `candles_30m`, `candles_1w`, `candles_1mo` to `MarketSnapshot` (all `default=()`, mirroring `candles_4h`/`candles_1d` at market_data.py:67-68). `StaticMarketDataClient`/backtest return `()`.
- Add `"1M": 43200` to `_INTERVAL_MINUTES` (binance_live_client.py:109-113; 30m/1w already present).
- Fetch in `get_snapshot` (market_data.py:318-339) behind a new `CRYPTO_BTC_HIGH_TF_CANDLES_ENABLED` flag, mirroring the `CRYPTO_LOW_TF_CANDLES_ENABLED` pattern at :329-331. Apply to BTC only initially (cost control).
- **Lookahead:** keep `_closed_candles` (market_data.py:305) for 30m. For 1w/1mo the forming-bar handling is an open decision (below). Verify Binance kline limit cap (likely 1500) supports the bar counts EMA200 needs.

### Layer 2 — Per-TF reports (early/mid)
- Reuse `analyze_timeframe` (multi_timeframe.py:55, needs ≥20 closes; ≥50 for EMA50) and `trend_direction_from_candles` (technical.py:65).
- **Refactor `analyze_multi_timeframe` (the real public entry at confluence.py:139), threading an optional `weights` param through to `synthesize`** (fallback to global `TIMEFRAME_WEIGHTS`). Give BTC a 9-TF weight map as named constants; 1m/5m carry tiny weight (~0.03–0.10) in the BTC map ONLY. The global alt path (multi_timeframe.py:11-16) stays unchanged so 1m noise never pollutes alt confluence.
- **EMA200:** compute on `candles_1d` (and `candles_1w` where ≥200 bars). `ema_series` SMA-inits over the first `period` bars (technical.py:50-55), so add a min-bars quality guard: return `None` below ~2×period rather than emitting near-flat noise. **Weekly EMA200 feasible; daily feasible if limit>200; monthly EMA200 impossible (~95 bars) → must return None.**

### Layer 3 — Unified frozen `BtcMultiTFState` (mid)
- `@dataclass(frozen=True)`, computed ONCE before the alt loop, TTL-cached behind a module-level `threading.Lock` (reuse the binance_live_client.py:142 pattern) because the scan runs in a `ThreadPoolExecutor` (market_data.py:496-497). Passed immutably to all alt evals — replacing the fragmented views (alt_gate 15m last-2-close at :134-135; engine_profile 1h/4h at :514-515).
- Fields: `per_tf` reports; `dominant_trend`; **`trend_confidence: float` = (bull_tfs − bear_tfs)/valid_tfs** (count-based over 9 TFs, more discriminating than the weight-only `weighted_score`); `nearest_support`/`nearest_resistance` (`Zone`); `reversal` state; `ema200_1d`/`ema200_1w` position.
- **Structure:** call `build_zone_map(btc_snapshot)` but with a wider `tol_atr_mult` / 4h-ATR (default 0.5×15m-ATR under-clusters macro levels — confluence_zone_map.py:131,141-147). Enrich `_collect_levels` with weekly/daily fib + 4h/1d volume-profile + MA/VWAP families (noted missing at :15) and wire the DEAD `estimate_liquidation_zones` (liquidation_map.py:44, zero callers confirmed) as `family='liquidation'`, within ~5% of price, density-capped (fills reserved G22 slot, :15).
- **Enrichment (pure reuse, no gating):** `compute_ichimoku` (1d), `compute_ma_alignment` (4h), `classify_approach_character` (15m), `compute_vol_state`, `classify_trend_reversal` (trend_reversal.py:320). approach+reversal flag the support-bounce reversal-long windows to PRESERVE.

### Consumption discipline
1. **First**: add `btc_trend_confidence`, `btc_dominant_trend`, `trend_1w`, `trend_1mo` as **observe-only** fields in `engine_profile._build_decision_context` (precedent: trend_1h/4h at :514-515; zone observe block with rollback flag). No behavior change.
2. **Only after forward-cohort net-R + /codex-quant**: activate as an **asymmetric SOFT size multiplier with hard floor**: `size_mult = max(0.5, 1.0 + btc_trend_confidence*weight)`, larger penalty when BTC opposes (floor 0.5), smaller bonus when aligned (cap ~+15%). Reversal longs in BTC downtrends stay ≥50% size (support_bounce_study +EV). Design the logic NOW; gate LIVE-ACTIVATION on evidence — do not hide finished logic in permanent observe.
3. Consumed by alt engines via an optional `btc_context: Optional[BtcMultiTFState]=None` plugin parameter. Replace `alt_gate._get_btc_direction_from_snapshot` (15m last-2-close) with the 9-TF score used to **adjust selectivity** (raise rvol/score bar when BTC strongly opposes) — NOT a pass/block. Note: alt_gate's current `btc_misalign` is already score+RS-conditional (alt_gate.py:511, thresholds 60/70/80 at :499-504), so this is a quality upgrade, not removing a hard gate; do not let it tighten INTO one.

### Dashboard (LAST)
After logic is built and validated: additive `btc_anchor` + `alt_observation` keys in `crypto_dashboard.json` (schema `crypto_dashboard.v2`, crypto_dashboard_state.py:47; additive-only, V3 untouched), reusing `relative_strength.vs_btc_pct` (:62). Execute the mission reorg: MOVE `_crypto_entry_algorithm_inventory` (:605) output into the 크립토 자세한 진단 section and put the new BTC/alt-observation panel in its place.

### Chart patterns (separate workstream, after spine lands)
New `engine/observe/analysis/chart_pattern` on the shared fractal base (key_levels._detect_swings :136; indicators.find_swing_highs/lows :418-430), no scipy. Start with double-top/bottom (most quantifiable). Independent observe-only engines (DIVERSITY lesson + plugin on/off lifecycle).

**OPEN DECISIONS:**
- 1w/1mo forming-bar policy (point 10 tension): keep the substantially-complete forming weekly/monthly bar for trend FRESHNESS, or drop it for strict lookahead safety? Trend-direction use can tolerate the forming bar, but PATTERN-COMPLETION logic on the same bars cannot (lookahead). 대표님 call: split the rule (forming bar OK for trend_confidence, forbidden for pattern triggers) vs uniform drop.
- Monthly EMA200 is impossible (~95 monthly bars on Binance since 2017). Confirm: drop candles_1mo EMA200 entirely and rely on weekly EMA200 as the macro anchor, or accept a shorter monthly EMA (e.g. EMA20/50) as the 'macro' field with a clear label?
- Live-activation weight + floor for the size multiplier (point 5): the float→size_mult mapping (weight magnitude, +15% align cap, 0.5 floor) must be cohort-validated before going live. 대표님 sets the evidence bar (forward-cohort n threshold + /codex-quant sign-off) that flips it from observe to active — keep it OUT of permanent observe.
- Scope/cost of BTC high-TF fetch: BTC-only (cheapest) vs BTC + major alts. 9-TF per-symbol klines multiply API calls under the ThreadPool scan; confirm BTC-only for the anchor with alts ingesting only the cheaper TFs they already use.

## [Major-alt observation & per-TF relative strength (alt-relative-strength)]
## Verified Blueprint — Major-alt observation & per-TF relative strength (alt-relative-strength)

**Verification stance:** infrastructure is real and mostly correct (compute_relative_strength is TF-parameterized; candles_4h/1d exist; engine_profile already emits 3 RS keys). This redesign is **corrective + additive**, not greenfield. Two curator/candidate claims were factually wrong and are corrected below.

### Two corrections that change the design (read first)
1. **MTFConfluenceSwing is a TREND-CONTINUATION engine, not a reversal engine.** It requires `htf_bull` (4H+1H EMA20>EMA50) for longs (mtf_confluence_swing.py:167,190) and is classified `_TREND_ENGINES` in regime_engine_gate.py. It is structurally incapable of a reversal long in a downtrend. The support-bounce reversal edge lives in **other** engines (support_dip_long_signal, wyckoff_spring, liquidation_recover). → Soften `_rs_confirms` for **signal-diversity + null-safety**, NOT "to preserve reversal longs." The reversal-preservation work belongs to those other engines (separate component), not here.
2. **alt_gate major_alt tier uses a DIFFERENT RS source than `vs_btc_pct`.** It calls `compute_alt_btc_rs(candles_15m, btc.candles_15m)` → `AltBtcRsResult.trend` (alt_gate.py:491-504), independent of the 1h universe `relative_strength.vs_btc_pct` (which only exists when `CRYPTO_RS_ENABLED=1`). Do not claim vs_btc_pct already feeds the gate. Treat them as two sources and add 1h vs_btc_pct only as an additive soft nudge in OBSERVE.

### EARLY (system, behind flags default-off; design-correct now, enforce later)
- **Soften the RS gate (mtf_confluence_swing.py `_rs_confirms`).** Return a bounded float addend instead of bool: RS available → map percentile to +/- score (long: pct≥80 full, 40–60 ≈ 0, <20 small negative; inverted for short); **RS None → 0 (neutral, never block)**. Keep the existing min-score threshold so other factors compensate. New envs `CRYPTO_MTF_SWING_RS_MIN_PCT` / `_RS_SHORT_MAX_PCT` retire the magic 60. **fomo_risk control:** keep the low/mid-RS penalty meaningful so softening does not admit MORE end-of-move continuation entries (the proven FOMO failure). codex_required (signal logic).
- **RS null-safety + universe guard (everywhere).** `relative_strength None OR universe N<3` → treat as neutral, emit `rs_available=False`, never block. `_percentile_from_rank` count≤1 → 100 (relative_strength.py:97) is degenerate at small N — guard it. Absolute-return noise floor: #1 leader `return_pct` < ~0.5% over the window → mark RS uninformative (flat market). Apply in mtf_confluence_swing, alt_gate, engine_profile.
- **Wire 4h/1d cross-universe RS.** MarketSnapshot is `@dataclass(frozen=True)`, so add `relative_strength_4h` / `relative_strength_1d` fields, a 2nd/3rd `compute_relative_strength(tf_attr=..., lookback=...)` call in bot.py:2437+, and extend the `dataclasses.replace` inject (bot.py:2474). Keep `relative_strength` as the 1h alias. Gate per-TF: `CRYPTO_RS_4H_ENABLED`/`_1D_ENABLED` (default off), master `CRYPTO_RS_ENABLED` overrides.
- **Emit per-TF RS context + agreement score (engine_profile.py:498-506).** Add `rs_percentile_4h/_1d`, `rs_vs_btc_pct_4h`, the currently-dropped `rs_rank`/`rs_return_pct`, `rs_bucket` (reuse engine_eligibility.rs_bucket), and `rs_agreement_score = (#TFs outperforming BTC)/(TFs available)` in 0..1. All record-only. This is the per-TF measurement the mission requires (alignment per TF, not blanket regime). codex_required + quant (learning_loop context).

### MID (measurement to earn enforcement)
- **analyze_rs_cohort.py** mirroring analyze_lsr_threshold.py: read decision context from the journal, join `decision_id → opener_id → trade_log`, net-R via `build_learning_positions` (reconstructor SSOT, position_reconstructor.py:615), group by `engine_name × rs_bucket × rs_agreement band`, output mean_R/win_rate/n. **Forward/OOS only; exclude stale-fill fake-win and external-close estimates** (fill-artifact hygiene). This is the gate that legitimizes observe→enforce.
- **alt_score floor + alt_gate soft nudge (OBSERVE-log first).** Raise `_score_btc_alignment` misalign return from 0.0 to small positive (~`_AXIS_MAX*0.15`) so a counter-BTC reversal isn't axis-zeroed; **leave the `total_score<40` block unchanged**. In alt_gate, keep the 15m `AltBtcRsResult.trend` band as-is and add 1h `vs_btc_pct` as an additive ±5 nudge — observe-log the would-be threshold before changing behavior. codex_required (gate_policy).
- **RS FOMO-RISK flags (record-only, never block).** `rs_fomo_risk` when `rs_percentile>85 AND long_short_ratio_pct>80`; `rs_funding_crowding` when `rs_percentile>70 AND funding_rate>~0.0001`. Inverse (weak RS + capitulation funding) tagged reversal-context. The only correct use of high RS = warning, not chase. Directly instruments the verified root cause.

### LATE (dashboard last — per mission)
- Pass the structured RS dict (already built at bot.py:2447) as `rs_leaders: list[dict]` directly into the dashboard state's existing `rs_leaders` field (crypto_dashboard_state.py:2050/2335), retiring `_parse_rs_leaders_from_log` regex (:2562). Add the mission's "BTC 관찰 + 메이저 알트 관찰" panel = symbol×TF (15m/1h/4h) grid of outperforms_btc + percentile for the major-alt tier. **Keep `schema_version=crypto_dashboard.v2`** (V3 passthrough needs no edit).

### Dropped (re-affirmed): every RS-streak / RS-velocity / "chase the accelerating leader" sizing boost (high+accelerating RS IS the end-of-move FOMO signature — MFE 0.31R, 70%<0.5R), plus stateful ring buffers / 30d z-score / half-life / dynamic correlation sectors / market-cap-weighted RS (heavy, lookahead-prone, low evidence).

**OPEN DECISIONS:**
- MTFConfluenceSwing soft-RS fomo tradeoff: since this engine fires pullback+breakout+RVOL in a confirmed trend, how aggressive should the low/mid-RS penalty be? Keep a real negative for <20 pct (anti-FOMO) or only reward high RS and never penalize? Needs 대표님 call on FOMO tolerance for trend-continuation entries.
- alt_gate major_alt RS source: keep the existing 15m AltBtcRsResult.trend as the primary band and add 1h vs_btc_pct only as a soft nudge, OR migrate the gate to the 1h universe RS entirely? They are two independent computations; mixing without a decision risks double-counting.
- 4h vs 1d lookback values for compute_relative_strength (curator suggested ~30 bars 4h, ~20 bars 1d) — confirm or set per backtest; these are thresholds (0-A: don't hardcode by intuition).
- rs_agreement_score weighting: should multi-TF agreement become a soft sizing prior in OBSERVE now (record-only) or wait until analyze_rs_cohort.py shows net-R lift? Recommend record-only until cohort evidence, but 대표님 may want the observe sizing-weight wired sooner.

## [chart-pattern-engines]
## Component: Classic chart-pattern detection engines (NEW)

Verified against actual code. All primitives the design depends on exist; the design is buildable. Five factual errors in the curated summary are corrected below — none are fatal, but two change the framing (registry-as-reuse and liquidation-as-amplifier).

### Build order (system logic strictly before dashboard)

**Phase 0 — shared geometry (do once, before any engine):**
- `_detect_peaks_and_troughs(candles)` (alternating pivots), `_fit_trendline(pivots)` (slope regression), and a ported NaN/None-safe OHLC extractor from `engine/observe/analysis/trend_reversal.py:118 _aligned_ohlc` (drop a whole candle if any field is NaN — keeps close/high/low index-aligned).
- Reconcile the 3 pivot impls: `indicators.py:418 find_swing_highs`/`:430 find_swing_lows` (strict `>`/`<`), and `trend_reversal.py:168 _find_pivots` (uses `==` vs window max/min — already accepts flat pivots, contrary to the summary). The shared primitive takes an `equal_ok` flag; default it to mirror `_find_pivots` (==) since double-top/triangle need flat tops. Exclude the last `half` bars (right-confirm) for lookahead safety, as `_find_pivots` already does.

**Phase 1 — plug-in scaffold (NEW infra, not reuse):**
- `BaseChartPatternEngine` with `.evaluate(snapshot)->Optional[TradeSignal]` (convention confirmed: `wyckoff_spring_signal.py:86`, `fibonacci_pullback_signal.py:44`, `donchian_volume_breakout_signal.py:142`) and `.is_enabled()` reading `CRYPTO_<NAME>_ENABLED`.
- **Correction:** there is NO existing engine registry. The live scan list is HARDCODED at `main.py:217 _base_engines` (and `engine/infra/backtest/simulator.py:546` for backtest). A `PATTERN_ENGINE_REGISTRY` + `load_pattern_engines()` is new infrastructure; wiring it requires editing `main.py` to consume the loader. Build it, but bill it as new infra, not reuse.
- **Default-ON vs OFF:** the dominant codebase convention is `default=True` (donchian/keltner/fvg/multi_tf all default ON — `donchian_volume_breakout_signal.py:71` is `default=True`, NOT OFF as the summary claimed) and lesson `feedback_verified_features_default_on.md` says verified features ship ON. A brand-new *unverified* detection engine legitimately ships `default=OFF` under the *observe→evidence* lesson, but the design must state this reconciliation explicitly (new+untested = OFF until forward cohort; flip ON after n>=30 + /codex-safety), not claim default-OFF as the house convention.

**Phase 2 — engines, reuse-maximizing order:** DoubleTop/Bottom → H&S/iH&S → Bull/Bear flag → Asc/Desc triangle → Rising/Falling wedge → Cup&Handle → Symmetrical triangle (observe). Broadening/bump-and-run/rounding = documented `ENABLED=0` stubs (no silent `pass`, §0-C), deferred until `candles_1w`/`1mo` exist (`MarketSnapshot` has none today; `_closed_candles` + `binance_live_client._INTERVAL_MINUTES` already support `1w`, so adding the field is the only gap).

### Three cross-cutting pillars (all verified buildable)

**A. Anti-FOMO by construction** — fire only on a *closed* candle (`candles[-1].close` vs `[-2]`, no wick/intrabar, lookahead-safe per `trend_reversal.py:16`); tight neckline-proximity zone, SKIP if price already traveled >0.5·ATR past; fire-once idempotency keyed on the **formation/bar timestamp** (mirror `htf_swing_failure_signal.py:74 _last_4h_ts`, which keys on `prev_4h.timestamp` — cleaner than a wall-clock cooldown). Optional retest mode feeds the neckline as a zone boundary into `scenario_queue.py` (WATCH→APPROACH_CONFIRM→ENTER_1/2, `:50-55`), but real placement is UNWIRED (P5) so retest is observe-only until that lands.

**B. Structure-relative SL/TP** — REUSE `zone_scenario.build_zone_scenario(snapshot, side, engine)` (`:37`), which already computes `enter1`/`enter2`/`structural_sl`(=floor.lo−buf)/`tp`(=opposite band) AND `room_fav_r`/`room_sufficient` via `compute_expected_net_r`. Use its `room_fav_r>=1.0` as the R:R gate (don't build a parallel one). ATR fallback via `technical.py:151 wilder_atr`; vol-regime adjust via `volatility.py:86 apply_sltp_multiplier`. Emit `sl_basis` (field exists, `:71`); for TP attribution use the `entry_factors` tuple — **`tp_basis` does NOT exist on TradeSignal**, so don't assume it (a new field = dataclass change + caller audit, avoid). Min-height (>=1·ATR) + min-touches/separation gates (env-configurable, §0-A) kill dwarf/fee-eating patterns (attacks verified −174 fee drag, avg −0.189R).

**C. Safety without a hard directional gate** — every engine calls `confluence.analyze_snapshot`; `hard_block` (volatility/event/standdown/tier1, confirmed non-directional safety at `confluence.py:42`) → abort, no exceptions. Directional `block_long`/`block_short` route THROUGH `apply_regime_direction_policy(regime, block_long, block_short, soft=...)` (`:110`, docstring confirms soft preserves MTF/market_bias/safety blocks) so reversal longs in downtrends / reversal shorts in uptrends survive (preserves the verified support-bounce +EV edge). Direction is NEVER binary: higher-TF trend (per-TF via `trend_direction_from_candles`), news-conflict, OI, funding, RSI-extreme are SOFT `entry_factors` labels for cohort stratification + conviction — never blocks. Volume-confirm applies to CONTINUATION patterns (flags) only, never reversals. This is the explicit defense against the FearGreed (−6.64R) / LSR (−5.28R) blind-extreme-fading failure.

### Liquidation integration — REVISED (down-weight, not amplify)
`liquidation_map.py:44 estimate_liquidation_zones` is confirmed DEAD (only caller = `tests/test_order_flow.py`). But it is SYNTHETIC: it assumes avg(last N closes)=avg entry and projects liq at fixed leverage tiers. Its own docstring says "가정 기반" and `confluence_zone_map.py:15` explicitly flags it "날조 가능성(fabrication risk) → family down-weight 후 추가, §16 G22". Therefore it is NOT a conviction amplifier — wire it as a **down-weighted observe-only `entry_factors` label** feeding the reserved G22 zone family, and let a forward cohort decide if it has any net-R signal before it gets any weight. The mission's "liquidation→zone integration" is satisfied by the observe label; correctness forbids treating synthetic bands as real clusters.

### Live-activation gate
Ship correct-NOW, default-OFF. While OFF, log every detected-but-not-fired pattern to a journal + `shadow_runner.log_blocked_opportunity(source='pattern:<name>')` (`:186`); `refresh_open_shadow_signals` (`:305`) auto-closes at SL/TP for forward net-R (reconstructor SSOT). Flip `ENABLED=1` per-engine only after forward cohort n>=30 + `/codex-safety` (new SL/TP + emission = codex_required: stop_loss_logic/order_execution) with S0/S1=0. fill-artifact hygiene (stale-fill 0-min fake-win, external-close estimates) excluded from cohorts. Dashboard surfacing (watched patterns in "크립토 자세한 진단", additive fields, schema_version stays `crypto_dashboard.v2`) is LAST.

### Unit tests (mandatory, §0-B): per engine — synthetic SHOULD-detect, near-miss SHOULD-NOT, and a lookahead-no-future-access assertion (guards the S0 risk).

**OPEN DECISIONS:**
- Default state policy for NEW pattern engines: the house convention is default-ON (feedback_verified_features_default_on.md) but new+untested argues default-OFF until forward-cohort evidence. Confirm: all chart-pattern engines ship CRYPTO_<NAME>_ENABLED default-OFF, flip ON per-engine after n>=30 + /codex-safety. (Recommended: OFF-first for these because they are genuinely new and unverified.)
- CRYPTO_REGIME_DIRECTION_SOFT currently defaults to 'hard'. Should pattern engines pass soft=True explicitly (so reversal longs/shorts survive regime blocks for these engines specifically), or wait for the global flag to flip to 'soft'? Passing soft= per-engine is the only way to honor the HARD CONSTRAINT without flipping the global keystone — confirm per-engine soft=True is acceptable.
- Registry refactor scope: building PATTERN_ENGINE_REGISTRY + load_pattern_engines() requires editing the hardcoded main.py:217 _base_engines list (and simulator.py:546). Confirm we refactor main.py to consume the loader now (cleaner long-term, mission's plug-in vision) vs. appending pattern engines to the existing hardcoded list as an interim (less churn). This touches the live scan loop.
- Liquidation label: confirm estimate_liquidation_zones enters only as a down-weighted observe-only label in the G22 family (NOT a conviction amplifier) until a forward cohort proves net-R signal, given both the module and zone-map author flag it as fabrication-prone. (Recommended: yes, observe-only first.)
- candles_1w/1mo: add candles_1w (and optionally 1mo) to MarketSnapshot now (only needed by Cup&Handle / rounding / broadening), or defer those patterns entirely until the field lands? 1w fetch already works via _closed_candles; only the snapshot field is missing.

## [entry-method (zone-anchored, laddered, BTC-weighted)]
## Entry Method — Zone-Anchored, Laddered, BTC-Weighted (verified blueprint)

### Core thesis (verified against code)
The entry method is ~90% built and dormant. The redesign is **wiring + gating + soft-sizing**, not building. Engines stay plug-in **side-providers**; the **zone** provides coordinates (enter1/enter2/structural_sl/tp); the **edge** comes from approach-character + fee-aware room, never from predicting BTC direction.

Grounding facts confirmed by reading the code:
- `scenario_queue.py` is a complete WATCH→APPROACH_CONFIRM→ENTER_1→ENTER_2→MANAGE/ABORT machine with fire-after-save + `fired_legs` idempotency (lines 391-425). `bot.py:1005` passes `fire_fn=None` — observe only.
- `zone_scenario.build_zone_scenario` already emits structural coordinates and `room_sufficient`/`room_fav_r`; invariants enforced (`structural_sl<enter1<tp`), returns `None` on violation.
- The driftless-null proof is real (`entry_quality.py:64`: `exp_net_r ≡ −fee_r`). A zone touch alone is a guaranteed expected loser after fees. Edge = approach orderly/panic (74%/69%, support_bounce_study) + room > 2×fee.
- `combined_mult` (`executor.py:1280`) is an 8-factor product with **no** btc / density / thesis / tier term.
- **Correction to curated design**: structural fields ARE persisted by `paper_broker.py:359-403` into Position — they are *recorded* but no *exit logic* (`position_monitor`) consumes them. Scope = make the fire path USE them as live SL/TP, not "add a consumer that doesn't exist."

### Build order (each lands observe; live-activation gated by forward cohort + /codex-quant)

**Phase A — Correctness wiring (early, codex_required):**
1. **P5 fire_fn** (`bot.py:1005`, gate `CRYPTO_SCENARIO_EXECUTE_ENABLED`): `fire_fn(rec,leg,mark)` maps zone coords → OrderRequest (`stop_loss=rec['structural_sl']`, `take_profit=rec['tp']`, `price=rec['enter1'/'enter2']`). Reuse existing double-fire guard — only the mapping is new.
2. **Engine whitelist** (`maybe_enqueue_scenario`, `engine_profile.py:763`): enroll only reversal/pullback engines (TrendPullback, SupportDipLong, WyckoffSpring, FibonacciPullback, MTFConfluenceSwing); EXCLUDE FearGreedExtreme/LongShortRatioExtreme/Breakdown (82% of losses — their setup IS momentum). Pure config gate via `DEFAULT_LADDER_ENGINES` frozenset pattern.
3. **Fee-aware room filter**: pre-enqueue skip when `room_sufficient=False`; fire-time re-check projected net-R vs current mark; build-time min-RR invariant in `build_zone_scenario`.
4. **scenario_id provenance + cross-path dedup**: add `scenario_id` to Position; at fire, skip if `duplicate_position_guard` shows an open same-symbol position AND cancel competing `pullback_queue` entry (3 concurrent paths confirmed: immediate executor, pullback_queue@bot.py:2295, scenario_queue). Separate path attribution (fill-artifact hygiene).
5. **is_zone_sl flag**: structural SL must NOT parallel-shift in `entry_reprice.py` (it currently shifts entry/SL/TP uniformly). First verify whether scenario-path orders route through entry_reprice at all.
6. **Fire contract test** (`tests/test_scenario_fire.py`): pin rec→OrderRequest MAPPING (SL==structural_sl, TP==tp) + is_zone_sl. Do NOT re-test double-fire/None-mark (already covered in `test_scenario_queue.py`). Gates live flip.

**Phase B — FOMO-prevention gate (early/mid, observe→enforce):**
7. **Approach-character gate** at APPROACH_CONFIRM→ENTER_1 (the `scenario_queue.py:295` TODO): re-classify at the touch moment; panic + not-thesis-aligned (+ capitulation_1h) → ABORT. This is the FOMO fix (median MFE 0.31R root cause), NOT a directional gate — orderly approaches (reversal longs in downtrends) are preserved.

**Phase C — Soft sizing weights (mid, observe→enforce per-factor, codex_required learning_loop):**
8. **Per-TF BTC soft weight**: replace the binary 5-min `get_btc_direction` gate with a per-TF consensus (`trend_direction_from_candles` on 15m/1h/4h × `TIMEFRAME_WEIGHTS`) → `btc_context_mult ∈ [~0.85,1.15]` into combined_mult. **Must also neutralize the existing HARD alt_gate block** (`alt_gate.py:507-508`) so the hard gate doesn't persist upstream. Never 0/1. Reversal engines partially exempt from 4h alignment.
9. **thesis_aligned + density + tier factors** into combined_mult (all sources emitted, none reach sizing): thesis from approach_character, density from `Zone.density` (also preserve `KeyLevel.strength`, currently dropped at `_collect_levels`), tier from `tier_risk_multiplier` (zero-new-code). Atomic combined_mult_breakdown journal line (auditability lesson).

**Phase D — Zone quality enrichment (mid):**
10. **Enrich zone_map**: add 4h swing family, real weekly candles (`candles_1w`, public GET), VWAP/EMA families to `_collect_levels`. Additive density only when co-located with structural families.
11. **Revive liquidation_map** into the reserved G22 family, down-weighted (never standalone, fabrication-risk discipline). Confirming vote only.

**Phase E — Observability (mid):** `scripts/analyze_scenario_queue.py` over `scenario_transitions.jsonl` (transition rates, age-at-entry, abort-reason, min-distance-to-enter1 for expired). This is THE evidence engine that calibrates the placeholder thresholds (approach_k/ttl/runaway_k) and gates live activation. Plus per-style TTL + max-distance + min-density enqueue hygiene.

**Phase F — Dashboard (LAST):** add `scenario_queue_health` to an existing section WITHOUT changing `schema_version=crypto_dashboard.v2`; move `진입 엔진 인벤토리` into `크립토 자세한 진단`; add `BTC 관찰 + 메이저 알트 관찰` panel in its place.

### Discipline
- No hard directional gate anywhere; BTC = per-TF soft weight; approach gate blocks panic-into-support (FOMO), not a side.
- All logic correct NOW, live-activation gated by forward cohort + /codex-quant (don't hide finished logic in permanent observe).
- Momentum engines excluded from zone enrollment preserves signal diversity (independent engines).
- Threshold/param vs algorithm: thresholds are env placeholders calibrated by the observability rollup, never intuition-hardcoded (0-A).

**OPEN DECISIONS:**
- BTC soft-weight reconciliation: replacing get_btc_direction with a per-TF soft mult requires also neutralizing the EXISTING hard block in alt_gate.py:507-508 (btc-misalign → reject). 대표님 — do we (a) convert that alt_gate block to a soft penalty too, or (b) leave alt_gate hard for alts and only soften BTC's influence on combined_mult? Option (b) leaves a residual hard directional gate on alts.
- Maker leg1 taker-fallback (point 7) requires NEW pending-maker live lifecycle code (223B never built — maker_entry.py is pure functions only). Is building the maker order/cancel/TTL lifecycle in scope for this entry-method work, or deferred (use taker for scenario fire initially and add maker later)?
- Whether scenario-path fire_fn should route through the existing entry_reprice pre-submit pipeline (which would also fix the parallel-shift SL issue centrally via is_zone_sl) or bypass it entirely (scenario coords are already live-anchored to the zone, so reprice may be unnecessary). This determines whether point 14 (is_zone_sl) is needed at all.
- Live-activation sequencing: the engine whitelist + room filter + approach gate can run observe immediately, but flipping CRYPTO_SCENARIO_EXECUTE_ENABLED=1 (real testnet orders) needs the forward cohort from the observability rollup first. 대표님 — confirm the gate is 'evidence from N≥30 forward scenarios + /codex-safety pass', not a fixed date.

## [exit-method]
## Exit Method — Verified Blueprint (structural SL/TP, runner-vs-cut, dynamic)

**Verification verdict:** 9 keep, 1 revise (wick-trap), 0 drop. All cited files/functions exist and the designs are buildable on them. The 62 dropped points (FOMO/hard-gate/lookahead/ungrounded) were correctly excluded. Two grounding corrections and one safety-class flag below.

### Design narrative (dependency order)

**Stage 1 — Make computed structural coordinates real (early, keystone).**
- Wire `zone_scenario.structural_sl` → live `Position.stop_loss` via `Position.set_stop_loss()` (base.py:278, no-retreat-safe). Today `executor.py:1396` writes it only into the record-only `structural_invalidation` field behind `scenario_coord_observe_enabled()` (default OFF) and **position_monitor never reads it** (grep=0). This is the single highest-leverage change: HARD_SL abandons 1.13%p MFE because fixed-ATR ignores structure (diag:33).
- Gates: `room_fav_r ≥ 0.8R` AND `abs(entry − structural_sl) ≥ 0.5×ATR`, else fall back to existing fixed-ATR SL. **CORRECTION (must propagate):** frame the `room_fav_r` gate as a *thin-room / over-extension SL guard*, NOT a "born-runaway 97% cure" — SYSTEM_DIAGNOSIS:42 (Codex 교정) states born_pct 97% is the observe-only scenario-QUEUE entry-reach problem, not realized exit −EV. `room_fav_r` (entry_quality.py:60) is driftless-null distance-to-next-opposite-zone; valid as a guard, not as the diagnosis's exit fix.
- Always stamp `sl_basis` (zone_structural/fixed_atr) + `sl_distance_atr` + `room_fav_r` on Position for the Stage-5 cohorts. SOFT per-entry placement, never a directional gate — preserves reversal longs/shorts.

**Stage 2 — Unify RUNNER state (early, pure refactor, prerequisite).**
- Collapse `adaptive_time_stop` (re-derives at :120-124) and `pre_tp_trail_defer` (re-derives at :75-83) onto the single `position_state.classify_runner_state()` SSOT (already wired observe-only at `position_monitor.py:493-499` alongside `ats_runner`). Each module keeps its own ACTION eligibility (time-cap / lock-min); only the STATE comes from SSOT. Same defaults (0.5/0.5) → zero behavior change. Eliminates the documented RUNNER∧EXHAUSTION same-tick contradiction. learning_loop-adjacent → `/codex-review` + `/codex-quant`.

**Stage 3 — Cut losers fast, noise-gated (early/mid).**
- Per-position max-loss-R backstop: close at unrealized R ≤ −X·R (env, observe→enforce), respecting `stop_tighten_guard` min_hold=180s. No existing equivalent (grep clean). Use the `protective_sl_exit` reduce-only carveout precedent (position_monitor.py:1155-1165) for risk-gate-exempt forced exit. Composes safely with wider structural SL — bounds the −0.546R loser tail. (Rename: per-position, not "portfolio".) codex_required.
- Structural zone-reclaim exit: 2 consecutive closes back through the entry band (zone_scenario.py:69 band) + min_hold 60s → close before the wide SL. Requires NEW multi-bar close-tracking state on Position. Observe-first.

**Stage 4 — Differentiate exits by engine (mid, conservative enables).**
- Enable fee-aware breakeven (`breakeven_r.fee_aware_enabled()` default False, `compute_be_offset_raw()` shares backtest math) — correctness fix; BE-that-loses-money is a bug; fees −174 are the largest drag.
- Enable `exit_profile` (default 0): per-engine chandelier mult + BE trigger + `is_tp_extend_denied()`. **MUST land AFTER Stage 2** so per-engine mult feeds one coherent state machine. Observe `resolve_chandelier_mult` would-apply first.
- Add `Breakdown=120m` to `triple_barrier._PER_ENGINE_DEFAULTS` (Breakdown verified absent; currently inherits swing default). Note: actual table is Scalp3m=10/Day5m=20/Day15m=60 (design summary mis-stated some). Observe would-cut count first.
- `pre_tp_trail_defer` ENFORCE (Day15m 14/18 winner-cut) and `tp_downward` ENFORCE stay gated behind forward cohort + /codex-quant.

**Stage 5 — Instrumentation = the empirical enforce gates (late, before dashboard).**
- Three reconstructor-net-R cohort scripts (HARD_SL / TIME_STOP / TRAILING_SL MFE-capture, capture_ratio=net_r/mfe_r, post-exit drift 30/60/120m), fill-artifacts excluded (build_learning_positions SSOT).
- Widen `_sl_exit_reason` (position_monitor.py:163, currently HARD_SL/BREAKEVEN/TRAILING split by SL-vs-entry position) to tag STRUCTURAL_SL vs NOISE_SL — depends on Stage 1 stamping `sl_basis`.
- Liquidation-cluster observe layer: wire dead `liquidation_map.estimate_liquidation_zones()` (zero callers) observe-only — record whether structural_sl sits inside an estimated liq cluster. NO live auto-widen (avoids lookahead). Lowest priority.

### Required revisions before implementation
- **Wick-trap filter (point 9) — REVISE, do not build as cited.** `within_fill_grace()` (triple_barrier.py:110) is a TIME-skip for TIME_STOP only and explicitly does NOT touch SL — it is **not** a bar-close-confirmation primitive, which therefore must be built new. Delaying the HARD_SL path is a stoploss-bug-class risk (unbounded loss on a fast adverse move). Restrict to first ~1-2 bars AND only when SL sits at a structural zone boundary; compose with the Stage-3 max-loss-R backstop so a delayed stop can never bleed past −X·R; observe-first; mandatory /codex-safety.
- Re-frame point 1's `room_fav_r` gate justification (over-extension guard, not born-runaway cure).
- Rename point 3 "portfolio-level" → per-position.

### Live-activation discipline (applies to all aggressive cuts)
All exit logic built/correct NOW; LIVE-ACTIVATION of Stage 3 cuts, pre_tp_trail_defer enforce, tp_downward enforce gated by forward net-R cohorts (reconstructor SSOT, fill-artifact excluded, n≥30) + codex_required safety/quant. Never hidden in permanent observe, never a winner-cut without RUNNER protection, never a hard directional gate.

**OPEN DECISIONS:**
- max-loss-R backstop threshold: design proposes −1.5R. Given avg loss is already −0.546R and structural SL may sometimes sit wider, is −1.5R the right ceiling or should it be tighter (e.g. −1.2R) / engine-specific? Needs 대표님 risk-appetite call before observe→enforce.
- structural-SL room gate threshold (0.8R) and min-distance floor (0.5×ATR) are proposed values, not yet data-grounded. Per 0-A these should be confirmed by the Stage-5 cohort before enforce, OR 대표님 accepts them as observe-stage starting points.
- Wick-trap HARD_SL confirmation delay: do we accept ANY delay on the genuine-stop path (even 1-2 bars), or keep HARD_SL instantaneous and rely solely on the structural-SL placement + max-loss-R backstop to avoid noise stop-outs? This is a survival-floor tradeoff (feedback_high_return 파산방지 바닥).
- Breakdown 120m cap: confirm 120m (2× Day15m) vs a tighter cap, given Breakdown is a top-3 bleeder (−3.19R) and TIME_STOP is pure fee bleed.
- exit_profile enable ordering: confirm it ships only AFTER RUNNER-SSOT unification (Stage 2), not in parallel — design asserts this dependency but it is a sequencing commitment 대표님 should ratify.

## [risk-sizing-engine-health]
## Component: Risk, Sizing & Automated Engine-Health (verified blueprint)

### One truth, three non-overlapping concerns
All metrics source from **`build_learning_positions`** (reconstructor net-R SSOT) with fill-artifact / stale-fill / external-close hygiene applied in every cohort — never gross. Verified path: `trade_logger.py:570-612 _r_history_from_positions` → `build_learning_positions(591)` + `apply_fill_artifact_guard(605)`. Gross-vs-net flip is a named lesson (gross +3.44R → net −0.34R).

### 1. ENGINE HEALTH = maintenance lifecycle (NOT a gate)
New `engine_health_registry.py` reads reconstructor net-R per engine and emits `maintenance_state ∈ {bootstrap, active, caution, maintenance}` + rolling `last_10_net_r` (drift the full-history mean hides). Writes `data/engine_health.json` (confirmed absent today) and feeds the **DASHBOARD ONLY** — suggests, never hard-blocks — until `/codex-quant`.
- Reuse: `data/eligibility_map.json` already computes `{n, mean_r, win_pct, pf}` for 13 engines; registry extends this, no new metric.
- Enumerate all **33** taxonomy labels (`crypto_engine_taxonomy.py:17 _CRYPTO_ENGINE_LABELS`), showing `bootstrap`/n=0 for the ~20 without map data.
- **Asymmetric transitions**: `active→caution` AUTOMATED on net-R; `caution→maintenance` (engine OFF for offline 보완) requires EXPLICIT operator action (Telegram/env) — machine never silently kills an engine (protects signal DIVERSITY). `maintenance→active` after offline fix + ≥10 new shadow/test trades clear a bar. Bootstrap engines fire conservative size + are consecutive-loss-exempt for first N.
- **Reconcile scope**: the 3 worst bleeders (LSR, FearGreed, HTFSwingFailure) are `_CRYPTO_BACKTEST_ONLY_ENGINE_CLASSES` gated behind likely-OFF env flags (`bot.py:1087/1089/1091`). The registry must distinguish `backtest_only`/disabled-config from `maintenance` lifecycle, not conflate them.

### 2. 수치(threshold)-vs-알고리즘(algorithm) decision rule (codified)
- **0 +EV pockets across all dims = edge absent = ALGORITHM broken → maintenance.** Verified: FearGreedExtreme verdict=suppress, pockets=0, sinks=10, mean_r=−0.332/n20 (−6.64R).
- **Global suppress BUT isolated sink cells = CONTEXT problem → tune condition filter, engine stays active.** Verified: Breakdown sinks oi_flat −0.323/n11, rs_mid −0.267/n8, session=us — not edgeless. Honors the named "diagnose 수치 vs 알고리즘 first" lesson.

### 3. Modular EnginePlugin dispatch (mid-phase)
Protocol `EnginePlugin{evaluate()->Optional[TradeSignal], is_enabled()->bool, maintenance_state()->str}`. Registry-driven dispatcher invokes only engines where `is_enabled() AND maintenance_state()!='maintenance'`, replacing `bot.py:1071 _opt_on` if-soup. Build on existing `crypto_engine_taxonomy` scope tuples (`_CRYPTO_RUNTIME/_OPTIONAL/_CANDIDATE/_BACKTEST_ONLY`).

### 4. SIZING chain — fixed layering, no double-count
- **Kelly = GLOBAL per-engine SIZE** (half-kelly on reconstructor net-R, hygiene ON). Verified in `engine_eligibility.py` header: Kelly is global/condition-blind.
- **Eligibility = CONDITION-aware CANDIDATE-SELECTION** (analysis pure fn, gate_policy-adjacent — NOT in risk_engine/engine_profile). Preserves the one verified +EV pocket **LSR×funding_flat +0.010R/n11/pf1.03** that global Kelly would kill. This non-overlapping value is the whole justification.
- **regime_verdict = portfolio context** (observe-only; `engine_profile.py:450` "no consumer reads").
- **Canonical order: eligibility (candidate-select) → regime (portfolio) → Kelly (size).** ⚠️ The "40/49 regime-overlap, 9 P1-only" premise is **UNVERIFIED** — it exists only in CLAUDE.md prose, not in any analyzer/code/diagnosis report. **Must be measured by a script before being used to set enforce order.**
- **Key SSOT audit**: aliases verified at `crypto_engine_taxonomy.py:43/45` (class→short-label). eligibility_map keys on SHORT labels; Kelly keys by `signal_name`. A mismatch → empty history → 2% fallback → −EV engines never downsized. Route all through one `normalize_engine_key()` + add a consistency test.

### 5. Activate-NOW safe protective layers (real-money-zero, no direction)
- `CRYPTO_COMBINED_MULT_CAP=2.0` — byte-identical for products <2.0, caps rare >2.5× stack (`executor.py:1280`, clamp `_resolve_combined_mult_clamp:118`, journals `combined_mult_clamp`).
- Activate `max_portfolio_heat_pct` at 5% (verified =0.0 disabled, `settings.py:198`, validator `[0,1)`).
- Enable `drawdown_damper` **observe** (verified `is_enabled()` default '0', `drawdown_damper.py:32`; schedule loss=2→0.75 is the only step before kill at `max_consecutive_losses=3`). Observe-log + calibrate on the 98-close streak distribution before enforce.

### 6. Dead suppression → net-R + shadow-wire (observe-only)
`suppression.py:108 _compute_pair_pnl_pct` is gross (fee-blind); `should_suppress` (def 271) has ZERO production callers. Rebuild on `build_learning_positions` net-R, wire as `_log_blocked_shadow_opportunity` GATE_SHADOW path only (pattern verified at 10+ executor callsites). ⚠️ Scope it as **observability-only** to avoid a second net-R suppression path colliding with the eligibility layer.

### 7. Enforce gating (doctrine, hardest constraint)
- The **98 in-sample trades that BUILT `eligibility_map.json` (n_rows=98) can NEVER validate it** — circular. Every enforce decision requires forward/OOS cohort n≥30 + `/codex-quant` (or 30-cal-day forward-shadow OOS window). Enforce ALWAYS journals a shadow event — never silent drop.
- First enforce CANDIDATES (after forward cohort) = cleanly-isolated single-dim engine×symbol sinks: **FearGreed×XRP (n12, −0.394R)**, **LSR×SOL (n10, −0.275R)** — removes proven-bad cells without killing untested conditions.

### 8. Direction safety (mission's hardest constraint — GUARD)
- Keep `CRYPTO_REGIME_DIRECTION_SOFT` **soft-DEMOTE, not hard-block** (verified `confluence.py:110 apply_regime_direction_policy(...,soft)`, default 'hard'). soft releases ONLY regime's standalone direction block; KEEPS MTF BEAR_ALIGNED/DEAD_CAT, market_bias, and all safety hard_blocks (verified lines 100-102).
- Reversal engines (SupportDipLong real-fires bypass; Wyckoff/LiqRecover shadow-only via `reversal_bypass_shadow.py`) route through DEMOTE/soft-prior even in adverse regime. Only trend-followers (TrendPullback/Breakdown) get regime-mismatch demotion, and as a WEIGHT per-TF, never binary. Go-live of soft mode gated on `CRYPTO_REVERSAL_BEAR_BYPASS_SHADOW` forward net-R (n≥30) proving reversal-longs-in-bear are +EV (support_bounce_study 5Y: +0.315%).
- **No hard directional gate anywhere** — a blanket bear→block-long recreates the proven-losing end-of-move FOMO counter-trend entries (median MFE 0.31R, root cause of −18.5R).

### Dropped (code-contradicted hallucinations — do not re-add)
- `max_abs_notional_pct` is LIVE at 0.50 (`settings.py:188`), NOT dead.
- `protective_sl_exit` IS set at `position_monitor.py:1165` (carve-out live), NOT dead.
- All FOMO / hard-directional-gate candidates dropped per mission.

**OPEN DECISIONS:**
- The '40/49 regime-overlap, 9 P1-단독' layering premise is UNVERIFIED in code — it lives only in CLAUDE.md prose, no analyzer produces it. Decision: build a script to MEASURE the eligibility-suppress vs regime-block overlap on the 98 closes BEFORE using it to fix enforce layering order? (Recommend yes — otherwise the layering rationale rests on an unsourced number.)
- maintenance_state OFF semantics for the 3 worst bleeders (LSR/FearGreed/HTFSwingFailure): they are _CRYPTO_BACKTEST_ONLY classes behind likely-OFF env flags. Does the registry treat 'config-disabled / backtest-only' as a distinct scope from 'maintenance' (engine improved offline), or collapse them? Affects whether the dashboard shows them as OFF-for-maintenance vs never-ran-live.
- caution→maintenance human-confirm channel: Telegram command vs env flag vs both? Mission says operator turns an engine OFF deliberately — need the concrete operator surface decided before the lifecycle is wired.
- Suppression module fate: rebuild on net-R as observability-only (shadow), OR delete it now that engine_eligibility owns the net-R suppression concept? Two net-R suppression paths risk SSOT drift — 대표님 call on consolidate-vs-keep-as-hook.
- drawdown_damper enforce timing: activate observe now (safe), but enforcing the 0.75×@loss=2 step changes sizing behavior. Confirm it stays observe until calibrated on the streak distribution, or activate enforce immediately as pure downside protection (real-money-zero argument).

## [data-infra]
## data-infra — Verified Blueprint (what we will actually build)

All claims were Read-verified against current code. The layer feeds the rebuilt entry system a richer, baseline-aware `MarketSnapshot` and a clean decision log — **no directional gate, no FOMO trigger** — reusing existing machinery. Built system-logic-first; dashboard last (explicitly out of this component's critical path).

### Layer 1 — Structural data ingestion (EARLY)
- **Weekly candles (real).** Add `candles_1w` to `MarketSnapshot` (market_data.py:61); fetch `get_candles(sym,'1w',52)` in `get_snapshot` (market_data.py:318); add `'1w':52` to `_CANDLE_LIMITS` (:267). Replace key_levels.py:83's sliding `[-8:-1]` daily slice (confirmed boundary drift) with real `candles_1w[-2]` for PWH/PWL; emit a distinct `weekly` family in `confluence_zone_map._collect_levels`. `binance_live_client.py:112` already supports `'1w'` (zero client work). StaticMarketDataClient must generate ~52 weekly bars for parity.
- **Monthly candles — REVISED SCOPE.** Add `'1M':43200` to `_INTERVAL_MINUTES` (binance_live_client.py:109-113, currently absent), `candles_1M` field, fetch 12 bars gated `CRYPTO_MONTHLY_CANDLES_ENABLED` default ON. Emit PMH/PML as a `monthly` family. **Hard limit: monthly is a LEVELS source ONLY.** 12 bars cannot drive `trend_direction_from_candles` (needs ≥50 closes, technical.py:65) — do NOT promise a monthly trend label.
- **30m candles.** Add `candles_30m` + `'30m':80` to `_CANDLE_LIMITS`, gated `CRYPTO_30M_CANDLES_ENABLED` default ON. Native TF for chart-pattern detection. `'30m':30` already in `_INTERVAL_MINUTES` (:110).

### Layer 2 — Derived context (EARLY/MID, observe, record-only, default-ON)
- **Per-TF trend + soft alignment score.** In `_build_decision_context` add `trend_15m`, `trend_1d` (and `trend_1w` once 1w lands) via `trend_direction_from_candles`, alongside existing `trend_1h`/`trend_4h` (engine_profile.py:514-515). Guard each `len>=51`. Emit `trend_alignment_count` and continuous `trend_alignment_score = aligned/total`. **This is a WEIGHT / soft prior, recorded only — NEVER converted to a binary gate.** `trend_1w` (52 bars) barely clears the guard and is noisy; treat it as the weakest input.
- **Pre-compute snapshot scalars once.** Move `rvol_15m`/`atr_pct_15m` out of the per-signal inline at engine_profile.py:517-523 into derived snapshot fields; add `snapshot.regime_verdict` and `snapshot.vol_state_4h` following the existing `snapshot.regime`/`vol_state` precompute pattern (market_data.py:101-105). Efficiency only; lower priority than structural data.

### Layer 3 — New evidence streams (MID, observe)
- **trend↔news conflict label.** In `_build_decision_context` call `build_macro_context(snapshot)` and record `macro_news_conflict = conflicts_with(side)`, `macro_direction`, `us_session_open`, `news_count`. `conflicts_with` (market_macro_context.py:42) has zero production callers and reuses `compute_macro_bias` SSOT (no 4th scorer). `build_macro_context` is already in bot.py:586 for market-wide logging only — this adds the per-entry, side-aware join. Gate `CRYPTO_NEWS_TREND_CONFLICT_OBSERVE_ENABLED` default ON when news feed on. No gate, pure observe.
- **Liquidation G22 family.** In `_collect_levels`, call `estimate_liquidation_zones(snapshot.candles_1d, 50)` (liquidation_map.py:44, confirmed DEAD — 0 callers) and emit common-leverage prices as `family='liq'`. **Soft density only — heuristic-flagged, never a hard SL/entry level** (module docstring self-warns it's a crude entry-avg estimate; confluence_zone_map.py:15 reserves the slot). Down-weight when OI change is falling.
- **Baseline-aware z-scores.** Add `funding_rate_z` and `taker_buy_sell_ratio_z` from each symbol's own recent distribution, copying the proven `get_long_short_ratio_percentile` pattern (binance_live_client.py:415). Current `get_funding_rate` (:282) is a single reading and taker uses `limit=1` (:482) — both baseline-blind, the identical defect the LSR percentile fix already corrected.
- **VWAP + EMA families.** Add `vwap` (compute_vwap, vwap.py:38 — note duplicate def at :240) and `ema` (EMA20/50/200) families in `_collect_levels`. Closes the self-documented confluence_zone_map.py:15 TODO; independent families (respect density-as-diversity invariant).

### Layer 4 — Measurement SSOT + cohort plumbing (MID, the evidence gate)
- **Reconstructor net-R is the ONLY performance SSOT.** Every cohort joins `entry_decisions.jsonl → build_learning_positions()` (position_reconstructor.py:615) via `decision_id` — never gross/close-row (feedback_cohort_stats_use_reconstructor: gross +3.44 → net −0.34). `analyze_scenario_cohort.py` already does this.
- **Zone occupancy + scenario validity.** Record `entry_in_support_zone`/`entry_in_resistance_zone` (nearest Zone.lo≤entry≤hi) and capture the currently-discarded `maybe_enqueue_scenario` return (engine_profile.py:764). NOTE: that path is gated default-OFF, so for observe recording call `build_zone_scenario` directly and stamp `zone_scenario_valid`/`zone_map_status`.

### Layer 5 — Coordinate driver + chart patterns (MID→LATE)
- **Zone-driven coordinates.** New plug-in engines call `build_zone_scenario(snapshot, side, engine)` (zone_scenario.py:37) and use `enter1/enter2/structural_sl/tp` as real coordinates (structural, not fixed-RR). A valid (non-None) scenario is a precondition. Real placement deferred to scenario_queue P5 (unbuilt) under observe→enforce.
- **Chart-pattern plug-in registry.** New `engine/decide/signal/chart_patterns/` (confirmed absent — genuinely MISSING). `ChartPatternEngine.evaluate(snapshot)->Optional[PatternSignal]`. First detectors = inverse-H&S/double-bottom (longs at support) and H&S/double-top (shorts at resistance) — these are **reversal-at-structure**, preserving the mandated reversal behavior, NOT trend-continuation FOMO. Coordinates from `build_zone_scenario`; break direction confirmed by `approach_character` (panic=break, orderly=hold). Triangle/wedge/flag/cup DEFERRED (their slope logic is exactly where a hidden directional gate could appear).

### Boundary & doctrine
All new fetches are unauth public GET klines/funding/OI/taker — mainnet read-only boundary preserved. All new fields default-ON observe per testnet doctrine, gated to byte-identical OFF. LIVE-ACTIVATION (any enforce) waits on forward cohort + /codex-quant; finished logic is not hidden in permanent observe.

**OPEN DECISIONS:**
- Monthly candles: confirm 1M is LEVELS-only (PMH/PML). A monthly trend label is impossible (12 bars < 50-bar EMA requirement) — accept this scope cut, or do we want a longer monthly history just for S/R extremity (e.g. 24 bars)?
- Chart-pattern engines depend on scenario_queue P5 (real placement) which is UNBUILT. Do we build the H&S/double-top detectors now as observe-only (recording would-be coordinates, no orders) and build P5 execution as a separate later phase, or sequence P5 first?
- build_zone_scenario requires BOTH nearest_support AND nearest_resistance to be non-None or it returns None (zone_scenario.py:61,75). For thin-zone symbols/regimes this may yield frequent None — is observe-only logging of the None-rate (zone_map_status) acceptable as the gate, or do we want a fallback coordinate source?
- trend_1w with only 52 bars barely clears the ≥51 EMA50 guard and is high-variance. Keep it as the weakest soft-prior input, or exclude weekly from the alignment score until we have ≥60 weekly bars?
- Maintenance on/off lifecycle for engines (mission): confirm on/off applies to ENGINES ONLY (plug-in maintenance toggle), and that none of these observe DATA fields get an enforce on/off that could act as a directional gate.

## [dashboard-reorg]
## Dashboard reorg — verified blueprint (DESIGN ONLY; built LAST, after the system-logic rebuild)

**Verdict: all 11 points KEEP. Zero FOMO-risk, zero hard-gate-risk, zero lesson violations.** The design is observation-only by construction and every cited file:line was confirmed. This is purely the surfacing layer for the new method — it never recommends a side or weight, so it cannot recreate the −18.5R counter-trend FOMO failure or a directional gate.

### Three rollback-isolated stages (system logic FIRST, dashboard LAST)

**STAGE 1 — Producer (bot-side, no dashboard JSON change, no V3 change).**
In `bot.py _run_scan_once_impl`, at the `_last_snapshots` update (`bot.py:2307-2309`), iterate `CRYPTO_OBSERVATION_SYMBOLS` (net-new env; default BTC + ETH/SOL/XRP/BNB, capped) ∩ scanned symbols and write **derived scalars only (never raw OHLCV)** to `data/state/snapshot_cache.json` via the proven atomic tmp→replace (`crypto_dashboard_state.py:2936-2938` — note it is `tmp.replace(out)`, not `os.replace`). Mandatory corrections baked in:
- **Hold `_last_snapshots_lock` while reading the dict** (verified the update at :2307-2309 acquires it; every candidate missed this — it is a real concurrency bug otherwise).
- Wrap the entire write in `try/except → logger.warning` (a cache-write error must never propagate into the scan loop).
- Guard with `CRYPTO_BTC_OBSERVATION_ENABLED` (default ON per verified-features-default-ON lesson).
- `obs_schema='snapshot_cache.v1'`.

Per symbol, reuse already-computed scan artifacts (zero extra network, near-zero compute):
- Per-TF trend via `trend_direction_from_candles` (`technical.py:65`, returns None below 50 bars). Emit `trend_15m/1h/4h/1d`; **`1w`/`1mo` are reserved-null** (those candle feeds genuinely do not exist — honest, not faked).
- `build_zone_map(snap)` (`confluence_zone_map.py:131`, default `tol_atr_mult=0.5` — do NOT widen without TF-aware justification, 0-A) for `nearest_support/resistance` (`.center/.density`), `dist_to_support_atr`/`dist_to_resistance_atr` (`:54-62`), `atr`, `atr_pct_15m`, and `zone_data_quality` (full|partial|no_zones; require ≥20 1d candles before trusting PDH/PDL since `_collect_levels` uses 1d/1h, `:65-75`).
- `build_zone_scenario(snap, side, engine='observation')` **for BOTH `'long'` AND `'short'`** — `engine` is positional-REQUIRED (`zone_scenario.py:37-44`; a 2-arg call crashes). Serialize via `ZoneScenario.as_dict()` (flat `asdict`, `:157`) but **project only** `enter1/enter2/structural_sl/tp/room_fav_r/room_sufficient/density` (drop the `state/enqueue_ts/scenario_id/ttl_min` noise fields). Null with a distinct reason (`no_zones`|`coordinate_invalid`|`insufficient_room`). Both sides always emitted when room exists — **never collapse to one recommended side** (collapsing IS the forbidden gate).
- `compute_relative_strength` (`relative_strength.py:103`) — call it **ONCE over the full scanned-snapshot set** (it takes a `Sequence` cross-universe, not a single snap) then index `vs_btc_pct` per symbol.
- Soft labels (LABELS ONLY): `classify_regime_cell` (`regime_cell.py:75`) → funding_class + raw funding_rate; `rvol_15m`, `oi_change_pct`; `get_macro_regime().name` **once/scan** (RLock+TTL cache, IMP-362); daily_bias verdict; `regime_verdict`/`elig_verdict` when their observe flags are on.

**STAGE 2 — Dashboard backend (no V3 change; schema_version STAYS `crypto_dashboard.v2`, `:47`).**
1. **Dual-write `engine_inventory`** top-level in `build_crypto_dashboard_state` return (`:2902`) as `{'algorithms': status['entry_algorithms'], 'meta': status['entry_algorithm_meta']}` — **same list-object reference, zero recompute** (verified `status['entry_algorithms']`/`['entry_algorithm_meta']` at `:1364-1365` inside `load_crypto_data`, assigned to `status` at `:2891`). **KEEP `status.entry_algorithms`** (dual-write, never rename — project_llm_saturation proved key removal silently breaks consumers). In `_crypto_entry_algorithm_stats` add `bleeder = (avg_r is not None and avg_r <= -0.3 and avg_r_n >= 10)` and `avg_r_label` (`'N/A'` when `avg_r_n==0`) — `avg_r`/`avg_r_n` are net-R SSOT (`:849`,`:852`), so the bleeder badge surfaces FearGreedExtreme (−6.64R) / LSR (−5.28R) on sight and the maintenance lifecycle (existing `status_label` 반영/기록만/off, `:860-877`) becomes operator-visible. `avg_r_label` blocks the gross-vs-net inversion (+3.44→−0.34) from reaching the renderer.
2. **New pure consumer `build_btc_observation(paths)`** reading `snapshot_cache.json` ONLY (no network) — mirror `_load_open_position_state` (`:446-459`, the no-network `try/except→{}` model, NOT the network-fetching `_fetch_btc_daily_closes` at `:1088-1112`). Returns `{disabled:True,symbols:[]}` when off, `{stale:True,error:'cache_missing',symbols:[]}` when missing/`mtime` stale (`CRYPTO_DASH_LOOP_STALE_MIN`, `:2522` default 12), else per-record `try/except` parse. Wire as one additive `btc_observation` key in the return dict. Emits per-TF `trend_map`, `alignment_score`/`alignment_direction` (raw display count, **read by no sizing/gating consumer**), nearest S/R + `proximity_label`, BOTH-side zone coords, soft-label `signal_context`, and a `[관찰]`-prefixed `synthesis_line` (`'구조 부재'` fallback; **`비중 W%` DROPPED** — weight is forbidden in the panel, it lives in the engine).
3. **THE HARD GUARD (load-bearing):** `_FORBIDDEN_KEYS = frozenset({'allowed_direction','should_enter','recommended_weight','regime_long_only','action','confidence','weight','size_pct','position_size','leverage_recommendation'})` asserted absent in every nested record, with a unit test. This is the mechanical wall — it fails the build, not a reviewer's attention — and it is what makes the soft-label/alignment_score points safe (they cannot mutate into the forbidden gate).
4. Tests (no-network fixture `project_root='/nonexistent_xyz', fetch_balance=False`, verified `test_crypto_dashboard_state.py:400-401`): (a) cache-missing→stale; (b) `engine_inventory['algorithms'] is status['entry_algorithms']` (dual-write equality = provably safe V3 cutover); (c) `_FORBIDDEN_KEYS` absent in all nested dicts; (d) producer is pure side-effect (scan return unchanged).

**STAGE 3 — V3 render (LAST, pure render, no Python).** V3 reads the two already-dual-written keys: moves the engine-inventory render block from the status panel INTO 자세한 진단 (sortable table with status/avg_r_label/win-loss/env-flag/bleeder+no-data row styling), and renders BTC 관찰 + 메이저 알트 관찰 in the vacated slot (BTC trend grid + alt rows with vs_btc_pct/proximity/1h trend, `synthesis_line` in muted italic with a `[관찰]` badge — visually distinct from trade signals; grey 'scan 대기' when stale, hidden when disabled). Zero V3 schema edit because schema_version is unchanged and V3 ignores unknown keys.

### Correctly DROPPED (FOMO / hard-gate / out-of-scope)
Any field recommending a side or weight; `비중 W%` in the synthesis line; liquidation-cluster→zone integration (dead code, no live OI — defer); BTC-first 'strongest-alt' ordering as anything but display; rs_leaders regex replacement and EngineLifecycleStore (separate larger workstreams).

### Discipline
Evidence gates LIVE ACTIVATION, but the no-direction correctness is built and tested NOW (not hidden in permanent observe). Performance fields = reconstructor net-R only (`avg_r`/`avg_r_n`), never gross.

**OPEN DECISIONS:**
- CRYPTO_OBSERVATION_SYMBOLS default + cap: design proposes BTC + ETH/SOL/XRP/BNB. Confirm the major-alt set and the cap N (more symbols = more zone_scenario×2 calls per scan, though all reuse already-computed scan artifacts so cost is low).
- CRYPTO_BTC_OBSERVATION_ENABLED default: design sets ON per the verified-features-default-ON lesson (observe/record-only is safe). Confirm ON at launch vs. OFF until Stage 3 V3 render exists (the cache file is written but unread until V3 — harmless either way).
- Stage 3 timing / ownership: V3 render is a STOCKBOT_V3-side change (separate repo, project_dashboard_arch.md). Confirm whether 대표님 wants the V3 render landed in the same effort or deferred until the new entry method itself is live (the mission says dashboard LAST = after the system rebuild, which implies deferring Stage 3).
- proximity thresholds CRYPTO_PROX_AT_ATR=0.3 / CRYPTO_PROX_NEAR_ATR=1.0 are display-only labels but still introduce two numbers — confirm these are acceptable as display bucketing (no trading effect) or should be derived rather than fixed (0-A).
