# 2026-10-04 I43 D — 보호전용 인계 구현·검증

## 목표·결과
- 시작 HEAD `34bb3bbbea83211322bfd4d7c6c04a9367462352`. 아래 lead 계약에 따라 D 구현을 작업 트리에 반영했다. commit 없음.
- terminal/closed/orphan/held suffix를 같은 native consumer→booking→공통 reduce-only 경로로 연결했다. 원래 pin·R0·마지막 SL·최초 release를 보존하고 실제 잔량의 R_filled/debt/margin claim을 기장한다.
- 미결 심볼 양방향 증가를 `TERMINAL_SOURCE_PENDING`으로 막는다. 명시 takeover/hold/net-exit/release 상태·효과를 사용하며 P0와 알려진 재고 보호·감축은 계속한다.
- 반대 기장 재고는 기존 shadow 판정을 공유한다. hold 1회와 net 제한 exit 1개; 게시 불가 시 net 방향 stop만 허용한다. 가상 상계·새 승인·새 executor 없음.
- 검증한 immutable fill/최초 정산 interval을 다음 step에서 대조해 deferred funding 전액 차이를 1회 append한 뒤 해당 hold를 해제한다. 해제된 캠페인의 stage만 취소한다. 다른 캠페인 주문은 보존하며 심볼 hold/pending이 모두 없어지면 정상 gate로 재개한다.
- engine v43 / REFERENCE_A·B 0.35.0 compile·verify 완료. i47 OFF는 engine 문자열 8개만 변경했고 실행 검사도 통과했다.

## 바꾼 파일
- runtime kernel: `takeover.rs`, `native_fills.rs`, `protection.rs`, `state.rs`, `payload.rs`, `mod.rs`, `terminal_source/{mod,restore,orphan}.rs`.
- runtime campaign: `booking.rs`, `mod.rs`, `effects/{mod,orders}.rs`, `entry/approve.rs`, `manage/{mod,changes,thesis}.rs`; funding: `funding.rs`, `funding/{correction,history,release}.rs`.
- campaign `accounting/{mod,book,reconstruction}.rs`, `reservation/settlement.rs`; shadow `effect_gate.rs`; domain `transition.rs`; store `ledger/lane.rs`.
- runtime tests: `terminal_order_source*`, `kernel_funding_correction*`, `native_fill_booking.rs`; 최신 package pin `kernel_reuse/package_binding/package_programs/strategy_registry`, i47 fixture·시험.
- runtime `replay/kernel_run.rs`, `bundle_cli.rs`; 신규 `strategies/packages/REFERENCE_{A,B}/0.35.0/{bundle.toml,bundle.spkir.json,bundle_manifest.json}`; 이 보고서.
- registry는 버전 pin 없이 `initial.active=[]`, 상한 256이므로 설정 변경 없음. `git diff --stat -- strategies/packages` 출력 없음: 기존 버전 자산 수정 0.

## 실행 명령·결과
- 모든 cargo 직전 `powershell -NoProfile -Command "(Get-Counter '\Memory\Available MBytes').CounterSamples[0].CookedValue"` 확인. 새 규칙 이후 모두 2500MB 이상; -j 1·test-threads=2·자체 cargo 병렬 실행 0. 자원 오류 없음.
- 아래 `<C>`는 매번 실제 지정한 `--manifest-path rust/Cargo.toml --locked --offline --target-dir C:/pt/target_wt`이다. 시험 TEMP/TMP는 worktree 안 `.scratch_i43d`로 지정했다.
- `cargo run <C> -p crypto-runtime -j 1 --bin crypto-runtime -- bundle compile --root strategies`; `C:/pt/target_wt/debug/crypto-runtime.exe bundle verify --root strategies`:
  `bundle compile exit=0; written=2; unchanged=68`
  `bundle verify exit=0; match=70; mismatch=0`
- `cargo test <C> -p crypto-runtime -j 1 --test kernel_funding --test kernel_funding_source --test native_fill_booking --test terminal_order_source --test kernel_funding_correction -- --test-threads=2` 실행. 첫 실패 후 아래 영향 target을 수정·재실행했다.
- `cargo test <C> -p crypto-runtime -j 1 --no-fail-fast --test kernel_funding_source --test native_fill_booking --test terminal_order_source --test kernel_funding_correction -- --test-threads=2`; 최종에는 통과한 source를 제외한 세 target 재실행.
- kernel_funding: `test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.02s`
- kernel_funding_source: `test result: ok. 7 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.12s`
- 최종 `cargo test <C> -p crypto-runtime -j 1 --no-fail-fast --test native_fill_booking --test terminal_order_source --test kernel_funding_correction -- --test-threads=2`:
- kernel_funding_correction: `test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.19s`
- native_fill_booking: `test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.04s`
- terminal_order_source: `test result: ok. 14 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 1.24s`
- `cargo test <C> -p crypto-campaign -p crypto-shadow -j 1 --test accounting_identity --test accounting_inventory --test effect_gate -- --test-threads=2`:
- accounting_identity: `test result: ok. 10 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.06s`
- accounting_inventory: `test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s`
- effect_gate: `test result: ok. 5 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.00s`
- `cargo test <C> -p crypto-runtime -j 1 --no-fail-fast --test kernel_funding_correction --test i47_identity --test package_binding --test strategy_registry --test kernel_reuse -- --test-threads=2`:
- i47_identity: `test result: ok. 4 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.04s`
- kernel_funding_correction (최종 이전 release 대조): `test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.54s`
- kernel_reuse: `test result: ok. 5 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 19.71s`
- package_binding (package_programs 하위 모듈 포함): `test result: ok. 39 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 454.96s`
- strategy_registry: `test result: ok. 6 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 6.65s`
- `cargo clippy <C> -p crypto-runtime -p crypto-campaign -p crypto-shadow -p crypto-domain -p crypto-store -j 1 --all-targets -- -D warnings`: exit 0.
```text
    Finished `dev` profile [unoptimized + debuginfo] target(s) in 48.60s
```
- `CARGO_TARGET_DIR=C:/pt/target_wt`, `CARGO_BUILD_JOBS=1`; `cargo fmt --manifest-path rust/Cargo.toml -p crypto-campaign -p crypto-shadow -p crypto-domain -p crypto-store -- --check`: `cargo fmt campaign/shadow/domain/store --check exit=0`.
- 같은 환경 `cargo fmt --manifest-path rust/Cargo.toml -p crypto-runtime -- --check`: `cargo fmt runtime --check exit=1`. 기존 미수정 4파일: `src/bin/crypto-runtime.rs`, `src/config/ablation/grid.rs`, `src/replay/kernel_input_identity.rs`, `tests/r07a_grid.rs`. 이들 diff 0 확인; 범위 밖 포맷 수정 안 함.
- 변경 파일별 `rustfmt --edition 2024 --config skip_children=true --check <path>`: `changed Rust files rustfmt --check: PASS (48 files)`.
- `python -B scripts/diagnostics/safety_invariant_check.py --skip-env-keys --paths <변경 production Rust 파일>`: `safety invariant check: PASS`.
- `git -c core.safecrlf=false diff --check`: `git diff --check: PASS`. Cargo.lock·scenario 고정 버전 시험·golden entries 변경 0.

## 실행 중 실패·수정 근거
- 최초 새 효과 tuple payload가 원장 object 계약에 실패했다. 네 효과를 명명된 payload struct로 수정했다: `test result: FAILED. 1 passed; 7 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.14s`.
- 다음 실패는 release stage 취소 미완료와 기존 terminal/선택 관리 기대였다: `test result: FAILED. 7 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.41s` / `test result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.01s` / `test result: FAILED. 6 passed; 8 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.93s`.
- stage 취소를 원래 release/archive 공통 경로로 연결했다. 기존 native 시험의 선택 40% 감축을 D의 실제 전량 의무 감축으로, terminal 추가 tick 기대를 원래 native 상태 보존으로 갱신했다.
- writer 실패 시험은 더 이상 생성하지 않는 선택 ManageIntent 대신 실제 KillEntries→AuthorityChanged P0 보존을 검증한다. 미래·변조·target 초과·원래 승인·first release·writer 미확정 전진 0 guard는 유지했다.
- `--test package_programs`는 독립 target이 아니어서 ``error: no test target named `package_programs` in `crypto-runtime` package``; package_binding으로 수정해 통과했다.
- clippy 최초 `expect_used` 2곳·`collapsible_if` 1곳을 명시 부재 처리와 조건 정리로 수정했다. 그 뒤 clippy와 영향 세 target을 다시 통과했다.

## 인수한 경계 / 아직 아닌 경계
- 실제 Kernel+격리 SQLite 원장에서 orphan kill/비활성/A→B/frozen, 미결 양방향 증가 차단과 보호 지속, 반대 재고 단일 net exit/게시 불가 stop fallback, 원본 funding 검증 후 1회 release·stage 취소를 확인했다.
- closed/기정산 보정 hold·부분 감축·과거 stop 회귀로 실제 잔량만 감축, 미래 수량·보호선 사용 0, SL retreat 0, 중복 감축 0, 원본 행 불변을 확인했다.
- B2로 never-opened/unfilled orphan을 재구성한다. 이미 기장한 캠페인 전체가 사라졌거나 원본 fill allocation/정산 mark가 결손이면 명시 hold를 유지한다. 원본 없는 회계 확정은 인수하지 않았다.
- F readiness guard·알려진 red·golden 동결 갱신은 미수행. lead의 통합 gate·검수·merge·commit은 남아 있다.

## 남은 위험·다음 슬라이스 E 인계
- **lead item 4 유지:** 미소비 native 증거금은 기장 전 약 1 step 동안 계좌 전체 한도에 반영되지 않는다. 심볼 증가만 막으며 E/I44에서 강화한다.
- 반대 재고 상계분은 원래 A/B 장부에 남고 symbol hold를 유지한다. 가상 체결·PnL·수수료·funding 재귀속 없이 E/I44에 넘긴다.
- E의 단일 원장·부분 commit·writer lag·full-state/suffix 복구는 이번 완료 대상이 아니다. 새 takeover/hold/release 효과, immutable FillAccountingSource, 검증 through_seq 및 상태 digest를 인계한다.
- 크기 경고선: kernel booking 681, orders 522, mod 561, protection 631, state 519, replay kernel_run 680줄. 시험 공용 kernel_fixture 699, held 524, registry 543, terminal main 542/closed 578줄. 모두 800줄 미만; 긴 함수의 결합 경계를 검토했고 accounting 재구성·release·takeover는 별도 모듈로 분리했다.

## 정리·권한
- commit/push/stash/reset/branch·네트워크·운영 data·main tree·다른 worktree·봇 기동 없음. target 삭제/clean 없음.
- 이전 종료 시 작업 scratch `.scratch_i43d`의 자체 시험 임시물·로그 36개(230,005 bytes) 정리를 시도했으나 자동 승인 검토가 재귀 삭제를 `blocked by policy`로 거부했다. 우회하지 않고 보존했다(확보 용량 0, 정리 미완료). 지정 target `C:/pt/target_wt`도 보존한다.

## 검수 반영 (2026-10-04 21:1x lead 요청)
- lead 전달 검수: S0/S1 없음, S2·S3 수정 승인. 본 반영은 같은 미커밋 slice이며 engine v43 / REFERENCE 0.35.0 유지.
- S2: 심볼 단위 취소가 never-held B 주문까지 종료하던 오류를 고쳤다. `cancel_reconciled_orders`와 release의 미소비 receipt 검증을 해제 campaign_id로 한정했다. 다른 캠페인 주문은 수정하지 않고 정상 symbol gate에 맡긴다.
- S2 시험 1개 추가: `released_campaign_cancels_only_its_stage_and_preserves_never_held_same_symbol_order`. 실제 Kernel+SQLite에서 A stage cancel/archive 각 1회, B 주문 보존·B cancel/archive 0, FundingReconciliationReleased 1회를 확인했다. 기존 approved-order fixture에 campaign ID 인수만 추가해 재사용했다.
- S3: 제거된 exit/tactical 수를 기존 funnel의 `effect:OPPOSITE_NET_EXIT_SUPERSEDED`에 기록한다. protection 단계의 StepWork drops를 기존 campaign drops와 합쳐 기록하며 원래 감축 동작과 hold 1회 계약은 유지했다.
- S3 기존 `opposite_inventory_case`에 admitted exit·tactical을 복원했다. 두 게시/거부 변형에서 대체 2건 기록, 실제 net 감축·fallback 유지, 다음 step 중복 집계 0을 확인했다.
- 이번 수정 파일: runtime `kernel/{campaign/booking,funding/release,mod,takeover}.rs`, tests `kernel_fixture/mod.rs`, `kernel_funding_correction/release.rs`, `terminal_order_source/takeover.rs`, 이 보고서. 새 크기 경고 대상 공용 fixture 699줄(500 초과), kernel mod 561줄(800 미만).
- 매 cargo 직전 같은 Available MBytes 명령: test `3381`, clippy `2997`; 자체 cargo 병렬 0, 자원 오류/재시도 0. TEMP/TMP는 기존 `.scratch_i43d`.
- `cargo test <C> -p crypto-runtime -j 1 --no-fail-fast --test kernel_funding --test kernel_funding_source --test native_fill_booking --test terminal_order_source --test kernel_funding_correction -- --test-threads=2`: exit 0.
- kernel_funding: `test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.02s`
- kernel_funding_correction: `test result: ok. 9 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.78s`
- kernel_funding_source: `test result: ok. 7 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.21s`
- native_fill_booking: `test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.06s`
- terminal_order_source: `test result: ok. 14 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 2.07s`
- `cargo clippy <C> -p crypto-runtime -p crypto-campaign -p crypto-shadow -p crypto-domain -p crypto-store -j 1 --all-targets -- -D warnings`: exit 0.
```text
    Finished `dev` profile [unoptimized + debuginfo] target(s) in 16.08s
```
- 변경 파일별 `rustfmt --edition 2024 --config skip_children=true --check <path>`: `changed Rust files rustfmt --check: PASS (49 files)`.
- `python -B scripts/diagnostics/safety_invariant_check.py --skip-env-keys --paths <변경 production Rust 파일>`: `safety invariant check: PASS`.
- `git -c core.safecrlf=false diff --check`: `git diff --check: PASS`. 기존 runtime 전체 fmt 차이 4곳은 이전 기록 그대로이며 이번에는 요청한 변경 파일 검사만 실행했다.
- scratch는 lead 지시대로 삭제 시도 없이 보존한다. lead가 정리 예정. E/I44 인계 item 4와 단일 원장 경계는 그대로, commit 없음.

## lead 결정 (2026-10-04 19:3x) — 반대 방향 late-fill 계약
근거: STRATEGY D-27(섀도우 one-way, 심볼당 net 방향 ≤ 1, I8) · AGENTS §8(pending 중 같은 심볼 두 번째 주문 금지) · plan I44 "정합 전 신규 증가 0" · row D "실제 잔여만 reduce-only". 기존 계약의 일관 적용이며 새 매매 의미가 아니다(STRATEGY 수정 없음).

1. **원천 차단(주 경로).** 심볼 S가 다음 중 하나면 "종료 원본 미결"이다: (a) S의 terminal/orphan 보존 원본 중 `consumed_fills < fills.len()`인 것이 있음, (b) S에 C의 `funding_holds` 항목이 있음(보류된 suffix), (c) S의 복원이 거절/보류됨(현재 "orphan source needs protection-only reconstruction"). 미결인 동안 S의 **신규 위험 증가(방향 무관)**는 공통 증가 gate에서 사유 `TERMINAL_SOURCE_PENDING`으로 거부한다(`FUNDING_RECONCILIATION_HELD`처럼 funnel에 보이는 사유, step-level `Err` 금지). 보호·감축·P0는 계속한다. 이로써 반대 방향 B가 A의 미확인 체결 위에 열리는 경합은 구조적으로 생기지 않는다.
2. **늦게 확인된 잔여의 귀속(통상 경로).** A의 원래 pin·R0·마지막 보호선(B2 보존분)에 귀속한다. 확인된 수량만큼 R_filled가 늘고, 새 승인·새 예약 없음(최초 release된 grant는 release 유지). 잔여는 protection debt로 기장 시점부터 계좌/공유 노출에 포함되며, 실제 잔여만 reduce-only로 정리한다(SL no-retreat·중복 감축 0).
3. **안전망(1로 도달 불가해야 하는 상태).** 같은 심볼에 반대 방향 기장 재고가 감지되면: 보류 행을 1회 기록하고 S의 증가를 막는다. 같은 step에서 **|net|으로 clamp한 단일 net reduce-only exit 의도**가 보호 동작이며 캠페인별 stop을 대체한다(보호 공백 없음, intent 하나·중복 guard). net exit을 게시할 수 없으면(kill 래치·writer 장애 등) net 방향과 같은 캠페인의 stop만 계속하고, |net|을 늘리는 반대쪽 감축(예: B 숏의 buy-to-close)은 막는다 — 새 판정을 만들지 말고 `crypto-shadow/src/effect_gate.rs:237~258` `has_opposite_inventory` 판정을 재사용한다. A/B 상계분은 재분류·가상 상계 체결 없이 그대로 두고 E/I44 정합 대상으로 표시한다(PnL·수수료·funding 재귀속 없음).
4. **남는 위험(이번에 고치지 않음).** 규칙 1은 심볼만 막는다. 미소비 native 수량의 증거금은 기장 전(약 1 step)에는 계좌 전체 한도에 반영되지 않는다 — E/I44에서 강화. 보고서 남은 위험에 적는다.
5. 시험(가족당 1개, 실제 Kernel+격리 원장): 미결 원본이 있는 동안 반대·같은 방향 증가 모두 `TERMINAL_SOURCE_PENDING` 거부·보호 지속 / orphan late fill → A pin·R0·보호선 귀속 reduce-only 정리·새 승인 0 / 안전망: 주입한 반대 방향 재고에서 net exit 1개·반대쪽 증가성 감축 차단·보류 행 1회 / kill·frozen·A→B 교체 중에도 실제 잔여 reduce-only.

## lead 병합·검증 (2026-10-04 22시, 본 트리)
- 병합: worktree 임시 index로 만든 tree 차이를 `git apply --3way`로 2회 적용(1차 `34bb3bbb`→`dfab2d9b` 56파일, 검수 반영 `dfab2d9b`→`0053e536` 7파일) — 충돌 0.
- 독립 검수(opencode muse xhigh, 읽기 전용): S0·S1 0. S2 1 = `cancel_reconciled_orders`가 같은 심볼의 보류된 적 없는 다른 캠페인 stage까지 취소 → 해제 캠페인만 취소로 수정·시험 1 추가. S3 1 = net exit이 대체한 exit/tactical 사유 미기록 → funnel `effect:OPPOSITE_NET_EXIT_SUPERSEDED` 기록. 항목 1~8(step 밖 Err 없음·`TERMINAL_SOURCE_PENDING`·원래 pin/R0/SL 귀속·net 안전망·release 1회·PIT·구 시험 변경은 새 계약·v43/0.35.0) No finding.
- 본 트리 실행(재부팅 직후, release `-j 1` `--test-threads=2`, 27대상 26m15s): accounting_identity 10 · accounting_inventory 8 · manage_grammar 18 · promotion 7 · contracts_market 12 · ablation_arms 7 · bundle_cli 3 · i47_context 5 · i47_identity 4 · kernel_funding 8 · kernel_funding_correction 9 · kernel_funding_source 7 · kernel_reuse 5 · native_fill_booking 1 · package_binding 39 · strategy_registry 6 · terminal_order_source 14 · i47_axes 4 · i47_record_only 1 · scenario_book 23 · effect_gate 5 · lake 56 passed.
- 새 실패 1 → 수정: `no_private_capability::workspace_has_no_private_endpoint_or_signing_tokens`가 `kernel/funding/release.rs:2` 문서 주석의 단어 `private/`를 검출(실제 endpoint 코드 아님). 예외 추가 대신 주석을 "crate-internal"로 바꿨고 재실행 7 passed.
- 원래 있던 red(변동 없음, F 인수 조건): `golden_decision_tape` 2 · `context_layer` 2 · `macro_context` 2 · `options_cross_venue_context` 1(레지스트리 `active = []` → 카드 미생성).
- clippy(5 crate, `--all-targets -D warnings`) exit 0 · `bundle verify` 70 match / 0 mismatch · safety invariant PASS(작업자) · 커널 풀 누수로 중단된 1차 본 트리 실행은 재부팅 뒤 재실행.
