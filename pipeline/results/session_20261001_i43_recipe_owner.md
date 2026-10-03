# 2026-10-01 — I43 관리 소유 recipe 신원 연결

## 목표와 확인한 결함

② 전체 패키지 실행 환경의 I43 관리 소비를 준비한다. 실제 소스 추적에서 I42 후보 평가의 winner recipe는 TriggerHit/평가 기록에는 있지만 PostedStage→EntryCandidate→CampaignPin/OrderIntentBody에는 별도 선택 신원으로 보존되지 않았다. 허용 recipe_versions 집합을 실제 관리 소유 recipe로 대체할 수 없어 이 연결을 먼저 구현했다. 전체 패키지 관리·신규 거래 인수 완료는 아니다.

## 반영한 계약

- scenario bundle/binding: 선택한 ID가 허용 집합의 정확한 단일 버전이고 봉인 본문과 일치할 때만 bind한다. 집합의 첫 항목으로 추측하지 않는다. read_management_recipe는 캠페인의 entry_recipe를 읽으며 누락·모호함·버전 변경은 거부한다.
- runtime entry: 선택 신원은 intent 소비 전에 bind해 PostedStage→EntryCandidate→승인 주문으로 전달한다. reserve/approve 전에 candidate의 package/recipe 신원을 재확인한다.
- CampaignPin.entry_recipe는 첫 승인 진입에서 고정한다. 후속 단계는 원래 관리 owner를 덮어쓰지 않는다. 각 OrderIntentBody.recipe는 그 단계의 실제 선택을 보존한다. PYRAMID는 캠페인의 원래 owner를 정확한 본문에서 읽는다.
- OrderIntent/ShadowOrderCreated의 recipe 및 CampaignOpened/Closed의 entry_recipe를 기존 durable payload에 추가한다. 선택 신원은 최종 주문의 정준 해시에도 들어간다. effect 경계는 package/캠페인 pin·정확한 recipe·PYRAMID owner 일치를 확인한다. 새 executor·중복 소비 저장은 없다.
- 새 optional 필드는 default/skip-none으로 과거 기록의 decode/정준 본문을 보존한다. 과거 None은 선택한 관리 owner의 증거가 아니며 신규 runtime 증가를 허용하지 않는다. 보호/감축의 기존 경로는 유지한다.
- 의미 버전은 engine v16, 참조 A/B 0.8.0 DRAFT·UNMEASURED. 이전 14버전의 42개 TOML/IR/manifest 파일은 변경 전 byte/hash 기준선을 확보했다. 신규 버전 compile/verify와 불변 대사는 빌드 뒤 수행한다.

## 변경 범위

생산 코드: domain campaign/shadow; scenario bundle/binding 및 모듈 등록; runtime entry mod/trigger/sizing/approve/pyramid, effects mod/orders, booking, payload, engine version, archive loader. 참조 A/B 신규 0.8.0 선언.

검증 재료: scenario bundle_candidates, domain contracts_campaign_shadow, runtime package_binding/strategy_registry/kernel_reuse/package_programs, package_binding_fixture catalog 및 교체 fixture, kernel fixture, campaign approval/manage_grammar/promotion, scenario book fixture, shadow fixtures와 runtime order/event-window fixture의 새 필드 정합. 기존 promotion fixture 함수 본문에 있던 잘못된 package 필드 행도 제거했다. 이전 미커밋 기능을 일괄 되돌리지 않는다.

registry 격리 fixture는 현재 버전과 최초 0.1.0 archive를 명시 선택한다. 기존 256KiB 상한과 production budget은 유지한다. 전체 archive 보존/검증은 bundle CLI 경로로 별도 확인한다. archive 버전 증가를 이유로 registry memory 합격선을 늘리지 않는다.

## 초기 검증 기록

- clippy(lib/bins, bundle_candidates/contracts_campaign_shadow/package_binding/strategy_registry, locked/offline/release -j2, -D warnings): exit 0, 22.18s.
- 선택 20 target의 --no-run 빌드 진행. 실제 시험 결과·신규 bundle compile/verify·42파일 불변 대사는 아직 이 기록 시점에 미확인이다.
- scoped git diff --check: exit 0. 기존 LF/CRLF 안내는 공백 오류와 구분한다.

## 1차 시험 결과와 추가 보완

--no-run 36449는 exit 0, 13m06s에 20 target 실행 파일을 생성했다. 1차 실제 실행 52812는 exit 0이다. approval 13, manage_grammar 14, promotion 7, reservation 8, contracts_campaign_shadow 7, contracts_map_scenario 9, arch_deps 18, arch_kernel_purity 15, bundle_cli 3, kernel_reuse 5, package_binding 17, strategy_registry 6, bundle_candidates 5, bundle_entry 6, bundle_stages 5, entry_intent 13, recipe_packages 15, scenario_book 23, trigger_grammar 22, no_private_capability 7을 실행했다. 수치가 전체 환경 완료의 근거는 아니며 해당 입력/계약 범위의 증거다.

bundle compile exit 0: 과거 14 unchanged·신규 2 written. verify exit 0: 16/16 match. 이전 42파일 byte/hash 대사 변경 0. 새 A fingerprint `f03a80cee6a6a6c8b45205552d7d11038b52ae127b702052441792965111cdba`, B `d0e9f186eb68bd0648f6e08295d7d368e255f853792226e35bc7f90c04fd80b8`. 전체 16 IR은 268,488B이므로 registry fixture는 현재+최초 archive를 선택하며 256KiB 상한을 늘리지 않았다.

소스 재검토에서 기존 캠페인의 owner 존재만 보는 검사를 정확한 본문/허용 집합/단계 검사로 보완했다. validate_increase_recipe를 예약 전과 effect 경계에 공통 사용하고 후속 BUILD는 다른 허용 recipe를 사용하되 owner를 유지, PYRAMID의 owner 변경·역사 owner 누락·변경 버전·누락 stage를 거부하는 의미 시험을 추가했다. 교체 fixture의 card allowed/pinned recipe와 campaign owner도 정합시켰다. 1차 시험 결과를 이 후속의 실행 결과로 전용하지 않는다.

후속 clippy 78632 exit 0, 12.12s. 최종 52002 exit 0, 9m20s 빌드 후 실제 kernel_reuse 5·package_binding 17·strategy_registry 6·bundle_candidates 6·bundle_entry 6·no_private_capability 7 통과. 뒤 후보의 실제 선택 바인딩, 모호함/변경 버전/owner 부재 거부, 후속 BUILD와 PYRAMID owner 구분, 부분체결 prefix의 실제 kernel 교체 후 owner/보호 보존을 확인했다. 새 관리 조건 evaluator나 전체 신규 거래의 증거로 확대하지 않는다. 후속 생산 코드 safety invariant check PASS/exit 0. 최종 새 바이너리의 bundle verify exit 0, 16/16 match.

## 남은 작업과 실행 경계

새 신규 진입→승인→체결에서 시작하는 원장 전체 인수는 미실행이다. 이번 교체 fixture는 복원한 캠페인/주문 prefix의 신원 보존을 검증하며 정상 warm-history 신규 진입을 대체하지 않는다. PACKAGE_PROGRAMS_UNBOUND 유지. I42 조건 지원/정상 history·여러 패키지 중재, I43 실제 management axes/program 소비·revision/late fill 정합, I44 full-state 복구, 상주/desk/failure/soak·연구/패키지 생산은 계속 열린다. 운영 golden 재동결·debug/release 대조·상주 예산·경제성·봇 상태는 새로 측정하지 않았다.

기동/중지/kill·실주문·운영 데이터/비밀 변경·설치·commit/push 없음. shared rust/target 하나를 사용했다. 12:40:17 KST 빌드 중 release 6,786,317,361B·8,215파일. 신규 scratch/worktree/build 사본/download 없음. 직접 삭제/확보 용량 0B. 최종 시험·자원·정리는 뒤에 기록한다.

최종 자원/정리(13:09:55 KST): shared release 6,855,166,423B·8,231파일, debug 없음, C: 여유 312,051,421,184B. 이번 시험의 소유 prefix TempDir 잔여 0. 자동 TempDir 정리의 확보 용량은 별도 미측정이며 직접 삭제/확보는 0B. 공유 target과 기존 미커밋 변경을 보존했다. Cargo/clippy 시험 세션은 모두 terminal이며 새 runtime/collector 기동은 없다. 문서/파생 화면의 최종 검증은 다음 마감 기록으로 남긴다.

문서 마감(13:13:23 KST 실측): PLAN/ARCHITECTURE/상세 계획/STATUS를 현재 owner 연결·최종 시험·남은 작업과 정합시키고 기존 생성기로 파생 화면 5장을 갱신했다(exit 0). 최종 --check exit 0, parse_failures/evidence_missing/state_mismatch 모두 0. scoped git diff --check exit 0, 새 source/test helper/결과 및 정본 문서의 명시적 공백 검사도 오류 0/exit 0. 기존 bigpicture 147,790자/120,000자 경고는 유지했고 브라우저 시각 검수는 미실행이다. 체크포인트 70%와 전체 패키지 환경의 미완료를 구분하며 I43는 선행 연결의 🟡 상태다. 전체 목표는 계속 진행한다.
