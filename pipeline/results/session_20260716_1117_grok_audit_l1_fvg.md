---
type: session_result
status: complete
updated: 2026-07-16
role: independent_grok_adversarial_audit
mode: read-only
slice: L1_fvg_reclaim_day
tags: [audit, fvg, strategy, scenario, migration, no_lookahead]
---

# Adversarial audit — Flow V3 L1 FVG reclaim slice

**Scope inspected (read-only)**  
- Strategy: `00_auto_trade/src/auto_trade/strategy/families/fvg_reclaim.py`, `defaults.py`, `requirements.py`, `spec.py`, `models.py` (MicroAnchor), `migration_manifest.py`, `families/common.py`, `confluence.py`, `evaluator.py`  
- Scenario: `scenario/blueprints/fvg_reclaim.py`, `defaults.py`, `materializer.py`, `geometry.py`, `_opinion_anchor.py`  
- Observe closed-bar invariant: `observe/builder.py`, `observe/models.py` (`validate_closed_candles`)  
- Legacy reference: `trade/strategy/engines/fvg_signal.py`  
- Tests: `tests/auto_trade/strategy/test_fvg_reclaim.py`, `test_migration_manifest.py`, related requirements/registry  

**Not edited.** Focused pytest (with `PYTHONPATH=00_auto_trade/src`):  
`test_fvg_reclaim.py` + migration + requirements + registry → **24 passed** (full cutover of migration manifest still fails by design for non-FVG engines).

---

## Priority snapshot

| Sev | Verdict | Topic |
|---|---|---|
| **✅** | Causal closed-bar FVG + mid-reclaim is largely sound | no forming-bar use in snapshot contract; gap confirm ≠ trigger bar |
| **✅** | Micro-anchor ownership/identity chain is strong | detector → opinion → blueprint owner match |
| **✅** | Dynamic lookback is declared and enforced | `fvg_lookback` + `lookback_offset=4` in requirements |
| **✅** | `REWRITTEN` / `MIGRATED` justified for this slice | not as-is port; geometry/execution decoupled |
| **⚠️ S1** | Short-side coverage thinner than long | long has causal assertions; short mainly geometry |
| **⚠️ S1** | Detection already = trigger event | scenario may re-fire on already-true condition |
| **S2** | Lookback default 8 vs legacy 50; no wick-based fill | intentional rewrite, document |
| **S2** | Magic reliability 0.72 / 4h expiry | no AcceptanceSpec |
| **S3** | Pilot short-mirror suite omits FVG | parametrize list A/B/S only |

**No accepted S0 mainnet/order leak** in this slice.  
**No accepted S0 lookahead** in the FVG math given observe closed-candle filtering.

---

## Axis verification

### 1) Causal closed-bar / no lookahead — **mostly accepted OK**

| Claim | Evidence | Status |
|---|---|---|
| Snapshots only expose closed bars | `observe/builder.py:43–45,95`; `validate_closed_candles` `observe/models.py:98–103` | **existing/wired** |
| Gap never confirmed on trigger bar | loop `middle_index` max `len-3` so `after=middle+1 ≤ len-2`, trigger=`series[-1]` (`fvg_reclaim.py:47–49`) | **wired** + test `test_fvg_reclaim_does_not_use_trigger_bar_as_gap_confirmation` (`test_fvg_reclaim.py:78–88`) |
| Freshness excludes trigger | `_fresh` uses `series[completed_index+1:-1]` (`fvg_reclaim.py:38–41`) | **wired** + test closed-through (`:69–75`) |
| Anchor confirm ≤ detection time | models `MicroAnchor` / `SignalDetection` (`models.py:113–114,164–165`); test `confirmed_at < observed_at` (`test_fvg_reclaim.py:65–66`) | **wired** |

**Residual (S2, uncertain operational):** If a caller bypasses `SymbolSnapshot` validation and injects open bars, `candles()` does not re-filter (`common.py:71–80`). Defense is observe-layer only.

### 2) Freshness — **accepted OK (close-based, like legacy)**

- Long: intermediate closes must stay `>= gap low`; short: `<= gap high` (`fvg_reclaim.py:39–41`).  
- Matches legacy close-through semantics (`fvg_signal.py:168–191`), not wick-fill.  
- **Amendment (docs only):** state explicitly “freshness = close beyond far edge; wick-through alone does not kill gap.”

### 3) Long–short symmetry — **partial**

| Side | Detector | Blueprint targets | Tests |
|---|---|---|---|
| LONG | gap `after.low > before.high`, reclaim close ≥ mid | resistances with `level.lo > anchor.high` | causal micro-anchor + materialize band |
| SHORT | mirror high/low | supports with `level.hi < anchor.low` | mirrored invalidation/target only |

Blueprint non-overlap filter (current source `fvg_reclaim.py` materialize ~58–67) prevents geometry collision (`geometry.py:33–34`).

**S1 accepted:** No short analogue of `test_bullish_fvg_reclaim_emits_causal_strategy_owned_micro_anchor` (owner, confirm time, band tuple).  
`test_all_pilot_strategies_have_real_short_mirror_logic` omits `L1_fvg_reclaim_day` (`test_pilot_detectors.py:397–406` param list).

**Exact amendment:** Add `test_bearish_fvg_reclaim_emits_causal_strategy_owned_micro_anchor` mirroring long assertions (band, owner, `confirmed_at`, role=RESISTANCE).

### 4) Micro-anchor ownership / identity — **accepted OK**

| Invariant | Location |
|---|---|
| Strategy-owned id | `fvg:{symbol}:{tf}:{side}:{confirmed.isoformat()}` (`fvg_reclaim.py:115–118`) |
| Owner = strategy | `owner_strategy_id=self.strategy_id` (`:123`); detection validates (`models.py:160–161`) |
| Opinion micros = detections | `models.py:246–252`; confluence merge by id (`confluence.py:137–144`) |
| Blueprint exact FVG micro | `require_micro_anchor` + owner check (`fvg_reclaim.py` materialize; `_opinion_anchor.py:25–30`) |
| Entry leg uses same id/band | test `test_fvg_blueprint_materializes_exact_micro_anchor_band` (`test_fvg_reclaim.py:107–109`) |

**S3 minor:** `anchor_id` omits `(low,high)`; collision risk theoretical if two distinct gaps shared same confirm timestamp (same after-bar) — impossible for distinct middle indices with different after bars. Acceptable.

### 5) Scenario geometry / target / invalidation — **accepted OK with notes**

| Element | Implementation | Notes |
|---|---|---|
| Entry | Full FVG `PriceBand(low, high, mid)` | Exact micro band |
| Invalidation | Far edge ± `0.25 * width` (`invalidation_buffer_fraction`) | Closed-bar observation rule string |
| Target | Nearest non-overlapping major support/resistance | Not nearest mid alone (avoids band overlap) |
| Legs | Single LEG1 0.90 + 0.10 reserve | No leg2 |
| Geometry gate | `validate_scenario_geometry` | short target high < entry low |

**S1 accepted (semantics):** Detector already requires trigger bar mid-reclaim (`fvg_reclaim.py:66–68`). Blueprint trigger still `fvg_mid_reclaim` / `closed_bar_holds_favourable_side_of_midpoint`. On first watch after materialize, condition is often **already true** → immediate fire path. Not lookahead, but **entry timing ownership** is ambiguous (detect-on-close vs wait for next touch).

**Exact amendment:** Either (a) detection emits “armed gap” without requiring reclaim and entry owns reclaim, or (b) document “same-bar/next-tick fire after closed reclaim is intentional” and add test that watcher emits one idempotent intent only.

**S2:** No min RR / cost edge in blueprint (`eligibility_conditions` include `cost_edge_pending`) — correct deferral to edge/risk layers, but payoff can be arbitrarily thin if target is close.

### 6) Dynamic lookback — **accepted OK**

| Piece | Evidence |
|---|---|
| Parameter | `defaults.py:105` `fvg_lookback: 8.0` |
| Spec validation | positive integer (`spec.py:148–155`) |
| Requirement expansion | `min_bars = lookback + offset` (`requirements.py:71–76`; `defaults.py:100–101` offset 4) |
| Detector consumption | `candles(..., lookback+4)` + scan window `lookback` (`fvg_reclaim.py:89–99,48`) |
| Test | `test_parameter_bound_candle_requirement_expands_with_configured_lookback` (requirements suite) |

**S3:** Detector `integer_parameter` default `50` (`fvg_reclaim.py:92`) vs roster default `8` — dead default if param always present. Align default to 8.

**S2 rewrite delta vs legacy:** legacy `CRYPTO_FVG_LOOKBACK` default **50** (`fvg_signal.py:62–64`). V3 day style uses **8** (~2h on 15m). Disposition **REWRITTEN** must not claim behavioral parity.

### 7) `MIGRATED` / `REWRITTEN` disposition — **justified with caveats**

| Label | Manifest | Justified? |
|---|---|---|
| Strategy `L1_fvg_reclaim_day` → `MIGRATED` | `migration_manifest.py:213–218` | **Yes** for V3 pilot path: detector + blueprint + defaults + tests exist; only completed non-pilot strategy (`test_migration_manifest.py:69–83`) |
| Engine `FVGSignal` → `REWRITTEN` | `migration_manifest.py:300–302` | **Yes** — not as-is: no ATR SL/TP engine, no `TradeSignal` broker path, micro-anchor + scenario geometry, fixed M15, regime gate, no env TF/rr |

**Not justified if interpreted as:**  
- Full product cutover (`assert_cutover_ready` still fails: 31 strategies / 56 engines)  
- Byte parity with live `FVGSignal`  
- Multi-detector confluence “pilot” shape (FVG is single STRUCTURE detector — intentional)

**Exact amendment to manifest note (docs):**  
`REWRITTEN: coordinate-only FVG mid-reclaim evidence + strategy-owned MicroAnchor; SL/TP/size remain 04/06. Default lookback 8≠legacy 50. Not execution-coupled.`

---

## Ranked findings

### Accepted

| ID | Sev | Finding | file:line | Exact amendment | Test |
|---|---|---|---|---|---|
| A1 | **S1** | Short path lacks causal micro-anchor unit assertions | `test_fvg_reclaim.py:128–147` vs long `:55–66` | Add bearish causal twin of long test (band, owner, confirm time, role) | new `test_bearish_fvg_reclaim_emits_causal...` |
| A2 | **S1** | Detect already requires mid-reclaim; scenario re-states same trigger → immediate-fire ambiguity | `fvg_reclaim.py:66–68` (strategy); blueprint `TriggerSpec` ~lines 131–136 | Split arm vs fire **or** document same-close intent + idempotent single fire | watcher test: one intent, no double |
| A3 | **S2** | Lookback 8 vs legacy 50 is silent rewrite | `defaults.py:105` vs `fvg_signal.py:62–64` | Manifest + Goal note: non-parity lookback | optional param sensitivity test |
| A4 | **S2** | Freshness is close-only (wick fill ignored) | `fvg_reclaim.py:38–41` | Document ICT close rule; if wick-kill desired, change + test | wick-through intermediate still detects |
| A5 | **S2** | Hard-coded `reliability=0.72`, 4h expiry | `fvg_reclaim.py:128–129,136` | Move to strategy parameters or AcceptanceSpec | config bound test |
| A6 | **S3** | Detector default lookback 50 ≠ roster 8 | `fvg_reclaim.py:92` | Set detector default 8 | — |
| A7 | **S3** | Pilot short-mirror suite skips FVG | `test_pilot_detectors.py:397–415` | Include FVG fixture or keep dedicated file only | parametrize or document exclusion |
| A8 | **info OK** | Closed-bar / no gap-on-trigger / owner chain / dynamic lookback / non-overlap targets | see axis tables | keep | existing 5 FVG tests green |
| A9 | **info OK** | `REWRITTEN`+`MIGRATED` for L1 only is justified; full cutover not ready | `migration_manifest.py:213–218,300–302` | Clarify slice-complete ≠ system-cutover | existing migration tests |

### Rejected

| Claim | Why rejected |
|---|---|
| “FVG uses forming/incomplete bar OHLC” | Observe watermark closes bars; gap loop cannot use last bar as confirm |
| “Micro anchors are level-book owned / unowned” | Explicit `owner_strategy_id` + blueprint reject on mismatch |
| “MIGRATED means full bot cutover ready” | `assert_cutover_ready` raises for remaining engines |
| “Long/short blueprint uses overlapping nearest mid targets” | Current code filters `lo > high` / `hi < low` (non-overlap) |
| “No dynamic lookback” | Parameterized requirement expansion is real |

### Uncertain

| ID | Item | Why |
|---|---|---|
| U1 | Immediate post-detect entry EV quality | Depends on entry watcher + costs not in this slice |
| U2 | Whether 0.25×width invalidation buffer is enough for 15m crypto | Needs 09/cost stress, not unit geometry |
| U3 | Whether single STRUCTURE detector grade is enough selectivity | Confluence policy product decision |

---

## Disposition judgment (summary)

| Question | Answer |
|---|---|
| Closed-bar causal FVG? | **Yes**, with observe-layer closed candles + confirm≠trigger tests |
| Lookahead in FVG math? | **No accepted S0** in inspected path |
| Micro-anchor exact ownership? | **Yes** |
| Scenario geometry? | **Yes** (non-overlap targets + far-edge invalidation); watch entry timing semantics |
| Dynamic lookback? | **Yes** |
| `REWRITTEN` justified? | **Yes** (architecture rewrite) |
| `MIGRATED` justified? | **Yes for L1 V3 slice completeness**; **not** for global cutover or legacy parity |

---

## Suggested minimal follow-ups (for implementer; not done here)

1. Short causal micro-anchor test (A1).  
2. Entry arm/fire semantics decision + watcher idempotency test (A2).  
3. Manifest/doc note: lookback 8≠50; rewrite not as-is (A3).  
4. Align integer_parameter default with roster (A6).

**Files changed by this audit:** report only.  
**Code edits:** none.
