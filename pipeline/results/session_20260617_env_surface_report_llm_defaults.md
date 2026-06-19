# Session Result: Env Surface Report and LLM Default-On Absorption

Date: 2026-06-17 KST

## Scope

- Added an env surface report/registry to `engine.infra.ops.crypto_env_governance`.
- Used that report to remove approved `.env` false overrides for LLM entry/exit sanity checks.
- Did not change API keys, tokens, provider URLs, model names, broker routes, risk gates, order submit, mainnet policy, or runtime process.

## Files Changed

- `engine/infra/ops/crypto_env_governance.py`
- `tests/test_crypto_env_governance.py`
- `.env`
- `docs/superpowers/plans/2026-06-16-system-cleanup.md`

## Implementation

- Added `EnvKeyUsage` and `EnvSurfaceEntry`.
- Added `collect_crypto_env_usages_from_text(...)` and `collect_crypto_env_usages(...)`.
- Added `build_env_surface_report(...)`.
- The report buckets keys as `operator_knob`, `system_default`, `removal_candidate`, or `review_required`.
- Scanner supports literal `CRYPTO_*` reads through:
  - `os.getenv(...)`
  - `os.environ.get(...)`
  - `_env_flag(...)`
  - `_env_bool(...)`
  - `_env_int(...)`
  - `_env_float(...)`
  - `_truthy_env(...)`

## Env Edits

Removed from `.env`:

- `CRYPTO_LLM_ENTRY_PC_ENABLED=0`
- `CRYPTO_LLM_EXIT_SANITY_ENABLED=0`

Reason:

- Both code paths already default ON.
- Entry LLM sanity is fire-and-forget and does not block order submission.
- Exit LLM sanity already has tests for one-cycle defer, disabled behavior, fallback, and failure.

Left unchanged:

- `CRYPTO_ORPHAN_AUTO_CLOSE=0`: ledger repair semantics, review-required.
- `CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED=0`: data-gated by Phase board, review-required.

## Evidence

- RED: new scanner/report tests first failed with missing `build_env_surface_report` / `collect_crypto_env_usages_from_text`.
- RED: `_truthy_env("CRYPTO_ORPHAN_AUTO_CLOSE")` was initially missed by the scanner and then fixed.
- Active report after `.env` edit:
  - `CRYPTO_LLM_ENTRY_PC_ENABLED`: not in env, bucket `system_default`, default state `true`.
  - `CRYPTO_LLM_EXIT_SANITY_ENABLED`: not in env, bucket `system_default`, default state `true`.
  - `CRYPTO_ORPHAN_AUTO_CLOSE`: in env, bucket `review_required`, usage count 1.
  - `CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED`: in env, bucket `review_required`.
  - Remaining false-like crypto keys: `CRYPTO_ORPHAN_AUTO_CLOSE`, `CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED`.

## Verification

Passed:

- `python3 -m pytest tests/test_crypto_env_governance.py::test_env_governance_scans_crypto_env_usage_defaults tests/test_crypto_env_governance.py::test_env_surface_report_classifies_operator_system_and_review_candidates tests/test_crypto_env_governance.py::test_active_env_has_no_disallowed_crypto_toggles -q`
- `python3 -m pytest tests/test_crypto_env_governance.py tests/test_llm_executor_integration.py tests/test_llm_exit_sanity_integration.py tests/test_llm_async_check.py -q`
- `python3 -m py_compile engine/infra/ops/crypto_env_governance.py tests/test_crypto_env_governance.py utils/llm_async_check.py engine/execute/execution/position_monitor.py engine/execute/execution/executor.py`

## Safety

- `.env` edit was owner-approved in this session.
- `.env` was not staged because it contains secrets.
- No mainnet/live order capability was added.
- No risk/kill/duplicate guard bypass was added.

## Rollback

- Re-add `CRYPTO_LLM_ENTRY_PC_ENABLED=0` and `CRYPTO_LLM_EXIT_SANITY_ENABLED=0` to `.env`, then restart the bot.
- Revert code/test/doc changes for the env report registry if needed.
