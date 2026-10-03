# I42 — 패키지 카드 무효화·재가격 제한 (2026-10-01)

## 목표와 판정

② 전체 패키지 실행 환경의 다음 I42 소비를 진행한다. 원래 full pin의 invalidate 프로그램을 실제 ScenarioBook 수명 경로에 연결하고 생성 이후 재가격의 최소 여지 제한을 적용한다. C90-30·31 전량 완료, 전체 진입·관리·가동·경제성 완료가 아니다. PACKAGE_PROGRAMS_UNBOUND 차단 유지.

## 반영 범위

- scenario book packages: 필수 review/read_limits 계약. NoPackages는 pinned body를 대신하지 않고 명시 거부. fixture는 명시적인 문법 전용 중립 결과만 공급한다.
- package_review: 기존 카드의 원래 pin으로 invalidate 평가. 참이면 미체결 카드에 Invalidated revision, 체결 카드는 기하·핀·단계·lifecycle을 유지하고 추가 BUILD 허용을 막는 latch를 보존. 미확인은 terminal mutation 없이 신규 진입 보류, 이후 알려진 false에서 보류 해소. 이미 참이 된 latch는 자동 해제하지 않는다.
- PackageReviewRecord는 card/revision·map revision·package·입력 원자별 시각·program 결과·room/limits·허용 여부를 보존한다. 유효 기간은 다음 scenario close와 predicate observation expiry 중 이른 시각. RevisionCause::PackageEvaluation은 해당 record의 canonical digest와 시각을 가리킨다.
- 실제 registry의 retained-generation body 조회를 사용하며 현재 활성 패키지로 기존 카드를 다시 바인딩하지 않는다. caller의 barrier 뒤 평가와 다른 pin 본문은 거부한다.
- pricing/revise: 생성 후 접근 중 재가격, touch binding 및 frozen geometry의 nearer T1 계산에서 min_room_r를 common floor와 max로 결합한다. touched/filled 카드의 I/E는 기존 frozen 계약대로 보존하고 failing stage를 허용하지 않는다.
- runtime trigger·최종 BUILD posting은 일치하는 card revision/pin·시간 범위의 허용 review를 요구한다. pending BUILD는 denied/stale review를 기존 StageRecheckFailed cancel handshake로 전달한다. sweep replan과 stage room limit 계산에도 pinned floor 적용. PYRAMID/관리 조건 소비는 I43에 남으며 unbound gate로 신규 증가 전체 차단 유지.
- ReplaySink의 lifecycle receipt 메서드는 필수이며 모든 기존 sink에 명시 연결. current/catch-up kernel path에서 같은 P2 PackageEvaluated writer 경로로 전달하는 코드. 새로운 action/executor·주문 venue 경로 없음.
- engine v12와 REFERENCE_A/B 0.4.0 새 불변 선언. v9/0.1.0·v10/0.2.0·v11/0.3.0 보존. 두 registry grammar fixtures의 frozen-byte 예산은 8개 보존 버전을 담는 192KiB로 명시했다. 실측 기존 6개 IR 100,673B이며 새 2개 버전은 빌드 후 컴파일해서 실제 총량을 확인한다. 운영 assembly의 별도 예산과 인수 기준은 변경하지 않았다.

## 검증

초기 정적 검사에서 GateThresholds import 누락, ScenarioCard의 미지원 PartialEq를 가정한 시험 비교, TimeError의 BookError 변환 누락이 각각 실패했다. 올바른 import·canonical contract 비교·명시 error 변환으로 보완했고 계약/수치 합격선을 바꾸지 않았다.

최종 cargo clippy --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime -p crypto-scenario -p crypto-domain -p crypto-py --lib --bins --test package_binding --test book_trigger_adapter --test strategy_registry --test kernel_reuse --test bundle_cli -- -D warnings: exit 0. 마지막 신규 body-missing rollback 시험 포함 재확인 exit 0(1.07s).

격리 16 target cargo test --no-run release 빌드 exit 0(11m21s, handle 38024). 동일 핸들을 terminal exit까지 관측했으며 출력/관측 timeout 때문에 재시작하지 않았다.

fresh bundle compile --root strategies exit 0: 새 A/B 0.4.0 IR/manifest written, 과거 6개 버전 unchanged. bundle verify --root strategies exit 0: 8개 버전 match. 최종 8개 IR 파일 실측 총 134,236B이며 128KiB를 초과하므로 fixture 192KiB 예산의 근거를 확인했다. 운영 예산은 변경하지 않았다.

첫 격리 실행은 package_binding에서 12 pass/2 fail이었다. 첫 반례는 WITH recipe에 RANGE fixture를 공급해 생성되지 않았고, 두 번째는 standard map과 동일한 R=1400..1450을 공급해 revision이 없었다. recipe scope나 common gate를 바꾸지 않고 실제 WITH frame과 달라진 목표 구역으로 fixture를 수정했다. 해당 수명 5건 재실행 exit 0(1m25s build). 이후 frozen filled card에 새 nearer blocking view가 생긴 경우의 floor·I/E/pin/geometry 보존을 추가했고 6건 재실행 exit 0(1m50s build). synthetic 상태 변화의 available_at은 지금 시각으로 명시해 이전 관측을 소급 수정하는 입력을 피했다.

최종 선택 16 target cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime -p crypto-scenario -p crypto-domain -p crypto-store -p crypto-shadow -p crypto-campaign --test bundle_programs --test package_binding --test strategy_registry --test kernel_reuse --test bundle_cli --test scenario_book --test book_trigger_adapter --test entry_intent --test contracts_map_scenario --test contracts_campaign_shadow --test strategy_bundles --test ledger --test approval --test arch_deps --test arch_kernel_purity --test no_private_capability: exit 0, 실패 0.

target별 pass: approval 13, contracts_campaign_shadow 6, contracts_map_scenario 9, arch_deps 18, arch_kernel_purity 15, bundle_cli 3, kernel_reuse 5, package_binding 15, strategy_registry 6, book_trigger_adapter 2, bundle_programs 5, entry_intent 13, scenario_book 23, strategy_bundles 7, no_private_capability 7, ledger 14. 운영 레이크 kernel_order/kernel_stage 전체 target은 실행하지 않았다.

최종 clippy는 앞의 lib/bin 및 test 범위·crypto-py 소비자를 포함해 exit 0(1.06s). safety_invariant_check.py --paths <변경 경로> --skip-env-keys exit 0 PASS. 이 정적 스캐너를 Rust 가동 증거로 대체하지 않는다.

## 남은 범위

recipe condition 전체 속성·선행/reset/consume와 stage program 실제 소비, 정상 생산자 및 capability coverage/PIT 전체 Tape, package management/revision, 실제 신규 entry→부분체결→관리/교체→durable 재기동, full-state/suffix·상주/Desk·장애/soak 인수는 남는다. 이번 순수 book의 FillFact를 실제 체결/보호 원장 증거로 확대하지 않는다. runtime의 새 trigger/post/sweep/cancel guard와 kernel→writer 평가 기록은 전체 양성 E2E 인수로 이어서 확인해야 한다. 큰 trace의 16KB/content-addressed 계약과 운영 golden/debug-release/성능 실측도 남는다.

## 권한과 재료 정리

공유 rust/target release 한 개·기존 lock/cache 사용. dependency 설치/변경·운영 store 복사·외부 모델 전송·비밀 변경·bot/collector/live-store replay 기동·kill 해제·commit/push 없음. 새로운 scratch/worktree/download/build 사본을 만들지 않았다. fixture TempDir 자동 정리 외 직접 삭제 0B이며 확보 용량은 미측정.

최종 자원 실측 2026-10-01 09:46:52 KST: shared release target 6,731,798,413B(6.73GB·8GB 미만), 8,115파일·debug 없음, C: 여유 317,197,955,072B. crypto command line의 cargo/rustc는 조회에서 미발견. 소유 시험 TempDir 자동 정리 외 직접 삭제 0B·확보 용량 미측정. 공유 빌드/새 불변 패키지 artifacts는 보존하며 불필요한 scratch/worktree/target 사본 없음.

## 문서·파생 화면 정합

PLAN.md·ARCHITECTURE.md·plan/scenario_first_v3.md·aibrain/state/STATUS.md에 I42 부분 진행과 남은 진입/관리·복구·상주·데스크·연구 인수를 반영했다. 기존 생성기로 HTML 5개를 갱신했고 build_cryptoplan.py 및 --check 모두 exit 0: parse_failures=0 evidence_missing=0 state_mismatch=0. 기존 cryptoplan-bigpicture.html 크기 경고(147,790자 > 120,000자)는 남으며 브라우저 시각 검수는 실행하지 않았다. 표시 70%는 기존 체크포인트 기록이며 전체 패키지 환경 완성률이 아니다.

선택 변경 경로의 git diff --check exit 0. 신규 소스·fixture·artifact·세션 결과의 별도 공백 검사 위반 0. 운영 기동·패키지 활성화·전체 환경 인수로 확대하지 않는다.
