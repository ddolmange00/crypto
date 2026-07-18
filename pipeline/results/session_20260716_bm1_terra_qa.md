# BM1 V3 REFUTE QA — 2026-07-16

## Scope and verdict

Read-only adversarial audit of the current workspace BM1 implementation: detector, StrategySpec/default registries, S6 Blueprint, materializer, entry trigger/watcher, migration record, tests, and V3 planning/research.  No bot, network, environment, order, or source-code action was run.  The static contracts are substantially connected, but the findings below mean this slice is **not ready to change from the plans' in-review state to complete**.

Focused verification executed:

```text
PYTHONPATH=00_auto_trade/src python3 -m pytest -q \
  tests/auto_trade/strategy/test_momentum_burst_scalp.py \
  tests/auto_trade/strategy/test_registry.py \
  tests/auto_trade/strategy/test_requirements.py \
  tests/auto_trade/strategy/test_migration_manifest.py \
  tests/auto_trade/entry/test_watcher.py \
  tests/auto_trade/entry/test_architecture.py
...................................... [100%]
38 passed
```

The process printed only the environment's `urllib3` LibreSSL compatibility warning.

## Verified closed path and math

| Contract | Evidence | Refute result |
|---|---|---|
| Exact strategy ownership | BM1 owns exactly `bm1_m15_trend_momentum`, `bm1_m15_volume_flow`, required `TREND_MOMENTUM`/`VOLUME_FLOW`, `TREND`, M15=100/H1=60 requirements, and the BM1 Blueprint ID. | **Confirmed** — [defaults.py](../../00_auto_trade/src/auto_trade/strategy/defaults.py#L205) |
| Detector and Blueprint registration | Both BM1 detector instances are in the default detector registry; the default Blueprint registry contains the single BM1 owner. Registry construction and materialization use exact strategy+Blueprint lookup. | **Confirmed 1:1 static wiring** — [families/__init__.py](../../00_auto_trade/src/auto_trade/strategy/families/__init__.py#L29), [scenario/defaults.py](../../00_auto_trade/src/auto_trade/scenario/defaults.py#L18), [registry.py](../../00_auto_trade/src/auto_trade/scenario/registry.py#L11), [materializer.py](../../00_auto_trade/src/auto_trade/scenario/materializer.py#L43) |
| EMA/MACD/ADX recomputation | EMA is SMA-seeded then recursive; MACD aligns fast/slow EMA tails then subtracts the signal EMA; ADX uses Wilder TR/+DM/-DM smoothing and final DI. These match the legacy primitive formulas, while V3 consumes only closed V3 candles. | **Causal at source** — [momentum_burst.py](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L24), [momentum_burst.py](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L34), [momentum_burst.py](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L88), [legacy indicators](../../trade/observe/analysis/indicators.py#L129) |
| Closed-bar / lookahead boundary | `SymbolSnapshot` rejects any candle extending beyond its coherent watermark. BM1 computes ATR from `series[:-1]`, its origin is pre-trigger, and its RVOL median excludes the trigger. Requirement evaluation additionally rejects gapped, misaligned, and wrong-duration M15/H1 candles before default `StrategyEvaluator` invokes detectors. | **S0 lookahead claim rejected in the default evaluator path** — [models.py](../../00_auto_trade/src/auto_trade/observe/models.py#L98), [momentum_burst.py](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L221), [momentum_burst.py](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L443), [requirements.py](../../00_auto_trade/src/auto_trade/strategy/requirements.py#L80), [evaluator.py](../../00_auto_trade/src/auto_trade/strategy/evaluator.py#L29) |
| Long/short S6 geometry | Long is `origin-high → trigger-close`, 25–40% pullback, stop below origin low+prior ATR buffer, and one measured move. Short mirrors it. The Blueprint rejects ordering inversions and rejects worst-fill gross reward below risk. | **Confirmed** — [detector anchors](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L256), [Blueprint](../../00_auto_trade/src/auto_trade/scenario/blueprints/momentum_burst.py#L46) |
| Source-bar reuse and trigger wiring | BM1 has the exact registered event/confirmation pair. The trigger requires `close_time <= watermark` and strictly `> not_before`, where `not_before` is the impulse confirmation; the watcher expires at `captured_at >= expires_at` before trigger processing. | **Confirmed** — [trigger registry/evaluator](../../00_auto_trade/src/auto_trade/entry/trigger.py#L123), [watcher.py](../../00_auto_trade/src/auto_trade/entry/watcher.py#L127), [BM1 test](../../tests/auto_trade/strategy/test_momentum_burst_scalp.py#L283) |
| No direct order/env coupling in audited V3 entry layer | The architecture test rejects broker/risk/execution imports, `submit_order`, and `os.getenv` in the entry package. Detector and Blueprint imports are models/math only. | **Confirmed in inspected V3 scope** — [test_architecture.py](../../tests/auto_trade/entry/test_architecture.py#L7), [momentum_burst.py](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L1) |

## Findings — accepted

### S1 — `bm1_stoch_smooth_d` is non-operative

`_stochastic` calculates raw %K, the first smoothing, and a further `slow` series, but returns `(raw, smoothed)` and discards `slow`; the cross at the detector therefore never depends on `bm1_stoch_smooth_d`.  This is a real parameter-contract failure, not a lookahead claim: the default is causal, but a declared configurable smoothing parameter cannot change the output.  Evidence: [calculation/return](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L54), [cross consumer](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L371), [declared parameter](../../00_auto_trade/src/auto_trade/strategy/defaults.py#L241), while the required strict K/D cross is documented at [03 research](../../01_flow_V3/03_strategy/research.md#L417).

Required TDD counterexample: hold all inputs fixed, change only `bm1_stoch_smooth_d`, and assert either the intended K/D output changes according to a named golden vector or the parameter is removed.  The semantic choice must be made explicitly: legacy `K_fast/D_fast` parity versus slow-stochastic K/D, not silently keep an unused parameter.

### S1 — a permitted H1 configuration raises an uncaught `IndexError`

`bm1_h1_history` is permitted from 20 while `bm1_h1_ema_slow` is permitted up to 200. `_series` verifies that the supplied source contains the slow-period count, then slices it down to `h1_history`; `h1_history=20, h1_ema_slow=50` makes `_ema_series(..., 50)` empty and `[-1]` raises. The central evaluator catches `DetectorConfigurationError`, not this `IndexError`, so a permitted configuration can break evaluation rather than abstain. Evidence: [parameter bounds](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L159), [slice](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L202), [unsafe index](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L361), [catch boundary](../../00_auto_trade/src/auto_trade/strategy/evaluator.py#L49).

Required TDD counterexamples: `history < h1_slow`, plus each configurable indicator's required history versus its declared lookback.  The detector must turn this into `DetectorConfigurationError`/abstention, or validate `h1_history >= h1_slow` before slicing.

### S1 — watcher accepts a later malformed M15 reclaim bar

Duration/alignment/gap validation belongs to strategy requirements, but the post-source `new_closed_reclaim_evaluator` filters only watermark and `not_before`; `SymbolSnapshot` itself only requires ordered, already-closed bars. Thus a later gapped/wrong-duration M15 bar can arm an already materialized BM1 scenario even though the BM1 contract says it consumes exact-duration/aligned closed M15/H1 data. Evidence: [requirement validation](../../00_auto_trade/src/auto_trade/strategy/requirements.py#L80), [minimal snapshot validation](../../00_auto_trade/src/auto_trade/observe/models.py#L98), [watcher trigger filter](../../00_auto_trade/src/auto_trade/entry/trigger.py#L123), [watcher call](../../00_auto_trade/src/auto_trade/entry/watcher.py#L175), [contract](../../01_flow_V3/03_strategy/research.md#L409).

Required TDD counterexamples: after a valid BM1 source scenario, provide a post-source M15 bar with wrong duration, off-grid open time, and a gap; each must `DEFER`/not arm. This needs a shared closed-bar quality guard at the watcher boundary rather than relying only on source-detection validation.

### S2 — trigger max-wait is dead and diverges from configurable BM1 TTL

The Blueprint hard-codes `TriggerSpec.max_wait_seconds=1800`, but the field is validated only, never consumed. BM1 detector TTL is configurable from 60 to 7200 seconds and scenario expiry takes the detector/anchor minimum; a TTL above 1800 therefore permits watcher action beyond the Blueprint's stated max wait. The default happens to match at 1800, so the gap is latent rather than exercised by the passing suite. Evidence: [TTL configuration](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L187), [hard-coded trigger wait](../../00_auto_trade/src/auto_trade/scenario/blueprints/momentum_burst.py#L99), [scenario expiry](../../00_auto_trade/src/auto_trade/scenario/blueprints/momentum_burst.py#L86), [watcher expiry only](../../00_auto_trade/src/auto_trade/entry/watcher.py#L145), and the exhaustive in-repo `max_wait_seconds` search resolves only to model validation and an unrelated assertion at [models.py](../../00_auto_trade/src/auto_trade/scenario/models.py#L52).

Required TDD: set `bm1_ttl_seconds=3600`, then prove the selected authority (scenario expiry or trigger max wait) is respected and the other field cannot silently disagree.

### S2 — migration state says completed while active plans say in review

The migration manifest marks BM1 `MIGRATED` and legacy `MomentumBurst` `REWRITTEN`, while the active 03/04 plans retain BM1 as `[~]` with independent review and production composition outstanding. This is a verified status/document mismatch, not an inference about profitability. Evidence: [manifest](../../00_auto_trade/src/auto_trade/strategy/migration_manifest.py#L237), [manifest test](../../tests/auto_trade/strategy/test_migration_manifest.py#L80), [03 plan](../../01_flow_V3/03_strategy/plan.md#L133), [03 handoff status](../../01_flow_V3/03_strategy/plan.md#L198), [04 plan](../../01_flow_V3/04_scenario/plan.md#L161).

### S2 — Goal/default stop-buffer value is inconsistent

The general S6 Goal text states a `0.25 ATR` tight-stop buffer; BM1's current default is `0.15 ATR`. The later BM1 research says only “prior-ATR buffer,” so the evidence establishes a documentation/parameter discrepancy but does not establish which number is correct. Evidence: [Goal](../../01_flow_V3/04_scenario/Goal.md#L707), [default](../../00_auto_trade/src/auto_trade/strategy/defaults.py#L251), [BM1 contract](../../01_flow_V3/04_scenario/research.md#L133).

## Findings — uncertain / bounded

### S2 — static/test wiring is present; production composition is not found in inspected source

`rg` over `00_auto_trade/src/auto_trade` found the default builder calls only at their definitions; no app/infra/observe/levels caller builds this registry/evaluator/materializer/watcher chain. The app runtime delegates only an injected `ScanPipelinePort`, and the active plan explicitly retains “production scan composition.” Therefore the verified claim is **static/test-wired, not runtime-operational in the inspected source**, not that BM1 has no possible external composition. Evidence: [runtime port](../../00_auto_trade/src/auto_trade/app/ports.py#L59), [runtime invocation](../../00_auto_trade/src/auto_trade/app/runtime.py#L71), [active plan](../../01_flow_V3/03_strategy/plan.md#L202).

### S2 — anchor-ID collision surface requires consumer evidence

The source hash includes symbol, origin open time/extremes, trigger OHLC, ATR, and config, but it omits `origin[-1].close`, which is used as `IMPULSE_ORIGIN.band.mid`. Two otherwise matching origin windows can therefore share an anchor ID while carrying different anchor geometry. Opinion IDs include full micro-anchor geometry, and no persistent anchor-cache consumer was found in this audit, so impact is **uncertain** rather than accepted. Evidence: [source identity](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L256), [geometry field](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L274), [opinion identity](../../00_auto_trade/src/auto_trade/strategy/confluence.py#L57).

Required replay fixture: alter only the final pre-trigger origin close without changing the hashed extrema/trigger, then assert either distinct anchor identity or an explicitly documented intentional collision rule.

### S2 — ADX convention has no golden vector

The V3 ADX implementation is causal and follows the local legacy smoothing structure, but no BM1 golden-vector test locks its seed/index convention. This audit found no code evidence that the formula is wrong, so it is **not an accepted defect**. Evidence: [V3 ADX](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L88), [legacy ADX](../../trade/observe/analysis/indicators.py#L353).

## S0/S3 closure

**S0 rejected in inspected scope:** no future/forming-bar acceptance was found in the default evaluator path; source-bar reuse is excluded; all overlays are rejected by detectors and rechecked by materializer/watcher ([detector](../../00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py#L349), [materializer](../../00_auto_trade/src/auto_trade/scenario/materializer.py#L55), [watcher](../../00_auto_trade/src/auto_trade/entry/watcher.py#L151)). No direct V3 order or environment dependency was found in the audited detector/Blueprint/entry files, and the architecture test passed.

**S3 missing tests:** the BM1 fixture manually calls the two detectors then `combine_detections`, so it does not exercise `StrategyEvaluator(build_default_detectors())` with its requirement gate ([test helper](../../tests/auto_trade/strategy/test_momentum_burst_scalp.py#L96)); add one end-to-end default-registry test. Add the S1/S2 counterexamples above, both short-side reclaim/invalidation cases, a cost-edge handoff assertion (the Blueprint correctly declares cost pending but does not calculate it), and a replay test proving scenario/intent identity remains idempotent across the source/reclaim boundary.

## Legacy disposition

Legacy `MomentumBurstSignalEngine` couples indicator calculation to `analyze_snapshot`, threshold resolver, ATR stop/target geometry, and `TradeSignal`; its volume mean includes the trigger. V3's detector/Blueprint separation and trigger-excluded median RVOL are therefore a **semantic rewrite**, not a drop-in adapter. Preserve legacy only as a golden-vector reference during cutover; delete its old caller path only after production composition and the accepted findings are resolved. Evidence: [legacy engine](../../trade/strategy/engines/momentum_burst_signal.py#L45), [legacy volume](../../trade/strategy/engines/momentum_burst_signal.py#L113), [V3 research disposition](../../01_flow_V3/03_strategy/research.md#L432).
