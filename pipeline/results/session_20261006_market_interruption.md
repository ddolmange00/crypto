# I44 — 재시작 시 열린 시장 집계의 처리

2026-10-06 작업. 실제 수신 루프는 재시작 준비 직후 첫 timer 평가를 수행한다. 기존 상태의 열린 mark·trade·OI·premium·HL 집계가 관측 중단을 반영하지 않은 채 이 timer에서 완성된 행으로 나갈 수 있었다. 원래 확정 행과 입력 identity는 유지하면서 각 집계의 native 계약에 따라 처리하도록 연결했다.

변경:

- `MarkMinuteBuilder`는 열린 OHLC만 버리고 실제 finalized cursor와 카운터를 보존한다. 정확한 restart 시각 이하의 source sample을 거부하며, 이후 첫 관측 minute은 기존 partial 규칙으로 버린다. 미관측 가격이나 봉을 합성하지 않는다.
- OI·premium·HL의 `LastSampleBuilder`는 열린 sample을 버리고 실제 발행 cursor를 유지한다. restart 시각 이하의 sample은 재개방할 수 없다. 이 집계는 마지막 값의 관측이므로 같은 분이라도 restart 이후 실제 새 sample은 허용한다.
- `TradeMinuteBuilder`는 열린 집계와 실제 처리한 ID를 보존한다. restart cutoff까지 새 연속 ID를 처리하기 전에는 timer 마감을 보류한다. 연속 trade가 다음 분으로 넘어가며 닫는 과거 행은 그대로 산출한다. gap reset은 gate를 보존하며 첫 임의 ID만으로 gate를 해제하지 않는다.
- restart 이전에 수신 이력이 없던 심볼도 빠져나가지 않도록 CORE5의 제한된 owner map을 먼저 준비한다. 빈 owner에 가격·체결·발행 cursor를 넣지 않으며 기존 `read_trade_cursors`는 실제 ID가 있는 심볼만 반환한다.
- `LiveMarks`도 같은 처리를 적용한다. 작은 sample map만 준비하며 closed mark facts와 pending body/envelope·receipt·sequence·bytes는 보존한다. finalized cursor는 builder의 실제 cursor에서 읽고 버린 minute으로 앞당기지 않는다. native recurrence DTO 및 LiveMarks는 v2로 명시했고 fence와 nested budget·cutoff·retained identity를 검증한다.
- session input 준비, core 시각/epoch/cursor 및 모든 작은 집계 map의 준비가 성공한 뒤 적용한다. Context는 HL map만 교체하고 positioning half/first_seen 및 closed cursor는 유지한다. 실패 가능한 준비 뒤에는 fallible 효과를 두지 않았다. 기존 first evaluation 이전의 book/request generation 무효화와 backfill LATE fence도 유지한다.
- 확정된 MarkRowSelector pending, BarDeduper, closed context, 기존 source census/정책을 임의 초기화하지 않았다. raw L2 저장·전체 core 복제·tick별 snapshot·새 loop는 추가하지 않았다.

실행 증거:

- `cargo check --manifest-path rust/Cargo.toml --locked --offline -j1 -p crypto-runtime --features live --lib`: exit 0, 6.06s.
- 같은 Cargo 옵션의 `cargo test`에 `--test live_mark_snapshot --test live_rollup_snapshot --test live_context_snapshot --test live_input_snapshot -- --test-threads=1`: exit 0. native mark/rollup/context/input snapshot 13 cases 통과, 빌드 38.68s.
- `--test live_decision_session -- --test-threads=1`: exit 0, 28 cases, 빌드 6.35s·실행 1.75s. 실제 decoded WS의 closed pending Mark를 보존하고 열린 minute을 버린 뒤 즉시 core/session JSON 복원을 확인했다. native grace를 넘긴 첫 timer에서 버린 minute이 생성되지 않는다. 새 첫 partial minute을 제외한 다음 full minute의 실제 OHLC와 원래 보존 Mark만 DecisionTape에 들어갔다. finalized/cutoff/retained ownership 변조는 거부했다.
- 같은 session target에서 기존 native BTC working increase 차단·보호 감축/종료, SQLite 원장 검증, joint checkpoint·cold suffix·부분 commit queue·미적용 WAL·필수 LATE 제거 거부 및 실패 원자성 시험도 통과했다. 정상 전략 선정이나 경제성의 증거로 확대하지 않는다.
- `--test live_core_snapshot -- --test-threads=1`: exit 0, 9 cases, 빌드 3.50s·실행 0.02s. mixed owner의 확정 selector와 positioning half/cursor 보존, HL/open sample 중단, 동일 JSON 복원 후 native 출력 일치, 실제 새 OI/premium의 같은 분 재개방을 확인했다. 재시작 때 없던 ETH의 과거 ID 100..102를 받은 상태에서는 timer가 집계를 내보내지 않고, ID 103을 연속 수신한 뒤 원래 ID·거래량으로 닫았다.
- 위 6개 target와 `--lib`를 대상으로 `cargo clippy ... -- -D warnings`: exit 0, 6.65s. 생산 12경로 `safety_invariant_check.py`: PASS. 소유 Rust 16경로의 rustfmt/scoped diff 검사를 수행했다. 공유 개발 호스트의 debug 시간이며 상주 성능 인수가 아니다.
- 정적 검토에서 발견한 신규 심볼의 lazy owner fence 누락과 gap 이후 첫 arbitrary ID의 gate 해제를 수정하고 실제 새 ETH 경로를 검증했다. 실행된 표적 시험의 실패는 없었다. Windows linker의 lib/exp 생성 안내는 남았다.

변경 파일:

- `rust/crypto-runtime/src/live/rollup.rs`, `rollup/mark_snapshot.rs`, `rollup/state_snapshot.rs`
- `rust/crypto-runtime/src/live/recorder/samples.rs`, `samples/snapshot.rs`, `context.rs`
- `rust/crypto-runtime/src/live/recorder/core/transport_resume.rs`, `core/snapshot.rs`
- `rust/crypto-runtime/src/live/recorder/inputs.rs`, `inputs/marks.rs`, `inputs/marks/snapshot.rs`, `session.rs`
- `rust/crypto-runtime/tests/live_core_snapshot.rs`, 새 `live_core_snapshot/restart.rs`, `live_decision_session/restart.rs`, 새 `restart/marks.rs`
- 기존 `PLAN.md`, `ARCHITECTURE.md`, `plan/scenario_first_v3.md`의 I44 진행 문단

남은 경계:

이 gate는 원래 restart cutoff까지의 연속 체결 처리를 확인한다. 오래 걸린 backlog가 현재 receipt 시각까지 완전히 따라잡았다는 증거는 아니다. 현재 시각의 poll 완료/수신 high-water, 공식 mark와 R1 과거 봉의 fetch/admission, checkpoint 이후 누락된 recurrence 및 미적용 WAL의 후속 처리를 함께 대사해야 한다. `RecorderRecovery`는 계속 시장 정합 대기의 읽기 전용 결과다. 원본 seed 영속 확보, writer lease/authority, live context/R9·Desk·상주 시간/RSS/WAL 및 C90-34·35 전체 인수도 남는다. `record --run`은 capture-only다.

봇·collector·운영 replay 기동, kill 해제, 운영 데이터 변경, 의존 설치, commit/push는 수행하지 않았다. 소유 TempDir는 자동 정리됐고 scratch에는 기존 4개 폴더와 `existing_packages.json`만 남았다. 수동 삭제 및 측정된 회수량은 0bytes, 자동 회수량은 미측정이다. 곧 재사용할 공유 `rust/target`은 유지했다. 2026-10-06T03:42:58.1402407+09:00 C: 여유는 257,495,969,792bytes였다.

Rollback은 이번 owner interruption/catch-up gate·DTO v2·startup 준비 및 관련 시험만 선별한다. 이전 LATE fence·native checkpoint와 다른 세션의 변경을 보존한다.
