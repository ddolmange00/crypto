# Alpha Zoo Ledger — Phase 1 (permanent record, incl. DEAD/WHY)

## STATUS: FROZEN — NO DISCOVERY / PROVISIONAL (2026-09-16, see FREEZE.md)
Freeze digest `ba2483d3…`. Binding: no new untouched OOS; Z1/Z4/Z5
disqualified from consuming final OOS on current evidence; no tuning; no
gate/verdict edits. Phase-2 protocol exists as DRAFT only
(phase2_protocol_draft.md) pending the multi-era integrity gate (G1–G5).

## Prior status (superseded by freeze above, preserved for history)
RESEARCH/PROVISIONAL screening record follows unchanged.
C-E1 production parity + multi-regime dataset are NOT ready, so every number
below is screening-grade only. The exposed HOLDOUT is never used as evidence;
the new untouched OOS stays closed until Phase-1 candidates + portfolio rules
freeze. C-E1 is untouched (frozen spec, parity-gated).

## Preregistration (zoo-phase1-v1, frozen — params hash in ledger_zoo.json)
| ID | family | candidate | hypothesis (minimal) | frozen params | invalidation |
|----|--------|-----------|----------------------|---------------|--------------|
| Z1 | Trend/Momentum | donchian40-break | close beyond 40-bar extreme close extends on trapped counter-trend stops; no pullback precondition (vs C-E1 resume) | lookback=40 | opposite 20-bar extreme (anchor) |
| Z2 | Breakout/Vol-Expansion | squeeze5-break20 | >=5-bar squeeze (20-bar range < 0.5x median-60) then 20-bar break expands further | look=20, med_win=60, ratio=0.5, min_squeeze=5 | squeeze midpoint (anchor) |
| Z3 | Mean-Reversion/Exhaustion | range60-edge-fade | quiet 60-bar range (no fresh extreme 20 bars): first edge touch + reclaim fades to balance | range_win=60, quiet_win=20 | close beyond edge+eps |
| Z4 | Cross-Asset Lead-Lag/RS | btc-lead3 | BTC 20-bar extreme close unconfirmed same-bar by ETH/SOL/XRP → enter lagger in BTC direction (same-ts closed bars) | leader=BTCUSDT, lead_look=20, max_lag=3 | lagger's own opposite 20-bar extreme (BTC-reversal approximation — limitation) |
| Z5 | Crash/Recovery | exhaustion-reversal | SHOCK bar with range > 2.5x median-20 range = exhaustion → fade close | med_win=20, range_mult=2.5 | shock extreme (anchor) |

Common engine (comparability): E0-equivalent — 2ATR stop, 2R target, anchor
invalidation, 50-bar cooldown, qty 1.0. No brute force: single declared
setting each. Verdict rule — ALIVE iff TEST solo EV>0 AND max|rho_C1|<0.4 AND
pooled-TV 2x EV>0 AND total trades>=20 AND no regime owns >80% |EV|; WEAK iff
3/5; else DEAD+WHY. 1000% is a direction, never a criterion.

## Outcomes (Phase 1 run — filled by run_zoo.py)
_machine rows: `ledger_zoo.json` (`candidates.*.verdict`, `portfolio`, `combos`).
_human summary below is a copy of verdict labels only (numbers live in JSON)._

| ID | verdict | WHY (failing gates) |
|----|---------|---------------------|
| Z1 donchian40-break | WEAK | test_ev_pos (pooled TEST −706.24, n=35, PF 0.685); cost2x_pos (pooled-TV 2x <0). Independence OK (max\|rho_C1\| 0.081, overlap≤4 same-side). |
| Z2 squeeze5-break20 | DEAD | test_ev_pos (TEST n=0 everywhere); cost2x_pos; min_sample (total<20). Squeeze+break fired only on BTC TV (EV −191) — trigger too rare in this window. |
| Z3 range60-edge-fade | DEAD | test_ev_pos (pooled TEST −1491.85, PF 0.0 — no positive TEST trade); cost2x_pos; regime_robust (BTC TEST 100% WEAKENING). |
| Z4 btc-lead3 | WEAK | test_ev_pos (pooled TEST −127.27, PF 0.027); cost2x_pos. Independence OK (max\|rho\| 0.176); regime-robust; n=22. Lag signal exists, edge absent. |
| Z5 exhaustion-reversal | WEAK | regime_robust ONLY failure (single-regime SHOCK 1.0 + TEST n=3, EV +103.71, PF inf). Thin-evidence WEAK, not a discovery — needs frozen OOS. |

Bug-fix note (implementation errors vs prereg intent, documented not tuned):
2026-09-16 run 1 used global bar_idx as positional index in regime tables and
tail buckets on TEST slices → empty regimes (vacuous robust pass) and zero
tails. Fixed idx→position mapping in `validate.regime_table` (identity on
zero-based slices, so prior TV results unchanged) and TEST-slice translation
in tail buckets. Run 1 verdicts Z3-WEAK/Z5-ALIVE were artefacts; corrected
above in run 2. No params, gates, or signals changed.

## Combos (distinct PnL sources)
Rule: pair |rho|<0.3 on TV pooled series AND both TEST solo EV>0; ranked by
combined TEST portfolio EV, single pass. See `ledger_zoo.json` → `combos`.
Phase-1 result: NO pair qualifies (only Z5 has TEST EV>0; its partners Z1–Z4
and C1 all fail TEST EV>0). Nothing to combine — recorded, not forced.
