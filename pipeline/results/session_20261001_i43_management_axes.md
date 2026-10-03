# 2026-10-01 — I43 관리 근거 축의 실제 생산자 연결

## 목표와 구현 범위

② 전체 패키지 실행 환경을 먼저 완성하는 계획의 I43 후속이다. v17의 네 관리 when/declared PYRAMID 소비를 재사용하며 원래 entry owner의 hard/emergency/soft/add/continuation axes를 실제 생산자 참조로 평가한다. 전체 환경·I43·정상 신규 거래·가동·경제성 완료를 뜻하지 않는다. 신규 증가 readiness `PACKAGE_PROGRAMS_UNBOUND`는 유지한다.

- scenario: owner/index 검증과 3값 축 평가. 선택적 RF 결손은 Unknown을 기록하고 필수 결손과 구분한다. RF는 명시 soft/add 조건의 열화/증가 제한으로만 소비한다.
- runtime: 실제 pinned thesis의 CloseBreak 선행 참조와 PairFired/death 근거를 캠페인 메모리에 각각 한 건 보존하고 현재 논지 signal·확정 sTF BarRef·기하/track 정합을 공급한다. 청산 대기 중 다음 분에 death 근거를 잊어 증가 권한을 복구하지 않는다. 기존 book-step RF 생산 결과를 구성된 sTF마다 최대 6건 cache로 재사용한다. H1 갱신이 H4 확정 근거를 덮어쓰지 않으며 별도 provider 계산/수집 루프를 만들지 않는다.
- protection: 기존 공통 selector/역사적 E_rt line/breach 결과의 source tag를 사용한다. LAST_1M/PROT_UNION은 공통 보호의 명시 재구성 원천이며 실제 mark와 같다고 표시하지 않는다. 실제 stop fill 경계에서도 패키지 emergency 진단을 P2에 기록하되 owner 오류가 공통 보호 효과를 거부하지 않는다.
- campaign: package axis가 발생하거나 필수 축이 미확인이면 선택 증가/PROMOTE를 제한한다. continuation은 PYRAMID 선택을 조이며 공통 보호/ratchet/감축/사망 규칙을 억제하지 않는다. soft/add의 제한은 기존 ThesisDegrade block과 공통 취소 경로를 사용한다.
- 증거: `crypto.v3.package_management.v2`는 프로그램 원래 permissions·5개 axes·실제 최종 permissions·입력 ref를 구분한다. `crypto.v3.package_emergency.v1`은 이미 발화한 공통 보호 fill ref와 원래 package/recipe를 연결한다. 동일 분 전체 trace 반복 append를 피하는 기존 게이트에 축 gate 변화도 포함한다.
- 의미 버전: engine v18, 참조 A/B 0.10.0 DRAFT/UNMEASURED. 기존 18개 버전 54파일 baseline byte/hash를 저장하고 보존한다. 새 산출물은 검증 후 봉인한다.

## 검증 기록

초기 clippy는 EpisodeGeom에 PartialEq가 없어서 exit 1이었다. 비교를 기존 기하 필드(lo/hi/mid/eps/A bits)의 정확한 일치로 바꾼 뒤 동일 clippy는 exit 0(12.02s). 도메인 계약이나 기하 비교를 약화하지 않았다.

선택 test --no-run 첫 명령은 존재하지 않는 `evidence` target 때문에 시험/빌드 전 exit 1이었다. 실제 target `evidence_providers`를 확인해 수정했고 선택 17 target의 release --no-run은 exit 0(25m46s)로 끝났다. 컴파일 결과이며 그 자체는 행동 시험 결과가 아니다. Cargo 작업 중 Rust 파일 수정 없음.

빌드 종료 뒤 코드 대조에서 단일 RF cache의 H1/H4 혼합과 청산 대기 중 death signal 소실 가능성을 보완했다. 중복 Tape 시험의 잘못된 empty-success 기대도 실제 계약인 OutOfOrder 거부 및 state summary 불변으로 고쳤다. 추가 clippy는 collapsible_if 한 건으로 exit 1이었고 해당 구문을 정리한 뒤 동일 clippy exit 0(10.86s). 안전선을 완화하지 않았다.

생산 변경 17경로에 safety invariant check `--skip-env-keys --paths ...` PASS/exit 0. 초기 v18 CLI compile는 기존 18 unchanged·신규 2 written, verify는 20/20 match였다. 최종 runtime 바이너리 재대사는 아래 최종 결과에 기록한다. 새 참조 TOML만 생성한 시점 기존 54파일 byte/hash mismatch 0.

15:06 KST에 runtime 재빌드 중 변경 없는 최신 scenario/campaign/shadow 시험 바이너리 11개를 직접 실행해 모두 exit 0이었다: approval 13, manage_grammar 18, reservation 8, bundle_candidates 6, bundle_entry 6, bundle_management 6, bundle_stages 5, evidence_providers 6, strategy_bundles 7, thesis_signal 6, no_private_capability 7. 관리 Unknown/선택 evidence/미래·만료·선행 episode 참조, 증가 취소와 공통 보호·ratchet 및 private-capability 금지의 범위다. runtime fixture 및 producer 연결의 성공 증거로 대체하지 않는다. 새 package_binding 바이너리의 mtime(15:10:22)을 확인한 뒤 핵심 신규 관리 2건과 TF cache 1건을 먼저 실행해 통과를 확인했다. 전체 선택 명령의 최종 결과는 아래와 같다.

## 남은 범위

허용 조건 전체와 target 사건·구역/익절/러너·PROMOTE/REPLAN→durable revision·정상 warm-history 신규 거래/복수 패키지 중재·큰 CAS·전체 checkpoint/suffix·상주/저장·실제 desk·공유 자본/정산/장애·5일 soak는 기존 큐에 남는다. 축 IR 보존/평가/실제 행동/효과 및 전체 거래 인수를 구분한다.

이번 지원을 모든 condition 소비로 확대하지 않는다. 관리 when의 condition adapter는 기존 pullback proof를 유지한다. 참조 B add의 BreakVoid(선행 CloseBreak·NewEpisode reset), target ACCEPT/RETEST continuation과 카드 종류에 따른 hard union의 적용 범위는 아직 별도 대조·연결 대상이다. Unsupported를 False로 바꾸지 않는다. 신규 readiness는 이 부분 구현만으로 해제하지 않는다.

봇/수집기/운영 store 재생·실주문·kill 변경·설치·비밀·기존 데이터 삭제·commit/push 없음. 공유 rust/target과 다른 작업의 미커밋 변경을 보존한다. 새 scratch/worktree/build 사본/download 없음. 이번 소유 test TempDir 정리와 직접 확보 용량은 최종 결과에 기록한다.

## 최종 실행 결과

보완 후 실제 cargo test(session 29071)는 release 재빌드 11m41s 뒤 exit 0이었다. 실행 target: approval 13, manage_grammar 18, reservation 8, arch_deps 18, arch_kernel_purity 15, bundle_cli 3, kernel_reuse 5, package_binding 20, strategy_registry 6, bundle_candidates 6, bundle_entry 6, bundle_management 6, bundle_stages 5, evidence_providers 6, strategy_bundles 7, thesis_signal 6, no_private_capability 7. 컴파일/개수만으로 완료를 판정하지 않고 아래 계약의 실행 증거로 한정한다.

- 실제 pinned LSM 생산자에서 CloseBreak→Accept/death를 생성하여 package axes/최종 permissions→공통 종료로 이어진다. 체결 봉 없는 다음 분에도 stored death와 증가 차단이 유지되고 다음 체결 봉에서 한 번 종료하며 pending exit/order가 남지 않는다.
- 실제 공통 LAST_1M stop breach/fill과 원래 package/recipe/ref를 emergency P2에 연결한다. owner 누락은 refusal 진단이며 공통 보호 체결을 억제하지 않는다. 같은 Tape 재입력은 OutOfOrder이며 summary를 바꾸지 않는다.
- H1 갱신에도 H4의 확정 provider 시각을 유지하고 다음 H4 close에서 교체한다. 관리 receipt는 실제 P2 writer/read/verify를 통과하며 같은 상태의 다음 분에 전체 trace를 반복 append하지 않는다.
- 필수 Unknown/선택 evidence 누락·미래/만료/다른 episode 선행 참조, RF 권한, owner/index 정합 및 공통 증가 취소·ratchet/보호/종료, 기존 승인/핀/교체/내용 해시/재사용/아키텍처/private-capability 계약을 선택 범위에서 확인한다.

명령: `cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime -p crypto-scenario -p crypto-campaign -p crypto-shadow --test bundle_management --test manage_grammar --test package_binding --test strategy_registry --test kernel_reuse --test bundle_cli --test bundle_candidates --test bundle_entry --test bundle_stages --test strategy_bundles --test approval --test reservation --test no_private_capability --test arch_deps --test arch_kernel_purity --test thesis_signal --test evidence_providers`. 운영 lake를 읽는 context_layer/kernel_order/kernel_stage는 실행하지 않았다. 정상 history 신규 entry/전체 거래, 경제성·상주 인수의 대체 증거로 쓰지 않는다.

최종 clippy(lib/bins·bundle_management/manage_grammar/package_binding, locked/offline/release -j2, -D warnings)와 생산 변경 17경로 safety PASS 후 Rust 변경 없음. 최종 v18 CLI(15:13:26 바이너리, 18,994,176B)에서 compile exit 0(20 unchanged), verify exit 0(20/20 match). A 0.10.0 fingerprint `0f71024c393de1e17f6d26912920ed04c77f2413b91b57907a3ae082878b71e0`, B `97e442a03b4656005b829634b716a2cfce15bd417fd4efca3a0c8b46ab01b0e3`. 기존 18버전 54파일 byte/hash 변경 0, 신규 2버전 6파일은 별도 보존한다.

변경 파일은 scenario bundle management_axes/management_axis_conditions와 등록·ThesisEmission 직렬화, campaign manage input/rows·manage_grammar, runtime driver/TF별 provider API·management memory/thesis/axis frame/package consumer/protection/facts/등록·engine/archive, 관련 scenario/runtime fixture/시험·참조 A/B 0.10.0 자산 및 PLAN/ARCHITECTURE/상세 계획/STATUS/이 결과 문서다. 기존 관리 when 구현과 공통 shadow executor/승인 경로를 재사용하며 새 운영 루프·executor·환경 전환을 추가하지 않았다. AGENTS와 타 작업의 미커밋 변경은 이번 작업에서 수정하지 않았다.

자원·정리(15:16:25 KST 실측): shared release 6,880,330,925B·8,258파일, debug 없음, C: 여유 309,008,838,656B. 소유 crypto_i43_management_ TempDir 잔여 0. 직접 삭제/확보 0B, TempDir 자동 정리 확보 용량은 별도 미측정. 새 scratch/worktree/build 사본/download 없음. Cargo/clippy 모두 terminal. 큰 공유 target을 새 사본으로 복제하거나 타 작업의 파일을 삭제하지 않았다.

문서 마감: PLAN/ARCHITECTURE/상세 계획/STATUS의 현재 커서를 v18 부분 소비와 다음 인계로 갱신했다. 생성기로 파생 HTML 5장 갱신 exit 0, --check exit 0(parse_failures/evidence_missing/state_mismatch 모두 0). Scoped tracked diff --check exit 0, 새 핵심 소스/시험·정본/결과/신규 자산 19파일 공백·충돌 marker 검사 오류 0. 기존 bigpicture 147,790자/120,000자 경고 유지, 브라우저 시각 검수는 미실행. 15:20:39 KST 재확인에서 소유 TempDir 잔여 0·이번 Cargo PID 종료·rust target 디렉터리 하나였으며 최종 CLI 이후 과거 54파일 byte/hash mismatch 0(전체 현재 60파일). 전체 목표/I43/C90-32·33 완료나 운영 가동·경제성 판정은 올리지 않았다.
