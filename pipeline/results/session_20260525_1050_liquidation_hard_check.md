# Session Result — Liquidation Hard Check Sign Normalization

1. Work goal:
- Correct the Phase 2-D liquidation hard check so `alt_gate` uses the signed `MarketSnapshot.liquidation_usdt` policy consistently.

2. Files inspected:
- `pipeline/improvements/PHASE_STATUS.md`
- `pipeline/improvements/REGISTRY.md`
- `pipeline/results/session_20260525_1042_phase_2d_small_alt_hard_gate.md`
- `engine/decide/signal/alt_gate.py`
- `engine/observe/scanner/market_data.py`
- `engine/decide/signal/alt_specific/alt_score.py`
- `tests/test_alt_gate.py`
- `tests/test_phase_2d_small_alt_hard_gate.py`
- `tests/test_imp062_liquidation_estimate.py`

3. Changed files:
- `engine/decide/signal/alt_gate.py`
- `tests/test_alt_gate.py`
- `tests/test_phase_2d_small_alt_hard_gate.py`
- `pipeline/results/session_20260525_1050_liquidation_hard_check.md`

4. Summary:
- Researcher pass verified that `engine/observe/scanner/market_data.py` already maps liquidation direction into a signed value: positive means long liquidation, negative means short liquidation.
- Found a root-cause mismatch: `_derive_liquidation_signal()` ignored the sign and derived direction from `long_short_ratio`, so a signed short liquidation could be misread as long liquidation when `long_short_ratio >= 1.0`.
- Coder pass changed `_derive_liquidation_signal()` to trust the signed `liquidation_usdt` value first and return `neutral` only for zero, missing, or invalid values.
- Updated the Phase 2-D hard-gate comment to describe the current default-on six-check gate.
- QA pass added direct sign-policy tests and a hard-gate regression case where short liquidation remains short even when `long_short_ratio` would previously have implied long liquidation.

5. Tests run and result:
- `python3 -m py_compile engine/decide/signal/alt_gate.py tests/test_alt_gate.py tests/test_phase_2d_small_alt_hard_gate.py tests/test_imp062_liquidation_estimate.py` — PASS
- `python3 -m pytest tests/test_alt_gate.py tests/test_phase_2d_small_alt_hard_gate.py tests/test_imp062_liquidation_estimate.py -q` — 55 collected tests, PASS
- `python3 -m pytest tests/test_phase_2d_small_alt_hard_gate.py tests/test_alt_gate.py tests/test_imp056_058.py tests/test_tier_policy_resolver.py tests/test_imp062_liquidation_estimate.py -q` — 76 collected tests, PASS
- `python3 scripts/safety_invariant_check.py --paths engine/decide/signal/alt_gate.py tests/test_alt_gate.py tests/test_phase_2d_small_alt_hard_gate.py tests/test_imp062_liquidation_estimate.py` — PASS
- `python3 -m pytest tests/test_command_smoke_2026_05_18.py tests/test_threshold_advisor.py tests/test_shadow_runner.py tests/test_shadow_policy_lab.py tests/test_backtest_queue.py -q` — 48 PASS
- `python3 -m pytest tests/test_signal_engines.py -q` — 15 PASS
- `python3 scripts/prompt_drift_audit.py` — PASS

6. Risk/safety checks:
- No execution path, mainnet path, order endpoint, or risk-gate bypass was added.
- Change is stricter and more deterministic inside the existing `alt_gate` signal gate only.
- Binance runtime boundary remains `binance_virtual`.
- `.env` was not edited.

7. Phase impact:
- Phase 2-D remains DONE.
- Liquidation hard check evidence is stronger: the hard gate now uses the same signed liquidation policy as the snapshot producer and IMP-062 tests.
- Phase 2-E remains the next active Phase 2 task.

8. Ideas found:
- None net-new.

9. Applied now:
- Signed liquidation direction normalization in `alt_gate`.
- Regression tests for positive long liquidation, negative short liquidation, invalid neutral handling, and small-alt short-side blocking under negative liquidation.

10. Deferred to phase:
- Phase 2-E small-alt promotion workflow.

11. Blocked items requiring 대표님 decision:
- None.
