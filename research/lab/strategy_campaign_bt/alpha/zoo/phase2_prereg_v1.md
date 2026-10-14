# Phase 2 Preregistration v1 — SUBMITTED, awaiting approval (NOT effective)

- Status: submitted 2026-09-16. No execution under this document until
  representative approval. No strategy/parameter search before approval.
- Supersedes: `phase2_protocol_draft.md` (kept as history, not edited).
- Phase-1 verdicts UNCHANGED (Z1 WEAK, Z2 DEAD, Z3 DEAD, Z4 WEAK, Z5 WEAK);
  provenance linked in §0. Exposed data is never final evidence; FINAL OOS
  stays locked until the Phase-2 freeze + one-shot lock.

## §0. Evidence incorporated (read-only; nothing here is modified)
| # | evidence | pointer |
|---|---|---|
| E1 | R2 delivery commit | branch `data/kraken-ingest-20260916`, commit `2144d129` ("no strategy", tracked-file edits 0 per session record) |
| E2 | RAW archive identity | `research/lab/Kraken_OHLCVT.zip`, SHA256 `e6ab4a3d…b758d`, 12027 members, untouched (session §3 + `test_archive_is_never_modified`) |
| E3 | 14 integrity gates | `tests/test_kraken_integrity.py`, 14 passed (session + independently re-run 2026-09-16: full lab suite **45 passed**) |
| E4 | coverage/provenance | `data/kraken/{manifest,inventory,comparison}.json`, session `pipeline/results/session_20260916_kraken_ingest.md` §§4–6 |
| E5 | transform pin | `TRANSFORM_VERSION = kraken-resample-v1`; resample rule o=first/h=max/l=min/c=last/v=sum, UTC flooring |
| E6 | fences (tested) | MTF close-gate (`kraken_mtf.py`), capability fence (`kraken_eras.py`), no-stitch assertion (`kraken_compare.py`, test + runtime) |
| E7 | Phase-1 provenance | FREEZE.md digest `ba2483d3…`, zoo prereg hash `6332b588…`, dataset `6dc28f2b…` |
| E8 | cost profile (frozen, referenced not changed) | Lab `CostConfig`: fee 5 bps/side, slippage 2 bps/side |

## §1. Era × timeframe eligibility (fixed)
Eras (R2 `MODERN_SPOT_CUTOFF_TS = 2020-01-01`, naming convention per R2):
- ERA-A ancient spot research: 2013-10-06..2019-12-31.
- ERA-M modern spot research: 2020-01-01..2025-03-26.
- QUARANTINE (excluded both sides): 2025-03-27..2025-03-31.
- FINAL OOS (locked, §8): 2025-04-01..2025-09-30.

Eligible TFs (native only; resampled 3m/120m/360m EXCLUDED to avoid
transform-stacked evidence):
- 15m native — primary signal TF, all eras (continuity with Phase 1).
- 240m native — regime-agreement dimension ONLY where it exists
  (2024-01-01..2025-09-30, all four assets, 3 venue gaps recorded in R2).
  Pre-2024, regime = 15m-derived stages (Phase-1 definition, unchanged);
  the definition break is era-tagged and Matrix rows are never pooled across
  it without the tag.
- 1D native — era-context/diagnostics only, never a trigger.
- 1m/5m/30m/720m — EXCLUDED from Phase 2 (ancient missingness, noise, and
  30m's 2024-only window would silently truncate history).

Eligibility matrix (✗ = ineligible, no evaluation):
| era | 15m trigger | 240m regime | 1D context |
|---|---|---|---|
| ERA-A (2013–2019, BTC/ETH/XRP; SOL absent) | ✓ | ✗ (does not exist) | ✓ |
| ERA-M1 (2020–2023, all four) | ✓ | ✗ (does not exist) | ✓ |
| ERA-M2 (2024-01-01–2025-03-26) | ✓ | ✓ (close-gated) | ✓ |
| FINAL OOS (2025-04–09) | locked | locked | locked |

## §2. Ancient low-TF missingness principle (no imputation, ever)
R2实测: 1m missing 17–35% (XBT 1m 28%, 2014 fill 2.3%); 15m missing 0.4–15.7%
(XBT 15m 15.7% concentrated pre-2020); venue 4h gaps shared venue-wide.
- Missing native bars are ABSENT, never forward-filled/interpolated/imputed.
- Indicator warmup crossing a gap RESTARTS: entries require the last K bars
  contiguous, K = the candidate's longest lookback (Z1:40, Z2:80, Z3:60,
  Z4:20, Z5:20). Evaluation over gap windows is skipped and the skip count
  is recorded per (candidate, era).
- No new entries while the required regime TF is unavailable
  (MTFView returns None → fail-closed, tested in R2).
- 240m's 3 shared venue gaps + 15m gaps inside research windows are carried
  from `manifest.json`/`inventory.json`, never patched.
- Effective coverage AFTER this rule is computed at runtime and reported;
  it is not pre-declared (declaring it now without running would be a guess).

## §3. Candidate family / hypothesis budget (max 7, one config each)
Carried unchanged (hypotheses, params, invalidation frozen; provenance §0-E7):
Z1 donchian40-break, Z2 squeeze5-break20, Z3 range60-edge-fade, Z4 btc-lead3,
Z5 exhaustion-reversal. Engine contract unchanged (E0-equivalent:
2ATR stop / 2R target / anchor invalidation / 50-bar cooldown / qty 1.0).
- Z2/Z3 (DEAD) re-enter ONLY with a new minimal mechanism story, never a
  parameter resurrection; that consumes the new-family budget.
- NEW budget: max 2 families, 1 candidate each, minimal hypothesis +
  preregistered params/invalidation, no indicator/parameter brute force.
- Total primary tests: ≤7 (5 carried + ≤2 new). No spares, no substitutions
  after the first run.

## §4. Multiple-testing budget (fixed before any run)
- 7 primary hypotheses max (one per candidate): TEST solo-portfolio EV > 0.
- Uncertainty: circular block bootstrap on TEST trade PnL, block = 672 15m
  bars (1 week), B = 2000, seed 20260916; one-sided 95% CI must exclude 0.
- Family-wise control: Holm over ≤7 primary tests at α = 0.05; raw +
  adjusted values both reported for all 7 (no cherry-picking, no spares).
- Phase-1 verdict rule is KEPT and extended (all must hold; 1000% never a
  criterion): TEST EV>0 AND bootstrap CI excludes 0 AND Holm-adjusted pass
  AND max|rho vs C-E1|<0.4 AND pooled-TV 2x-cost EV>0 AND total trades≥20
  AND no regime owns >80% |EV| (era-tagged definition, §1).
- Combos keep the Phase-1 rule (|rho|<0.3, both TEST EV>0, single pass).

## §5. Asset availability / valid_from (canonical USD pairs ONLY)
R2 `CANONICAL_PAIRS`; USDT-quote pairs exist but are EXCLUDED (thinner early
history, quote differs — mixing quotes is a stitching-equivalent error).
No Kraken↔store stitching (R2 no-stitch assertion reused as-is).
| asset | pair | valid_from | valid_to | note |
|---|---|---|---|---|
| BTC | XBTUSD | 2013-10-06 | 2025-12-31 | 15m 15.7% missing (ancient-concentrated) |
| ETH | ETHUSD | 2015-08-07 | 2025-12-31 | 15m 7.0% missing |
| XRP | XRPUSD | 2017-05-18 | 2025-12-31 | 15m 0.8% missing; 1D gaps 2018-01-12, 2022-05-11/12 (context only) |
| SOL | SOLUSD | 2021-06-17 | 2025-12-31 | ERA-M only; absent from ERA-A (not zero-filled) |
Regime TF 240m native valid 2024-01-01..2025-09-30 all four (3 shared gaps).
Assets join only at/after valid_from; pre-history is absent, never padded.

## §6. Spot-only capability constraints (fence-enforced, tested)
Archive is spot-only (`INSTRUMENT = "spot"`). `require_capability` blocks
funding / open_interest / liquidation / basis / perp_signal on kraken/spot
at EVERY timestamp (R2 tests both directions). Phase-2 strategies are
price+volume only. Any derivatives feature needs a separate pinned source
with real valid_from — out of scope for this prereg, no placeholder hooks.

## §7. Cost / execution profile (frozen, identical to Phase 1)
- Costs: fee 5 bps/side + slippage 2 bps/side (§0-E8), applied uniformly;
  sensitivity 1x/2x/5x + analytic breakeven multiple, same as Phase 1.
- Execution: 15m CLOSE fills (stated limitation — no 1m fill/queue/maker
  modeling; comparability with Phase 1 outweighs realism here, recorded).
- Quote currency USD; costs computed in quote like-for-like across assets.

## §8. TRAIN / VAL / TEST and FINAL OOS isolation (mechanical)
- Research region = ERA-A + ERA-M as bounded in §1 (ends 2025-03-26).
- Within EACH era, time-ordered TRAIN 60% / VAL 20% / TEST 20% with 5-day
  embargo gaps; splits computed per-era calendar, never pooled across the
  2020-01-01 boundary for gate evaluation. Primary verdict on pooled
  research TEST; per-era TEST tables mandatory disclosure + era-consistency
  flag (same EV sign both eras = consistent; mismatch flagged, not fatal —
  fatal gates are §4 only).
- FINAL OOS 2025-04-01..2025-09-30: opened ONCE, after a separate Phase-2
  freeze (new manifest: code hash + THIS prereg hash + per-dataset
  DatasetIdentity hashes) under the existing one-shot lock. No reads, no
  peeks, no distribution checks before — enforced by lock + test.
- EXPOSED data (frozen store 15m CSVs + exposed holdout tail, dataset
  `6dc28f2b…`) is EXCLUDED from Phase-2 evidence entirely — not as extra
  TEST, not as sanity check, not as calibration.

## §9. Stopping rule (no peeking, no re-runs)
Evaluation stops after: all ≤7 candidates evaluated ONCE through TEST +
combo rule applied + Matrix written. No early stopping for good results
(FINAL OOS is unopened anyway). No re-runs except a blocking infrastructure
failure (parity/manifest/lock/integrity trip) handled as a documented
erratum with the bug-fix precedent of Phase-1 run-1→run-2 (code fix only,
never params/gates), then exactly one clean re-run. A second failure
freezes Phase 2 as INCONCLUSIVE pending review — never a third run.

## §10. Effectivity and prohibitions
- Effective ONLY on representative approval of THIS file (version
  `phase2-prereg-v1`, hash to be recorded at approval — computed over this
  file's bytes, stored in the Phase-2 freeze manifest).
- Until approval: no candidate code, no search, no runs under §§1–9.
- C-E1 stays frozen + parity-gated; production C-E1 parity remains OPEN
  (per FREEZE.md), so C-E1-relative claims stay provisional.
- This prereg changes no Phase-1 verdict, gate, or number.
