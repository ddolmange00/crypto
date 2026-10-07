# 2026-10-06 — 공동 checkpoint 파일 인증·복원과 관찰 시각 보존

목표: 앞서 구현한 core/session 상태를 Kernel과 같은 파일로 봉인하여 다른 시점의 owner가 섞이지 않게 하고, 실제 저장 파일에서 복원한 다음 결정까지 연결한다. 전략/포지션관리의 중복 효과를 방지하기 위한 복구 작업이다. 전체 상주 자동매매·Desk·경제성 인수는 여전히 진행 중이다.

구현:

- 기존 typed Arrow IPC/ZSTD store codec에 generic companion을 같은 파일로 기록하는 native artifact API를 추가했다. 새 envelope는 `crypto.v3.KernelStateCompanionFile.v1`이다. 기존 kernel-only writer의 schema/필드 구조와 엄격한 reader를 유지하며, kernel은 live owner 타입에 의존하지 않는다. 별도 JSON tree나 companion 파일 사본을 만들지 않는다.
- 기존 store의 제한된 file/frame/token/text/depth 역직렬화, 동일 file handle의 읽기 전후 digest/길이 인증, fsync·내용 주소 기반 immutable 게시를 재사용한다. native kernel capture와 core/session을 같은 session borrow 아래 결합하고, 파일이 성공한 뒤에만 기존 ledger writer에 pointer를 기록한다.
- `CapturedRecorderCheckpoint`는 외부 DTO 역직렬화로 만들 수 없다. observation cutoff는 마지막 decision cut 이후 pending 입력을 포함할 수 있다. 두 시각을 구분하고 실제 cut 수·Tape 위치·kernel ledger section·core sequence가 일치해야 한다. native sequencer의 마지막 할당값을 공동 파일에 봉인하며, physical Tape row seq를 ingest seq로 대체하지 않는다.
- 파일 budget 실패는 pointer를 만들지 않고 healthy owner를 보존한다. 파일 성공 후 pointer 쓰기가 실패하면 session/core를 모두 latch한다. 파일 쓰기 실패와 애매한 원장 게시 실패를 같은 성공 상태로 취급하지 않는다. 새 background writer나 checkpoint cadence는 추가하지 않았다.
- `read_recorder_checkpoint`는 인증된 파일에서 core를 복원하고 live entry/string budget을 core+companion+session+ledger+입력 집계 전체에 분배한다. `PreparedDecisionSession`은 실제 native 입력을 한 번 준비하고 한 번 bind한다. 마지막 cut/원장/cursor뿐 아니라 인증된 Kernel의 cached immutable config/source binding을 비교한다. 전체 history를 다시 capture/hash하여 binding을 확인하지 않는다.
- 기존 `Kernel::restore_captured_owned_state`가 원래 config/source와 native kernel owner budget을 검사한다. 새 파일 reader가 Kernel의 모든 native owner를 이미 복원했다는 의미는 아니다. capture는 기존 campaign 검증을 사용하고, kernel owner budget은 기존 native restore 단계에서 적용한다.
- companion artifact의 suffix 복구 API와 `PreparedResident` 진입점을 추가했다. 동일 물리 pointer의 파일을 한 번 읽고 기존 Kernel suffix/partial queue 알고리즘을 공유한다. 반환 companion은 checkpoint 당시의 상태이므로, suffix까지 전진한 Kernel에 그대로 붙이지 않는다. 이 API는 이후 recorder 입력 대사나 writer 연결 권한을 부여하지 않는다.

검토에서 발견하고 수정한 결함:

1. 원천별 latest timestamp만으로는 이미 처리한 receipt 최댓값을 증명하지 못했다. 실제 funding poll 200 뒤 지연된 empty poll 100이 들어오면 census의 last timestamp가 낮아지고, 이미 소비된 settlement는 오래된 source cursor만 남아 cutoff 150을 허용할 수 있었다. native core에 단조 증가한 관찰 시각을 기록하고 `RecorderCore.v2`에 보존했다. frame/poll/lifecycle/failure receipt·timer·snapshot 요청·decision/restart 시각을 반영하며, depth 실패의 실제 관찰 시각과 미래 retry deadline을 분리했다. nested owner는 이 관찰 시각 안에서 검증하고 과거 cutoff/restart를 거부한다. 기존 snapshot의 관찰 시각을 추정하여 채우는 호환 폴백은 없다.
2. 동일 ledger section과 마지막 decision 시각만으로는 조용한 config 차이를 막지 못했다. 공동 파일의 prepared session에 immutable Kernel binding을 결합했다. 실제 ledger가 같은 상태에 도달한 `risk.r_fraction + 1` 시험 kernel도 bind를 거부한다. 정상 경로의 전체 native Kernel restore 검증은 유지한다. 임의로 변경한 모든 Kernel RAM을 prepared bind 하나가 재인증한다는 주장은 하지 않는다.

검증(격리 TempDir·SQLite·Tape, 실제 네트워크/운영 기동 없음):

- `cargo test --manifest-path rust/Cargo.toml --locked --offline -j1 -p crypto-runtime --features live --test live_decision_session -- --test-threads=1`: 신규 공동 파일·publication 거부를 포함한 17 cases 통과. 파일 복원 branch의 원래 kernel/core/session을 모두 폐기하고, 실제 pointer/file에서 새로운 owner를 복원했다. 이후 같은 입력·timer·3개 cut의 실제 TapeReader 행·physical position·hash·summary·core/session bytes·SQLite chain이 무중단 twin과 일치한다. 비교용 native twin은 유지했으나 복원 branch의 원래 native owner는 재사용하지 않았다.
- 실제 artifact 변조/절단, live/input 정책 변경, live/token/native kernel owner 예산 부족, 기존 kernel-only reader의 companion envelope 거부를 확인했다. 이 fixture는 CORE5 빈 seed로 입력/저장 정합을 검증하며 전략 또는 수익성 인수로 사용하지 않는다.
- 파일 byte budget 거부 후 실제 SQLite pointer 미추가·core/session 무변경·정상 retry 성공을 확인했다. 파일 성공 후 없는 sink/명시적 pointer 실패에서 양 owner latch·후속 cut/capture/checkpoint retry 거부를 확인했다.
- `cargo test ... --features live --test live_decision_session --test live_core_snapshot --test live_book_kernel -- --test-threads=1`: 관찰 시각 수정 후 session 17·core 6·book-kernel 4 cases 통과(exit 0; 빌드 33.27s). poll 200→100 후 cutoff/restart 150 거부, JSON 복원 후 floor 유지, timer 250 이후 cutoff/restart 249 거부를 포함한다. 기존 새 epoch·old reply 거부·baseline·sequence exhaustion 계약도 통과했다.
- 최종 `cargo test ... --features live --test live_decision_session --test resident_bootstrap --test kernel_checkpoint_recovery -- --test-threads=1`: exit 0; 17/5/1 cases. 조용한 risk 정책 변경의 동일 ledger section을 먼저 확인하고 immutable binding 거부를 검증했다. resident kernel-only와 companion 경로 모두 같은 3-cut suffix·다음 native hash/summary·원장 무변경을 확인했다. 기존 committed P0/P1 이후 미확정 funding queue 보존과 정확히 한 번의 flush도 통과했다. 빌드 15.89s, session 0.67s·resident 7.35s·partial 0.08s는 개발 호스트 관측이다.
- 최종 `cargo clippy --manifest-path rust/Cargo.toml --locked --offline -j1 -p crypto-runtime --features live --lib --test live_decision_session --test live_core_snapshot --test live_book_kernel --test resident_bootstrap --test kernel_checkpoint_recovery -- -D warnings`: exit 0, 6.68s. 내부 관찰 함수 이름 정리 후 같은 명령도 exit 0, 5.68s.
- `.venv-win/Scripts/python.exe scripts/diagnostics/safety_invariant_check.py --paths <생산 18경로>`: PASS. 소유 Rust 23경로 rustfmt/scoped diff 확인. Windows linker의 lib/exp 생성 안내 warning은 별도로 남았다.

검증 과정의 실패: refusal child module이 아직 작성 중일 때 parent target을 먼저 컴파일해 파일 부재 오류가 한 번 발생했다. child 작성 완료 후 실행했다. parent hook 정렬의 rustfmt 차이도 반영했다. 이후 검증은 위 실제 결과와 같으며 정책/안전 기준을 낮추지 않았다. 기존 큰 history codec/owner 형식은 바꾸지 않아 1,120일 rich file benchmark를 반복하지 않았으며 새 live 공동 artifact의 상주 성능 인수를 주장하지 않는다.

주요 변경 파일:

- `rust/crypto-runtime/src/kernel/snapshot/artifact.rs`, 새 `artifact/companion.rs`: generic 동일 파일 envelope·공유 인증 경계.
- `kernel/snapshot.rs`, `snapshot/restore.rs`: cached immutable binding 검증 재사용.
- `recovery/full_state.rs`, `live/recorder/resident.rs`: 동일 artifact의 companion을 돌려주는 기존 suffix 복구 연결.
- 새 `live/recorder/checkpoint.rs`, `session/checkpoint.rs`; `recorder/mod.rs`, `session.rs`, `session/snapshot.rs`: 실제 native capture·file/pointer 게시·전체 live owner 검증·prepared bind.
- `live/recorder/core.rs`, `core/snapshot.rs`, `core/transport_resume.rs`, 새 `core/observation.rs`, `recorder/decision.rs`, `live/ingest.rs`, `depth_fetch.rs`: 관찰 최댓값과 실제 depth 실패 시각 보존.
- `tests/live_decision_session.rs`, 새 `live_decision_session/checkpoint.rs`, 새 `checkpoint/refusal.rs`, `tests/live_core_snapshot.rs`, `tests/resident_bootstrap.rs`: 실제 파일/원장/후속 동작 검증.
- `PLAN.md`, `ARCHITECTURE.md`, `plan/scenario_first_v3.md`: 열린 복구 경계 갱신.

다음 작업과 경계:

`ARCHITECTURE.md` §6-4와 `STRATEGY.md` EXEC-05는 경제 상태의 정확한 대사, 정합 전 신규 위험 0, 정지 중 봉의 순차 LATE 처리·소급 진입 0·위험 축소/mark 백필 보호를 요구한다. 원시 L2/bookTicker 보관과 tick마다 전체 snapshot은 금지다. 따라서 결정 Tape에 없는 post-checkpoint core RAM을 원시 tick 보관으로 대체하거나 전체 core를 무조건 초기화하는 방향을 택하지 않는다. checkpoint pending 입력의 실제 cut sequence/body 소비를 검증하고, 기존 native disconnect/gap/partial-minute 규칙에 따라 재동기화 가능한 시장 입력과 명시적 정합 대기를 구분하는 coordinator가 다음이다. Kernel durable suffix와 미확정 queue의 경제 상태 보존은 그 전제다.

원본 seed artifact 영속 확보, 이후 입력/WAL의 대사·새 source 재동기화, writer lease/authority, live context/R9·Desk·상주 시간/RSS/WAL 인수와 C90-34·35 전체 장애 인수는 남는다. `record --run`은 capture-only다. 이번 작업에서 bot/collector 기동·재기동, 운영 저장소 replay/변경, 외부 주문·계좌 접근, kill 해제, 의존 설치, commit/push는 실행하지 않았다.

정리: 소유 시험 TempDir는 종료 때 자동 정리됐으며 scratch는 기존 4개 폴더와 `existing_packages.json`만 남았다. 수동 삭제/측정된 회수 용량은 0bytes, 자동 임시물 회수량은 미측정이다. 공유 `rust/target`은 다음 빌드에 재사용하므로 유지했다. 2026-10-06T02:44:48.1339191+09:00 C: 실제 여유는 259,600,756,736bytes였다. 캐시 상한을 맞추기 위한 삭제·재생성은 하지 않았다.

Rollback: 이번 generic companion·공동 checkpoint·prepared binding·관찰 시각 변경과 해당 시험만 선별한다. 같은 파일의 앞선 WS/depth/strategy/recovery 변경과 다른 세션의 미커밋 자료, 운영 데이터는 보존한다.
