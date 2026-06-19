# Session Result: P2 Grade/Threshold Neutralization

Date: 2026-06-17 KST

## Scope

- Executed P2 from `docs/architecture/ARCHITECTURE_MAP_2026-06-17.md`.
- Goal: move grade/threshold ownership out of `engine.decide.signal` into neutral `engine.decide.grade`, while keeping legacy imports working.
- Runtime boundary unchanged: no broker route, mainnet, order submit, kill switch, `.env`, or position-management path changes.

## Implementation

- Added neutral modules:
  - `engine/decide/grade/grade.py`
  - `engine/decide/grade/threshold_resolver.py`
  - `engine/decide/grade/engine_params_store.py`
- Converted legacy modules into wrappers:
  - `engine/decide/signal/grade.py`
  - `engine/decide/signal/threshold_resolver.py`
  - `engine/decide/signal/engine_params_store.py`
- Updated P2 reverse imports:
  - `engine/risk/risk/leverage_policy.py`
  - `engine/risk/risk/tp_policy.py`
  - `engine/risk/risk/risk_engine.py`
  - `engine/infra/policy/tier_policy_resolver.py`
- Added `tests/test_grade_threshold_contract.py` for neutral contract exports, legacy wrapper parity, current default-ON rollback contract, and risk/policy import direction.

## Verification

Passed:

- `python3 -m pytest tests/test_grade_threshold_contract.py -q`
- `python3 -m pytest tests/test_grade_threshold_contract.py tests/test_leverage_policy.py tests/test_tp_policy.py tests/test_imp075_threshold_resolver.py tests/test_engine_params_store.py tests/test_funding_extreme_dynamic.py tests/test_vol_state.py tests/test_exit_vol_partial.py tests/test_exit_vol_maxhold.py tests/test_exit_vol_chandelier.py tests/test_imp012_grade_sizing.py -q`
- `python3 -m pytest tests/test_grade_threshold_contract.py tests/test_imp075_threshold_resolver.py tests/test_funding_extreme_dynamic.py tests/test_vol_state.py -q`
- `python3 -m py_compile engine/decide/grade/grade.py engine/decide/grade/threshold_resolver.py engine/decide/grade/engine_params_store.py engine/decide/signal/grade.py engine/decide/signal/threshold_resolver.py engine/decide/signal/engine_params_store.py engine/risk/risk/leverage_policy.py engine/risk/risk/tp_policy.py engine/risk/risk/risk_engine.py engine/infra/policy/tier_policy_resolver.py tests/test_grade_threshold_contract.py`
- `rg -n "from engine\\.signal\\.(grade|threshold_resolver|tier_classifier)|import engine\\.signal\\.(grade|threshold_resolver|tier_classifier)" engine/risk/risk engine/infra/policy -g '*.py'` returned no matches.
- `rg -n "engine\\.signal\\.(engine_params_store|tier_classifier|threshold_resolver)" engine/decide/grade -g '*.py'` returned no matches.
- `python3 -c 'import bot, main'`
- `python3 scripts/safety_invariant_check.py --paths engine/decide/grade/grade.py engine/decide/grade/threshold_resolver.py engine/decide/grade/engine_params_store.py engine/decide/signal/grade.py engine/decide/signal/threshold_resolver.py engine/decide/signal/engine_params_store.py engine/risk/risk/leverage_policy.py engine/risk/risk/tp_policy.py engine/risk/risk/risk_engine.py engine/infra/policy/tier_policy_resolver.py tests/test_grade_threshold_contract.py`
- `python3 -m pytest tests/ -q`

## Codex Review

- Initial Codex safety review found S1 concerns about `CRYPTO_VOL_STATE_ENABLED` and `CRYPTO_FUNDING_EXTREME_DYNAMIC_ENABLED` default ON versus `HEAD`.
- Cross-check showed the current worktree contract already expects default ON through `tests/test_funding_extreme_dynamic.py` and `engine/infra/ops/crypto_env_governance.py`.
- Follow-up Codex review result: S0 count 0, S1 count 0, accepted findings none, uncertain findings none.
- Rejected finding: default ON is not a P2 regression under the current worktree contract.

## Notes

- P2 removed the grade/threshold/tier-specific `risk/policy -> signal` reverse imports.
- It did not claim all `risk -> signal` imports are gone; `engine/risk/risk/stop_floor.py` still has the separate existing `engine.decide.signal.sl_basis_registry` dependency.
- Rollback: revert this P2 diff; legacy wrappers are thin pass-throughs and do not require `.env` changes.
