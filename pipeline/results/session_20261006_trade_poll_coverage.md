# I44 — 실제 R9 조회 범위에 따른 집계 마감

2026-10-06 작업. 이전 restart gate는 연속 체결 한 건의 source 시각이 startup cutoff를 지나면 해제됐다. 그러나 수신기는 모든 허용 페이지가 가득 차도 정상 prefix를 반환하므로, 아직 내려받지 않은 같은 분의 체결이 남아 있는 상태에서 timer가 거래량을 확정할 수 있었다. REST 수신→원래 decoder→단일 dequeue→native trade owner까지 실제 조회 증거를 연결했다.

변경:

- `RestReply`에 HTTP 전송 직전의 `requested_at`을 기록한다. `received_at`은 기존처럼 본문 마지막 byte 이후다. 같은 응답 타입을 쓰는 기존 HL info client도 실제 요청 시각을 채운다. 새 endpoint·poller·외부 실행 경로는 추가하지 않았다.
- `AggTradePollReceipt`는 기존 제한 안의 페이지별 fromId, 처음/마지막 ID, 행 수, 요청/수신 시각을 frame batch와 함께 넘긴다. 마지막 페이지가 짧거나 비어 있어야 해당 query 시작 시각의 coverage를 산출한다. 마지막 허용 페이지까지 full이면 실제 반환 prefix의 cursor만 갱신하고 coverage는 부여하지 않는다. receipt를 query 시각으로 확대하지 않는다.
- producer는 oversized page, 요청 ID와 첫 ID 불일치, 페이지 사이 ID 공백, MAX cursor, clock 역행을 다음 HTTP 요청 전에 거부한다. 마지막 batch 전체 대사는 cursor commit 전에 수행한다. 후속 페이지 실패·취소는 전체 미전달 batch와 tentative cursor를 폐기해 원래 ID에서 다시 조회한다.
- core는 receipt의 limit/page budget·실제 frame 수/source/symbol/ID/시각을 census·sequence·sink 효과 전에 확인한다. native cursor와 연결된 전체 batch를 실제 적용하고 gap이 발생하지 않았으며 최종 ID가 맞을 때만 coverage를 반영한다. 알려진 cursor에 대한 unanchored empty tail은 완료 증거가 아니다.
- runtime의 trade owner는 timer 마감에 조회 증거를 요구한다. query 시작이 `minute close + 기존 rollup_close_grace`에 도달해야 해당 열린 minute을 마감할 수 있다. 실제 연속 체결이 다음 minute으로 넘어가며 닫는 행은 그대로 산출한다. restart와 gap은 이전 증명을 무효화하며 trade 한 건으로 gate를 해제하지 않는다.
- `TradeMinuteBuilderSnapshot.v3`는 poll 요구 상태·coverage·restart fence·실제 마지막 ID의 source 시각을 보존한다. late 신규 ID도 실제 source 시각과 함께 기록하고 duplicate HTTP 수신으로 이를 최신화하지 않는다. 미래 coverage, 맞지 않는 flag/fence, ID/time 소유 불일치와 예산 초과는 거부한다. Mark 등 이전 native owner 변경은 보존한다.
- 공식 API의 48시간 조회 한계를 endpoint 상수로 선언했다. 마지막 실제 체결이 이 기간 밖이면 빈 응답을 history 완결로 승인하지 않는다. 그동안의 누락을 조용히 지우거나 cursor를 현재 ID로 점프시키지 않는다.

외부 근거:

2026-10-06 [Binance 공식 시장 데이터 문서](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)의 aggregate trades 규격을 확인했다. fromId는 inclusive, limit은 최대 1000, 조회 가능한 history는 최근 48시간이다. 이 변경의 coverage는 실제 client 요청 시작과 완전하게 검증한 응답에 기반한 native 입력 증거이며 거래소 서버의 독립된 전역 high-water 인증은 아니다. 로컬 시계와 공급자 API 응답 계약 및 기존 grace를 전제로 한다. 공식 문서를 실제 수신·가동·경제성 증거로 대체하지 않았다.

실행 증거:

- 공통 명령 옵션: `--manifest-path rust/Cargo.toml --locked --offline -j1 -p crypto-runtime --features live`. 공유 `rust/target`, `CARGO_BUILD_JOBS=1`, 기존 소유 scratch의 TEMP/TMP를 사용했다. 실제 네트워크 수신이나 운영 store는 사용하지 않았다.
- `cargo check ... --lib`: exit 0, 초기 조립 4.77s.
- `cargo test ... --lib pagination_tests -- --test-threads=1`: 최종 exit 0, 6 cases, build 7.78s. 실제 poll 함수에 in-memory HTTP body를 주입했다. full prefix와 terminal empty의 차이, 요청 시작/receipt 차이, 후속 실패·취소 시 원래 cursor 보존, 페이지 간 hole·overflow·oversize·역행 시각 거부와 불필요한 다음 요청 방지를 확인했다.
- `cargo test ... --test live_census --test live_context --test live_core_snapshot --test live_decision_session --test live_input_snapshot --test live_rollup_snapshot -- --test-threads=1` 통과. retention/time 추가 뒤 영향 target을 다시 실행했고, 최종 receipt bound 추가 뒤 core target을 다시 실행했다. 최종 확인 target별 census 24·context 8·core 13·session 28·input 2·rollup 3 cases 모두 통과했다. 마지막 core build 12.43s/실행 0.03s, session 실행 1.83s는 개발 호스트 관측이다.
- 실제 decoded full pages의 ID 103이 restart 시각을 지나도 열린 minute은 timer로 닫히지 않았다. 나중에 같은 minute의 ID 104·105를 받은 뒤 terminal query를 확인하자 ID 103..105의 count=3, buy volume/CVD=300,000,000 e8로 마감했다. JSON 복원 전후 모두 확인했다.
- close+grace=240초인 minute에 요청 200초/수신 360초의 빈 응답을 주었을 때 timer를 막았다. 이후 요청 362초의 정확한 next-ID empty query에서만 마감했다. unanchored empty 및 query retention 경계의 직전/정확히 경계/직후를 구분했다. 빈 응답은 마지막 체결의 원래 source 시각을 바꾸지 않았다.
- receipt 누락·limit/행수/ID/시각/심볼 변조는 frame sink·census·sequence·trade cursor 변경 전에 거부되고 owner가 latch됐다. 미래 또는 모순된 snapshot proof도 거부했다.
- 기존 실제 Kernel/SQLite의 backfill working increase 차단과 보호 감축, pending/cold suffix/partial commit queue·WAL 대사, source allowlist와 read-only HL 경계도 같은 영향 target에서 통과했다. 수익성·전략 신규 승인·실가동의 증거로 확대하지 않는다.
- `cargo clippy ... --lib --test live_census --test live_context --test live_core_snapshot --test live_decision_session --test live_input_snapshot --test live_rollup_snapshot -- -D warnings`: exit 0, 8.46s. 소유 Rust 19경로의 rustfmt 및 scoped diff 검사 통과.
- 생산 9경로 `safety_invariant_check.py`: exit 0, 오류 0·경고 1. 경고는 `endpoint.rs`의 기존 공개 시장 데이터 host 문자열이며 `git show HEAD`에서도 같은 선언을 확인했다. 기존 public GET allowlist 시험은 통과했고 새 주문/서명 경로는 없다. 검사 규칙을 바꾸거나 우회하지 않았다. Windows linker lib/exp 생성 안내 외 실행된 compile/test/clippy 실패는 없었다.

변경 파일:

- 생산: `live/ingest.rs`, 새 `live/ingest/trade_poll.rs`, `live/transport/rest.rs`, `live/hyperliquid.rs`, `live/endpoint.rs`, `live/rollup.rs`, `live/rollup/state_snapshot.rs`, `live/recorder/core.rs`, 새 `live/recorder/core/trade_poll.rs` (모두 `rust/crypto-runtime/src/` 아래).
- 시험: `src/live/ingest/pagination_tests.rs`; `tests/live_census.rs`, `live_context.rs`, `live_core_snapshot.rs`, `live_core_snapshot/restart.rs`, 새 `live_core_snapshot/trade_poll.rs`, `live_input_snapshot.rs`, `live_decision_session.rs`, `live_decision_session/restart.rs`, `live_decision_session/restart/effects.rs`.
- 기존 `PLAN.md`, `ARCHITECTURE.md`, `plan/scenario_first_v3.md` I44 진행 문단.

남은 경계:

이번 증거는 원래 poll batch가 실제 dequeue된 native owner의 R9 timer 계약이다. 모든 원천의 수신 완료나 checkpoint 이후 누락된 전체 시장 state를 복구한 것은 아니다. 페이지 예산 소진은 다음 기존 poll에서 같은 cursor 다음으로 이어가며, 만료 history의 별도 gap 복구/새 기준선 승인은 아직 자동 조립하지 않는다. 시장 재동기화 시 수신 순번의 전체 durable high-water, 공식 mark/R1 과거 fetch/admission, 미적용 WAL 후속 처리, 원본 seed 영속 확보와 writer lease/authority는 남는다. `RecorderRecovery`는 읽기 전용 정합 대기이며 CLI는 capture-only다. live context/R9의 전략/Desk 소비 연결과 상주 자원·C90-34·35 전체 인수도 계속 열린 작업이다.

정리: 소유 TempDir는 자동 정리됐고 scratch에는 기존 4개 폴더와 `existing_packages.json`만 남았다. 수동 삭제와 측정된 회수량은 0bytes, 자동 회수량은 미측정이다. 곧 다시 사용할 빌드 캐시는 유지했다. 2026-10-06T04:04:22.2006685+09:00 C: 여유는 257,422,749,696bytes였다. 봇/collector 기동·재기동, 운영 replay/데이터 변경, kill 해제, 의존 설치, commit/push는 실행하지 않았다.
