# 2026-10-06 — RecorderCore 전체 상태 복원과 기존 수신 루프 주입

목표: CORE5 paper-shadow 판단을 같은 상태에서 이어가기 위해 앞선 input/session snapshot에 native 호가장·나머지 집계/context·전송 cursor를 결합한다. 수집기나 별도 executor를 신설하지 않고 기존 공개 수신 루프를 사용한다. 전체 자동매매/프로세스 재개 완료나 수익성 입증을 뜻하지 않는다.

구현 결과:

- `OrderBookSnapshot`은 정책·epoch·revision/정렬된 양쪽 호가·coverage 경계·원래 시각·마지막 diff·물리 순서 그대로의 pending diff·무효화 generation을 복원한다. native geometry/PIT/continuity와 중첩 용량을 검사한다. 유효한 diff 수신 순서를 ID 정렬로 바꾸지 않는다.
- `LiveBooksSnapshot`은 CORE5 슬롯·연결 floor·outstanding request ID/generation·재요청 시각·census source 상태·미발행 invalidation·마지막 발행 revision·baseline 필요 여부를 함께 검증한다. 미래 재요청 cooldown은 보존한다. 복원 자체는 socket 재연결이 아니다.
- bar dedupe·mark 선택기·trade minute·OI/premium의 마지막 sample·positioning 반쪽·funding/OI history cursor·Hyperliquid context 집계의 원래 native 상태를 보존한다. 늦은 trade가 global ID만 전진시키는 경우, 아직 timer가 처리하지 않은 overdue pending, reset 이후 partial 상태도 기존 owner 계약대로 복원한다.
- `RecorderCoreSnapshot`은 위 owner와 census/ingest cursor·정책·route epoch·카운터·마지막 실제 decision Tape 위치를 하나의 cutoff에 묶는다. 중첩 entry/string 예산을 합산하고 중복/비정렬 map, 정책/cut/위치 불일치를 거부한다. 실제 observed ingest 최대값은 외부의 인증된 입력/WAL 계보가 공급해야 하며 임의 DTO 값으로 대체할 수 없다. 역직렬화 전 byte bound와 artifact 인증은 아직 외부 책임이다.
- core와 session을 모두 JSON 복원한 뒤 같은 기존 Kernel을 사용한 후속 입력·타이머·decision Tape/physical position/cut count/chain/summary가 무중단 twin과 일치했다. Kernel까지 새 프로세스에서 복원한 통합 시험으로 주장하지 않는다.
- `execute_decision_recorder_from_core`는 복원한 core를 기존 단일 수신 루프에 넘긴다. 정책 및 session/kernel/Tape/cursor binding을 clients/tasks보다 먼저 검사한다. preset stop은 clients 생성·평가·owner 변경·sink 호출 없이 종료한다.
- 실제 재연결 준비는 모든 route의 다음 epoch 가능 여부와 시간/순번 소진을 먼저 검사한다. 첫 evaluate 전에 이전 호가·미완료 snapshot 요청을 무효화하고 depth 진단 cursor를 비운다. WS lane은 저장된 seed에서 한 번만 증가한다. REST aggTrade seed는 실제 dequeue 처리한 마지막 ID이며 기존 poller가 다음 ID를 계산한다. 이전 transport가 조회했지만 처리되지 않은 페이지로 cursor를 건너뛰지 않는다.
- rollup sink·observer·evaluate 실패를 core에 latch하여 부분 변경 상태를 정상 snapshot으로 인증하거나 추가 처리하지 못하게 했다. capture-only Tape write-ahead 오류를 카운트하고 계속 수집하는 기존 계약은 유지한다. ingest 순번이 MAX에 도달하면 다음 frame을 할당하기 전에 거부하여 같은 순번의 중복 출력을 방지한다.

변경 파일:

- `rust/crypto-data/src/orderbook.rs`, `orderbook/state.rs`, 새 `orderbook/snapshot.rs`: native book snapshot 및 기존 validator 재사용.
- `rust/crypto-runtime/src/live/books.rs`, 새 `books/snapshot.rs`: CORE5 adapter snapshot·연결 floor/상태 시각 조회.
- `live/rollup.rs`, 새 `rollup/state_snapshot.rs`; `live/recorder/samples.rs`, 새 `samples/snapshot.rs`; `live/recorder/context.rs`, 새 `context/snapshot.rs`: 집계 owner snapshot.
- `live/recorder/core.rs`, 새 `core/snapshot.rs`, `core/snapshot/counters.rs`, `core/transport_resume.rs`: 전체 core binding·검증·실패 latch·restart 준비.
- `live/recorder/run.rs`, `live/ingest.rs`, `live/recorder/session.rs`, `inputs.rs`: 같은 루프의 restored core/epoch/cursor 주입 및 session binding.
- `live/census.rs`, `census/snapshot.rs`, `endpoint.rs`, `hyperliquid.rs`, `normalize/mod.rs`, `recorder/mod.rs`: 원래 상태 조회/변환 접근 범위와 필요한 타입의 serde 지원.
- `rust/crypto-data/tests/orderbook_snapshot.rs`; runtime의 `tests/live_books/snapshot.rs`, `live_rollup_snapshot.rs`, `live_context_snapshot.rs`, `live_core_snapshot.rs`, `live_book_kernel/resume.rs`, `live_decision_session/{snapshot,resume}.rs` 및 해당 parent hook: 격리 검증.
- `PLAN.md`, `ARCHITECTURE.md`, `plan/scenario_first_v3.md`: 현재 경계와 남은 조립 작업 갱신.

실행 검증(공유 `rust/target`, Cargo 단일 작업, `--locked --offline -j1`):

- `cargo test --manifest-path rust/Cargo.toml --locked --offline -j1 -p crypto-data --test orderbook_snapshot`: exit 0, 3 cases. 원래 revision/pending 순서의 JSON continuation 및 잘못된 geometry/PIT/budget 거부.
- `cargo test ... -p crypto-runtime --features live --test live_books --test live_context_snapshot --test live_decision_session --test live_rollup_snapshot -- --test-threads=1`: exit 0, 각각 14/6/13/3 cases. 후속 session 시험에 preset-stop 사례가 추가됐다.
- 최종 기본 회귀 `cargo test ... -p crypto-runtime --features live --test live_core_snapshot --test live_census --test live_context --test live_decision_session --test live_books -- --test-threads=1`: exit 0. core 4, census 24, context 8, session 14, books 14 cases. 실제 공개 decoder를 통과한 mark/trade/OI/premium·ratio/funding/HL 혼합 입력의 후속 rollup/Tape/census/counter/snapshot bytes 일치, sink 실패 latch, DTO 훼손 거부, core+session continuation, preset-stop binding을 확인했다.
- 추가 경계 및 최종 재연결 `cargo test ... -p crypto-runtime --features live --test live_book_kernel --test live_core_snapshot -- --test-threads=1`: exit 0, book-kernel 4·core 5 cases. 새 epoch 전 old book 미발행, 이전 epoch/delayed request reply 무시, 새 request ID 증가와 invalidation 후 새 baseline, 두 route 각각의 MAX 및 역행 restart 무변경, ingest MAX-1 처리 후 다음 frame 무출력 거부를 확인했다. 빌드 7.61s, 시험 각각 0.12s/0.01s(개발 호스트 관측이며 성능 인수 아님).
- `cargo clippy --manifest-path rust/Cargo.toml --locked --offline -j1 -p crypto-data -p crypto-runtime --features crypto-runtime/live --lib --test orderbook_snapshot --test live_books --test live_book_kernel --test live_rollup_snapshot --test live_context_snapshot --test live_core_snapshot --test live_decision_session -- -D warnings`: exit 0, 13.44s. 마지막 fixture 수정/format 이후 같은 명령도 exit 0, 1.91s.
- `.venv-win/Scripts/python.exe scripts/diagnostics/safety_invariant_check.py --paths <생산 코드 25경로>`: exit 0, 오류 0·경고 1. 경고는 기존 `endpoint.rs:29`의 `https://fapi.binance.com` 공개 REST base 문자열에 대한 보수적 진단이다. 그 상수는 이번에 변경하지 않았으며 endpoint 관련 이번 변경은 타입의 serde 지원이다. public-only endpoint 테스트도 통과했다.
- 소유 Rust 36경로 rustfmt check 및 scoped git diff check 통과. 기존 전체 native Kernel checkpoint/codec를 바꾸지 않아 앞선 1,120일 rich 파일 시험을 반복하지 않았다.

검증 중 수정: integration test의 private error constructor 접근과 child module 경로 누락, core policy getter 가시성의 compile 오류를 수정했다. nested if 한 곳은 clippy에 따라 동일 조건의 let-chain으로 정리했다. book resume fixture는 처음에 첫 publication을 버렸고, 이어 실제 decision 단계가 census state를 books에 전달하는 단계를 빠뜨린 것이 확인됐다. native handler를 추적하여 실제 census state를 cloned book에 전달하도록 고쳤다(Ready 강제 없음). 매매 정책·회복 대기·안전/인수 기준을 완화하지 않았다. Windows linker의 lib/exp 생성 안내 경고는 테스트 성공과 별도로 남았다.

확인 범위와 남은 작업: owner DTO·checked restoration·기존 루프 주입 API까지다. kernel/session/core의 공동 파일 인증과 원래 seed artifact 영속 확보, checkpoint 이후 미반영 decision WAL 대사, writer lease/authority가 먼저 연결돼야 한다. 그 뒤 live context/R9 및 실제 Desk·상주 자원 인수가 남는다. core restart만으로 durable 미반영 Tape가 이미 대사됐다고 판단하지 않는다. `record --run`은 여전히 capture-only이며 이번에 bot/collector 기동·재기동, 운영 store replay/변경, 외부 주문/계좌 접근, kill 해제, 의존 설치, commit/push는 실행하지 않았다. 테스트의 로컬 Tokio 및 임시 Tape/SQLite 실행은 운영 기동과 별개다.

정리: 시험 TempDir는 수명 종료 시 자동 정리됐으며 scratch에는 작업 전부터 있던 4개 폴더와 `existing_packages.json`만 남았다. 다른 작업 자료와 기존 변경은 보존했다. 수동 삭제/측정된 회수 용량은 0bytes이며 자동 임시물 회수량은 측정하지 않았다. 재사용할 단일 `rust/target` 캐시는 유지했다. 2026-10-06T02:14:16.8458235+09:00 C: 실제 여유는 260,190,076,928bytes였다. 고정 캐시 상한을 맞추기 위한 삭제·재생성은 하지 않았다.

Rollback: 이번 snapshot 모듈·hook·core guard 및 기존 루프의 core/epoch/cursor 주입 변경만 선별 되돌린다. 같은 파일의 이전 세션 WS/depth/decision 변경과 다른 작업자의 미커밋 변경은 보존한다. 작업 트리 반영과 배포/가동은 별개다.
