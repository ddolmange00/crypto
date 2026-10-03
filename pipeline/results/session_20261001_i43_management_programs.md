# 2026-10-01 — I43 원래 관리 owner의 프로그램 실제 소비

## 목표와 확인 범위

② 전체 전략패키지 paper-shadow 환경 완성을 진행한다. 직전 I43 owner 연결을 재사용하고 pinned BundleIr.management의 build/pyramid/promote/replan 조건을 공통 관리 판단에 소비시킨다. 실제 소스 대조에서 R11 ACCEPT와 전용 R14~R17 양쪽의 선택 행동을 확인했다. 이 작업은 조건/관리 전체 및 상주/데스크 인수가 아니다.

## 반영한 동작

- scenario bundle/management: 정확한 CampaignPin.entry_recipe 본문을 읽고 네 postfix 프로그램을 평가한다. True만 선택 행동을 허용한다. recipe의 DECLARED pyramid/events까지 함께 확인하여 ACCEPT와 PULLBACK 경로를 구분한다. 주문/리스크 승인 권한은 없다.
- campaign ManageInput.permissions: 동일 manage_decide의 R11 ACCEPT·can_promote·R15 PYRAMID·R16 BUILD·R17 REPLAN에 적용한다. 선택 행동이 모두 거부돼도 ACCEPT의 보호선 조정/취소, 감축·비상 종료·재무장·ratchet은 공통 우선순위대로 계속한다. 새 executor·환경 플래그·우회 경로 없음.
- runtime manage/package: 실제 registry의 원래 pinned 본문, 확정 trend cache/정렬·grade·capability·card variant를 읽는다. 선택 허용을 ManageInput에 넣고 BUILD 거부를 해당 카드의 후속 entry 차단에 전달한다. 본문/owner 오류는 DENIED 및 기존 R10 UNKNOWN_UNSUPPORTED 증가 차단으로 처리하고 common 보호/감축을 유지한다. 실제 fingerprint 불일치로 가장하지 않는다.
- management_conditions: 현재 지원 소비는 STF/BAR/ENTRY_ZONE/WITH_CARD/CLOSED_BAR/BAR_CLOSE/NEXT_STF_CLOSE의 PULLBACK_RESUME와 선행 NEW_SWING_CONFIRMED다. 실제 공통 confirmed-pivot producer의 확인봉 참조/종가/내부 pivot 가격을 전달한다. 다른 관리 조건은 Unsupported이며 기본 False로 만들지 않는다. 미래·만료·다른 심볼/TF·캠페인 전·선행 순서 위반은 Unknown/거부다. 가격 극점 시각을 확인 시각으로 쓰지 않는다.
- 기존 pullback producer에서 확인봉 누락을 self.at으로 메우던 값을 제거했다. 실제 확인봉 시각이 없으면 proof를 만들지 않는다.
- PackageEvaluated P2에 crypto.v3.package_management.v1 신원/입력 확인봉/평가/거부 사유를 기록한다. 최초·허용/거부 변화·실제 sTF close에만 기록하며 같은 상태의 매 분 전체 trace를 append하지 않는다. 마지막 허용/거부는 기존 campaign memory 및 decision summary digest에 포함한다. full-state 복구는 I44 잔여다.
- 판단 의미 변경으로 engine v17/참조 A·B 0.9.0 DRAFT·UNMEASURED를 추가했다. 기존 16버전 48 TOML/IR/manifest의 변경 전 byte/hash 기준선을 확보했다. 기존 출력은 덮어쓰지 않는다. 현재+최초 archive fixture 선택과 기존 256KiB registry 예산은 유지한다.

## 변경 범위와 검증 경계

생산 코드: scenario bundle management/management_conditions와 등록; campaign manage input/rows/cells; runtime manage package/input/mod/facts, campaign memory, config check fixture, engine version/archive loader. 신규 참조 선언 A/B 0.9.0 및 current-version 시험 참조를 정합했다. 기존 dirty worktree의 다른 변경을 보존했다.

시험: bundle_management는 정확 owner/False/Unknown/미래/만료/프로그램 index/PYRAMID 선언 경로/실제 확인봉 sequence를 검증한다. manage_grammar는 R11와 전용 행의 선택 행동 거부 및 공통 보호/취소/감축/재무장/비상 종료를 검증한다. package_programs/management는 실제 편집 선언→컴파일 본문→registry→복원한 재고의 kernel 관리→P2 writer/read roundtrip과 동일 분 trace 미누적을 검증한다. 정상 history에서 첫 신규 주문부터 체결/관리하는 통합 시험을 대체하지 않는다.

초기 clippy는 unused input 인수를 발견해 실패했다. 미사용 인수를 제거한 후 동일 clippy(lib/bins 및 bundle_management/manage_grammar/package_binding, locked/offline/release -j2, -D warnings) exit 0, 5.93s. 생산 변경의 safety invariant check(--skip-env-keys) PASS/exit 0. Scoped tracked git diff --check exit 0. 선택 15 target 실제 cargo test는 session 71103에서 빌드 중(13:39:31 KST 기준)이며 실행 결과는 아직 미확인이다. 새 IR compile/verify·48파일 불변 대사는 신규 바이너리 생성 뒤 확인한다.

## 남은 작업

I42의 조건별 실제 근거/정상 warm-history/여러 패키지 중재, I43의 5개 관리 축 및 나머지 condition 소비·PYRAMID 구역/익절/러너 선언·revision/취소/late fill 정합, 첫 전체 신규 거래·readiness 인수, I44 복구 및 상주/desk/failure/soak·연구/패키지 생산은 남는다. PACKAGE_PROGRAMS_UNBOUND는 유지하며 이번 네 관리 필터 소비를 전체 관리 readiness로 표시하지 않는다. 운영 golden 재동결/debug-release 대조/상주 예산/경제성·운영 상태는 새로 확인하지 않았다.

기동/정지/kill/실주문/운영 데이터·비밀 변경/설치/commit/push 없음. shared rust/target 하나 사용, 신규 scratch/worktree/build 사본/download 없음. 직접 삭제/확보 용량 0B. 시험 TempDir와 최종 자원/검증 결과는 마감 때 기록한다.

## 최종 실행 결과

첫 71103은 12m11s 빌드 뒤 approval 13 통과, manage_grammar 16 통과/1 실패에서 exit 1이었다. 새 감축 fixture가 대기 익절 수량 0인데 감축을 기대한 것이 원인이었다. 기존 T1_NEAR_REJECT는 대기 TACTICAL 미체결 수량을 감축하므로 그 입력을 실제 0.4 대기 수량으로 정합했다. 생산 계약이나 구현을 시험에 맞춰 완화하지 않았다. 이 첫 실행을 나머지 target 통과 증거로 쓰지 않는다.

최종 95293은 13.40s 재빌드 뒤 exit 0: approval 13, manage_grammar 17, reservation 8, arch_deps 18, arch_kernel_purity 15, bundle_cli 3, kernel_reuse 5, package_binding 18, strategy_registry 6, bundle_candidates 6, bundle_entry 6, bundle_management 3, bundle_stages 5, strategy_bundles 7, no_private_capability 7을 실제 실행했다. 단순 개수 대신 실제 False/Unknown/owner 오류·선택 행동 경로와 의무 보호·관리 receipt/미누적 동작을 이 범위의 증거로 사용한다.

명령은 `cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime -p crypto-scenario -p crypto-campaign -p crypto-shadow --test bundle_management --test manage_grammar --test package_binding --test strategy_registry --test kernel_reuse --test bundle_cli --test bundle_candidates --test bundle_entry --test bundle_stages --test strategy_bundles --test approval --test reservation --test no_private_capability --test arch_deps --test arch_kernel_purity`였다. fixture 수정 뒤 동일 clippy 최종 exit 0, 0.74s. 생산 코드는 앞 safety PASS 뒤 변경하지 않았다.

신규 v17 바이너리로 bundle compile exit 0(기존 16 unchanged·신규 2 written), verify exit 0(18/18 match). A 0.9.0 fingerprint `502cdb8cf450c632de226e9eac60c675f7c6831a6b747c2ba9fa108e2c13c97d`, B `eeb4f7d75d4450a5befefa9a7519b7e9c36a82c56411d8ac97efdd5f75dad4d7`. 변경 전 48파일의 byte/hash 대사 변경 0. 새 IR은 회귀 실행 전에 생성 완료했다.

최종 자원/정리(13:54:59 KST 실측): release 6,867,989,105B·8,244파일, debug 없음, C: 여유 309,973,671,936B, 새 바이너리 18,927,104B. 이번 소유 시험 prefix TempDir 잔여 0. 직접 삭제/확보 0B이며 TempDir 자동 정리의 확보 용량은 별도 미측정이다. Cargo/clippy 모두 terminal. 운영 기동/상태 변경·가동/경제성 인수 없음. 문서 마감 검증은 아래에 기록한다.

문서 마감(13:58:49 KST 실측): PLAN/ARCHITECTURE/상세 계획/STATUS에 이번 부분 소비와 다음 인계를 반영하고 이전 owner 기록은 당시 이력으로 보존했다. 생성기로 파생 HTML 5장 갱신 exit 0, 최종 --check exit 0(parse_failures/evidence_missing/state_mismatch 모두 0), scoped tracked git diff --check 및 새 소스/시험/결과·정본의 명시 공백 검사 오류 0/exit 0. 기존 bigpicture 147,790자/120,000자 경고 유지, 브라우저 시각 검수 미실행. 전체 I43/C90-32·33 인수나 눈금 완료/경제성으로 올리지 않았다. ② 전체 환경→① 연구→여러 ③ 패키지의 전체 목표는 계속 열린다.
