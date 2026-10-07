# 2026-10-05 — 공개 L2 복원과 소비 Tape→공통 커널 경계

## 결과와 범위

I34-b를 진행 중으로 유지한다. 공개 snapshot/diff 정규화→CORE5 메모리 호가 복원→소비 top-20/capability→정확한 decision Tape→기존 `Kernel::step` 호출 API를 작업 트리에 구현했다. 로컬 합성 공개 입력을 실제 임시 Tape/SQLite에 기록한 뒤 재생한 전이 결과가 일치했다. Tape append 실패는 커널 적용 전에 거부하며 같은 host의 후속 재시도도 거부한다.

`record --run` 프로세스는 여전히 capture-only다. 새 API의 상주 caller, 정상 bar/authority barrier 조립, full-state 복구와 실제 데스크는 완료되지 않았다. 실제 외부 접속·봇·수집기·상주 런타임을 기동하지 않았다. 수익성·실수신·실제 거래 성능을 주장하지 않는다. 기존 커널 engine v46과 전략 패키지의 판단 의미는 이번 입력 작업에서 변경하지 않았다.

## 구현

| 경계 | 파일 | 동작 |
|---|---|---|
| 순수 복원 | `rust/crypto-data/src/orderbook.rs`, `orderbook/state.rs`, `lib.rs` | snapshot과 첫 U≤lastUpdateId≤u, 이후 pu 연결; 정확한 e8 가격/수량; 교차·결손·역행·충돌·상한 소진 시 무효화 |
| 공개 IO 계약 | `rust/crypto-runtime/src/live/{endpoint,policy,ingest,depth_fetch}.rs`, `normalize/{mod,rest,ws}.rs` | 공개 GET depth allowlist, long bids/asks와 E/T, route epoch, demand snapshot 한 worker·CORE5 크기 큐·심볼당 한 요청·429/418 cooldown·중단 취소 |
| 소비 호가 | `rust/crypto-runtime/src/live/books.rs` | epoch/request/generation으로 늦은 응답 거부; census와 복원 모두 Ready일 때만 발행; 직전 **발행** revision에 previous ID 연결; 무효화는 복구 baseline 이전 cut에 기록 |
| 정확한 입력 보존 | `rust/crypto-runtime/src/decision_tape.rs`, `lib.rs` | 한 cut의 barrier·봉투 순서·typed bodies를 R11 ClockTick 레코드로 보존; digest·event ID·PIT·몸체 대응·순서 검증; 명시 seq 구간으로 저장 레코드 결손 검증 |
| 기존 dequeue 연결 | `rust/crypto-runtime/src/live/recorder/{core,run,mod,decision}.rs`, `live/mod.rs` | 복원 요청/응답을 기존 dequeue에서 처리; 호출 가능한 `execute_decision_cut`에서 Tape append→Kernel 순서; 실패 latch; 발행 cursor는 성공 후에만 반영 |

snapshot만으로 Ready가 되지 않는다. WS와의 overlap이 필요하고, snapshot coverage 밖 가격을 추정하거나 알려진 호가가 top-N보다 적을 때 깊이를 만들어내지 않는다. 같은 revision의 중복으로 시각을 새로 고치지 않는다. 원천의 `0 ≤ T ≤ E ≤ receipt`를 검증하며 snapshot과 소비 diff의 가장 늦은 의존 수신 시각을 보존한다. `BookFact`에는 현재 계약의 E와 receipt를 쓰고 T는 순수 복원 상태에 보존한다.

초기 RAM 정책은 side당 최대 4,096 levels, pending 최대 128 diffs/4,096 changed levels, 소비 top-20이다. RAM 수치는 `unverified initial`이며 측정된 성능 예산으로 주장하지 않는다. depth REST는 venue 최대 1,000 levels이며 주기 poller에서 제외했다. 원시 depth/bookTicker는 저장하지 않는다.

Tape codec 기본 64KiB 상한은 기존 writer 계약이다. 초과 시 자르지 않고 명시 거부한다. 개별 체결을 많이 포함하는 전체 cut을 연결하기 전 bounded multi-record cut 또는 합당한 크기 계약을 마무리해야 한다. 현재 codec을 전체 상주 입력량 인수로 전용하지 않는다.

공식 근거는 [Binance REST market data의 Order Book 절](https://developers.binance.com/en/docs/catalog/core-trading-derivatives-trading-usd-s-m-futures/api/rest-api/market-data)에서 GET `/fapi/v1/depth`, limit/weight, E/T, bids/asks와 RPI 제외를 확인했다. snapshot/diff 연결은 [공식 local order book 절](https://developers.binance.com/en/docs/products/derivatives-trading-usds-futures/websocket-market-streams/How-to-manage-a-local-order-book-correctly)을 따른다. 문서 조회는 실제 시장 데이터 수집이나 운영 기동이 아니다.

## 실행한 검증

기존 `rust/target`, `--locked --offline -j 1`을 사용했다. 시험은 운영 저장소 대신 기존 소유 scratch 아래 TempDir을 사용했다.

| 명령/target | 결과 | 증거 범위 |
|---|---|---|
| `cargo test --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-data --test orderbook` | 21 passed | overlap/pu·삭제·coverage·crossed/invalid·epoch·상한·중복·시간 역행 |
| `cargo test --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-runtime --features live --test decision_tape --test live_census --test live_depth_decode --test live_ws_routes --test live_ws_transport` | 각각 7/24/7/4/4 passed | Tape 정합/손상·기존 census/rollup·공개 decode·라우트/취소 |
| `cargo test --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-runtime --features live --test arch_deps --test arch_kernel_purity --test live_book_kernel --test live_books` | 각각 18/15/2/10 passed | 의존/순수성·실제 Tape/SQLite→kernel/replay 전이 일치·writer 실패·복원/소비 lifecycle |
| `cargo clippy --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-data --test orderbook -p crypto-runtime --features live --test decision_tape --test live_depth_decode --test live_census --test live_ws_routes --test live_ws_transport --test live_books --test live_book_kernel -- -D warnings` | exit 0 | 새 생산 모듈과 선택 시험의 컴파일/린트 |
| `cargo test --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-shadow --test no_private_capability` | 7 passed | 작업 트리 private endpoint·서명 능력 부재 가드 및 음성 fixture |
| 변경 Rust 파일 `rustfmt --check`, 선택 경로 `git diff --check` | exit 0 | 형식/공백; Git CRLF 안내는 내용 오류 아님 |
| 수동 `safety_invariant_check.py --skip-env-keys --paths <생산 변경 파일>` | 0 errors, 1 warning | 기존 `PUBLIC_REST_BASE = https://fapi.binance.com` 경고. 공개 GET allowlist/private 가드로 확인했으며 검사 예외 추가 없음 |

`live_book_kernel`은 genesis/빈 주문·캠페인에서 시작하는 입력 경계 시험이다. 공개 형식의 decoder→recorder→coherent top-20→실제 TapeWriter→실제 SQLite WriterSink→Kernel과 같은 Tape를 읽은 별도 Kernel의 전이를 대조했다. 원시 호가 Tape 기록 수 0, 원래 receipt와 u 보존도 확인했다. writer 거부 시험은 kernel 상태 불변과 정상 writer로 교체한 재시도 거부를 확인했다. 실제 주문/부분체결·full-state 재시작 전체 인수가 아니다.

초기 실패는 시험의 잘못된 T>E fixture, 동일 u에서 수량을 바꾼 중복 fixture, 테스트 API 타입 가정과 Tape zone/segment 설정 불일치였다. 생산 계약을 완화하지 않고 fixture를 바로잡았다. 동일 u의 서로 다른 payload 거부 시험을 추가했다. snapshot level 순서를 강제하던 불필요한 입력 제약은 가격 map 정렬로 제거했다. clippy의 시험 helper `expect`는 Result 전파로 수정했다. 최종 검증 뒤 추가 변경은 module 설명·dry-run의 demand snapshot 안내와 문서다.

gpt-6.1-sol의 읽기 전용 검수는 pure continuity·epoch/request·늦은 응답·시각/PIT·메모리·write-ahead/latch·취소/cooldown을 추적했다. 확인 범위에서 근거가 확정된 S0/S1 추가 결함은 발견하지 못했다. 정적 검수는 실행 증거를 대체하지 않는다.

## 다음 연결과 남은 위험

1. 기존 recorder 프로세스에서 새 decision API를 호출하는 상주 owner가 필요하다. 정상 bar/authority barrier·워밍/전체 복구·입력 capability·원장/보호·저장 정비를 함께 조립해야 한다. 이번 호출 시험의 빈 base cut을 운영 scheduler로 사용하지 않는다.
2. R9 개별 체결과 공개 호가의 수량 의미를 맞춰야 한다. 공개 depth는 RPI를 제외하므로 집계 체결량을 그대로 공개 queue 소진으로 쓰지 않는다. 대량 개별 체결 cut 보존과 사건 슬라이스·OFI 1분 롤업도 남는다.
3. 기존 kernel의 단일 book 슬롯은 TopOnly가 L2를 덮을 수 있다. 새 생산자는 L2만 발행한다. mixed source의 별도 슬롯/결정론적 선택은 후속이다. 기존 같은-cut capability gap→baseline 경계는 생산자가 무효화 cut을 먼저 내보내도록 했으며 모든 외부 Tape 입력 경로를 변경한 것은 아니다.
4. `BookFact`의 T와 E 구분을 경제적 freshness에 반영하는 계약은 후속이다. 기존 시장가 감축은 다음 봉+slip 모형이므로 L2 연결과 깊이 소진 체결은 별도 구현이다.
5. actual projection→surface→desk 및 지표 토글은 미완료다. 기술 입력 검증을 신규 패키지의 경제성/운영 활성 증거로 바꾸지 않는다.

## 자원·정리·권한

- 단일 기존 target을 재사용했다. 대표님 지시대로 곧 재생성할 캐시를 용량 숫자에 맞춰 제거하지 않았다. 새 build 사본·worktree·다운로드 파일을 만들지 않았다.
- 2026-10-05 17:15:07 KST 실측 C: 여유 275,593,371,648 bytes, OS 보고 가용 메모리 6,686,048 KB. 해당 시점 공유 호스트에 다른 Cargo/rustc가 있어 추가 중복 빌드를 시작하지 않았다. 확보 용량으로 계산하지 않는다.
- 소유 scratch를 읽어 확인한 잔여물은 직전 작업의 `existing_packages.json` 1개 50,384 bytes다. 이번 시험 TempDir은 종료 후 남지 않았다. 직전 삭제 명령은 자동 승인 검토에서 `blocked by policy`로 거부되었고 상세 이유는 없었다. 우회/재시도하지 않았다. 이번 명시 정리로 확보한 용량 0 bytes.
- 운영 기동/중지/재기동·kill 해제·실주문·비밀 설정·의존성 변경/설치·commit/push를 하지 않았다. 기존 사용자/다른 세션의 파일과 변경을 보존했다.
