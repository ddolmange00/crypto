# 2026-10-05 — Driver auxiliary checkpoint owners

## 목적과 반영 범위

재시작 복원 뒤 비용 산출·스윕 범위·시나리오 결과 추적·청산지도·관리용 보조 지표가 기존 기억을 이어가도록 checked owner snapshot과 같은 cut의 Kernel 조립을 추가했다. 기존 매매 공식·위험 게이트·실행 경로는 변경하지 않았다. 작업 트리 반영이며 전체 cold boot 연결이나 수익성 인수는 아니다.

- 최근 M1 봉과 M5 집계/보존 봉은 원래 물리 순서와 수정 봉 반복을 보존한다. 부분 집계·결측·64개 보존 경계를 지나도 원래 ATR 비용 비트가 이어진다.
- SweepBook은 TF/track별 touch 재설정·고저 확장·retention 상태를, OutcomeTracker는 원래 trigger/TTL/horizon·카드 결과·pending vector 순서를 보존한다. T1/E 동시 도달의 기존 보수적 E 우선과 아직 새 봉이 없어 horizon만 지난 Open도 유지한다.
- Liquidation runner는 읽기 시 임시로 소진한 view가 아닌 원래 epoch 누적기의 정확한 정수 mass/width·cursor·admission·coverage를 저장한다. 신뢰된 원본 입력·정책·symbol/data_start는 생성 시 식별값으로 결합하고 checkpoint에 원본 전체를 복사하지 않는다. 미리 적재된 미래 입력은 허용하되 적용 시각은 native PIT 그대로다.
- 원본 입력 식별은 1,024행 고정 chunk의 canonical digest를 TaggedHasher로 합친다. section label/length와 chunk index를 포함하며 임시 직렬화는 한 chunk로 제한한다. 기존 전체 입력 clone 경로를 추가 복제하지 않았고, 새 의존성은 없다. 이것은 메모리 구조의 개선이며 운영 성능 측정치는 아니다.
- EvidenceRecord는 정적 source를 native 상수에 다시 결합하고 당시 assessed_at으로 검증한다. 실제 Admission은 미래라 거부한 입력을 provenance에 넣지 않으므로 그 이전의 성공 prefix와 NotYetAvailable 사유만 그대로 보존한다. 관리용 cache는 활성 설정에 따라 원래 여섯 provider/side 순서 또는 빈 배열만 받는다.
- Driver는 BTC 대기 상태·fresh 사건·마지막 가격/자료 시각·counts도 포함한다. 신뢰된 BTC 입력 digest와 venue/symbol/tick/TF/config/mode를 대조한다. Kernel은 모든 심볼의 준비를 끝낸 후 적용한다. 중첩 entries와 string bytes를 driver와 Kernel 전체에서 합산하여 호출자 SnapshotLimits를 확인한다.

## 실행한 검증

모든 Cargo는 기존 rust/target 하나, locked/offline, jobs=1로 순차 실행했다. 테스트 임시 경로는 pipeline/scratch/major_structure_20261005였다.

- crypto-map liquidation_map: 5 passed. 기존 PIT·시작점 독립성·OI 누적/관통 소진·압력·결정성을 확인했다.
- crypto-runtime input_windows_snapshot: 5 passed. M5 partial/gap/tail·같은 cut 수정 반복·sweep touch/reset/widen/TF retention·잘못된 import 거부.
- outcome_snapshot: 2 passed. native revision/minute 흐름의 trigger 전 제외·E 우선·T1/timeout/Open/NotTriggered와 손상 거부.
- evidence_snapshot: 2 passed. native provider/side/readiness/missing/future/invalid 매트릭스 JSON 왕복과 원래 평가 시각·정적 source·사유/prefix/PIT 거부.
- liquidation_snapshot: 3 passed. JSON 복원 뒤 누적/감쇠/읽기 view 소진/epoch 전환 일치; 잘못된 상태의 무변경 거부; 2,050행 입력에서 chunk 경계 양쪽 및 미래 행/정책 변경 거부.
- driver_aux_snapshot: 1 passed. 빈 auxiliary owner에 77분의 실제 기억을 가져온 뒤 180분까지 결측/보존 경계를 지나며 M1/M5 ATR 비트와 원래 자료를 비교했다. 개별 child는 들어가지만 합계가 넘는 budget 거부도 확인했다.
- kernel_first_trade: 1 passed, 164.09 s (debug/shared-host 관측). BTC/ETH 6,200봉의 정상 native 흐름에서 주기적 same-cut auxiliary JSON 복원 후 최초 체결·후속 CONFIRMATION 대기·패키지 교체·공통 보호/청산·원장 검증이 통과했다. +4801분의 실제 상태에서 뒤 심볼 손상이 앞 심볼 변경까지 거부하고, 중복 RF evidence도 거부했다. 기존 거래 계약/원장 검증을 완화하지 않았다.
- arch_deps 18 passed, arch_kernel_purity 15 passed.
- crypto-map lib 및 crypto-runtime live-feature lib + 위 6개 runtime test target의 clippy -D warnings 최종 PASS.
- 18 production paths 수동 safety invariant check PASS (이번 Rust 변경과 무관한 env-key lint 제외), 24개 소유 Rust 파일 formatting/check 및 scoped whitespace check PASS.

정적 검사에서 새 input_windows_snapshot의 공유 fixture dead_code 속성 중복 2개를 제거했다. architecture 시험 최초 호출의 잘못된 target 이름 purity는 arch_kernel_purity로 수정해 실제 실행했다. 실패한 호출을 실행 성공으로 기록하지 않는다.

## 확인 범위와 남은 작업

현재 API는 같은 완료 cut의 구성요소 복원이다. 현행 recovery는 여전히 genesis replay다. borrowed MapReplay/불변 이력 참조와 전체 context/seed/artifact/원장 인증, 원자적 full-state artifact 조립, Arrow IPC/zstd 및 suffix 복원, resident CLI/authority, 실제 desk 연결은 남아 있다. 청산지도 누적 질량의 과거 수식을 import 때 전부 재생하지 않으며 외부 artifact의 무결성 결합이 필요하다. 운영 예산과 수익성은 이번 결과로 인수하지 않는다.

운영 봇·collector·live-store replay 기동, 계좌/실주문·킬 해제, 의존성 설치, commit/push는 하지 않았다. 기존 미커밋/스테이징 변경은 보존했다.

## 정리와 자원

재사용할 rust/target과 50,384-byte package baseline을 유지했다. 테스트 임시 SQLite는 정상 종료 뒤 남지 않았다. 기존 자동 검토에서 삭제가 거부된 네 scratch 폴더(합계 57,496 bytes)는 재시도 없이 보존했다. 이번 명시 삭제/확보 용량은 0 bytes이며 신규 전체 운영 데이터 사본이나 별도 build target은 만들지 않았다.

2026-10-05 22:50:22 KST 관측: C: free 265,404,534,784 bytes. 숫자 상한만 맞추기 위한 캐시 재생성은 하지 않는다.

## 변경 파일

Production (18):
- rust/crypto-runtime/src/replay/driver.rs
- rust/crypto-runtime/src/kernel/mod.rs
- rust/crypto-runtime/src/replay/lines.rs
- rust/crypto-runtime/src/replay/driver/aux_snapshot.rs
- rust/crypto-runtime/src/kernel/aux_snapshot.rs
- rust/crypto-runtime/src/replay/driver/aux_snapshot/bounds.rs
- rust/crypto-runtime/src/replay/inputs.rs
- rust/crypto-runtime/src/replay/inputs/snapshot.rs
- rust/crypto-runtime/src/replay/outcome.rs
- rust/crypto-runtime/src/replay/outcome/snapshot.rs
- rust/crypto-map/src/liquidation/mod.rs
- rust/crypto-map/src/liquidation/runner.rs
- rust/crypto-map/src/liquidation/interval.rs
- rust/crypto-map/src/liquidation/policy.rs
- rust/crypto-map/src/liquidation/snapshot.rs
- rust/crypto-map/src/liquidation/binding.rs
- rust/crypto-scenario/src/evidence.rs
- rust/crypto-scenario/src/evidence/snapshot.rs

Tests (6):
- rust/crypto-runtime/tests/input_windows_snapshot.rs
- rust/crypto-runtime/tests/outcome_snapshot.rs
- rust/crypto-runtime/tests/evidence_snapshot.rs
- rust/crypto-runtime/tests/liquidation_snapshot.rs
- rust/crypto-runtime/tests/driver_aux_snapshot.rs
- rust/crypto-runtime/tests/kernel_first_trade.rs
