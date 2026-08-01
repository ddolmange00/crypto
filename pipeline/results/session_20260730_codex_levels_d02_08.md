---
type: session_result
status: approved
date: 2026-07-30
component: 02_levels
scope: D02-07 approval fold and D02-08 code/store/atomic cutover design
---

# D02-08 — code·store·atomic cutover

## Status

- D02-07 A1~A42 대표님 승인을 CODEX_DESIGN/Goal/plan/system/session에 동기화했다.
- D02-08 A1~A46은 대표님이 2026-07-30 **승인**했고 authority docs에 `DECIDED`로 동기화했다.
- target code/store 구현, D05/D06 outbound approval, consumer cutover, D02-09 proof, Phase 완료를 주장하지 않는다.

## Current-tree evidence

- levels는 immutable model/pure builder/legacy query가 operational이나 target publication/query/store types는 inspected scope에서 찾지 못했다.
- scan은 in-memory LevelBook을 03/04에 전달하고, manage는 latest snapshot에서 book을 재조립한다.
- observation snapshot DB는 lossy/fail-soft/3-day UI projection이며 canonical authority가 아니다.
- scenario store의 one-transaction/CAS와 decision journal의 conflict/digest discipline은 재사용 가능하지만,
  scenario candidate `INSERT OR IGNORE`는 divergent payload를 구분하지 않는다.
- current bootstrap은 runtime/learning/observation을 별도 SQLite 파일로 나누므로 cross-file atomicity를 주장할 수 없다.

## Proposed design

- `levels/contracts.py`, `codec.py`, `assembly.py`, `publication.py`, typed `query.py`,
  `infra/level_publications.py`, `app/level_pipeline.py`로 owner를 분리한다.
- dedicated `levels.sqlite3`가 immutable content identity+location events, delivery/stage-slot/head/dependency/lineage/
  consumption/binding/receipt/outbox/quarantine/archive를 소유한다.
- committed head와 pending transition을 분리하고 PREPARED→VISIBLE→COMMITTED에서만 head를 advance한다.
- `CATALOG_TRANSITION|DERIVED_ARTIFACT` closed mutation tag로 query/relation/major가 base lineage/head/candidate를 변경하지 못하게 한다.
- current 03/04/08 query는 shared COMMITTED result route로 통일하고 owner store가 exact refs/actual-used facts를 저장한다.
- current atomic embed route는 0이며 C6+ activation은 D05/D06 승인+구현·07 exact-ref persistence를 hard predecessor로 삼는다.
- ENTRY/ADD exact refs는 effect owner transaction에 함께 쓰고, levels failure continuation은 committed protection/fill,
  full flatten, quantity-only reduce, risk-increasing order cancel로 제한한다.
- one composition target-only cutover, generated inventory closure, no runtime dual-write/shadow/cohort/env fallback을 사용한다.
- owner same-txn retention outbox/high-watermark/direct recheck와 cross-store `BackupSetManifest`를 사용하고 historical ref를
  재-mint하지 않는다. physical SQLite corruption은 whole epoch UNUSABLE이다.
- D02-09 hostile acceptance 40개와 D02-08 decisions A1~A46을 제안했다.

## Research

- current levels/scan/manage/snapshot registry/observation snapshot/scenario store/decision journal/bootstrap와 tests를 직접 조사했다.
- target type/store absence는 `00_auto_trade/src/auto_trade`와 `tests/auto_trade`의 exact symbol search 범위에서 판정했다.
- Exa actual call은 `mcp.exa.ai ENOTFOUND`; SQLite/Python 공식 URL fetch도 현재 네트워크에서 본문을 반환하지 않아
  외부 내용을 근거로 채택하지 않았다.

## Independent review

- pre-draft worker: current code/store inventory, exact 4+13+10/1 migration census, module/DAG proposal.
- pre-draft QA: pending-vs-committed head, same-transaction embed, immutable migration/retention, hostile matrix.
- pre-draft safety: latest rebuild/partial cutover S0, projection misuse, backup/capability/failure gates.
- post-draft worker 1차: S1 1/S2 2 accepted — research continuation, exact path matrix, plan/research sync; 모두 반영.
- post-draft QA 1차: S1 3/S2 6/S3 1 accepted — stage linearization, restore identity, D05/D06 경계, delivery ID/state,
  retry, consumption key, route XOR, retention shape, backup cut, quarantine shape; 모두 반영.
- post-draft safety 1차: S1 6 accepted — retention handshake, activation predecessor, continuation allowlist, corruption scope,
  capability boundary, typed PIT; 모두 반영.
- role recheck에서 추가로 나온 derived-artifact mutation tag, identity/location event 분리, schema cohort manifest,
  D02-only bootstrap capability adapter, exact file/path 및 research/plan sync를 반영했다.
- final QA recheck: **READY, S0 0/S1 0/S2 0**. mutation tag, identity/location events, cohort manifest, recovery token 폐쇄.
- final safety recheck: **READY, S0 0/S1 0/S2 0**. isolated D02 bootstrap capability gate와 general bootstrap edge gate 폐쇄.
- final worker recheck: **READY, S0 0/S1 0**. exact paths/plan/research sync 폐쇄; failure-table 요약 S2 1건은 즉시 반영.
- local model-independent review: `deepseek-r1:7b`과 `qwen2.5:14b`로 보완 session을 재실행했지만 둘 다
  review wrapper의 reasoning/content 필터 후 finding 본문이 0이었다. **uncertain/unusable**로 분류하고 READY 근거로 채택하지 않았다.

## Files changed

- `01_flow_V3/02_levels/CODEX_DESIGN.md`
- `01_flow_V3/02_levels/Goal.md`
- `01_flow_V3/02_levels/plan.md`
- `01_flow_V3/02_levels/research.md`
- `01_flow_V3/CODEX_SYSTEM_DESIGN.md`
- `pipeline/results/session_20260730_codex_levels_d02_07.md`
- `pipeline/results/session_20260730_codex_levels_d02_08.md`

## Verification

- role review: worker `READY`(non-blocking S2 문구 1건 반영), QA `READY`, safety `READY`; residual accepted S0/S1/S2 0.
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=00_auto_trade/src python3 -m pytest -p no:cacheprovider -q
  tests/auto_trade/levels tests/auto_trade/app/test_snapshot_registry.py tests/auto_trade/infra/test_scenario_store.py
  tests/auto_trade/infra/test_decision_journal.py tests/auto_trade/infra/test_observation_snapshots.py`
  → exit 0, collected/passed `194` (LibreSSL warning only).
- related app/infra 7 files `python3 -m py_compile` → exit 0.
- `safety_invariant_check.py --paths <7 docs/results + levels/app/store code> --skip-env-keys` → `PASS`.
- `prompt_drift_audit.py` → `PASS`.
- markdown local-link checker → `PASS (7 files, missing 0)`.
- decision audit → D02-07 `42 DECIDED`, D02-08 `46 DECIDED`, D02-09 acceptance `40`; 모두 contiguous/status exact.
- `session_bootstrap.py` → Phase 2, `paper-shadow @ mainnet public data`, 주문·서명 코드 0 재확인.
- `git diff --check` → exit 0.
- local model-independent wrapper 2회의 finding 본문 0은 `uncertain/unusable`로 분류해 승인 근거에서 제외했다.

## Phase impact

- Phase status unchanged. Design/governance only.

## Deferred

- D02-08 implementation.
- D02-09 executable acceptance/fault evidence.
- D02-01 A18/A21, D02-02 A26, D05/D06 outbound folds.
