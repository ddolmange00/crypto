---
type: session_result
status: approved
date: 2026-07-30
component: 02_levels
scope: D02-02 approval fold and D02-03 time PIT provenance publication identity design
---

# D02-03 — 시간·PIT·provenance·publication identity

## Status

- D02-02 승인 범위를 Goal/plan에 fold했다. A26/A34는 계속 OPEN이다.
- D02-03 A1~A29는 대표님이 2026-07-30 **승인**했다.
- 승인은 설계 결정에 한정되며 current implementation, target store, consumer cutover, D02-04~09, Phase 완료를 주장하지 않는다.

## Current-tree evidence

- current snapshot/book은 captured-at와 coherent watermark, closed candle, confirmed swing, naked POC lifecycle guard를 가진다.
- current `Level.id`는 price-coordinate locator이며 replay-grade structural identity가 아니다.
- scan persistence는 bounded lossy observation summary이고 full LevelBook authority가 아니다.
- manage는 latest snapshot을 읽어 LevelBook을 재조립하는 transitional seam이다.
- full LevelBook canonical codec, durable publication/receipt, correction/revision conflict replay는 inspected
  `auto_trade/{levels,app,infra}` scope에서 찾지 못했다.

## Proposed design

- root source, root analysis, derived stage, append-sequence, relation/query, consumer decision clock을 분리했다.
- root cutoff 뒤 계산된 derived book은 exact root dependency closure를 유지하는 `DerivedAnalysisStageManifest`와 later
  consumer cutoff로만 pin하며 root AnalysisSnapshot을 사후 수정하지 않는다.
- D01 `PublicationReadBoundary`를 assembly/lineage/relation/query/replay에 상속했다.
- provenance를 typed dependency DAG와 `FactAccessManifest` exact closure로 고정했다.
- logical coordinate, structure lineage, content, publication, store order, relation/query/UI projection identity를 분리했다.
- real commit completion wall time을 transaction 내부에 미리 쓰는 모순을 제거하고 committed append sequence를 durable
  visibility authority로 정의했다.
- deterministic commit key, generation/slot/lineage CAS, retry/crash/fork conflict 규칙을 등록했다.
- PREPARED→VISIBLE→COMMITTED를 분리하고 post-visibility 관측시각, availability-proof sequence, cutoff 시점 boundary를
  함께 요구해 precommit/previsibility availability 소급을 제거했다.
- sealed root generation과 OPEN derived-stage token을 분리하고 logical coordinate에 lineage/read-boundary basis를 포함했다.
- read boundary를 각 assembly/consumer/relation/query operation 시작 전에 봉인해 mid-stage availability admission을 막았다.
- relation mark freshness/alignment와 CODEC/STATE/SEMANTIC/COUNTERFACTUAL replay 4등급을 등록했다.

## Independent review

- roles: current-tree auditor, QA cross-contract reviewer, safety hostile reviewer.
- pre-draft accepted findings: derived cutoff paradox, commit timestamp paradox, missing idempotency/generation/lineage CAS,
  precommit visibility, read-boundary/correction pinning, digest domain separation, stale relation mark, replay-grade omission.
- all accepted findings were incorporated into `01_flow_V3/02_levels/CODEX_DESIGN.md` §24~31.
- first re-review found S0 1 and S1 contract defects; all were reworked before the final re-review.
- final independent gate: safety **S0=0/S1=0 ACCEPT**; QA receipt/availability/digest findings closed in the saved revision;
  current-tree audit의 마지막 store-ordering identity 오기도 3-sequence domain으로 교정했다.

## Skills used

- `writing-plans`: approved D02-02 target을 Goal/plan의 concrete file/contract/closure task로 fold.
- `requesting-code-review`: QA, safety, current-tree auditor에게 pre-draft와 amendment 후 반복 독립검수 요청.
- `verification-before-completion`: 최종 저장 상태에서 테스트·compile·safety·prompt drift·link·diff를 fresh 실행.

## Files changed

- `01_flow_V3/02_levels/CODEX_DESIGN.md`
- `01_flow_V3/02_levels/Goal.md`
- `01_flow_V3/02_levels/plan.md`
- `01_flow_V3/CODEX_SYSTEM_DESIGN.md`
- `pipeline/results/session_20260730_codex_levels_d02_03.md`

## Verification

- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=00_auto_trade/src python3 -m pytest -p no:cacheprovider -q tests/auto_trade/levels`
  — exit 0, 100%; LibreSSL 환경 warning만 발생.
- `PYTHONDONTWRITEBYTECODE=1 python3 -m py_compile .../app/scan.py .../app/snapshot_registry.py` — exit 0.
- `python3 scripts/diagnostics/safety_invariant_check.py --paths ...` — `PASS`, exit 0.
- `python3 scripts/diagnostics/prompt_drift_audit.py` — `PASS`, exit 0.
- local relative-link verifier — 5 files, missing links 0, exit 0.
- `python3 scripts/research/session_bootstrap.py` — Phase 2, paper-shadow/public-data boundary 재확인, exit 0.
- `git diff --check` — exit 0.

## Phase impact

- Phase status unchanged. This is design/governance work, not implementation completion.

## Deferred

- D02-01 A18/A21: D05/D06 cross-layer fold.
- D02-02 A26: D03/D04/D05/D06/D08/D09 identity inheritance fold.
- D02-02 A34: D02-05 liquidation-density disposition.
- D02-04 lineage/structure identity recipe and all implementation/acceptance work.
