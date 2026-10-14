# Phase 1 FREEZE — NO DISCOVERY / PROVISIONAL (2026-09-16)

This file freezes Alpha Zoo Phase 1. It is append-only from here: verdicts,
gates, and params below are immutable. Any future work opens a new phase
record; nothing here is edited in place.

## Frozen verdicts (zoo-phase1-v1, run 2 — regime/tail index bugs fixed, documented in LEDGER_ZOO.md)
| ID | verdict | WHY (failing gates) |
|----|---------|---------------------|
| Z1 donchian40-break | WEAK | TEST EV −706.24 (n=35); pooled-TV 2x <0 |
| Z2 squeeze5-break20 | DEAD | TEST n=0; pooled-TV 2x <0; total<20 |
| Z3 range60-edge-fade | DEAD | TEST EV −1491.85, PF 0.0; 2x <0; BTC 100% WEAKENING |
| Z4 btc-lead3 | WEAK | TEST EV −127.27; 2x <0 (independence + regime OK, edge absent) |
| Z5 exhaustion-reversal | WEAK | regime gate only (SHOCK 100%, TEST n=3, EV +103.71) — thin, not a discovery |
Combos: none qualified (|rho|<0.3 AND both TEST EV>0) — recorded empty, not forced.

## Binding prohibitions (effective immediately)
1. NO new untouched OOS is opened. Final-OOS lock is UNCONSUMED (verified:
   no manifest/lock files under alpha/) and stays that way.
2. Z1/Z4/Z5 are DISQUALIFIED from consuming final OOS on current evidence.
   WEAK is not a qualification.
3. NO parameter tuning. No gate redefinition. No verdict revision.
4. The exposed holdout tail is never final evidence (already locked out of
   run.py/run_alpha.py/run_zoo.py by construction + test).

## Provenance (verify with: sha256 over the listed files in order)
- prereg_hash: `6332b588fba1af3dc4591366365ee238c05024fd533d1258381b6036f97bea10`
- dataset_id (frozen 15m x4): `6dc28f2bb80ee880`
- FREEZE_DIGEST (10 files, names+bytes): `ba2483d32b701e1d4e29d29e9145d44bdce58d1cd816a2168df3db23754972ce`
- file pins: prereg.py `97d19e46a662`, families.py `aaa233566a06`,
  metrics.py `ef21a98c41f4`, runner.py `377cc5ce9bbb`, matrix.py `88d0b4b92235`,
  ledger_zoo.json `4746f40d3aa6`, LEDGER_ZOO.md `ef65568af033`,
  run_zoo.py `43dd0673c14f`, test_zoo.py `dc2c8380b7e4`,
  frozen/manifest.json `95ca04683e04`
- suite at freeze: 31 passed (`tests/`, basetemp C:/pt/zoofinal).

## Data separation map (binding for Phase 2)
- EXPOSED (seen, screening-grade only): frozen 15m BTC/ETH/SOL/XRP TRAIN/VAL/
  TEST segments + the exposed holdout tail (never evidence).
- RESEARCH-ERA (future): multi-era/multi-timeframe data, usable ONLY after
  the integrity gate below completes with evidence. Must ship with its own
  pinned manifest + calendar map before any Phase-1 hypothesis touches it.
- FINAL UNTOUCHED OOS (future): opened ONCE, after Phase-2 freeze, under the
  existing one-shot lock. No reads, no peeks, no distribution checks before.

## Multi-Era/Multi-Timeframe integrity gate (pending — not observed in scope)
Searched 2026-09-16 (repo minus .git/__pycache__): the only "integrity gate"
hits are the replay loader's generic checksum tests — no research multi-era
dataset build artifacts found. Gate completion must therefore be DECLARED
with evidence, not assumed. Minimum acceptance criteria:
  G1 pinned manifest (per-era/per-TF file hashes, row counts, calendar ranges,
     gap policy, no-imputation attestation);
  G2 calendar-alignment proof across assets AND timeframes (same verification
     style as data/real_data.load_all);
  G3 PIT discipline (closed-bar availability timestamps; no revised-bar
     backfill presented as at-the-time truth);
  G4 quarantine proof (era boundaries documented; final-OOS era byte-separated
     from research eras; no shared bars);
  G5 loader hash-verifies on every load, hard-fails on mismatch.
Until G1–G5 are evidenced: WAIT. No Phase-2 runs, no peeks.

## Unfreeze conditions (all required, in order)
1. G1–G5 evidenced for the new dataset.
2. Phase-2 protocol preregistered SEPARATELY (see phase2_protocol_draft.md —
   draft only, not effective) with Phase-1 hypotheses/results carried over
   WITH provenance (this digest + prereg hash), unchanged.
3. New final-OOS era designated under the one-shot lock; exposed + research
   eras stay out of it.

## Appendix (2026-09-16): R2 delivery + Phase-2 prereg submission
- R2 evidence accepted read-only: branch `data/kraken-ingest-20260916`,
  commit `2144d129`, archive SHA256 `e6ab4a3d…b758d`, 14 integrity gates PASS
  (independently re-run here: full lab suite 45 passed), session record
  `pipeline/results/session_20260916_kraken_ingest.md`.
- Phase 2 preregistration SUBMITTED as `phase2_prereg_v1.md` (pending
  approval, not effective). No backtests run under it; no OOS opened;
  Phase-1 verdicts untouched.
