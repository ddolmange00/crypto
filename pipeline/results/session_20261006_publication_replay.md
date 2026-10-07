# I44 — 원본 게시와 native 재수집의 개별 대사

2026-10-06 작업. 이전 publication guard에 checkpoint mark selector의 개별 정합과 실제 trade catch-up 확인을 연결했다. 최신 게시 시각이나 마지막 trade ID만 복사해 미확인 구간을 건너뛰지 않는다. 이번 결과는 진행이며 전체 recorder 복구 완료가 아니다.

변경:

- PublicationHistory는 인증한 원본의 window·availability cutoff·선택 mark 조회·symbol별 trade 순회를 제공한다. 임의 메모리 행으로 proof를 만드는 경로는 추가하지 않았다.
- RecorderCore는 현재 관찰 시각 이후 cutoff와 닫힌 M1 window를 확인한다. selector의 모든 pending과 trade의 checkpoint 이후 범위가 조회 window에 포함되어야 한다. 기존 bar dedup·raw sample·trade ID·열린 거래량·수신 순번·경제 cut은 전진시키지 않는다.
- MarkRowSelector는 원본 게시가 확인된 pending만 개별적으로 정리한다. 낮은 minute가 미확인인데 높은 minute만 게시됐어도 scalar last_emitted를 올리지 않는다. 별도 bounded set으로 재출력을 억제하고, native timer가 실제 cursor를 전진시키면 지난 proof를 정리한다.
- 같은 mark source는 원래 receipt를 포함한 full row가 같아야 한다. Sampled→WS와 Sampled/WS→Official은 기존 우선순위와 Official 수신 창을 만족할 때 허용한다. 다른 source의 원래 receipt가 더 이른 것은 가능하지만 역방향 source·같은 source의 receipt/OHLC 변경·마감 전/미래/창 밖 receipt는 거부한다.
- MarkRowSelector snapshot v2는 정렬·유일성·pending 비중첩·닫힌 시각·통합 예산을 검사한다. 빈 proof의 기존 v1은 복원 가능하다. 미확인 pending은 native timer를 통해 그대로 계속 처리된다.
- StoreRollupSink::reconcile_checkpoint_publications는 Core의 변경안을 먼저 검증한 뒤 같은 canonical lake의 fresh sink에 history를 연결한다. 연결 성공 뒤에만 selector 변경을 적용한다. entry 예산은 selector map/nested slot·trade별 acknowledgment·symbol별 latest cursor를 합산하고 schema 문자열도 제한한다. 실패하면 Core와 sink의 연결 상태를 보존한다.
- TradeRow로는 원래 last_trade_time·열린 집계·partial 상태를 재구성할 수 없으므로 원래 checkpoint builder와 실제 REST 처리 경로를 유지한다. checkpoint last_emitted 이후 원본 TradeRows 각각의 acknowledgment를 보관하고, 실제 native emit이 원본 guard와 일치한 뒤에만 제거한다.
- confirm_trade_publications는 모든 원본 acknowledgment 완료, 새 trade gap 없음, CORE5 전체의 실제 terminal query coverage가 cutoff 도달, native catch-up gate 해제, 만료된 open accumulator 처리, native emitted/ID cursor를 확인한다. ID gap으로 열린 집계가 emit 없이 폐기된 뒤 나중 query가 정상화돼도 원본 불일치를 숨길 수 없다. 이 API는 trade proof만 확인하며 실행 session 권한을 주지 않는다.

실행 증거:

- 공유 rust/target·CARGO_BUILD_JOBS=1·기존 소유 scratch TEMP/TMP를 사용했다. 공통 Cargo 인수는 --manifest-path rust/Cargo.toml --locked --offline -j1. 변경 시험은 synthetic input·TempDir이며 운영 저장소와 실시간 네트워크를 사용하지 않았다.
- cargo test -p crypto-runtime --features live --lib --test live_rollup_snapshot --test live_core_snapshot --test live_census --test live_decision_session: lib47/rollup3/core13/census26/session37 모두 통과. build66s, 실행 각각0.05/0.00/0.01/3.68/0.52s.
- 이후 정합 entry/string 예산과 실제 mark-file 결합 시험을 보완하고 live_census 전체27을 다시 실행해 통과했다(build13.62s/run3.68s).
- 실제 trade fixture는 ID100@10s·101@70s checkpoint를 JSON 복원하고, 기존 파일에 저장된 102@80s·103@135s의 두 minute 출력을 native REST 경로로 재생성했다. 원래 close grace 60초를 유지하므로 minute120 timer는240s에서 처리한다. 다른 네 심볼의 실제 terminal query까지 완료해야 confirmation이 통과한다. rows_reconciled2·추가job0·원래 staging 전체 bytes 보존을 확인했다.
- 같은 fixture에서102/103을 건너뛰고104/105로 이어가면 native gap reset 후 catch-up gate가 해제돼도 원래 두 acknowledgment가 남고 confirmation은 거부된다. 파일 bytes와 원래 게시 기록은 그대로다.
- 실제 PremiumIndex 샘플로 만든 pending60/120/180 중 실제 staging의 Official60·WS180만 정리되고120과 기존 last_emitted는 보존된다. wrong-root·entry0·string0 거부 후 Core snapshot bytes와 미연결 fresh sink가 유지되며, 같은 sink의 정상 준비가 성공한다. 추가job0·원래 staging bytes 보존을 확인했다.
- selector 단위 시험은 실제 native sample builder·JSON roundtrip·미확인 hole의 이후 timer 연속성·기존 source 선택/원래 receipt·변조와 예산 거부 시 원자성·v1 호환 및 잘못된 v2를 확인한다.
- live lib 및 위 네 통합 target clippy -D warnings 통과(최초8.38s, 마지막 새 fixture 포함0.78s). 생산8경로 manual safety PASS, 소유 Rust10경로 rustfmt --check·scoped diff PASS. Windows linker lib/exp 생성 안내와 Git LF/CRLF 안내 외 최종 오류는 없다.

변경 경로:

- rust/crypto-store/src/lake/publication.rs.
- rust/crypto-runtime/src/live/recorder/core.rs 및 새 core/publication.rs.
- rust/crypto-runtime/src/live/recorder/sink.rs 및 sink/publication.rs.
- rust/crypto-runtime/src/live/rollup.rs, rollup/state_snapshot.rs 및 새 rollup/publication.rs.
- rust/crypto-runtime/tests/live_census.rs 및 새 live_census/publication_replay.rs.
- 기존 PLAN·ARCHITECTURE·승인 세부 계획의 I44 문단과 이 결과 파일.

남은 경계:

checkpoint 이전 emit 뒤 staging 이전 sink buffer는 아직 공동 artifact에 포함되지 않는다. 생산 경로는 native builder cursor 전진→StoreRollupSink::record_*→Windows<R> buffer이며, release_before/release_due/close에서 파일을 쓴다. session/checkpoint.rs의 capture_recorder_checkpoint/record_recorder_checkpoint는 Core·Session·Kernel만 받는다. 따라서 그 사이 중단되면 row는 artifact와 lake/staging 양쪽에 없고 이미 전진한 cursor로 인해 원래 row를 다시 만들지 못할 수 있다. 이번 positive publication 확인은 이 오래된 미게시 row의 보존 증거가 아니다.

다음 연결은 아홉 row-family의 원래 window/row identity·필요한 sink 정책을 bounded typed checkpoint section으로 함께 보존하고, 동일 Tape/ledger 정합 뒤 fresh sink에 복원하는 것이다. 매 tick 전체 snapshot이나 임의 조기 flush로 대체하지 않는다. 실제 hourly sink에서 emit→window release 전 checkpoint→owner 폐기→복원→원래 row 단일 staging을 인수해야 한다.

최종 RecorderRecovery→Core/Session 실행 coordinator, 다른 context stream 게시 정합, 원본 seed 영속 확보, 기존 미예약/봉인 origin 이관, live context/R9의 전략 소비·Desk·상주 자원 및 C90-34/35 전체 인수는 남는다. CLI record --run은 capture-only이며 운영 재개·수익성 검증을 주장하지 않는다.

정리: 2026-10-06T05:56:51.0934070+09:00 소유 scratch에는 기존 네 폴더와 existing_packages.json(50,384bytes)만 남았다. TempDir는 자동 정리됐으며 수동 삭제·측정된 수동 회수량0bytes, 자동 회수량 미측정이다. C: 여유254,528,856,064bytes. 곧 재사용할 공유 빌드 캐시는 유지했다. 봇/collector 기동·재기동, 운영 replay·사용자 데이터 삭제, kill 해제, 의존성 설치, commit/push는 실행하지 않았다.
