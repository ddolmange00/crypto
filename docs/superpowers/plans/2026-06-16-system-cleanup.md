# System Cleanup Implementation Plan

> ✅ **완료 (2026-06-19)** — 본 계획은 7계층 뼈대 정리 **P1~P8+P7** 로 실행 완료. 증거=phase
> [DONE.md](../../../pipeline/improvements/phase/DONE.md) "7계층 뼈대 정리". 이력 보존용.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 기존 알고리즘, env 토글, 파일 구조를 새 기능 추가 전에 정리해 `Observe -> Scenario -> Thesis -> Risk -> Execution -> Manage -> Learning` 흐름으로 다시 묶는다.

**Architecture:** 삭제부터 하지 않는다. 먼저 연결성 SSOT를 만들고, 중복 registry와 대형 파일을 작은 behavior-preserving slice로 합친다. env flag는 설계 단위가 아니라 rollback, effect separation, diagnosis, strategy-opinion inclusion으로 분류한다.

**Tech Stack:** Python, pytest, existing repo scripts (`safety_invariant_check.py`, `activation_readiness.py`, `prompt_drift_audit.py`, `aibrain_manifest.py`).

---

## Current Verified Snapshot

- Repository file count excluding `data`, virtualenv, cache: 1719.
- `.env` contains 170 `CRYPTO_*` keys.
- Runtime source contains 801 literal `CRYPTO_*` keys.
- `python3 scripts/safety_invariant_check.py --json` returned `[]`, so no orphan `.env` `CRYPTO_*` key was found in the inspected runtime scope.
- `python3 scripts/activation_readiness.py --json` shows observe/enforce gates are actively tracked by `project_brain/state/ACTIVATION.md`.
- Largest Python modules found in this pass:
  - `bot.py`: 5740 lines.
  - `engine/infra/ops/crypto_dashboard_state.py`: 3272 lines.
  - `engine/execute/execution/binance_virtual.py`: 2744 lines.
  - `engine/execute/execution/executor.py`: 1956 lines.
  - `engine/execute/execution/position_monitor.py`: 1743 lines.
  - `engine/learn/review/trade_logger.py`: 1432 lines.
- Deletion candidates found, not deleted:
  - `.env.bak.newskey.20260603_2211`
  - `.env.bak.20260524_1917`
  - `.env.bak.2026-05-23`
  - `docs/.DS_Store`
  - `docs/architecture/.DS_Store`

## Cleanup Rules

- Do not delete non-generated or historical files without explicit owner approval.
- Do not remove `.env` backup files in-place; archive or delete only after 대표님 approval because they may contain credentials or recovery evidence.
- Do not introduce strategy-specific execution paths.
- Do not turn cleanup into new feature toggles.
- Every behavior-preserving refactor needs a parity test or a targeted import/source test.

## Task 1: Optional Engine Registry SSOT

**Files:**
- Modify: `engine/infra/ops/crypto_engine_taxonomy.py`
- Modify: `engine/infra/ops/crypto_dashboard_state.py`
- Modify: `tests/test_b1_b2_b3_runtime_registration.py`
- Modify: `tests/test_epoch_metrics.py`

- [x] **Step 1: Write failing test**

Add a test proving taxonomy covers optional engine flags that runtime `bot.py` already knows.

Run:

```bash
python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py::test_optional_engine_taxonomy_covers_runtime_optional_flags -q
```

Expected before implementation: FAIL because `CRYPTO_HTF_SWING_FAILURE_ENABLED`, `CRYPTO_MTF_SWING_ENABLED`, chart-pattern flags, and several newer optional engine flags are missing from `_CRYPTO_OPTIONAL_ENGINE_FLAGS`.

- [x] **Step 2: Expand taxonomy**

Move all known optional runtime engine flag/class pairs into `engine/infra/ops/crypto_engine_taxonomy.py`, including LSR, FearGreed, crowd/option/CVD/MTF, and chart-pattern engines.

- [x] **Step 3: Remove dashboard hardcoded append**

Change `engine/infra/ops/crypto_dashboard_state.py` so epoch separable engine flags come only from `_CRYPTO_OPTIONAL_ENGINE_FLAGS`.

- [x] **Step 4: Make tests consume the registry**

Update `tests/test_epoch_metrics.py` to use `_CRYPTO_OPTIONAL_ENGINE_FLAGS`, not a stale hardcoded optional-engine list.

- [x] **Step 5: Verify**

Run:

```bash
python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py -q
```

Expected after implementation: all selected tests pass.

## Task 2: Optional Engine Builder Consolidation

**Files:**
- Modify: `engine/infra/ops/crypto_engine_taxonomy.py`
- Modify: `bot.py`
- Modify: `tests/test_b1_b2_b3_runtime_registration.py`

- [x] **Step 1: Add registry import metadata**

Add a data-only optional engine spec to taxonomy:

```python
@dataclass(frozen=True)
class OptionalEngineSpec:
    flag: str
    class_name: str
    module_path: str
    enabled_func: str | None = "is_enabled"
```

Specs must preserve current `bot.py` evaluation order exactly.

- [x] **Step 2: Write parity test**

Add a test that turns on a representative set of flags and asserts `_build_optional_signal_engines_from_env()` returns the same class order as before:

```python
assert _engine_class_names(bot._build_optional_signal_engines_from_env()) == [
    "KeltnerRSISignalEngine",
    "Scalp1mAlmaSignalEngine",
    "LiquidityGapSignalEngine",
    "CrowdedSqueezeSignalEngine",
    "DonchianVolumeBreakoutSignalEngine",
    "SessionRangeBreakoutSignalEngine",
    "HTFSwingFailureEngine",
    "LongShortRatioExtremeEngine",
    "LongShortRatioFlatFundingEngine",
    "FearGreedExtremeEngine",
]
```

- [x] **Step 3: Replace bot if-soup with registry iteration**

`bot._build_optional_signal_engines_from_env()` should iterate the taxonomy specs, import modules lazily, call module `is_enabled()` when available, otherwise use the spec flag with the current false-set logic, and instantiate the class.

- [x] **Step 4: Verify targeted tests**

Run:

```bash
python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py -q
```

Expected: pass.

Verified 2026-06-16:

- `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py::test_optional_engine_builder_uses_taxonomy_registry_specs -q` failed before implementation and passed after implementation.
- `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py::test_optional_engine_builder_preserves_legacy_order -q` passed.
- `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py -q` passed: 90 tests.
- `python3 -m py_compile engine/infra/ops/crypto_engine_taxonomy.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py engine/infra/ops/crypto_dashboard_state.py` passed.
- `python3 scripts/safety_invariant_check.py --paths engine/infra/ops/crypto_engine_taxonomy.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py engine/infra/ops/crypto_dashboard_state.py` returned 0 errors and 1 pre-existing warning for `engine/infra/ops/crypto_dashboard_state.py:393` ticker URL string.
- `python3 scripts/safety_invariant_check.py --json` returned `[]`.
- `python3 scripts/prompt_drift_audit.py` returned `PASS`.
- `python3 scripts/aibrain_manifest.py --verify` returned engine manifest OK.
- `python3 -m ruff check ...` was not runnable in this checkout because `/usr/bin/python3` has no `ruff` module and `.venv/bin/ruff` is absent.

## Task 3: Env Flag Inventory Report

**Files:**
- Create: `pipeline/results/session_YYYYMMDD_env_flag_inventory.md`
- Modify if needed: `scripts/safety_invariant_check.py`

- [x] **Step 1: Classify flags by purpose**

Use key names and consumers to classify `.env` keys into:

- runtime mode and venue
- safety/risk
- strategy-opinion inclusion
- observe/enforce gate
- rollback/effect separation
- diagnostics/logging
- LLM/provider/config

- [x] **Step 2: Find permanent method toggles**

Search for flags that switch trading method, risk route, broker route, or order path. These are cleanup candidates unless they are venue/safety rollback gates.

Run:

```bash
rg -n "CRYPTO_.*(MODE|ENABLED|GATE|BROKER|EXECUTE|ORDER|RISK)" .env bot.py engine config scripts -g '*.py'
```

- [x] **Step 3: Record exact dispositions**

For every serious flag, record:

- owner file
- producer
- consumer
- default
- purpose category
- keep / merge / archive / needs owner approval

Verified 2026-06-16:

- `awk -F= '/^CRYPTO_[A-Z0-9_]+[[:space:]]*=/{gsub(/[[:space:]]/,"",$1); print $1}' .env | sort -u | wc -l` returned 170.
- `comm -23 <(.env key list) <(source key list)` returned no `.env` `CRYPTO_*` key names missing from inspected source scope.
- Key-only method-toggle `.env` search found 117 keys matching `(MODE|ENABLED|GATE|BROKER|EXECUTE|ORDER|RISK)`.
- Source method-toggle search found 646 matching source/comment/test lines in `bot.py`, `engine`, `config`, and `scripts`.
- Result recorded in `pipeline/results/session_20260616_env_flag_inventory.md`.
- No `.env` values were recorded, and no `.env`, broker, risk, order, or runtime state was changed.

## Task 4: Large File Split Candidates

**Files:**
- Candidate modify: `bot.py`
- Candidate modify: `engine/infra/ops/crypto_dashboard_state.py`
- Candidate modify: `engine/execute/execution/binance_virtual.py`

- [x] **Step 1: Split only pure/data helpers first**

Do not move order submission, risk gates, position mutation, or broker state in the first split.

- [x] **Step 2: Candidate low-risk moves**

Move pure registry/data helpers before behaviorful paths:

- `bot.py` optional engine registry/builder after Task 2.
- dashboard algorithm inventory helpers from `crypto_dashboard_state.py`.
- read-only dashboard env parsing helpers.

Completed 2026-06-16:

- `bot.py` optional engine builder/append core moved to `engine/infra/ops/crypto_optional_engines.py`.
- `bot.py` keeps private compatibility wrappers so existing call sites remain stable.
- read-only dashboard env parsing / venue mode helpers moved to `engine/infra/ops/crypto_dashboard_env.py`.
- `engine/infra/ops/crypto_dashboard_state.py` keeps private compatibility wrappers for dashboard tests and callers.
- dashboard algorithm inventory / preset helpers moved to `engine/infra/ops/crypto_dashboard_algorithms.py`.
- `engine/infra/ops/crypto_dashboard_state.py` keeps private compatibility wrappers for algorithm inventory helpers.
- No order submission, risk gates, position mutation, broker state, `.env`, or runtime process changed.

Excluded from this low-risk split:

- `engine/execute/execution/binance_virtual.py` execution-path splitting. It owns broker/execution behavior and needs a separate high-caution safety-reviewed task, not this low-risk helper pass.

- [x] **Step 3: Verify**

Run targeted tests for each moved area and `python3 scripts/safety_invariant_check.py --json`.

Verified 2026-06-16 for the first Task 4 slice:

- RED: `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py::test_optional_engine_builder_uses_taxonomy_registry_specs tests/test_b1_b2_b3_runtime_registration.py::test_bot_optional_engine_helpers_delegate_to_ops_module -q` failed before `engine/infra/ops/crypto_optional_engines.py` existed.
- GREEN: the same command passed after extraction: 2 tests.
- `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py -q` passed: 91 tests.
- `python3 -m py_compile engine/infra/ops/crypto_engine_taxonomy.py engine/infra/ops/crypto_optional_engines.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py engine/infra/ops/crypto_dashboard_state.py` passed.
- `python3 scripts/safety_invariant_check.py --paths engine/infra/ops/crypto_engine_taxonomy.py engine/infra/ops/crypto_optional_engines.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py engine/infra/ops/crypto_dashboard_state.py` returned 0 errors and 1 pre-existing warning for `engine/infra/ops/crypto_dashboard_state.py:393`.
- `python3 scripts/safety_invariant_check.py --json` returned `[]`.
- `python3 scripts/prompt_drift_audit.py` returned `PASS`.
- `python3 scripts/aibrain_manifest.py --verify` returned engine manifest OK.

Verified 2026-06-16 for the third Task 4 slice:

- RED: `python3 -m pytest tests/test_crypto_dashboard_state.py::test_entry_algorithm_inventory_delegates_to_ops_module -q` failed before `engine/infra/ops/crypto_dashboard_algorithms.py` existed.
- GREEN: the same command passed after extraction.
- `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py -q` passed: 92 tests.
- `python3 -m py_compile engine/infra/ops/crypto_engine_taxonomy.py engine/infra/ops/crypto_optional_engines.py engine/infra/ops/crypto_dashboard_env.py engine/infra/ops/crypto_dashboard_algorithms.py engine/infra/ops/crypto_dashboard_state.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py` passed.
- `python3 scripts/safety_invariant_check.py --paths engine/infra/ops/crypto_engine_taxonomy.py engine/infra/ops/crypto_optional_engines.py engine/infra/ops/crypto_dashboard_env.py engine/infra/ops/crypto_dashboard_algorithms.py engine/infra/ops/crypto_dashboard_state.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py` returned 0 errors and 3 pre-existing read-only ticker URL warnings in dashboard code/tests.
- `python3 scripts/safety_invariant_check.py --json` returned `[]`.
- `python3 scripts/prompt_drift_audit.py` returned `PASS`.
- `python3 scripts/aibrain_manifest.py --verify` returned engine manifest OK.

Verified 2026-06-16 for the second Task 4 slice:

- RED: `python3 -m pytest tests/test_crypto_dashboard_state.py::test_is_paper_broker_and_active_modes_from_crypto_broker -q` failed before `engine/infra/ops/crypto_dashboard_env.py` existed.
- GREEN: the same command passed after extraction.
- `python3 -m pytest tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py -q` passed: 91 tests.
- `python3 -m py_compile engine/infra/ops/crypto_engine_taxonomy.py engine/infra/ops/crypto_optional_engines.py engine/infra/ops/crypto_dashboard_env.py engine/infra/ops/crypto_dashboard_state.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py` passed.
- `python3 scripts/safety_invariant_check.py --paths engine/infra/ops/crypto_engine_taxonomy.py engine/infra/ops/crypto_optional_engines.py engine/infra/ops/crypto_dashboard_env.py engine/infra/ops/crypto_dashboard_state.py bot.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py` returned 0 errors and 3 pre-existing read-only ticker URL warnings in dashboard code/tests.
- `python3 scripts/safety_invariant_check.py --json` returned `[]`.
- `python3 scripts/prompt_drift_audit.py` returned `PASS`.
- `python3 scripts/aibrain_manifest.py --verify` returned engine manifest OK.

## Task 5: Deletion / Archive Pass

**Files:**
- Candidate delete or archive only after approval:
  - `.env.bak.newskey.20260603_2211`
  - `.env.bak.20260524_1917`
  - `.env.bak.2026-05-23`
  - `docs/.DS_Store`
  - `docs/architecture/.DS_Store`

- [x] **Step 1: Confirm git tracking**

Run:

```bash
git ls-files .env.bak.newskey.20260603_2211 .env.bak.20260524_1917 .env.bak.2026-05-23 docs/.DS_Store docs/architecture/.DS_Store
```

- [x] **Step 2: If approved, archive before delete**

Move sensitive `.env.bak*` files to an encrypted or private archive path decided by 대표님, or delete only after confirming they are no longer needed.

- [x] **Step 3: Generated metadata cleanup**

`.DS_Store` can be removed if it is untracked. If tracked, remove from git only with approval and add `.DS_Store` to ignore policy.

Verified 2026-06-16:

- `git ls-files .env.bak.newskey.20260603_2211 .env.bak.20260524_1917 .env.bak.2026-05-23 docs/.DS_Store docs/architecture/.DS_Store` returned no tracked files.
- `git check-ignore -v ...` confirmed `.env.bak*` files are ignored by `.gitignore` rules `.env.*` / `*.bak.*`, and `.DS_Store` files are ignored by `.gitignore` rule `.DS_Store`.
- `.env.bak.newskey.20260603_2211`, `.env.bak.20260524_1917`, and `.env.bak.2026-05-23` were moved, not deleted, to `/Users/ljm/CRYPTO_PROJECT_PRIVATE_ARCHIVE/env_backups_20260616_133122`.
- Archive directory permissions were verified as `drwx------`; archived files and `SHA256SUMS.txt` were verified as `-rw-------`.
- `cd /Users/ljm/CRYPTO_PROJECT_PRIVATE_ARCHIVE/env_backups_20260616_133122 && shasum -a 256 -c SHA256SUMS.txt` returned OK for all 3 backups.
- `docs/.DS_Store` and `docs/architecture/.DS_Store` were removed from the working tree.
- Post-cleanup candidate check showed all 5 original paths as missing from `/Users/ljm/CRYPTO_PROJECT`.
- No `.env` active file, broker, risk, order, code behavior, or runtime process was changed.

## Completion Checks

Run after each cleanup slice:

```bash
python3 scripts/safety_invariant_check.py --json
python3 scripts/prompt_drift_audit.py
python3 scripts/aibrain_manifest.py --verify
```

Run additional targeted pytest commands for any touched runtime module.

## Task 7: Scenario Contract Boundary

**Goal:** `Observe -> Scenario -> Thesis -> Risk -> Execution -> Manage -> Learning -> UI/Ops` 계층에서
공통 data contract 와 behavior owner 를 분리한다. 우선 Scenario 계약을 execution queue 내부에서 빼내어
analysis/planner, execution/queue, learning/UI consumers 가 같은 타입을 참조하게 한다.

**Files:**
- Add: `engine/decide/scenario/__init__.py`
- Add: `engine/decide/scenario/policy.py`
- Add: `engine/decide/scenario/pipeline.py`
- Add: `engine/decide/scenario/types.py`
- Modify: `engine/execute/execution/scenario_queue.py`
- Modify: `engine/execute/execution/scenario_fire.py`
- Modify: `engine/observe/analysis/zone_scenario.py`
- Modify: `engine/decide/signal/engine_profile.py`
- Modify: `tests/test_engine_profile.py`
- Add: `tests/test_scenario_contract_boundary.py`

- [x] **Step 1: Write boundary test**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_contract_boundary.py -q` failed before `engine.decide.scenario` existed.

- [x] **Step 2: Move scenario data contract**

Moved `ZoneScenario`, queue state labels, abort reasons, and named scenario type labels to
`engine/decide/scenario/types.py`.

Compatibility preserved:

- `engine.execute.execution.scenario_queue.ZoneScenario` still re-exports the same class.
- Existing tests and call sites that import from `scenario_queue` keep working.
- No queue state-machine, fire behavior, risk gate, broker route, `.env`, or runtime process changed.

- [x] **Step 3: Make planner consume the contract module**

`engine/observe/analysis/zone_scenario.py` now imports `ZoneScenario` and scenario type constants from
`engine.decide.scenario.types`, not from `engine.execute.execution.scenario_queue`.

Remaining known boundary issue, intentionally not changed in this slice:

- `zone_scenario.maybe_enqueue_scenario()` still imports `enqueue_scenario()` at call time. That is behaviorful
  orchestration and should be moved in a later slice after entry-pipeline ownership is mapped.

- [x] **Step 4: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_contract_boundary.py -q` passed.
- `python3 -m pytest tests/test_scenario_contract_boundary.py tests/test_scenario_queue.py tests/test_scenario_cohort.py tests/test_bot_scenario_pass.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q` passed.

- [x] **Step 5: Move shared scenario policy threshold**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_contract_boundary.py -q` failed while
  `engine/execute/execution/scenario_fire.py` imported `engine.observe.analysis.zone_scenario._min_sl_pct`.

Implemented:

- Added `engine/decide/scenario/policy.py`.
- Moved `CRYPTO_STOP_FLOOR_PCT` scenario minimum-SL parsing to `scenario_min_sl_pct()`.
- Kept `engine.observe.analysis.zone_scenario._min_sl_pct()` as a compatibility wrapper.
- Updated `engine/execute/execution/scenario_fire.py` to import the neutral scenario policy instead of analysis internals.

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_contract_boundary.py tests/test_scenario_fire.py tests/test_zone_scenario.py -q` passed.

- [x] **Step 6: Move scenario enqueue orchestration out of analysis**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_contract_boundary.py tests/test_engine_profile.py::test_build_entry_decision_carries_decision_scalars -q`
  failed while `zone_scenario.py` still imported `engine.execute.execution.scenario_queue`, and before `engine.decide.scenario.pipeline` existed.

Implemented:

- Added `engine/decide/scenario/pipeline.py`.
- `engine.decide.signal.engine_profile.build_entry_decision()` now imports `maybe_enqueue_scenario()` from
  `engine.decide.scenario.pipeline`.
- `engine.observe.analysis.zone_scenario.maybe_enqueue_scenario()` remains only as a compatibility wrapper.
- `tests/test_engine_profile.py` now patches the scenario pipeline owner instead of the analysis planner.

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_contract_boundary.py tests/test_engine_profile.py::test_build_entry_decision_carries_decision_scalars -q` passed.
- `python3 -m pytest tests/test_scenario_contract_boundary.py tests/test_scenario_queue.py tests/test_scenario_cohort.py tests/test_bot_scenario_pass.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q` passed.

## Task 6: Active Env Surface Prune

**Goal:** Active `.env` keeps only operator-owned categories: engine inclusion, gates/risk rails, app/provider settings, and major fixed parameters. Ad-hoc IMP toggles that match code defaults should not stay in `.env`.

**Files:**
- Modify: `.env`
- Add: `engine/infra/ops/crypto_env_governance.py`
- Add: `tests/test_crypto_env_governance.py`
- Create: `pipeline/results/session_YYYYMMDD_env_surface_prune.md`

- [x] **Step 1: Add governance test**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_crypto_env_governance.py -q` failed before `engine/infra/ops/crypto_env_governance.py` existed.

- [x] **Step 2: Add env governance classifier**

Implemented categories:

- `engine`
- `gate`
- `app`
- `fixed`
- `disallowed`

- [x] **Step 3: Remove redundant active `.env` IMP toggles**

Removed from active `.env`:

- `CRYPTO_AINC_DRY_RUN`
- `CRYPTO_AINC_MGMT_PROMPT_COMPACT_ENABLED`
- `CRYPTO_AINC_REVIEW_MODE`
- `CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED`
- `CRYPTO_EQS_OBSERVE_ENABLED`
- `CRYPTO_LIQ_TRAP_OBSERVE_ENABLED`
- `CRYPTO_LLM_ENABLED`
- `CRYPTO_LOW_TF_CANDLES_ENABLED`
- `CRYPTO_MFE_PATH_OBSERVER_ENABLED`
- `CRYPTO_MSS_OBSERVE_ENABLED`
- `CRYPTO_NEWS_FORCE_REFRESH_MODE`
- `CRYPTO_REGIME_ENGINE_OBSERVE_ENABLED`
- `CRYPTO_REGIME_OFF_PRESET`

These were removed because they are outside the allowed active-env surface and match current code defaults or system-default behavior. Active `.env` was backed up first to `/Users/ljm/CRYPTO_PROJECT_PRIVATE_ARCHIVE/env_prune_20260616_134939/.env.before_imp_toggle_prune`.

- [x] **Step 4: Verify**

Verified 2026-06-16:

- Active `.env` `CRYPTO_*` key count: 170 -> 157.
- Governance category counts after prune: `app=16`, `engine=43`, `fixed=65`, `gate=33`, `disallowed=0`.
- `python3 -m pytest tests/test_crypto_env_governance.py -q` passed.

## Task 8: Scenario Entry-Gate Orchestration Boundary

**Goal:** `bot.py`가 scenario watcher의 세부 callback shape를 직접 소유하지 않도록, behavior-preserving
orchestration helper를 `engine.decide.scenario.pipeline`으로 이동한다. 이 단계는 news/sentiment pre-ENTER safety
gate callback만 이동하며, 주문·리스크·브로커·fire function 본체는 변경하지 않는다.

**Files:**
- Modify: `engine/decide/scenario/pipeline.py`
- Modify: `bot.py`
- Add: `tests/test_scenario_pipeline.py`
- Modify: `tests/test_bot_scenario_pass.py`

- [x] **Step 1: Add RED tests**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_news_entry_gate_callback_owned_by_scenario_pipeline -q`
  failed before `build_news_entry_gate()` existed and while `_maybe_scenario_pass()` still defined `_news_entry_gate`.

- [x] **Step 2: Move callback construction**

Implemented:

- Added `engine.decide.scenario.pipeline.build_news_entry_gate()`.
- `bot._maybe_scenario_pass()` now supplies `_evaluate_news_entry_gate`, `logger`, and `time.time` to the pipeline helper.
- The helper preserves the existing behavior:
  - blocked evaluator result returns the block reason.
  - allowed evaluator result returns `None`.
  - evaluator exception fails closed with `"news_gate_error"`.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_news_entry_gate_callback_owned_by_scenario_pipeline -q` passed.
- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py -q` passed.

## Task 9: Scenario Fire Runtime Context Boundary

**Goal:** `_fire_fn` 본체를 바로 이동하기 전, fire 경로가 필요로 하는 runtime dependencies 를
`ScenarioFireContext`로 묶는다. 이 단계는 context seam만 추가하며 executor/risk/broker/order/bookkeeping
순서를 바꾸지 않는다.

**Files:**
- Modify: `engine/decide/scenario/pipeline.py`
- Modify: `bot.py`
- Modify: `tests/test_scenario_pipeline.py`
- Modify: `tests/test_bot_scenario_pass.py`

- [x] **Step 1: Add RED tests**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q`
  failed before `ScenarioFireContext` existed and while `bot._maybe_scenario_pass()` still used direct snapshot lookup.

- [x] **Step 2: Add ScenarioFireContext**

Implemented:

- Added `ScenarioFireContext` in `engine.decide.scenario.pipeline`.
- Context owns these behavior-preserving helpers:
  - `snapshot_for(symbol)`
  - `btc_snapshot()`
  - `build_risk_context(...)`
  - `kelly_history_for(...)`
  - `upsert_position_state(signal)`
  - `send_entry_alert(signal, report)`
- `bot._maybe_scenario_pass()` now constructs a context under `_state_lock` and `_fire_fn` uses it for snapshot,
  BTC snapshot, runtime components, risk context, Kelly history, position-state upsert, and entry alert.

Preserved:

- `executor.execute_signal(...)` remains in `bot.py`.
- fill bookkeeping order remains `check_freq_kill -> execution_count++ -> position_state upsert -> entry alert`.
- no `.env`, broker, risk, order route, mainnet policy, or runtime process changed.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q` passed.
- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q` passed.
- `python3 -m py_compile bot.py engine/decide/scenario/pipeline.py engine/decide/scenario/policy.py engine/decide/scenario/types.py engine/execute/execution/scenario_queue.py engine/execute/execution/scenario_fire.py engine/observe/analysis/zone_scenario.py engine/decide/signal/engine_profile.py tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_contract_boundary.py tests/test_engine_profile.py` passed.
- `python3 scripts/safety_invariant_check.py --json` returned `[]`.
- `python3 scripts/prompt_drift_audit.py` returned `PASS`.
- `python3 scripts/aibrain_manifest.py --verify` returned engine manifest OK.

## Task 10: Scenario Fire Precheck Boundary

**Goal:** `_fire_fn` 안의 발화 전 차단/보류 판단을 `engine.decide.scenario.pipeline`으로 이동한다.
이 단계는 `build_scenario_signal()` 이후, `executor.execute_signal()` 이전 precheck만 이동하며
risk-context construction, executor submission, post-fill bookkeeping은 그대로 둔다.

**Files:**
- Modify: `engine/decide/scenario/pipeline.py`
- Modify: `bot.py`
- Modify: `tests/test_scenario_pipeline.py`
- Modify: `tests/test_bot_scenario_pass.py`

- [x] **Step 1: Add RED tests**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_fire_fn_thesis_veto_wired_before_execute tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q`
  failed before `evaluate_scenario_fire_prechecks()` existed.

- [x] **Step 2: Move precheck block**

Implemented:

- Added `ScenarioFirePrecheckResult`.
- Added `evaluate_scenario_fire_prechecks()`.
- Moved these fire-time prechecks from `bot._maybe_scenario_pass()` to the scenario pipeline:
  - missing snapshot -> `"skipped"`
  - `refresh_fire_coords()` skip -> journal `fire_coords_skip`, then `"skipped"`
  - invalid thesis -> journal `thesis_veto`, then `"blocked"`
  - missing thesis -> `"skipped"`
  - zone auxiliary gate observe journaling
  - zone auxiliary gate block -> `"blocked"`
- `bot._maybe_scenario_pass()` now calls the helper after `_bss(rec, leg, mark)` and before `_exec.execute_signal(...)`.

Preserved:

- `build_scenario_signal()` remains in `bot.py` before precheck.
- `executor.execute_signal(...)` remains in `bot.py`.
- risk context, Kelly history, fill bookkeeping, position state upsert, and entry alert order remain unchanged.
- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_fire_fn_thesis_veto_wired_before_execute tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q` passed.
- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q` passed.
- `python3 -m py_compile bot.py engine/decide/scenario/pipeline.py engine/decide/scenario/policy.py engine/decide/scenario/types.py engine/execute/execution/scenario_queue.py engine/execute/execution/scenario_fire.py engine/observe/analysis/zone_scenario.py engine/decide/signal/engine_profile.py tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_contract_boundary.py tests/test_engine_profile.py` passed.
- `python3 scripts/safety_invariant_check.py --json` returned `[]`.
- `python3 scripts/prompt_drift_audit.py` returned `PASS`.
- `python3 scripts/aibrain_manifest.py --verify` returned engine manifest OK.

## Task 11: Scenario Fire Order Submission Boundary

**Goal:** `_fire_fn` 안의 risk-context construction + executor submission 을 `engine.decide.scenario.pipeline`
helper로 이동한다. 이 단계는 order submission helper만 이동하며, post-fill bookkeeping은 그대로 `bot.py`
에 둔다.

**Files:**
- Modify: `engine/decide/scenario/pipeline.py`
- Modify: `bot.py`
- Modify: `tests/test_scenario_pipeline.py`
- Modify: `tests/test_bot_scenario_pass.py`

- [x] **Step 1: Add RED tests**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_execute_signal_submission_owned_by_scenario_pipeline -q`
  failed before `execute_scenario_fire_order()` existed.

- [x] **Step 2: Move risk-context + execute submission**

Implemented:

- Added `ScenarioFireOrderResult`.
- Added `execute_scenario_fire_order()`.
- Moved this logic from `bot._maybe_scenario_pass()` into the scenario pipeline:
  - skip when executor or broker is missing.
  - build `RiskContext` through `ScenarioFireContext.build_risk_context(...)`.
  - fetch Kelly R-history through `ScenarioFireContext.kelly_history_for(...)`.
  - call `executor.execute_signal(...)` with bias/session/snapshot/pnl history.
  - return status/report/risk_context/pnl_r_history.
- `bot._maybe_scenario_pass()` now receives `_order.status` and `_order.report`, then continues existing post-fill bookkeeping.

Preserved:

- `build_scenario_signal()` remains before precheck.
- `evaluate_scenario_fire_prechecks()` remains before order submission.
- fill bookkeeping order remains unchanged and still lives in `bot.py`.
- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_execute_signal_submission_owned_by_scenario_pipeline tests/test_bot_scenario_pass.py::test_fire_fn_thesis_veto_wired_before_execute tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q` passed.
- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q` passed.
- `python3 -m py_compile bot.py engine/decide/scenario/pipeline.py engine/decide/scenario/policy.py engine/decide/scenario/types.py engine/execute/execution/scenario_queue.py engine/execute/execution/scenario_fire.py engine/observe/analysis/zone_scenario.py engine/decide/signal/engine_profile.py tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_contract_boundary.py tests/test_engine_profile.py` passed.
- `python3 scripts/safety_invariant_check.py --json` returned `[]`.
- `python3 scripts/prompt_drift_audit.py` returned `PASS`.
- `python3 scripts/aibrain_manifest.py --verify` returned engine manifest OK.

## Task 12: Scenario Fire Post-Fill Boundary

**Goal:** `_fire_fn` 안의 filled/partially_filled 후처리 bookkeeping 을 `engine.decide.scenario.pipeline`
helper로 이동한다. 이 단계는 post-fill helper만 이동하며, `_fire_fn`의 outer fail-soft wrapper와
scenario_queue callback contract는 그대로 둔다.

**Files:**
- Modify: `engine/decide/scenario/pipeline.py`
- Modify: `bot.py`
- Modify: `tests/test_scenario_pipeline.py`
- Modify: `tests/test_bot_scenario_pass.py`

- [x] **Step 1: Add RED tests**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_post_fill_bookkeeping_owned_by_scenario_pipeline -q`
  failed before `handle_scenario_fire_post_fill()` existed.

- [x] **Step 2: Move post-fill bookkeeping**

Implemented:

- Added `ScenarioFireContext.execution_count_increment`.
- Added `ScenarioFireContext.increment_execution_count()`.
- Added `handle_scenario_fire_post_fill()`.
- Moved this logic from `bot._maybe_scenario_pass()` into the scenario pipeline:
  - no-op for non-filled statuses.
  - for `filled` / `partially_filled`, run `check_freq_kill(symbol, BUY|SELL)`.
  - increment execution count through the injected callback.
  - upsert position state.
  - send entry alert.
  - keep bookkeeping failure fail-soft and alert failure fail-soft.
- `bot._maybe_scenario_pass()` now injects only `_increment_scenario_execution_count()` and calls the helper.

Preserved:

- execution count mutation still happens under `_state_lock`.
- bookkeeping order remains `check_freq_kill -> execution_count++ -> position_state upsert -> entry alert`.
- `executor.execute_signal(...)` behavior unchanged from Task 11 helper.
- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_post_fill_bookkeeping_owned_by_scenario_pipeline -q` passed.
- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q` passed.
- `python3 -m py_compile bot.py engine/decide/scenario/pipeline.py engine/decide/scenario/policy.py engine/decide/scenario/types.py engine/execute/execution/scenario_queue.py engine/execute/execution/scenario_fire.py engine/observe/analysis/zone_scenario.py engine/decide/signal/engine_profile.py tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_contract_boundary.py tests/test_engine_profile.py` passed.
- `python3 scripts/safety_invariant_check.py --json` returned `[]`.
- `python3 scripts/prompt_drift_audit.py` returned `PASS`.
- `python3 scripts/aibrain_manifest.py --verify` returned engine manifest OK.

## Task 13: Scenario Fire Callback Factory Boundary

**Goal:** `bot._maybe_scenario_pass()`가 fire callback 본체를 직접 정의하지 않도록
`build_scenario_fire_callback()` factory를 `engine.decide.scenario.pipeline`에 둔다. 이 단계는 기존 helper들을
조합하는 factory만 추가하며, fire 내부 순서는 바꾸지 않는다.

**Files:**
- Modify: `engine/decide/scenario/pipeline.py`
- Modify: `bot.py`
- Modify: `tests/test_scenario_pipeline.py`
- Modify: `tests/test_bot_scenario_pass.py`

- [x] **Step 1: Add RED tests**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_fire_callback_owned_by_scenario_pipeline tests/test_bot_scenario_pass.py::test_fire_fn_thesis_veto_wired_before_execute tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q`
  failed before `build_scenario_fire_callback()` existed.

- [x] **Step 2: Add fire callback factory**

Implemented:

- Added `build_scenario_fire_callback()`.
- The factory preserves order:
  - `build_scenario_signal`
  - `evaluate_scenario_fire_prechecks`
  - `execute_scenario_fire_order`
  - `handle_scenario_fire_post_fill`
- The factory preserves existing status behavior:
  - missing/invalid signal -> `"skipped"`
  - non-ready precheck -> precheck status
  - skipped order -> `"skipped"`
  - order status -> returned as fire status
  - exception -> `"error"` with warning log
- `bot._maybe_scenario_pass()` now builds `_fire_fn` through the factory and no longer defines `def _fire_fn`.

Preserved:

- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.
- `evaluate_scenario_pass(...)` callback contract remains the same.
- scenario_queue still receives a callable `fire_fn(rec, leg, mark) -> status`.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py::test_fire_callback_owned_by_scenario_pipeline tests/test_bot_scenario_pass.py::test_fire_fn_thesis_veto_wired_before_execute tests/test_bot_scenario_pass.py::test_fire_fn_skips_when_snapshot_missing -q` passed.
- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q` passed.
- `python3 -m py_compile bot.py engine/decide/scenario/pipeline.py engine/decide/scenario/policy.py engine/decide/scenario/types.py engine/execute/execution/scenario_queue.py engine/execute/execution/scenario_fire.py engine/observe/analysis/zone_scenario.py engine/decide/signal/engine_profile.py tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_contract_boundary.py tests/test_engine_profile.py` passed.
- `python3 scripts/safety_invariant_check.py --json` returned `[]`.
- `python3 scripts/prompt_drift_audit.py` returned `PASS`.
- `python3 scripts/aibrain_manifest.py --verify` returned engine manifest OK.
- `cd /Users/ljm/CRYPTO_PROJECT_PRIVATE_ARCHIVE/env_prune_20260616_134939 && shasum -a 256 -c SHA256SUMS.txt` returned OK for the pre-prune `.env` backup.
- No Binance mainnet/live order, broker/risk/order code, or runtime process was changed.

## Task 14: Scenario Watcher Runner Boundary

**Goal:** `bot._maybe_scenario_pass()`가 `evaluate_scenario_pass(...)` wiring과 transition summary를 직접
소유하지 않도록 watcher-runner를 `engine.decide.scenario.pipeline`로 이동한다.

**Files:**
- Modify: `engine/decide/scenario/pipeline.py`
- Modify: `bot.py`
- Modify: `tests/test_scenario_pipeline.py`
- Modify: `tests/test_bot_scenario_pass.py`

- [x] **Step 1: Add RED tests**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py::test_build_scenario_watcher_maps_extracts_marks_and_snapshots tests/test_scenario_pipeline.py::test_run_scenario_watcher_pass_wires_eval_and_logs_summary tests/test_bot_scenario_pass.py::test_watcher_runner_owned_by_scenario_pipeline -q`
  failed before watcher map / runner helpers existed.

- [x] **Step 2: Add watcher-runner helper**

Implemented:

- Added `build_scenario_watcher_maps()` to build mark and snapshot lookup maps.
- Added `run_scenario_watcher_pass()` to call `evaluate_scenario_pass(...)`, inject mark/snapshot/gate/fire callbacks,
  log transition summary, and return transition count.
- `bot._maybe_scenario_pass()` now delegates watcher pass execution to the scenario pipeline.

Preserved:

- scenario queue `fire_fn`, `snapshot_fn`, and `entry_gate_fn` callback contracts.
- transition journal remains owned by `scenario_queue.evaluate_scenario_pass()`.
- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py::test_build_scenario_watcher_maps_extracts_marks_and_snapshots tests/test_scenario_pipeline.py::test_run_scenario_watcher_pass_wires_eval_and_logs_summary tests/test_bot_scenario_pass.py::test_watcher_runner_owned_by_scenario_pipeline -q` passed.
- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q` passed.
- `python3 -m py_compile bot.py engine/decide/scenario/pipeline.py tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py` passed.

## Task 15: Scenario Queue Enable Policy Boundary

**Goal:** `bot._maybe_scenario_pass()`가 scenario queue enable/execute policy 함수를 직접 import하지 않도록
execute-enable callback builder를 `engine.decide.scenario.pipeline`에 둔다.

**Files:**
- Modify: `engine/decide/scenario/pipeline.py`
- Modify: `bot.py`
- Modify: `tests/test_scenario_pipeline.py`
- Modify: `tests/test_bot_scenario_pass.py`

- [x] **Step 1: Add RED tests**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_if_enabled_returns_none_when_execute_disabled tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_if_enabled_builds_when_execute_enabled tests/test_bot_scenario_pass.py::test_scenario_queue_enable_policy_owned_by_scenario_pipeline -q`
  failed before `build_scenario_fire_callback_if_enabled()` existed.

- [x] **Step 2: Add execute-enable callback builder**

Implemented:

- Added `build_scenario_fire_callback_if_enabled()`.
- Removed direct `is_scenario_entry_enabled` and `is_scenario_execute_enabled` references from `bot._maybe_scenario_pass()`.
- Entry enable remains enforced inside `scenario_queue.evaluate_scenario_pass()`.
- Execute enable is checked in the scenario pipeline before returning a fire callback.

Preserved:

- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_if_enabled_returns_none_when_execute_disabled tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_if_enabled_builds_when_execute_enabled tests/test_bot_scenario_pass.py::test_scenario_queue_enable_policy_owned_by_scenario_pipeline -q` passed.
- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q` passed.
- `python3 -m py_compile bot.py engine/decide/scenario/pipeline.py tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py` passed.
- `python3 scripts/safety_invariant_check.py --json` returned `[]`.
- `python3 scripts/prompt_drift_audit.py` returned `PASS`.
- `python3 scripts/aibrain_manifest.py --verify` returned engine manifest OK.
- `python3 scripts/aibrain_validate_state.py` passed.
- `git diff --check -- ...` passed for the touched files.

## Task 16: Scenario Runtime Pass Builder Boundary

**Goal:** `bot._maybe_scenario_pass()`가 `ScenarioFireContext`, fire callback, news entry gate, watcher runner
조립을 직접 소유하지 않도록 `run_scenario_runtime_pass()`를 `engine.decide.scenario.pipeline`에 둔다.

**Files:**
- Modify: `engine/decide/scenario/pipeline.py`
- Modify: `bot.py`
- Modify: `tests/test_scenario_pipeline.py`
- Modify: `tests/test_bot_scenario_pass.py`

- [x] **Step 1: Add RED tests**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py::test_run_scenario_runtime_pass_builds_context_hooks_and_runs_watcher tests/test_bot_scenario_pass.py::test_runtime_pass_builder_owned_by_scenario_pipeline -q`
  failed before `run_scenario_runtime_pass()` existed.

- [x] **Step 2: Add runtime pass builder**

Implemented:

- Added `run_scenario_runtime_pass()`.
- It builds mark/snapshot maps, `ScenarioFireContext`, fire callback, news entry gate, then delegates to
  `run_scenario_watcher_pass()`.
- `bot._maybe_scenario_pass()` now only captures `_state` dependencies under lock and supplies project callbacks.

Preserved:

- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.
- `executor.execute_signal(...)` remains reachable only through the existing scenario fire callback and full downstream gates.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py::test_run_scenario_runtime_pass_builds_context_hooks_and_runs_watcher tests/test_bot_scenario_pass.py::test_runtime_pass_builder_owned_by_scenario_pipeline -q` passed.
- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q` passed.
- `python3 -m py_compile bot.py engine/decide/scenario/pipeline.py tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py` passed.

## Task 17: Remove Analysis Enqueue Compatibility Wrapper

**Goal:** `engine.observe.analysis.zone_scenario`가 scenario enqueue public surface를 더 이상 제공하지 않게 하고,
enqueue owner를 `engine.decide.scenario.pipeline` 하나로 고정한다.

**Files:**
- Modify: `engine/observe/analysis/zone_scenario.py`
- Modify: `tests/test_scenario_contract_boundary.py`

- [x] **Step 1: Add RED test**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_contract_boundary.py::test_zone_scenario_no_longer_exports_enqueue_wrapper -q`
  failed while `zone_scenario.maybe_enqueue_scenario()` still existed.

- [x] **Step 2: Remove compatibility wrapper**

Implemented:

- Removed `engine.observe.analysis.zone_scenario.maybe_enqueue_scenario()`.
- Updated `zone_scenario.__all__` to export only `build_zone_scenario` and `refresh_fire_coords`.
- Confirmed the only remaining production enqueue function is `engine.decide.scenario.pipeline.maybe_enqueue_scenario()`.

Preserved:

- `engine.decide.signal.engine_profile` already imports enqueue from `engine.decide.scenario.pipeline`.
- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_contract_boundary.py::test_zone_scenario_no_longer_exports_enqueue_wrapper -q` passed.
- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py -q` passed.
- `python3 -m py_compile engine/observe/analysis/zone_scenario.py engine/decide/scenario/pipeline.py engine/decide/signal/engine_profile.py tests/test_scenario_contract_boundary.py` passed.
- `rg -n "from engine\\.analysis\\.zone_scenario import .*maybe_enqueue_scenario|zone_scenario\\.maybe_enqueue_scenario|def maybe_enqueue_scenario|__all__ = .*maybe_enqueue_scenario" engine tests bot.py scripts -g '*.py'` showed no analysis wrapper or caller remains.

## Task 18: Entry Gate Pipeline Facade Contract

**Goal:** executor gate extraction before moving behaviorful order code by introducing a pure facade contract for ordered
entry gate stages. This creates the coordination shape without changing broker, risk, order, or executor behavior.

**Files:**
- Create: `engine/execute/execution/entry_pipeline.py`
- Create: `tests/test_entry_pipeline_facade.py`

- [x] **Step 1: Add RED tests**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_entry_pipeline_facade.py -q`
  failed with `ModuleNotFoundError: No module named 'engine.execute.execution.entry_pipeline'`.

- [x] **Step 2: Add pure stage runner**

Implemented:

- Added `run_entry_gate_stages(context, *, stages=...)`.
- It runs stages in caller-provided order.
- It returns the first non-`None` stage result as the blocking result.
- It returns `None` when every stage allows.
- Test names and fixture stage names intentionally avoid claiming real executor gate order before executor wiring exists.

Preserved:

- no executor wiring changed.
- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.
- no strategy/method toggle added.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_entry_pipeline_facade.py -q` passed.
- `python3 -m pytest tests/test_entry_pipeline_facade.py tests/test_executor.py tests/test_path_gate_coverage_pin.py -q` passed.
- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_scenario_queue.py tests/test_bot_scenario_pass.py tests/test_fee_edge_gate.py tests/test_gate_policy.py tests/test_seq_quality.py tests/test_imp255_setup_quality_gate.py tests/test_imp357_low_vol_entry_gate.py tests/test_risk_engine.py tests/test_duplicate_position_guard.py tests/test_executor.py tests/test_path_gate_coverage_pin.py tests/test_entry_pipeline_facade.py -q` passed.

Sub-agent review 2026-06-16:

- Execution/Safety reviewer reported no S0/S1/S2 findings.
- Accepted S3 doc/test clarity finding: the first test name overclaimed executor gate order. Fixed by renaming it to
  caller-provided order and using generic fixture stage names.

## Task 19: Scenario Fire Precheck Runner Wiring

**Goal:** use the pure entry stage runner for scenario fire precheck block semantics without moving order submission,
risk evaluation, broker routing, or post-fill bookkeeping.

**Files:**
- Modify: `engine/decide/scenario/pipeline.py`
- Modify: `tests/test_scenario_pipeline.py`

- [x] **Step 1: Add RED test**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_routes_precheck_block_through_entry_runner -q`
  failed with `TypeError: build_scenario_fire_callback() got an unexpected keyword argument 'entry_stage_runner'`.

- [x] **Step 2: Route precheck block through runner**

Implemented:

- `build_scenario_fire_callback(...)` now accepts `entry_stage_runner`, defaulting to
  `engine.execute.execution.entry_pipeline.run_entry_gate_stages`.
- Only precheck block/allow semantics pass through the runner.
- The ready precheck snapshot is preserved for the existing `execute_scenario_fire_order(...)` call.
- Added a ready-path test proving the precheck snapshot survives the runner boundary and reaches `execute_order_fn`.

Preserved:

- `execute_scenario_fire_order(...)` still owns `executor.execute_signal(...)`.
- `handle_scenario_fire_post_fill(...)` still runs only after the existing order result path.
- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_routes_precheck_block_through_entry_runner tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_preserves_ready_precheck_snapshot_through_entry_runner tests/test_scenario_pipeline.py::test_build_scenario_fire_callback_runs_pipeline_in_order -q` passed.
- `python3 -m pytest tests/test_scenario_pipeline.py tests/test_bot_scenario_pass.py tests/test_scenario_queue.py tests/test_scenario_contract_boundary.py tests/test_scenario_cohort.py tests/test_zone_scenario.py tests/test_scenario_fire.py tests/test_engine_profile.py tests/test_entry_pipeline_facade.py -q` passed.
- `python3 -m py_compile engine/decide/scenario/pipeline.py engine/execute/execution/entry_pipeline.py tests/test_scenario_pipeline.py tests/test_entry_pipeline_facade.py` passed.

Sub-agent review 2026-06-16:

- QA accepted the block-path coverage and recommended a ready-path snapshot preservation test. The test was added and
  passed.
- Execution/Safety reviewer reported no S0/S1/S2 findings for broker/risk/order bypass, executor gate reordering,
  fail-open behavior, mainnet/live risk, or env-toggle creep.

## Task 20: Executor Early Gate Runner Wiring

**Goal:** route the existing early extracted executor gates through the pure entry runner while preserving the current
order and state propagation before grade. This is a behavior-preserving step toward a single entry pipeline facade.

**Files:**
- Modify: `engine/execute/execution/executor.py`
- Create: `tests/test_executor_entry_pipeline.py`

- [x] **Step 1: Add RED test**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_initial_entry_gates_run_through_entry_stage_runner -q`
  failed because `_apply_regime_engine_gate`, `_apply_regime_side_gate`, `_apply_reversal_gate`, `_apply_sr_gate`, and
  `_apply_setup_quality_gate` still ran directly instead of through `run_entry_gate_stages`.

- [x] **Step 2: Wire early gates through runner**

Implemented:

- Imported `run_entry_gate_stages` in `engine/execute/execution/executor.py`.
- Wrapped only the existing early extracted gates:
  `regime_engine -> regime_side -> reversal -> support_resistance -> setup_quality`.
- Preserved `_gate_score` from regime-side into setup-quality.
- Preserved `_q_cutoff` from setup-quality into `classify_grade(...)`.
- Added q-cutoff regression coverage proving `gate_score=45, q_cutoff=40` reaches the next entry guard instead of being
  blocked by the old/default cutoff.

Preserved:

- grade classification still happens after setup-quality.
- duplicate/maker guard, entry reprice, SEQ, structural stop, stop floor, low-vol, over-extension, fee-edge,
  sizing, final risk gate, and broker submit were not moved into the runner.
- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_initial_entry_gates_run_through_entry_stage_runner -q` failed before implementation and passed after implementation.
- `python3 -m pytest tests/test_executor_entry_pipeline.py -q` passed.
- `python3 -m pytest tests/test_entry_pipeline_facade.py tests/test_executor_entry_pipeline.py tests/test_imp254_regime_side_gate.py::test_executor_wires_regime_side_before_grade tests/test_imp255_setup_quality_gate.py::test_executor_wires_setup_quality tests/test_path_gate_coverage_pin.py -q` passed.
- `python3 -m pytest tests/test_executor.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_regime_engine_gate.py tests/test_reversal_entry_gate.py tests/test_support_resistance_gate.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py tests/test_path_gate_coverage_pin.py -q` passed.
- `python3 -m py_compile engine/execute/execution/executor.py engine/execute/execution/entry_pipeline.py tests/test_executor_entry_pipeline.py` passed.

Sub-agent review 2026-06-16:

- QA confirmed `tests/test_executor_entry_pipeline.py` is the smallest useful test location and recommended explicit
  no-submit assertion; `assert broker.positions == {}` was added.
- Execution/Safety reviewer reported no S0/S1 code logic findings. Accepted S2 q-cutoff coverage suggestion and added
  the q-cutoff regression test.
- Deployment note: `engine/execute/execution/entry_pipeline.py` and `tests/test_executor_entry_pipeline.py` are new files and
  must be included with `executor.py`; otherwise `executor.py` imports a missing module.

## Task 21: Executor Initial Gate Helper Boundary

**Goal:** keep the early gate runner wiring but move the inline stage group behind a named helper before adding any more
executor gates. This reduces `_execute_signal_locked()` coupling without changing trading behavior.

**Files:**
- Modify: `engine/execute/execution/executor.py`
- Modify: `tests/test_executor_entry_pipeline.py`
- Modify: `tests/test_imp254_regime_side_gate.py`
- Modify: `tests/test_imp255_setup_quality_gate.py`

- [x] **Step 1: Add RED test**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_delegates_initial_gate_group_before_grade -q`
  failed because `_execute_signal_locked()` still called the early gate stages inline; a monkeypatched helper block was
  not used.

- [x] **Step 2: Extract named helper**

Implemented:

- Added `_InitialEntryGateResult`.
- Added `Executor._run_initial_entry_gates(...)`.
- `_execute_signal_locked()` now receives `block`, `gate_score`, and `q_cutoff` from that helper before grade.
- Updated source-level pins in `tests/test_imp254_regime_side_gate.py` and `tests/test_imp255_setup_quality_gate.py`
  to inspect the new helper boundary plus downstream `_execute_signal_locked()` grade usage.

Preserved:

- The helper still runs only `regime_engine -> regime_side -> reversal -> support_resistance -> setup_quality`.
- `classify_grade(...)` still receives the helper's final `gate_score` and `q_cutoff`.
- duplicate/maker guard, entry reprice, SEQ, structural stop, stop floor, low-vol, over-extension, fee-edge,
  sizing, final risk gate, and broker submit were not moved.
- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_delegates_initial_gate_group_before_grade -q`
  failed before implementation and passed after implementation.
- `python3 -m pytest tests/test_executor_entry_pipeline.py -q` passed.
- `python3 -m pytest tests/test_executor.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_regime_engine_gate.py tests/test_reversal_entry_gate.py tests/test_support_resistance_gate.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py tests/test_path_gate_coverage_pin.py -q` passed.
- `python3 -m py_compile engine/execute/execution/executor.py engine/execute/execution/entry_pipeline.py tests/test_executor_entry_pipeline.py` passed.

Sub-agent review 2026-06-16:

- Execution/Safety reviewer reported no S0/S1/S2 code-logic findings after helper extraction; repeated deployment note
  that new files must be included with `executor.py`.
- QA reported no-submit coverage was still weak when only checking `broker.positions == {}`. Accepted and fixed by
  monkeypatching `broker.submit_order` to fail if called, while also capturing `classify_grade(..., entry_score_min=40)`.

## Task 22: Initial Gate State Contract Hardening

**Goal:** replace the initial gate helper's unstructured mutable dict with a typed state object and close the
`None -> round(None)` failure mode if future refactors accidentally skip state-producing stages.

**Files:**
- Modify: `engine/execute/execution/executor.py`
- Modify: `tests/test_executor_entry_pipeline.py`
- Modify: `tests/test_imp254_regime_side_gate.py`
- Modify: `tests/test_imp255_setup_quality_gate.py`

- [x] **Step 1: Add RED tests**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_initial_entry_gates_use_typed_state_context -q`
  failed while the runner context was still a `dict`.
- `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_blocks_when_initial_entry_gate_state_is_incomplete -q`
  failed with `TypeError: type NoneType doesn't define __round__ method`.
- `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_initial_gate_block_result_keeps_non_optional_defaults -q`
  failed while a direct early block returned `_InitialEntryGateResult(..., gate_score=None, q_cutoff=None)`.

- [x] **Step 2: Harden state contract**

Implemented:

- Added `_InitialEntryGateState`.
- `_run_initial_entry_gates(...)` now passes typed state into `run_entry_gate_stages(...)`.
- Missing `gate_score` / `q_cutoff` are defaulted to `0.0` / `0` before returning `_InitialEntryGateResult`.
- If no early block exists but state-producing stages did not fill required state, the helper returns
  `ExecutionReport(status="blocked", reason="initial_entry_gates_incomplete")` before grade.
- Added direct short-circuit coverage proving an early block prevents later initial gates, `classify_grade`,
  `_apply_entry_guards`, and broker submit.

Preserved:

- Legitimate numeric `0` values are not treated as missing; missing state is captured before default assignment.
- duplicate/maker guard, entry reprice, SEQ, structural stop, stop floor, low-vol, over-extension, fee-edge,
  sizing, final risk gate, and broker submit were not moved.
- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_executor_entry_pipeline.py -q` passed.
- `python3 -m pytest tests/test_executor.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_regime_engine_gate.py tests/test_reversal_entry_gate.py tests/test_support_resistance_gate.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py tests/test_path_gate_coverage_pin.py -q` passed.
- `python3 -m py_compile engine/execute/execution/executor.py engine/execute/execution/entry_pipeline.py tests/test_executor_entry_pipeline.py` passed.

Sub-agent review 2026-06-16:

- Safety identified the Optional contract leak; fixed with fail-closed incomplete-state handling and non-Optional
  defaults even on early block.
- QA confirmed the requested focused tests are covered after adding incomplete-state and direct early-block
  short-circuit tests.

## Task 23: Initial Gate Stage Builder Boundary

**Goal:** split stage construction from stage execution for the initial executor gate group. This makes the current
gate membership explicit before any future gate is added to the entry pipeline facade.

**Files:**
- Modify: `engine/execute/execution/executor.py`
- Modify: `tests/test_executor_entry_pipeline.py`
- Modify: `tests/test_imp254_regime_side_gate.py`
- Modify: `tests/test_imp255_setup_quality_gate.py`

- [x] **Step 1: Add RED test**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_initial_gate_runner_uses_stage_builder -q`
  failed while `_run_initial_entry_gates(...)` still built the inline stage tuple directly.

- [x] **Step 2: Extract stage builder**

Implemented:

- Added `Executor._build_initial_entry_gate_stages(...)`.
- `_run_initial_entry_gates(...)` now only creates state, calls `run_entry_gate_stages(...)`, applies fail-closed
  incomplete-state handling, and returns `_InitialEntryGateResult`.
- Updated regime-side/setup-quality source pins to inspect the builder boundary plus downstream grade usage.

Preserved:

- Initial gate order remains `regime_engine -> regime_side -> reversal -> support_resistance -> setup_quality`.
- `gate_score` and `q_cutoff` propagation are unchanged.
- incomplete state still returns `initial_entry_gates_incomplete` before grade.
- duplicate/maker guard, entry reprice, SEQ, structural stop, stop floor, low-vol, over-extension, fee-edge,
  sizing, final risk gate, and broker submit were not moved.
- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_initial_gate_runner_uses_stage_builder -q` failed before implementation and passed after implementation.
- `python3 -m pytest tests/test_executor_entry_pipeline.py -q` passed.
- `python3 -m pytest tests/test_executor.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_regime_engine_gate.py tests/test_reversal_entry_gate.py tests/test_support_resistance_gate.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py tests/test_path_gate_coverage_pin.py -q` passed.
- `python3 -m py_compile engine/execute/execution/executor.py engine/execute/execution/entry_pipeline.py tests/test_executor_entry_pipeline.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py` passed.

Sub-agent review 2026-06-16:

- QA reported coverage is sufficient and no additional focused test is needed.
- Execution/Safety reviewer reported no S0/S1 findings. Only S2 is the standing deployment-scope issue:
  `engine/execute/execution/entry_pipeline.py`, `tests/test_entry_pipeline_facade.py`, and `tests/test_executor_entry_pipeline.py`
  remain untracked and must be included with `executor.py` in any commit/deployment bundle.

## Task 24: Entry Pipeline Support Type Ownership

**Goal:** move the initial entry gate state/result support types out of `executor.py` and into
`engine.execute.execution.entry_pipeline`, so the entry pipeline facade owns its shared contracts.

**Files:**
- Modify: `engine/execute/execution/entry_pipeline.py`
- Modify: `engine/execute/execution/executor.py`
- Modify: `tests/test_entry_pipeline_facade.py`
- Modify: `tests/test_executor_entry_pipeline.py`

- [x] **Step 1: Add RED test**

RED verified 2026-06-16:

- `python3 -m pytest tests/test_entry_pipeline_facade.py::test_entry_pipeline_exports_initial_gate_state_contract -q`
  failed with `ImportError` because `InitialEntryGateState` and `InitialEntryGateResult` were not exported from
  `engine.execute.execution.entry_pipeline`.

- [x] **Step 2: Move support type ownership**

Implemented:

- Added `InitialEntryGateState` to `engine/execute/execution/entry_pipeline.py`.
- Added `InitialEntryGateResult` to `engine/execute/execution/entry_pipeline.py`.
- `executor.py` imports these public contracts as private aliases to minimize churn inside executor internals.
- Updated executor focused tests to expect the public type name `InitialEntryGateState`.

Preserved:

- `entry_pipeline.py` remains pure: stdlib-only, no executor import, no broker/risk/order/env dependency.
- no circular import was introduced.
- no `.env`, broker route, risk rule, order route, mainnet policy, or runtime process changed.
- duplicate/maker guard, entry reprice, SEQ, structural stop, stop floor, low-vol, over-extension, fee-edge,
  sizing, final risk gate, and broker submit were not moved.

- [x] **Step 3: Verify**

Verified 2026-06-16:

- `python3 -m pytest tests/test_entry_pipeline_facade.py::test_entry_pipeline_exports_initial_gate_state_contract -q` failed before implementation and passed after implementation.
- `python3 -m pytest tests/test_entry_pipeline_facade.py tests/test_executor_entry_pipeline.py -q` passed.
- `python3 -m pytest tests/test_executor.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_regime_engine_gate.py tests/test_reversal_entry_gate.py tests/test_support_resistance_gate.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py tests/test_path_gate_coverage_pin.py -q` passed.
- `python3 -m py_compile engine/execute/execution/entry_pipeline.py engine/execute/execution/executor.py tests/test_entry_pipeline_facade.py tests/test_executor_entry_pipeline.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py` passed.

Sub-agent review 2026-06-16:

- QA reported no additional focused test is needed.
- Execution/Safety reviewer reported no S0/S1. Only S2 is the standing deployment-scope issue: the untracked runtime
  module `engine/execute/execution/entry_pipeline.py` must be included with `executor.py` in any commit/deployment bundle.

## Task 25: Grade Decision Ownership in Initial Entry Pipeline

**Goal:** move grade classification ownership into the initial entry pipeline result while preserving the existing
downstream order: `setup_quality -> grade -> duplicate/maker guard -> entry_reprice -> SEQ`. Broker, risk, sizing,
and order submit paths remain outside this refactor.

**Files:**
- Modify: `engine/execute/execution/entry_pipeline.py`
- Modify: `engine/execute/execution/executor.py`
- Modify: `tests/test_entry_pipeline_facade.py`
- Modify: `tests/test_executor_entry_pipeline.py`
- Modify: `tests/test_imp254_regime_side_gate.py`
- Modify: `tests/test_imp255_setup_quality_gate.py`

- [x] **Step 1: Add RED tests**

RED verified 2026-06-17:

- `python3 -m pytest tests/test_entry_pipeline_facade.py::test_entry_pipeline_exports_initial_gate_state_contract tests/test_executor_entry_pipeline.py::test_executor_uses_initial_entry_gate_grade_decision_before_duplicate_guard -q`
  failed before implementation because `InitialEntryGateState` had no `grade_decision` contract and
  `_run_initial_entry_gates(...)` did not accept/pass grade style and regime.

- [x] **Step 2: Move grade classification into the initial entry pipeline result**

Implemented:

- `InitialEntryGateState` and `InitialEntryGateResult` now carry optional `grade_decision`.
- `Executor._run_initial_entry_gates(...)` now receives `grade_style` and `grade_regime`, runs
  `classify_grade(...)` after `setup_quality` supplies `gate_score/q_cutoff`, and returns the decision through
  `_InitialEntryGateResult`.
- `_execute_signal_locked(...)` consumes `initial_gates.grade_decision` instead of calling `classify_grade(...)`
  directly.
- Added fail-closed handling for an impossible missing-grade result: `initial_entry_grade_missing`.

Preserved:

- Initial gate order remains `regime_engine -> regime_side -> reversal -> support_resistance -> setup_quality -> grade`.
- Downstream order remains `duplicate/maker guard -> entry_reprice -> SEQ`.
- grade C blocks before duplicate/maker guard, entry reprice, SEQ, sizing, risk gate, and broker submit.
- no `.env`, broker route, risk rule, order route, mainnet policy, runtime process, or submit path changed.

- [x] **Step 3: Add safety-review regression coverage**

Implemented after sub-agent safety review:

- `test_executor_blocks_missing_initial_entry_grade_before_downstream_gates`
- `test_executor_grade_c_from_initial_pipeline_blocks_before_downstream_gates`
- `test_executor_preserves_downstream_order_after_initial_pipeline_grade`

These pin the missing-grade fail-closed path, grade-C short-circuit, and the allow-path order
`initial_pipeline -> entry_guards -> entry_reprice -> seq`.

- [x] **Step 4: Verify**

Verified 2026-06-17:

- `python3 -m pytest tests/test_executor_entry_pipeline.py::test_executor_blocks_missing_initial_entry_grade_before_downstream_gates tests/test_executor_entry_pipeline.py::test_executor_grade_c_from_initial_pipeline_blocks_before_downstream_gates tests/test_executor_entry_pipeline.py::test_executor_preserves_downstream_order_after_initial_pipeline_grade -q` passed.
- `python3 -m pytest tests/test_executor.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_regime_engine_gate.py tests/test_reversal_entry_gate.py tests/test_support_resistance_gate.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py tests/test_path_gate_coverage_pin.py -q` passed.
- `python3 -m py_compile engine/execute/execution/executor.py engine/execute/execution/entry_pipeline.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py` passed.
- `python3 scripts/safety_invariant_check.py --paths engine/execute/execution/executor.py engine/execute/execution/entry_pipeline.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py` passed.
- `python3 scripts/aibrain_validate_state.py && python3 scripts/aibrain_manifest.py --verify` passed.
- `git diff --check -- engine/execute/execution/executor.py engine/execute/execution/entry_pipeline.py tests/test_executor_entry_pipeline.py tests/test_entry_pipeline_facade.py tests/test_imp254_regime_side_gate.py tests/test_imp255_setup_quality_gate.py docs/superpowers/plans/2026-06-16-system-cleanup.md` passed.
- `python3 scripts/phase_3r_validate.py --json` completed with verdict `partial`: one bot process, post-patch process,
  clean ledger, controls ready, and entry-floor evidence were present; entry-link, secured-BE, and trail-ratchet
  evidence were not present.

Sub-agent review 2026-06-17:

- Execution/Safety reviewer reported no S0/S1 findings.
- S2 deployment-scope finding remains: include `engine/execute/execution/entry_pipeline.py` with `executor.py` in any
  commit/deployment bundle.
- S3 documentation drift was addressed by this Task 25 entry and the session result.

## Task 26: Env Governance Parser and Flag Semantics SSOT

**Goal:** continue shrinking env sprawl by moving `.env` parsing and boolean flag interpretation into
`engine.infra.ops.crypto_env_governance`, and by preventing generic `_ENABLED` keys from being hidden as fixed numeric
parameters.

**Files:**
- Modify: `engine/infra/ops/crypto_env_governance.py`
- Modify: `engine/infra/ops/crypto_dashboard_env.py`
- Modify: `tests/test_crypto_env_governance.py`

- [x] **Step 1: Add RED tests**

RED verified 2026-06-17:

- `python3 -m pytest tests/test_crypto_env_governance.py::test_env_governance_does_not_hide_enabled_flags_as_fixed_parameters tests/test_crypto_env_governance.py::test_env_governance_owns_env_parser_and_flag_semantics -q`
  failed before implementation with `ImportError` because `crypto_env_flag` was not exported by
  `engine.infra.ops.crypto_env_governance`.

- [x] **Step 2: Move parser and flag semantics into governance**

Implemented:

- Added `load_crypto_env(...)` as the governance-owned `.env` parser alias for `load_env_key_values(...)`.
- Added `crypto_env_flag(...)` with runtime `os.environ` override semantics and explicit true/false token handling.
- Changed `engine.infra.ops.crypto_dashboard_env` to import and re-export the governance-owned parser and flag helper instead
  of keeping a separate implementation.

- [x] **Step 3: Tighten `_ENABLED` classification**

Implemented:

- Reordered classification so app and gate families are evaluated before scalar fixed-parameter markers.
- Added app markers for AI/LLM/news/feed-owned env keys.
- Added gate/system markers for filter, promotion, scheduler, and evolution-owned env keys.
- Verified active `.env` remains accepted while keys previously hidden as fixed are classified as app/gate:
  `CRYPTO_BREAKEVEN_R_ENABLED`, `CRYPTO_RSI_TIER_FILTER_ENABLED`, `CRYPTO_NEWS_FEED_ENABLED`,
  `CRYPTO_AINC_NEWS_CONTEXT_ENABLED`.

Preserved:

- no `.env` values changed.
- no broker, risk, order, mainnet, runtime process, or strategy execution path changed.
- dashboard helpers preserve file-value parsing plus runtime environment override semantics.

- [x] **Step 4: Verify**

Verified 2026-06-17:

- `python3 -m pytest tests/test_crypto_env_governance.py::test_env_governance_does_not_hide_enabled_flags_as_fixed_parameters tests/test_crypto_env_governance.py::test_env_governance_owns_env_parser_and_flag_semantics -q` passed.
- `python3 -m pytest tests/test_crypto_env_governance.py tests/test_crypto_dashboard_state.py::test_is_paper_broker_and_active_modes_from_crypto_broker -q` passed.
- `python3 -m pytest tests/test_crypto_env_governance.py tests/test_crypto_dashboard_state.py -q` passed.
- `python3 -m py_compile engine/infra/ops/crypto_env_governance.py engine/infra/ops/crypto_dashboard_env.py engine/infra/ops/crypto_dashboard_state.py engine/infra/ops/crypto_dashboard_algorithms.py tests/test_crypto_env_governance.py tests/test_crypto_dashboard_state.py` passed.
- Active `.env` classification check: 191 parsed keys, 0 disallowed; categories changed to app 31, engine 43,
  fixed 18, gate 62, non_crypto 37.

Known non-code verification note:

- `python3 -m pytest tests/test_crypto_dashboard_state.py tests/test_crypto_env_governance.py tests/test_crypto_dashboard_algorithms.py -q`
  was not a valid command because `tests/test_crypto_dashboard_algorithms.py` does not exist in this repo.

Rollback:

- Revert this task's changes to `engine/infra/ops/crypto_env_governance.py`, `engine/infra/ops/crypto_dashboard_env.py`, and
  `tests/test_crypto_env_governance.py`. No `.env` rollback is needed because `.env` values were not changed.

## Task 27: Env Surface Report Registry and LLM Default-On Absorption

**Goal:** add an automatic env surface report/registry to `engine.infra.ops.crypto_env_governance`, then remove approved
false `.env` overrides that were blocking code-default ON LLM sanity checks.

**Files:**
- Modify: `engine/infra/ops/crypto_env_governance.py`
- Modify: `tests/test_crypto_env_governance.py`
- Modify: `.env` (not staged because it contains secrets)
- Modify: `docs/superpowers/plans/2026-06-16-system-cleanup.md`

- [x] **Step 1: Add RED tests for usage scanning and surface report**

RED verified 2026-06-17:

- `python3 -m pytest tests/test_crypto_env_governance.py::test_env_governance_scans_crypto_env_usage_defaults tests/test_crypto_env_governance.py::test_env_surface_report_classifies_operator_system_and_review_candidates -q`
  failed before implementation because `build_env_surface_report` and `collect_crypto_env_usages_from_text` were not
  exported by `engine.infra.ops.crypto_env_governance`.

- [x] **Step 2: Implement env usage scanner and report registry**

Implemented:

- Added `EnvKeyUsage` and `EnvSurfaceEntry`.
- Added `collect_crypto_env_usages_from_text(...)` and `collect_crypto_env_usages(...)` for literal `CRYPTO_*`
  reads in `os.getenv(...)`, `os.environ.get(...)`, `_env_flag(...)`, `_env_bool(...)`, `_env_int(...)`,
  `_env_float(...)`, and `_truthy_env(...)`.
- Added `build_env_surface_report(...)` to classify env keys into:
  `operator_knob`, `system_default`, `removal_candidate`, or `review_required`.
- Added data-gated protection for `CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED` so it is reported as review-required, not
  auto-removal.

- [x] **Step 3: Fix scanner false positive**

RED verified 2026-06-17:

- `python3 -m pytest tests/test_crypto_env_governance.py::test_env_governance_scans_crypto_env_usage_defaults -q`
  failed because `_truthy_env("CRYPTO_ORPHAN_AUTO_CLOSE")` was not recognized as an env consumer.

Implemented:

- Included `_truthy_env(...)` in the scanner reader allowlist.
- `CRYPTO_ORPHAN_AUTO_CLOSE` now reports as `review_required` with a real consumer in
  `engine/learn/review/orphan_closer.py`, not as consumer-missing removal.

- [x] **Step 4: Remove approved false LLM env overrides**

Implemented in `.env`:

- Removed `CRYPTO_LLM_ENTRY_PC_ENABLED=0`.
- Removed `CRYPTO_LLM_EXIT_SANITY_ENABLED=0`.
- Left a comment that both now use code default ON.

Preserved:

- no API keys, tokens, provider URLs, or model names changed.
- no broker, risk, order submit, mainnet policy, or runtime process changed.
- `CRYPTO_ORPHAN_AUTO_CLOSE=0` and `CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED=0` were not removed in this slice:
  orphan auto-close touches ledger repair semantics, and weapon weights remain data-gated by the Phase board.

- [x] **Step 5: Verify**

Verified 2026-06-17:

- `python3 -m pytest tests/test_crypto_env_governance.py::test_env_governance_scans_crypto_env_usage_defaults tests/test_crypto_env_governance.py::test_env_surface_report_classifies_operator_system_and_review_candidates tests/test_crypto_env_governance.py::test_active_env_has_no_disallowed_crypto_toggles -q` passed.
- `python3 -m pytest tests/test_crypto_env_governance.py tests/test_llm_executor_integration.py tests/test_llm_exit_sanity_integration.py tests/test_llm_async_check.py -q` passed.
- `python3 -m py_compile engine/infra/ops/crypto_env_governance.py tests/test_crypto_env_governance.py utils/llm_async_check.py engine/execute/execution/position_monitor.py engine/execute/execution/executor.py` passed.
- Active report check after `.env` edit:
  `CRYPTO_LLM_ENTRY_PC_ENABLED` and `CRYPTO_LLM_EXIT_SANITY_ENABLED` are absent from `.env`, bucket
  `system_default`, default state `true`; false-like crypto keys remaining are
  `CRYPTO_ORPHAN_AUTO_CLOSE` and `CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED`.

Rollback:

- Re-add `CRYPTO_LLM_ENTRY_PC_ENABLED=0` and `CRYPTO_LLM_EXIT_SANITY_ENABLED=0` to `.env` if the LLM path needs to be
  disabled again, then restart the bot. Revert the code/test/doc changes for the report registry if needed.

## Task 28: Exit Profile Default-System Absorption

**Goal:** stop treating `exit_profile` as a dormant opt-in feature and make engine/style-specific exit behavior part
of the default trading system.

**Files:**
- Modify: `engine/execute/execution/exit_profile.py`
- Modify: `tests/test_exit_profile.py`
- Modify: `docs/superpowers/plans/2026-06-16-system-cleanup.md`

- [x] **Step 1: Add RED test**

RED verified 2026-06-17:

- `python3 -m pytest tests/test_exit_profile.py::test_profile_default_on_without_env -q` failed because
  `CRYPTO_EXIT_PROFILE_ENABLED` was absent and `exit_profile.is_exit_profile_enabled()` defaulted to OFF.

- [x] **Step 2: Make exit profile default ON**

Implemented:

- `is_exit_profile_enabled()` now defaults ON when `CRYPTO_EXIT_PROFILE_ENABLED` is absent.
- Explicit env OFF (`0/false/no/off/empty`) remains as a rollback/diagnostic path only.
- Updated module docstring from opt-in wording to default-system wording.

Preserved:

- no `.env` value changed for this task.
- no broker route, risk bypass, order submit, mainnet policy, or runtime process changed.
- existing explicit-off behavior remains covered by `test_profile_off_returns_default`.

- [x] **Step 3: Verify**

Verified 2026-06-17:

- `python3 -m pytest tests/test_exit_profile.py tests/test_extend_horizon_trade_style_enum.py -q` passed.
- `python3 -m py_compile engine/execute/execution/exit_profile.py tests/test_exit_profile.py` passed.
- Env surface report now classifies `CRYPTO_EXIT_PROFILE_ENABLED` as `system_default`, absent from `.env`,
  default state `true`, usage count 1.

Rollback:

- Set `CRYPTO_EXIT_PROFILE_ENABLED=0` in `.env` and restart the bot, or revert this task's changes.

## Task 29: Active Env Default-System Absorption Sweep

**Goal:** stop using active `.env` feature toggles as the trading-system preset. Promote already-enabled system
values into code defaults, remove the `.env` override lines, and keep explicit OFF only as temporary rollback.

**Files:**
- Modify: `engine/infra/ops/crypto_env_governance.py`
- Modify: `engine/infra/ops/crypto_optional_engines.py`
- Modify: default-owning execution/risk/signal/AI modules
- Modify: focused tests for the changed defaults
- Modify: `.env`
- Modify: `pipeline/improvements/PHASE_STATUS.md`
- Create: `pipeline/results/session_20260617_env_default_system_absorption.md`

- [x] **Step 1: Add RED guard**

RED verified 2026-06-17:

- `python3 -m pytest tests/test_crypto_env_governance.py::test_default_system_values_are_code_defaults_not_env_overrides -q`
  failed because active system keys were still present in `.env`.

- [x] **Step 2: Promote active env values to code defaults**

Implemented:

- Added `DEFAULT_SYSTEM_ENV_VALUES` and optional-engine default registry in `crypto_env_governance`.
- Made optional signal-engine registry default ON.
- Promoted active system defaults for BE-R, fee-aware BE, dynamic slippage, grade sizing, reverse exit, dynamic TP2,
  ladder planning, trailing dynamic mult, triple-barrier per-engine/fill-grace, exit-vol observe modes, D8 observe,
  native disaster stop, promotion trend flip, regime engine observe, AI native, async LLM, news context/feed,
  relative strength, session dynamic observe, orphan advisory detection, and learned weapon-weight application.
- Removed the corresponding active `.env` override lines.
- Left operator/provider/secret/scalar knobs in `.env`.

- [x] **Step 3: Fix scanner false positives**

Implemented:

- `collect_crypto_env_usages(...)` now accounts for optional engine registry usage.
- Added `_flag_on(...)` reader support.
- Added synthetic usage for constant-based native disaster stop env reads.

- [x] **Step 4: Verify**

Verified 2026-06-17:

- `python3 -m pytest tests/test_crypto_env_governance.py::test_default_system_values_are_code_defaults_not_env_overrides -q` passed.
- `python3 -m pytest tests/test_crypto_env_governance.py tests/test_b1_b2_b3_runtime_registration.py tests/test_imp061_breakeven_r.py tests/test_dynamic_tp_reanchor.py tests/test_imp290_fill_grace.py tests/test_promotion_trend_gate.py tests/test_regime_engine_gate.py tests/test_d8_regime_limits.py tests/test_imp_a2_limit_and_native_protection.py tests/test_news_integration.py tests/test_imp_b1_keltner_rsi_signal.py tests/test_imp_b2_alma_stoch_signal.py tests/test_imp_b3_liquidity_gap_signal.py -q` passed.
- `python3 -m pytest tests/test_crypto_env_governance.py tests/test_singleton_guard_and_orphan_closer.py tests/test_weapon_weights_store.py -q` passed.
- Active report check after `.env` edit: false-like active `CRYPTO_*` keys = `[]`.

Rollback:

- For an individual absorbed system default, set the corresponding `CRYPTO_*` key to `0`/`off` in `.env` and restart.
  This is a temporary rollback/diagnostic path, not a separate trading method.
