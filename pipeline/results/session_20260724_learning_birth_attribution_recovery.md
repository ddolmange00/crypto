# 학습 birth attribution 배선·누락 표본 복구 (2026-07-24)

## 1. 대표님 지시와 작업 경계

- 지시: 매매전략·포지션관리·사이징은 바꾸지 않고, 올바른 학습 배선과 누락 표본을 먼저 복구한다.
- 변경 경계: `learn/calibration.py`, calibration 회귀 테스트, 09 learn/중앙 PLAN/CHECKLIST, 본 증거.
- 불변: strategy opinion, entry/ADD 승인, manage/exit, sizing, broker/order path, graduation owner-approval.
- runtime: paper-shadow PID `53398`은 기존 코드로 계속 실행 중이며 이 세션에서 재시작하지 않았다.

## 2. 근본 원인과 일반 계약

### 확인된 원인

기존 `refresh_from_shadow_fills`는 한 position의 ENTRY·ADD·REDUCE·PROTECT fill에 결합된
`CellKey(strategy_id×regime×side×style)`와 cluster가 모두 하나여야 표본을 기록했다. 하지만 ADD는
의도대로 **ADD 승인 시점의 현재 regime**으로 다시 평가되므로, ENTRY=`transition`, ADD=`trend`인 정상
수명주기가 존재한다. 이 불일치를 position 귀속 충돌로 취급해 완결 표본을 조용히 제외한 것이 직접 원인이다.

실제 누락 표본:

- position: `scenario-8c4a3e690952bced44e5:leg1:DOGEUSDT:short`
- ENTRY birth cell: `A6_breakdown_short_swing|transition|short|swing`
- 이후 ADD approval regime: `trend`
- 완결 성과: `net_R=+1.359079352297896`, `cost_R=0.061489090921644`

### 구현 계약

- calibration `CellKey`와 `correlation_cluster`는 **ENTRY fill의 immutable order facts만** 사용한다.
- ADD/exit의 시점별 approval facts는 원장에 그대로 남기고 position outcome을 재라벨링하지 않는다.
- 복수 ENTRY fragment는 완전한 CellKey와 cluster가 모두 일치할 때만 허용한다.
- ENTRY 부재·불완전·충돌은 사유 코드 warning 후 fail-closed한다. ADD/exit/current-market fallback은 금지한다.
- net-R·비용·source event는 ENTRY+ADD+exit 전체 lifecycle로 계산한다.
- recovery API는 observation-only다. monotonicity proof, graduation transition, proposal/apply를 만들지 않는다.

## 3. TDD와 코드 변경

- RED: mixed-regime 완결 표본이 `0`건으로 누락됨을 재현했다.
- GREEN: `_birth_attribution`을 ENTRY facts 전용으로 구현하고 fold가 immutable birth attribution을 사용한다.
- `recover_observations_from_shadow_fills`를 별도 observation-only 경로로 추가했다.
- silent skip을 `missing_birth_entry`, `incomplete/conflicting_birth_cell_key`,
  `incomplete/conflicting_birth_cluster` warning으로 바꿨다.
- 직접 회귀 범위:
  - ENTRY transition + ADD/exit trend의 birth-cell 귀속과 전체 경제성
  - observation-only/idempotent/concurrent exactly-once recovery
  - 기존 ARMED proof가 복구 후 새 digest에서 즉시 fail-closed하며 transition을 쓰지 않음
  - ENTRY 필드 누락, ENTRY 부재, CellKey 충돌, cluster 충돌
  - agreeing multi-fill ENTRY + 이후 fill attribution 누락 허용
  - 실제 `SqliteEffectStore` join에서 ENTRY/ADD regime 분리 보존

## 4. 원장 복구 증거

### 입력과 백업

- current runtime: `data/auto_trade_runtime/runtime.sqlite3`
- current calibration: `data/auto_trade_runtime/calibration.sqlite3`
- verified archive source: `data/auto_trade_runtime_backup_20260722_001640/runtime.sqlite3`
- fixed PIT cut: `2026-07-23T21:04:52.012634+00:00`
- pre-recovery SQLite backup:
  `data/auto_trade_runtime/recovery_backups/calibration_pre_birth_recovery_20260724.sqlite3`
- backup SHA-256: `dff0dc6e362ef0511c311ffd8869d4a54cf723c75194104227a1394602738bba`
- backup integrity: `ok`; observation `74`, DOGE position 부재.

### 복구 결과

| 항목 | 결과 |
|---|---:|
| pre-recovery observations | 74 |
| current ledger 신규 복구 | 1 |
| verified archive 신규 복구 | 50 |
| post-recovery observations / distinct position | 125 / 125 |
| recovery 재실행 신규 삽입 | 0 + 0 |
| post net-R 합 | -83.322744722847670 |
| monotonicity rows | 0 |
| transition rows | 0 |
| graduation proposals | 0 |

독립 provenance/회계 QA:

- current closed 75 + archive closed 50 = expected union 125, source 간 overlap 0.
- expected union 대비 missing 0 / extra 0; position/event/client-order collision 0.
- `source_event_ids` 410/410 원장 해소, wrong-position 0, multiply-referenced 0.
- net-R 재계산 mismatch 0/125, 최대 부동소수 차이 `6.66e-16`.
- 추가 복구 51건은 winner 5 / loser 46으로 승자 선택 복구가 아니다.
- `data/_reset_20260722_0016`은 채택 archive와 동일 복제본이라 사용하지 않았고,
  `learning.sqlite3.bak_20260722_verdictfix`는 불완전 중복 부분집합이라 배제했다.

## 5. 검증과 적대 검수

실행 결과:

- `test_calibration_store.py`: **24 passed**.
- `tests/auto_trade`: **3208 collected, 3208 passed**, EXIT=0.
- focused learning/graduation/attribution/E2E: PASS.
- `py_compile`, `compileall`, `scripts/diagnostics/safety_invariant_check.py`: PASS.
- `git diff --check`: PASS.
- learn 변경범위의 broker/mainnet 참조: not found in inspected scope.

역할 분산 검수:

- `loss_data`: current/archive provenance, 410 event 해소, 125건 회계 재계산 — PASS.
- `signal_path`: attribution/EffectStore/PIT 재검수. S0/S1=0; 최초 S2 테스트 공백 2건은 ENTRY 부재와
  cluster 충돌 회귀 테스트로 닫았다.
- `risk_manage`: lookahead·approval bypass·survivor bias·중복 REFUTE. S0=0; recovery observation-only 수용.
- `/indie-review`(local deepseek-r1): attribution rejection과 미래 fill 미포함을 문제로 제기했으나,
  전자는 reason-coded fail-closed 계약이고 후자는 `observed_at <= as_of` PIT 불변이므로 실코드 대조 후 rejected.
- `/deep-review learning-loop`: 실행을 시도했으나 Claude weekly usage limit(`resets Jul 26 07:00`)로 미실행.
  성공으로 계산하지 않는다. 대신 2개 역할 렌즈 + 로컬 모델-독립 검수 + lead 실코드/전체 회귀로 보완했다.

## 6. 최종 판정

**ACCEPTED — 학습 birth attribution 근본 결함 수정 및 누락 표본 51건의 provenance-closed 복구 완료.**

- strategy/manage/sizing 및 graduation approval 정책 변경 없음.
- 복구가 proof/transition/proposal/apply를 생성하지 않았음이 DB count와 테스트로 확인됐다.
- 현재 프로세스는 재시작하지 않았으므로 새 코드는 아직 그 프로세스에 로드되지 않았다. 적용 시점은
  대표님이 별도로 승인하는 다음 paper-shadow 재시작이다.
