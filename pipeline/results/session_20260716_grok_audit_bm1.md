---
type: audit
status: complete
date: 2026-07-16
auditor: grok_refute_readonly
component: BM1_momentum_burst_scalp
tags: [crypto, flow_v3, bm1, refute, strategy]
---

# Independent REFUTE audit — BM1 V3 (`BM1_momentum_burst_scalp`)

**Role:** Grok read-only adversarial auditor  
**Task:** task_a1f9e3767395 / dispatch ctx_4cdce61837bd  
**Inspected:**  
- `00_auto_trade/src/auto_trade/strategy/families/momentum_burst.py`  
- `00_auto_trade/src/auto_trade/scenario/blueprints/momentum_burst.py`  
- `strategy/defaults.py`, `migration_manifest.py`, `entry/trigger.py`, `entry/watcher.py`  
- `tests/auto_trade/strategy/test_momentum_burst_scalp.py`  
- `01_flow_V3/03_strategy/research.md` (BM1 section), plan item BM1  

**Constraints:** no source edits, network, runtime bot, env, orders  

## Tests

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest \
  tests/auto_trade/strategy/test_momentum_burst_scalp.py -q
# → 10 passed
```

Adversarial probes (ownership, RVOL exclude, overlay, no-chase geometry, TTL, stoch_d inertness): executed locally.

---

## Architecture (1:1)

| Layer | ID |
|---|---|
| Strategy | `BM1_momentum_burst_scalp` |
| Detectors | `bm1_m15_trend_momentum` (TREND_MOMENTUM) + `bm1_m15_volume_flow` (VOLUME_FLOW) |
| Blueprint | `BM1_MOMENTUM_BURST_SCALP_V1` |
| Migration | strategy **MIGRATED**, engine `MomentumBurst` **REWRITTEN** |
| Trigger | `(bm1_shallow_impulse_retrace, new_closed_15m_reclaims_retrace_after_source_impulse)` → `new_closed_reclaim_evaluator` |
| Invalidation | `closed_15m_breaks_impulse_origin_with_prior_atr_buffer` registered in watcher |

Required evidence = both groups; micro-anchors only from trend detector (flow is flow-only).

---

## Claim REFUTE results

### Closed-bar causality — **mostly holds**

- Shape/ATR use `prior = series[:-1]` for ATR; impulse origin from prior bars; trigger is last **closed** M15.  
- MACD hist, stochastic, ADX use full M15 window **including trigger** (confirmation on impulse bar — expected for closed impulse, not open forming-bar).  
- H1 EMA on closed H1 series.  
- No 15m silent fallback; missing series → None / config error.

**Cannot refute** “no forming-bar legacy” for the V3 path. Residual: oscillators are not fully trigger-excluded (unlike RVOL/ATR).

### Trigger-excluded RVOL — **holds**

```text
baseline_values = m15[-volume_baseline_bars-1:-1]  # momentum_burst.py:443
```

`volume_baseline_excludes_trigger: True`; median baseline; band `[rvol_min, rvol_max]` rejects low flow and climax.  
Probe: vol 150 / 550 → None; 250 → rvol 2.5.

### Formula correctness — **partial fail (accepted S1)**

| Formula | Verdict |
|---|---|
| H1 EMA fast/slow alignment | Holds |
| MACD hist zero-cross on last two closed | Holds |
| ADX + DI direction | Holds |
| Impulse shape (break origin high/low, body/range ATR, counter-wick) | Holds |
| Measured move target | Holds |
| **Stochastic %K/%D** | **REFUTED** — see F1 |

### Overlay fail-close — **holds**

`_BLOCKED_OVERLAYS = frozenset(MarketOverlay)` (`:21`); every overlay blocks both detectors. TREND-only regime.

### No chase — **holds**

Blueprint entry is **shallow retrace band** into impulse leg, not trigger close (`momentum_burst.py` blueprint `:46-61`).  
Probe long: `entry.high < trigger_close < tp`. Single leg, `add_reserve_frac=0.0`.  
Watcher requires **new** closed 15m reclaim after `not_before=impulse.confirmed_at` (test + registry).

### Long/short geometry — **holds**

Mirror shape + mirror blueprint inequalities; tests parametrize both sides; materialize RR≥1 gate.

### Identity / TTL — **holds**

- Config fingerprint over full `_Configuration.__dict__` (`:250-254`).  
- Anchor ids bind origin/trigger OHLC times + fingerprint (`:257-272`).  
- `expires_at = trigger.close_time + ttl_seconds` (default 1800); late eval after expiry → None (test 31m).  
- Param change (e.g. stop buffer) changes fingerprint and anchors.

### Exact strategy–blueprint ownership — **holds**

Defaults + scenario registry + migration `target_blueprint_id` consistent; owner check in blueprint.

### No env/order imports — **holds**

rg clean on BM1 detector/blueprint files.

---

## Ranked findings

### F1 — ACCEPTED · **S1** · Stochastic “%D” is miscomputed / `bm1_stoch_smooth_d` inert

**Where:** `momentum_burst.py:54-72`, consumed at `:372-375`

```python
# builds raw %K, smoothed %K (smooth_k), and slow = SMA(smoothed, smooth_d)
# but returns (raw, smoothed) — discards `slow` (%D)
return tuple((raw[-count + index], smoothed[-count + index]) for index in range(count))
```

Usage treats second component as `d` for cross and facts `stoch_d_*`.

**Repro:**  
- Synthetic series: returned pair last = `(rawK, smoothK)`; true `%D = SMA(smoothK, 3)` differs.  
- Fixture: change only `bm1_stoch_smooth_d` 3→5 → **identical** `stoch_k_current` / `stoch_d_current`; fingerprint changes but crossover math does not use D period.  
- Change `bm1_stoch_smooth_k` → second component changes (proves “d” is smooth-K).

**Impact:** Documented Slow Stochastic (K/D with independent D period) is **not** what runs. Cross is raw %K vs SMA(%K, smooth_k). Parameter `bm1_stoch_smooth_d` is a **dead config** (latent coupling S2 flavor, primary severity S1 for formula/label correctness).

**Fix sketch:** return `(smoothed[i], slow[i])` for slow stoch, or `(raw[i], smoothed[i])` and delete/rename smooth_d; update facts names; golden-vector tests against known K/D.

---

### F2 — ACCEPTED · **S3** · MACD/Stoch/ADX include trigger bar

**Where:** `momentum_burst.py:366-368` use full `m15` including trigger.  
**Why not S1:** closed-bar impulse confirmation is intentional; RVOL/ATR remain trigger-excluded.  
**Note:** facts claim volume exclusion explicitly; oscillators do not claim exclusion.

### F3 — ACCEPTED · **S3** · Origin band mid = last origin close

**Where:** `_anchors` origin `AnchorBand(origin_low, origin[-1].close, origin_high)` (`:279`).  
Mid is not geometric mid of range; consumers must not treat mid as range center. Blueprint uses low/high edges for amplitude, not mid.

### F4 — rejected as open bug · closed-bar / no-chase / RVOL / overlays / ownership / TTL / registry / imports

Prior REFUTE attempts failed; tests + probes support the design claims.

---

## S0 residual

**None** — no env/order path, no mainnet, no silent TF fallback, no forming-bar path in V3 BM1.

## Classification tally

| Sev | accepted | rejected (open) | uncertain |
|---|---|---|---|
| S0 | 0 | — | — |
| S1 | F1 stoch D inert / wrong series | — | — |
| S2 | 0 (F1 covers dead param) | — | — |
| S3 | F2 oscillator includes trigger; F3 origin mid | — | — |

## Recommendation

1. **Must-fix before trusting stoch gate:** implement real %K/%D return and tests proving `smooth_d` affects D; or remove `bm1_stoch_smooth_d` and document Fast stoch.  
2. Keep RVOL exclusion, no-chase blueprint, dual-evidence, overlay fail-close as-is.  
3. Optional: document which indicators include the impulse bar.

## Verdict

**BM1 V3 is largely solid on causality structure, RVOL exclusion, no-chase S6 geometry, ownership, TTL, and registries**, but **fails REFUTE on stochastic formula labeling/parameter liveness (accepted S1).** Not S0. Ship only after F1 fix or explicit Fast-stoch redesign.

---

## Re-verification — F1 fix only (2026-07-16, Grok read-only)

**Task:** task_494c7d432b6a / dispatch ctx_62d186996bfc  
**Scope:** confirm accepted F1 stochastic fix; no source edits; no regression of prior REFUTE-hold axes.

### Code under re-check

`strategy/families/momentum_burst.py` `_stochastic` now:

```python
# slow K = SMA(raw, smooth_k); slow D = SMA(slow K, smooth_d)
return tuple((smoothed[i], slow[i]) for ...)  # lines ~72-76
```

Origin source string now includes explicit mid semantics:

```text
closed_m15_pretrigger_origin:{n}_bars:mid=last_origin_close
```

(`momentum_burst.py` ~286-287)

### Confirmations

| Claim | Result | Evidence |
|---|---|---|
| Returns **slow K** and **independently smoothed slow D** | **PASS** | Unit recompute: last pair equals `(SMA(raw,3), SMA(SMA(raw,3),3))` not `(raw, SMA(raw,3))` |
| `bm1_stoch_smooth_d` is **live** | **PASS** | `_stochastic(..., d=3)` vs `d=5`: K unchanged, D changes; detector path with `smooth_d=5` on fixture alters gate outcome (detection can drop) proving D period is consumed |
| Focused BM1 tests | **PASS** | `pytest tests/auto_trade/strategy/test_momentum_burst_scalp.py -q` → **11 passed** (includes `test_bm1_stochastic_uses_live_slow_k_and_independent_d_smoothing`) |
| Origin mid semantics explicit | **PASS** | Origin `MicroAnchor.source` contains `mid=last_origin_close`; band.mid remains last origin close (not geometric mid of range) |
| Prior REFUTE-hold axes no regression | **PASS** | RVOL trigger-excluded; all overlays block; TREND-only; no-chase entry vs trigger close (long/short); low/climax RVOL None; TTL expiry None after 31m |

### F1 disposition update

| Finding | Prior | After fix |
|---|---|---|
| F1 stoch returns (rawK, smoothK); `smooth_d` inert | **accepted S1** | **closed / rejected as open** — slow K + independent D live |

### Residual (unchanged, non-F1)

- S3: MACD/stoch/ADX still include impulse (trigger) bar by design.  
- S3: origin mid = last origin close (now **documented in source string**).  
- S0: still none.

### Verdict

**F1 fix verified.** Stochastic gate is real Slow Stochastic (K=SMA(raw,k), D=SMA(K,d)); parameter `bm1_stoch_smooth_d` is live; 11 focused tests green; origin mid labeling explicit; no regression observed on prior hold axes.

