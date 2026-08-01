---
type: session_result
status: approved
date: 2026-07-30
component: 02_levels
scope: D02-06 approval fold and D02-07 query geometry/consumer handoff design
---

# D02-07 — query geometry·consumer handoff

## Status

- D02-06 A1~A36 대표님 승인을 CODEX_DESIGN/Goal/plan/system/session에 동기화했다.
- D02-07 A1~A42는 독립검수 READY 후 **대표님 승인으로 DECIDED** 상태에 동기화했다.
- runtime/code 구현, consumer cutover, D02-08~09, Phase 완료를 주장하지 않는다.

## Current-tree evidence

- `nearest_support/resistance`: build-mark frozen role+mid 비교, raw `Level|None`.
- `levels_between`: mid-inclusive query이며 08 manage에서 live 소비.
- `invalidation_candidates`: side+entry-band filter가 구현·테스트됐지만 inspected production consumer는 찾지 못했다.
- 03/04는 raw supports/resistances/nodes를 직접 순회하고, 08은 latest snapshot으로 book을 재조립한다.
- current architecture tests는 callsite/kind census는 증명하지만 committed query result, PIT boundary,
  actual-used structure revision을 증명하지 않는다.
- `None`은 assessed empty와 unusable/unjudged/ambiguous를 구분하지 않아 clear-runway 오인 위험이 있다.

## Proposed design

- exact committed catalog/major ref, frozen boundary, generated consumer binding, PIT-authorized reference geometry,
  component/quarantine closure를 immutable invocation manifest로 봉인한다.
- point/closed band/open-closed interval/directed path를 endpoint-exact relation algebra로 질의한다.
- query family는 one typed schema이며 side·entry·SL·TP·payoff·risk verdict를 02에 넣지 않는다.
- nonempty-domain `ASSESSED_EMPTY/ASSESSED_SCOPE_NO_MATCH`만 구조 부재이며 empty-domain/degraded zero-hit은 clear runway가 아니다.
- quarantine optimistic set은 모든 maximal-cluster hull과 모든 ambiguous member raw singleton을 포함해 fail-close한다.
- semantic tie와 top-K cutoff tie는 ID/input-order winner 없이 typed ambiguity다.
- decision result는 bounded full-set/no pagination이며 durable result ref+tagged actual-used hit ref를 downstream에 보존한다.
- semantic precommit→runner result→consumer receipt의 native-ref 집합 conservation/count/digest 식을 고정했다.
- 03 direction→04 actual-used geometry→05 birth/current proof→08 manage journal→09 attribution closure를 정의했다.
- D02-04 `StructuralAnchorRef/RevalidationProof`를 상속하고 07 paper-shadow effect까지 claim-bound geometry ref를 보존한다.
- D02-09 acceptance 30개와 D02-07 decisions A1~A42를 제안했다.

## Research

- local code, tests, direct consumers, latest manage rebuild를 먼저 조사했다.
- PostgreSQL range semantics, Allen interval algebra, Python bisect 공식 자료는 endpoint/empty/canonical-order 보조 근거로만 사용했다.
- Exa actual call은 `mcp.exa.ai ENOTFOUND`; native search로 공식/학술 자료를 확인했다.

## Independent review

- pre-draft current-tree/QA/safety findings은 CODEX_DESIGN §70~82에 반영했다.
- post-draft worker audit의 status closure, selection/K, stage split, semantic identity, L2 census, cross-layer/plan drift를 accepted로 보완했다.
- post-draft QA의 interval totality, rational reference, quarantine set, resource precedence, native tagged hit/identity/atomic durability를
  accepted로 보완했다.
- post-draft safety의 reference PIT provenance, degraded fail-close, D02-04 birth/current handoff, actual-used derivation,
  07 effect ref 보존, special-fact census를 accepted로 보완했다.
- final narrow re-review: worker `READY`, QA `READY`, safety `READY`; residual accepted S0/S1/S2 0.

### Local model-independent review disposition

- local-only `deepseek-r1:7b`, `signal-side`; 외부 provider/전송 0. bounded session-contract를 두 번 검수했고 모두 exit 0.
- 1차의 midpoint=lookahead/real-money leak, test gap, query verdict exclusion finding 3건은 구체 file:line 없이 현 scope·승인 소유권과
  모순해 `rejected`.
- 보완 후의 kill-switch bypass/lookahead/risk/edge 일반론 4건도 변경된 코드·구체 경로·line 증거 0이며 문서의 PIT/order-authority
  금지 계약과 모순해 `rejected`.
- 분류: accepted 0 / uncertain 0 / rejected 7. 로컬 7b 출력은 역할 검수나 실행 증거를 대체하지 않는다.

## Files changed

- `01_flow_V3/02_levels/CODEX_DESIGN.md`
- `01_flow_V3/02_levels/Goal.md`
- `01_flow_V3/02_levels/plan.md`
- `01_flow_V3/02_levels/research.md`
- `01_flow_V3/CODEX_SYSTEM_DESIGN.md`
- `pipeline/results/session_20260730_codex_levels_d02_06.md`
- `pipeline/results/session_20260730_codex_levels_d02_07.md`

## Verification

- role review: worker `READY`, QA `READY`, safety `READY`; residual accepted S0/S1/S2 0.
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=00_auto_trade/src python3 -m pytest -p no:cacheprovider -q
  tests/auto_trade/levels tests/auto_trade/scenario/test_structural_target.py tests/auto_trade/manage/test_barrier_facts.py
  tests/auto_trade/manage/test_evidence.py tests/auto_trade/manage/test_payoff.py tests/auto_trade/entry/test_invalidation_decisive.py`
  → exit 0, collected/passed `265` (LibreSSL warning only).
- `python3 -m py_compile .../app/scan.py .../app/snapshot_registry.py` → exit 0.
- `safety_invariant_check.py --paths <7 docs/results + levels code> --skip-env-keys` → `PASS`.
- `prompt_drift_audit.py` → `PASS`.
- markdown local-link checker → `PASS (7 files, missing 0)`.
- decision audit → D02-06 `36 DECIDED`, D02-07 `42 DECIDED`, acceptance `30`; contiguous/status exact.
- `session_bootstrap.py` → Phase 2, `paper-shadow @ mainnet public data`, 주문·서명 코드 0 재확인.
- `git diff --check` → exit 0.

## Phase impact

- Phase status unchanged. Design/governance only.

## Deferred

- D02-07 implementation.
- D02-08 code/store/cutover design, D02-09 executable evidence.
- D02-01 A18/A21 and D02-02 A26 cross-layer fold.
