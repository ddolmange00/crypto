## Work goal

대표님 지시: 새 기능을 더 얹기 전에 기존 알고리즘 연결성, env 토글, 파일 구조를 정리한다. 이번 slice 는 cleanup plan Task 2 로, `bot.py` optional engine builder 의 하드코딩된 import/if 분기를 taxonomy registry 기반으로 통합한다.

## Goal contract used

- Outcome: optional engine builder 를 taxonomy registry spec 기반으로 통합하고 trading behavior 는 바꾸지 않는다.
- Verification: RED/GREEN targeted pytest, legacy order parity test, py_compile, safety invariant, prompt drift audit, aibrain manifest verify.
- Constraints: no mainnet/live order, no `.env` or credential edit, no risk-gate/kill-switch/duplicate-guard bypass, no stock-side changes, no strategy-specific execution path.
- Boundary: allowed writes were `engine/infra/ops/crypto_engine_taxonomy.py`, `bot.py`, `tests/test_b1_b2_b3_runtime_registration.py`, `docs/superpowers/plans/2026-06-16-system-cleanup.md`, and this result file. Prior Task 1 files remained in scope for validation.

## Skills / workflow used

- `qiaomu-goal-meta-skill`: turned the broad cleanup request into a bounded goal contract.
- `executing-plans`: executed the existing cleanup plan task-by-task.
- `test-driven-development`: added a failing registry-builder source test before implementation, then made it pass.
- `verification-before-completion`: ran verification before claiming completion.
- `scripts/task_packet.py`: confirmed impact scope and required checks for the touched files.

## Files changed

- `engine/infra/ops/crypto_engine_taxonomy.py`: added data-only `OptionalEngineSpec` and `_CRYPTO_OPTIONAL_ENGINE_SPECS`, preserving the prior `bot.py` optional engine evaluation order and enablement semantics. `_CRYPTO_OPTIONAL_ENGINE_FLAGS` is now derived from the spec tuple.
- `bot.py`: replaced the optional-engine import/if block with lazy registry iteration. Modules with `is_enabled()` still use their module function; older direct env flags still use the same false-set logic; chart-pattern engines remain fail-soft.
- `tests/test_b1_b2_b3_runtime_registration.py`: added tests proving builder source consumes taxonomy specs and preserves the legacy first-10 optional engine order, including `LongShortRatioFlatFundingEngine`.
- `docs/superpowers/plans/2026-06-16-system-cleanup.md`: marked Task 2 complete and recorded verification evidence.

## RED / GREEN evidence

- Command: `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py::test_optional_engine_builder_uses_taxonomy_registry_specs -q`
- Result before implementation: FAIL.
- Reason: `_CRYPTO_OPTIONAL_ENGINE_SPECS` did not exist.
- Result after implementation: PASS.

- Command: `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py::test_optional_engine_builder_preserves_legacy_order -q`
- Result: PASS.
- Evidence: builder returns `KeltnerRSISignalEngine`, `Scalp1mAlmaSignalEngine`, `LiquidityGapSignalEngine`, `CrowdedSqueezeSignalEngine`, `DonchianVolumeBreakoutSignalEngine`, `SessionRangeBreakoutSignalEngine`, `HTFSwingFailureEngine`, `LongShortRatioExtremeEngine`, `LongShortRatioFlatFundingEngine`, `FearGreedExtremeEngine` in that order when those flags are enabled.

## Verification

- `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py -q`
  - PASS: 90 tests.
- `python3 -m py_compile engine/infra/ops/crypto_engine_taxonomy.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py engine/infra/ops/crypto_dashboard_state.py`
  - PASS.
- `python3 scripts/safety_invariant_check.py --paths engine/infra/ops/crypto_engine_taxonomy.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py engine/infra/ops/crypto_dashboard_state.py`
  - WARNING: 0 errors, 1 warning.
  - Warning: `engine/infra/ops/crypto_dashboard_state.py:393` contains `_MAINNET_TICKER_BASE = "https://fapi.binance.com"`.
  - Disposition: not introduced by this Task 2 diff; it is a read-only dashboard ticker base string, not an order endpoint edit in this slice.
- `python3 scripts/safety_invariant_check.py --json`
  - PASS: `[]`.
- `python3 scripts/prompt_drift_audit.py`
  - PASS.
- `python3 scripts/aibrain_manifest.py --verify`
  - PASS: engine manifest OK.
- `python3 -m ruff check ...`
  - Not run: `/usr/bin/python3` has no `ruff` module and `.venv/bin/ruff` is absent in this checkout.

## Safety review

- Mainnet/live order path changed: no.
- Broker/executor changed: no.
- Risk gate changed: no.
- Position sizing changed: no.
- `.env` values changed: no.
- Dependencies installed: no.
- File deletion/archive: no.
- Runtime process started/restarted: no.
- Behavior intended: same optional engine inclusion semantics, fewer duplicated registries.

## Applied now

- Merged optional-engine build metadata into `engine/infra/ops/crypto_engine_taxonomy.py`.
- Replaced `bot.py` optional-engine hardcoded if/import block with a registry loop.
- Added parity tests that prevent future registry drift.
- Updated cleanup plan Task 2 evidence.

## Deferred

- Task 3: classify all `.env` `CRYPTO_*` flags by purpose and identify permanent method toggles versus rollback/effect-separation/strategy-opinion flags.
- Task 4: split only pure/data helpers from large files after parity tests are in place.
- Task 5: archive/delete `.env.bak*` and `.DS_Store` candidates only after explicit representative approval.

## Rollback

Revert the Task 2 diff in `engine/infra/ops/crypto_engine_taxonomy.py`, `bot.py`, `tests/test_b1_b2_b3_runtime_registration.py`, and `docs/superpowers/plans/2026-06-16-system-cleanup.md`; remove this result file. No `.env`, order route, broker, risk, or runtime state was changed.
