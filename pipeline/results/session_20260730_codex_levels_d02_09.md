---
type: session_result
status: approved
date: 2026-07-30
component: 02_levels
scope: D02-08 approval fold and D02-09 acceptance proof/fault-injection design
---

# D02-09 — acceptance proof·fault injection·final evidence

## Status

- D02-08 A1~A46 대표님 승인을 CODEX_DESIGN/Goal/plan/system/session에 `DECIDED`로 동기화했다.
- D02-09 A1~A48은 독립검수 closure 뒤 대표님이 2026-07-30 **승인**했고 `DECIDED`로 동기화했다.
- target code/store/test harness·dependency install·40/40 proof·consumer cutover·Phase 완료를 주장하지 않는다.

## Current-tree evidence

- D02 target publication/store/query/proof symbols와 `levels.sqlite3` implementation은 inspected
  `00_auto_trade/src`, `tests/auto_trade`, `scripts` scope에서 찾지 못했다.
- decision journal byte-preserving migration/tamper, scenario CAS+outbox/real BUSY, effect statement rollback,
  composition AST negative, X10 restart topology는 reusable patterns이지 D02 passing proof가 아니다.
- current X10은 대부분 same-process object reconstruction이며 abrupt process death/power-loss evidence가 아니다.
- current safety/levels census는 string/regex 중심이므로 transitive capability-zero/raw-fallback-zero 단독 증거가 아니다.

## Proposed design

- D01 proof artifact/verdict contract을 상속하고 runner는 raw facts, independent verifier는 oracle/verdict를 소유한다.
- acceptance 1~40 각각을 stable positive/negative case ID, exact nodeid, minimum cardinality, named fault/fresh-process class,
  requirement별 mandatory oracle에 배치했다.
- semantic exception·real SQLite engine error·abrupt child death를 별개 proof class로 분리했다.
- canonical logical row/set root, internal+public state, ref/sequence/head closure, fresh-process reconcile parity를 필수 oracle로 삼았다.
- candidate와 mutation capability ledger를 분리하고 file+symbol allowed/forbidden/total conservation, AST/runtime tripwire,
  child+descendant OS default-deny를 S0 hostile proof로 고정했다.
- raw/latest/UI는 magic/serialization poison과 모든 boundary type/identity ingress·egress·persistence count 0을 함께 요구한다.
- cohort/retention/archive/BackupSet skew/empty restore와 historical-ref identity preservation을 별도 hostile matrix로 설계했다.
- raw evidence landing을 `pipeline/results/artifacts/d02_09_<proof_run_id>/`로 제안하고 runner raw root와 verifier attestation root를
  별도 봉인한다. verifier가 exact raw inventory/file hash/root를 독립 재계산한다.
- real IOERR engine proof는 faulting VFS 기제 명시 승인 전
  `INCONCLUSIVE(reason_code=BLOCKED_UNAPPROVED_FAULT_VFS)`이며 whole proof closure를 차단한다. 현재 Python 3.9 SQLite
  result-code attribute 부재도 message parsing 없이 `BLOCKED_SQLITE_RESULT_CODE_RUNTIME`으로 분리한다.
- ACC18 future owner both-or-neither는 current 절반과 함께 mandatory이며 owner schema 전에는 reason-coded INCONCLUSIVE다.

## External/current research

- Agent Reach Exa/Jina direct route는 DNS `ENOTFOUND`로 실패했다.
- native web에서 SQLite official Backup/WAL/result-code 문서와 Python `sqlite3.backup`, pytest monkeypatch 문서를 확인했다.
- raw file copy를 backup proof로, mocked exception을 SQLite engine IOERR proof로 채택하지 않았다.

## Independent review

- pre-draft worker: target/proof absence, reusable patterns, exact test ownership/DAG/evidence path proposal.
- pre-draft QA: 16-suite matrix, named failpoints, deterministic oracle, false-green 10 classes, currently unprovable boundaries.
- pre-draft safety: capability/raw-fallback false assurance, SQLite fault classes, real process crash, continuation/backup/retention hostile cases.
- post-draft QA/worker/safety 1차 REFUTE에서 OS capability, ACC18 partial proof, DB seam, Python 3.9 result-code,
  exact case/oracle, evidence-root, retention/raw fallback 등 findings를 accepted하여 설계에 흡수했다.
- 최종 독립 재검수: QA `READY`(S0~S3 0), safety `READY`(S0~S3 0), worker execution/evidence `READY`
  (세션 verdict drift S2 1건은 본 문구로 동기화해 residual 0).
- local qwen2.5:14b review는 S0 0. real-money leak/IOERR/검수 pending 지적은 sealed D01 F0 상속·reason-coded
  INCONCLUSIVE·최종 역할검수로 이미 닫혀 `rejected as stale/insufficiently grounded` 처리했다.

## Files changed

- `01_flow_V3/02_levels/CODEX_DESIGN.md`
- `01_flow_V3/02_levels/Goal.md`
- `01_flow_V3/02_levels/plan.md`
- `01_flow_V3/02_levels/research.md`
- `01_flow_V3/CODEX_SYSTEM_DESIGN.md`
- `pipeline/results/session_20260730_codex_levels_d02_08.md`
- `pipeline/results/session_20260730_codex_levels_d02_09.md`

## Verification

- `python3 -m pytest ... tests/auto_trade/levels ... scenario_store/decision_journal/effect_store/composition/shadow_x10_crash`:
  **244 tests passed** (collection exact 244; exit 0). 이는 현행 회귀일 뿐 미구현 D02-09 proof 40/40이 아니다.
- D02-08 decision audit: A1~A46 exact contiguous, all `DECIDED`.
- D02-09 decision audit: A1~A48 exact contiguous, all `PROPOSED`.
- D02-09 sealed case-family audit: requirement 01~40 exact contiguous.
- `git diff --check` passed for amended design/plan/research at amendment checkpoint.

## Phase impact

- Phase status unchanged. Design/governance only.

## Deferred

- D02-09 approval and implementation.
- faulting VFS mechanism/dependency explicit approval.
- D02 target implementation, 40/40 proof, D05/D06/07 predecessor, target-only cutover.
