# I42 — 패키지 단계 생략·구축 구역의 실제 소비 (2026-10-01)

## 목표·현재 판정

② 전체 전략패키지 실행 환경을 이어서 구현한다. pinned recipe의 생략 단계와 사전 등록 CONVICTION 구역을 카드 생성·재가격·runtime 단계 선택·qualification·intent 가격·BUILD 계획에 일관되게 적용한다. 새 공통 executor/위험 경로를 만들지 않으며 PACKAGE_PROGRAMS_UNBOUND 차단은 유지한다. 전체 신규 거래/관리·상주·경제성 인수가 아니다.

이전 목표 턴은 계획 정본과 현재 소스 근거를 갱신한 진행이었다. 이번 턴은 그 계획의 바로 다음 실제 소비 작업이다. 기존 미커밋 변경과 과거 불변 패키지 자산을 보존한다.

## 생산자→소비자와 변경

- recipe `StagePlan.feeds/skipped`·Management.build_zones→compiled RecipeIr→새 bundle/stages의 순수 계획 산출→RegistryCardSelector.read_stage_plan→ScenarioBook create/reprice로 연결했다. exact recipe version을 검사하고 허용된 단계만 card.stages·book.stage_plan에 남긴다. 넓은 구역이 T1에 닿아 부적격이어도 다른 좁은 레시피의 적격 구역을 숨기지 않는다. 카드의 전체 pin·recipe_versions를 변경하지 않는다.
- SCOUT input/rank 적격과 T1 앞 구조적 구역 조건은 기존 common primitive를 재사용한다. 아무 단계도 적격하지 않으면 생성은 PackageIneligible, 미체결 재가격은 명시 Invalidated로 닫는다. filled card의 I/E/기하 보존 경로는 기존 계약대로 유지하며 이 작업이 full-state 복구를 증명하지 않는다.
- runtime find_next_stage는 card.stages뿐 아니라 pinned IR의 명시 stage/recipe version/feed/skip도 확인한다. 실제 후보는 자기 recipe의 좁은 CONVICTION 구역을 읽어 qualification과 intent cap에 같은 ScenarioPolicy를 전달한다. 공통 값과 min을 취해 상한을 완화하지 않으며 원래 risk/kill/final approval guard는 유지한다.
- BUILD budget과 campaign.planned는 기존대로 해당 card.stages를 소비한다. 생략 stage의 budget은 없고 남은 stage_share·R0_plan은 원래 정책 값으로 유지한다. 생략 위험 예산의 재배분 없음. 공유 자본·reserve/approve 경로를 대체하지 않는다.
- 같은 build-zone use에 여러 band를 선언하는 모호한 입력은 compiler에서 거부하고 순수 소비자도 방어한다. 기존 9 recipe는 그대로 사용한다. 새 trait 계약을 NoPackages와 기존 grammar fixture에 명시 구현했다.
- 판단 의미는 engine v14/참조 A·B 0.6.0으로 추가한다. v9/0.1.0~v13/0.5.0 10개 자산은 덮어쓰지 않는다. 현재 참조 fixture는 12개 보존 body 예산을 선언하며 version count 12·frozen 256KiB, 운영 assembly 예산은 변경하지 않았다. 실제 frozen byte는 compile 뒤 측정한다.

## 검증 진행

초기 clippy/type 검사에서 함수 인자 과다와 Copy clone을 수정했다. 생성 준비 상태를 CreatedCard로 묶고 ScenarioPolicy는 Copy로 전달한다. 새 시험의 AnchorGeometry.mid/expect_hit 타입·Money 생성자 오류와 expect 사용은 실제 타입/기존 fixture 계약으로 수정했으며 lint/안전선/기대값을 약화하지 않았다.

선택 lib/bin/fixture cargo clippy --locked --offline --release -j 2 -p crypto-runtime -p crypto-scenario -p crypto-py --lib --bins --test bundle_stages --test bundle_entry --test package_binding --test strategy_registry --test kernel_reuse -- -D warnings: 최종 exit 0(0.72s).

선택 14 target no-run release build(handle 5479)는 동일 핸들을 terminal까지 확인했고 exit 0, 10m59s이다. 운영 lake를 읽는 kernel_order/kernel_stage 전체 target은 실행하지 않았다. 새 실행 파일 mtime 11:16:32·18,886,144B를 확인한 뒤 offline bundle compile/verify를 실행했다. 과거 10개 버전 unchanged, 새 0.6.0 두 버전 written, verify 12/12 match이다. compile 전후 과거 TOML/IR/manifest 30개 파일의 byte/hash 변경은 0이다.

새 A fingerprint = 238c3b0d16cbcf25e15fc21afafe82ff82e57eea4ccbc72251ae73a93c635feb, B = be5862e619c9bf4f5fcfa4729a3b393e6cc7b5137f02ce4f2b802c2902032199. 실제 12 IR 합계 201,362B로 이전 fixture cap 196,608B를 넘고 새 fixture cap 262,144B 안이다. 아카이브 보존에 필요한 fixture 예산 조정이며 운영 assembly 예산 변경이 아니다.

첫 회귀 실행은 reservation 8·arch_deps 18·arch_kernel_purity 15·bundle_cli 3·kernel_reuse 5 pass 뒤 package_binding의 새 시험이 실패하여 exit 1이다. package_binding의 기존 16건(실제 P2 writer roundtrip 포함)은 pass, 새 1건은 입력 compiler의 conditions.referenced 거부였다. SCOUT feed를 생략한 시험 입력에 그 단계에만 쓰는 condition이 남아 있었다. compiler 계약을 유지하고 fixture에서 fed stage/management axes의 실제 참조 조건을 정합시켰다. fixture 수정 뒤 선택 clippy exit 0(1.51s). 동일 14 target 재실행(handle 81913)은 terminal exit 0이며 최종 결과를 아래에 기록했다. 아직 실행되지 않은 뒤쪽 target을 첫 배치 pass로 기록하지 않는다.

safety_invariant_check.py --skip-env-keys --paths의 변경 production Rust 파일 정적 검사: PASS, exit 0. env/비밀은 조회하지 않았다. 이 정적 검사와 아키텍처 시험을 실제 가동/전체 거래 인수로 쓰지 않는다.

## 남은 작업과 경계

최종 회귀(handle 81913) terminal exit 0, fixture rebuild 2m13s: reservation 8·arch_deps 18·arch_kernel_purity 15·bundle_cli 3·kernel_reuse 5·package_binding 17·strategy_registry 6·book_trigger_adapter 2·bundle_entry 6·bundle_stages 5·entry_intent 13·recipe_packages 15·scenario_book 23·trigger_grammar 22 pass. package_binding의 새 registry→TOUCH 재가격→production budget 시험과 실제 P2 writer roundtrip도 pass다. raw warm-history→Kernel 신규 주문/체결/관리를 실행한 증거가 아니다.

추가 private/signing absence 검사: cargo test -p crypto-shadow --test no_private_capability --locked --offline --release -j 2, handle 83591 terminal exit 0, 7 pass. 마지막 clippy(handle 60680)는 같은 shared target lock 대기 후 terminal exit 0이다. 새 target/동시 source edit/빌드 재시작 없이 기존 핸들을 terminal까지 확인했다. 이후 source 변경 없음.

변경 코드 범위: scenario bundle/stages·mod, book/packages·create·pricing, recipe/validate/management; runtime strategy_registry/cards·entry/trigger·bundle_cli·replay/kernel_run; scenario book fixture·bundle_entry 버전·새 bundle_stages; runtime package_binding·strategy_registry·kernel_reuse 버전/예산, package_programs/mod·limits·새 stages; 참조 A/B 0.6.0 TOML/IR/manifest. 계획/구조/STATUS와 이 세션 결과·파생 화면은 검증 커서로 갱신한다. 다른 dirty 파일을 이번 변경으로 주장하지 않는다.

현재 candidate는 명시 entry 선언 순서에서 첫 구조적 적격 recipe를 평가한다. 앞 recipe의 조건/trigger가 탈락하면 뒤의 모든 실제 후보를 평가하는 전체 중재는 남는다. current hit 밖의 phase/보호/근거/앵커·방향 조건, 정상 warm-history 생산자→kernel 신규 진입→fill/manage 전체 인수, I43 핀 관리/revision, I44 full-state/suffix, 상주/desk·공유 계좌/정산/실패·최종 soak는 남는다. card→budget fixture와 actual intent primitive 시험을 full Kernel 주문/체결 실행으로 확대하지 않는다.

## 자원·권한·정리

11:06:51 KST 실측 shared release 6,730,665,096B·8,157파일·debug 없음, C: 여유 313,721,368,576B. 동일 rust/target release·기존 dependency만 사용한다. 운영 store/봇/collector/live replay·kill/비밀·외부 모델/skill/MCP·설치·commit/push 변경 없음. 새 scratch/worktree/build 사본/download 없음. 최종 자원·검증·TempDir 정리 결과는 아래에 기록했다.

11:24:30 최종 실측: shared release 6,803,791,076B·8,172파일(8GB 미만)·debug 없음, C: 여유 313,011,052,544B. 모든 우리 Cargo handle은 terminal이며 소유 receipt TempDir 잔여 0이다. 테스트 사본은 TempDir 자동 정리, 직접 삭제/확보 용량 0B. 공유 build 자산/운영 자료·다른 작업 변경 보존. source file 크기 경고선 대상은 기존 create/trigger 소유 파일을 좁게 검토했고 새 순수 stage 판단을 별도 module로 분리했다. blanket 재작성이나 기준 완화 없음. 문서/화면 최종 정합 결과는 아래에 기록한다.

최종 문서 검증: 기존 생성기로 파생 화면 5장 재생성 exit 0, `--check` exit 0(`parse_failures=0 evidence_missing=0 state_mismatch=0`). scoped tracked diff whitespace 검사 exit 0, 새 source/세션까지 포함한 명시적 행 검사 `source_evidence_whitespace_errors=0`. 기존 bigpicture 147,790자/상한 120,000자 경고는 보존했고 내용을 삭제하거나 browser visual QA를 실행한 것으로 기록하지 않는다. PLAN·상세 계획·ARCH·STATUS는 부분 검증과 남은 후보/조건/관리/전체 신규 거래 인수를 구분하며 70%/경제성/가동 상태를 올리지 않았다.
