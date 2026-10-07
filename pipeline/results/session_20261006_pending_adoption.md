# I44 — durable 입력 소비와 WAL 대기 입력의 복구 경계

2026-10-06 작업. 기존 cold coordinator는 checkpoint pending이 어느 cut에서 소비됐는지 증명했지만, 원래 session 입력 owner는 checkpoint cursor 그대로 남았다. 그 증명의 scan cursor는 미적용 WAL까지 전진했으므로 실행에 반영된 cursor로 사용할 수 없었다. 또한 checkpoint 이후 새 순번은 각 cut 내부에서만 중복 검사했다. 이번 변경은 실제 복구 반환 경로에 durable pending 인계를 연결하고 cut 사이의 순번 재사용을 거부한다.

변경:

- checkpoint 원본 cursor, durable 적용 cursor, 전체 Tape scan cursor를 분리한다. 실제 native Kernel에 적용한 cut만 durable boundary·last_decision을 전진시킨다.
- 원래 `PreparedDecisionSession`을 소비하여 checkpoint 시점의 kernel/ledger binding을 폐기한다. `prepare_pending_adoption`은 원래 pending의 순서·순번·raw facts/body·close·각 byte 수와 총량을 확인한 뒤, durable 적용된 항목만 제거한다. WAL-only와 아직 보지 않은 입력은 원래 순서·receipt·body로 유지한다. 적용 cut 수는 복구된 Kernel의 전체 cut 수와 다시 대사한다.
- 입력 owner의 boundary와 last_decision은 durable cut까지만 전진한다. native commit과 같은 bar/mark identity retention을 적용하며 sample recurrence를 새로 만들지 않는다. 제거하지 않은 pending의 identity가 새 retention 밖으로 밀려날 경우 조용히 삭제하지 않고 거부한다. 적용 cut이 0개면 원래 retention과 경계의 pending도 그대로 유지한다.
- `RecorderRecovery::durable_pending_snapshot`은 이 상태를 검증 가능한 진단 snapshot으로 보여준다. 나머지 시장 recurrence는 checkpoint 상태이며 실행 session·writer·mutable kernel은 내보내지 않는다. 빈 suffix에서도 시장 정합 대기를 유지한다.
- 소비된 순번은 정렬된 inclusive interval로 합쳐 저장한다. 각 cut의 순번을 기존 구간과 대조하여 다른 cut의 순번 재사용도 거부한다. 도착 순서가 늦은 과거 미사용 번호는 허용한다. 전체 이력을 복제하지 않고 현재 cut에 닿는 구간의 변경만 준비한 뒤 성공 시 적용한다. pending proof와 구간 수는 caller의 기존 live entry budget 안으로 제한하며 초과 시 거부한다. 영속 저장을 늘리거나 원시 호가를 기록하지 않는다.

실행 증거:

- 공통 Cargo 옵션: `--manifest-path rust/Cargo.toml --locked --offline -j1 -p crypto-runtime --features live`. 공유 `rust/target`과 기존 소유 scratch의 TEMP/TMP, `CARGO_BUILD_JOBS=1`을 사용했다. 운영 저장소·외부 네트워크는 사용하지 않았다.
- `cargo test ... --lib live::recorder::inputs::reconcile::sequences::tests`: 4 cases 통과. cut 사이 중복, 과거 빈 번호 허용, 인접 구간 병합, capacity 거부 시 상태 유지, 0/MAX 산술 경계를 확인했다. build 9.56s. 초기 unused import 경고는 제거했다.
- `cargo test ... --test live_decision_session`: 최종 31 cases 통과, build 12.27s·실행 0.41s. 이 시간은 개발 호스트 관측이며 runtime 성능 인수가 아니다.
- 실제 SQLite·Arrow Tape·공동 checkpoint에서 원래 owner들을 폐기한 뒤 복구했다. checkpoint pending 3개 중 durable B2가 사용한 2개만 제거하고 WAL B3용 1개는 원래 JSON body/sequence/receipt로 보존한다. cursor는 B3 다음으로 넘어가지 않고 durable B2 다음 boundary에서 멈춘다.
- 빈 suffix 및 WAL-only 두 cut은 원래 checkpoint 입력 snapshot과 byte 단위로 일치한다. `retained_minutes=1`에서 마지막 commit 후 관측한 `close == retained_from`의 늦은 ETH 봉도 빈/WAL-only suffix 모두 보존한다. 인계된 snapshot의 checked JSON 복원도 통과한다.
- 실제 P1 funding/accounting commit과 미확정 P3 queue를 가진 native cut에서도 pending은 한 번만 소비하고 경제 queue는 그대로 남는다. 기존 전체 Kernel hash/summary/state·Tape prefix/position·원장 불변 검사와 backfill 증가 차단/보호 감축 시험을 유지했다.
- 정상 codec으로 재인코딩한 post-checkpoint capability의 순번을 다음 cut에서 재사용하면 복구가 거부된다. 실제 원장과 Tape는 변하지 않는다. 최초 추가한 MAX 순번 fixture는 기존 canonical encoder의 `IntegerOutOfRange`에 먼저 거부되어 복구 검사까지 도달하지 못했다(해당 실행 29 pass/1 fail). fixture를 인코딩 가능한 cut 간 중복 순번으로 좁혔으며 기존 codec 제한은 변경하지 않았다. 이후 30/31-case 실행이 통과했다.
- 최종 `cargo clippy ... --lib --test live_decision_session -- -D warnings`: exit 0, 4.98s. 생산 5경로 safety 검사 PASS, 소유 Rust 9경로 rustfmt 검사와 scoped diff 검사 통과. Windows linker의 lib/exp 생성 안내 외 최종 경고는 없다.

변경 범위:

- 생산: `rust/crypto-runtime/src/live/recorder/checkpoint/recovery.rs`, `session/snapshot.rs`, `inputs/reconcile.rs`, 새 `inputs/reconcile/adoption.rs`, 새 `inputs/reconcile/sequences.rs`.
- 시험: `rust/crypto-runtime/tests/live_decision_session/checkpoint/recovery.rs`, 새 `recovery/adoption.rs`, `recovery/adversarial.rs`, `partial.rs`.
- 기존 `PLAN.md`, `ARCHITECTURE.md`, `plan/scenario_first_v3.md`의 I44 진행 문단과 이 작업 결과.

남은 경계:

Tape에 기록하지 않는 raw L2·bookTicker·일부 context 입력과 실패한 append도 dequeue 순번을 소비한다. 따라서 관측된 최대 순번+1은 정확한 crash cursor의 증명이 아니다. 이번 interval 검사는 이미 기록된 cut 사이의 중복을 막으며, 재개 시 새 순번의 영속 예약을 대체하지 않는다. 단일 TapeWriter에서 사용 전 범위를 durable 예약하고 재개 시 미사용 번호를 재사용하지 않는 경계, 원래 physical WAL의 후속 적용, checkpoint 이후 시장 recurrence·writer authority 조립은 후속이다. 원본 seed 영속 확보·live context/R9의 소비 연결·Desk·상주 자원 및 C90-34·35 전체 인수도 남는다. `RecorderRecovery`는 계속 읽기 전용 정합 대기이고 CLI는 capture-only다. 수익성이나 실제 가동을 입증한 변경은 아니다.

정리: 이번 TempDir는 자동 정리됐고 scratch에는 기존 4개 폴더와 50,384bytes의 `existing_packages.json`만 남았다. 수동 삭제·측정된 수동 회수량은 0bytes, 자동 회수량은 미측정이다. 바로 다시 사용할 공유 빌드 캐시는 보존했다. 2026-10-06T04:25:49.1655681+09:00 C: 여유는 256,507,269,120bytes였다. 봇/collector 기동·재기동, 운영 replay·데이터 삭제, kill 해제, 의존 설치, commit/push는 실행하지 않았다.
