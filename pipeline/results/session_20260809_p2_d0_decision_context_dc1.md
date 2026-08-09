# 2026-08-09 P2-D0 DecisionContext DC1

## 결과

자가발전 폐회로의 첫 데이터 기반인 `DC1 flow+lattice context`를 구현했다. 하나의 manage 판정이 실제로
소비한 flow 원자료·표본/기준선·missingness와 flow factor 3상태, 전체 firing lattice,
conviction contribution, policy/runtime-config identity를 기존 decision journal의 1:1 child로 원자 저장한다.

이 슬라이스는 **P2-D0 부분 완료**다. 전체 classifier의 3상태 trace, event-window/HTF/momentum,
resolved config/code identity, no-effect occurrence, CaptureCompletenessManifest, risk/effect/fill closure,
counterfactual outcome, semantic replay가 남아 있어 현재 누적분을 promotion-grade로 승격하지 않는다.

## 구현 계약

- flow WAL row는 source `observed_at`과 별도 commit visibility `available_at`을 가진다. legacy NULL availability와
  결정시점 뒤에 도착한 row는 PIT read에서 제외한다.
- taker/funding source `event_time`은 write에서 `available_at + 공용 clock-skew`를 넘으면 거부하고,
  snapshot/direct bucket read에서도 각 `[since, as_of + skew]` 창을 다시 적용해 legacy/오염 행을 차단한다.
- OI·taker·funding 창은 한 SQLite read transaction에서 읽어 서로 다른 WAL 세대가 섞이지 않는다.
- decision은 flow source를 한 번만 읽고 그 동일 객체를 factor 판정과 context 저장에 재사용한다.
- `oi_unwind`·`taker_flip`·`funding_crowding`은 `fired/not_fired/unevaluable`을 구분하며 canonical 3개와
  input digest가 일치해야 한다. factor 수는 evidence 문자열 수가 아니라 fired factor 수로 센다.
- flow evidence는 derivation window와 fetched support window, sample/baseline n, robust center/scale,
  current/lag raw, sample digest와 typed missing reason을 보존한다.
- `DecisionContextSnapshotV1`은 logical journalled decision 범위에서 전체 firing facts와 parent의
  elected/suppressed closure를 검증한다. context availability는 시장 watermark가 아니라
  `max(manage evaluation now, snapshot captured_at, parent availability)`이며 동일 semantic re-tick은 최초
  committed availability만 보존한다.
- `decision_contexts`는 기존 `manage_decisions`와 같은 DB·같은 transaction의 1:1 child다. 기존 parent
  JSON/digest와 이를 참조하는 09 event는 byte 불변이며, context 없는 legacy parent를 나중에 완결된 것처럼
  backfill하지 않는다. 동일 bundle은 no-op, 다른 child는 conflict, statement 실패는 parent+child 모두 rollback한다.
- context conflict는 parent decision divergence로 오표기하지 않고 availability 제외 semantic digest를 가진
  `manage.decision_context_divergence` event로 남긴다. parent/context reader는 양쪽 digest·clock·lattice를 재검증한다.
- 이미 atomic child가 있는 parent의 재시도에서 context 조립이 빠지면 no-op으로 숨기지 않고
  `DecisionContextConflict`와 semantic-once `manage.decision_context_missing` event로 표면화한다.
- context 조립 실패는 보호 행동을 막지 않는 기존 fail-soft를 유지하며 parent-only legacy-grade 기록으로
  남는다. bundle write 실패는 transaction 전체를 rollback해 parent+child가 함께 없어진다. 어느 경우도
  promotion-grade completeness를 주장할 수 없으며, 이 결손 탐지는 후속 CaptureCompletenessManifest 소유다.

## 영향 범위

- `app/scan.py` → `infra/flow_observations.py` → `app/flow_reader.py`의 PIT flow 경로.
- `manage/flow_facts.py` → `manage/service.py` → `app/manage_execution.py`의 판정 입력/3상태 경로.
- `manage/journal.py` → `infra/decision_journal.py`의 append-only context codec·원자 영속화.
- `app/bootstrap.py`의 runtime config digest 주입.
- broker/order/signing/risk 산식과 실거래 capability는 변경하지 않았다.

## 검증

- RED부터 추가: late/backdated WAL row, legacy availability, single read, missing source,
  fired ref 과다계수, duplicate/unknown/mismatched factor, context closure, atomic rollback,
  no-backfill, tamper/conflict.
- `pytest tests/auto_trade/manage tests/auto_trade/infra -q -p no:cacheprovider` — exit 0, 1 skipped.
- `pytest tests/auto_trade/app -q -p no:cacheprovider` — exit 0.
- DC1 표적 7파일 최종 재실행 — **211 passed**.
- 관련 code `py_compile` PASS; `git diff --check` 오류 0(CRLF 안내만).
- `safety_invariant_check.py` PASS; `ast_safety_check.py` Critical 0 / Warning 0.
- live bot/service/collector와 운영 DB write probe는 실행하지 않았다.

## 역할과 검수

- lead: 공통 계약 설계·구현·통합·테스트.
- researcher: 기존 producer→journal→reader 손실 지점과 learning-loop/PIT 감사(read-only).
- schema/path researcher: parent digest 불변·원자 child migration·legacy/consumer 감사(read-only).
- QA: WAL visibility·동시 snapshot·factor binding·failure-path 적대 검수(read-only).
- 사용 workflow: `executing-plans`.
- `/deep-review` 도구는 현재 Codex 실행 표면에 없어 실행하지 못했다. local indie-review 기본
  `deepseek-r1:7b`은 미설치였고, 대체 `qwen2.5:14b` 출력은 구체적 코드 finding이 없어 검수 증거로 기각했다.
- 최종 독립 재검수: event-time future/stale ceiling, output canonical recomputation, parent/context tamper,
  semantic conflict/missing retry를 보완한 뒤 세 렌즈 모두 accepted S0~S2 잔존 0.

## 다음 슬라이스

1. 나머지 manage classifier를 같은 3상태 evaluator 계약으로 확장하고 event-window/HTF/momentum을 context에 연결.
2. `CaptureCompletenessManifest`로 fail-soft sink의 expected/written/conflict/error와 gap interval을 영속화.
3. exact stored context만으로 classifier/resolver를 재실행하는 semantic replay와 code/config resolution 거부 계약 구현.
4. risk→approval/effect→fill/outcome 및 counterfactual join을 닫은 뒤에만 promotion-grade 기준시각 설정.
