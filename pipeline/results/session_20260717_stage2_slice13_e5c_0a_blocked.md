---
type: session_result
status: blocked
date: 2026-07-17
component: 05_entry, 06_risk, 09_learn, 10_infra
tags: [flow_v3, stage2, slice13, E5c, CellKey, CalibrationStore, 0-A, lookahead]
---

# Stage 2 slice 13 — E5c CellKey/CalibrationStore 0-A stop

## Result

- Stopped before TDD RED and production-code edits because the requested numeric
  and identity authorities are not resolved by the approved design.
- No `00_auto_trade/src/auto_trade` or `tests/auto_trade` file was changed.
- No graduation producer, fill reader, CellKey primary key, or BindingTelemetry
  schema was guessed.

## 0-A blocking evidence

1. **CellKey axis conflict.** `01_flow_V3/09_learn/plan.md:172` declares a five-axis
   CellKey including liquidity while declaring the graduation key to be four axes;
   `01_flow_V3/05_entry/plan.md:197-198` uses five axes; `01_flow_V3/PLAN.md:33`
   states three axes; the slice-13 implementation brief requests four axes. A
   durable primary key cannot be selected without one authority decision.
2. **Numeric authority absent.** `01_flow_V3/09_learn/plan.md:174` gives only
   shrinkage candidates and forbids hardcoding; `:188` explicitly leaves `k`, the
   per-cell graduation threshold, and calibration-band thresholds unconfirmed.
   `01_flow_V3/09_learn/research.md:75-86` lists n_eff components but fixes no
   estimator or constants. `01_flow_V3/06_risk/research.md:222-228` likewise marks
   shrinkage values as candidate ranges for Stage-2 re-estimation and gives no
   A/B/C band boundaries.
3. **Fill-to-cell durable provenance absent.** `ShadowFillRecord` contains no
   intent, strategy, regime, or style (`infra/effect_store.py:83-98`), and
   `read_shadow_fills()` returns all rows without an `as_of` parameter
   (`:1153-1176`). The store itself requires `observed_at <= watermark` before
   learning reuse (`:199-201`, `:1589-1590`). Persisted order facts carry
   scenario/leg/symbol/side but no CellKey (`:265-280`).
4. **Regime causal authority incomplete.** The typed enum exists at
   `observe/models.py:56-60`, but `MarketConditionSet.entered_at` is not checked
   against snapshot capture time (`:74-87`). The builder receives a prebuilt
   condition set (`observe/builder.py:21-31,145-154`); no inspected V3 production
   producer closes the causal boundary.
5. **Style authority incomplete.** Style is a string across StrategySpec,
   StrategyOpinion, ScenarioCandidate, EntryIntent, and EdgeEstimate. The current
   risk check compares only edge style to intent style (`risk/engine.py:65-80`), so
   matching forged strings remain possible. The existing test covers mismatch
   only (`tests/auto_trade/risk/test_engine.py:245-257`).
6. **Deny telemetry path absent in inspected scope.** Denies are ephemeral
   `RiskDecision` values (`risk/engine.py:29-30`); the entry preparation service
   returns denied decisions without persisting them (`app/entry_service.py:75-90`).
   Approved decisions alone carry `arming_state` and `constraint_bindings`.

## Required authority decisions before RED

- Fix the canonical CellKey and graduation primary-key axes.
- Approve explicit values or a required injected config contract for shrinkage
  `k`, graduation `minimum_n_eff`, and deterministic A/B/C band boundaries.
- Fix the exact n_eff estimator and correlation/concurrency input contract.
- Define and persist the intent-to-CellKey binding used to join slice-11 fills,
  including the authoritative point-in-time regime source.
- Define the append-only BindingTelemetry schema/port for both deny and approval
  decisions.

## Read-only roles

- `researcher`: 09/05/PLAN formula, threshold, axis, and graduation-contract audit.
- `researcher/safety-auditor`: resolver, enum, fill/watermark, risk binding, and
  BindingTelemetry producer/consumer audit with lookahead/style-forgery REFUTE.
- Both independently returned the same implementation-STOP verdict; the lead
  rechecked every accepted finding in the cited files.

## Verification of the unmodified baseline

- `PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q` — EXIT 0;
  emitted the urllib3 LibreSSL warning followed by a 100% progress line.
- `PYTHONPYCACHEPREFIX=/tmp/crypto-pycache python3 -m compileall -q 00_auto_trade/src/auto_trade`
  — EXIT 0, no output.
- `python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra`
  — EXIT 0, `safety invariant check: PASS`.

## Phase impact

- E5c remains unresolved; R4 consumers remain as implemented by slice 10, but the
  CellKey/graduation producer is not claimed complete.
- No runtime, collector, network, mainnet, env, execute/claim logic, `weapons/`,
  `trade/`, or `bot_app/` change was made. No git commit was created.
