# I43 F-2 — Kernel BOOK/TRADE → 기존 queue → NEW 주문 부분체결

## 목표·결과
- 시작: detached `5bf69b4f`, engine v45 / REFERENCE_A·B 0.37.0. 작업 트리 구현이며 lead 검수·병합·커밋 전이다.
- v46 / 새 REFERENCE_A·B 0.38.0. 기존 package 본문·운영 active=[]·다른 워커 소유 파일은 유지한다.
- 정상 readiness가 만든 신규 SCOUT의 기존 Queue arm → native 부분체결, 완료/잔량 취소, A→B 소유권, E 확정 경계 재생을 연결했다.
- 신규 인수 시험과 지정 동작 회귀는 통과했다. 전체 대상 clippy와 crate 전체 fmt는 HEAD부터 있던 오류/포맷 차이로 미통과이며, 수정 범위 clippy·rustfmt·안전 검사는 통과했다.

## 입력 계약
- `EventPayload::Book(BookFact)` / `Trade(TradeFact)`: 모두 기존 `EventClass::Book`, ordering.v1 유지.
- Book: TopOnly/L2 소스 종류, update_id, previous_update_id, baseline, sync, source_event_time, received_at, bids/asks.
- TopOnly는 각 면 정확히 한 레벨이다. L2는 재구성 완료된 coherent revision만 받으며 원시 depth delta를 받지 않는다. 범위 밖 가격은 기존 unknown queue 판정을 유지한다.
- Trade: agg_trade_id, price, qty, buyer_is_maker, trade_time, source_event_time, received_at, baseline, sync. WS/REST 전달 방식과 독립된 source identity다.
- 봉투: available_at=received_at, source_event_time, venue_seq=update/trade ID, ingest_seq 필수. source/trade ≤ receipt ≤ barrier; 유효 StepBatch 내 잘못된 hash·PIT·숫자·호가·scope는 capability로 거부한다. 기존 batch availability I1 검증도 유지한다.
- 소스 신원=(venue,symbol,TopOnly/L2/aggTrade,ID). receipt/ingest가 달라도 동일 source content는 no-op, 동일 ID 다른 내용은 Conflicted, 이전 ID/시간은 OutOfOrder.
- dedup 신원 창은 2분·8192개/소스·1MiB/소스로 제한한다. 창 밖의 오래된 ID는 커서에 의해 OutOfOrder이며 무기한 중복 본문 보관을 하지 않는다.
- L2 previous-ID/aggTrade +1 단절은 Gapped, 이후 연속 입력만으로는 Recovering이다. READY는 fresh coherent baseline이 필요하며 census READY만으로 책/체결을 만들지 않는다.
- 초기 freshness: top-only 120초, L2 2초, 개별 trade 20초. 기존 LivePolicy의 2 publication intervals 및 REST aggTrades 10초 cadence를 기준으로 한 미검증 초기 정책이다.
- 최신 유효 PIT 호가를 initial post/requote의 QuoteBasis::Book, route, scenario BOOK mask, entry/pyramid quote, 비용/감축 slip이 함께 읽는다.
- spread_p95는 bounded 실제 spread 표본의 nearest-rank 95% 값이며 최소 2개가 필요하다. 단일 호가를 p95로 표시하지 않는다.
- TradeFacts는 해당 닫힌 분봉, barrier까지 도착, trade/receipt 모두 resting_since 이후인 항목만 BarFacts.trades로 전달한다. 분봉 rollup·호가 잔량 감소는 개별 체결로 바꾸지 않는다.
- 선택된 BOOK 또는 TRADE가 비READY이면 해당 resting generation의 큐는 Broken이다. 동일 가격의 recovery/Keep은 ahead를 재생성하지 않는다. 실제 requote만 기존 open_queue_at을 사용한다.
- 큐가 무효이면 기존 through-at-rest 전량 규칙을 그대로 사용한다. 호가 감소 모델·H−A0·volume-fraction 체결 모델은 추가하지 않았다.

## 저장 경계
- hot writer는 symbol lane: 최신 book 1개(면당 ≤20레벨, 구조체 포함 ≤4KiB), source cursor 3종, 2분 체결 창 ≤8192개/4MiB, spread ring ≤256개, 기존 주문별 queue 상태.
- 체결/커서/호가 상한 초과는 Degraded. 매 분봉 소비 후 해당 trade 창을 비우고 오래된 dedup/spread 메모리를 보존 창에서 제외한다.
- durable writer는 기존 LedgerTask/WriterSink/CAS. 실제 post/requote/closed-minute 판정의 `ConsumedOrderInputs.v1`만 P1 ShadowOrderAmended로 기록한다.
- 증거에는 book/trade 원문 봉투·본문, capability, source/consumption cursor, spread 표본, input digest, engine model version을 담는다. 기존 AccountingBoundary가 효과 그룹에 결속한다.
- 새 영구 저장 경로·writer·raw bookTicker/depth/trade archive·매 tick full-state append는 없다. Tape 30일/Z2 9GB, 사건 슬라이스 Z4 3GB, ledger 영구/1GB 경보/16KiB 초과 CAS 계약을 바꾸지 않았다.
- 실시간 Tape encoder의 소비 R7 전달은 I34-b 인계다. 이번 시험은 메모리 Tape + 격리 production SQLite/CAS이며 운영 data를 읽거나 복사하지 않았다.

## 인수 경계
- 모든 정상 거래 시험은 F-1의 1120일 합성 history→실제 map/LSM/trend/readiness를 사용한다. 초기 주문·캠페인·recipe 주입·restore_state는 없다.
- a: 실제 신규 주문을 게시한 뒤 두 닫힌 1m 소비 창에서 각각 QUEUE partial와 잔량 완료. 하나의 barrier에 두 창이 도착하며 각 창의 native fill timestamp/수량/원장 신원은 분리된다.
- b: 별도 barrier 부분체결 뒤 잔량 취소 1회, 원래 reservation 정산, 실제 부분 재고의 보호·reduce-only·SL no-retreat를 대조한다.
- c: A 부분체결 잔량을 가진 상태에서 A→B activation. A pin/R0/recipe/보호 유지, 잔량 취소 1회, B generation 1 판단을 실제 원장과 대조한다.
- 중요: 기존 첫-fill ProtectionDebt 관리가 같은 step에서 재무장과 잔량 CancelPending을 요청한다. b/c/f는 이 실제 상태를 인수하며 swap/kill이 최초 취소 원인이었다고 주장하지 않는다.
- a의 두 소비 창 완료는 이 기존 보호 규칙을 바꾸지 않는다. 별도 barrier 간 PARTIAL 잔량을 계속 WORKING으로 유지하는 관리 정책은 구현하지 않았다.
- d: Book/L2와 trade의 receipt 변경 중복, conflict, 과거 ID, gap→recovering→baseline, stale, future, overflow를 real Kernel+SQLite에서 capability 전이와 효과 0으로 확인한다.
- e: NEW 주문 전에 관측한 큰 체결량은 이후 through bar에서도 ahead/체결을 전진시키지 않는다. 미래 trade는 Degraded이며 신규 주문 체결에 들어가지 않는다. 미사용 L2 결손과 선택 top-only를 구별한다.
- f: 부분체결/취소대기 E 경계를 genesis+Tape로 복구해 confirmation/chain/decision/native prefix가 같음을 확인한다. 같은 barrier 중복 거부, 최종 fill 중복 0. I44 full-state/suffix 인수가 아니다.
- `order_source.rs`/`native_fills.rs`의 엄격 증가 fill 시각과 기존 소비 cursor 계약을 유지한다. 주문별 닫힌 1m 소비 창당 native fill은 하나다.

## 바꾼 파일
- runtime 신규 `replay/market_input{.rs,/state.rs,/reading.rs}`, `kernel/market.rs`: 입력 계약·bounded admission/PIT reading·소비 증거.
- runtime `kernel/{event,mod,symbol,protection}.rs`, `campaign/effects/{orders,mod}.rs`, `entry/{trigger,pyramid}.rs`, `manage/{facts,input,checkpoint}.rs`: 정규 주문·비용·감축 경로 연결.
- runtime `replay/{mod,driver,kernel_identity,kernel_run}.rs`, `driver/step.rs`, `config/ablation/policy_set.rs`: 동일 reading, 정책 identity, v46.
- shadow `arms.rs`, `limit_policy.rs`: strict serde evidence, queue 무효화와 resting-time 조회. 기존 print/through 수량 산식은 변경하지 않았다.
- 신규 runtime 시험 `kernel_book_partial.rs`, `kernel_market_input.rs`, `kernel_market_timing.rs`, `book_partial_fixture/mod.rs`; shadow `shadow_fills/queue_recovery.rs`와 대상 등록.
- `bundle_cli.rs`, 새 A/B 0.38.0 TOML/IR/manifest, runtime 최신 package pins, i47 fingerprint의 kernel.v45 8문자열만 v46.
- 기존 500줄 초과: kernel mod 571→582, protection 631→641, symbol 644→663, driver 511→515, kernel_run 680, strategy_registry 시험 604, shadow_fills 시험 682→684. orders는 479→507로 경고선을 넘는다.
- 신규 production/test 파일은 500줄 미만. 신규 60줄 초과: market state apply 76줄, lifecycle 시험 190줄, settlement 검증 63줄, 입력 상태 시험 137줄, PIT 시험 115줄. 관련 없는 대규모 분해는 하지 않았다.

## 실행 명령·결과
- 모든 cargo 직전에 지정 Get-Counter를 실행했다. 확인한 실행 직전 여유 메모리는 모두 2500MB 이상; 단일 cargo, -j 1, --locked --offline, --target-dir C:/pt/target_wt, test-threads=2, TEMP/TMP=worktree scratch.
- 중간 실패: 부분체결 뒤의 실제 CancelPending을 PARTIAL enum만으로 찾던 시험이 두 번 실패했다. 진단에서 QUEUE 부분체결 자체와 ProtectionDebt 취소를 확인하고 인수 관측점을 수정했다. 안전/관리 gate를 약화하지 않았다.
- 입력 상태 시험의 stale 사례는 이전 revision 시간도 함께 넣어 OutOfOrder였다. 입력 없이 시간이 지난 경우로 분리한 재실행은 통과했다.
- 아래 `C`는 `--manifest-path rust/Cargo.toml --locked --offline --target-dir C:/pt/target_wt -j 1`의 표기 축약이며, `T`는 `-- --test-threads=2`다.
- 실행 직전 메모리 명령: `powershell -NoProfile -Command "(Get-Counter '\Memory\Available MBytes').CounterSamples[0].CookedValue"`.
- 신규 인수: `cargo test C -p crypto-runtime --test kernel_book_partial --test kernel_market_input T`. partial 대상 통과, input 대상은 아래 stale fixture 수정 뒤 통과.
- 지정 회귀: `cargo test C -p crypto-runtime --no-fail-fast --test kernel_market_input --test kernel_market_timing --test kernel_first_trade --test native_fill_booking --test terminal_order_source --test kernel_single_ledger --test package_binding --test strategy_registry --test kernel_reuse --test kernel_pyramid --test kernel_manage_facts T` → exit 0. `package_binding`이 `package_programs/*`를 포함한다.
- 최종 source 선택/dedup 보강 뒤: `cargo test C -p crypto-runtime --test kernel_market_input --test kernel_market_timing T` → exit 0.
- shadow: `cargo test C -p crypto-shadow --test shadow_fills --test effect_gate T` → exit 0.

| 대상 | 실제 요약 줄 |
|---|---|
| kernel_book_partial | `test result: ok. 4 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 201.18s` |
| kernel_market_input 최종 | `test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.03s` |
| kernel_market_timing 최종 | `test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 130.22s` |
| kernel_first_trade | `test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 105.39s` |
| kernel_manage_facts | `test result: ok. 4 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.21s` |
| kernel_pyramid | `test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.57s` |
| kernel_reuse | `test result: ok. 5 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 14.27s` |
| kernel_single_ledger | `test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.16s` |
| native_fill_booking | `test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.05s` |
| package_binding | `test result: ok. 41 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 320.72s` |
| strategy_registry | `test result: ok. 6 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 5.07s` |
| terminal_order_source | `test result: ok. 14 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 1.04s` |
| effect_gate | `test result: ok. 5 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s` |
| shadow_fills | `test result: ok. 16 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s` |

- 초기 단일 lifecycle 시험 두 실행의 실제 실패 요약: `test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 2 filtered out; finished in 69.66s` / `test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 2 filtered out; finished in 78.38s`.
- stale fixture 수정 전: `test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s`. 회귀 묶음의 timing 첫 통과: `test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 104.54s`.
- bundle: `cargo run C -p crypto-runtime --bin crypto-runtime -- bundle compile --root strategies` → exit 0, 새 2개 작성/기존 74개 unchanged. ``Finished `dev` profile [unoptimized + debuginfo] target(s) in 1m 16s``.
- verify: `C:/pt/target_wt/debug/crypto-runtime.exe bundle verify --root strategies` → exit 0, 실제 `status=match` 76행. 새 패키지 실제 행:
  `package=strategies\packages\REFERENCE_A\0.38.0 fingerprint=68f350f4438272b2c8d802f2e1ae31f613df7bacb2abf92ba4568e90ddcd741d status=match`
  `package=strategies\packages\REFERENCE_B\0.38.0 fingerprint=dd17ea5dbf7e4a12acb6a6074af61bc80c37ddaca7020f30f8b76f9123d04a0f status=match`
- 요청 clippy: `cargo clippy C -p crypto-runtime -p crypto-shadow -p crypto-domain -p crypto-scenario -p crypto-campaign --all-targets -- -D warnings` → exit 101: ``error[E0063]: missing field `created_by` in initializer of `crypto_scenario::book::CardContext<'_>` `` (`crypto-scenario/tests/book_trigger_adapter.rs:168`). 해당 시험과 `book/view.rs` 모두 HEAD와 같으며 수정 금지 범위다.
- 수정 소유 범위: `cargo clippy C -p crypto-runtime -p crypto-shadow -p crypto-domain -p crypto-campaign --all-targets -- -D warnings` → exit 0, ``Finished `dev` profile [unoptimized + debuginfo] target(s) in 17.31s``.
- scenario production: `cargo clippy C -p crypto-scenario --lib -- -D warnings` → exit 0, ``Finished `dev` profile [unoptimized + debuginfo] target(s) in 10.75s``.
- fmt: `CARGO_TARGET_DIR=C:/pt/target_wt`, `CARGO_BUILD_JOBS=1` 설정 후 `cargo fmt --manifest-path rust/Cargo.toml -p crypto-runtime -p crypto-shadow -- --check` → exit 1. HEAD와 같은 runtime `src/bin/crypto-runtime.rs`, `src/config/ablation/grid.rs`, `src/replay/kernel_input_identity.rs`, `tests/r07a_grid.rs`만 차이. 관계없는 포맷 수정은 하지 않았다.
- 변경/신규 Rust 전부 `rustfmt --check --edition 2024 --config skip_children=true <paths>` → exit 0 (`owned Rust formatting: PASS`).
- `python -B scripts/diagnostics/safety_invariant_check.py --skip-env-keys --paths <변경/신규 Rust>` → `safety invariant check: PASS`. 비밀 파일을 읽지 않기 위해 env-key scan만 제외했다.
- `git -c core.safecrlf=false diff --check` → exit 0. 제외 파일·기존 package 불변·active=[]·i47의 8개 engine 문자열만 변경 검사 → `ownership/package immutability/i47 eight-string checks: PASS`.

## 남은 위험·I44/golden 인계·정리
- **기능 연결 관문이며 ② 전체 인수·경제성·승격 인수가 아니다.** 실시간 수집/REST poll/WS/운영 기동은 I34-b이고 이번 범위에서 실행하지 않았다.
- 저장·freshness 초기 cap의 실측 sizing/공급 품질 검증은 남아 있다. 실제 장애/호가 환경의 경제적 체결 정확도는 합성 시험으로 입증하지 않는다.
- I44: 최신 book/source 종류, cursor/dedup 창, 미소비 trade/spread 창, consumed_through, queue Broken/누계/resting_since, R7 digest와 기존 E physical seq/chain/native prefix를 owner state로 보존해야 한다.
- golden 워커: v46/.38 의미와 Book rank 유지, optional BOOK mask/cost 변화, consumed-input P1 행, 기존 partial ProtectionDebt cancellation 경계를 반영한다. 지정 제외 파일/golden fixture를 수정하지 않았다.
- lead는 F-1 main-tree review fixes와 3-way 병합·외부 검수·최종 gate/commit을 담당한다. 이 worktree에서 commit/push/stash/reset/branch/index 변경 없음.
- 정리 차단: 소유 `.scratch_i43f2`의 절대 경로·하위 경로·reparse point 부재를 확인한 PowerShell 개별 파일 삭제가 자동 승인 검토에서 `blocked by policy`로 거절됐다(추가 사유 없음, 명령 미실행). 우회하지 않았다. scratch 20파일/4하위폴더/152,628바이트 유지, 확보 용량 0바이트. lead 정리 대상이다.
- worktree와 `C:/pt/target_wt`는 명시 지시대로 보존했다. 어떤 target도 삭제하지 않았다.
