# 2026-10-04 I43 C — 기정산 funding 보정

## 목표와 범위
- B1 최초 선택과 B2 검증 native 원본을 기존 회계 경로에서 연결해 경제 시각별 노출의 전액 차이만 append한다.
- 작업 트리 = `C:/pt/wt_i43c`, 시작 HEAD `02fe3cd6`. 커밋·push·운영 데이터·네트워크·봇 기동 없음.
- 상태: 대표님 재개 승인과 lead의 변경 가설에 따라 검수 반영 2 구현과 지정 runtime/campaign 테스트·clippy·변경 파일 포맷·안전 검증을 완료했다. 통합 gate·커밋은 lead 소관이다.

## 바꾼 파일·계약
- campaign `accounting/{mod,inventory,funding}.rs`, `reservation/mod.rs`: 원래 funding entry 유지, 보정 전액/차이 기록, 정산 신원별 실제 지급 비용만 정합.
- 전액에 지급 ceil/수취 floor 적용 후 직전 기장 전액과의 차이만 append한다. 누적 delta는 보정 전액−최초 전액이다. 비용 delta는 정산별 `max(새 전액,0)−max(직전 전액,0)`이며 수취로 다른 비용을 상쇄하지 않는다.
- runtime `kernel/funding.rs`, `funding/{history,correction}.rs`, `campaign/booking.rs`, `native_fills.rs`, `protection.rs`: 동일 증가/감축 기장 경로에서 원래 선택으로 보정.
- runtime `kernel/{mod,state,payload}.rs`, domain `transition.rs`, store `ledger/lane.rs`: 보정과 명시 보류를 기존 P1 원장에 기록하고 summary에 연결.
- 원천·재고 메모리 보존은 기존 protection.max_backlog_minutes(기본 1440)의 구간을 사용한다. 구간 밖 원본은 추측하지 않는다.
- 보존 floor 이전/원래 가격·선택 결손이면 캠페인별 FundingReconciliationHeld를 한 번 기록한다. 미확정 native 체결·비용·cursor·정산·종료는 보류하고 기장된 재고의 보호·감축 및 P0 처리는 계속한다.
- 원래 funding/terminal/release 행 수정 없음. CLOSED 총액에는 새 funding 차이만 추가한다.
- 엔진 v41→v42, archive v41 보존, REFERENCE_A/B 0.34.0 신규 및 runtime 최신 pin 갱신. registry initial.active=[]로 버전 pin 없음; 256 상한 유지.
- 시험: accounting_inventory의 funding 하위 모듈, kernel_funding_correction 신규, native_fill_booking 및 terminal_order_source/closed 보강.
- 기존 watermark만 있는 funding 거부 사례는 원본 결손의 recorded hold 계약으로 갱신했다. 잘못된 source의 일반 거부는 상태·chain 불변이다.

## 최초 전달의 검증
- 모든 cargo 직전에 `powershell -NoProfile -Command "[math]::Round((Get-CimInstance Win32_OperatingSystem).FreePhysicalMemory/1MB,1)"` 실행, 6.7~8.6GB 확인. 빌드/검사는 모두 `-j 1`, 동시 cargo 0, 테스트는 `--test-threads=2`였다.
- 아래 명령의 `<target>`은 `C:/Users/ddolm/orca/crypto/rust/target`이다. TEMP/TMP는 소유 worktree scratch로 지정했다.
- `cargo test --manifest-path rust/Cargo.toml --locked --offline --release --target-dir <target> -p crypto-runtime -j 1 --test kernel_funding --test kernel_funding_source --test native_fill_booking --test terminal_order_source --test kernel_funding_correction -- --test-threads=2`
  - 첫 빌드 exit 101: ``error[E0369]: binary operation `==` cannot be applied to type `crypto_runtime::kernel::terminal_source::TerminalOrderSource` ``. 새 CLOSED 테스트의 직접 비교를 전체 직렬화 값 비교로 수정했다. 회계/안전 계약 변경 없음.
  - 재실행 exit 0: 아래는 kernel_funding / kernel_funding_correction / kernel_funding_source / native_fill_booking / terminal_order_source 순서의 원문이다.
```text
test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s
test result: ok. 3 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.08s
test result: ok. 7 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.03s
test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.02s
test result: ok. 11 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.27s
```
- `cargo test --manifest-path rust/Cargo.toml --locked --offline --release --target-dir <target> -p crypto-campaign -j 1 --test accounting_identity --test accounting_inventory -- --test-threads=2` exit 0. 순서대로:
```text
test result: ok. 10 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s
test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
```
- `cargo clippy --manifest-path rust/Cargo.toml --locked --offline --target-dir <target> -p crypto-runtime -p crypto-campaign -j 1 --all-targets -- -D warnings` exit 0.
```text
    Finished `dev` profile [unoptimized + debuginfo] target(s) in 36.61s
```
- 위 runtime 빌드가 만든 fresh `<target>/release/crypto-runtime.exe bundle compile --root strategies`, 이어 `bundle verify --root strategies` 실행. stdout에서 집계한 실행 요약:
```text
bundle compile exit=0; written=2; unchanged=66
bundle verify exit=0; match=68; mismatch=0
```
- `git diff --stat -- strategies/packages` 출력 없음. `git status --short --untracked-files=all -- strategies/packages`는 신규 A/B 0.34.0의 TOML/IR/manifest 6파일만 표시한다. 과거 버전 수정 0.
- `cargo fmt --manifest-path rust/Cargo.toml -p crypto-runtime -p crypto-campaign -p crypto-domain -p crypto-store -- --check` exit 1. fmt는 `--target-dir`를 지원하지 않아 `CARGO_TARGET_DIR=<target>`를 지정했다.
  - 기존 6파일 차이: runtime `src/bin/crypto-runtime.rs`, `src/config/ablation/{grid,hash,mod}.rs`, `src/replay/kernel_input_identity.rs`, `tests/r07a_grid.rs`. 이 경로의 `git diff --quiet HEAD -- ...` exit 0을 확인했으며 수정하지 않았다.
  - `rustfmt --edition 2024 --config skip_children=true --check <변경/신규 Rust 28파일>` → `changed Rust rustfmt exit=0; files=28`.
- `python scripts/diagnostics/safety_invariant_check.py --skip-env-keys --paths <변경/신규 production Rust>` → `safety invariant check: PASS` (환경 비밀 키 조회 제외, kill wiring 포함).
- `git diff --check` exit 0. runtime 최신 0.33.0 pin 잔여 없음; scenario 고정 package/engine 짝은 수정하지 않았다. 추가 package_binding 실행·전체 회귀는 미실행이다.

## 최초 전달의 인수 경계 / 아직 아닌 경계
- long/short·양/음 rate의 전액 반올림과 delta 차이, 반복 무효과, 정산 전/동시/후 체결, 0→양수, 늦은 stop/부분 감축과 실제 지급 환급을 확인했다.
- 실제 Kernel/격리 SQLite에서 원래 선택·funding/terminal/release payload 보존과 chain 검증, CLOSED 정상 funding·보정의 closed delta 1회, CLOSED 변조/foreign/future/초과 suffix 거부와 상태/cursor/chain 불변을 확인했다.
- floor/가격 결손 및 최초 선택 원본 결손에서는 recorded hold 1회, 미확정 재고·비용·cursor·종료 전진 0을 확인했다.
- D orphan/보호전용 복구, E writer 부분확정·복구 단일 경계, F readiness/첫 정상 거래는 이번 범위가 아니다.
- PACKAGE_PROGRAMS_UNBOUND·기존 kill/심볼/승인/reduce-only/no-retreat guard 유지. 알려진 F red는 변경·실행하지 않는다.

## 남은 위험·D 인계
- C의 보류는 캠페인별 영구 유지한다. 기장된 재고의 보호·감축은 계속한다. 미기장 native suffix의 보호전용 takeover, 보류 시작 이후 전체 funding의 원본 재구성·정합 및 해제는 D/E에 인계한다.
- 보존 floor 이전 영속 원본 구간의 자동 로딩/재구성, full-state/suffix 복구와 상주 source 전달은 미구현 범위로 남긴다.
- 같은 step의 P0/P1 부분 commit과 writer lag의 전체 인수는 E 소관이며 이번 보정 인수로 대체하지 않는다.
- 새 보정 row와 cursor를 포함한 장애/복구 조합 전체를 이번 테스트로 인수했다고 주장하지 않는다. 기존 hard writer failure 시험은 통과했다.
- 최초 구현의 500줄 경고선 신규 초과: `reservation/mod.rs` 500→526, `campaign/booking.rs` 491→540, `terminal_order_source/closed.rs` 326→534. 검수 반영 2 후 booking 580·closed 시험 571·kernel/mod 554·protection 583줄; effects/orders 505→512도 기존 초과이다. 신규 held.rs는 508줄로 500줄 경고선을 넘으며 함수 60줄 초과도 유지된다. 회계 funding과 새 과거 stop 시험만 별도 파일로 분리했다.

## 정리
- 공유 target 하나만 사용하고 삭제하지 않는다. 임시 로그·TempDir는 worktree의 `pipeline/results/.scratch_i43c` 아래에만 생성한다.
- 최초 전달의 로그 정리는 자동 승인 검토의 `blocked by policy` 거부로 lead에 인계했으며, 이번 검수 시작 시 해당 scratch가 이미 제거된 것을 확인했다. 공유 target·lead 소유 worktree는 보존한다.

## 검수 반영
- finding: 전역 funding_hold가 모든 step/P0/보호를 거부했다. CampaignId map으로 분리하고 증가 gate에 FUNDING_RECONCILIATION_HELD 사유를 연결했다. hold 1행, native/cost/cursor/정산/terminal 동결, 타 심볼 보호를 검증하도록 보강했다.
- 변경 경로: kernel {mod,state,funding,native_fills,protection}.rs, funding/correction.rs, campaign {mod,booking,effects/orders,entry/approve}.rs; 기존 hold 시험 3파일과 신규 kernel_funding_correction/held{.rs,/historical_stop.rs}.
- 이전 검수에서 map_entry·모듈 path·wire campaign id·과거 bar 재전달 fixture 오류를 수정했다. 마지막 runtime 명령은 위 5대상과 같으며 exit 101, 원문:
```text
test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
test result: FAILED. 5 passed; 2 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.10s
```
- known reduce 누락이 두 실행에 남아 AGENTS §10에 따라 중단했고, emergency filled_at도 bar open/decision close 차이로 실패했다. 당시 source/native/terminal/campaign 재검증은 미실행이었다.
- 이전 검수 clippy는 위 명령 exit 0: ``    Finished `dev` profile [unoptimized + debuginfo] target(s) in 2.26s``. changed Rust rustfmt exit=0; files=15 / safety invariant check: PASS.
- 대표님 승인과 lead의 2026-10-04 결정으로 중단 조건을 해제하고 아래 변경 가설로 재개했다. v42/REFERENCE 0.34.0은 같은 미커밋 C에서 유지한다.

## 검수 반영 2
- Decision 1: prepare 성공 후 held campaign이면 correction source를 빈 목록으로 넘긴다. known reduce의 재고·실현손익·실제 수수료는 기장하고 funding delta는 보류한다. 원본 결손인 과거 fill은 보류를 기록하고 기존 현재 emergency gate로 감축한다.
- stop 사전 검사 결과를 book_prepared_reduce_fill로 그대로 전달한다. 재검사 뒤 prepared stop became unbookable 오류는 제거했으며 다른 genuine 오류는 그대로 반환한다. 미기장 suffix·증가·cursor·정산 posting·terminal/release는 계속 동결된다.
- 이번 수정 파일: kernel/funding/correction.rs, campaign/booking.rs, protection.rs, tests/kernel_funding_correction/held.rs 및 held/historical_stop.rs; 본 문서.
- select_live_orders는 증가/stage용 state.orders만 동결한다(`rust/crypto-runtime/src/kernel/protection.rs:114`). 같은 심볼 모든 캠페인의 exits(:189), tactical(:237), stop(:341), emergency exits는 이 필터를 거치지 않는다.
- Decision 2 = 기존 다음 봉 체결 계약. `rust/crypto-runtime/src/kernel/campaign/effects/mod.rs:119`는 주문 created_at=decision_at, `rust/crypto-runtime/src/kernel/protection.rs:201`은 bar.open_time>=created_at만 허용, `rust/crypto-shadow/src/fills.rs:378`은 open∓slip·:379는 filled_at=open_time이다.
- `rust/crypto-runtime/src/kernel/mod.rs:386`의 체결은 :409의 현재 봉 시나리오 적용 및 :417의 신규 효과 생성보다 먼저다. slip은 `rust/crypto-runtime/src/replay/driver/kernel_api.rs:120`의 직전 확정봉 비용 입력이다. ARCHITECTURE.md:588의 ③보호→④봉→⑨관리→⑩효과 순서와 일치하며 exact market 체결 시각은 protection.rs:4의 구현 계약에 명시되어 있다.
- 해당 시험은 8분 결정으로 주문을 만들고 다음 [8,9)분 봉의 시가로 체결한다. 따라서 filled_at=1719792480000000(8분), 보고 decision_at=1719792540000000(9분)이 맞다. 같은 봉 종가 결정의 소급 체결 결함이 아니므로 실행 코드 유지, 테스트 기대값과 주문 생성≤봉 시가<보고 시각 및 시가−1tick 가격 검증을 수정했다.
- 기존 operator_kill_and_clear 시험이 같은 step 정산 S와 그 이전 경제 시각의 known reduce를 포함한다. 원래 funding/보정 행 유지·실제 fee/PnL·qty clamp·SL no-retreat·종료 보류·cursor 0·hold 1행·KILL/CLEAR를 보강했으며 중복 시험은 추가하지 않았다.
- historical_stop은 원본 존재 시 과거 known stop을 기장하고 funding만 보류, 원본 결손 시 과거 fill/book을 보존하고 다음 봉 현재 emergency 감축을 검증한다. 두 경로 모두 SQLite hold 1행/chain·미소비 cursor·보정 0을 대조한다.
- 모든 cargo 직전 RAM 측정, 6GB 미만이면 5분 이상 대기, 이후 -j 1·공유 target·단일 cargo·tests threads=2를 유지한다. 이번 0.8GB→5분 후4.4GB→추가5분 후10.3GB 확인 뒤 clippy, runtime 직전8.5GB, campaign 직전9.0GB 확인 뒤 테스트를 실행했다. lead 프로세스/target에는 조작하지 않았다.
- clippy(위와 동일 명령) exit 0, 원문:
```text
    Finished `dev` profile [unoptimized + debuginfo] target(s) in 15.72s
```
- runtime 명령(위와 동일 5대상, held/historical_stop 포함) exit 0. build 16m 48s; kernel_funding / kernel_funding_correction / kernel_funding_source / native_fill_booking / terminal_order_source 순서의 원문:
```text
test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s
test result: ok. 7 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.12s
test result: ok. 7 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.04s
test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.02s
test result: ok. 11 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.25s
```
- campaign 명령(위와 동일 accounting_identity/accounting_inventory) exit 0. 원문:
```text
test result: ok. 10 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s
test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s
```
- staged+unstaged+신규 Rust 전체에 `rustfmt --edition 2024 --config skip_children=true --check <paths>` 실행: `changed Rust rustfmt exit=0; files=33`.
- `python scripts/diagnostics/safety_invariant_check.py --skip-env-keys --paths <변경 production Rust 20파일>` → `safety invariant check: PASS` / `safety changed production files=20; exit=0`.
- `git diff HEAD --check` 및 unstaged check exit 0. `git diff --cached --check` exit 2는 lead가 staged한 본 문서 기존 EOF blank line(:72) 경고이며 최종 worktree에는 없고 index는 변경하지 않았다.
- 최종 정리: 소유 scratch 절대 경로와 로그 11파일/15,415 B·TempDir 잔여 0을 확인했다. native PowerShell Remove-Item 삭제는 자동 승인 검토가 `blocked by policy`로 거부하여 우회하지 않고 보존/lead 인계했다. 확보 용량 0 B; 공유 target·worktree·index는 유지했다.

## lead 병합·검증 (2026-10-04, 본 트리)
- 병합: 1차분은 07:33 `git apply --3way`로 본 트리(`ae32234c` 위)에 스테이징돼 있었고, 검수 반영 1·2는 worktree 임시 index로 만든 tree 차이(T1 `cd76d2c0` → T2 `9aaa7fef`, 16파일 +1034/−100)를 `git apply --3way`로 적용 — 충돌 0(신규 시험 2파일은 직접 생성). 검수 반영 1(2차)은 `codex exec resume`에 `-m`이 빠져 config 기본 `gpt-6.1-sol`로 돌았고(로그 머리 `model:`), 검수 반영 2(3차)는 `-m gpt-6-astra`를 명시했다.
- lead 코드 대조: `FundingHold` 생성은 `prepare_inventory_change` 한 곳, 기록은 `assess_inventory_change`→`record_hold`만. `book_stage_fill`의 `prepare…?`는 `can_book_recorded_stage_fills` 사전 판정 뒤에만 도달. `prepared stop became unbookable` 제거(사전 판정 sources를 그대로 기장). `select_live_orders` 심볼 동결은 stage(증가) 주문만.
- 독립 검수 2회차(opencode muse xhigh, 결함 해소만 좁게, 읽기 전용): 6항목 모두 No finding — step 밖 `Err(FundingHold)` 경로 없음, 보류 중 P0·보호·감축·emergency 지속(known reduce 보정 0·보류 행 1), 동결은 stage만, 원본 결손 과거 stop 보존→다음 봉 emergency 감축, 보류 캠페인 정산 제외·같은 심볼 타 캠페인 정상, 시험이 실제 Kernel+격리 SQLite 경로.
- 빌드 산출물 충돌(발견): worktree와 본 트리가 `rust/target`을 공유하면 같은 feature 조합에서 산출물명이 같아 cargo가 상대 트리 빌드를 fresh로 재사용한다. 11:39 본 트리 lake 회귀가 worktree lib(I47ⓑ 없음)에 링크돼 `unresolved import replay::context::cot_ctx`로 5초 만에 실패(시험 실패 아님). 본 트리 검증 전 workspace 크레이트 루트를 touch해 강제 재빌드했고 `Compiling crypto-*` 경로가 전부 `C:\Users\ddolm\orca\crypto\rust\…`인 것을 확인했다. 다음 작업자부터 전용 target `C:/pt/target_wt`(3rd-party 시드 사본, 레인 종료 시 삭제).
- 본 트리 실행(release, `-j 1`, `--test-threads=2`, 26대상 1회 호출; 1차는 다른 세션 stockbot 빌드와 겹친 메모리 고갈로 `terminal_order_source` 링크가 `link.exe 0xc0000142`로 실패 → 대표님 지시로 재실행 15m55s): accounting_identity 10 · accounting_inventory 8 · manage_grammar 18 · promotion 7 · contracts_market 12 · ablation_arms 7 · bundle_cli 3 · i47_context 5 · i47_identity 4 · kernel_funding 8 · kernel_funding_correction 7 · kernel_funding_source 7 · kernel_reuse 5 · native_fill_booking 1 · package_binding 39 · strategy_registry 6 · terminal_order_source 11 · i47_axes 4 · i47_record_only 1 · scenario_book 23 · no_private_capability 7 · lake 56 passed.
- 실패(원래 있던 것, C·I47ⓑ 무관): ① `golden_decision_tape` 2 = `FingerprintBumped`(entry 마지막 재고정 engine v8 2026-09-29, STATUS "I39 golden 재동결 미실행"); actual 전이 btc_2026_08 3400→3367 · fx0918b 73→46. ② 운영 lake 카드 근거 회귀 `context_layer` 2 · `macro_context` 2 · `options_cross_venue_context` 1 = "no <근거> item reached a card: {}". 원인: `config/v3/strategy_registry.v1.toml` `[initial] active = []`(첫 커밋 `bbd1bfcc`부터) → `strategy_registry/cards.rs:108`이 빈 패키지 선택을 반환해 카드가 생성되지 않음. 이전 커밋 빌드 재현은 하지 않았고 코드·설정 근거로 판정했다. 둘 다 F(활성 패키지·readiness·첫 정상 거래) 인수 조건으로 이관(golden 재고정 사유 v9→vF 포함).
- `bundle verify --root strategies`(본 트리 release 바이너리, 12:56 빌드): 68 match · 0 mismatch, exit 0.
- 남은 것: D(보호전용 인계·보류 해제) → E(단일 원장·장애) → F. I47 운영 lake 근거 확인(재생 B)은 활성 패키지가 있는 레지스트리에서만 카드에 닿는다.
