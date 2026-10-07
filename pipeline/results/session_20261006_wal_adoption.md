# I44 — 원본 physical WAL의 인증된 후속 적용

2026-10-06 작업. 기존 cold recovery는 확정 원장 suffix를 native Kernel에 대사하고 이후 WAL-only cut을 검사만 했다. 원본 physical cut을 재기록하거나 이미 경제 적용한 partial cut을 반복하지 않고, 인증한 writer로 남은 WAL을 순서대로 적용하는 경계를 연결했다. 시장 상태를 복원한 실행 세션은 아직 반환하지 않는다.

변경:

- `PositionedTapeReader::verified_prefix`는 예상 physical range를 오류 없이 EOF까지 읽은 뒤에만 증거를 반환한다. 마지막 cut을 한 번 읽었거나 iterator가 오류로 종료된 것은 EOF 인증이 아니다. capture/lease 등 마지막 결정 뒤의 행도 전체 prefix에 포함한다.
- `FullRecovered`는 기존 단일 순회가 인증한 전체 Tape prefix/range와 원장 physical tail을 보존한다. 일반 복구 소비자도 읽기 전용 accessor로 이 증거를 조회할 수 있다. ledger의 chained head만으로는 checkpoint pointer 추가를 식별하지 못하므로 physical tail도 함께 비교한다.
- pending reconciliation은 원래 WAL cut의 position/content digest/global prefix를 보관한다. pending 수·소비 sequence interval 수·WAL position 수의 합이 호출자의 기존 live entry budget을 넘으면 거부한다. cut 본문 전체를 큐에 복사하지 않으며 적용 순회는 기존 bounded decoder로 한 cut씩 읽는다.
- `TapeWriter::with_locked_reader`는 자기 저장 경로의 reader만 closure에 제공한다. closure 동안 동일 writer의 불변 borrow와 독점 lock을 유지하고, uncertain lineage는 callback 전에 거부한다. 별도 writer·append·flush·전체 scan을 추가하지 않는다.
- `RecorderRecovery::apply_write_ahead(self, &TapeWriter, WriterSink)`는 writer의 run/full ledger tail, 정확한 checkpoint pointer, 전체 Tape prefix/next physical row를 대사한 뒤 writer를 연결한다. 새 원시 입력 순번을 발급하거나 Tape 행을 append하지 않는다. legacy Tape의 기존 WAL 적용과 새 입력 allocator의 legacy origin 거부는 서로 다른 경계다.
- 적용 직전마다 cold pass가 보관한 다음 original WAL position과 다시 읽은 cut을 정확히 비교한다. pending의 원래 receipt/sequence/body/close/bytes와 eligibility를 검사하고 다음 cursor·retention·count를 먼저 계산한다. 실제 native step 성공 뒤에만 pending과 proof/cursor를 함께 전진시킨다. per-cut sequence lookup은 한 번 만든 map을 사용한다.
- 이미 native 적용된 partial cut은 다시 실행하지 않는다. 미확정 queue를 별도 flush하지 않고 다음 original cut의 기존 P0→P1→P2→P3 scheduling에 넘긴다. final queue가 남거나 chain이 실제 writer tail과 다르면 완료 반환을 거부한다.
- 실패는 소유권을 소비하므로 같은 경제 객체로 재시도할 수 없다. 앞선 cut/배치는 이미 durable할 수 있으므로 새 cold recovery가 실제 확정 prefix에서 재구성해야 한다. 성공 뒤 writer는 분리·해제하며 결과는 계속 시장 정합 대기인 읽기 전용 owner다. 일반 transport/session 실행 권한은 부여하지 않는다.

실행 증거:

- 공통 `--manifest-path rust/Cargo.toml --locked --offline -j1`, 공유 `rust/target`, `CARGO_BUILD_JOBS=1`, 기존 소유 scratch TEMP/TMP. 실제 SQLite/Arrow 파일은 격리 TempDir이고 입력은 synthetic native decoded fixtures다. 운영 저장소는 사용하지 않았다.
- `cargo test ... -p crypto-store --lib --test tape`: lib 10 + Tape 13 통과, build 4.82s. 실제 자기 행 조회·callback 동안 second writer 거부·Arrow 실패 후 callback 미호출을 확인했다.
- `cargo test ... -p crypto-runtime --features live --lib --test live_decision_session --test positioned_decision_tape --test kernel_checkpoint_recovery`: lib 38, session 33, positioned 9, kernel checkpoint 1 통과, build 52.25s. session 33 안의 기존 WAL-only/mixed/partial 시험을 아래 실제 후속 적용까지 확장했다.
- WAL-only B2/B3는 completed 1→3, pending 2→0, WAL 2→0으로 진행하고 정상 native twin의 원래 final position·chain·summary·전체 Kernel sections와 일치했다. 기존 Tape 전체 행과 next physical sequence는 그대로였다. 성공 객체의 반복 호출은 추가 원장 기록이 없고, fresh cold recovery도 완료 상태를 그대로 복원했다.
- mixed durable B2 + WAL B3는 남은 원래 pending 한 개만 소비하여 completed 3, pending 0이 됐다. 원래 receipt/sequence/body를 검증하고 native twin의 전체 상태와 일치했다.
- 실제 partial B2는 FundingSettled/AccountingBoundary만 확정되고 P3 queue가 남아 있었다. original B3 WAL 적용 후 queue 0, funding source 1, FundingSettled 행 1을 확인했다. 기존 원장 행 전체 prefix와 Tape 전체 행은 보존됐고, 기존 partial native owner가 같은 B3를 다음 step으로 처리한 기준 chain·summary·전체 sections와 일치했다.
- 새 writer 거부 3 cases도 실행했다: recovery 뒤 Tape prefix 변경, chained head는 같지만 checkpoint pointer가 추가된 physical ledger tail 변경, 실제 writer의 commit row 제한 거부. 앞의 두 조건은 경제 효과 전에 거부했다. 마지막은 실패 객체를 소비하고 fresh cold recovery 후 정상 writer로 완료하며 Tape를 보존했다. 최종 filtered 3 cases 통과, build 11.74s/run 0.22s.
- 최초 장애 fixture는 W5면 capability 행도 거부될 것으로 기대해 1 case 실패했다. 생산 정책은 W5에서도 capability 상태를 기록하도록 허용하고 있었다. 이 정상 계약을 유지한 채 fixture를 `max_rows_per_commit=1`인 실제 격리 writer로 바꾸어 commit/rows 오류와 원장 무변경을 확인했다. 운영 저장 정책이나 상한은 변경하지 않았다.
- store lib+Tape clippy 통과(1.54s), runtime live lib+위 3 targets clippy 통과(6.91s), runtime 기본 non-live lib clippy 통과(7.24s), 모두 `-D warnings`. 처음 non-live 검사에서는 새 private proof 필드가 live에서만 읽혀 dead-code 오류가 났고 일반 복구용 읽기 전용 accessor로 해결했다. 초기 unused import 경고도 제거했다.
- 생산 8경로 manual safety PASS. 소유 Rust 14경로 rustfmt --check 및 scoped diff 검사 통과. Windows linker의 lib/exp 생성 안내와 Git의 LF/CRLF 안내 외 최종 검사 오류는 없다.

변경 경로:

- store: `rust/crypto-store/src/tape/writer.rs`.
- runtime: `src/decision_tape/positioned/stream.rs`, `src/recovery/full_state.rs`, `src/live/recorder/checkpoint/recovery.rs`, 새 `checkpoint/recovery/wal.rs`, `src/live/recorder/inputs/reconcile.rs`, `inputs/reconcile/sequences.rs`, 새 `inputs/reconcile/wal.rs`.
- tests: `tests/positioned_decision_tape.rs`, 새 `positioned_decision_tape/verified_prefix.rs`, `tests/live_decision_session/checkpoint/recovery.rs`, `recovery/adoption.rs`, 새 `recovery/wal_refusal.rs`, `checkpoint/partial.rs`.
- 기존 PLAN·ARCHITECTURE·승인 세부 계획의 I44 문단과 이 결과 파일.

남은 경계:

WAL은 이전 실행이 기록한 정확한 결정의 후속 적용이다. checkpoint 이후 기록되지 않은 raw market recurrence나 최신 호가를 재구성하지 않는다. core와 sampled/selectors는 여전히 checkpoint 기준이므로 새 실행 session을 만들 수 없다. 원본 seed 영속 확보, 기존 미예약/봉인 namespace 이관, 시장 정합과 새 transport/core/session binding, 잔여 partial queue에 다음 실제 cut을 공급할 조립, live context/R9의 전략 소비·Desk·상주 자원·C90-34/35 전체 인수가 남는다. CLI는 capture-only이며 실제 가동이나 경제성 입증은 아니다.

정리: 격리 TempDir와 linker 임시 파일은 자동 정리됐다. 2026-10-06T05:03:37.9270003+09:00 점검에서 소유 scratch에는 기존 4개 폴더와 `existing_packages.json`만 남았고 C: 여유는 255,224,119,296bytes였다. 수동 삭제·측정된 수동 회수량 0bytes, 자동 회수량은 미측정. 다시 사용할 공유 빌드 캐시는 유지했다. 봇/collector 기동·재기동, 운영 replay·사용자 데이터 삭제, kill 해제, 의존 설치, commit/push는 실행하지 않았다.
