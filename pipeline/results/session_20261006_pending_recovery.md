# I44 — 공동 checkpoint 이후 pending 소비 대사

2026-10-06 작업. 앞선 공동 typed checkpoint를 기존 Kernel의 실제 durable suffix 복구와 연결했다. 목적은 재시작 때 이미 처리한 입력을 분할진입·익절 판단에 다시 넘기지 않고, Tape에만 남은 입력을 처리 완료로 오인하지 않는 것이다. 운영 기동과 수익성 인수는 이 결과에 포함하지 않는다.

구현:

- `recovery/full_state.rs`의 기존 알고리즘에 isolated companion prepare/observe 경계를 추가했다. 같은 인증 파일을 한 번 읽고 원래 physical Tape prefix를 한 번 순회한다. 실제 native Kernel step 이후 callback에는 applied=true, 미적용 write-ahead cut에는 false를 전달한다. 기존 API는 같은 경로의 no-op callback을 사용한다. EOF·exact physical range·checkpoint anchor·ledger head/tail 대사와 미확정 queue 보존은 유지한다.
- 새 `CheckpointInputReconciliation`은 인증·복원된 native 입력에서 bounded pending proof를 만든다. 원래 ingest sequence·전체 envelope(수신 시각과 provenance 포함)·typed body를 비교한다. Bar late 변환은 평상시 `DecisionInputs::prepare`와 같은 `Pending::body_at` 함수를 사용한다. 소비 자격이 있는 입력의 누락, 이전 sequence 재사용, receipt/body 변조, 다음 cut의 재등장을 거부한다.
- 전체 native step이 실행된 partial-ledger cut은 입력 소비로 인정하면서 Kernel의 미확정 경제/상태 queue를 보존한다. WAL-only cut은 물리적 기록의 계보를 검증하되 실제 소비로 인정하지 않는다. 모든 suffix 검증이 끝나야 결과를 공개하며, 실패 시 외부 저장소나 기존 owner를 변경하지 않는다.
- 새 `recover_recorder_from_checkpoint`와 `PreparedResident::recover_recorder`가 같은 원본 config/source·정책·공동 파일·Kernel suffix·pending 대사를 연결한다. `prepare_owners`를 기존 reader와 공유하여 schema/cut/count/ledger/immutable binding/cursor 및 중첩 예산 검사를 재사용한다.
- `RecorderRecovery`는 경제 상태와 pending 대사 결과의 읽기 전용 조회만 제공한다. 원래 core/session은 checkpoint 당시 상태로 보존하며 mutable Kernel, writer, runnable session/core를 내보내지 않는다. 공개된 ingest 최댓값은 기록에서 관측한 하한이며 원래 전체 dequeue high-water로 승격하지 않는다. suffix가 비어 있어도 마지막 durable 기록과 종료 사이에 미기록 관찰이 있을 수 있으므로 시장 정합 대기를 유지한다.

실제 검증:

- `cargo test --manifest-path rust/Cargo.toml --locked --offline -j1 -p crypto-runtime --features live --test live_decision_session --test resident_bootstrap --test kernel_checkpoint_recovery -- --test-threads=1`: exit 0, session 20·resident 5·기존 partial recovery 1 통과. 빌드 43.33s; 실행 1.01s/7.45s/0.13s는 공유 개발 호스트 관측이다.
- 신규 cold fixture는 실제 TempDir SQLite pointer/typed artifact/DecisionTape를 사용한다. 원래 kernel/core/session을 폐기하고 이후 2개 durable cut을 복구한 전체 Kernel sections·chain·summary·ledger section·최종 physical position이 원래 native 실행과 일치한다. checkpoint pending 2개는 한 번씩 소비됐고 원래 checkpoint core bytes는 보존된다.
- 실제 native reference의 후속 2개 cut을 원본 prefix 뒤 Tape에만 게시하고 base ledger는 checkpoint에서 유지했다. 복구는 Kernel을 checkpoint 이후로 적용하지 않으며 pending 2개를 미소비로 남긴다. 이 fixture는 원장 행을 지우거나 수정하지 않는다.
- 정상 Tape codec으로 재인코딩한 WAL의 pending 누락·동일 sequence의 OHLC body 변경·receipt 변경·다음 cut 재등장 4가지는 실제 pending auditor에서 거부된다. base ledger가 checkpoint에 있으므로 다른 ledger-divergence 검사가 대신 실패한 결과가 아니다. 실패 전후 실제 ledger tail과 모든 physical Tape row가 같다.
- 부분 commit fixture는 동일 joint checkpoint 이후 실제 native funding/accounting P1 기록을 저장하고 P3 sink만 지연시켜 queue가 남도록 한다. 실제 queue 발생과 durable funding/accounting row를 먼저 확인했다. 복원 후 queue·chain·summary·position이 같고 해당 cut의 checkpoint pending 2개는 소비된다. 부분 상태는 정상 checkpoint로 인증되지 않는다. 이 fixture는 빈 owned seed와 zero-exposure funding을 사용하며 실제 포지션 수익성 또는 전체 C90-35 장애 인수를 입증하지 않는다.
- 위 변조/partial fixture 추가 후 `cargo test ... --features live --test live_decision_session -- --test-threads=1`: exit 0, 22 cases 통과; 빌드 5.03s, 실행 1.32s. 기존 late-bar/mark/session 실패 계약도 유지했다.
- `cargo clippy --manifest-path rust/Cargo.toml --locked --offline -j1 -p crypto-runtime --features live --lib --test live_decision_session --test resident_bootstrap --test kernel_checkpoint_recovery -- -D warnings`: exit 0, 8.28s.
- `.venv-win/Scripts/python.exe scripts/diagnostics/safety_invariant_check.py --paths <생산 7경로>`: PASS. 소유 Rust 11경로 rustfmt 및 해당 코드/문서의 scoped diff 검사를 통과했다. Windows linker lib/exp 안내와 Git의 LF→CRLF 안내는 출력됐으나 검사 실패는 없었다. 이 작업의 compile/test 실패는 없었다.
- 별도 agent의 정적 검토는 pending/late/receipt, partial queue, WAL 적용 구분, 조회 전용 경계를 확인했다. 이 정적 검토를 위 실행 결과와 별개의 실행 증거로 세지 않는다.

변경 경로:

- `rust/crypto-runtime/src/recovery/full_state.rs`
- `rust/crypto-runtime/src/live/recorder/inputs.rs`, 새 `inputs/reconcile.rs`
- `rust/crypto-runtime/src/live/recorder/checkpoint.rs`, 새 `checkpoint/recovery.rs`
- `rust/crypto-runtime/src/live/recorder/session/snapshot.rs`, `resident.rs`
- `rust/crypto-runtime/tests/live_decision_session/checkpoint.rs`, 새 `checkpoint/recovery.rs`, `checkpoint/recovery/adversarial.rs`, `checkpoint/partial.rs`
- `PLAN.md`, `ARCHITECTURE.md`, `plan/scenario_first_v3.md`의 기존 I44 문단을 갱신했다.

다음 경계:

실제 코드 조사에서 `prepare_transport_restart`는 old book/request·route epoch를 처리하지만 모든 census/mark/trade/OI/premium/context recurrence를 복구하지 않는다. 특히 첫 `core.evaluate`는 checkpoint에 남은 열린 집계를 `close_due`로 게시할 수 있다. `TradeMinuteBuilder::reset_after_gap`은 열린 minute뿐 아니라 마지막 ID도 제거하므로 증명된 catch-up cursor 보존과 같지 않다. 확인한 mark/sample/context owner에는 범용 gap/reset API가 없다. 이 상태를 정상 READY로 넘기거나 전체 core를 무조건 초기화해서는 안 된다.

다음은 native disconnect/gap/partial 규칙에 맞춘 owner별 시장 recurrence 재동기화, 증명 가능한 수신 순번·cursor와 실제 관측의 결합이다. 원본 seed artifact 영속 확보, 미적용 WAL의 후속 처리, writer lease/authority, live context/R9·Desk, 시간/RSS/WAL 및 C90-34·35 전체 인수도 남아 있다. raw L2/bookTicker 저장이나 tick별 전체 snapshot을 새로 만들지 않았다. `record --run`은 여전히 capture-only이며 이번 작업은 bot/collector 기동·재기동, 운영 저장소 replay, kill 해제, 외부 주문·계좌, 의존 설치, commit/push를 수행하지 않았다.

정리: 소유 시험 TempDir는 종료 시 자동 정리됐다. scratch에는 기존 `crypto_i43_gate_pzLp1v`, `crypto_i43_gate_xR7fEd`, `crypto_i43_net_BLslVc`, `crypto_i43_net_py2fTl`, `existing_packages.json`만 남았다. 수동 삭제/측정된 회수량은 0bytes이며 자동 임시물 회수량은 미측정이다. 공유 `rust/target`은 바로 재사용하므로 유지했다. 2026-10-06T03:06:08.0946715+09:00 C: 여유는 258,492,989,440bytes였다. 저장 상한을 맞추기 위한 캐시 삭제·재생성은 하지 않았다.

Rollback은 이번 observer/coordinator/pending 대사 변경과 해당 시험만 선별해야 한다. 같은 파일의 앞선 checkpoint·WS/depth·strategy 변경, 다른 세션의 미커밋 자료와 운영 데이터를 보존한다.
