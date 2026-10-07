# I44 — live 입력·세션 상태 복원

2026-10-06. 이전 상태: resident genesis/원래 seed 및 kernel full-state 복원은 구현됐으나 live pending 입력·열린 mark 집계·dequeue 순번·census·세션 cursor는 새로 생성됐다. 이번 변경은 이 중 입력·세션과 census/sequencer의 checked owner 복원이다. I44와 전체 상주 재개는 진행 중이다.

미처리 native M1·merged mark, 원래 receipt/ingest sequence, bar identity/retention, 열린 OHLC와 첫 partial 폐기·timer 상태를 보존한다. 정책·seed·cutoff·봉/mark/envelope 관계·중복·중첩 예산을 검사하고 bytes는 실제 envelope/body에서 다시 계산한다. 실패한 owner는 snapshot을 만들 수 없다. 외부 codec은 역직렬화 전에 별도 byte bound와 artifact 인증을 적용해야 한다.

DecisionSession은 마지막 실제 Tape position, kernel ledger binding, 전체 session cut 수, core의 다음 dequeue 순번을 함께 확인한다. Tape의 physical row seq와 입력 ingest seq는 별개다. 복원은 기존 kernel/core를 바꾸거나 writer를 연결하지 않는다. 다음 입력부터 기존 barrier→단일 decision Tape→Kernel 경로를 그대로 사용한다. cutoff는 마지막 decision 시각과 구분하며 그 이후 관찰한 모든 pending receipt도 포함해야 한다.

Census snapshot은 원래 state/origin·회복 대기 시작·watch/frame 시각·deliveries와 정확한 정책을 보존한다. 복원 자체가 READY를 만들거나 경과시간을 재평가하지 않는다. Sequencer는 실제 관찰 최대값보다 next가 커야 하고 포화된 MAX는 복원을 거부한다. 기존 public assign의 MAX 포화 동작은 이번 변경 범위에서 유지됐다. 전체 core 복원 시 관찰 최대값은 임의 DTO 자체가 아니라 인증된 전체 입력/WAL 계보에서 공급해야 한다.

변경 파일:

- `rust/crypto-runtime/src/live/recorder/inputs.rs`, `inputs/snapshot.rs`, `inputs/marks.rs`, `inputs/marks/snapshot.rs`: pending/mark owner와 checked DTO.
- `rust/crypto-runtime/src/live/recorder/session.rs`, `session/snapshot.rs`, `core.rs`: session binding·cut/sequence 확인, 기존 core의 순번 조회.
- `rust/crypto-runtime/src/live/rollup.rs`, `rollup/mark_snapshot.rs`: 열린 sample 집계 복원.
- `rust/crypto-runtime/src/live/census.rs`, `census/snapshot.rs`, `normalize/mod.rs`, `normalize/snapshot.rs`: census·sequencer 복원.
- `rust/crypto-runtime/tests/live_mark_snapshot.rs`, `live_input_snapshot.rs`, `live_ingest_snapshot.rs`, `live_decision_session.rs`, `live_decision_session/snapshot.rs`: 격리 검증.
- `PLAN.md`, `ARCHITECTURE.md`, `plan/scenario_first_v3.md`: 현 구현 경계와 다음 작업 기록.

실행 검증:

- `cargo test --manifest-path rust/Cargo.toml --locked --offline -j1 -p crypto-runtime --features live --test live_decision_session --test live_input_snapshot --test live_ingest_snapshot --test live_mark_snapshot -- --test-threads=1`: exit 0. session 13, 각 snapshot target 2씩 통과. 마지막 실행 빌드 포함 27.90s, session 실행 0.36s, 입력 0.01s. 성능 인수 수치로 사용하지 않는다.
- `cargo test ... --features live --lib live::recorder::inputs::marks::snapshot::tests -- --test-threads=1`: exit 0, 두 내부 mark owner 사례 통과.
- 실제 공개 decoder/dequeue로 pending bar·열린 mark를 만든 뒤 JSON 복원→동일 다음 sample/timer→동일 decision Tape를 확인했다. 세션을 해제/복원한 twin은 무중단 twin과 후속 TapeRecord·physical position·cut count·chain·summary가 일치했다. 이 시험에서는 kernel/core를 유지했으며 프로세스 전체 재개 시험으로 해석하지 않는다.
- 이전 cut 이전 receipt를 가진 frame이 이후 dequeue된 경우와 `retained_minutes=1`의 close==보존 경계 late bar를 복원 후 정확히 한 번 소비했다. 재전송은 무시됐다. policy/seed/cutoff/receipt/digest/cursor·kernel ledger head/next sequence 변경, 중복·미래·예산 오류와 실패 owner capture 거부를 확인했다.
- `cargo clippy ... --features live --lib --test live_decision_session --test live_input_snapshot --test live_ingest_snapshot --test live_mark_snapshot -- -D warnings`: 최종 exit 0, 10.53s.
- `.venv-win/Scripts/python.exe scripts/diagnostics/safety_invariant_check.py --paths <생산 코드 13경로>`: PASS. 소유 Rust 18경로 rustfmt check·scoped git diff check 통과.

초기 fixture에서 Serialize가 없는 MarkRow/TapeRecord를 JSON 비교하려던 compile 오류를 실제 PartialEq 비교로 수정했다. timer 시험의 grace 이전 호출은 원래 policy의 grace가 지난 시각으로 수정했다. Clippy가 지적한 nested if 두 곳은 동일 조건의 let-chain으로 정리했다. native 매매·정책·안전 기준을 완화하지 않았다.

남은 작업: RecorderCore 전체의 호가장/route epoch·snapshot request·trade/context 및 나머지 rollup owner를 같은 cutoff로 복원하고, kernel/session/core artifact를 함께 인증해야 한다. 그 다음 write-ahead suffix 대사·writer lease/authority·실제 수신 루프의 restored core 주입, 원래 seed artifact 영속 확보·live context/R9·Desk·상주 자원 인수를 연결한다. `record --run`은 capture-only다. 이번 작업에서 기동/재기동·외부 접속·운영 store 변경·주문·킬 해제·의존 설치·commit/push는 실행하지 않았다.

정리: 시험 TempDir는 수명 종료 시 자동 정리됐고, scratch에는 작업 전부터 있던 4개 폴더와 `existing_packages.json`만 남았다. 기존 자료는 보존했다. 수동 삭제/측정된 회수 용량은 0bytes이며 자동 임시물 회수량은 측정하지 않았다. 기존 단일 `rust/target` 캐시는 재사용한다. 2026-10-06T01:48:46+09:00 C: 실제 여유는 260,392,591,360bytes였다. 고정 캐시 상한에 맞추기 위한 재생성·작업 지연은 하지 않았다.

Rollback: 위 owner snapshot 모듈·module hook·core 순번 조회·격리 시험만 작업 트리에서 되돌린다. 같은 경로의 다른 세션 변경과 운영 데이터는 보존한다. 배포·가동·커밋은 별개다.
