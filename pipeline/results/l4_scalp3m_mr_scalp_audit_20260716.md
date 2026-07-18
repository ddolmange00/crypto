# ROLE_OUTPUT_CONTRACT — V3 L4 `scalp3m_mr_scalp` read-only audit

**Scope and method.** Read-only source inspection only; no bot, network, orders, environment files, or tests were run.  The inspected scopes were `01_flow_V3/**`, `00_auto_trade/src/auto_trade/**`, `tests/auto_trade/**`, `trade/**`, `bot_app/**`, and legacy tests.  Absence claims below are limited to those scopes and were preceded by `rg -n '(Scalp3m|scalp_3m|L4_scalp3m|bb.*rsi|rsi.*bb|mean.?reversion)'` plus filename searches.

## Executive finding

`Scalp3mSignalEngine` is a legacy execution-shaped signal engine, not a reusable V3 detector: it accepts native 3m **or silently substitutes 15m**, reads hidden environment switches, consults broad confluence, computes ATR/R stop/targets, and returns `TradeSignal` (`trade/strategy/engines/multi_tf/scalp_3m_signal.py:59-196`).  V3 has the reusable closed-candle/watermark and fail-closed strategy/blueprint contracts, but L4 is presently only `REWRITE_REQUIRED` in its manifest and is not in the default V3 detector, strategy, or blueprint registries (`00_auto_trade/src/auto_trade/strategy/migration_manifest.py:225-232`, `strategy/families/__init__.py:7-36`, `strategy/defaults.py:11-172`, `scenario/defaults.py:16-26`).

An untracked V3 test draft references a detector module, `AnchorKind` variants, and a blueprint that do not exist in the inspected source tree; therefore it is not evidence of an implemented or wired L4 path (`tests/auto_trade/strategy/test_scalp3m_mean_reversion.py:13,21-46,97-158`; current `AnchorKind` ends with `NAKED_POC` at `strategy/models.py:59-72`; `rg --files` found no L4 detector or Blueprint file).

## 1. Verified producer → consumer paths

| Path | Verified facts | State |
|---|---|---|
| Legacy REST snapshot | `LiveMarketDataClient` conditionally fetches 120 closed 3m bars only when `CRYPTO_LOW_TF_CANDLES_ENABLED` is true, otherwise returns an empty 3m list; it attaches that list to `MarketSnapshot` (`trade/observe/scanner/market_data.py:237-271,404-414`). | Exists / legacy-only |
| Legacy closure boundary | The producer fetches `limit+1` and drops the last candle only while `CRYPTO_DROP_FORMING_BAR` is enabled; that switch can return raw forming data (`market_data.py:162-181,237-248`). The engine itself does not check closed time, ordering, or gaps (`scalp_3m_signal.py:81-125`). | Existing hazard |
| Legacy engine route | L4 roster owns `Scalp3m` (`trade/strategy/families/L_level/roster.py:42-48`); legacy registry maps/loads `Scalp3mSignalEngine` (`trade/strategy/registry.py:63-65,161-184`); `bot_app/scan.py` constructs it (search hit `bot_app/scan.py:240,272`). | Wired legacy |
| Legacy WS route | A **1m** closed-kline consumer replaces only `candles_1m`, retains cached 3m bars, then evaluates `scalp3m` on every 1m event (`bot_app/loops.py:322-383`). This can repeatedly evaluate an unchanged 3m series; no inspected test proves 3m watermark freshness/idempotency. | Wired legacy / stale-repeat hazard |
| Legacy duplicate exposure | `RangeBundle` imports and evaluates the same `Scalp3mSignalEngine` as one of eight contributors (`trade/strategy/engines/range_bundle_signal.py:84,180-205`), in addition to standalone scanning. This is duplicate computation/opinion exposure, **not** a second Scalp3m implementation. | Existing legacy overlap |
| V3 candle contract | `Timeframe.M3` exists; `SymbolSnapshot` validates every candle is closed no later than its coherent watermark and strictly ordered (`00_auto_trade/src/auto_trade/observe/models.py:26-36,73-106,147-179`). `build_symbol_snapshot` filters candles to `close_time <= watermark` and makes the input frame identity deterministic (`observe/builder.py:15-98`). | Reuse as-is |
| V3 data transport | Public request validation permits `kline_3m`, but it only constructs request descriptors and does not fetch/normalize/build a `SymbolSnapshot` (`00_auto_trade/src/auto_trade/infra/market_data.py:40-44,68-95`). | Exists, not wired to L4 |
| V3 L4 inclusion | The manifest declares L4/Scalp3m and sets all unrewritten engines to `REWRITE_REQUIRED` (`strategy/migration_manifest.py:231,303-315`). No L4 detector is imported by default (`strategy/families/__init__.py:7-36`), no L4 spec is in the default roster (`strategy/defaults.py:11-172`), and no L4 Blueprint is in the default registry (`scenario/defaults.py:16-26`). | Missing / not wired |

## 2. Exact legacy calculation and semantic conflicts

### Predicate and formulas

- **BB:** last 20 closes, arithmetic mean, population standard deviation (`sum((x-mean)^2)/n`), upper/lower = mean ± `2.0 × std` (`trade/observe/analysis/indicators.py:31-52`).
- **RSI:** 14-period Wilder RSI; first 14 gains/losses use SMA and subsequent observations use Wilder smoothing (`trade/observe/analysis/technical.py:89-118`).
- **ATR:** true range `max(high-low, |high-prev_close|, |low-prev_close|)`, 14-period SMA seed then Wilder smoothing (`technical.py:151-178`).
- **Long:** last low `<= lower_BB`, last close `> lower_BB`, RSI `< rsi_low`; **short mirror:** high `>= upper_BB`, close `< upper_BB`, RSI `> rsi_high` (`scalp_3m_signal.py:101-125`). Equality is intentionally asymmetric: wick touch may equal the band, reclaim and RSI must be strict.
- The legacy minimum is 44 bars (`20 + 14 + 10`) because it also demands ATR (`scalp_3m_signal.py:44-53,127-129`). A pure BB/RSI detector needs at least `max(bb_period, rsi_period+1)` closed bars—20 under the inherited 20/14 settings—but any V3 requirement must bind that minimum to typed parameters.

### Coordinate, order, and environment coupling

- The engine uses the trigger candle **close** as entry then produces `entry_price`, ATR×1.5 stop, `RR×risk` TP1 and `2.5R` TP2 before applying a volatility SL/TP multiplier and constructing `TradeSignal` (`scalp_3m_signal.py:110-157,166-196`). It imports no broker itself, but this output is execution-shaped and must not cross the V3 detector boundary.
- Its header says TP1 is a BB middle target, but executable code never uses `bb.middle` in target math; it only interpolates it into the reason string (`scalp_3m_signal.py:9-10,136-146,159-163`). This is an unresolved legacy semantic conflict, not authority for a one-to-one V3 target.
- `analyze_snapshot` can hard-block the side (`scalp_3m_signal.py:97-99,119-122`); this broad legacy policy is not an explicit V3 fact requirement. V3 must not silently recreate it as a detector-local policy.
- Hidden switches: `CRYPTO_SCALP_3M_ENABLED`, RSI low/high, RR target (`scalp_3m_signal.py:16-20,59-91`); module-import symbol restriction `CRYPTO_MTF_ALLOWED_SYMBOLS`, plus helpers that silently default malformed values (`trade/strategy/engines/multi_tf/_common.py:15-23,37-52`); producer switches above. These are incompatible with V3's typed config/no detector environment reads rule (`01_flow_V3/03_strategy/plan.md:11-19,59-80`).

## 3. Existence classification and disposition

| Asset | Classification | Evidence and required disposition |
|---|---|---|
| BB population-std and Wilder RSI formulas | **EXTRACT** | Preserve formula semantics behind a pure closed-series fact/detector; formula source is `indicators.py:31-52`, `technical.py:89-118`. Do not extract ATR solely to recreate legacy SL/TP. |
| Strict BB wick-reclaim + RSI predicate | **EXTRACT** | Preserve long/short strict inequalities (`scalp_3m_signal.py:115-125`) as a strategy-owned detector predicate after V3 requirements pass. |
| Legacy `Scalp3mSignalEngine.evaluate` | **DELETE-AT-CUTOVER** | It is coordinate/env/confluence/`TradeSignal` coupled (`scalp_3m_signal.py:87-196`); keep only as reference until V3 consumer wiring is proven and legacy references are zero, per V3 deletion rule (`01_flow_V3/03_strategy/plan.md:136-152`). |
| Legacy 3m producer's closed slicing | **EXTRACT as reference, not reuse** | It correctly illustrates fetching an extra bar then removing the forming one (`market_data.py:237-248`), but its toggleable behavior and legacy snapshot make it unsuitable as V3 SSOT. |
| V3 `CandleBar`/`SymbolSnapshot`/builder | **REUSE-AS-IS** | It already enforces timezone, OHLC validity, watermark closure/order, and deterministic frame identity (`observe/models.py:73-106,147-179`; `observe/builder.py:15-98`). |
| V3 M3 collector → normalized snapshot | **REWRITE / MISSING** | M3 enum and public stream allowlist exist (`observe/models.py:26-36`; `infra/market_data.py:40-44`), but no inspected producer translates a 3m feed into `CandleBar`/`build_symbol_snapshot`. |
| V3 L4 spec, detector, detector registry, Blueprint | **REWRITE / MISSING** | Manifest-only L4 (`migration_manifest.py:231`); defaults do not include it (`strategy/families/__init__.py:7-36`; `strategy/defaults.py:11-172`; `scenario/defaults.py:16-26`). |
| Untracked L4 test draft | **DELETE/REPLACE before acceptance** | It imports a missing module and asserts absent enum values (`tests/auto_trade/strategy/test_scalp3m_mean_reversion.py:13,97-105`; `strategy/models.py:59-72`), so it cannot establish behavior. |
| RangeBundle's Scalp3m reuse | **REWRITE at arbiter/correlation layer; not duplicate code deletion** | It invokes the same engine (`range_bundle_signal.py:84,180-205`). V3 should retain strategy-owned IDs but collapse same-fact/same-anchor decisions in the arbiter, as required by the scenario plan (`01_flow_V3/04_scenario/plan.md:98-105`). |

## 4. Required V3 L4 contract (proposal, not claimed implementation)

### Pure detector inputs and facts

**Strategy ID:** `L4_scalp3m_mr_scalp`; **detector ID:** `scalp3m_closed_band_rejection`; **Blueprint ID:** `L4_SCALP3M_MR_SCALP_V1`; **style:** `scalp`; **situation:** S7 mean-reversion/fade (`01_flow_V3/04_scenario/Goal.md:257-266`).

`StrategySpec` must declare, at minimum:

```text
supported_sides = {LONG, SHORT}
required_evidence = {STRUCTURE}
candle_requirements = (
  CandleRequirement(M3, minimum_bars=20,
                    max_close_age_seconds=<typed 3m freshness budget>,
                    gap_policy=REJECT,
                    lookback_parameter="scalp3m_lookback_bars"),
)
parameters = {
  scalp3m_lookback_bars: 20,
  scalp3m_bb_period: 20, scalp3m_bb_std: 2,
  scalp3m_rsi_period: 14, scalp3m_rsi_low: 35, scalp3m_rsi_high: 65,
  detector expiry/freshness/reliability values as typed startup configuration,
}
```

The detector must validate `lookback_bars >= max(bb_period, rsi_period+1)`, `bb_period >= 2`, finite `bb_std > 0`, `0 < rsi_low < rsi_high < 100`, finite positive expiry/freshness, and reject invalid config with `DetectorConfigurationError`. `StrategySpec` already validates typed numeric parameters and parameter-bound candle requirements (`strategy/spec.py:51-80,90-162`); requirement evaluation already rejects insufficient, stale, and gapped M3 sequences before detector execution (`strategy/requirements.py:21-93`).

**Required emitted facts (all bound to `snapshot.frame_id`, `coherent_watermark`, and trigger close):** M3 timeframe; `band_window_excludes_trigger=true`; BB period/std and lower/middle/upper computed on only the preceding closed bars; RSI period/value; trigger OHLC/close_time; side; `touch`, `reclaim`, strict threshold result; and a deterministic configuration fingerprint.  The fact set must never include entry price, stop, target, quantity, leverage, order type, ATR-RR geometry, broker result, or a mutable tradeability verdict. `DetectionContext` permits only immutable snapshot/book/spec/evaluation time (`strategy/detector.py:19-41`), and V3 specifically prohibits detector price/order fields (`01_flow_V3/03_strategy/plan.md:43-49,67-80`).

**Regime/quality decision:** legacy calm/normal `vol_state` cannot be substituted with a V3 `MarketRegime` without a mapping proof; V3 currently has only `TREND/RANGE/TRANSITION/UNKNOWN` plus overlays (`observe/models.py:39-63`). If L4 must preserve that legacy volatility policy, a typed, sourced, fresh volatility-state fact must first be produced by 01; otherwise the detector should make no unproven calm/normal claim. Its activation is blocked until that policy is explicitly decided. It must also abstain under non-empty V3 overlays at materialization time (`scenario/materializer.py:49-60`) rather than importing `analyze_snapshot`.

### One-to-one Blueprint geometry

The Blueprint must be L4-owned and exact—registry bijection forbids a shared/fallback owner (`strategy/registry.py:27-44`; `scenario/materializer.py:62-75`; `01_flow_V3/03_strategy/plan.md:129-134`). It should require a strategy-owned `BAND` micro-anchor representing the **pre-trigger** Bollinger envelope (`AnchorKind.BAND` and ordered `AnchorBand` already exist at `strategy/models.py:59-86,150-191`) plus typed rejection/body and prior-extreme geometry. The current anchor union has no typed Bollinger/rejection payload, so either introduce a frozen geometry variant or preserve these values in a rigorously validated typed extension—an opaque ad-hoc facts-only interpretation is insufficient for replayable scenario geometry.

Proposed non-generic L4 geometry:

1. **Long:** closed M3 lower-band rejection creates a first-entry band from the confirmed rejection body; a second leg is allowed only as the explicit deeper lower-band/rejection pocket and only if it remains above the structural invalidation. Invalidation is a closed loss beyond the rejection extreme and the selected lower structural level plus a strategy-specific bounded buffer. TP1 is the pre-trigger BB middle only if it lies strictly above the worst blended entry; any runner/TP2 requires a separately resolved upper structural target.
2. **Short:** exact independent mirror: upper-band rejection body first, deeper upper pocket second, invalidation beyond rejection high and structural resistance plus buffer, BB middle below worst blended entry, optional lower structural target.
3. **No ATR×1.5/RR×1.5/2.5 fallback:** V3 makes structural invalidation and targets mandatory and rejects generic ATR stops/price-multiple TPs (`01_flow_V3/04_scenario/Goal.md:510-610,713-714`). This deliberately differs from executable legacy geometry; it must be documented as a semantic rewrite rather than falsely calling legacy code parity.
4. **Fail closed:** missing structure, non-directional middle target, leg/stop glue, stale frame, degraded health, cost/impact infeasibility, or a second leg outside its finite pocket returns DEFER/REJECT—never an MR-family fallback. The current materializer supports exact lookup, health/frame validation, anchor contract checking, and typed defer/reject (`scenario/materializer.py:43-88`); side-specific geometry rules are required (`01_flow_V3/04_scenario/plan.md:45-70,89-114`).

## 5. Counterexamples and first TDD slices

1. **Native M3 only:** absent M3, or an empty series, abstains; never use legacy 15m fallback. Existing legacy tests explicitly bless the fallback (`tests/test_imp060_low_tf_candles.py:53-63`; `tests/test_backtest_low_tf_slots.py:162-172`).
2. **Causality:** forming last bar, close time after watermark, future M3 bar, duplicate/non-increasing opens, and a 3m gap abstain. Test V3 builder/filter plus `CandleRequirement(M3, ..., REJECT)`; existing legacy engine boundary has none (`scalp_3m_signal.py:81-125`).
3. **Trigger exclusion:** two trigger closes with identical preceding 20 closed bars produce identical BB envelope; trigger affects rejection only. This removes contemporaneous trigger self-influence.
4. **Strict mirrors:** lower touch `==` BB is allowed but close `==` lower and RSI `== 35` reject; upper equivalents mirror exactly. Test long and short independently.
5. **Parameter contract:** low >= high, nonfinite standard deviation, `bb_period < 2`, or lookback below dynamic maximum raises typed configuration error—not silent defaults.
6. **Freshness/idempotency:** repeat the same M3 `frame_id` across 1m events and prove the detector/opinion ID does not produce a distinct decision; only a new closed M3 watermark can produce new evidence. This addresses `bot_app/loops.py:365-383` and RangeBundle dual exposure.
7. **Blueprint:** long/short body+pocket ordering, structural invalidation beyond pocket, BB-middle directional target, no compatible target/structure → typed defer, no generic MR fallback; require exact L4 owner/version.
8. **Cost/edge:** quote drift beyond entry band, impact/cost removes positive net LCB, target inside cost room, or capacity zero → non-selectable after Blueprint. V3 specifies this check (`01_flow_V3/04_scenario/plan.md:89-105`); legacy `TradeSignal` tests do not cover it.

## 6. S0–S3 dispositions

| Severity | Disposition | Verified reason |
|---|---|---|
| S0 | **Accepted migration blocker** | A detector evaluating a forming/future M3 candle would repaint/look ahead. Legacy producer permits its forming-bar guard to be disabled (`market_data.py:162-181`), while V3 has the correct closed-watermark contract but no M3 producer wired to it. |
| S1 | **Accepted** | 3m→15m fallback changes strategy meaning (`scalp_3m_signal.py:81-85`); V3 must emit no opinion when M3 is absent. |
| S1 | **Accepted** | Legacy executable ATR/RR targets conflict with its BB-midline prose (`scalp_3m_signal.py:9-10,136-146,159-163`); no one-to-one V3 Blueprint can honestly be declared until semantic rewrite is selected and tested. |
| S1 | **Accepted** | Legacy engine creates entry/SL/TP then `TradeSignal` and applies multiplier (`scalp_3m_signal.py:127-196`), violating V3 detector/Scenario ownership. |
| S2 | **Accepted** | 1m WS evaluation can re-run stale 3m facts (`bot_app/loops.py:365-383`); require watermark/decision identity replay tests. |
| S2 | **Accepted** | Hidden env and symbol gating silently defaults malformed values (`scalp_3m_signal.py:59-91`; `_common.py:15-52`), contrary to typed startup validation. |
| S2 | **Accepted** | RangeBundle reuses the same engine (`range_bundle_signal.py:84,180-205`); collapse same anchor/fact downstream, but do not mislabel it as duplicate implementation. |
| S3 | **Accepted** | Legacy tests use only `candles_15m` and 15-minute timestamps despite their Scalp3m name (`tests/test_scalp_3m_signal.py:33-40,52-86`); their coverage is fallback semantics, not native 3m detector truth. |
| S3 | **Rejected** | “A V3 L4 detector is already implemented” is unsupported: only an orphan test draft exists, its source import and asserted enum variants are absent in the inspected tree (`tests/auto_trade/strategy/test_scalp3m_mean_reversion.py:13,97-105`; `strategy/models.py:59-72`). |

## Activation gate

Do **not** activate L4 until all are present in one atomic slice: public-mainnet-data-only M3 producer → normalized closed `SymbolSnapshot`; typed L4 spec and pure detector; replayable typed rejection-envelope anchor; exact L4 Blueprint; default registry/bijection wiring; native-M3 causality/mirror/idempotency/cost fixtures; and a migration manifest state change supported by those tests. Preserve the legacy engine only as reference until the V3 consumer is wired and legacy references are deliberately removed; no environment-controlled dual runtime path.
