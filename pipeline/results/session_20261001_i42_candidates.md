# I42 — 선언 순서의 실제 recipe 후보 평가 (2026-10-01)

## 목표·반영 범위

② 전체 전략패키지 실행 환경의 다음 작업이다. 앞 recipe의 common trigger 또는 package 조건이 탈락해도 다음 pinned recipe를 평가한다. 선언 순서와 exact version, 각 recipe의 좁은 CONVICTION 구역, 공통 단계/위험/예약 경로를 유지한다. 전체 관리 연결 전의 PACKAGE_PROGRAMS_UNBOUND는 그대로다.

직전 목표 턴은 계획 정본과 패키지 교체 경계를 현재 소스에 맞춘 진행이었다. 이번 턴은 실제 후보 소비 구현이며 목표 범위를 첫 후보 평가로 축소하지 않는다. I43 이후 복구·상주·데스크·연구/패키지 생산은 남는다.

## 생산자→소비자

- compiled BundleIr의 entry 선언·recipe feeds/version/band → 새 scenario `bundle/candidates` → common qualify_stage → owner-bound evaluate_entry_program → runtime `entry/package`의 typed P2 평가/거부 기록 → 첫 적격 recipe/policy/hit → 기존 intent·공통 capital/reserve/approval·shadow 경로다.
- False/Unknown·미발화·구역 부적격은 뒤 후보를 평가한다. 첫 적격 후보에서 평가를 멈추며 그 후보의 context/policy를 intent cap에도 사용한다. 공통 카드/단계 선택·활성/capability·수명 review·event window·working orders·budget·kill/final approval을 별도 우회하지 않는다.
- 카드당 feed/ATR·track event history·현재 trend/grade/alignment/capability 사실을 한 번 준비해 후보들이 공유한다. 새 executor·폴백·새 데이터 수집/상주 loop는 없다. 속도 개선 수치는 측정하지 않았다.
- trigger가 없는 후보와 이미 소비된 hit도 `crypto.v3.package_candidate_rejection.v1`로 full pin·card/revision·recipe/stage·원인을 남긴다. 실제 qualified program은 기존 `crypto.v3.package_entry.v1`과 execution_ready를 유지한다. K::PackageEvaluated의 기존 P2/shedding/원장 예산 경로를 사용한다. 큰 trace/CAS·상주 bytes/day 인수는 남는다.
- 기존 `trigger/series.rs`의 compute_consume_key/build_trigger_event는 track/stf/episode/touch/kind/event/triggerTF/bar-close로 키를 만들며 recipe가 포함되지 않는다. 기존 TriggerLedger/intent 소비를 그대로 재사용하고 신규 소비 저장을 추가하지 않는다. 선택/False/Unknown 자체는 소비하지 않고 Post와 room-gate Skipped는 기존 T67대로 소비한다. 다른 recipe의 동일 사건도 같은 키로 차단한다.
- engine v15/참조 A·B 0.7.0 소스를 추가했다. 과거 12개 버전 36파일의 byte/hash baseline을 확보했고 compile/verify 뒤 다시 대조한다. archive 허용은 v14를 추가하며 과거 frozen body를 현재 engine으로 재컴파일하지 않는다. fixture count는 14, frozen cap은 기존 256KiB 유지, 운영 assembly budget은 변경하지 않았다.

## 검증 진행·확인 한계

선택 clippy(lib/bin·bundle_candidates/bundle_entry/bundle_stages/package_binding/strategy_registry/kernel_reuse), --locked --offline --release -j 2, handle 73033: terminal exit 0, 18.57s.

선택 scenario 8 target release 첫 회귀(handle 23594): terminal exit 1, build 2m33s. book_trigger_adapter 2 및 새 후보 시험 중 False/Unknown·선언 순서와 CONVICTION 2건 pass. 중복 시험의 잘못된 recipe별 consume-key 가정(assert_ne)이 실제 공통 키에 반하여 실패했다. 생산 키 생성자를 확인하고 신규 중복 ledger 구현을 제거했다. 시험은 서로 다른 recipe의 동일 키를 확인하는 실제 계약으로 수정하며 기존 계약을 약화하지 않는다. 아직 실행되지 않은 뒤 target을 통과로 기록하지 않는다. 최종 회귀 결과는 아래에 기록한다.

pure production evaluator/intent 및 기존 runtime 격리 회귀는 정상 warm-history→full Kernel 신규 주문/체결/관리·원장→desk 통합 인수를 대체하지 않는다. 신규 실행 차단을 해제하지 않는다. 후보 실패를 전략 경제성이나 전체 플랫폼 완료로 읽지 않는다.

수정 후 scenario 8 target 회귀(handle 22075): terminal exit 0, rebuild 2m21s. book_trigger_adapter 2·bundle_candidates 3·bundle_entry 6·bundle_stages 5·entry_intent 13·recipe_packages 15·scenario_book 23·trigger_grammar 22 pass. 이 시점의 새 후보 3건 결과이며 이후 추가한 버전 불일치/future feed 1건은 별도 최종 실행을 요구한다.

추가한 격리 actual P2 writer 시험은 기존 qualified receipt와 생산 후보 평가기의 STFGapped 거부 record를 한 원장에 기록·조회·체인 검증한다. store roundtrip이며 full warm-history Kernel 인수로 확대하지 않는다. `FunnelLedger::record_step`의 정적 대조에서 trigger/economics 등 attempts의 stage_reasons는 카드 생성/종결 identity와 분리되어 있음을 확인했다.

최종 source의 선택 clippy(lib/bin·crypto-py 포함 및 관련 6 target, handle 62236): terminal exit 0, 16.01s. 신규 ledger/intent 소비 변경은 제거됐고 기존 recipe-independent 소비 키를 재사용한다. 이후 source 변경 없이 runtime/scenario 7 target no-run release build(handle 31709)를 진행 중이다. 운영 lake를 읽는 kernel_order/kernel_stage 전체 target은 실행하지 않는다.

no-run(handle 31709)은 terminal exit 0, 10m37s이다. 새 exe mtime 12:08:10·18,891,264B를 확인하고 offline bundle compile/verify를 실행했다. 과거 12개 unchanged·신규 0.7.0 두 개 written, verify 14/14 match. 이전 36개 TOML/IR/manifest의 byte/hash 변경 0. 실제 14 frozen IR 합계 234,925B로 fixture의 기존 262,144B 상한 안이다. A fingerprint = 1d0019d108f07a4660805adeb9c0f7f5d800b3cf65fcd472ed06a34f138fcdb1, B = 8cfb0c71705ea25de8024b54b6d5a9c6bd8c1787205a1b912683f1c391ccfcf2.

빌드가 terminal인 뒤 새 store 시험의 missing STF 상태를 명시했다. fixture의 feed helper는 기본 STF Ready를 주므로 기대한 STFGapped에 실제 Missing을 공급한다. 실행 전에 입력을 정합시킨 수정이며 거부 계약을 완화하지 않았다. 최종 17 target 회귀(handle 16335)는 실행 중이고 결과는 terminal 뒤 기록한다.

최종 17 target(handle 16335)은 terminal exit 0, fixture/추가 대상 rebuild 4m10s. approval 13·reservation 8·arch_deps 18·arch_kernel_purity 15·bundle_cli 3·kernel_reuse 5·package_binding 17·strategy_registry 6·book_trigger_adapter 2·bundle_candidates 4·bundle_entry 6·bundle_stages 5·entry_intent 13·recipe_packages 15·scenario_book 23·trigger_grammar 22·no_private_capability 7 pass. 새 네 후보 계약과 실제 qualified/미발화 P2 writer roundtrip이 포함된다. 전체 주문/체결/관리의 정상 신규 경로를 실행한 것으로 기록하지 않는다.

missing STF fixture 보완까지 반영한 마지막 선택 clippy는 terminal exit 0, 1.97s. 변경 production 파일의 safety_invariant_check --skip-env-keys --paths는 PASS/exit 0이며 이후 production source 변경 없음. 새 소비 저장은 없고 기존 TriggerLedger/intent 의미는 보존했다. 코드/시험/참조 0.7.0·PLAN/상세 계획/ARCH/STATUS와 기존 파생 화면이 이번 반영 범위다. 다른 dirty 파일은 이번 변경으로 주장하지 않는다.

## 남은 인수·정리

다음은 승인 schema의 남은 조건 근거(생산자→retained input→소비자)·정상 history/capability/여러 패키지 중재 인수와 I43 실제 관리/revision이다. winning recipe의 실제 신규 거래→체결/관리 핀 전달, full-state/suffix, 상주·desk·공유 계좌/정산/실패·soak는 열린 계약이다. 앞 후보 평가/작은 writer 시험을 이 계약 전체의 인수로 바꾸지 않는다. 경제성·새 운영 상태·golden/debug-release 재동결은 미실행이다.

12:13:29 release 6,843,798,488B·8,211파일, C: 여유 312,671,698,944B. 우리 Cargo handle들은 terminal이다. 공유 target·과거 불변 버전·기존 미커밋 변경을 유지한다. receipt TempDir와 최종 문서 검증/자원은 종료 전 도구 출력으로 확인한다. 새 scratch/worktree/빌드 사본/다운로드·운영/비밀/의존 설치·commit/push 없음. 직접 삭제/확보 용량 0B, 자동 TempDir 정리의 확보 용량은 별도 측정하지 않았다.

12:16:50 최종 정리 실측: receipt 소유 prefix TempDir 잔여 0·debug 없음·C: 여유 312,437,665,792B. 기존 생성기로 계획 파생 화면 5장 재생성 exit 0. 12:17:40 최종 `--check` exit 0, parse/evidence/state mismatch 0. bigpicture 147,790자/120,000자 기존 경고는 유지하고 browser visual QA를 수행한 것으로 기록하지 않는다. source/doc/파생 화면 tracked scoped diff whitespace exit 0, 신규 source/세션을 포함한 명시적 행 검사 source_evidence_whitespace_errors=0·exit 0. 추가 Rust 빌드/회귀 반복 없이 다음 조건 근거/관리 인계로 진행한다.

## 자원·권한

11:50:13 KST 호스트 실측: shared release 6,804,449,162B·8,188파일·debug 없음, C: 여유 312,849,088,512B. build는 기존 shared rust/target 하나·기존 dependency를 사용한다. 활성 Cargo 동안 source를 수정하지 않는다. 운영 store/봇/collector/live replay·kill/비밀·외부 skill/MCP·설치·commit/push 없음. 새 scratch/worktree/build 사본/download 없음. 직접 삭제/확보 용량 0B. 최종 결과와 정리는 terminal 확인 뒤 기록한다.
