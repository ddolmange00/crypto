# I44 — 재시작 백필의 소급 체결 방지

2026-10-06 작업. 시장 재동기화 경계를 조사하다 실제 거래 판단에 영향을 주는 LATE 표시 공백을 확인하고 수정했다. 이전 `Pending::body_at`은 `bar.close < boundary`만으로 late를 산출했다. 중단 구간을 순차 M1 boundary로 따라잡으면 과거 봉도 close==boundary가 되어 정상 시점의 봉으로 처리될 수 있었다. 기존 Kernel은 Bar.late로 working increase fill과 신규 trigger/pyramid를 막으므로 입력 단계에서 이 표시를 빠뜨리면 소급 체결 방지가 작동하지 않는다.

변경:

- `DecisionInputs`에 명시적 `recovery_late_through`를 추가했다. 실제 startup 시각의 M1 floor까지 이미 마감된 봉은 LATE이며 이후 새로 마감되는 봉은 평상시 입력으로 돌아온다. 원래 late, boundary에 따른 late, recovery fence를 OR로 적용한다. 미래/역행 시각은 거부하며 숫자 임계값이나 임의 grace를 추가하지 않았다.
- 원래 pending body/envelope 및 retained bar digest는 보존한다. native 결정 payload를 만들 때만 late를 산출하므로 동일 REST 재다운로드는 기존 identity로 중복 억제되고 correction 거부도 유지된다.
- `DecisionInputsSnapshot.v2`가 fence를 봉인·복원한다. seed 이전, cutoff 이후, M1 grid 밖의 fence를 거부한다. 오래된 fence는 retention을 이유로 삭제하거나 거부하지 않는다. 과거 v1 input owner를 자동 승격하지 않으며 schema 불일치로 거부한다.
- `DecisionSession::prepare_transport_restart`는 session/core binding과 input 시각을 먼저 확인하고, native core의 epoch/시각/cursor 검증이 성공한 뒤 fence를 기록한다. 실패 시 두 owner를 부분 변경하지 않는다. 기존 `RecorderConsumer` startup hook을 통해 실제 수신 루프가 이 함수를 호출한다. preset stop은 이 처리 전에 반환한다. 신규 loop·daemon·명령 경로를 만들지 않았다.
- Cold pending 대사도 checkpoint fence를 따른다. 원래 checkpoint 이후 restart가 기록한 추가 late=false→true는 보수적 결정 metadata로 허용하지만 checkpoint 또는 boundary가 요구한 LATE 제거는 거부한다. 가격·거래량·종목·원래 sequence·receipt/provenance와 변환 후 전체 envelope/body 대사는 유지한다. 추가 LATE 자체는 실제 restart 시각이나 전체 market state의 독립 증거가 아니며, cold 결과의 읽기 전용 정합 대기는 계속 유지한다.

실행 증거:

- `cargo test --manifest-path rust/Cargo.toml --locked --offline -j1 -p crypto-runtime --features live --test live_decision_session --test live_input_snapshot -- --test-threads=1`: exit 0, session 27·input snapshot 2 cases 통과. 빌드 31.36s, 실행 1.74s/0.00s는 공유 개발 호스트 관측이다.
- CORE5 실제 decoded REST 입력으로 source census를 READY로 만든 뒤, 보호된 BTC long과 승인된 것으로 복원한 resting CONVICTION 주문을 둔 격리 fixture를 실행했다. 비교군에서는 과거 봉으로 native risk-increasing fill이 발생해 재고가 늘었다. restart fence 경로에서는 같은 과거 봉의 추가 체결이 없고 원래 재고가 유지됐다. 이어지는 과거 봉의 보호 가격 침범은 native reduce fill 및 CampaignClosed를 만들어 재고가 0이 됐다. 실제 SQLite FillObserved 행의 reduce 값과 원장 검증으로 확인했다. 캠페인/대기 주문을 주입한 실행 계약 시험이며 정상 전략 선정·신규 승인·실거래·수익성 증거로 확대하지 않는다.
- 시점 3분+5초에 restart한 뒤 순차 boundary 2·3의 봉이 close==boundary여도 LATE이며, boundary 4의 새 봉은 fresh임을 실제 DecisionTape decode로 확인했다. 원래 receipt/sequence와 raw pending bytes/dedup은 유지된다. JSON session 복원 뒤에도 같은 fence가 적용되며 잘못된 fence를 거부한다.
- native clock high-water와 epoch MAX에서 restart 실패 시 core/session bytes 및 Tape가 그대로다. 기존 preset-stop의 owner/sink 무변경도 통과했다.
- 실제 joint checkpoint가 restart 이전인 경우 native LATE suffix를 만든 원래 owner를 폐기하고 cold 복원했다. 전체 Kernel sections·chain·summary·최종 position이 같고 원래 pending 2개가 소비됐다. checkpoint가 restart 이후인 경우에는 같은 prefix 뒤 정상 codec으로 재인코딩한 WAL에서 필수 LATE를 지우면 pending auditor가 거부한다. 정상 WAL은 적용 없이 검증하고 원장/Tape를 변경하지 않는다.
- 기존 pending 누락·body/receipt 변경·중복 WAL 거부, 부분 funding/accounting commit과 대기열 보존, marker publication 실패 경계도 같은 session target에서 통과했다.
- `cargo clippy --manifest-path rust/Cargo.toml --locked --offline -j1 -p crypto-runtime --features live --lib --test live_decision_session --test live_input_snapshot -- -D warnings`: exit 0, 5.64s.
- `.venv-win/Scripts/python.exe scripts/diagnostics/safety_invariant_check.py --paths <생산 5경로>`: PASS. 소유 Rust 10경로 rustfmt 및 scoped diff 검사 통과. Windows linker lib/exp 안내와 Git LF→CRLF 안내 외 compile/test/clippy 실패는 없었다.
- 정적 검토는 startup 원자성·fence grid·snapshot·보수적 extra-LATE 허용과 기존 native trigger/pyramid/working fill/protection 소비 경로를 확인했다. 정적 검토를 실행 증거로 대체하지 않았다.

변경 파일:

- `rust/crypto-runtime/src/live/recorder/inputs.rs`, `inputs/snapshot.rs`, `inputs/reconcile.rs`
- `rust/crypto-runtime/src/live/recorder/session.rs`, `run.rs`
- `rust/crypto-runtime/tests/live_decision_session.rs`, 새 `live_decision_session/restart.rs`, 새 `restart/effects.rs`
- `rust/crypto-runtime/tests/live_decision_session/checkpoint.rs`, 새 `checkpoint/restart.rs`
- `PLAN.md`, `ARCHITECTURE.md`, `plan/scenario_first_v3.md`의 기존 I44 문단

남은 경계:

이번 변경은 중단 중 닫힌 봉의 소급 위험 증가를 막는 실제 startup 입력 경계다. 원래 checkpoint 이후의 모든 mark/trade/OI/premium/context recurrence, 완전한 수신 high-water, 미적용 WAL 후속 처리까지 복원한 것은 아니다. `RecorderRecovery`는 계속 조회 전용 시장 정합 대기다. 특히 첫 timer가 복구되지 않은 열린 집계를 완성된 행으로 게시하지 않도록 owner별 native gap/partial 처리와 원래 closed identity/cursor 보존을 연결해야 한다. 공식 mark 백필과 오래된 R1 봉의 순차 fetch/admission도 그 경계에서 확인해야 한다. raw L2 저장·tick별 전체 snapshot·무조건 core 초기화로 대체하지 않는다.

원본 seed 영속 확보, writer lease/authority, live context/R9·Desk·상주 시간/RSS/WAL 및 C90-34·35 전체 인수는 남는다. `record --run`은 capture-only다. bot/collector 기동·재기동, 운영 store replay/변경, kill 해제, 외부 주문·계좌 호출, 의존 설치, commit/push는 실행하지 않았다.

정리: 소유 TempDir는 자동 정리됐고 scratch에는 기존 4개 폴더와 `existing_packages.json`만 남았다. 수동 삭제 및 측정된 회수량은 0bytes, 자동 회수량은 미측정이다. 공유 `rust/target`은 후속 빌드에 재사용하므로 유지했다. 2026-10-06T03:24:22.1616819+09:00 C: 여유는 257,708,761,088bytes였다.

Rollback은 이번 input v2/fence·startup hook·관련 cold 대사 및 시험 변경만 선별한다. 이전 native checkpoint/수신/전략 코드와 다른 세션의 변경을 보존한다.
