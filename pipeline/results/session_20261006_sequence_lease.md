# I44 — 단일 TapeWriter의 영속 수신 순번 예약

2026-10-06 작업. 원시 L2·bookTicker처럼 Tape에 기록하지 않는 입력과 미완료 파생 입력도 dequeue 순번을 소비한다. 기존 관측 순번의 최댓값만으로는 재시작 후 번호 재사용을 막을 수 없었다. 기존 writer가 사용 전에 순번 범위를 영속 예약하고, 재개방 시 예약 끝에서 발급하도록 실제 수신·결정 경로에 연결했다.

변경:

- store의 `IngestSequenceLease.v1`은 버전·first·end_exclusive만 담는 typed R11 ClockTick metadata다. canonical payload/event digest, 전체 envelope/key, 정수 범위와 알려진 schema를 엄격히 검증한다. Arrow Tape 안에 기록하며 별도 파일·원시 호가 저장·새 writer/loop를 만들지 않는다.
- `TapeWriter::allocate_ingest_sequence`는 필요한 범위를 기존 durable append로 기록한 뒤 번호를 반환한다. 범위 안에서는 메모리 cursor만 움직인다. `TapePolicy.ingest_sequence_block_size` 기본값 4096은 명시된 `unverified initial`이며 처리량 인수값은 아니다. 요청 minimum이 뛰면 사이 번호도 예약·폐기 처리하여 0부터 연속된 범위를 유지한다. exclusive end 때문에 발급 가능한 마지막 번호는 i64::MAX-1이다.
- 기존 lock 아래 continuity/global-prefix scan이 같은 순회에서 예약 끝을 복원한다. reopen의 첫 발급은 이전 범위 끝 이상이며, 사용되지 않았거나 capture/decision으로 남지 않은 번호도 다시 쓰지 않는다. 범위 한 건마다 별도 전체 scan을 하지 않는다. 원장/시장 상태의 실행 권한은 이 allocator가 부여하지 않는다.
- legacy 미예약 Tape 및 일부 prefix를 봉인한 origin은 완전한 예약 원본의 인증 이관 전 allocation을 거부한다. 일반 Tape의 기존 읽기/append API는 유지하지만 production Store는 이런 origin을 열 때 먼저 거부한다. 기존 데이터는 변경·삭제하지 않았다.
- 임의 metadata append도 전체 범위를 사용 불가로 건너뛰며, 실제 성공한 allocation 호출만 자기 새 예약에서 번호를 발급한다. 중첩·구간 공백·범위 밖 capture를 거부한다. append 실패의 uncertain latch가 있으면 기존 예약에 남은 번호도 reopen 전까지 발급하지 않는다.
- `IngestSequenceSink`를 RollupSink/DecisionCutSink 공통 계약으로 연결했다. 기본 no-op 구현은 없으며 Store와 WatermarkGatedSink는 같은 TapeWriter로 위임한다. 테스트용 synthetic sink는 명시적인 in-memory grant를 제공한다.
- core는 예약 성공 후 WS depth/census·frame counter·rollup·observer를 적용한다. REST의 query receipt 검증은 예약보다 먼저 하고, 해당 batch 번호를 모두 확보한 뒤 적용한다. HL frame과 timer mark·bar capability·staged book fact도 동일 allocator를 사용한다. `assign_reserved`는 발급된 번호로 원래 envelope를 만들며 counter를 두 번 증가시키지 않는다. 실패는 기존 core/session latch로 전파한다.
- R9 query 준비는 읽기 전용으로 분리했다. 실제 적용 단계에서 poll coverage 요구를 설정하므로 빈/포화 응답도 기존 timer 계약을 유지한다.
- 세 recorder decoder는 예약 행을 완료 cut 사이에서만 허용하고 원래 physical prefix에 포함한다. 이후 예약의 연속성과 알려진 예약 끝을 넘는 raw/inner-cut 순번을 검사한다. decision-only decoder와 chunk 내부는 계속 엄격하게 거부한다. Store의 tape_records는 예약을 포함한 physical 행 수이고 core counter는 raw capture 수를 유지한다.

실행 증거:

- 공통 `--manifest-path rust/Cargo.toml --locked --offline -j1`; 공유 `rust/target`, `CARGO_BUILD_JOBS=1`, 기존 소유 scratch TEMP/TMP. 격리 TempDir·synthetic decoded input만 사용했다.
- `cargo test ... -p crypto-store --lib --test tape`: 최종 lib 9·Tape 13 cases 통과, build 5.17s. 실제 파일에서 발급 0·1은 예약 행 한 개만 만들며, capture 행 없이 unclosed drop/reopen 후 4096, 다음 reopen 후 8192를 발급했다. minimum 점프, 예약 실패의 prefix/번호 불변, 중첩 거부, legacy/archived 거부, canonical 한계 소진을 확인했다.
- private native Arrow stream을 실제로 종료한 뒤 새 예약 쓰기를 실패시켰다. 이후 prefix 조회와 기존 미사용 번호 발급이 모두 거부되고, reopen은 마지막 완전한 예약 끝에서 재개했다. 실패한 새 예약은 발급되지 않았다.
- runtime 영향 target 최종 결과: decision_tape 14, positioned_decision_tape 8, live_book_kernel 4, live_census 24, live_context 8, live_core_snapshot 13, live_decision_session 33, live_input_snapshot 2 cases 통과. 각 target은 실제 실행했다. 최초 8-target build 1m14s, 마지막 positioned build 10.58s/실행 2.62s는 개발 호스트 관측이다.
- 실제 Store에 bookTicker와 WS aggTrade를 넘겨 원시 행 없이 순번 0·1 및 예약 행만 남겼다. core JSON 복원과 Store reopen 후 CORE5 봉·native capability cut의 모든 번호는 다음 예약 범위에 있었고 원래 prefix는 보존됐다. 실제 zone cap 거부는 frame counter/book/pending 변경 전에 멈추며 core를 latch했다.
- 기존 실제 공개 depth→coherent book→공통 Kernel→Tape/SQLite 동일 전이·hash, Store mark/bar→동일 replay, R9 포화/지연/만료 응답, checkpoint/pending/WAL/부분 원장 queue, backfill 증가 차단·보호 감축 회귀도 통과했다.
- slice/stream/일반 recorder decoder의 prefix 일치, metadata 변경 시 cut digest 유지·prefix 변경, unknown/corrupt/중첩·범위 초과와 chunk 내부 삽입 거부를 확인했다. strict decision-only reader는 metadata를 자동 숨기지 않는다.
- 초기 store compile은 canonical_digest import 경로 오류로 실패해 실제 `ids` 모듈로 수정했다. 첫 runtime 전체 실행에서는 동작상 거부가 정상 발생했지만 구간 연속성 검사로 바뀐 오류 문구의 옛 기대값 때문에 positioned 1 case가 실패했다. 기대 문구를 맞춘 후 해당 8 cases가 통과했다. 계약·거부 조건은 완화하지 않았다.
- `cargo clippy ... -p crypto-store --lib --test tape -- -D warnings`: 통과, 2.84s. runtime lib+위 8 targets clippy: 통과, 14.95s. 생산 18경로 safety PASS. 소유 Rust 31경로 rustfmt 및 scoped diff 검사 통과. Windows linker lib/exp 생성 안내와 Git의 LF/CRLF 안내 외 최종 검사 경고는 없다.

변경 범위:

- store 생산: `rust/crypto-store/src/tape/{mod,policy,reader,writer}.rs`, 새 `tape/ingest_lease.rs`, 새 `tape/writer/ingest.rs`.
- runtime 생산: `rust/crypto-runtime/src/live/normalize/mod.rs`, `live/recorder/{core,decision_sink,session,decision,sink,start}.rs`, `live/recorder/core/trade_poll.rs`, `decision_tape.rs`, `decision_tape/{recorder,positioned}.rs`, `decision_tape/positioned/stream.rs`.
- store 시험: `src/tape/writer/failure_tests.rs`, `tests/tape.rs`, 새 `tests/tape/ingest_lease.rs`.
- runtime 시험: `tests/live_book_kernel.rs`, `live_census.rs`, `live_core_snapshot.rs`, `live_context.rs`, `live_decision_session.rs`, `live_decision_session/resume.rs`, `live_input_snapshot.rs`, 새 `live_decision_session/sequence_lease.rs`, `positioned_decision_tape.rs`, 새 `positioned_decision_tape/ingest_lease.rs`.
- 기존 PLAN·ARCHITECTURE·승인 세부 계획의 I44 문단과 이 결과 파일.

남은 경계:

예약 끝은 안전하게 새 번호를 발급하는 기준이며 crash 직전의 정확한 소비 개수나 누락된 시장 recurrence를 뜻하지 않는다. 기존 unreserved/archived origin의 인증 이관은 후속이다. 실제 resident 실행 조립에는 원본 seed 영속 확보, checkpoint 이후 시장 재동기화, 미적용 physical WAL의 순서 있는 후속 적용, 같은 경제 상태/Tape prefix에 결합한 writer authority가 더 필요하다. cold recovery는 계속 시장 정합 대기인 읽기 전용 반환이고 CLI는 capture-only다. live context/R9의 전략 소비·Desk·상주 자원·C90-34·35 전체 인수 및 경제성 입증도 남는다.

정리: 소유 TempDir는 자동 정리됐고 scratch에는 기존 4개 폴더와 `existing_packages.json` 50,384bytes만 남았다. 수동 삭제·측정된 수동 회수량 0bytes, 자동 회수량은 미측정이다. 재사용할 공유 빌드 캐시는 유지했다. 2026-10-06T04:44:56.5414006+09:00 C: 여유 255,978,766,336bytes. 봇/collector 기동·재기동, 운영 replay·사용자 데이터 삭제, kill 해제, 의존 설치, commit/push는 실행하지 않았다.
