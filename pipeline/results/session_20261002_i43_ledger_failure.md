# 2026-10-02 I43 — actual revision 원장 hard failure 경계

## 목표·확인 범위

대표님 지속 목표 ② 전체 패키지 paper-shadow 실행 환경/데스크→① 동일 커널 연구→여러③을 진행한다. 이전 턴은 actual revision 후 취소/예약/보호와 원장 연결 증거가 늘어난 진척이다. 다음 I43 항목인 hard writer failure와 revision 확정 경계를 격리 입력에서 재현한다. 정상 신규 승인·운영 가동·full-state/suffix 복구를 이번 시험으로 대체하지 않는다.

## 재현과 원인

- 기존 actual revision/취소 시험의 input 생성 부분을 build_revision_fixture로 추출해 새 ledger 시험과 공유했다. 같은 합성 이력·주입 지도·native target ACCEPT·승인 주문 복원 계약을 유지한다. 새 파일=rust/crypto-runtime/tests/package_programs/scenario_changes/ledger.rs. 새 backlog/의존/실행 adapter는 없다.
- FailedRevisionSink는 실제 CHANGE_REQUEST 원인의 ScenarioRevised가 P2 write batch에 도달했을 때만 hard failure를 반환한다. P0 등 이전에 받아들인 기록은 되돌리지 않는다. 실패 직전 원래 주문의 pin/예약, kernel DecisionSummary, 실패 뒤 이미 commit된 chain을 구분해 확인한다.
- 준비0aca4f exit1 E0308: TransitionRecord.payload는 serde_json::Value이며 문자열이 아니다. 그대로 읽도록 정정했다. actual98705/d468e0 exit1(build2m36s·7.89s): 실제 revision write failure 도달·DecisionSummary 미commit·원래 예약 보존 assertions 후 다음 barrier의 명시 Ledger 거부 기대가 실패했다.
- 반환값 진단을 추가한 actual66971/420baf exit1(build2m28s·7.50s): sink만 None으로 바꾸자 다음 barrier가 Ok로8개 기록을 반환했고 entry/current management revision은 둘 다2였다. 원장 실패 직전 처리된 scenario lane과 미commit campaign 상태를 sink 교체만으로 재개하는 실제 결함이다.
- 코드 경로: Kernel::step은 lane/scenario 작업 뒤 LedgerTask::submit, 그 성공 뒤 DecisionState commit이다. 이전 LedgerTask::submit은 Failed를 Err로 반환했지만 다음 validate_capacity에는 실패 기억이 없었다. replace_sink도 재개를 막지 않았다. 기존 문서의 "failed sink stops the run" 계약을 실제 인스턴스 경계에 강제한다.

## 반영·검증 전 상태(05:53 KST)

- kernel/ledger.rs는 bounded failed 원인 하나를 보존한다. hard failure 뒤 step 진입·submit·checkpoint를 명시 Ledger 오류로 거부한다. replace_sink/restore_chain은 이 실패를 해제하지 않으며 새 검증 복구가 만든 Kernel을 사용해야 한다. 실패 시 실제 남은 queue/commit report도 갱신한다.
- checkpoint writer의 Failed도 동일하게 고정한다. Lagging은 기존 bounded queue·다음 flush 경로로 유지한다. kill/한도/보호/회계·원장 append-only 계약을 바꾸지 않는다. 실패 인스턴스의 보호전용 takeover/상주 및 전체 복구 인수는 후속 I44/I34-b 범위다.
- 실행 의미 변경으로 engine v33·참조 A/B0.25.0 source를 추가했다. v32까지 archive primitive를 인정하고 과거48버전144파일을 봉인 전 baseline으로 확보했다. 현행 metadata fixture9개는 새 버전으로 맞췄다. 과거 source/IR/manifest를 수정하지 않았다. 새 IR/manifest는 fresh CLI 빌드 뒤 생성한다.
- 변경 production=kernel/ledger.rs·replay/kernel_run.rs·bundle_cli.rs, actual test fixture/module2개와 metadata fixture9개, 새 A/B source2개다. 당시 CLI build48074/605a3a가 live이며 새 source의 동작/clippy/safety·bundle compile/verify는 아직 마감 전이다. 이후 terminal 기록으로 대체한다. PACKAGE_PROGRAMS_UNBOUND 유지, 전체 I43/②/목표는 미완이다.

## 다음 인수·정리

수정 후 actual hard failure의 재호출 차단, 원래 revision/취소 회귀, 일시 지연과 hard failure의 구분, metadata/immutable assets를 검증한다. 이어 post-terminal 새 체결의 내부 shadow 생산·보존·합류/보호→필수 선언 readiness→정상 첫 거래→I44/상주/desk/전체②→①→여러③을 진행한다. 새 scratch/worktree/build 사본/download·운영 자료 사본을 만들지 않았다. shared rust/target을 사용하며 중간 직접 삭제/확보0B다. 운영 기동/kill·비밀/설치·FINAL·commit/push 변경0이다.

## 1차 인수와 thin restore 경계 보완

- fresh CLI48074/3db2f3 exit0(build4m39s), bundle compile50버전=48unchanged/2written·verify50match. 기존144파일의 크기/SHA256 변경0, 새 A/B0.25.0의 source/IR/manifest6파일만 추가했다.
- runtime 선택6target34954/54d50e exit0(build7m15s). package_binding39건·29.04s에서 actual hard failure/checkpoint pointer failure/일시 지연3시험과 기존 관리·revision·취소 계약을 통과했다. arch_deps/arch_kernel_purity/bundle_cli/kernel_reuse/strategy_registry도 통과했다. runtime lib+같은6target clippy0199c4 exit0(8.69s).
- scenario bundle_entry/bundle_management/bundle_stages24820/ebad66 exit0(build1m33s), 해당 lib/3target clippy2cb6e1 exit0(1.21s). 이후 scenario source/fixture는 수정하지 않았다. 1차 safety33778/2ff4db PASS·fmt14경로 exit0.
- 추가 코드 대조에서 실패 latch가 유지되어도 기존 thin restore가 state/chain/미commit queue를 덮어쓰는 경계를 확인했다. restore_state가 기존 상태와 같은 값을 받던 1차 시험은 이 손실을 구분하지 못했다. Kernel::restore_state와 LedgerTask::restore_chain은 hard failure instance에서 입력을 반영하지 않도록 보완했다. API/healthy fresh-kernel 복원 계약은 유지하며 verified recovery가 새 Kernel을 만들어야 한다. production 변경 범위에 kernel/mod.rs를 추가한다.
- actual hard failure 시험은 이제 주문/캠페인이 빈 합성 복원 상태·genesis chain·None 시각을 전달한다. 실패 직전 state/실제 committed chain/미commit queue report가 그대로 유지되고 후속 barrier가 verified recovery required로 거부되는지 확인한다. 운영 상태/원장을 편집하지 않았다. 강화 후 runtime6target29769의 결과는 다음 terminal 기록을 따른다.
- 최종15소유 Rust경로 fmt ea534f exit0, production4+새시험 safety41933/d14039 PASS. 150자산을 다시 대조해 과거144파일 및 새 자산의 크기/SHA256 변경0. 이 시점까지 전체 I43/②/목표는 미완이다.

## 최종 인수·계획 반영(06:30 KST)

- 강화한 최종 source의 runtime6target29769/88562f exit0(build11m58s). package_binding39건·28.69s: 실제 revision hard failure 뒤 sink 교체 거부·foreign thin restore의 state/committed chain/queue report 보존, checkpoint pointer failure 뒤 거부, 일시P2 지연의 보호/예약 유지→revision/취소 단일 flush와 기존 관리·교체/owner/첫 체결·보존 계약 통과. arch_deps18·2.42s/arch_kernel_purity15·1.97s/bundle_cli3·0.09s/kernel_reuse5·1.60s/strategy_registry6·0.67s도 통과했다. 위 1차 결과34954는 최종 source의 결과로 전용하지 않는다.
- 실행 명령: cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime --test package_binding --test strategy_registry --test kernel_reuse --test bundle_cli --test arch_deps --test arch_kernel_purity. runtime lib+동일6target의 cargo clippy … -- -D warnings9b7602 exit0(6.81s). scenario3target24820/ebad66 및 clippy2cb6e1 통과 이후 해당 source 변경0으로 반복하지 않았다.
- 최종 CLI ce3141 exit0(build0.45s), `rust/target/release/crypto-runtime.exe bundle compile --root strategies` f11176 exit0/50unchanged, `bundle verify --root strategies`878cbc exit0/50match. 최종 SHA256/크기 대사34f98c: 150파일 중 과거144파일 변경0, 이번 추가6파일도 생성 뒤 변경0.
- `.venv-win/Scripts/python.exe scripts/diagnostics/safety_invariant_check.py --paths` production4+새 ledger시험:41933/d14039 PASS. rustfmt --check --edition 2024 --config skip_children=true 소유15경로 ea534f exit0. scoped git diff --check737f96 exit0. 기존 미커밋 변경은 보존했고 전체 diff를 이번 소유 변경으로 주장하지 않는다.
- PLAN/ARCHITECTURE/상세plan/STATUS에 최종 증거와 미완 인계를 반영했다. 늦은 체결의 정적 확인 범위: `crypto-shadow/src/fills.rs`의 record_late_fill 존재; runtime source 전체 검색에는 호출 미발견(시험 fixture에서만 호출 확인). runtime finalize_order는 terminal 주문 제거·예약 해제·미진입 orphan campaign 제거, booking은 캠페인/예약을 요구한다. 내부 shadow 체결 원본과 원래 주문/정산 근거를 보존한 뒤 기존 booking/보호로 합류시키는 후속 인수를 구체화했다. 아직 생산 배선을 추가하거나 post-terminal 새 체결을 인수한 것은 아니다.
- `scripts/viz/build_cryptoplan.py`703a3d exit0로 기존5장 재생성, `--check`00dc0e exit0: parse_failures/evidence_missing/state_mismatch 모두0. 큰그림147,792자는 기존120,000자 예산 경고를 유지하며 내용을 지우지 않았다. 화면의 플랫폼70%는 기존 checkpoint7/10 집계이고 전체②/①/③ 완료율이 아니다.
- 확인 범위는 합성 이력·주입 지도/진입 정렬·승인 주문 복원과 격리 writer sink다. checkpoint 파일은 실제 임시 파일 write/fsync 후 pointer callback에 실패를 주입했다. 운영 디스크 고장·정상 신규 승인/지연 중 신규 위험·I44 full-state/suffix·상주 보호전용 takeover·post-terminal 새 체결·경제성을 입증하지 않았다. failed instance에는 새 입력을 반영하지 않는다. 정상 재개는 verified recovery의 새 Kernel이 필요하며 그 전체 인수는 열려 있다.

## 정리·남은 인계

06:30:11+09:00 실측: shared rust/target/release6,958,509,641B·8,505파일, debug없음, C: 여유309,067,563,008B. 이번 ledger/revision/registry/startup/bounds/bundle/immutable/refuse TempDir prefix 잔여0. 시험 자체 정리를 확인했고 직접 삭제/확보0B다. 새 scratch/worktree/build 사본/download·운영 자료 사본0; shared target과 다른 작업 파일/프로세스를 보존했다. 이 작업의 Cargo/clippy/safety/CLI handle은 모두 terminal.

다음은 post-terminal 체결 원본/원래 신원 보존→예약/재고/보호 정합·중복/복구 인수, revision 결정 재평가/지연 중 신규 적격 잔여→참조 패키지 전체 필수 선언 readiness→정상 신규 승인부터 청산까지 첫 거래다. 이후 I44 full-state 복구→I34-b 상주·저장→I35/I45/I46 실제 desk·교체/공유 계좌/장애→I37 5일 인수로 전체②를 닫은 뒤 R10/R11①→R12 여러③을 진행한다. PACKAGE_PROGRAMS_UNBOUND와 전체 I43/②/목표 미완을 유지한다. 운영 기동/킬·비밀/설치·FINAL·실주문·commit/push 변경0이다.
