# I44 — 미게시 Store buffer의 공동 checkpoint와 원본 단일 게시

2026-10-06 작업. native builder는 cursor를 전진시킨 뒤 Store의 시간 window에 출력을 보관한다. 이때 중단되면 기존 Core·Session·Kernel artifact만으로는 아직 staging하지 않은 행을 복원할 수 없었다. 아홉 row family의 원래 buffer를 같은 인증 파일에 결합하고, 복원 시 현재 원본 게시와 대사하도록 구현했다. 전체 상주 복구는 계속 진행 중이다.

변경:

- StoreSinkSnapshot.v1은 Bar/Mark/Trade/OI/Premium/OI history/Positioning/Funding/Hyperliquid context의 원래 native 행을 typed window로 보존한다. 원래 receipt·revision·source·window·producer/capture identity, canonical lake/Tape roots, Tape prefix/next physical sequence, sink counters를 포함한다. i128를 float/JSON bytes로 바꾸지 않는다. native row struct의 serde만 추가하고 기존 lake Arrow schema·logical hash·ingest wire는 유지했다.
- capture 전에 전체 row+window entry와 schema/path/source 문자열 예산을 합산한다. 복원에서는 key/window 정렬·유일성, CORE5·등록 venue/schema, revision0, M1 정렬, 원래 window 포함, close<=receipt<=capture, native value 및 epoch·prefix·counter 관계를 검사한다. 실제 존재하는 경로의 canonical ancestor를 기준으로 아직 생성하지 않은 lake 경로도 식별하며 디렉터리를 새로 만들지 않는다.
- RecorderCheckpointCompanion.v2는 선택적 sink section을 기존 typed Arrow IPC/ZSTD artifact에 포함한다. capture_store_checkpoint/record_store_checkpoint는 같은 observation/cut의 Kernel·Core·Session·Store를 준비하고 sink settle policy와 실제 decision Tape receipt를 결합한다. 파일 fsync 성공 후 기존 ledger pointer를 게시하며 pointer 실패는 기존 Core/Session latch 계약을 유지한다.
- 일반 native capture는 성공한 마지막 decision append receipt로 O(1) 결합한다. 다시 연 writer에 그 메모리 receipt가 없으면 실제 Tape를 bounded streaming으로 읽어 마지막 cut과 EOF prefix를 확인한다. 매 tick snapshot이나 checkpoint마다 전체 Tape 재생을 추가하지 않았다.
- 기존 owner-only API/원래 v1 artifact는 sink continuity가 없음을 명시한다. LoadedRecorderCheckpoint::into_parts는 네 번째 반환값으로 인증된 opaque PreparedStoreBuffers를 제공한다. 임의 decoded DTO는 외부에서 이 handle을 만들 수 없다. cold RecorderRecovery도 buffer handle을 보존하며 새 실행 session을 반환하지 않는다.
- PublicationHistory를 아홉 family로 확장했다. BinanceUm 8종과 Hyperliquid context를 원래 lake/completed staging 검증 경로와 공통 budget/holdout guard로 읽는다. 기존 replay 비교는 유지하고, buffer 비교는 원래 receipt까지 full typed equality를 요구한다. 현재 조회에서 찾지 못한 행은 checkpoint의 원래 행을 유지하며 새 데이터를 만들어 넣지 않는다. 조회 오류·충돌은 거부한다.
- restore_checkpoint_buffers는 untouched sink, 같은 canonical roots/window/settle/producer/capture, 조회 cutoff 및 원래 Tape prefix를 검증한다. checkpoint 뒤 물리 행이 추가된 경우 원래 prefix가 실제 파일의 prefix인지 확인한다. 모든 family의 준비와 counter overflow 검사가 성공한 뒤에만 buffer를 적용한다. 동일 게시 row만 제외하므로 staging subset/superset와 ingest 후 staging 삭제도 row 단위로 다룬다. 현재 watermark·preflight·zone cap은 덮어쓰지 않는다.
- 정상 release_before/release_due/close cadence를 유지한다. 저장 예산 거부/drop 정책을 완화하거나 과거 evidence를 수정하지 않았다. 진행 중 publication reconciliation 자체를 checkpoint로 저장하는 것은 아직 명시적으로 거부한다.

실행 증거:

- 공유 rust/target, CARGO_BUILD_JOBS=1, 기존 소유 scratch TEMP/TMP. 공통 인수는 --manifest-path rust/Cargo.toml --locked --offline -j1. synthetic input·TempDir만 사용했다.
- cargo test -p crypto-store --test lake: 60 PASS(build8.05s/run2.34s). 기존 lake schema/row/holdout/ingest/compaction 검증과 아홉 family 원본 대사를 함께 확인했다. 이후 불필요한 exhaustive match fallback 경고 한 줄을 제거했고 store clippy를 통과했다.
- 아홉 family 실제 저장 fixture는 Bar·Hyperliquid를 ingest하고 staging을 제거한 뒤 lake에서 읽는다. 나머지 completed staging 및 OI의 더 큰 row set과 함께 원본 subset을 대사한다. 1<<80의 i128 보존, 아홉 종류의 receipt 1µs 변경 거부, 값 충돌, 조회되지 않은 원래 buffer row의 New 분류를 확인했다.
- cargo test -p crypto-runtime --features live --test live_census --test live_decision_session: census27/session38 PASS(build57.43s/run3.65s/0.53s). 같은 Core5 bar의 실제 REST decode→Store buffer→native decision cut→공동 artifact→원래 Kernel/Core/Session/sink 폐기→물리 파일 복원을 포함한다.
- 실제 복원 fixture의 두 분기: 정상 close 없이 중단한 다섯 원본 bar는 복원 뒤5jobs/5rows로 단일 staging된다. checkpoint 뒤 원래 sink가 이미 게시한 경우 복원은 추가job0/row0이며 원래 staging 전체 bytes와 모든 row column/receipt가 그대로다. wrong capture identity는 sink snapshot bytes와 원래 staging을 보존한 채 거부된다. 경제 chain/summary·ledger는 변경되지 않는다.
- native policy 결합 및 실제 post-checkpoint ingest reservation으로 Tape prefix가 전진한 경로를 보완한 뒤 session38을 다시 실행해 PASS(build20.15s/run0.54s). 다시 열린 sink의 원본 Tape 검증을 거친 재capture도 성공했다. 실제 cold coordinator의 opaque buffer 보존·시장 정합 대기·원래 chain 유지 확인을 추가한 마지막 표적1도 PASS(build3.82s/run0.28s).
- cargo test -p crypto-runtime --features live --lib: 49 PASS(build16.82s/run0.05s). 아홉 native buffer 모두 nonempty인 실제 typed Arrow/ZSTD checkpoint roundtrip에서 1<<100 i128와 DTO 전체 equality를 확인한다. 아직 사용하지 않은 lake 경로는 생성되지 않는다. row/time/window/source-schema/HL venue/prefix/counter/root/producer 및 합산 예산 경계 거부도 확인한다.
- runtime live lib+census/session clippy -D warnings PASS(11.41s, 최종 fixture 포함0.86s); store lib+lake clippy PASS(2.43s). 생산12경로 manual safety PASS. 소유 Rust16경로 rustfmt --check·scoped diff PASS. 최종 오류는 없고 Windows linker lib/exp 생성 및 Git LF/CRLF 안내만 남았다.

변경 경로:

- store native rows: rust/crypto-store/src/lake/{rows,sample_rows,context_rows,hl_rows}.rs.
- store publication: rust/crypto-store/src/lake/publication.rs, publication/staging.rs, tests/lake/publication.rs.
- runtime: rust/crypto-runtime/src/live/recorder/checkpoint.rs, checkpoint/recovery.rs, session/checkpoint.rs, sink.rs, 새 sink/snapshot.rs·sink/restore.rs·sink/snapshot/tests.rs.
- integration: rust/crypto-runtime/tests/live_decision_session/checkpoint.rs, 새 checkpoint/sink_buffers.rs.
- 기존 PLAN·ARCHITECTURE·승인 세부계획의 I44 문단과 이 결과 파일.

남은 경계:

이번 작업은 Store를 포함해 생성한 checkpoint의 미게시 buffer 영속성과 현재 게시 identity 대사다. 기존 owner-only checkpoint에는 잃어버린 행을 소급 생성하지 않는다. 마지막 cold recovery/WAL 상태·R9 연속 조회·mark selector·publication guard·복원 buffer를 같은 fresh sink에 원자적으로 연결하고, 최종 경제 cut/순번/transport에 session을 재결합하는 coordinator가 남는다. 현재의 별도 fresh-sink preparation API들을 실제 상주 재개 인수로 해석하면 안 된다.

다른 context의 post-checkpoint raw recurrence 전체, 원본 seed 영속 확보, 미예약/봉인 origin 이관, live context/R9 전략 소비·Desk·상주 자원·C90-34/35 전체 인수는 계속 열려 있다. 원래 목표인 CORE5 전략·시나리오·정교한 진입/증액/관리·관찰 Desk의 완성을 이 저장 단계로 대체하지 않는다. CLI record --run은 capture-only이며 운영 가동·수익성은 이번 증거 범위 밖이다.

정리: 2026-10-06T06:12:50.2581016+09:00 소유 scratch에는 기존 네 폴더와 existing_packages.json(50,384bytes)만 남았다. TempDir 자동 정리, 수동 삭제·측정된 수동 회수량0bytes, 자동 회수량 미측정. C: 여유254,245,330,944bytes. 재사용할 공유 빌드 캐시는 유지했다. 봇/collector 기동·재기동, 운영 replay·사용자 데이터 삭제, kill 해제, 의존성 설치, commit/push는 실행하지 않았다.
