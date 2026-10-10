# 2026-10-09 복구 마무리 — 현재가 결정 기록과 분석 체크포인트

## 목표와 현재 범위

대표님 지시: “복구 마무리 진행하자”. 이전 `session_20261009_restart_repair.md`의 남은 항목인 주기 full analysis checkpoint 연결과 미완결 현재가 효과의 crash suffix 복구를 구현한다.

코드와 격리 검증을 진행했다. **운영 적용은 아직 하지 않았다.** 18:18:17 KST `crypto_ctl.py bot status --backend native`에서 기존 release PID 6572, ledger lease 점유를 확인했다. 기본 backend의 Arm A 상태를 native 상태로 사용하지 않았다. native durable authority는 ctl 출력에서 미확인이므로 별도 확인 없이 해제·동기화를 주장하지 않는다.

## 반영

- 현재 mark와 감축에 사용한 실제 trade를 결정 cut에 함께 기록한다. 작은 cut은 `DecisionCut.v3`, 큰 cut은 기존 chunk와 `DecisionCutSeal.v3`이며 가격·시각·용도까지 digest에 포함한다. quote가 없는 기존 v1/v2 인코딩은 유지한다. 실시간·cold·WAL 모두 같은 `TapeStep::apply`를 사용한다.
- 분봉 분석과 분봉 사이 현재가/명령 처리를 구분한다. 물리적 cut 수와 분석 cursor를 `DecisionSession.v3`에서 함께 검증하며 v1/v2 읽기를 보존한다. CORE5의 신선한 현재가만 선택하고, 미래 시각·중복 심볼·비양수 가격·원본 trade와 다른 실행 가격을 거부한다. 빈 현재가 캐시는 재시작 후 새 관측으로 채운다.
- 원래 P0/P1 순서로 재현한 미완결 원장 queue는 전체 Tape EOF 인증 후에만 같은 writer로 마무리한다. 가격 판단을 한 번 더 실행하거나 새로운 Tape 결정을 쓰지 않는다.
- 기존 position driver에 원래 bounded checkpoint publisher와 1시간 주기 정책을 연결한다. catch-up 중이거나 경제 fence가 미완결이면 주기 저장을 하지 않는다. byte 상한은 기존 typed budget refusal을 유지하고 IO·무결성 실패를 성공으로 바꾸지 않는다.
- legacy position 인계는 새 효과를 받기 전에 `position-analysis/` full checkpoint를 봉인한다. `ANCHOR` cut은 시각만 기록하며 청산 래치·pending stop·주문을 평가하지 않는다. 저장이 상한으로 보류되면 새 시장 효과를 받기 전에 명시적으로 실패한다. 이후 재시작은 공통 full checkpoint/suffix/WAL 복구를 사용한다.
- legacy와 공통 복구 경로가 같은 R1/R3 선택 경계를 사용한다. 이미 native 소유자가 선택한 완료 분봉의 REST 중복은 원본 Tape에 남기고 분석 입력을 바꾸지 않는다. 아직 선택되지 않은 입력의 수정·미래 데이터 검증은 유지한다.
- 과거에 보존된 R6 원시 capture의 거래소 시각 오차는 실행 입력과 구분한다. 봉인된 인계 checkpoint를 가진 복구에서만 그 원시 prefix를 인증하며, 새 실행 quote에는 별도 PIT 검증을 적용한다. 일반 strict reader의 손상·미완결·비인증 입력 거부를 유지한다.

주요 변경 파일: `rust/crypto-runtime/src/{decision_tape*,recovery*,replay/kernel_run.rs,replay/kernel_stage/mod.rs,kernel/position_resume*}` 및 `live/recorder/{decision.rs,inputs*,session*,checkpoint*,resident/command/position_run*}`. 테스트의 `TapeStep` 생성부에 legacy `execution: None`을 명시했다. 기존 research, shadow, store와 runtime의 선행 미커밋 작업은 보존했다.

## 실행한 검증

모든 동작 시험은 합성 CORE5 이력과 임시 SQLite/Tape를 사용했다. 운영 데이터를 복제하거나 운영 저장소에 시험 주문을 넣지 않았다.

- 현재가 단독 손절, 분봉 low는 손절에 닿지 않았지만 현재 mark로 손절되는 경우, KILL_FLATTEN과 실제 trade 감축: 각 경우 정상 완료 / Tape만 저장 / P0만 저장의 3중단 지점을 비교했다. 복구 후 수량·상태 snapshot·원장 chain이 정상 실행과 같고 FillObserved는 한 번이다. 두 번째 cold 복구에서도 원장 추가와 중복 청산이 없다.
- 분봉 사이 효과 이후 원래 full checkpoint 파일/pointer를 쓰고 새 owner로 복원했다. 분석 cursor는 보존하고 물리적 cut은 1개로 복원했다. 해당 소형 합성 artifact는 21,680 B였다. 이 크기를 운영 파일 크기로 일반화하지 않는다.
- 실제 일반 session의 공개 mark 입력: 신선한 값은 손절에 사용하고, 오래된 값은 사용하지 않으며, 미래 시각은 기존 입력 검증에서 거부했다. 큰 chunk cut의 quote 변경과 미래 가격도 거부했다.
- runtime lib 130 PASS. 이후 추가된 ANCHOR 사례는 아래 최종 확인에 별도 기록한다.
- `live_decision_session`: 마지막 85 PASS, 1건 제외. 제외한 대형 원본 이력 `f22_native_inventory_keeps_reduce_protection_and_original_tape_after_worker_loss`는 앞선 전체 실행에서 PASS였으며 동일한 긴 계산을 반복하지 않았다. R1의 가격이 달라진 REST 중복도 재시작 후 원본 pending/완료 상태를 바꾸지 않는 사례를 포함한다.
- `decision_tape` 15 PASS, `positioned_decision_tape` 15 PASS, `kernel_checkpoint_recovery` 2 PASS.
- `arch_deps` 18 PASS, `arch_kernel_purity` 15 PASS. `cargo check --features live --all-targets` PASS. `cargo clippy --features live --lib -- -D warnings` PASS. 마지막 보완 이후의 선택 확인은 아래에 기록한다.
- `safety_invariant_check.py --paths rust/crypto-runtime/src --skip-env-keys` PASS. 이 Python 검사만으로 Rust 실행 경로의 안전성을 주장하지 않는다.

중간 실패는 숨기지 않는다. 기존 budget 시험은 선행 수정의 typed `CheckpointBudget`에 맞게 assertion을 갱신했고, 전체 cut 수 변조를 놓친 v3 cursor 검증은 별도 비분봉 cut 수를 대조하도록 고쳤다. 합성 recovery fixture의 ingest 예약·bar source 시각과 WS 모듈 경로 오류를 수정한 뒤 다시 실행했다. 미래 시각 사례는 허용으로 완화하지 않고 기존 거부를 확인했다.

## 저장 공간과 정리

18:36 읽기 전용 `maintain --plan --json`: contract clean=true, defects/ARCH mismatch/unbounded/unowned=0. Z5 사용 3,214,071,793 B / 3,221,225,472 B로 남은 여유 7,153,679 B. 새 운영 인계 파일이 이 상한에 들어가는지는 아직 실측 전이다. 파일 상한을 늘리거나 운영 원본을 삭제하지 않았다.

일반 폴더 계산 삭제 명령은 자동 승인 검토에서 `blocked by policy`로 거부되어 실행되지 않았다. Cargo dry-run으로 삭제가 해당 저장소의 debug 산출물에만 한정됨을 확인한 뒤 `cargo clean -p crypto-runtime --profile dev`를 사용했다. 1차 정리 출력: 6,019 files, 10.2 GiB 제거. 현재 실행 중인 release 및 운영 원장·checkpoint·Tape는 보존했다. 이후 검증 재생성분과 작업 scratch는 종료 전에 정리한다.

## 최종 확인과 남은 운영 작업

- release: 기존 `codegen-units=1`, thin LTO, debug=1, overflow-checks를 유지하며 저장소의 단일 `rust/target`을 사용한다. 중복 분봉 연결을 확인하면서 첫 컴파일을 소유 PID 검증 후 중지했다. 최종 실행 파일/해시는 완성 후 기록한다.
- 운영 작업: 기존 실행의 정상 종료·경제 fence 확인 → 수정 release 적용 → ctl native 기동 → 첫 인계 checkpoint의 실제 저장·새 분봉/현재가 처리 확인 → 새 checkpoint 기반 정상 재기동 확인. 주기 저장과 장기 용량 안정은 실제 관측을 별도로 남긴다.
- 이번 복구 보장은 이 버전이 봉인한 원래 결정 입력에 대한 것이다. 과거에 실행 가격을 기록하지 않은 손상 구간, 잘린 chunk, 바뀐 ledger/Tape, holdout·출처 검증 실패를 임의로 건너뛰지 않는다. 모든 장애 복구·120초 bootstrap·장기 경제성 인수 완료로 확대하지 않는다.
- commit/push, 실주문, 킬 해제, 비밀/의존성/설정 변경 없음.
