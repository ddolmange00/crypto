# ROLE_OUTPUT_CONTRACT — V3 BM1 `momentum_burst_scalp` read-only audit

**Scope/method.** Read-only inspection only; no bot, network, orders, environment files, or tests were run. Inspected scopes: `01_flow_V3/**`, `00_auto_trade/src/auto_trade/**`, `tests/auto_trade/**`, `trade/**`, `bot_app/**`, and legacy tests. All missing claims are limited to those scopes and follow `rg` searches for `BM1_momentum_burst`, `MomentumBurst`, `momentum burst`, `macd`, and `stoch`.

## Executive finding

Legacy `MomentumBurstSignalEngine` is an execution-shaped composite: it consumes 15m/1h bars, calls broad confluence and a runtime threshold resolver, calculates entry/SL/TP/fee floor, and emits `TradeSignal` (`trade/strategy/engines/momentum_burst_signal.py:45-215`). BM1 is wired through the legacy roster, scan engine pool, entry facade, and backtest pool (`trade/strategy/families/BM_momentum/roster.py:18-24`; `bot_app/scan.py:223-282,706-711`; `trade/infra/backtest/simulator.py:101,830`), while V3 currently has only its `REWRITE_REQUIRED` manifest record (`00_auto_trade/src/auto_trade/strategy/migration_manifest.py:237,294-320`).

The V3 `SymbolSnapshot`, requirements, registry, and materializer can be reused as contracts, but no BM1 detector, BM1 default StrategySpec, BM1 Blueprint, or BM1 V3 test was found in the inspected V3 source/test scopes. Therefore BM1 must be a semantic rewrite to a causal M15/H1 detector plus an exact S6 Blueprint—not an adapter around the legacy output.

## 1. Verified producer → consumer path

| Segment | File:line evidence | State |
|---|---|---|
| Legacy data producer | Scanner requests 100 15m and 100 1h candles, then assigns them to `MarketSnapshot` (`trade/observe/scanner/market_data.py:198-205,250-256,404-417`). | Wired legacy |
| Legacy closure boundary | `_closed_candles` fetches `limit+1` and drops the last bar only when `CRYPTO_DROP_FORMING_BAR` is enabled; the switch can return raw bars (`market_data.py:162-181,237-248`). | Existing hazard |
| Legacy BM1 ownership | Family roster maps `BM1_momentum_burst_scalp` to `MomentumBurst`, `trend_phase_alignment`, and `scalp` (`trade/strategy/families/BM_momentum/roster.py:18-24`). Registry maps class/logical name and lists it as runtime engine (`trade/strategy/registry.py:48-56,161-184`). | Wired legacy |
| Legacy scan/entry consumers | Scan imports and constructs the engine in the normal pool (`bot_app/scan.py:223-282`), then passes candidates into the entry facade (`:706-711`). `TradeSignal` itself carries entry/stop/TP coordinate fields (`trade/strategy/engines/trend_pullback.py:41-82`). | Wired legacy |
| Legacy scenario consumer | BM1 maps to impulse preferred with level-retest alternative (`trade/strategy/scenario/strategy_builder_map.py:55-62`); legacy impulse tests route it to `_build_impulse` (`tests/test_impulse_scenario.py:52-109`). | Wired legacy / delete at cutover |
| V3 observation substrate | `Timeframe.M15/H1`, closed-watermark/order validation, and immutable `SymbolSnapshot` exist (`00_auto_trade/src/auto_trade/observe/models.py:26-36,73-106,147-179`). | Reuse as-is |
| V3 strategy/scenario substrate | Typed StrategySpec requirements are available (`strategy/spec.py:51-162`), requirement failures reject stale/gapped/wrong-duration/misaligned candles (`strategy/requirements.py:34-116`), and exact strategy→Blueprint materialization is fail-closed (`strategy/registry.py:12-65`; `scenario/materializer.py:43-88`). | Reuse as-is |
| V3 BM1 inclusion | Search finds only manifest BM1 (`strategy/migration_manifest.py:237`); BM1 is not in the inspected default detector, strategy, or scenario Blueprint registries. The manifest sets only FVG/Trendline/NakedPOC/Scalp3m rewritten; BM1 remains `REWRITE_REQUIRED` (`migration_manifest.py:308-320`). | Missing / not wired |

## 2. Exact legacy detector math and semantics

### Inputs and predicates

- Guard: **100 M15** bars and **60 H1** bars, even though individual formulas could use less (`momentum_burst_signal.py:29-30,48-52`).
- H1 trend: `EMA20 > EMA50` long, `<` short (`:58-63`); EMA uses SMA seed then recurrence `k=2/(period+1)` (`trade/observe/analysis/technical.py:35-55`).
- M15 MACD: `EMA12−EMA26`, signal `EMA9(MACD)`, histogram `MACD−signal` (`trade/observe/analysis/indicators.py:118-157`). Long requires strict `previous_hist < 0 < current_hist`; short mirrors (`momentum_burst_signal.py:70-76`).
- M15 stochastic: raw `%K = 100 × (close−LL14)/(HH14−LL14)` with zero-range carry/50 fallback, `%D` as 3-period SMA, then slow 3-period smoothing (`indicators.py:194-237`). Long requires strict prior `%K<%D` and current `%K>%D`; short mirrors. Both use **inclusive** neutral `20 <= current_K <= 80` (`momentum_burst_signal.py:78-86`).
- Volume: `last.volume >= mean(positive volumes in last 20, including last) × resolved_vol_mult` (`:113-119`). This is not a prior-20 RVOL baseline; including the trigger changes the effective threshold.
- ADX/DMI: period 14 with Wilder smoothing; `ADX >= resolved_adx_min` and `+DI > −DI` long / reverse short (`momentum_burst_signal.py:121-124,136,179`; exact DMI/ADX formula `indicators.py:332-411`).
- Long/short final predicates are independent mirrors (`momentum_burst_signal.py:130-213`). The engine itself has no future indexing, but every current indicator includes the last input bar, so it is causal only if that bar is already closed.

### Policy, coordinate, and configuration coupling

- `analyze_snapshot` runs first and blocks only when **both** side blocks are true, then its per-side flags, verdict, score, and reasons affect emission (`momentum_burst_signal.py:54-56,137,159-164,180,201-206`). Its hard blocks originate from broad volatility/event/market posture policy, not from an explicit BM1 fact (`trade/observe/analysis/confluence.py:375-398`).
- The engine calls `threshold_resolver.resolve(symbol, "scalp", snapshot.regime, vol_state=...)` to obtain volume, ADX, and TP/SL multipliers, then silently falls back on resolver errors (`momentum_burst_signal.py:88-111`). Resolver has YAML, cache, environment override, and volatility-state behavior (`trade/entry/threshold_resolver.py:1-26,51-90,182-200,211-216`). None belongs in a V3 detector.
- Entry equals last M15 close; stop is **always** `entry ± 1.5×ATR14`; targets are risk × `(resolver_tp_mult / resolver_sl_mult)` but are clamped by a 0.3% fee floor (`momentum_burst_signal.py:105-111,126-171,173-213`). The code itself notes the denominator does not equal the actual `1.5×ATR` stop, so resolver tuning drifts realized RR (`:105-109`).
- Post-detector legacy policy also classifies BM1 trend-following (`trade/risk/regime_engine_gate.py:33-41,80-88`; `trade/execute/regime_side_gate.py:28-44`) and freezes it during `vol_of_vol_high` (`trade/strategy/vol_of_vol_gate.py:22-46,61-73`). These must become explicit facts/consumer policy, not hidden detector calls.

## 3. Duplicate and test audit

`MomentumBurst` is not listed in V3 manifest’s duplicate set (`00_auto_trade/src/auto_trade/strategy/migration_manifest.py:278-305`). It overlaps at category level with `VolatilityContraction`, `Scalp1m`, `Day5m`, and other scan-pool impulse engines (`bot_app/scan.py:254-275`), but their documented predicates differ (for example, VolatilityContraction requires BB squeeze breakout, `trade/strategy/engines/volatility_contraction.py:1-17`; Scalp1m uses EMA9/21 + stochastic, `multi_tf/scalp_1m_signal.py:1-20`). Keep a distinct BM1 detector/Blueprint and let V3's later same-thesis/anchor/correlation arbitration collapse concurrent evidence; do not assert literal duplication or merge the algorithms.

Existing BM1 tests are insufficient for migration: instantiation and insufficient bars only (`tests/test_momentum_burst.py:13-42`), plus a test that mocks MACD/Stoch/ADX/confluence to check only resolver TP ratio and fee floor (`:45-122`). The named unsupported-symbol test proves only empty candles—BM1 has no symbol guard. No inspected legacy test proves real long/short formula emission, strict equality boundaries, unilateral `block_long`/`block_short`, forming-bar rejection, candle ordering/gap/alignment, resolver exception/default behavior, actual realized-RR mismatch, or V3 detector/Blueprint behavior.

## 4. Required pure V3 BM1 detector (proposal)

**ID/ownership:** `strategy_id="BM1_momentum_burst_scalp"`, detector `bm1_m15_momentum_burst`, Blueprint `BM1_MOMENTUM_BURST_SCALP_V1`, `style="scalp"`, S6 impulse. This is a proposed contract, not currently implemented.

**Initial typed requirements (preserve legacy availability gates before any evidence-backed reduction):**

```text
supported_sides = {LONG, SHORT}
required_evidence = {TREND_MOMENTUM, VOLUME_FLOW}
candle_requirements = (
  CandleRequirement(M15, 100, 900.0, REJECT, "bm1_m15_history"),
  CandleRequirement(H1, 60, 3600.0, REJECT, "bm1_h1_history"),
)
parameters = {
  bm1_m15_history: 100, bm1_h1_history: 60,
  h1_ema_fast: 20, h1_ema_slow: 50,
  macd_fast: 12, macd_slow: 26, macd_signal: 9,
  stoch_period: 14, stoch_smooth_k: 3, stoch_smooth_d: 3,
  stoch_low: 20, stoch_high: 80, adx_period: 14,
  volume_baseline_bars: 20, volume_multiplier: <typed startup value>,
  adx_minimum: <typed startup value>, detector_ttl_seconds: <typed value>,
}
```

The detector must reject nonfinite/invalid parameter order, `ema_fast >= ema_slow`, insufficient parameter-bound history, nonpositive volumes, and invalid `0 <= stoch_low < stoch_high <= 100` with `DetectorConfigurationError`; it must not silently substitute defaults. `StrategySpec` and requirement evaluator already support these typed numeric, freshness, gap, duration, and alignment checks (`strategy/spec.py:51-162`; `strategy/requirements.py:80-116`).

**Facts to emit after requirements pass:** frame/watermark/config fingerprint; H1 EMA fast/slow/direction; M15 prior/current MACD histogram; prior/current stochastic K/D; current K neutral decision; ADX/+DI/−DI; explicit trigger volume and **baseline definition**; trigger OHLC/close time; side; and a causal `impulse_origin`/expansion-base anchor with source bars. Do not emit entry price, stop, targets, quantity, leverage, broker/fee outcome, confluence score, or an environment-derived policy result. Detector protocol accepts only immutable snapshot/book/spec/evaluation time (`strategy/detector.py:19-41`).

**Required semantic decision before activation:** legacy uses a trigger-inclusive positive-only volume mean, whereas V3 S6 calls for an RVOL band and an impulse base (`01_flow_V3/04_scenario/Goal.md:707-708`). Preserve the legacy calculation as a replay fact, but do not silently label it “prior RVOL.” If V3 chooses prior-20 closed-volume RVOL or the S6 [2,5] band, record it as an explicit semantic rewrite with fixtures; it is not executable legacy parity.

**Regime/overlay:** The legacy `trend_phase_alignment`, resolver regime strings, vol-state scaling, confluence blocks, regime gate, and vol-of-vol gate do not map directly to V3 `MarketRegime`/overlay values. Proposed initial restriction is `allowed_regimes={TREND}` and defer under any V3 overlay, but this is a policy choice requiring a typed 01 producer and a specific test—not an inferred legacy equivalence. Current materialization already defers unhealthy data, degraded levels, and any overlay (`scenario/materializer.py:49-60`).

## 5. Exact one-to-one S6 Blueprint geometry (proposal)

`BM1_MOMENTUM_BURST_SCALP_V1` must be owned only by BM1; V3 registry forbids sharing a Blueprint or detector owner (`strategy/registry.py:27-44`). Its anchor contract should require a new frozen strategy-owned `IMPULSE_ORIGIN`/expansion-base micro-anchor (current `AnchorKind` has no such kind; `strategy/models.py:59-72,150-191`) plus a side-appropriate continuation/invalidation anchor from the same frame's LevelBook.

- **Long:** first leg is the bounded shallow M15 pullback/reclaim band following the confirmed impulse—not an unconditional market chase. Invalidation is a closed loss beneath the expansion origin and selected lower structural continuation level plus its bounded noise buffer. Allow leg2 only if a separately specified shallow continuation pocket remains above invalidation; otherwise use explicit single-leg allocation. TP1 is the next structural resistance/measured continuation target beyond worst fill; remainder is runner plus structural trail.
- **Short:** exact independently checked mirror: shallow rebound/reclaim after downward impulse, invalidation above origin/resistance plus buffer, optional shallower upper pocket, target below worst fill with runner/trail.
- **No legacy ATR/RR/fee arithmetic:** V3 requires strategy-specific invalidation and structural targets, rejects generic ATR stops and price-multiple TP (`01_flow_V3/04_scenario/Goal.md:338-368`); S6 specifically prefers almost-all leg1 and leg2 small/zero (`:401-419`) and requires expansion-base/shallow-pullback/rejection-wick/RVOL semantics (`:707-708`). If required anchor, target, geometry ordering, cost room, or overlay condition is absent, return typed DEFER/REJECT rather than legacy MR/retest fallback. The materializer provides exact lookup/frame/health/anchor enforcement (`scenario/materializer.py:43-88`).

This is intentionally a semantic rewrite: legacy uses last-close entry and `±1.5 ATR` coordinates, and does not create an impulse-origin or structural target anchor (`momentum_burst_signal.py:126-148,182-190`).

## 6. First TDD slices and S0–S3 disposition

1. **Closed causal inputs (S0 accepted blocker):** future/forming M15 or H1, non-monotonic timestamps, wrong duration/alignment, and gaps all abstain; only a new closed watermark can create a new detection. Legacy producer can be switched to raw forming bars (`market_data.py:162-181,237-248`).
2. **Formula goldens:** independently compute H1 EMA trend, MACD strict zero crossing, stochastic strict K/D crossing, inclusive K=20/80 behavior, ADX/DMI mirror, and the legacy trigger-inclusive volume calculation. Then add explicit tests for any chosen prior-volume/RVOL rewrite.
3. **Configuration:** invalid periods/order/ranges/nonfinite inputs cause `DetectorConfigurationError`; no resolver/environment/default fallback test may mask invalid config.
4. **Quality/overlay:** stale H1 while M15 is fresh, stale M15 while H1 is fresh, wrong regime, every overlay, and long/short simultaneous conflict all return explicit abstain/defer.
5. **S6 geometry:** long/short independent base–reclaim–invalidation–target ordering; no target beyond worst fill, target inside cost room, missing impulse origin, missing structure, overextended/rejection-wick, and expired signal all fail closed. Assert one Blueprint owner and no family/MR fallback.
6. **Correlation:** BM1 with BM2/BM7 on the same frame/side is retained as distinct evidence but same-thesis/anchor arbitration produces one decision; opposite side conflict is atomic.

| Severity | Disposition | Evidence |
|---|---|---|
| S0 | **Accepted migration blocker** | Legacy indicators include `candles[-1]` and closure is an optional producer switch (`momentum_burst_signal.py:65-86,113-128`; `market_data.py:162-181`). No V3 BM1 producer→detector path exists in inspected scope. |
| S1 | **Accepted** | Detector-owned entry/ATR stop/TP/fee floor violate V3 detector/Scenario ownership (`momentum_burst_signal.py:126-213`; `01_flow_V3/03_strategy/plan.md:11-19,67-80`). |
| S1 | **Accepted** | Actual `1.5 ATR` stop versus resolver-SL denominator makes realized RR configuration-dependent and non-obvious (`momentum_burst_signal.py:105-111`). |
| S1 | **Accepted** | Legacy scenario permits alternate builders and legacy tests show momentum short MR fallback (`strategy_builder_map.py:55-62`; `tests/test_zone_scenario.py:779-824`); V3 exact Blueprint forbids it. |
| S2 | **Accepted** | Broad `analyze_snapshot`, resolver, regime, vol-state, and post-engine gates are hidden policy dependencies, not typed detector facts (`momentum_burst_signal.py:54-56,88-111`; `vol_of_vol_gate.py:61-73`). |
| S2 | **Accepted** | Engine profile says volume is unused despite engine volume gating, so it is stale/partial consumer metadata (`engine_profile.py:175-190`; `momentum_burst_signal.py:113-119`). |
| S2 | **Rejected** | Literal duplicate-engine claim: manifest does not classify MomentumBurst duplicate (`migration_manifest.py:278-305`); overlap with other impulse engines is category-level only. |
| S3 | **Accepted** | Existing tests mock core indicators or test only TP arithmetic and do not prove causal/M15-H1/V3 behavior (`tests/test_momentum_burst.py:13-122`). |

## Cutover disposition

- **REUSE:** V3 `SymbolSnapshot`/requirements/registry/materializer contracts and the mathematically verified EMA/MACD/stochastic/ADX primitives, after replay parity tests.
- **EXTRACT:** Only causal H1 trend + M15 strict-cross/volume/ADX evidence into a pure BM1 detector.
- **REWRITE:** configuration injection/validation, freshness/quality/regime policy, `impulse_origin` geometry, S6 Blueprint, cost/edge admission, and conflict arbitration.
- **DELETE-AT-CUTOVER:** `MomentumBurstSignalEngine`, legacy roster/registry/scan/backtest/entry-facade/scenario routing and hidden resolver/confluence coordinate path, only after the V3 detector+Blueprint+replay tests are wired and legacy consumers are zero. No environment-controlled dual runtime.
