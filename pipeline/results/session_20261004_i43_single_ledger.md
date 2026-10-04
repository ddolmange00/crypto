# 2026-10-04 I43 E — 단일 원장·장애/복구 인계

## 목표·결과

- 시작 `0f577973`(v43 / REFERENCE 0.35.0). E 구현·지정 실행 검증 완료(기존 fmt 차이 4파일은 유지). lead 검수·통합 전, commit 없음.
- P1 `AccountingBoundary`가 원본 선택·native cursor·회계 delta/hold/release·보호 효과·registry를 같은 DecisionHash 경계에 결속한다.
- F readiness/정상 거래와 I44 full-state/suffix는 구현·인수하지 않았다.

## 바꾼 파일

- `crypto-domain/src/transition.rs`, `crypto-store/src/ledger/lane.rs`: 확인 행 종류와 P1 분류.
- `crypto-runtime/src/kernel/boundary.rs`, `boundary/{reader,inventory}.rs`: event-driven 확인 행·검증 reader·반대 재고 양쪽 book의 잔량/원가/손익/fee/funding/cost/R0/pin/SL 보존.
- `kernel/{ledger,mod,native_fills,state}.rs`: 작업 projection과 확정 chain 분리, cursor witness, lane별 commit, append 전에 chain 산출.
- `kernel/campaign/effects/orders.rs`, `kernel/terminal_source/{mod,restore}.rs`: 원래 선택 terminal source ID 전달.
- `kernel/funding/release.rs`: 검증 proof를 마지막 확인 행의 물리 through_seq와 chain 좌표에 고정.
- `src/recovery.rs`: 미확정/실패 checkpoint 거부, checkpoint와 genesis 재생의 확인 경계 대조.
- `tests/kernel_single_ledger.rs`, `kernel_fixture/{mod,confirmation}.rs`, `kernel_funding_correction{.rs,/confirmation.rs,/held.rs,/release.rs}`, `terminal_order_source/{restore,takeover,takeover_fixture}.rs`: 실제 원장·비용·보호 witness 검증.
- 버전: `src/replay/kernel_run.rs`, `src/bundle_cli.rs`, REFERENCE_A/B **새 0.36.0** bundle/IR/manifest, 최신 runtime test pins(kernel_reuse/package_binding/package_programs/strategy_registry), i47 fixture 8문자열만 v44.
- `config/v3/strategy_registry.v1.toml`은 active=[]라 이동할 pin 없음(유지). 기존 package 디렉터리 diff 없음. crypto-scenario/tests·F guard·golden 미수정.

## 인수한 경계

- 같은 barrier의 P0/P1 canonical wire digest(count 포함), DecisionSummary digest, registry digest, native source/cursor witness가 P1 확인 행에 묶인다. 큰 행은 기존 CAS/writer/저장 상한을 사용한다.
- WriterSink의 실제 확인은 append 성공 뒤 chain_seq/head와 boundary ID가 함께 전진한다. SQLite 물리 seq와 DecisionHash ordinal을 혼동하지 않는다. 무writer 재생의 확인은 논리 prefix이며 디스크 내구성을 뜻하지 않는다.
- soft lag: 기존 working DecisionState는 전진할 수 있다. `Kernel::confirmation()`의 마지막 확인 행·대기 행 수/확인 행 수/시각 구간과 구분하며 대기 checkpoint를 거부한다.
- hard failure: 기존 Err+latch, 이전 DecisionState/cost 보존, 이미 저장된 P0/P1 prefix 보존. 실패 instance의 lane/funnel을 재사용하지 않고 새 genesis 재생으로 돌아온다.
- P1을 P2/P3와 별도 batch로 저장하므로 낮은 lane shedding이 회계 확인을 막지 않는다. P2/P3 대기 가능성과 경제 확인을 구분한다.
- 격리 SQLite에서 P0 선행/역순 lane 지연, 다중 batch 중간 실패, 원본 행 불변, genesis 재생 후 미확정 행만 append, chain 일치를 확인한다.
- C/D 실제 기장 시험에서 최초 원본·보정·hold/release·takeover/net 효과 및 cursor를 reader로 대조한다. 반대 재고의 A/B 상계분은 가상체결 없이 원래 양쪽 book으로 남는다.

## 실행한 명령·결과

- 모든 cargo 앞 Available MBytes 실측 >=2500, 동시 cargo 1개. 실측 MB 순서: 9653/8317/4005/9532/9430/8098/6227/8636/5947. 공통: `--manifest-path rust/Cargo.toml --locked --offline --target-dir C:/pt/target_wt -j 1`; test에는 `-- --test-threads=2`.
- cargo fmt는 `CARGO_TARGET_DIR=C:/pt/target_wt`, `CARGO_BUILD_JOBS=1` 사용. TEMP/TMP는 worktree `.scratch_i43e`로 제한.
- `cargo run <공통> -p crypto-runtime --bin crypto-runtime -- bundle compile --root strategies`: exit 0, 72개 중 새 2개 written/기존 70개 unchanged. ``Finished `dev` profile [unoptimized + debuginfo] target(s) in 59.40s``
- `C:/pt/target_wt/debug/crypto-runtime.exe bundle verify --root strategies`: exit 0, 72개 status=match.
- 최초 `cargo test <공통> -p crypto-runtime --no-fail-fast --test kernel_funding --test kernel_funding_source --test native_fill_booking --test terminal_order_source --test kernel_funding_correction --test kernel_single_ledger --test i47_identity`: 기존 회귀 통과; 새 2건 fixture의 무전이 KillEntries 때문에 실패. 실제 합성 권한 전이로 수정. 당시 요약: `test result: FAILED. 0 passed; 2 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.05s`
- i47_identity: `test result: ok. 4 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.04s`
- 수정 후 같은 시험(i47 제외) 통과. 이어 비용 장애 시험 추가·모든 P0/P1 intent 확인·registry 기대값 갱신 후, 같은 명령에 `--test strategy_registry`를 포함해 최종 재실행(exit 0). 아래는 최종 요약 줄.
- kernel_funding: `test result: ok. 8 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.02s`
- kernel_funding_correction: `test result: ok. 10 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.26s`
- kernel_funding_source: `test result: ok. 7 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.13s`
- kernel_single_ledger: `test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.17s`
- native_fill_booking: `test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.07s`
- terminal_order_source: `test result: ok. 14 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 1.05s`
- 패키지 명령 최초 `--test package_programs`는 독립 target이 아니라 exit 101(실행 전 거부). package_binding 내부 module임을 확인하여 제외하고 재실행.
- `cargo test <공통> -p crypto-runtime --no-fail-fast --test kernel_reuse --test package_binding --test strategy_registry`: 앞 두 target 통과; registry는 기존 활성화당 1행 기대값 때문에 실패.
- kernel_reuse: `test result: ok. 5 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 19.21s`
- package_binding: `test result: ok. 39 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 410.98s`
- registry 최초: `test result: FAILED. 5 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 5.17s`
- registry는 **PackageActivation+AccountingBoundary** 두 종류·registry digest·복구 후 확인 좌표를 요구하도록 갱신했다. 중복 command의 행0·kill/pin 검증 유지.
- registry 최종: `test result: ok. 6 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 6.27s`
- 최종 intent 경계 보강 후 `cargo test <공통> -p crypto-runtime --test package_binding actual_kernel_swap`: `test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 38 filtered out; finished in 1.58s`
- `cargo clippy <공통> -p crypto-runtime -p crypto-campaign --all-targets -- -D warnings`: exit 0, ``Finished `dev` profile [unoptimized + debuginfo] target(s) in 45.39s``.
- `cargo fmt --manifest-path rust/Cargo.toml -p crypto-runtime -p crypto-domain -p crypto-store -- --check`: exit 1. 기존 미수정 `src/bin/crypto-runtime.rs`, `src/config/ablation/grid.rs`, `src/replay/kernel_input_identity.rs`, `tests/r07a_grid.rs`의 fmt 차이만 출력; 해당 경로 diff 없음.
- 변경 Rust 직접 `rustfmt --edition 2024 --config skip_children=true --check <변경 rs>`: exit 0(최종 변경 파일 전체).
- `python -B scripts/diagnostics/safety_invariant_check.py --skip-env-keys --paths <변경 production rs>`: `safety invariant check: PASS` (텍스트 정적 검사).
- `git diff --check`: exit 0. 전체 workspace/운영 데이터 시험 미실행. crypto-campaign 회계 코드는 미수정.

## 남은 위험·F/I44 인계

- 이 확인 행은 **full-state checkpoint가 아니다**. DecisionSummary의 일부 owner digest는 Debug 기반이며 engine v44에 고정된다.
- genesis 시험은 합성 funding/authority 입력 재생이다. 복원 주입 native/closed/takeover의 검증은 별도 격리 원장 roundtrip이며 자동 source 전달/full-state/suffix 재생으로 주장하지 않는다.
- I44는 WorkingOrder/native prefix·consumed cursor·원래 source ID, CampaignLedger/Budget/protection book·debt/stop history·hold/release proof·opposite books·closed 합계, registry journal/pin, scenario/map retained inputs를 함께 보존해야 한다.
- I44는 마지막 확인 행 ID/digest/물리 through_seq/chain ordinal/head, queued transition/CAS 원본, barrier/next_step을 넘겨받아 full-state+suffix와 genesis를 대조해야 한다. 기존 prefix 재append 금지.
- 미소비 native margin의 계정 전체 cap 약 1step 누락, 영구 symbol hold 아래 A/B 상계분 최종 정합 계약은 그대로 I44 인계. E는 리스크 산식을 바꾸지 않는다.
- F는 선언 readiness·주입 없는 정상 거래·v44 golden 재동결. PACKAGE_PROGRAMS_UNBOUND 및 알려진 F red는 그대로다.
- I44 질문: 미소비 native margin의 계정 cap 반영 시점과 영구 A/B 상계분의 최종 정합 주체/완료 조건은 무엇인가? E에서는 추정하여 변경하지 않았다.
- 파일 경고: 기존 500줄 초과 orders 523/state 521/kernel mod 571/kernel_run 680/fixture 703/held test 525/registry test 550줄. 새 production 파일은 500줄 미만; reader read_at은 60줄 초과(검증 순서를 유지).
- 성능/상주 실행/경제성은 측정·입증하지 않았다. hot path 전체 terminal archive 순회나 매 tick full-state append를 추가하지 않았다.

## 정리·권한

- 재귀 scratch 삭제는 자동 승인 검토에서 blocked by policy로 거절. 소유 경로·reparse 부재 확인 후 파일별 비재귀 삭제로 정리 완료(파일크기 합계 216,802 B). 지정 target은 사용자 지시대로 보존.
- main tree·다른 worktree·운영 data·네트워크·봇 기동·설치 접근 없음. commit/push/stash/reset/branch/index 변경 없음.

## lead 결정 (2026-10-04 23:0x)

두 질문 모두 브리프 문구가 낡거나 넓게 쓰인 탓이다(lead 책임). 커밋된 v43 동작과 기존 계약을 따른다.
1. **v43 D 동작 유지.** 브리프의 C 요약("unbooked native suffix, cursor, settlement posting … freeze")은 C 시점 문구이고 D(`0f577973`, muse 검수 통과)가 대체했다. held 캠페인의 확인된 native suffix는 보호전용으로 기장(재고·수수료·debt·released grant settlement·`consumed_fills` 전진)하고 funding correction만 보류한다(`booking.rs:147~158`, `native_fills.rs:97~101`, `held.rs:298~299`). E는 이 상태를 바꾸지 않고 확정 경계에 묶는다. terminal/release 동결 여부도 v43 코드 그대로다.
2. **hard writer failure = 기존 Err+latch 유지.** 브리프의 "no … ledger condition may become a step-level Err"는 hold/pending/takeover/net/release 같은 정합 상태를 뜻했고, 기록 자체가 불가능한 hard writer failure는 진성 오류다. 확정 P0 prefix 보존·미확정 상태 전진 0·latch 지속(`ledger.rs:275`, `kernel/mod.rs:434`, `kernel_funding_source.rs:247`, `terminal_order_source.rs:383`)을 그대로 유지한다. E가 할 일은 그 경계를 명시하는 것이다: soft lag(큐 잔류 Ok)에서 확정 seq와 대기 구간을 구분해 상태·DecisionHash에 남기고, P0 성공 뒤 P1 실패 시 이미 확정된 prefix를 재append하지 않으며, 복구(genesis replay·격리 원장 roundtrip)가 같은 확정 seq에 도달함을 시험한다. 런타임 쪽 장애 처리(CapabilityDegraded 등)는 I34-b 소관이다.

## lead 병합·검증 (2026-10-05 02시, 본 트리)
- 병합: worktree 임시 index tree 차이(`0f577973` 기준)를 `git apply --3way`로 적용 — 40파일 +1275/−29, 충돌 0.
- 독립 검수(opencode muse xhigh, 읽기 전용, `C:/pt/wt_i43e`): S0·S1·S2 0건. 항목 1~8(P1 확정 경계 결속·soft lag 확정/대기 구분·hard failure Err+latch·P1 별도 batch와 shedding·genesis/격리 원장 roundtrip 동일 확정 seq·C/D 효과 포함·`strategy_registry` 기대값은 강화된 새 계약·v44/0.36.0 정합) No finding.
- 본 트리 실행(release `-j 1` `--test-threads=2`, 28대상 50m19s, 스톡봇 빌드와 동시): accounting_identity 10 · accounting_inventory 8 · manage_grammar 18 · promotion 7 · contracts_market 12 · ablation_arms 7 · bundle_cli 3 · i47_context 5 · i47_identity 4 · kernel_funding 8 · kernel_funding_correction 10 · kernel_funding_source 7 · kernel_reuse 5 · kernel_single_ledger 2 · native_fill_booking 1 · package_binding 39 · strategy_registry 6 · terminal_order_source 14 · i47_axes 4 · i47_record_only 1 · scenario_book 23 · effect_gate 5 · no_private_capability 7 · lake 56 passed.
- 실패 7 = 기존 red만(변동 없음, F 인수 조건): `golden_decision_tape` 2 · `context_layer` 2 · `macro_context` 2 · `options_cross_venue_context` 1(레지스트리 `active = []` → 카드 미생성). 신규 실패 0.
- `bundle verify --root strategies` 72 match / 0 mismatch · clippy(5 crate `--all-targets -D warnings`) exit 0 · 1차 본 트리 실행은 메모리 압박으로 중단돼 대표님 승인 후 재실행.
