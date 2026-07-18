---
type: session_result
status: complete
updated: 2026-07-16
role: independent_grok_adversarial_audit
mode: read-only
slice: L3_trendline_bounce_day
tags: [audit, trendline, strategy, scenario, migration, no_lookahead]
---

# Adversarial audit — Flow V3 L3 trendline bounce slice

**Inspected (read-only)**  
- `strategy/models.py` — `TrendlineGeometry`, `MicroAnchor` trendline rules  
- `strategy/confluence.py` — `_trendline_identity`  
- `strategy/families/trendline_bounce.py` — detector fit/pivots/trigger  
- `strategy/defaults.py`, `requirements.py` path via candle lookback  
- `strategy/migration_manifest.py` — MIGRATED / REWRITTEN  
- `scenario/blueprints/trendline_bounce.py` — next-retest geometry  
- Tests: `tests/auto_trade/strategy/test_trendline_bounce.py`, `tests/auto_trade/scenario/test_anchor_contract.py`, migration/registry/requirements cross-refs  
- Legacy reference: `trade/levels/sources/trendline.py`, `trade/strategy/engines/trendline_bounce_signal.py`  

**No edits.**  

**Focused tests:**  
`pytest tests/auto_trade/strategy/test_trendline_bounce.py tests/auto_trade/scenario/test_anchor_contract.py tests/auto_trade/strategy/test_migration_manifest.py -q` → **21 passed**.

**Probes (ad-hoc, not committed):** non-penetration of support envelope on fixture = 0 violations; max pivot index ≤ `len-1-width`; trigger OHLC mutation leaves geometry equal; short slope &lt; 0.

---

## Priority snapshot

| Sev | Topic | Verdict |
|---|---|---|
| **✅** | Constrained log envelope (non-penetration) | Holds (support = lower envelope of lows; resistance = upper of highs) |
| **✅** | Pivot right-confirmation | Holds (`width` bars each side; last `width` of fit cannot pivot) |
| **✅** | Trigger exclusion / no self-fit | Holds (`fit = series[-(L+1):-1]`, trigger = last) + regression test |
| **✅** | Touch clustering | Holds (run-length in log-tol space) |
| **✅** | Config fail-close | Holds (odd steps, window inequalities, typed config error) |
| **✅** | Long–short symmetry | Holds (mirror fit + short materialize geometry) |
| **✅** | Projected next-retest ≠ chase trigger | Holds (`projected_bar_index+1`, entry below bounce close) |
| **✅** | Target non-overlap | Holds (level filters + geometry validate) |
| **✅** | Anchor identity / provenance | Strong (geometry on MicroAnchor + confluence identity includes full geometry/config) |
| **✅** | MIGRATED / REWRITTEN | Justified for slice (not global cutover; not as-is) |
| **S2** | Dual algorithm vs legacy `detect_trendlines` | Latent drift risk (reimplemented, not imported) |
| **S2** | Touch clusters ≠ pivot-only touches | Folklore “3 touches” is envelope proximity runs, not only swings |
| **S3** | `confirmed_at` = end of fit, not bounce bar | Naming/provenance clarity |

**No accepted S0 lookahead** in inspected path (closed fit window + right-confirmed pivots + trigger excluded).  
**No mainnet/order path** in this slice.

---

## Axis refutations (claim → evidence)

### 1) Constrained log fit / non-penetration — **claim of failure REJECTED**

| Mechanism | Code |
|---|---|
| Log prices | `_fit` `logs = log(prices)` (`trendline_bounce.py:85`) |
| Slope seed | OLS on pivots (`:65–74`, `:86–87`) |
| Hard envelope intercept | support `min(log_i − m·i)` over **all** fit bars; resistance `max` (`:98–99`) |
| Slope pick | min pivot SSE among slope grid (`:100–106`) |

**Probe:** fixture support line: 0 bars with `low < line`.  

Matches legacy design intent in `trade/levels/sources/trendline.py:6–7,99–100` (b = min/max envelope).

**Residual S2:** Envelope is on the fitted series (lows/highs only). Intermediate *other* series (e.g. close) can cross freely — intentional for classic trendline-on-extremes.

### 2) Pivot right-confirmation — **failure REJECTED**

```53:62:00_auto_trade/src/auto_trade/strategy/families/trendline_bounce.py
def _pivots(values: tuple[float, ...], width: int, *, support: bool) -> tuple[int, ...]:
    ...
    for index in range(width, len(values) - width):
```

- Requires `width` neighbours **both** sides inside `fit` only.  
- Trigger never participates (`fit` excludes last bar `:145–146`).  
- Probe: max pivot 34 ≤ `len-1-width` 37 for width=3.

### 3) Trigger exclusion / self-reference — **failure REJECTED**

| Guard | Evidence |
|---|---|
| Fit excludes trigger | `fit = series[-(lookback+1):-1]` (`:145–146`) |
| ATR/volume baseline on fit only | `:150`, `:190–192` |
| Geometry immutable to trigger OHLC | `test_trigger_bar_cannot_move_the_fitted_trendline_geometry` (`test_trendline_bounce.py:149–161`) |
| Project *to* trigger index without fitting it | `projected_bar_index = len(fit)` (`:271–272`) then touch on `trigger` (`:219–232`) |

### 4) Non-penetration + touch clustering — **OK with nuance**

Clustering (`:109–115`): rising-edge count of `|log − line| ≤ tolerance_log` runs → consecutive near-line bars = 1 touch.

**Accepted S2 (nuance, not bug):** `minimum_touches` is **cluster count under fit_tolerance**, not “distinct swing pivots on line.” Pivots only seed slope; envelope intercept may create clusters at non-pivot grazes. Document folklore semantics; optional harden = count only pivot indices within tol.

### 5) Config fail-close — **failure REJECTED**

| Rule | Location | Test |
|---|---|---|
| `slope_steps` odd | `:162–163` | implicit via defaults 41 |
| `touch_tolerance < reclaim_margin` | `:173–176` | — |
| `lookback ≥ max(atr+1, vol_lb, 2*swing+3)` | `:184–187` | `test_invalid_trendline_window_relationship...` (`:164–182`) |
| Dynamic candle min bars | `defaults.py:127–128` lookback+offset 1 | `test_requirements` asserts offset |

Typed path: `DetectorConfigurationError` → evaluator `detector_configuration_error:...` disqualifier (`evaluator.py:50–53`).

### 6) Long–short symmetry — **failure REJECTED**

- Dual loop LONG/SUPPORT vs SHORT/RESISTANCE (`:197–200`)  
- Slope sign filter: long requires slope≥0, short ≤0 (`:214–215`)  
- Mirror touch/rejection (`:219–230`)  
- Blueprint mirror targets/invalidation (`trendline_bounce.py:58–69`)  
- Tests: support long + `test_resistance_rejection_is_causal_short_mirror` (`:101–120`)

**S3:** Tie-break `max(..., key=(quality, side.value))` prefers `"short"` over `"long"` on equal quality (`:266`) — rare; document or use deterministic side priority.

### 7) Projected next-retest geometry — **failure REJECTED (design strength)**

Blueprint:

```53:56:00_auto_trade/src/auto_trade/scenario/blueprints/trendline_bounce.py
        next_index = geometry.projected_bar_index + 1
        projected = geometry.value_at(next_index)
        ...
        entry = PriceBand(projected - tolerance, projected + tolerance, projected)
```

- Detection = bounce on **current** projected index (trigger).  
- Scenario entry = **next** bar retest band — does **not** chase trigger close.  
- Test: `test_trendline_blueprint_projects_next_retest_without_chasing_trigger_close` (`:123–146`) asserts `entry.high < bars[-1].close` and `reference == value_at(projected+1)`.

Better arm/fire split than L1 FVG (detect already = fire condition).

### 8) Target overlap — **failure REJECTED**

- Long: `level.lo > entry.high`; short: `level.hi < entry.low` (`:59–66`)  
- Plus `validate_scenario_geometry`  
- Short test asserts target high &lt; entry low (`:120`)

### 9) Anchor identity / provenance — **mostly OK**

| Layer | Content |
|---|---|
| `TrendlineGeometry` | slope, intercept, fit_bars, projected index, touches, tol, atr, **swing_width, minimum_touches, slope_steps, fit_tolerance_atr** (`models.py:89–101`) |
| MicroAnchor | kind TRENDLINE requires geometry; band mid = projected value (`models.py:163–171`) |
| `anchor_id` | symbol/tf/side/fit_end_ts/fingerprint(slope,intercept,fit,side) (`:292–296`) |
| Confluence opinion_id | full geometry+config via `_trendline_identity` (`confluence.py:92–103`) |
| Test | geometry change with same band mid changes opinion_id (`test_anchor_contract.py:239–276`) |

**Accepted S2:** `anchor_id` fingerprint **omits** swing_width / slope_steps / fit_tolerance; two configs producing identical slope/intercept would share `anchor_id` while opinion_id differs. Low probability; amend fingerprint to include config fields or hash of `_trendline_identity`.

**Accepted S3:** `confirmed_at = fit[-1].close_time` (`:309`) is last **pre-trigger** bar, not bounce bar. Bounce is detection time via `observed_at` on detection = watermark. Document: “confirmed_at = fit horizon end; bounce = trigger evaluation.”

### 10) MIGRATED / REWRITTEN — **justified with caveats**

| Label | Manifest | Judgment |
|---|---|---|
| Strategy `L3_trendline_bounce_day` `MIGRATED` | `migration_manifest.py:219–224` | **Justified** — detector + blueprint + defaults + tests + registry wiring |
| Engine `TrendlineBounce` `REWRITTEN` | `:305–307` | **Justified** — not live `TradeSignal` path; strategy-owned MicroAnchor + next-bar scenario; inlined fit vs `detect_trendlines` consumer |

**Not justified as:** global cutover-ready (other engines still REWRITE_REQUIRED); as-is parity with `trade.levels.sources.trendline` import graph.

**Accepted S2 (latent coupling):** V3 reimplements constrained-log algorithm instead of calling legacy SSOT → dual maintenance / silent divergence. Prefer shared pure function later, or golden-vector parity test vs `detect_trendlines`.

---

## Ranked findings table

### Accepted

| ID | Sev | Finding | file:line | Exact amendment | Test |
|---|---|---|---|---|---|
| A1 | **S2** | Dual fit implementation vs legacy `detect_trendlines` | `trendline_bounce.py:76–118` vs `trade/levels/sources/trendline.py:95+` | Manifest note: REWRITTEN reimplementation; add golden parity vectors or shared pure module | `test_v3_fit_matches_legacy_on_vectors` |
| A2 | **S2** | Touch clusters are envelope-proximity runs, not pivot-only | `trendline_bounce.py:109–117` | Doc + optional `touch_mode=pivot_only\|cluster` | assert pivots⊆touches or document |
| A3 | **S2** | `anchor_id` fingerprint omits geometry config provenance | `trendline_bounce.py:281–283` | Include swing_width, slope_steps, fit_tol, min_touches in fingerprint | opinion+anchor_id change when swing_width changes with fixed prices |
| A4 | **S3** | `confirmed_at` pre-trigger fit end | `trendline_bounce.py:308–309` | Rename doc: fit_horizon_ts vs bounce_ts in facts | facts carry `bounce_bar_close_time` |
| A5 | **S3** | Equal-quality side tie prefers SHORT | `trendline_bounce.py:266` | Explicit priority enum | dual-qualify fixture |
| A6 | **S3** | No unit test named for non-penetration / pivot max-index | tests only bounce/materialize | Add pure tests on `_fit`/`_pivots` | `test_envelope_nonpenetration`, `test_pivot_right_edge` |
| A7 | **info OK** | Causal chain, next-retest, config fail-close, L/S mirror, REWRITTEN/MIGRATED slice | see axes | keep | 21 passed + probes |

### Rejected

| Claim | Why |
|---|---|
| Fit includes trigger / lookahead self-reference | Trigger excluded; geometry test freezes line under trigger mutation |
| Pivots unconfirmed at right edge | `range(width, n-width)` inside fit only |
| Line penetrates fitted extremes | Envelope intercept forbids it (probe 0 viol) |
| No touch clustering | Run-length counter present |
| Config errors soft-pass | `DetectorConfigurationError` → abstain with typed disqualifier |
| Short path missing / asymmetric | Short fixture + materialize asserts |
| Scenario chases trigger close | Entry = next projection; test asserts below trigger close |
| Overlapping structure targets | Non-overlap filters + geometry gate |
| Geometry absent from opinion identity | `_trendline_identity` full fields |
| MIGRATED means whole-system cutover | Only L1+L3 migrated |
| AS_IS migration of TrendlineBounce | REWRITTEN correctly |

### Uncertain

| ID | Item | Why |
|---|---|---|
| U1 | Economic edge of 3-touch folklore | T3 folklore (legacy doc); 09 AcceptanceSpec out of slice |
| U2 | Default ATR buffers (0.1/0.25/0.5) | Priors; need cost-stress later |
| U3 | Volume spike on bounce required | May miss quiet high-quality retests — product choice |

---

## Disposition summary

| Question | Answer |
|---|---|
| Constrained log fit sound? | **Yes** (envelope + pivot SSE slope search) |
| Right-confirmed pivots? | **Yes** |
| Trigger excluded? | **Yes** |
| Clustering? | **Yes** (with S2 semantic nuance) |
| Fail-closed config? | **Yes** |
| L/S symmetry? | **Yes** |
| Next-retest projection? | **Yes** (strong) |
| Target overlap prevented? | **Yes** |
| Identity/provenance? | **Yes** (S2 fingerprint gap) |
| MIGRATED/REWRITTEN OK? | **Yes for L3 slice**; dual-algo drift risk remains |

---

## Suggested follow-ups (not implemented)

1. Pure `_fit`/`_pivots` non-penetration + right-edge tests (A6).  
2. Fingerprint include config provenance (A3).  
3. Golden parity vs `detect_trendlines` or shared module (A1).  
4. Document touch = cluster-under-tol (A2).

**Files changed:** report only.  
**Code edits:** none.
