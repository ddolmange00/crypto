# I43 F-1 — readiness / 첫 정상 거래

## 목표·결과
- F-1: 무조건 `PACKAGE_PROGRAMS_UNBOUND`를 다섯 판정으로 교체하고 정상 신규 거래 수명과 원래 owner 관리를 연결한다.
- 결과: F-1 구현·지정 동작 검증 완료. crate 전체 fmt는 아래 기존 5파일 차이로 exit 1이며 변경 Rust 파일 포맷은 통과했다. **F-1은 기능 연결 관문이며 ② 전체 인수·경제성 승격이 아니다. F 전체 인수는 F-2 전까지 보류한다.**
- engine v45 / REFERENCE_A·B 0.37.0. 기존 버전 본문 변경 0, 운영 `active=[]` 유지, commit/push/stash/reset/branch 생성 0.

## 선언→생산자→retained fact→평가→행동/원장 (최종)
| 선언 | 실제 소비 경로 | 지원·거부 |
|---|---|---|
| 불변 본문/schema/engine/primitive/common policy | compile/load_frozen→catalog·generation·full pin→current compatibility | 판정①, `PACKAGE_COMPATIBILITY:*`; archive 조회와 현재 증가 호환을 분리 |
| regime/create/invalidate | map/trend·LSM→FactSnapshot·package review→program→카드/증가 차단 | 판정②·③; H1/H4 direction/health/maturity, variant/grade/alignment/phase/event 실제 소비 |
| ranking/cancellation/expiry/reentry/risk_execution/management.rule | 선언값 대조→기존 total order·stage lifecycle·공통 approval·management matrix | 유일한 공통 정책 enum과 정확히 같은 값만 지원. 대체값 무시 0 |
| 필수 capability·PIT/coverage | registry scope + 실제 lane bars/funding/book 상태→fact reading·trigger feed | admission READY만으로 통과 불가. `PACKAGE_REQUIRED_CAPABILITY*`, Missing/Gapped/Unknown/future/expired는 증가 거부 |
| setup/stage/skip/when/sequence | 실제 retained LSM 이력·CREATED cause·확정 봉→setup/condition/candidate 평가→공통 intent | 참조 A/B 문법 지원. APPROACH가 sTF 카드 발행보다 앞서는 경우 정확한 CREATED 원인만 근거 창을 연다. trigger는 카드 생성 이후여야 함 |
| zone/limits/policy_delta | package stage plan·card review·build/pyramid geometry→tighten-only 제한→공통 sizing/manage | 선언 base/width/serves를 소비. 중복/미지원 zone, 누락된 필수 zone은 element 거부 |
| owner 관리·hard/emergency/soft/add/continuation | 첫 fill의 동일 geometry·TOUCH→pinned thesis/target/mark/provider→axes/when→공통 관리 | A→B 후 기존 A pin/R0/recipe 유지. SCOUT가 sTF book TOUCH 반영 전에 체결돼도 검증된 원래 근거로 thesis 구성 |
| hard invalidations·TP | owner 조건→공통 R5와 predicate 집합/shape 일치, TP 필수4사건→공통 감축 | Touch/T1NearReject/Reject/BreakFail 지원. 임의 death 계약·추가 TP 사건은 `PACKAGE_PROGRAM_UNSUPPORTED:<element>` |
| kill/risk/shared capital | scenario/campaign→기존 allocate/reserve/grant/approve→shadow effect | 판정④; 공통 거부를 `ALLOCATION:*`/`APPROVAL:*` 등으로 기록. 별도 승인·executor 없음 |
| lifecycle/economic_status/purpose | manifest·admission→research judgment→PackageEvaluated | 판정⑤; DRAFT/UNMEASURED, FRAMEWORK_QUALIFICATION, promoted=false. 승격 증거 없는 PromotedPaper 거부 |
| thesis.statement/legacy_parameters/lineage/notes | immutable body 기록 | 프로그램으로 해석하지 않음 |
- 기술 미지원 목록: H1/H4 이외 trend fact, raw Evidence fact, 관리 when의 LevelPhase/LevelEvent fact, 배선과 다른 condition tuple/sequence/zone, TP Accept 등 필수4사건 외 집합, 공통 R5와 다른 hard 집합, 미지원 필수 capability. 모두 element별 명시 거부다.
- BOOK/개별 체결 queue의 정상 Kernel 입력은 F-2 경계다. optional 결손을 지원 완료나 부분체결 인수로 표시하지 않는다.
- 카드 selector는 모든 scoped active pin을 priority/key 순서로 평가하고 `PACKAGE_PRIORITY_RANKED_OUT`을 기록한다. recipe evaluator도 첫 성공 뒤 남은 후보를 평가·기록한다.
- 한 카드 결정에 다섯 결과의 `package_readiness.v1`을 기록한다. 정적 `execution_ready`는 승인권이 아니며, 미평가 단계는 NOT_EVALUATED다. readiness 거부는 funnel/receipt로 반환한다.

## 신규 수명 시험의 구체 경계
- `kernel_first_trade`: 1,120일 합성 warm history→actual map/LSM/trend→실제 카드. injections/recipes와 초기 주문/캠페인이 비어 있음을 확인한다.
- A/B 원본 scope 유지. BTC H4 SB-R/WITH의 A SCOUT(M1 sweep) 전량 native fill→다음 CONFIRMATION 대기 주문.
- ETH의 실제 H4 SX-A/CLOSE_BREAK→ACCEPT와 BTC의 HELD 확인을 +4801분 한 공통 allocation에서 판단: A 승인, B `ALLOCATION:CapacityRankedOut { rank: 2, ... }`.
- +4800분 실제 Ohlcv Missing 이벤트는 증가를 거부하고 +4801분 Ready 회복 후 재판정한다. 두 후보 모두 입력 적격을 통과한 뒤 자본에서 순위가 갈린다.
- +4802분 A→B 활성화 교체: 원래 A 대기 주문 cancel pending→다음 barrier 종료. A의 fill/R0/SL no-retreat/reduce-only/관리 recipe 보존, 새 B 판단은 generation 1.
- A 한 번의 전량 진입→TP 감축→runner 종료. fill 신원 중복 0, native 소비 prefix 0→1 한 번, 수량 잔여 0, fees/funding/realized와 최종 원장 대조.
- 격리 production WriterSink/SQLite의 P1/P2·확정 chain·AccountingBoundary와 원본 fill을 reader로 대조한다. 동일 barrier 재전달은 상태·chain을 전진시키지 않는다.
- CAS는 **큰 합법적 활성화 nonce**로 실제 swap receipt의 16KiB 외부화/동일 payload roundtrip을 인수한다. request cap은 운영 설정과 같은 64KiB; 저장 정책·체결 모델·패키지 scope 변경 없음.
- test-local risk.r_fraction=15%는 공유 자본 부족을 만드는 미검증 합성 stress 값이다. 공통 안전/청산/자본 gate는 그대로이며 운영 파라미터나 수익성 근거가 아니다.
- 전량 체결 후 일부 stage만 구축된 상태다. **실제 부분체결 시험이 아니다.** 복원 주문/주입 캠페인/카드/국면을 사용하지 않는다.

## 바꾼 파일
- scenario `bundle/{support,readiness,candidates,entry,mod}.rs`, `book/{create,mod,packages,view}.rs`: 정적 지원/판정 계약, 전 후보 평가, 실제 생성 원인 보존.
- runtime `strategy_registry/{readiness,selection,cards,mod}.rs`: 지원 cache, 현재 호환, 실제 입력 적격과 연구 상태, selector 탈락 사유.
- runtime `kernel/campaign/entry/{readiness,mod,package,trigger,sizing,approve,pyramid}.rs`, `effects/{readiness,mod,orders}.rs`, `campaign/mod.rs`, `manage/thesis.rs`: 공통 경로 판정 기록·owner 배선.
- `replay/kernel_run.rs`, `bundle_cli.rs`, 신규 A/B 0.37.0 각 TOML/IR/manifest; 기존 package 파일 변경 없음.
- `tests/{kernel_first_trade,kernel_pyramid,package_binding,strategy_registry,kernel_reuse,kernel_manage_facts}.rs`, `{first_trade_fixture,kernel_pyramid_owner}/mod.rs`, `package_programs/{readiness,entry,first_fill,limits,management,mod}.rs`.
- 세 UNBOUND 기대를 ready/구체 거부로 전환. 기존 missing-mark 시험은 이미 발생하던 앞선 R10 UnknownUnsupported 2건과 최종 MarkUnavailable을 각각 검증한다. PYRAMID의 기존 복원 fixture에는 A full pin/owner/thesis를 붙여 주문·체결·layer cap·kill 기대를 유지했다(정상 신규 시험과 별개).
- i47 fingerprint의 `kernel.v44` 8개만 v45로 변경. config에는 옮길 package reference가 없어 변경하지 않았다.
- 제외 파일, kernel_fixture/mod.rs, crypto-scenario/tests 및 다른 golden fixture 변경 0. 기존 500줄 초과: kernel_run 680→680, strategy_registry 시험 550→604, book/create 633→634. 신규 파일 500줄 초과 0.
- 60줄 경고선 신규 교차: effects::apply_verdict 60→68, approve::reserve_leg 57→61; 신규 validate_increase_binding 61, verify_candidate_order 69, readiness 음성 시험 63, 첫 거래 main/수명/원장 검증 84/87/73줄. 검토 후 동일 책임의 검증/분기를 유지했다.
- 기존 본체를 옮긴 evaluate_entry_program_from_creation 99줄, 이름을 바꾼 entry receipt 시험 154줄. support 검증은 common/recipe/management/reducer/zone으로 분리; supports_axis 95줄은 선언 대응표 예외다.

## 실행 명령·결과
- 매 cargo 직전 `powershell -NoProfile -Command "(Get-Counter '\Memory\Available MBytes').CounterSamples[0].CookedValue"`; 모든 실행 ≥2500 MB. 단일 cargo, `-j 1`, `--target-dir C:/pt/target_wt`, offline/locked, test threads=2, TEMP/TMP는 worktree scratch.
- 진행 중 검증 실패를 숨기지 않는다: B trigger/자본 경합을 못 만든 초기 합성 경로, gapped APPROACH의 도메인 불허, 기존 R10 개수 기대, CAS가 생긴다는 잘못된 시험 가정을 수정했다. readiness/리스크 guard를 완화해 해결하지 않았다.
- `cargo test --manifest-path rust/Cargo.toml --locked --offline --target-dir C:/pt/target_wt -p crypto-runtime -j 1 --no-fail-fast --test package_binding --test strategy_registry --test kernel_reuse --test kernel_pyramid --test kernel_manage_facts --test kernel_single_ledger --test terminal_order_source --test kernel_first_trade -- --test-threads=2`: 최초 묶음 exit 1, 아래 두 실패 수정 후 선별 재실행 exit 0.
| 대상 | 결과 요약 줄 그대로 |
|---|---|
| kernel_first_trade | test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 105.97s |
| kernel_manage_facts | test result: ok. 4 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.20s |
| kernel_pyramid (수정 전) | test result: FAILED. 1 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.25s |
| kernel_reuse | test result: ok. 5 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 13.36s |
| kernel_single_ledger | test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.16s |
| package_binding (수정 전; package_programs 포함) | test result: FAILED. 40 passed; 1 failed; 0 ignored; 0 measured; 0 filtered out; finished in 331.41s |
| strategy_registry | test result: ok. 6 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 5.43s |
| terminal_order_source | test result: ok. 14 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 1.18s |
- `cargo test --manifest-path rust/Cargo.toml --locked --offline --target-dir C:/pt/target_wt -p crypto-runtime -j 1 --test kernel_pyramid -- --test-threads=2`: exit 0.
`test result: ok. 2 passed; 0 failed; 0 ignored; 0 measured; 0 filtered out; finished in 0.60s`
- `cargo test --manifest-path rust/Cargo.toml --locked --offline --target-dir C:/pt/target_wt -p crypto-runtime -j 1 --test package_binding package_programs::entry::pinned_stage_receipt_roundtrips_with_technical_readiness_and_missing_feed_refusal -- --test-threads=2`: exit 0. foreign symbol 음성 입력이 원래 ETH와 같았던 시험 오타 수정.
`test result: ok. 1 passed; 0 failed; 0 ignored; 0 measured; 40 filtered out; finished in 0.52s`
- `cargo clippy --manifest-path rust/Cargo.toml --locked --offline --target-dir C:/pt/target_wt -p crypto-runtime -p crypto-campaign -j 1 --all-targets -- -D warnings`: exit 0. 첫 실행의 신규 시험 `unwrap()` 1건을 오류 전파로 고친 뒤 재실행.
``Finished `dev` profile [unoptimized + debuginfo] target(s) in 10.31s``
- `CARGO_TARGET_DIR=C:/pt/target_wt CARGO_BUILD_JOBS=1 cargo fmt --manifest-path rust/Cargo.toml -p crypto-runtime -p crypto-scenario -- --check`: exit 1, 기존 5파일 차이. 명령 표기는 env 값과 cargo 명령을 함께 표시한 것이며 실행은 PowerShell `$env:`로 설정했다.
- 기존 fmt 차이: runtime `src/bin/crypto-runtime.rs`, `src/config/ablation/grid.rs`, `src/replay/kernel_input_identity.rs`, `tests/r07a_grid.rs`; scenario `tests/entry_intent.rs`. 모두 HEAD와 본문 동일함 및 HEAD 추출본에서도 동일 fmt 실패를 확인. 수정 금지/무관 파일을 포맷하지 않았다.
- 변경 Rust 파일만 `rustfmt --check --edition 2024 --config skip_children=true <변경 .rs 경로>`: exit 0, `owned Rust formatting: PASS`.
- `cargo run --manifest-path rust/Cargo.toml --locked --offline --target-dir C:/pt/target_wt -p crypto-runtime -j 1 --bin crypto-runtime -- bundle compile --root strategies`: exit 0. 최초 신규 2개 written, 최종 74개 unchanged.
``Finished `dev` profile [unoptimized + debuginfo] target(s) in 0.35s``
- `C:/pt/target_wt/debug/crypto-runtime.exe bundle verify --root strategies`: exit 0, 출력 집계 match=74 / mismatch=0. 신규 행 원문:
```text
package=strategies\packages\REFERENCE_A\0.37.0 fingerprint=c8393466df35996012e0f9edd75e754bce41eca590b197047330e37fa3045894 status=match
package=strategies\packages\REFERENCE_B\0.37.0 fingerprint=3df23a4a85f76c64b0996226383f9652533351fd671797fa868a21a407da5c75 status=match
```
- `python scripts/diagnostics/safety_invariant_check.py --paths <전체 변경 .rs 경로>`: exit 0, `safety invariant check: PASS`. `git -c core.safecrlf=false diff --check`: exit 0.
- HEAD/작업트리 대조: `ownership/package immutability/i47 eight-string checks: PASS`. 운영 activation·제외 파일·기존 package 변경 없음.


## 인수 경계·남은 위험·인계
- **F-1 기능 연결 관문이며 ② 전체 인수가 아니다.** DRAFT를 promoted/profitable로 표시하지 않는다. active=[] 및 no implicit activation 유지.
- F-2: Kernel BookSnapshot/개별 AggTrade의 PIT/coverage/capability 계약→기존 queue arm→실제 신규 주문의 부분체결을 별도 인수한다. 이번 라운드에는 이벤트 계약·queue fill 모델·호가 입력을 수정하지 않았다.
- F-2는 F-1 직후, I44 앞이다. F-2 착륙 전 F 전체를 완료로 표시하지 않는다. 부분체결 교체·보호·중복0도 그 수량 경로로 확인해야 한다.
- I44: 기존 E P1 확정 seq/chain·native cursor·source·CAS·registry 신원, 이번 CREATED 원인/first-fill thesis 근거를 full-state/suffix 소유 상태에 포함해야 한다. 이번 시험은 full-state/suffix 복구 인수가 아니다.
- 두 번째 워커: v45/.37 최종 의미에 맞춰 golden 재동결·카드 근거 시험을 수행한다. kernel_fixture와 지정 제외 시험은 그 워커 소유다.
- t93/t127은 운영 lake 부재로 미실행. active=[]만 읽으면 guard 교체로 green이 되지 않는다. 명시 test-local registry와 실제 map/trigger/공통 gate가 필요하며 main-tree 결과는 lead가 확인한다.
- 합성 history·자본 stress·큰 nonce는 기능/크기 경계용이다. 실시간 호가 배달, 경제성, 전체 전략 분포·승격, 상주 가동 인수로 일반화하지 않는다.
- target/worktree는 lead 인계 대상으로 보존한다(브리프의 target 삭제 금지 우선). 소유 `.scratch_i43f` 로그·HEAD 포맷 사본·실패 시험 SQLite 임시물을 개별 삭제하고 빈 디렉터리를 제거했다. 정리한 파일 크기 합계 2,919,070 B; target 내부 삭제·cargo clean 없음.

## lead 결정 (2026-10-05 03시)
질문의 사실 확인: `kernel/event.rs:88` EventPayload = Operator/PackageActivation/Capability/Bar/Mark, `crypto-shadow/src/fills.rs:225~232` 봉만 들어오면 through=true·queue_valid=false → target 전량. 정적 근거 맞음. 브리프의 "include one partial fill"은 현재 커널 입력 계약을 확인하지 않은 lead 문구다.
1. **F를 F-1/F-2로 나눈다(인수 기준 삭제 아님, 이동).** F-1(이번 라운드) = 다섯 판정 readiness(판정별 사유·step 밖 Err 0) · 모든 적격 active pin 평가와 탈락 사유 · 기존 `PACKAGE_PROGRAMS_UNBOUND` 기대 시험 3곳의 새 계약 전환 · 봉 입력만으로 주입/복원 없는 첫 정상 거래 수명(전량 native fill, 다단계 구축 = SCOUT 체결 후 다음 stage 대기, A가 대기 stage 주문을 가진 상태의 A→B 교체 → 원래 A 관리/새 B 판단) → 종료·최종 회계/원장. 이 시험은 "부분 구축/대기 stage"로 부르며 부분체결이라 부르지 않는다. 새 체결 수량 모델·봉 거래량 비율 절단·상태 복원 우회 금지(작업자 판단 그대로).
2. **F-2(F-1 직후, I44 앞) = Kernel 호가/개별 체결 입력 계약 → 기존 queue arm → 신규 주문의 실제 부분체결.** 근거: 섀도우가 주 검증 경로이고 이 호스트에서 실시간 배달되는 것은 bookTicker·depth뿐이라, 섀도우가 실제로 보게 될 체결은 호가 기반이다. F는 F-2 착륙 전까지 "인수"로 표시하지 않는다. 이번 라운드에서 호가/AggTrade 계약을 추가하지 않는다.
3. **A/B 중재:** 원본 A(SB-R·WITH)와 B(RB-R/SX-A)는 같은 카드에서 경합하지 않는다. 서로 다른 카드 + 공통 자본 배분에서의 중재와 탈락 사유를 F-1 증거로 인정한다. 선언 scope 변경·시험 전용 패키지로 같은 카드 경합을 만들지 않는다. selector의 전 적격 평가 순서(priority/key)는 단위 수준 시험 1개.
4. **`tests/kernel_fixture/mod.rs` 수정 금지.** `lake_spec`/`registry_manifest`의 test-local registry(카드 근거 시험·t93/t127)는 별도 작업자 단일 소유. 필요한 헬퍼는 새 파일로.
5. 이번 라운드에 반드시: 지정 cargo test(새 첫 거래 시험 포함)·clippy `-D warnings`·fmt(`support.rs` 포맷, 60줄 초과 함수는 가능하면 분해). 컴파일+safety PASS는 인수가 아니다. 매 cargo 전 Available MB ≥ 2500(스톡봇이 heavy 2개 진행 중).
