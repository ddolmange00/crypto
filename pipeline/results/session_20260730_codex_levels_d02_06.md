---
type: session_result
status: approved
date: 2026-07-30
component: 02_levels
scope: D02-05 approval fold and D02-06 canonical merge/major projection design
---

# D02-06 — canonical merge·major projection

## Status

- D02-05 A1~A44 대표님 승인을 CODEX_DESIGN/Goal/plan/system/session에 동기화했다.
- D02-06 A1~A36은 독립검수 READY 후 **대표님 승인으로 DECIDED** 상태에 동기화했다.
- current common merge/major 구현, consumer cutover, D02-07~09, Phase 완료를 주장하지 않는다.

## Current-tree evidence

- operational producer-local: VPVR peak suppression/snap/remerge, H1+ swing clustering.
- partial: VPVR/swing band uncertainty, consumer-specific kind filters and nearest queries.
- not found in inspected levels/tests scope: common `LevelCandidate`, cross-source/cross-TF canonical merge, central major projection.
- current book flat-appends and sorts per-timeframe outputs; tick is inert and ATR is swing prominence evidence only.
- current VPVR greedy chain can remove distinct endpoints; swing has span cap but arithmetic mean/leftmost tie semantics.

## Proposed design

- exact producer child/result/candidate universe와 PIT boundary를 `MergeInputManifest`로 봉인한다.
- tick-domain full-band complete-link, default-deny capability matrix, canonical-merge-scope-local maximal-cluster ambiguity를 정의했다.
- canonical merge scale은 input 전 base catalog가 고정한 canonical merge scope+resolution class의
  `max(tick, fee floor, class width)`이며 candidate-set max, named major-layer policy,
  mark·ATR·side는 identity에서 제외했다.
- representative는 exact-rational family-balanced weighted-median interval, uncertainty는 unit-separated non-shrinking component다.
- candidate clustering, prior-lineage matching, named major projection을 세 단계로 분리했다.
- major는 base catalog를 삭제하지 않는 named `MajorProfileLayerPolicyRef`별 authority=true publication이며 projection PIT,
  policy-owned structural spacing floor, frozen horizon ATR,
  exact feasible-set/objective, bounded DP를 쓴다.
- D02-09 acceptance 28개와 D02-06 decisions A1~A36이 승인됐다.

## Research

- current V3 code/tests/consumer mapping을 우선하고 pre-purge `trade/levels/api.py`는 실패사례만 확인했다.
- historical `0.5×ATR`, `0.4%×mark`, `1.0×ATR width`는 원소스에서도 잠정값이므로 target authority로 채택하지 않았다.
- SciPy/scikit-learn/Stanford 자료로 complete-link와 single-link chaining의 수학적 차이를 교차 확인했다.
- Exa actual call은 `mcp.exa.ai ENOTFOUND`; native search로 공식 library docs와 논문을 보완했다.

## Independent review

- current-tree researcher: producer-local algorithms, flat book, consumer filters, tick/ATR/uncertainty gaps.
- quant/QA: full-band metric, maximal-cluster ambiguity, family-balanced representative, major DP/fixtures.
- safety: frozen candidate universe, no latest/mark/consumer ATR, lineage cardinality, correction topology, projection omission.
- pre-draft findings은 CODEX_DESIGN §58~69와 acceptance에 반영했다.
- post-draft worker audit에서 Goal taxonomy·central obligation matrix·legacy config/path·상태/용어 drift를 accepted로 판정해
  동기화했고, 승인 전 최종 재검수는 D02-05 `44 DECIDED`, D02-06 `36 PROPOSED`, acceptance `28`, 신규 S0~S2 0으로 READY였다.
- post-draft QA에서 tick price-width, cross-scope spacing, empty/infeasible precedence, exact DP recurrence/oracle, uncertainty codec,
  band/resource/ambiguity totality finding을 accepted로 판정해 보완했다. 최종 재검수는 S0/S1/S2 residual 0, READY였다.
- post-draft safety에서 projection root closure/boundary S0와 commit authority·partial quarantine closure S1을 accepted로 판정해
  보완했다. 최종 재검수는 이전 S0/S1 closed, 신규 S0/S1 0이었다.

### Local model-independent review disposition

- local-only `deepseek-r1:7b`, `signal-side`; 외부 provider/전송 0.
- plan+research+session 3문서 호출은 14,326 tokens가 local 4,096-token context를 초과해 exit 1로 거부됐다.
- bounded session-contract 단독 호출은 exit 0, `S0 present? No`; 구체 file:line finding은 0이었다.
- 분류: accepted 0 / uncertain 0 / rejected 0. 로컬 7b의 무finding을 역할 검수 대체나 완성 증거로 사용하지 않았다.

## Files changed

- `01_flow_V3/02_levels/CODEX_DESIGN.md`
- `01_flow_V3/02_levels/Goal.md`
- `01_flow_V3/02_levels/plan.md`
- `01_flow_V3/02_levels/research.md`
- `01_flow_V3/CODEX_SYSTEM_DESIGN.md`
- `pipeline/results/session_20260730_codex_levels_d02_05.md`
- `pipeline/results/session_20260730_codex_levels_d02_06.md`

## Verification

- independent role review: worker `READY`, QA `READY`, safety `READY`; unresolved accepted S0/S1/S2 0.
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=00_auto_trade/src python3 -m pytest -p no:cacheprovider -q tests/auto_trade/levels`
  → exit 0; collect-only audit `102`.
- `python3 -m py_compile .../app/scan.py .../app/snapshot_registry.py` → exit 0.
- `safety_invariant_check.py --paths <02 docs + levels code> --skip-env-keys` → `PASS`.
- `prompt_drift_audit.py` → `PASS`.
- markdown local-link checker → `PASS (7 files, missing 0)`.
- approval-fold decision audit → D02-05 `44 DECIDED`, D02-06 `36 DECIDED`, acceptance `28`; 모두 contiguous/status exact.
- `session_bootstrap.py` → Phase 2, `paper-shadow @ mainnet public data`, 주문·서명 코드 0 재확인.
- `git diff --check` → exit 0.

## Phase impact

- Phase status unchanged. Design/governance only.

## Deferred

- D02-07 query geometry, D02-08 store/cutover plan, D02-09 executable evidence.
- D02-01 A18/A21 and D02-02 A26 cross-layer fold.
