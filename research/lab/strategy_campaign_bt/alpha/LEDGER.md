# Alpha Ledger — pre-registration + outcomes (failures included)

## STATUS: INFRASTRUCTURE-ONLY — no alpha discovery claimed
2026-09-16 mid-review retrofits 1-6 implemented and tested (24 green), but no
candidate has passed the pre-registered gates through final one-shot
validation, and the holdout lock is UNCONSUMED (no manifest, no lock file).
Screening numbers in `ledger.json` are screening-only, not discoveries.
Earlier synthetic-data alpha numbers are SUPERSEDED (synthetic is test-only
evidence as of this revision; `ledger.json` now holds real-data screening).

## Mid-review 6-item checklist
1. C-E1 parity: golden master (`data/c1_golden.json` + spec fingerprint) +
   `require_parity()` at every entrypoint; mismatch blocks ALL result
   generation. NOTE: no executable production C-E1 exists (searched scope:
   repo minus research/lab; the two outside hits were byte-fragment false
   positives) — parity pins the frozen Lab spec (c_e1.py+pb01.py+params v1).
2. Real-data pipeline: frozen 15m BTC/ETH/SOL/XRP (3311 bars, common
   contiguous window, sha-pinned manifest, hash-verified on load) is the
   default input; `generate_bars()` remains for unit/integration tests only;
   evidence grades enforced (`alpha/evidence.py`).
3. Holdout hard lock: run.py/run_alpha.py/pipeline never execute or name the
   held-out tail; one-shot `run_final.py` only after manifest freeze
   (candidate+params+code+dataset hashes); second run or drift refuses.
4. E2E pipeline: `alpha/pipeline.py` wires parity->inputs->oracle->map->
   candidates->screening->additive(screening-only)+portfolio->ledger.json.
5. Shared-capital sim: `experiments/portfolio.py` (shared cash, simultaneous
   slots, exposure-count cap, per-asset conflict rule, per-bar equity);
   single-slot parity vs baseline E0 exact (15/15 trades, EV/fees to 1e-6).
   LIMIT: fixed qty=1.0 (E0-equivalence), no margin model.
6. Safety tests: `tests/test_alpha_safety.py` (9) + `tests/test_c1_parity.py`
   (2): oracle isolation, lock single-use/drift, parity golden+tripwire+
   portfolio equivalence, prereg freeze, determinism, synthetic ban.

## Fences (binding)
- C-E1 (`adapters/c_e1.py`, `config.py::CE1FrozenParams`, `playbooks/pb01.py`) is
  FROZEN. No param change, no signal change, no retune on any result.
- `alpha/oracle.py` is diagnostic only: perfect-foresight variants rank research
  priority. Oracle output never enters signals, sizing, or tuning.
- HOLDOUT: one evaluation per candidate, at the final ladder step. No iteration.

## Prior failure causes reused (closest records found; no dedicated prior
## Lab SAT/corr alpha-search record exists in the searched scope)
- SAT-side (acceptance evidence): `01_flow_V3/PLAN.md` S05 — acceptance harness
  produced 13 ungenerated + INCONCLUSIVE A/B, zero significant passes.
  Lesson: pre-register gates, single untouched look, never over-read small-n.
- corr-side (combination): S07 `risk/joint_allocation` — joint L2 increment vs
  arithmetic flow mismatch led to withdrawal of the joint claim.
  Lesson: validate STANDALONE -> CORE-COMBINE explicitly with measured rho;
  additivity is an assumption to state, never a default.

## Candidates (frozen v1)
| ID | name | mechanism vs C-E1 | pre-registered verdict rule |
|----|------|-------------------|-----------------------------|
| A1 | sweep-fade | fade confirmed-extreme sweep+reclaim (C-E1 rides continuation) | PASS iff TV-EV>0, \|rho\|<0.4, 2x-cost EV>0, HOLDOUT EV>0 |
| A2 | squeeze-break | contraction->expansion break (trigger=volatility, not pullback) | same |
| A3 | shock-fade | fade SHOCK close only (regime-disjoint from C-E1) | same |
| A4 | anti-c1-probe | fade every C-E1 signal — DIAGNOSTIC PROBE, not an alpha claim | always DIAGNOSTIC |

10x/1000% is a research direction, not a pass criterion.

## Outcomes
See `ledger.json` (written by `run_alpha.py`). Every candidate row stays here
whether PASS, FAIL, or DIAGNOSTIC, with cause.

### 2026-09-16 run (bars=2000, seed=7, H=20, 15m-bar CAGR assumption)
Ceiling ranking (uplift vs BASE +143.54): sizing +375.20 > side +296.55 >
exit +259.79 > entry +181.40 > filtering +154.44 > regime +0.00.
| ID | TV-E0 EV | rho | 2x-cost | HOLDOUT (1 look) | verdict | cause |
|----|----------|-----|---------|------------------|---------|-------|
| A1 sweep-fade | +9.37 (n=18) | +0.015 | -1.38 | -6.74 (n=3) | FAIL | cost-fragile + holdout negative; E1+ PM collapses it (+6.1->-15.3) |
| A2 squeeze-break | -1.95 (n=14) | +0.337 | -3.96 | +5.12 (n=1, unused) | FAIL | gate (a) TV-EV<=0; holdout n=1 not evidence |
| A3 shock-fade | -9.99 (n=12, wr 0.00) | -0.001 | -11.32 | -0.64 (n=1) | FAIL | thesis refuted on harness |
| A4 anti-c1-probe | +8.18 (TV) | -0.248 | +6.26 | -6.67 (n=2) | DIAGNOSTIC | fade-C1 works TV, fails holdout: C-E1 sign unstable, no tradeable conclusion |
C-E1 TV-E0 reference: -11.88 (n=16). No candidate passed; no parameter was
changed in response (single pass, no re-optimisation).
