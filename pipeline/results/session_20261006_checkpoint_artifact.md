# 2026-10-06 — 전체 상태 파일 인증과 체크포인트 이후 원장 복구

## 결과와 확인 범위

전체 Kernel owner를 typed Arrow IPC/ZSTD 파일로 저장하고, 원본 원장의 physical checkpoint pointer로 인증하여 새 커널에 복원하는 경로를 추가했다. 별도 full_state API는 원래 Decision Tape의 전체 prefix를 검증한 뒤 해당 checkpoint 이후 확정된 원장 기록만 대사한다. 먼저 확정된 P0와 아직 미확정인 펀딩·회계 작업을 구분하며, 대기 작업은 복원 후 다음 판단에서 중복 없이 확정된다.

작업 트리 반영 및 격리 검증이다. 상주 운영·resident CLI 인수와 경제성 검증은 완료하지 않았다. 실제 record --run은 확인한 production src 범위에서 capture-only다. 기존 recovery API의 genesis 재생도 유지한다.

## 구현

- crypto-store/checkpoint: serde 구조를 opcode/u64/i64/text/bytes 고정 5열로 직접 기록한다. 전체 JSON Value나 전체 인코딩 바이트 사본 없이 bounded Arrow IPC frame을 ZSTD로 압축한다. 정수 경계, 부호 있는 128비트 수, float 정확한 비트, None/Some(())와 enum/flatten을 보존한다. 신규 의존성은 없다.
- 프레임 길이·행/토큰·문자열·scalar·깊이·압축 해제 바이트를 호출자 한도로 검사한다. Arrow decode 전에 고정 schema/node/buffer 수, 압축 선언·실제 범위·종료 표식·trailing bytes를 검사한다. schema/field/message custom metadata도 owned map 생성 전에 거부한다. 8MB는 기존 경보 기준이며 파일 거부 상한으로 바꾸지 않았다.
- 소유한 create_new staging 파일을 쓰고 fsync한 다음 content-addressed 이름으로 기존 파일을 덮어쓰지 않고 게시한다. 상대 경로와 canonical confinement를 확인한다. 읽기는 전체 hash/크기를 먼저 검사하고, 같은 파일 handle의 decode 중에도 다시 hash를 확인한 후 상태를 반환한다.
- KernelStateFile은 engine/run/schema/cut/chain과 검증된 physical pointer를 대조한다. 기존 전체 owner 복원은 원래 seed/context/실제 정책 binding을 유지하며 비공개 후보 커널을 모두 검증한 뒤 반환한다.
- PositionedTapeReader는 한 개의 제한된 cut만 보관하며 chunk/seal, physical sequence, 범위 끝, cut 시각 순서를 확인한다. 마지막 cut의 내용 digest와 별개로 그 이전의 모든 물리 행과 capture 행까지 prefix digest에 묶는다. 마지막 cut이 같아도 앞부분 입력이 달라지면 거부한다.
- recovery/full_state는 checkpoint chain에서 시작한 LedgerReplaySink로 durable suffix를 대사한다. 이미 확정된 배치는 다시 쓰지 않고, native 스케줄링상 미확정인 작업은 queue에 남긴다. 이후 write-ahead cut은 형식을 끝까지 검사하되 자동으로 실행하지 않는다. 최종 원장이 복구 도중 바뀌면 거부하며 writer 없이 커널을 반환한다.

현재 API는 Tape physical seq 1부터의 원본 prefix가 필요하다. archived prefix proof/source 조립과 suffix-only 읽기 인덱스는 남는다. reader의 모든 입력을 끝까지 소비해야 범위 완전성이 확인되며 복구 조립은 이를 수행한다.

## 실행한 검증

기존 rust/target 하나에서 locked/offline/jobs=1, 테스트 단일 스레드로 실행했다. 임시 저장소는 pipeline/scratch/major_structure_20261005 아래 TempDir를 사용했다.

| 대상 | 최종 결과와 확인 내용 |
|---|---|
| crypto-store checkpoint 통합 | 5 passed. typed 다중 frame 왕복·bit exact·동일 파일 재사용, 변조/절단/trailing/pointer/경로 거부, 실제 자원 한도 거부 |
| checkpoint framing 내부 | 5 passed. 압축 frame 정상 decode, metadata·decompression bomb·잘못된 node/buffer/압축·종료 거부 |
| positioned_decision_tape | 5 passed. slice/stream 일치, chunk seal/캡처 위치, 누락·초과·I/O·무한 미봉인 cut·앞부분 변경 거부 |
| ledger_snapshot | 3 passed. physical checkpoint와 chain ordinal 구분, 뒤의 crash prefix, 미확정/실패 상태 capture 거부 |
| kernel_state_sections | 1 passed, 1.23s. 50,880-byte 실제 전체 파일, 원본 seed/context/정책 차이 거부, 새 owned 커널 350개 후속 판단 일치 및 durable suffix 복구·미확정 write-ahead 제외 |
| kernel_checkpoint_recovery | 1 passed, 0.08s. 실제 임시 Tape/SQLite에서 P0만 확정하고 펀딩·회계가 대기한 cut 복구, 다음 실제 writer flush 1회, 원본 행 불변·잘못된 prefix/범위 거부 |
| kernel_single_ledger | 2 passed. 기존 genesis 복구의 P1 부분 실패·회계/정산 queue 보존 |
| kernel_first_trade | 1 passed, 430.28s. BTC/ETH 6,200봉 native SCOUT 체결·CONFIRMATION 대기 cut의 전체 파일 저장, 원본 DTO/Kernel 해제 후 인증된 새 상태 복원, 이후 1,399개 판단 hash·최종 상태·기존 교체/보호/청산/원장 계약 일치 |
| replay_determinism crash_queue 단일 사례 | 1 passed, 71.00s. P0 선행 확정·대기열 재구성·후속 단일 확정·reference chain/최종 상태 일치 |
| arch_deps / arch_kernel_purity | 18 / 15 passed |
| 정적 검증 | store lib/checkpoint test clippy, runtime live-feature lib와 관련 7개 test target clippy -D warnings PASS. production 16경로 수동 safety PASS(무관한 env-key lint 제외). 소유 Rust 23파일 rustfmt 및 scoped whitespace check PASS |

큰 native 시험은 full-file 인증 후 fresh continuation의 검증이다. 작은 fixture와 부분 커밋 시험이 full_state suffix coordinator를 직접 검증한다. 이 두 범위를 합쳐 운영 cold boot 전체 인수라고 주장하지 않는다.

초기 실패 중 의미 있는 시험 수정: 일반 H4 입력만 있는 후속 구간은 durable 행을 만들지 않으므로 복구가 원래 checkpoint에서 멈추는 것이 맞았다. 마지막 시험 cut에 실제 내부 권한 변경을 넣어 durable 근거를 만들었다. 새 부분 커밋 fixture의 Writer에는 실제 append_checkpoint 위임을 추가하고 변조 fixture 시각도 정상 분 격자로 고쳤다.

기존 crash_queue 시험은 복구 함수·임시 원장 생성 전에 “a P0 row”로 실패했다. 현재 fixture registry의 active=[]와 첫 cut의 KillClear만으로는 180번째 cut 이후 거래/보호 P0가 보장되지 않았다. 해당 시험의 local Tape 360번째 cut에 native KillEntries를 넣고 Tape hash/config/fingerprint를 다시 계산했다. P0 overtaking·queue·정확히 한 번·상태/chain 단언은 유지했다. 과거 기록에는 통과 이력이 있어 과거부터 알려진 실패로 단정하지 않았다.

## 자원 측정과 남은 작업

1,120일 합성 준비 이력을 가진 BTC/ETH native fixture의 파일은 **439,141,232 bytes**였다. debug/shared host에서 작성 **93.6108719s**, 전체 파일 인증·decode **178.3207944s**다. 전체 테스트는 430.28s이며, 관측된 프로세스 peak working set은 2,207,936,512 bytes였다(프로세스 종료 전 조회값). 작은 50,880-byte fixture를 운영 크기로 사용하지 않는다. 현재 크기·시간으로 runtime 성능 인수를 선언하지 않는다.

큰 상태의 imported history 항목은 BTC 8,721,033 / ETH 8,721,031로 이전 측정과 일치했다. 이 synthetic fixture의 명시적인 file/token/import 예산은 운영 정책이 아니다. 과거 371일 JSON 결과와 준비 기간이 달라 압축률이나 성능 개선 비율을 계산하지 않았다.

다음 성능 대상은 capture 시 전체 lineage 복사와 각 revision에 반복 저장되는 누적 touches/reactions/member_reactions다. borrowed snapshot은 이미 원본 봉·ATR 배열·미래 timeline을 저장하지 않는다. 누적 prefix를 참조/차분으로 손실 없이 공유하고 exact bits·geometry·held·반응 순서·원본 미래 입력 binding을 보존하는 방향이 우선이다. 개별 section의 실제 byte 기여와 개선 폭은 아직 측정하지 않았다. 과거 prefix를 다시 계산하여 생략하는 방식은 별도 비용/정합 판단이 필요하다.

다음 실제 배선에는 recorder의 TapeReceipt physical seq와 capture 행을 포함한 prefix 보존, 완료 cut에서의 checkpoint 게시, checked DecisionSession resume, 미실행 WAL 처리, 원본 seed/context/bootstrap·authority 및 검증 후 writer 인계가 필요하다. execute_decision_recorder adapter는 존재하지만 확인한 src에서는 production caller가 없다. 실제 Desk 연결과 상주 자원 인수도 열린 작업이다. 목표와 I44는 in_progress다.

## 정리와 작업 경계

큰 시험 임시 폴더는 종료 직전 111개 파일, 논리 크기 489,844,299 bytes였고 TempDir 종료 후 경로가 사라진 것을 확인했다. 이번 테스트의 임시 store가 남지 않은 것도 확인했다. 동시 작업이 있어 실제 디스크 회수량 차이는 별도로 확정하지 않았다. 수동 삭제는 0 bytes다.

재사용 rust/target, 50,384-byte package baseline, 이전 자동 검토에서 삭제가 거부된 네 scratch 폴더는 유지했다. 별도 build target이나 운영 데이터 전체 사본은 만들지 않았다. 2026-10-06 00:24:56 KST 관측 C: free 262,784,651,264 bytes.

봇/collector 기동·재기동, 실주문/계좌/서명, 운영 kill 해제, 의존성 설치, commit/push는 하지 않았다. 기존 crash_queue는 지정된 과거 lake 입력을 읽는 테스트이며 쓰기 대상은 임시 SQLite였다. 기존 미커밋·스테이징 변경을 보존했다.

## 변경 파일

- rust/crypto-store/src/lib.rs
- rust/crypto-store/src/checkpoint.rs
- rust/crypto-store/src/checkpoint/token.rs
- rust/crypto-store/src/checkpoint/encode.rs
- rust/crypto-store/src/checkpoint/decode.rs
- rust/crypto-store/src/checkpoint/artifact.rs
- rust/crypto-store/src/checkpoint/framing.rs
- rust/crypto-store/src/checkpoint/columns.rs
- rust/crypto-runtime/src/decision_tape.rs
- rust/crypto-runtime/src/decision_tape/positioned.rs
- rust/crypto-runtime/src/decision_tape/positioned/stream.rs
- rust/crypto-runtime/src/kernel/snapshot.rs
- rust/crypto-runtime/src/kernel/snapshot/artifact.rs
- rust/crypto-runtime/src/kernel/ledger/snapshot.rs
- rust/crypto-runtime/src/recovery.rs
- rust/crypto-runtime/src/recovery/full_state.rs
- rust/crypto-store/src/checkpoint/framing/tests.rs
- rust/crypto-store/tests/checkpoint.rs
- rust/crypto-runtime/tests/kernel_state_sections.rs
- rust/crypto-runtime/tests/positioned_decision_tape.rs
- rust/crypto-runtime/tests/kernel_checkpoint_recovery.rs
- rust/crypto-runtime/tests/kernel_first_trade.rs
- rust/crypto-runtime/tests/replay_determinism.rs

진행 문서: PLAN.md, ARCHITECTURE.md §6-4, plan/scenario_first_v3.md I44. 기존 작업원장 crypto.jsonl에 in_progress로 기록한다.

