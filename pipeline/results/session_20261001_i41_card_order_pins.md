# I41 — 카드·intent·campaign·주문 전체 패키지 핀 (2026-10-01)

## 목표와 판정

② 패키지 실행 환경 우선 계획의 I41 소비 경계를 보완한다. 실제 패키지 판단/관리 프로그램(I42/I43), 전체 교체/복구/상주/데스크 인수는 남으며 I41과 전체 플랫폼은 진행 상태다. 운영 봇·collector·live-store replay는 기동하지 않았다.

## 변경 파일과 동작

- `crypto-domain/src/{scenario,campaign,trigger,shadow}.rs`: CardPin/CampaignPin/EntryIntentBody/OrderIntentBody에 full PackagePin 추가. 추가 pin으로 StageDecision의 한 variant가 최소 400B로 커진 clippy 경고를 확인해 pin을 Box로 보유하도록 보완했다. wire JSON은 전체 본문 그대로이며 None 호환/해시 계약을 유지한다. 처리율 개선은 측정하지 않았다. 과거·primitive의 None 디코딩을 보존하지만 신규 runtime 증가의 권한으로 쓰지 않는다.
- `crypto-scenario/src/book/{packages,input,create}.rs`, `cards/mod.rs`, `trigger/context.rs`, `intent.rs`: 순수한 명시 selector 계약, 카드 pin/recipe 선언 순서, intent 본문까지 pin 전달. 빈/부적격 집합은 PackageIneligible로 카드 생성 거부. 기존 primitive fixture는 명시 synthetic selector를 쓴다.
- `crypto-runtime/src/strategy_registry/cards.rs`, kernel/mod·symbol, replay/driver·step: 실제 registry 선택 연결. 현재 barrier 명령은 과거 catch-up 카드에 붙지 않는다. 이전 barrier보다 오래된 요청은 현 세대로 새 카드를 만들지 않는다. standalone diagnostic ScenarioDriver는 NoPackages이며 R10은 registry를 명시 조립해야 한다.
- kernel/campaign/entry/{trigger,approve,mod}.rs: 첫 디렉터리 recipe 대신 pin과 entry 선언 순서를 조회한다. candidate/campaign pin 적합성을 확인한다. 국면·시나리오·진입/관리 프로그램 미연결 상태는 `require_entry_programs`의 PACKAGE_PROGRAMS_UNBOUND로 거부한다. BUILD와 PYRAMID 승인, 최종 증가 posting에 같은 거부를 둔다. 이 gate는 구현된 IR 평가기로 표시하지 않는다.
- kernel/campaign/effects/orders.rs: inactive/부적격 또는 campaign과 pin이 다른 대기 증가 주문은 기존 cancel handshake. 이전 분 체결은 먼저 회계 반영하고 취소 요청 뒤 bar는 새로 체결하지 않는다. 예약은 CancelPending 때 유지하고 terminal 확인 때 해제한다. 체결된 inventory와 보호는 보존한다. 기존 보호·위험 감소는 공통 결정적 경로이며 package 관리 소비 증거가 아니다.
- booking/effects, kernel/payload, replay/lines: pin을 campaign/order/revision 증거에 전달. state campaign digest에 CampaignPin 포함. full-state checkpoint는 아직 summary/genesis 재실행과 구분한다. 신규 campaign/order pin 반영 코드는 컴파일/검수됐지만 신규 증가가 차단된 상태라 새로운 진입에서 시작하는 해당 경로의 실행 성공은 아직 확인하지 않았다. 기존 held campaign/order 교체 검증은 합성 복원 prefix를 사용한다.
- replay/kernel_run.rs: 의미 버전 v10. bundle_cli.rs는 알려진 v9 과거 자산의 검증/열람을 보존하되 v10 runtime 활성 admission과 구분한다. REFERENCE_A/B 0.2.0 선언·IR·manifest 추가(DRAFT/UNMEASURED); 기존 0.1.0 산출물을 덮어쓰지 않았다.
- `tests/package_binding.rs`와 별도 fixture: actual registry→ScenarioBook A/B pin, empty/stale, PIT 세대, intent 해시, held inventory+대기 주문 swap, seeded partial inventory, 교체 직전 실제 trade-through 검증. synthetic 초기 상태/유한 Tape이며 운영 데이터 복사나 운영 store 사용은 없다. 필요한 기존 Rust/Python adapter literal에는 명시 None 추가.
- ARCHITECTURE/PLAN/기존 상세 계획/STATUS와 파생 계획 화면을 현재 소비 경계와 열린 작업에 맞춘다. 지침·새 backlog는 만들지 않는다.

## 실행 검증

- 전체 회귀 명령은 `cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2`와 대상별 `-p/--test`를 사용했다. 첫 aggregate는 package_binding의 fixture FeeMismatch에서 exit 1이고, 그 전에 통과한 변경 없는 대상은 반복하지 않았다: campaign approval 13, domain contracts_campaign_shadow 6·contracts_map_scenario 9, runtime arch_deps 18·arch_kernel_purity 15·bundle_cli 3·kernel_reuse 5 passed.
- fixture 보완 뒤 `-p crypto-runtime -p crypto-scenario -p crypto-shadow --test package_binding --test strategy_registry --test scenario_book --test book_trigger_adapter --test entry_intent --test no_private_capability --test strategy_bundles --test shadow_fills --test effect_gate --test protection`: exit 0, 각각 5/6/23/2/13/7/7/11/4/9 passed. 이 결과는 위의 먼저 통과한 계약과 합쳐 해석하고 실패한 aggregate를 전체 통과로 바꾸지 않는다.
- package_binding은 actual ScenarioBook→pin, empty/stale 거부, catch-up PIT, intent 해시, 복원된 합성 held prefix+working order의 실제 kernel 교체, seeded partial prefix 및 교체 직전 actual trade-through, CancelPending 예약 유지·후속 bar fill 0·terminal 예약 해제를 검증했다. 완전 entry→fill→package 관리 E2E, 체결 있는 durable 재기동, runtime 장애 복구 증거가 아니다. shadow_fills의 기존 cancel-race/late-fill/queue-partial 시험은 패키지 교체 runtime까지 확장된 시험으로 쓰지 않는다.
- 실제 오프라인 `bundle compile --root strategies`: v9 A/B 0.1.0 unchanged, v10 A/B 0.2.0 written. 이후 `rust/target/release/crypto-runtime.exe bundle verify --root strategies`: 4/4 match, exit 0. 경제성/운영 활성 증거가 아니다.
- `safety_invariant_check.py --paths <변경 domain/scenario/runtime 경계> --skip-env-keys`: PASS. 이 Python 정적 검사와 fresh arch/private-capability 시험은 범위가 다르다.
- 새 파일 whitespace 검사와 tracked 변경 범위 `git diff --check`: PASS. 생성기 `build_cryptoplan.py`는 5장을 갱신했고 `--check` parse_failures/evidence_missing/state_mismatch=0, exit 0. 최종 문서 변경 뒤 --check를 재실행해 3개 카운터 0·exit 0을 확인했고 tracked diff whitespace도 오류 0이었다.
- 최초 clippy의 large_enum_variant는 full pin을 Box로 소유해 보완했다. 추가 selector로 인자 수가 증가한 book stage는 시각/selector를 BookBarrier 계약으로 묶었다. 경고 억제·인수 완화 없이 최종 `cargo clippy --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime -p crypto-scenario -p crypto-domain -p crypto-campaign -p crypto-shadow -p crypto-py --lib --bins --test package_binding --test strategy_registry --test kernel_reuse --test bundle_cli -- -D warnings`: exit 0. Python binding도 실제 타입 검사했다. Box/BookBarrier 최종 보완 후 `cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime -p crypto-scenario -p crypto-domain -p crypto-shadow -p crypto-campaign --test package_binding --test strategy_registry --test bundle_cli --test kernel_reuse --test scenario_book --test book_trigger_adapter --test entry_intent --test contracts_map_scenario --test contracts_campaign_shadow --test strategy_bundles --test shadow_fills --test effect_gate --test protection --test approval`: exit 0. 순서대로 5/6/3/5/23/2/13/9/6/7/11/4/9/13 passed. 새 source를 검사하는 변경 없는 arch_deps/arch_kernel_purity/no_private_capability harness도 직접 재실행하여 18/15/7 passed, exit 0을 확인했다. 최종 새 runtime binary의 bundle verify는 4/4 match, exit 0. 별도 JSON-schema validator 설치/전수 표준 검증, browser visual QA, operating golden refreeze·debug/release·상주/soak는 하지 않았다. 기존 bigpicture 147,790자/상한 120,000자 경고는 OWN-B로 보존한다.

초기/중간 검증에서 fixture의 검증된 ScenarioCard를 직접 변경할 수 없음을 확인해 fields 재구성/검증으로 고쳤다. cancel receipt의 즉시 발행을 기대한 fixture는 기존 CancelPending 계약과 달랐다. 생산 계약을 바꾸지 않고 다음 bar 확인·예약 유지·후속 trade-through 추가 체결 0을 검사하도록 고쳤다. 중간 진단 출력의 Serialize 요구 오류도 제거했다. 부분체결 prefix의 수수료 0도 원장이 FeeMismatch로 거부하여 실제 `compute_fill_fee`를 호출하도록 fixture를 고쳤다. 수수료 계약을 완화하지 않았다. 이 실패한 실행을 최종 통과로 기록하지 않는다. 추가 회귀 대상으로 선택한 kernel_order에는 운영 레이크 재생 시험이 포함돼 있음을 확인하여 시험 전 빌드 단계에서 그 실행을 중단했다. Windows 셸 interrupt가 자식 cargo를 남겨 command line·부모 PID·crypto target 경로로 소유를 다시 확인한 해당 cargo/컴파일러만 종료했고, kernel_order를 제외한 격리 시험으로 교체했다. 운영 레이크 재생이 수행된 것으로 기록하지 않는다.

## 남은 문제와 다음 작업

1. I42 PIT fact adapter와 three-valued 조건 평가, 국면/시나리오/조건/단계 실제 소비. missing 사실의 NOT가 참으로 뒤집혀 진입하는 경우를 막아야 한다.
2. I43 pinned 관리 조건/파라미터와 명시 ScenarioChangeRequest→revision. 그 전까지 신규 증가 차단 유지.
3. 실제 복수 제안 arbitration·entry→fill→manage A/B 차이·비활성/rollback·체결 있는 durable 재기동 및 full-state/suffix 복구.
4. startup Ohlcv1m READY의 선언 tier와 실제 coverage/GAP admission 구분. 구 config/policy/engine 유지·ProtectOnly는 I43/I44.
5. I34-b 상주/supervisor/store budgets, I35 실제 desk snapshot/WS, I46 실패 행렬, I37 5일 soak/인수. operating golden 재동결·debug/release·자원 예산 실측도 미실행.
6. 기술 admission을 경제성 승격/R12 증거로 쓰지 않는다. 연구 실행기는 신규 v10/명시 registry로 별도 refreeze가 필요하다.

## 정리와 권한

공유 `rust/target`만 사용했다. 새 dependency/설치, 추가 target/worktree/다운로드, 운영 store/비밀 변경, commit/push는 없다. 시험 TempDir는 소유 fixture 수명에 따라 자동 정리한다. 기존 산출물·다른 세션 변경은 보존한다. 이번 직접 삭제/확보 용량 0B. 최종 target은 2026-10-01 08:05:07 KST 실측 6,700,858,948B(6.70GB, 8GB 미만)·8,077파일·debug 없음. TempDir 자동 정리의 해제 용량은 따로 측정하지 않았다. 추측으로 다른 세션의 cache/데이터를 제거하지 않았다.
