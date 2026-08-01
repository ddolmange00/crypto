---
type: session_result
status: approved
date: 2026-07-30
component: 02_levels
scope: D02-03 approval fold and D02-04 identity role reference-relative view design
---

# D02-04 — Level identity·구조 role·reference-relative view

## Status

- D02-03 A1~A29 대표님 승인을 CODEX_DESIGN/Goal/plan/system/session에 동기화했다.
- D02-04 A1~A38은 독립검수 완료 후 대표님이 2026-07-30 **승인**했다.
- 승인은 identity/revision/relation/anchor-reference 설계에 한정된다.
- current implementation, cross-layer I/O, D02-05~09, Phase 완료를 주장하지 않는다.

## Current-tree evidence

- current `Level.id`는 symbol/timeframe/kind/`.12g` price의 16-hex locator이며 band/evidence/provenance revision identity가 아니다.
- current SUPPORT/RESISTANCE는 build mark 기준 frozen partition이고 later query mark에 따라 재project되지 않는다.
- VPVR/SWING family-local clustering은 operational이나 cross-family/TF merge와 lineage revision/tombstone은 inspected scope에서 찾지 못했다.
- Scenario/Entry/Manage는 raw anchor ID/copied band/latest rebuild seam을 사용하며 exact book/structure revision/query ref를 보존하지 않는다.

## Proposed design

- candidate, canonical merged candidate, structural lineage/revision을 분리했다.
- structural kind/capability/origin, reference relation, strategy anchor semantic role을 분리했다.
- continuation/birth/revision/tombstone/merge/split/revival state machine과 whole-manifest CAS를 정의했다.
- band-relative BELOW/OVERLAPS/ABOVE view와 support/resistance compatibility projection을 정의했다.
- query hit identity, immutable birth `StructuralAnchorRef`, separate current revalidation proof를 정의했다.
- 05/06/08/09의 no-reselection/no-latest/historical-current split 의무를 등록했다.
- source correction, terminal lifecycle digest, all-member tombstone closure, lineage-set/candidate-consumption CAS를 정의했다.
- economic risk-increase를 max-over-transition-path로 판정하고 successor protection armed-before-retire 및 claim-bound
  one-time proof를 handoff obligation으로 등록했다.

## Independent review

- current-tree auditor: identity/role/query/lifecycle/merge/test inventory.
- QA: locator collision, query tie, scenario digest, role type confusion, 05/08 ref gaps.
- safety: birth/current substitution, late-evidence prefix mutation, multi-lineage CAS, merge/split and stale successor policy.
- pre-draft와 3차 후속 검수에서 semantic/execution 혼합, query semantic tie, correction 전이, concurrent birth,
  lifecycle digest, composite tombstone, transition-path peak risk, full anchor revision ref 등 accepted S0/S1을 발견했다.
- accepted finding은 모두 schema/state machine/acceptance/결정표에 반영했고 같은 검수자가 수정본을 다시 확인했다.
- 최종 역할 기반 판정: current-tree auditor `READY (S0 0/S1 0/fact error 0)`, QA `READY (S0 0/S1 0)`,
  safety `READY (S0 0/S1 0)`.
- 로컬 `/indie-review`는 전체 파일 23,108-token 입력이 4,096-token context를 초과해 첫 호출이 실패했다. §35~43을
  세 구간으로 나눈 local-only deepseek-r1:7b 호출은 모두 exit 0. 출력은 current mark/SUPPORT/RESISTANCE를 semantic
  identity에 넣으라는 등 명시 불변식과 반대이거나 exact line/반례 없는 일반론이라 실문서 대조 후 전부 `rejected`했다.
  disposition: `accepted 0 / uncertain 0 / rejected all`; 외부 provider/전송 없음.

## Files changed

- `01_flow_V3/02_levels/CODEX_DESIGN.md`
- `01_flow_V3/02_levels/Goal.md`
- `01_flow_V3/02_levels/plan.md`
- `01_flow_V3/CODEX_SYSTEM_DESIGN.md`
- `pipeline/results/session_20260730_codex_levels_d02_03.md`
- `pipeline/results/session_20260730_codex_levels_d02_04.md`

## Verification

- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=00_auto_trade/src python3 -m pytest -p no:cacheprovider -q tests/auto_trade/levels`
  → exit 0, 102 passed.
- `python3 -m py_compile .../app/scan.py .../app/snapshot_registry.py` → exit 0.
- `python3 scripts/diagnostics/safety_invariant_check.py --paths ...` → `PASS`.
- `python3 scripts/diagnostics/prompt_drift_audit.py` → `PASS`.
- `python3 scripts/research/session_bootstrap.py` → Phase 2, paper-shadow/mainnet public data only, orders/signing 0 확인.
- 6개 관련 문서 relative markdown link 검사 → `missing_links=0`.
- D02-04 결정표 count → `38`.
- `git diff --check` → exit 0.

## Phase impact

- Phase status unchanged. Design/governance only.

## Deferred

- D02-01 A18/A21 and D02-02 A26 cross-layer fold.
- D02-02 A34 liquidation-density disposition.
- D02-05 producer semantics, D02-06 merge/match recipe, D02-07 query policy, all implementation/cutover/evidence.
