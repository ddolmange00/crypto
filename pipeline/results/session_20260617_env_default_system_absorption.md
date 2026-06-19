# Session Result: Env Default-System Absorption Sweep

Date: 2026-06-17 KST

## Scope

- Promoted already-enabled `.env` feature values into code defaults.
- Removed active `.env` override lines for those promoted values.
- Kept broker route, mainnet block, order submit path, risk-gated executor path, and runtime process unchanged.

## Implementation

- Added `DEFAULT_SYSTEM_ENV_VALUES` to `engine/infra/ops/crypto_env_governance.py`.
- Made optional signal-engine registry default ON in `engine/infra/ops/crypto_optional_engines.py`.
- Updated scanner coverage for optional engine specs, `_flag_on(...)`, and constant-based native disaster stop reads.
- Promoted active defaults across execution, risk, signal, AI, scanner, review, and monitor modules.
- Updated tests from old default-OFF assumptions to explicit OFF rollback checks.
- Removed active `.env` feature overrides; `CRYPTO_*` false-like active env keys now report as an empty list.

## Verification

Passed:

- `python3 -m pytest tests/test_crypto_env_governance.py::test_default_system_values_are_code_defaults_not_env_overrides -q`
- `python3 -m pytest tests/test_crypto_env_governance.py tests/test_b1_b2_b3_runtime_registration.py tests/test_imp061_breakeven_r.py tests/test_dynamic_tp_reanchor.py tests/test_imp290_fill_grace.py tests/test_promotion_trend_gate.py tests/test_regime_engine_gate.py tests/test_d8_regime_limits.py tests/test_imp_a2_limit_and_native_protection.py tests/test_news_integration.py tests/test_imp_b1_keltner_rsi_signal.py tests/test_imp_b2_alma_stoch_signal.py tests/test_imp_b3_liquidity_gap_signal.py -q`
- `python3 -m pytest tests/test_crypto_env_governance.py tests/test_singleton_guard_and_orphan_closer.py tests/test_weapon_weights_store.py -q`
- `python3 -m py_compile engine/infra/ops/crypto_env_governance.py engine/learn/review/orphan_closer.py engine/learn/ai_native/weapon_weights_store.py tests/test_singleton_guard_and_orphan_closer.py tests/test_weapon_weights_store.py`

## Remaining Surface

- Active `.env` false-like `CRYPTO_*` keys: `[]`.
- Remaining code default-off report items are not active `.env` overrides. They are separate implementation candidates
  such as dry-run/shadow LLM modes, cross-engine filter, ladder execution, slippage walk, maker entry, and live drawdown
  monitor. Those need wiring/default decisions in their own slices because they are not just `.env` cleanup.

## Rollback

- Set the specific absorbed `CRYPTO_*` key to `0`/`off` in `.env` and restart. This is a temporary rollback path only.
