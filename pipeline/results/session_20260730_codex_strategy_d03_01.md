---
type: session_result
status: proposed
date: 2026-07-30
component: 03_strategy
scope: D02-09 approval fold and D03-01 definition/authority design
---

# D03-01 — strategy definition·authority boundary

## Status

- D02-09 A1~A48 대표님 승인을 D02 design/Goal/plan/system/session에 `DECIDED`로 동기화했다.
- D02-01~09 ground-up design은 `DESIGN_DECIDED`; target implementation·40/40 proof·cutover evidence는 OPEN이다.
- next cursor를 SSOT와 directory map으로 `03_strategy`로 확정했다. 실제 layer order는 `03_strategy → 04_scenario`다.
- D03-01 A1~A36은 **PROPOSED / INDEPENDENT REVIEW READY**이며 대표님 승인 전이다.
- production code/runtime/env/dependency는 변경하지 않았다.

## Skills and roles

- `writing-plans`: 새 sibling plan을 만들지 않고 `CODEX_DESIGN.md`, existing layer plan/research, session result에만 착지.
- `agent-reach`: doctor 2회 무응답, Exa `ENOTFOUND`, Jina/native web body 0을 확인하고 외부 최신 주장 없이 종료.
- `requesting-code-review`: current-tree mapper, QA/contract, safety/order-path 3개 독립 lens.
- `verification-before-completion`: decision count, tests, safety/drift/link/diff evidence 후에만 READY 주장.

## Current-tree evidence

- production assembly import-run: 19 ACTIVE StrategySpec, 30 detectors, 19 blueprints, disabled 0.
- historical migration inventory 33 strategies/57 engines는 current runtime roster와 다른 closure universe다. current 19는 legacy 33의
  strict subset이고 미착지 14는 ACTIVE rewrite-required 12, rejected catchall 1, disabled-maintenance rewrite-required 1이다.
- operational path: D01 snapshot/current LevelBook → DetectionContext → StrategyEvaluator → StrategyOpinion → D04 materializer → candidate store.
- current full StrategyOpinion durable store/codec/publication/ref는 inspected `00_auto_trade/src`, `tests/auto_trade` scope에서 not found.
- current strategy/detector scope에서 direct broker/order/signing/credential/network call은 not found.

## Accepted pre-draft findings

1. `WeaponManifest`가 D04 blueprint object와 D05 trigger/invalidation callable까지 소유해 03 opinion-only capability가 구조적으로 봉인되지 않음.
   shipped forbidden edge는 not found라 current severity는 S1이며 실제 reachable effect가 증명될 때 S0다.
2. evaluator가 future `observed_at/confirmed_at/available_at`을 central cutoff와 대조하지 않아 future detection이 CANDIDATE가 되는
   lookahead exploit이 실제 재현됨.
3. raw in-memory snapshot/book handoff와 transient Opinion 때문에 D02 committed refs·semantic replay·actual-used closure 부재.
4. Goal/plan의 33 roster, grade/confluence fields, blueprint path, 미배선 문구가 current 19/30/19와 충돌.
5. detector declaration과 emitted detector ID/evidence group을 central exact-compare하지 않음.
6. detection facts가 recursively immutable하지 않고 cross-process canonical golden proof 부재.
7. unsupported side ABSTAIN과 evaluator failure ERROR가 denominator에서 의미 혼합.
8. `RuntimeConfig.strategy_ids`는 inclusion authority가 아닌 subset check인데 이름상 이중 권위처럼 보임.
9. post-materialization overlay/invalidation revalidation이 없으므로 D03 birth rule refs→D05 fresh recheck obligation 필요.
10. `group_scores`는 current D04 ladder에서 LEG1/ADD `allocation_frac`을 실제 변경하므로 설명-only라는 초안 주장은 기각.
11. semantic assessment ID에 run/commit/ref를 섞으면 hash cycle·retry drift가 생기며 compute closure와 committed publication closure 분리 필요.

## Proposed design

- 03을 **Strategy Evidence Interpretation Authority**로 정의했다.
- roster-closure universe와 eligible opportunity denominator를 분리했다. result는
  CANDIDATE|ABSTAIN|FAILED|NOT_APPLICABLE exact-one이다.
- D01/D02 pinned committed refs와 bounded fact view를 입력으로 하고 full immutable assessment를 durable output으로 제안했다.
- semantic content/ID, attempt envelope, commit receipt를 분리하고 store/publish 실패는 committed closure INVALID+별도 failure fact로 고정했다.
- physical weapon colocation은 유지하되 Strategy/Scenario/Entry semantic manifests를 분리해 D03 manifest의 downstream callable을 0으로 만든다.
- detector declaration/PIT/cutoff 중앙 guard, recursive canonical bytes, assessment identity ref/digest closure를 제안했다.
- grade/confluence_score/capital_prior_hints는 target authority에서 제외한다. current group_scores→D04 allocation edge는 D04/D06 owner
  fold와 regression proof 후 제거하고 설명/09 attribution material로 축소한다.
- strategy on/off는 opinion universe만 변경하며 D04/05/06/07 graph digest 불변을 요구한다.
- D03-01 executable acceptance 30개와 decision A1~A36을 제안했다.

## Independent review

- pre-draft current-tree mapper/QA/safety findings: accepted items above에 반영.
- post-draft 1차 role review: QA/contract, safety/order-path, current-tree worker 모두 `NOT READY`; roster self-reference,
  capability smuggling, future exploit, semantic-hash cycle, D04 query ownership, group_scores sizing edge를 accepted하고 설계를 보완했다.
- 2~3차 적대 재검수에서 input taxonomy, exact legacy set equations, finite capability reachability, full-thesis/geometry closure,
  semantic clock, commit `0|unknown|1`, declared TTL, score-free `ScenarioEvidenceView`, independent D05 rule root를 추가 보완했다.
- final delta review:
  - current-tree worker: `READY`, new S0/S1 0.
  - QA/contract: `READY`, new S0/S1 0.
  - safety/order-path: `READY`, new S0/S1 0; current direct order/broker/signing reachable edge not found in inspected scope.
- local Qwen model-independent run은 초안 제안표를 그대로 반복하고 finding/evidence/verdict를 내지 않아 review evidence로 `REJECTED`했다.
- local model-independent review: pending.

## Files changed

- `01_flow_V3/02_levels/CODEX_DESIGN.md`
- `01_flow_V3/02_levels/Goal.md`
- `01_flow_V3/02_levels/plan.md`
- `01_flow_V3/CODEX_SYSTEM_DESIGN.md`
- `01_flow_V3/03_strategy/CODEX_DESIGN.md`
- `01_flow_V3/03_strategy/plan.md`
- `01_flow_V3/03_strategy/research.md`
- `pipeline/results/session_20260730_codex_levels_d02_09.md`
- `pipeline/results/session_20260730_codex_strategy_d03_01.md`

## Verification

- related baseline collect-only: 568 tests / 32 files.
- `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=00_auto_trade/src python3 -m pytest -p no:cacheprovider -q
  tests/auto_trade/strategy tests/auto_trade/app/test_composition.py tests/auto_trade/app/test_scan.py
  tests/auto_trade/app/test_scan_disposition_journal.py tests/auto_trade/scenario/test_registry.py
  tests/auto_trade/scenario/test_materializer.py` → 568 passed, exit 0.
- `safety_invariant_check.py --paths <9 D02/D03 authority/session docs> --skip-env-keys` → PASS.
- `prompt_drift_audit.py` → PASS.
- local markdown link audit → 9 files, missing 0.
- D02-09 decision audit → 48 rows, 48 DECIDED, IDs 1~48 contiguous.
- D03-01 proposal audit → 36 rows, 36 PROPOSED, IDs 1~36 contiguous; acceptance 1~30 contiguous.
- `session_bootstrap.py` → Phase 2, paper-shadow, orders/signing 0.
- `git diff --check` → exit 0.

## Phase impact

- Phase 2/runtime status unchanged. Design/governance only.

## Deferred

- D03-01 representative approval.
- D03-02~09 design.
- StrategyAssessment store/codec, manifest split, code migration, proof/cutover.
- D04/D05 owner contract fold.
