# I44 — 원본 게시 증거를 이용한 재시작 출력 중복 차단

2026-10-06 작업. 입력 identity 복구에 이어, checkpoint Core가 과거 봉·마크·체결 분봉을 다시 출력할 때 새로운 receipt로 중복 staging job을 만들 수 있는 경계를 연결했다. 실제 lake/staging 파일을 인증한 positive evidence를 기존 StoreRollupSink의 buffer 진입 전에 대사한다.

변경:

- crypto-store의 PublicationHistory는 고정 BinanceUm CORE5와 호출자가 정한 닫힌 분봉 window·row availability cutoff·행/파일/job/byte budget을 받는다. 임의 메모리 rows로 proof를 만드는 API는 제공하지 않는다. 현재 존재하는 원본 파일을 읽으며, 자료가 없는 과거 후보는 explicit error다. 빈 lake 조회를 staging·미게시 buffer까지 포함한 부재로 판단하지 않는다.
- canonical manifest의 범위 metadata로 겹치는 part를 고른 뒤 독립 file bytes/SHA, native Parquet schema/hash/retention metadata, 전체 row/key/time/value/partition/minmax, 기존 logical content hash를 인증한다. byte 확인과 Parquet 해석은 같은 열린 파일 handle을 사용한다. canonical lake 밖으로 벗어나는 part 경로·symlink leaf를 거부한다.
- Parquet은 기존 65,536행 단위로 읽고 기존 logical hash wire를 그대로 사용한다. 요청 window의 원본 revision-zero rows만 결과에 보관하며 전체 월별 파일 Vec를 만들지 않는다. 인증을 위해 선택된 파일 전체는 순회한다. 처리 시간이나 메모리 개선율은 측정하지 않았다.
- 아직 lake로 옮기지 않은 completed staging도 metadata를 선별한 뒤 기존 StagedFileReader·StagedRowCheck로 읽는다. 파일 길이·SHA·종료 marker·row 수·min/max와 job의 source/time/value 규칙을 확인한다. partial 디렉터리는 proof로 쓰지 않으며 삭제하지 않는다. lake와 staging 양쪽의 같은 원본은 완전히 동일한 row일 때만 합쳐진다.
- 홀드아웃 guard는 요청 CORE5 window를 파일 접근 전에 검사한다. 인증 때문에 전체 part/job를 decode하므로 해당 전체 extent도 별도로 검사한다. 일반 LakeReader와 기존 ingest/compaction/hash 계약은 바꾸지 않았다.
- cutoff는 원본 row의 available_at 기준이다. lake와 staging 모두 현재 존재하는 파일에서 그 시각까지 알려진 row를 선별한다. 검수에서 발견한 staging created_at과 lake row availability의 의미 차이를 정리했다. 이 proof는 cutoff 당시 파일이 이미 게시됐다는 주장이 아니며, 과거 durable-as-of 증거로 사용하면 안 된다.
- StoreRollupSink::reconcile_publications는 동일 canonical lake의 proof를 아직 입력/출력이 없는 sink에만 연결한다. record_bar/record_mark/record_trade_minute에서 buffer 진입 전에 검사한다. 원래 row와 available_at만 다른 동일 출력은 rows_reconciled로 집계하고 추가 저장하지 않는다. 더 이른 receipt, OHLCV·optional volume/count·mark_source·trade ID/count/buy/sell/CVD 변경, proof 미확보는 오류다. 새 window 이후 정상 출력은 기존 저장 경로를 따른다.
- proof 오류는 기존 staging 실패 counter/drop 경로에 넣지 않는다. 기존 Core의 apply_input_observed/evaluate 실패 latch로 전달되어 observer와 다음 경제 cut을 차단한다. 이미 일부 builder가 전진했을 수 있으므로 오류 난 Core를 재사용하지 않고 cold recovery해야 한다.

실행 증거:

- 공통 명령: --manifest-path rust/Cargo.toml --locked --offline -j1. 공유 rust/target, CARGO_BUILD_JOBS=1, 기존 소유 scratch TEMP/TMP. 모든 변경 시험은 synthetic input과 TempDir이며 운영 저장소·네트워크를 사용하지 않았다.
- 최초 store publication 3 cases 통과(build9.69s/run0.12s), 실제 runtime reopen 1 case 통과(build47.86s/run0.06s).
- cutoff 의미 정리 후 cargo test -p crypto-store --test lake 전체59 통과(build3.25s/run2.20s). 기존 schema·PIT·holdout·ingest/refusal·row rules·compaction/logical hash·staging 경계를 함께 확인했다.
- cargo test -p crypto-runtime --features live --test live_census --test live_decision_session: census25/session37 통과(build16.43s/run3.62s/0.47s). 기존 CORE5 public endpoint·stream·수신/rollup·WAL/sequence lease·복구 및 LATE 증가 차단/보호 감축 시험을 유지했다.
- mixed actual-file fixture는 ingested Bar와 아직 staging인 Mark/Trade를 함께 읽었다. 늦은 receipt의 동일 값은 이미 게시된 것으로 식별하고 가격·출처·ID 변경/과거 missing·더 이른 receipt를 거부했다. cutoff 전후·각 budget·guard 및 실제 Parquet/Arrow byte 변조를 검증했고 모든 원래 파일은 수정되지 않았다.
- 실제 Store 최초 close는 3jobs/3rows를 게시했다. 같은 Tape와 lake로 다시 열어 proof를 연결한 뒤 늦은 receipt의 같은 3출력을 보내고 close했을 때 rows_reconciled=3, jobs_staged=0, rows_staged=0이었다. 기존 staging 파일 전체 bytes는 그대로였다.
- native REST decoder로 과거 종가를 정확히 1e-8 바꾼 입력은 buffer/DecisionInputs observer 전에 거부됐다. pending=0이며 Core latch·snapshot 거부·다음 입력 거부를 확인했다.
- store lib+lake clippy 통과(0.83s), runtime live lib+census/session clippy 통과(10.79s), 모두 -D warnings. 최초 store clippy는 fixture의 불필요한 clone 2개를 지적했고 from_ref로 고쳤다. 생산 정책 변경은 없다.
- 생산7경로 manual safety PASS. 소유 Rust11경로 rustfmt --check와 scoped diff 통과. Windows linker의 lib/exp 생성 및 Git LF/CRLF 안내 외 최종 오류는 없다.

변경 경로:

- store: rust/crypto-store/src/lake/mod.rs, part.rs, 새 part/publication.rs, 새 publication.rs, 새 publication/staging.rs.
- runtime: rust/crypto-runtime/src/live/recorder/sink.rs, 새 sink/publication.rs.
- tests: rust/crypto-store/tests/lake/main.rs, 새 lake/publication.rs, rust/crypto-runtime/tests/live_census.rs, 새 live_census/publication.rs.
- 기존 PLAN·ARCHITECTURE·승인 세부 계획의 I44 문단과 이 결과 파일.

남은 경계:

이번 변경은 복구용 원본 proof와 기존 sink의 출력 guard다. Core bar cursor·mark selector를 원본 게시 identity로 정합하는 작업, checkpoint의 R9 trade ID/열린 거래량에서 실제 REST catch-up coverage까지 이어가는 연결, 마지막 native cut에 core/session을 결합하는 coordinator가 남는다. proof가 없거나 원래 mark source를 재구성하지 못하는 과거 출력은 진행 허용으로 바꾸지 않는다. 다른 context stream 전체의 게시 정합도 인수되지 않았다.

원본 seed 영속 확보, 기존 미예약/봉인 namespace 이관, live context/R9 전략 소비·Desk·상주 자원 및 C90-34/35 전체 인수는 계속 열려 있다. CLI record --run은 capture-only이며 이번 작업은 봇 가동이나 수익성 검증이 아니다.

정리: 2026-10-06T05:38:54.2782453+09:00 소유 scratch 점검에서 기존 4개 폴더와 existing_packages.json(50,384bytes)만 남았다. 격리 TempDir는 자동 정리됐다. 수동 삭제·측정된 수동 회수량0bytes, 자동 회수량 미측정. C: 여유254,745,767,936bytes. 재사용할 공유 빌드 캐시는 유지했다. 봇/collector 기동·재기동, 운영 replay·사용자 데이터 삭제, kill 해제, 의존성 설치, commit/push는 실행하지 않았다.

