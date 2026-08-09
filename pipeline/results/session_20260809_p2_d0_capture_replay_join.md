# 2026-08-09 P2-D0 Capture / Replay / Join

## 판정

P2-D0의 네 축을 한 단계 연결했다. 다만 **promotion-grade 데이터 준비 완료는 아니다.**

- Capture completeness: scan disposition, manage decision/context, ENTRY/ADD risk에 expectation-first와
  source-WAL receipt를 배선했다. physical commit clock과 settle/gap, restart multi-page reconcile를 지원한다.
- Classifier 3상태: hard/soft와 flow factor는 원 evaluator가 FIRED/NOT_FIRED/UNEVALUABLE을 생산한다.
  나머지 manage producer는 같은 단일 실행 결과를 version/input digest가 있는 3상태 fact-projection batch로
  보존한다. 후자는 아직 stored typed inputs로 classifier를 다시 실행하는 exact trace가 아니다.
- Semantic replay: 14개 producer/version manifest를 고정하고 stored lattice와 resolver inputs로 resolver를
  재실행한다. decision/action/route/suppressed/evidence/policy parity를 검사하지만 범위 이름은 의도적으로
  `RESOLVER_PROJECTION`이며 `semantic_complete`는 false다.
- Join closure: 06 verdict에서 실제 approval/reservation/effect/client-order/fill/protection을 잇고, manage
  reduce/protect는 원 manage decision id를 보존한다. prepare availability로 과거 trace 노출을 막고, ALLOWED 뒤
  reservation contention을 typed no-effect로 구분한다. calibration 결과는 position id뿐 아니라 source fill ids까지
  execution fills와 대조한다.

## 닫힌 실패 경계

- expectation/receipt의 미래 commit이 과거 as-of에 보이지 않는다.
- source receipt reconcile가 첫 1,000행에서 멈추지 않는다.
- effect prepare 후 risk 원장 기록 전 프로세스 중단은 silent missing이 아니라 capture GAP이다.
- NaN/±inf 입력은 canonical sentinel로 digest되며 manage tick을 깨뜨리지 않는다.
- producer/version 누락·미지원·playbook overlay는 resolver replay를 거부한다.
- risk refusal 뒤 effect 발생, allowed provenance 불일치, execution facts와 actual approval/reservation 불일치는
  CONFLICT다.
- 체결된 risk increase에 같은 포지션의 protective child가 없거나 부분 reduce 뒤 같은 결정·포지션의 보호가
  없으면 GAP이다.
- calibration source event 집합에 execution fill이 없으면 outcome edge는 CONFLICT다.
- pre-source management digest로 생성된 REDUCE/PROTECT는 restart에서 기존 identity와 호환된다.

## 남은 범위

1. fact-projection인 classifier들을 exact typed evaluator로 승격하고 resolved config/code payload까지 저장한다.
2. resolver projection이 아니라 저장 입력만으로 모든 classifier와 overlay/clamp를 재실행하는 full semantic replay.
3. capture expectation/receipt를 effect/fill/outcome 등 전 plane에 확대하고 join cut을 manifest settle과 직접 결합.
4. approval/outbox/projection의 전 transition clock, exact multi-parent protection cardinality, fee/funding/slippage/book
   economics, exit-review source fills와 counterfactual outcome closure.
5. 위 항목과 disk-full/backup/restart/out-of-order recovery가 닫힌 시점 이후만 promotion-grade 기준선으로 선언.

## 검증

운영 봇·서비스·운영 DB는 시작하거나 변경하지 않았다.

- `py_compile` — 변경 핵심 모듈 통과.
- `pytest tests/auto_trade/learn tests/auto_trade/app/test_scan_disposition_journal.py
  tests/auto_trade/app/test_flow_reader.py tests/auto_trade/app/test_manage_flow_reads.py
  tests/auto_trade/app/test_risk_decision_trace.py tests/auto_trade/infra/test_decision_journal.py
  tests/auto_trade/infra/test_flow_observations.py -q` — 367 passed.
- `pytest tests/auto_trade/learn/test_capture_completeness.py tests/auto_trade/learn/test_join_closure.py
  tests/auto_trade/learn/test_semantic_replay.py tests/auto_trade/infra/test_effect_store.py
  tests/auto_trade/infra/test_protection_claim.py tests/auto_trade/app/test_manage_execution.py
  tests/auto_trade/app/test_risk_decision_trace.py tests/auto_trade/learn/test_risk_decision_contract.py
  tests/auto_trade/manage/test_classifier_evaluations.py tests/auto_trade/manage/test_decision_context_snapshot.py
  tests/auto_trade/manage/test_service_lifecycle_pending.py -q` — 339 passed.
- 최종 합본(`learn` 전체 + effect/protection/decision/flow infra + manage/risk/scan app + classifier/context)
  — 627 passed.
- scoped `git diff --check` — 오류 0, 기존 CRLF 경고만.

## 검수 도구 상태

- 역할별 read-only 적대검수 결과의 S0/S1을 구현과 회귀 테스트에 반영했다.
- `/indie-review` 로컬 실행은 완료했으나 actionable finding은 없었다.
- `.claude/workflows/deep-review.js`는 현재 `SyntaxError: Illegal return statement`로 실행 불가했다. 이 도구 실패를
  검수 통과로 간주하지 않는다.

## 2026-08-09 후속 보완 — exact replay / execution economics / source closure

위 첫 판정 이후 대표님이 지정한 5축을 같은 P2-D0 계약에 추가했다. 이 절이 위의 구현·잔여 서술을
supersede한다.

### 구현·배선

- 전 manage producer가 같은 실제 실행에서 `FIRED/NOT_FIRED/UNEVALUABLE` typed evaluation을 생산한다.
  선언 predicate 없음·ADD candidate 없음은 measured NOT_FIRED, 구조 abstain은 UNEVALUABLE로 분리했다.
- schema-v3 context가 resolved 실행 packet, producer trace, flow factor, resolver input, firing lattice, playbook
  overlay와 manage/transitive helper/replay-engine code cohort를 보존한다. replay는 저장 입력만 사용해 전 pipeline을
  재실행하고 저장 typed trace까지 exact 비교한다. 위조 trace·resolver input·plan은 PARITY가 될 수 없다.
- `python -m auto_trade.replay.decision_audit --journal <learning.sqlite3> [--as-of <ISO>]` read-only 감사 경로를
  추가했다. 부모와 context 모두 동일 PIT cut을 적용하며 DB 생성·migration을 수행하지 않는다.
- CaptureCompleteness를 effect/fill/funding/outcome/exit-review/counterfactual로 넓혔다. source transaction receipt,
  physical post-commit visibility, restart reconcile를 사용하며 join은 caller-selected attempt 대신 manifest 전체 cut을
  읽는다.
- effect approval/outbox/projection/reservation transition을 append-only clock/ordinal로 접고, fill economics는
  fee·funding·slippage·book/content digest와 late funding revision을 PIT version-resolve한다.
- calibration/exit review는 exact `(fill event id, economics digest, funding-complete)`와 decision record digest,
  mark source, kill episode 전체 set, review code/config를 결속한다. kill would-flatten은 immediate book root의
  비용 경제값과 book/code/config provenance가 완전할 때만 EVALUABLE이다.

### 정직한 잔여

- 부분청산 뒤 funded parent별 보호주문의 **사전 기대 topology**는 decision 시점 parent journal에 없어서 현행 join이
  `LEGACY_UNVERIFIED`로 거부한다. 실제 child를 보고 기대값을 역구성해 COMPLETE로 세탁하지 않는다.
- Capture attempt의 plane/scope/source-WAL 결속은 있으나 모든 join edge의 root content digest까지 자동 대조하는
  공통 manifest 계약은 남았다.
- counterfactual은 kill would-flatten 수직 슬라이스가 operational이고 suppressed candidate·reversal expiry·실제
  LLM proposal outcome은 아직 producer가 없다. LLM clamp replay는 `ADVISORY_SIDECAR`이며 매매결정으로 가장하지 않는다.
- disk-full·backup/restore·cross-WAL out-of-order 전체 recovery campaign과 promotion-grade 기준시각 선언은 P2-D1에
  계속 남는다. 따라서 현재 데이터의 최종 승격·자동 튜닝 사용은 금지한다.

### 최신 실검증

- `pytest tests/auto_trade -q -p no:cacheprovider` — 5,589 collected, 1 skipped, 나머지 통과(201.7초).
- `pytest tests -q -p no:cacheprovider` — 5,968 collected, 2 skipped, 나머지 통과(210.6초).
- exact replay/capture/join/effect/decision 표적 묶음 — 통과.
- 첫 전체 실행에서 Windows CP949 기본 `Path.read_text()` 때문에 UTF-8 source architecture test 4건만 실패했고,
  동일 유형을 `encoding="utf-8"`로 고친 뒤 전체 재실행 통과.
- 운영 봇·서비스·운영 DB·mainnet 주문 경로는 실행하거나 변경하지 않았다.
