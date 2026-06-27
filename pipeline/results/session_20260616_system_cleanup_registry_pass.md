## Work goal

대표님 지시: 새 기능을 더 얹기 전에 기존 파일, 알고리즘 연결성, env 토글, 불필요 파일을 정리한다. 합칠 것은 합치고, 지울 것은 증거 기반 후보로 분리하고, 보완할 것은 보완한다.

## Files inspected

- `project_brain/CHARTER.md`, `project_brain/MISSION.md`, `project_brain/AUTHORITY.md`, `project_brain/state/STATUS.md`
- `project_brain/state/JOURNAL/2026-06-07_dashboard_overhaul.md`
- `pipeline/SESSION_EXECUTION_FLOW.md`
- `pipeline/improvements/PHASE_STATUS.md`
- `project_brain/engine/POLICY.md`
- `scripts/safety_invariant_check.py`
- `scripts/activation_readiness.py`
- `bot.py`
- `engine/infra/ops/crypto_engine_taxonomy.py`
- `engine/infra/ops/crypto_dashboard_state.py`
- `engine/learn/review/epoch_metrics.py`
- `tests/test_b1_b2_b3_runtime_registration.py`
- `tests/test_epoch_metrics.py`
- `tests/test_crypto_dashboard_state.py`

## Verified inventory

- Repository file count excluding `data`, virtualenv, and caches: 1719.
- `.env` contains 170 `CRYPTO_*` keys.
- Runtime source contains 801 literal `CRYPTO_*` keys.
- `python3 scripts/safety_invariant_check.py --json` returned `[]`; no orphan `.env` `CRYPTO_*` key was found in the inspected runtime scope.
- Largest Python files in this pass: `bot.py` 5740 lines, `engine/infra/ops/crypto_dashboard_state.py` 3272, `engine/execute/execution/binance_virtual.py` 2744, `engine/execute/execution/executor.py` 1956, `engine/execute/execution/position_monitor.py` 1743, `engine/learn/review/trade_logger.py` 1432.
- Deletion candidates identified but not deleted: `.env.bak.newskey.20260603_2211`, `.env.bak.20260524_1917`, `.env.bak.2026-05-23`, `docs/.DS_Store`, `docs/architecture/.DS_Store`.

## Changed files

- `engine/infra/ops/crypto_engine_taxonomy.py`: expanded optional engine taxonomy so newer runtime optional engines, MTF engine, LSR pocket, crowd/options/CVD engines, and chart-pattern flags are represented in the same registry.
- `engine/infra/ops/crypto_dashboard_state.py`: removed hardcoded extra optional-engine flags from epoch classification; it now consumes `_CRYPTO_OPTIONAL_ENGINE_FLAGS` as the SSOT.
- `tests/test_b1_b2_b3_runtime_registration.py`: added coverage proving taxonomy includes current runtime optional flags.
- `tests/test_epoch_metrics.py`: changed separable optional-engine flag test to consume taxonomy instead of a stale hardcoded tuple.
- `docs/superpowers/plans/2026-06-16-system-cleanup.md`: added the continuing cleanup plan.
- `pipeline/results/session_20260616_system_cleanup_registry_pass.md`: this result record.

## Summary

First cleanup slice completed: optional engine metadata drift was reduced. Before this pass, runtime optional engine knowledge was split between `bot.py`, `crypto_engine_taxonomy.py`, and a dashboard epoch hardcoded append. The dashboard/epoch side now uses the taxonomy list directly, and taxonomy includes the newer optional runtime engines that were previously missing.

No order path, broker path, risk gate, `.env` value, or runtime process was changed.

## Tests run and result

- Command: `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py::test_optional_engine_taxonomy_covers_runtime_optional_flags -q`
- Result: RED confirmed before implementation.
- Exact output or summary: failed because expected runtime optional flags were missing from `_CRYPTO_OPTIONAL_ENGINE_FLAGS`.
- Command: `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py::test_optional_engine_taxonomy_covers_runtime_optional_flags -q`
- Result: PASS after implementation.
- Exact output or summary: `1 passed`.
- Command: `python3 -m pytest tests/test_epoch_metrics.py::test_all_known_optional_engine_flags_separable -q`
- Result: PASS.
- Exact output or summary: `1 passed`.
- Command: `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py -q`
- Result: PASS.
- Exact output or summary: `88 passed`.
- Command: `python3 scripts/safety_invariant_check.py --json`
- Result: PASS.
- Exact output or summary: `[]`.
- Command: `python3 scripts/activation_readiness.py --json`
- Result: PASS.
- Exact output or summary: produced activation/readiness JSON with active observe/enforce tracking from `project_brain/state/ACTIVATION.md`.

## Risk / safety checks

- Mainnet/live order path changed: no.
- Risk gate changed: no.
- Broker/executor changed: no.
- `.env` values changed: no.
- Dependency install: no.
- File deletion: no.

## Applied now

- Reduced optional-engine taxonomy drift.
- Removed dashboard epoch hardcoded extra optional-engine flag tuple.
- Added a continuing cleanup plan with deletion/archive gates.

## Deferred to next cleanup slice

- Consolidate `bot.py` optional engine builder to iterate a data-only taxonomy spec while preserving current order and enablement semantics.
- Classify all 170 `.env` `CRYPTO_*` keys by purpose: venue, safety/risk, strategy-opinion inclusion, observe/enforce, rollback/effect separation, diagnostics/logging, LLM/provider.
- Split pure helpers out of `bot.py` and `crypto_dashboard_state.py` only after parity tests are in place.
- Delete or archive `.env.bak*` and `.DS_Store` candidates only after explicit representative approval because `.env.bak*` may contain recovery evidence or credentials.

## Phase impact

- Phase affected: R7 final cleanup / hygiene.
- Status change: none.
- Evidence: docs + taxonomy/dashboard tests only.

## Rollback

Revert the diff in `engine/infra/ops/crypto_engine_taxonomy.py`, `engine/infra/ops/crypto_dashboard_state.py`, `tests/test_b1_b2_b3_runtime_registration.py`, `tests/test_epoch_metrics.py`, and remove the new cleanup plan/result files. Runtime trading behavior is unchanged.
