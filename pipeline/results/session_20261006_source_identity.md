# I44 — 복구 시 확정 입력 identity 정합

2026-10-06 작업. checkpoint 이후 경제 cut이 적용돼도 입력 owner의 봉·마크 identity는 checkpoint에 머물던 경계를 연결했다. 재수신 시 동일 봉이 새 입력으로 쌓이거나 과거 마크 수신 시각이 새롭게 바뀌지 않게 한다. 실제 시장 수신·저장소 게시·실행 session 복구 전체의 완료는 아니다.

변경:

- 인증된 applied cut의 Bar/Mark만 입력 identity에 반영한다. cold recovery에서 실제 적용한 durable suffix와 명시적 WAL 적용 성공 뒤에 연결했다. WAL-only 검증 단계에서는 해당 identity를 미리 채우지 않는다.
- Bar는 venue·symbol·native M1·revision zero·마감/receipt/decision 시각과 원래 source 시각을 검증한다. 결정 boundary의 LATE는 raw REST identity를 만들 때만 false로 정규화한다. 이미 아는 봉의 값이 바뀌면 거부하고 동일 재수신은 기존 입력 경로가 무시한다.
- Mark는 실제 기록된 WS/REST sampled/official 슬롯만 합친다. 같은 슬롯의 OHLC나 official 원래 receipt가 다르면 거부한다. 기존 전체/부분 집합의 재등장은 원래 dependency receipt를 갱신하지 않으며 새 슬롯을 더할 때만 의존 receipt 최댓값을 사용한다.
- 원시 sample time/price/count를 OHLC에서 역산하지 않는다. 최대 CORE5×2개의 별도 closed proof만 유지한다. 원래 sample owner가 없는 출처에는 가짜 owner를 만들지 않는다. 복원된 열린 accumulator가 확정 proof와 겹치면 기존 interruption 계약으로 폐기하고 실제 마지막 sample은 보존한다.
- live marks snapshot v3에 bounded closed proof를 봉인한다. proof가 없는 기존 v2도 읽는다. source 종류·정렬/중복·분봉 grid·cutoff·entry budget을 검사하며, 기존 raw sample 검증을 그대로 유지한다. 분봉 identity retention 뒤에도 source proof는 보존한다.
- focused 검수에서 proof 이하의 열린 raw accumulator를 snapshot 복원 단계가 허용하는 경계 결함을 찾았다. native importer는 해당 prefix를 중단하지만 malformed DTO는 그 경로를 거치지 않는다. 복원 시 같은 source의 open<=closed 겹침을 거부하도록 수정했다. 실제 native samples로 만든 정상 DTO는 복원되고 proof를 겹치게 추가한 DTO만 거부되는 사례를 검증했다.
- 준비는 touched identity와 최대 10개 작은 sample owner만 복사한다. retained 전체 history를 복제하지 않는다. 준비 실패는 source owner를 변경하지 않으며 WAL 경로에서는 native 경제 step 성공 후 준비된 source delta를 적용한다. 기존 by-value WAL 실패·fresh cold recovery 계약을 유지한다.

실행 증거:

- 공통 명령은 `--manifest-path rust/Cargo.toml --locked --offline -j1`, 공유 `rust/target`, `CARGO_BUILD_JOBS=1`, 기존 소유 scratch TEMP/TMP다. 실제 SQLite/Arrow 시험 파일은 격리 TempDir이며 운영 저장소를 사용하지 않았다.
- 최초 source 연결 후 `cargo test ... -p crypto-runtime --features live --lib --test live_decision_session --test live_input_snapshot`: lib40/session37/input2 통과, build52.83s. 이후 위 malformed DTO 거부와 3개 mark staging 사례를 추가하여 같은 영향 범위를 다시 실행했다.
- 최종 실행: lib43/session37/input2 모두 통과, build21.22s, 실행 각각0.03s/0.49s/0.01s.
- 실제 checkpoint/Tape/SQLite fixture에서 durable B2와 WAL B3를 구분했다. cold 복원에는 B2까지만, WAL 적용 성공 뒤에는 B3까지 retained bar/mark bytes가 정상 native twin과 일치했다. checkpoint에 없던 ETH mark의 raw sample owner는 생성되지 않았고 별도 proof를 포함한 JSON checked restore가 성공했다.
- 원래 LATE SOL 봉의 raw late=false 재전송 후 pending 수는 증가하지 않았고 가격 correction은 거부됐다. 기존 physical Tape 전체 행은 그대로이며 native 경제 chain도 기준과 일치했다.
- 추가 3개 mark 사례: 같은 슬롯·official 원래 receipt 충돌 시 owner bytes 무변경, 동일/부분 집합의 늦은 재도착 시 receipt 무갱신, 실제 raw prefix의 interruption 후 마지막 sample 보존·가짜 finalized 없음·정상 snapshot roundtrip.
- 기존 WAL-only/mixed/partial queue·writer 거부와 fresh 재복구, sequence lease, restart LATE 증가 차단 및 보호 감축 시험도 위 session target에서 통과했다.
- 같은 live lib/두 targets `cargo clippy ... -- -D warnings` 통과(6.20s). 변경 생산 8경로 manual safety PASS. 소유 Rust 11경로 rustfmt --check 및 scoped diff 통과. Windows linker lib/exp 생성 안내 외 최종 오류는 없다.

변경 경로:

- `rust/crypto-runtime/src/live/recorder/inputs.rs`, `inputs/marks.rs`, 새 `inputs/recorded_sources.rs`, 새 `inputs/marks/recorded.rs`, `inputs/marks/snapshot.rs`.
- `session/snapshot.rs`, `checkpoint/recovery.rs`, `checkpoint/recovery/wal.rs`.
- `tests/live_decision_session/checkpoint/recovery.rs`, 새 `recovery/source_identity.rs`, 새 `src/live/recorder/inputs/marks/recorded/tests.rs`.
- 기존 PLAN·ARCHITECTURE·승인 세부 계획의 I44 문단과 이 결과 파일.

남은 경계:

입력 identity 정합은 market core 전체와 lake 게시 receipt를 복원하는 것과 다르다. Core bar deduper, mark selector, R9 trade output cursor와 실제 lake/staging 게시 이력을 따로 대사해야 한다. 경제 cut 소비를 저장 완료 증거로 사용하면 과거 결과를 다시 게시하거나 아직 게시하지 않은 결과를 누락할 수 있다. 원래 R9 trade ID·열린 거래량은 보존하고 실제 public 조회 coverage로 따라잡아야 한다.

다음 연결점은 StoreRollupSink의 buffer 진입 전 원래 게시 row 대사다. 확인한 기존 guarded LakeReader는 manifest 범위로 part를 고르지만 겹치는 part 전체를 메모리로 읽고, 일반 조회 자체는 recovery용 전체 part 인증을 제공하지 않는다. 검증된 staging 파일은 기존 streaming reader/digest/EOF 검사를 재사용할 수 있다. 이 읽기 경로 조사만 수행했으며 publication suppression은 아직 구현하지 않았다. 빈 lake 결과를 staging·crash 전 buffer까지 포함한 부재로 단정하지 않는다.

기존 미예약/봉인 origin 이관, 원본 seed 영속 확보, 시장 정합 후 transport/core/session 결합, live context/R9 전략 소비·Desk·상주 자원·C90-34/35 전체 인수는 남는다. 결과는 계속 시장 정합 대기 owner이고 CLI는 capture-only다. 실제 가동·수익성의 증거는 아니다.

정리: 2026-10-06T05:24:35.8898083+09:00 점검에서 소유 scratch에는 기존 4개 폴더와 `existing_packages.json`(50,384bytes)만 남았다. 격리 TempDir는 시험 종료 시 자동 정리됐다. 수동 삭제 및 측정된 수동 회수량은 0bytes, 자동 회수량은 미측정이다. C: 여유는 255,145,189,376bytes. 곧 다시 사용할 공유 빌드 캐시는 대표님 지시대로 유지했다. 봇/collector 기동·재기동, 운영 replay·사용자 데이터 삭제, kill 해제, 의존 설치, commit/push는 실행하지 않았다.

