## Work goal

대표님 지시: `.env`에 남는 것은 engine, gate, app/provider/key, 주요 고정 수치뿐이어야 한다. 개별 IMP ON/OFF 토글이 `.env`에서 운영 구조처럼 남아 따로 놀지 않도록 active `.env` 표면을 줄인다.

## Scope

- Modified active `.env`.
- Added governance helper/test:
  - `engine/infra/ops/crypto_env_governance.py`
  - `tests/test_crypto_env_governance.py`
- Did not print secret values.
- Did not start/restart runtime.
- Did not change broker, order, risk, or execution code.

## Goal contract

- Outcome: active `.env` has no disallowed `CRYPTO_*` keys outside `engine`, `gate`, `app`, and `fixed` categories.
- Verification: RED/GREEN governance test, key count, category count, backup checksum, safety/prompt/manifest checks.
- Constraints: no Binance mainnet/live order, no secret value logging, no runtime restart, no risk/kill/duplicate bypass.
- Boundary: `.env`, governance helper/test, cleanup plan, and this session result.

## RED / GREEN evidence

- RED command:
  - `python3 -m pytest tests/test_crypto_env_governance.py -q`
- RED result:
  - failed before implementation because `engine.infra.ops.crypto_env_governance` did not exist.
- Intermediate result:
  - after helper implementation, active `.env` had 31 disallowed keys under the initial strict classifier.
  - after preserving current behavior-sensitive engine/gate/app categories, 13 redundant/disallowed default-equivalent keys remained.
- GREEN result:
  - after active `.env` prune, `python3 -m pytest tests/test_crypto_env_governance.py -q` passed.

## Removed from active `.env`

Values are intentionally not recorded. Removed key names:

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

Reason: these are outside the allowed active-env surface and match current code defaults or system-default behavior. They should not remain as permanent operator toggles.

## Preserved

Behavior-sensitive keys that would change next-restart behavior were not removed merely to reduce count. Examples include app integration, engine/data engine, gate/manage, and fixed parameter controls. After prune, governance categories were:

- `app`: 16
- `engine`: 43
- `fixed`: 65
- `gate`: 33
- `disallowed`: 0

## Backup

- Pre-prune active `.env` backup:
  - `/Users/ljm/CRYPTO_PROJECT_PRIVATE_ARCHIVE/env_prune_20260616_134939/.env.before_imp_toggle_prune`
- Checksum command:
  - `cd /Users/ljm/CRYPTO_PROJECT_PRIVATE_ARCHIVE/env_prune_20260616_134939 && shasum -a 256 -c SHA256SUMS.txt`
- Result:
  - `.env.before_imp_toggle_prune: OK`

## Verification

- Active `.env` `CRYPTO_*` key count: 170 -> 157.
- `python3 -m pytest tests/test_crypto_env_governance.py -q`
  - PASS: 2 tests.
- `python3 -m pytest tests/test_crypto_env_governance.py tests/test_b1_b2_b3_runtime_registration.py tests/test_epoch_metrics.py tests/test_crypto_dashboard_state.py -q`
  - PASS: 94 tests.
- `python3 -m py_compile engine/infra/ops/crypto_env_governance.py tests/test_crypto_env_governance.py`
  - PASS.
- `python3 scripts/safety_invariant_check.py --json`
  - PASS: `[]`.
- `python3 scripts/prompt_drift_audit.py`
  - PASS.
- `python3 scripts/aibrain_manifest.py --verify`
  - PASS: engine manifest OK.
- `python3 - <<'PY' ... classify_env(...)`
  - Result: `crypto_keys 157`, `disallowed 0`, `app 16`, `engine 43`, `fixed 65`, `gate 33`.
- `git diff --check -- .env engine/infra/ops/crypto_env_governance.py tests/test_crypto_env_governance.py docs/superpowers/plans/2026-06-16-system-cleanup.md pipeline/results/session_20260616_env_surface_prune.md`
  - PASS.

## Safety review

- Active `.env` changed: yes, by removing 13 redundant/disallowed keys.
- Secret values printed: no.
- Runtime process started/restarted: no.
- Broker/order/risk code changed: no.
- Mainnet/live execution touched: no.

## Rollback

Restore `/Users/ljm/CRYPTO_PROJECT_PRIVATE_ARCHIVE/env_prune_20260616_134939/.env.before_imp_toggle_prune` to `/Users/ljm/CRYPTO_PROJECT/.env`, then rerun `python3 scripts/safety_invariant_check.py --json`.
