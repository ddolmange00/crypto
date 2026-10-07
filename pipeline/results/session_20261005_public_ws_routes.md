# 2026-10-05 — 공개 WS public/market 라우트와 연결 취소

## 목표와 확인 범위

Binance USDⓈ-M 공개 시세 WS 구독을 실제 스트림별 라우트로 분리하고, 구독 교체·종료 때 blocking reader가 소켓이나 채널 전송에 남지 않도록 수정했다. 변경은 작업 트리에 반영했으며 외부 연결·수집기·봇·상주 런타임은 기동하지 않았다.

공식 [Important WebSocket Change Notice](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/Important-WebSocket-Change-Notice)는 bookTicker/depth를 `/public`, markPrice/kline/aggTrade를 `/market`으로 구분한다. 이번 세션에서 root가 공식 문서를 확인했다. 기존 단일 `/stream` 구독은 과거 MARKET 계열 미수신을 설명할 수 있는 경로 문제다. 과거 실행 당시의 원인 확정이나 수정 후 실제 전달 복구를 주장하지 않는다.

## 변경

- `WsRoute::{Public, Market}`와 스트림별 라우트를 선언했다. combined 구독은 `/public/stream` 또는 `/market/stream`의 같은 라우트 쌍만 허용하며, 혼합 라우트와 빈 구독을 명시적으로 거부한다.
- 구독 계획과 recorder 실행·dry-run을 두 라우트로 분리했다. 초기 5심볼×5스트림은 PUBLIC 10쌍, MARKET 15쌍으로 중복 없이 보존한다. 라우트마다 구독 watch와 재연결 backoff를 갖고, 연결 중·handshake·backoff·채널 전송 중에도 해당 구독 변경과 종료를 관찰한다.
- `WsConnected`는 연결된 depth 심볼의 cursor만 초기화한다. MARKET 재연결은 PUBLIC depth 순번이나 silence watch를 초기화하지 않는다. capability 판정과 전역 ingest 순번은 기존 단일 dequeue 소유자가 유지한다. REST 원천 우선순위와 forming kline의 확정봉 제외 계약은 보존한다.
- `read_ws_frames` future의 Drop guard가 watch로 blocking worker의 read/write/flush와 대기 중 채널 전송을 취소한다. idle·ping-only·채널 포화·pong 쓰기 정체에서도 소켓을 해제한다. 취소/receiver 종료는 `ReceiverGone`, 기존 idle 만료는 `IdleTimeout`이다. 공개 `BlockingIo::new`와 `read_ws_frames` 호출 시그니처는 유지한다. delivered 수는 성공적으로 채널에 넣은 text 프레임만 센다.

변경 파일:

| 구분 | 경로 |
|---|---|
| 공개 endpoint·오류 | `rust/crypto-runtime/src/live/endpoint.rs`, `rust/crypto-runtime/src/live/error.rs` |
| 구독·수신 | `rust/crypto-runtime/src/live/sources.rs`, `rust/crypto-runtime/src/live/ingest.rs` |
| recorder 연결·실행·dry-run | `rust/crypto-runtime/src/live/recorder/core.rs`, `rust/crypto-runtime/src/live/recorder/run.rs`, `rust/crypto-runtime/src/live/recorder/mod.rs` |
| blocking transport 취소 | `rust/crypto-runtime/src/live/transport/ws.rs` |
| 기존 census 회귀·라우트 lifecycle | `rust/crypto-runtime/tests/live_census.rs`, `rust/crypto-runtime/tests/live_census/route_lifecycle.rs` |
| 라우트 계약·취소 회귀 | `rust/crypto-runtime/tests/live_ws_routes.rs`, `rust/crypto-runtime/tests/live_ws_transport.rs` |
| 세션 결과 | `pipeline/results/session_20261005_public_ws_routes.md` |

## 실행한 검증

아래 명령을 실행하여 exit 0을 확인했다.

```text
cargo test --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-runtime --features live --test major_kernel --test live_census --test live_ws_routes --test live_ws_transport -- --test-threads=1
```

| target | 결과 | 증거 범위 |
|---|---|---|
| `live_census` | 24 passed | 기존 정규화·census·rollup·로컬 transport와 초기 구독 쌍, depth reset 범위, 다른 라우트 silence 유지 |
| `live_ws_routes` | 4 passed | 스트림별 URL/upgrade 경로, 같은 라우트 전체 구독, 혼합·빈 구독 거부 |
| `live_ws_transport` | 4 passed | 로컬 duplex의 idle reader abort, ping-only receiver 종료, 포화 채널 전송 abort, pong backpressure abort에서 worker/소켓 해제 |
| `major_kernel` | 1 passed | 같은 검증 명령에 포함된 새 패키지 kernel 통합 회귀; WS 실제 전달이나 경제성의 증거는 아님 |

변경 Rust 파일 rustfmt와 diff 공백 검사를 통과했다. `cargo clippy --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-runtime --features live --test major_structure --test major_kernel --test live_census --test live_ws_routes --test live_ws_transport --test kernel_first_trade --test package_binding -- -D warnings` → exit 0. `crypto-shadow --test no_private_capability` → 7 passed.

수동 `safety_invariant_check.py --skip-env-keys --paths <변경 파일>` 결과는 **0 errors, 1 warning**이다. 기존 `PUBLIC_REST_BASE = "https://fapi.binance.com"`를 범용 검사기가 endpoint 경고로 분류했다. 폐쇄된 공개 GET allowlist 및 private capability 가드로 확인했으며 경고를 숨기거나 검사 예외를 추가하지 않았다. 비밀 값은 읽지 않았다. 로컬 duplex 시험은 외부 네트워크를 사용하지 않는다.

수신 루프·recorder·blocking transport의 정적 검토에서 구독별 취소, bounded send, 프레임 drain, 라우트별 depth 초기화, receipt와 dequeue 순번 소유를 확인했고 추가 결함은 발견하지 않았다. 이는 실제 네트워크 실행 증거를 대신하지 않는다.

## 남은 경계와 정리

공개 depth snapshot+diff를 coherent L2 `BookFact`로 만드는 실수신 생산자, 전체 resident runtime 연결, 실제 projection/surface/desk는 이번 변경으로 완료되지 않았다. 실제 호스트의 수정된 MARKET 전달은 승인된 실행에서 별도 측정해야 한다. 새 수익성·체결 성능·운영 가동 주장은 없다.

다음 연결의 읽기 전용 추적 범위는 `live/recorder/run.rs`→`RecorderCore`→`RollupSink`, `kernel/event.rs`, `replay/market_input/{state,reading}.rs`, `kernel/market.rs`다. 현재 recorder 경로는 capture-only이고 여기에서 `Kernel::step`은 호출되지 않는다. 완성 범위는 `crypto-data` snapshot/diff 복원→결정 시점 R7 BookFact→기존 Tape write-ahead 성공→동일 barrier의 Kernel 입력까지다. REST snapshot은 epoch가 붙은 재동기화 요청이어야 하며 일반 poller ALL에 추가해 상시 폴링하면 안 된다. 공개 라우트 종료는 해당 호가를 무효화하고, 이전 epoch REST 응답은 버린다. raw pu는 내부 연속성, BookFact previous ID는 직전 발행 revision에 연결하며 available_at은 snapshot과 diff의 모든 수신 의존성을 포함한다. 원시 depth/bookTicker 저장은 계속 0이다.

추가 확인할 기존 소비 경계: MarketInputState의 단일 book 슬롯은 마지막 TopOnly가 L2를 덮어쓸 수 있다. 두 원천의 bounded 슬롯·결정론적 선택·실제 선택 원천의 증거가 필요하다. 같은 barrier에서 GAPPED capability 뒤 baseline 복원이 오면 중간 큐 무효화가 보존되는지도 실행으로 확인해야 한다. 이는 정적 추적으로 찾은 위험이며 재현 완료로 기록하지 않는다. 기존 시장가 감축은 다음 봉+slip 모형이므로 L2 연결과 깊이 소진 체결은 별도 구현 범위다.

의존성 추가·설치 없이 기존 `rust/target`을 재사용했다. 이 범위에서 새 임시 파일·복제 빌드 폴더·다운로드·worktree는 만들지 않았다. 정리 대상과 확보 용량은 0이다. 기존 사용자/다른 세션 변경·거래 증거·운영 데이터는 보존했다.
