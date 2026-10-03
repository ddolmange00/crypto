# I43 — 실제 관리 사건 조건·선행·reset 연결

## 목표와 경계

② 전체 전략패키지 실행 환경/데스크 → ① 동일 Rust 커널 연구 → 여러 ③ 패키지의 전체 목표를 유지한다. 이번 구현은 I43의 일반 management when/축이 실제 pinned·target 사건과 선행 근거를 읽도록 연결하는 작업이다. I42 정상 history/복수 패키지·첫 신규 거래, 구역/익절/러너·revision, 복구/상주/실제 desk/최종 인수는 남는다. PACKAGE_PROGRAMS_UNBOUND·공통 보호/감축/단일 승인·shadow effect 경로는 유지한다.

이 기록은 v18 관리 축 후속이며 기존 v18 결과와 구분한다. 새 사건/임계값/LLM 권한/실거래 adapter·운영 기동·의존 설치·FINAL 개봉·commit/push는 범위가 아니다. AGENTS와 기존 동결 근거/거래 이력은 변경하지 않는다.

## 현재 소스 반영

- scenario `bundle/management_event_conditions.rs`: exact pinned/target track·view·TF·side·confirmed source/available_at와 실제 Touch/CloseBreak/Accept 선행을 검사한다. L14 BreakFail의 새 episode는 바로 전 episode의 같은 Touch chain만 허용한다. Target retest는 같은 실제 target/track의 선행 Accept를 요구하며 임의의 사건을 만들지 않는다. 카드별 hard union의 비적용 조건과 Unsupported를 구분한다.
- scenario `management_axis_conditions.rs`: 일반 when과 5개 축의 typed 근거 어댑터를 재사용한다. 일반 raw RF는 RecordOnly, soft/add의 기존 적격 RF만 기존 권한 안에서 소비한다. true/false/Unknown 및 미래·결손·부적격 사유는 숨기지 않는다.
- runtime `manage/thesis.rs`/`state.rs`: 실제 pinned Touch·CloseBreak·BreakVoid/death의 bounded 근거를 보존한다. 초기 pin 때만 기존 retained actual 사건을 seed하고 이후 실제 새 emissions를 읽는다. BreakVoid를 이유로 공통 risk_active의 선행 CloseBreak를 지우지 않는다.
- runtime `manage/package_target.rs`: 기존 target LSM과 common `orient_t_event`를 재사용한다. exact target view/zone/track과 실제 닫힌 관측을 연결한다. 같은 pin의 관측 결손은 observed_at=None으로 표시하고 선행 사건은 유지한다. target/track 교체에는 이전 근거를 이식하지 않는다. 확정 target 사건은 발화 당시의 predecessor 한 건을 보존하며 이후 분봉 Touch가 이를 덮어쓰지 않는다. live chain의 CloseBreak 초기화와 확정 사건의 NextStfClose 유효 기간을 구분한다. 매 분 provider 재계산/전체 사건 재검색/별도 detector를 만들지 않는다.
- runtime `manage/input.rs`/`package_axes.rs`/`package.rs`/`mod.rs`: 공통 관리 swing과 패키지가 선언한 실제 STF swing을 구분한다. M15 runner swing을 STF NEW_SWING_CONFIRMED로 대신하지 않는다. 관리 프로그램과 축은 같은 frame을 소비한다. Unknown/owner 결손은 선택 증가를 거부하며 공통 보호/감축을 유지한다.
- engine v19와 참조 A/B 0.11.0 작업 버전. 이전 v9~v18 loader/자산을 보존한다. 관리/조건 fixture를 새 판본에 맞추되 경제성/전체 신규 거래 인수로 사용하지 않는다.

## 생산자→소비자 확인 범위

| 조건 | 실제 source와 소비 | 아직 구분할 계약 |
|---|---|---|
| hard invalidation | original pinned thesis PairFired/death + exact Touch/CloseBreak → typed hard/general when → common management | CampaignClose reset·체결 대기 중 지속과 실제 common exit/회계 |
| BreakVoid | 실제 L13 + 같은 실제 episode의 prior CloseBreak → soft/add/general when | NewEpisode reset·새 STF close/GAP에서 사건 유지 |
| target Accept/Retest | actual target LSM emission + common orientation + prior CloseBreak/Accept → continuation/general when | NextStfClose expiry·관측 GAP/회복·target/track 교체 |
| swing/pullback | 기존 confirmed STF pivot/closed bars → common memo/frame → continuation/when | M15와 STF source 구분, 미래/만료/선행 bar order |
| emergency/RF | 기존 protection mark selector/유효 E_rt, 기존 적격 RF records → typed frame | MARK와 LAST_1M/PROT_UNION 표기, raw RecordOnly·optional 결손 권한 유지 |

## 실행한 검증과 현재 미완

1. 선행 no-run Cargo session 75835: bundle_management/package_binding 빌드 exit 0(6m32s), 동작 미실행. 16:01 계획 갱신에서 종료 결과 수거. 16:05:33 현재 작업 트리/CLI 시각/own Cargo 미가동을 재확인했다.
2. 새 CLI의 offline `bundle compile --root strategies`: exit 0, 기존 20 unchanged·새 A/B 0.11.0 2 written. 이는 당시 소스 산출물 생성이며 최종 의미/동작 인수를 뜻하지 않는다.
3. 첫 핵심 동작 실행: package_binding exit 1, 기존 20 pass/새 3 fail. L14 fixture의 ID 직렬화 기대 형식 오류, BreakVoid Unknown, target Accept 결손을 확인했다. 실패를 통과로 기록하지 않는다.
4. scenario 단독 bundle_management: exit 0(9 pass). 이 유닛 결과를 실제 producer→kernel 동작 증거로 대신하지 않는다.
5. target fixture의 48h 이력은 공통 map.min_history의 365 D1 계약을 충족하지 못함을 소스에서 확인했다. 기준을 낮추지 않고 366일 합성 native 1m 이력으로 바꿨다. 운영 데이터 사본/새 영구 저장은 만들지 않는다. 실제 한 분 누락과 GAP 후 회복을 같은 fixture에 추가했다.
6. observed_at Option과 target 캐시 보존 수정 뒤 clippy(lib/bins+핵심2target) exit 0(18.61s). 선택 production paths safety check exit 0(PASS).
7. 두 번째 핵심 동작 session 95104: 빌드 6m47s 후 package_binding exit 1(22 pass/1 fail). 실제 L14 death와 target CloseBreak→Accept→한 분 GAP→20h 관측 회복/과거 Accept 만료는 통과했다. 남은 BreakVoid의 prior는 actual L03 `gapped=true`였고 consumer는 INVALID_OBSERVATION으로 거부했다. 이 거부를 유지하고 실제 intrabar Touch가 구역을 통과하는 분봉 입력으로 정상 선행 사건 사례를 수정했다. pure test에는 gapped predecessor 명시 거부를 추가했다.
8. hard의 CampaignClose와 BreakVoid의 NewEpisode 선언을 next-close expiry로 축소하던 경로를 수정했다. 실제 historical confirmed emission·정확한 predecessor/owner/track 검증을 충족한 참은 선언된 reset까지 유지한다. 아직 발화한 사건이 없는 false는 실제 closed observation을 요구한다. 현재 관측 결손만으로 historical confirmed hard/void를 잊지 않는 사례를 시험에 반영했다.
9. 확정 target 사건의 predecessor snapshot과 intrabar Touch 후 유효성 사례를 추가했다. 허용이 바뀌지 않은 분에 동일 P2 snapshot을 추가하지 않고 실제 kernel post-step state로 확인한다. 이 상태 표본은 시험 내부 메모리에 한 건이며 새로운 영구 store가 아니다.
10. selected 17 target+lib/bins clippy exit 0(14.24s). 변경 전 보존 기준선 60개 자산의 bytes/SHA256 대사 모두 일치(변경 0). 첫 17 target session 62758은 13m43s 빌드 뒤 package_binding 21 pass/2 fail로 종료했으며 전량 통과가 아니다. 조건 자체와 GAP/retouch 근거는 통과했지만 이후 관리 기록이 없었다.
11. 종료 사유를 출력한 session 31720은 1m48s 빌드 뒤 1 pass/2 fail. 실제 사유는 Void의 Checkpoint(Exit), target retouch의 T1RejectRunner, 둘 다 inventory=0이었다. 무조건 보유해야 한다는 시험 가정을 바로잡고 정상 종료를 정확한 사유/재고로 검증하도록 변경했다. retouch 종료 사례와 살아 있는 GAP 회복 사례를 구분했으며 공통 production 종료 정책·가격/데이터/안전 합격선을 완화하지 않았다.
12. freshness 확인 후 최종 bundle_management 실행 파일의 pure 9 case exit 0. 이후 시험 정합을 반영한 최종 selected 17 target+lib/bins clippy exit 0(8.67s).

## 최종 동작·자산 검증

최종 Cargo session 63444 exit 0(빌드 2m54s). 선택한 17 target 전량 통과: `approval`, `manage_grammar`, `reservation`, `arch_deps`, `arch_kernel_purity`, `bundle_cli`, `kernel_reuse`, `package_binding`, `strategy_registry`, `bundle_candidates`, `bundle_entry`, `bundle_management`, `bundle_stages`, `evidence_providers`, `strategy_bundles`, `thesis_signal`, `no_private_capability`. 마지막 package_binding의 새 실제 4사례와 pure 사건 조건의 계약을 함께 확인했다. 수량/모델/테스트 개수를 품질 점수로 사용하지 않는다.

```text
cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime -p crypto-scenario -p crypto-campaign -p crypto-shadow --test bundle_management --test manage_grammar --test package_binding --test strategy_registry --test kernel_reuse --test bundle_cli --test bundle_candidates --test bundle_entry --test bundle_stages --test strategy_bundles --test approval --test reservation --test no_private_capability --test arch_deps --test arch_kernel_purity --test thesis_signal --test evidence_providers
```

- `b_actual_l14_death_keeps_the_old_break_and_new_episode_lineage`: actual L14 새 episode와 이전 CloseBreak·동일 Touch, hard TRUE.
- `b_actual_break_void_blocks_when_without_suppressing_checkpoint_exit`: actual 정상 intrabar Touch→CloseBreak→L13, add TRUE/build FALSE 및 common Checkpoint Exit/재고 0. pure 시험은 NewEpisode/GAP 유지와 gapped predecessor 거부를 확인한다.
- `actual_target_close_break_accept_supplies_b_continuation_and_general_when`: 실제 T CloseBreak→Accept→when/continuation TRUE·declared pyramid FALSE. 한 분 누락은 현재 관측/when Unknown이며 같은 target의 실제 prior 보존. 20h 실제 관측 회복 후 과거 Accept는 FALSE. 신규 위험 증가 guard는 유지된다.
- `target_retouch_keeps_confirmed_sequence_without_suppressing_runner_exit`: 실제 다음 분 Touch는 live CloseBreak를 초기화하지만 확정 Accept의 predecessor/when 유효 기간은 유지. actual post-step state로 확인하고 common T1RejectRunner/재고 0을 함께 확인한다.
- 최종 12 production paths safety check session 74285 exit 0(PASS). 위 선택 범위 clippy exit 0. 운영 lake 대상 context_layer/kernel_order/kernel_stage·봇/collector/운영 runtime smoke는 실행하지 않았다.
- CLI freshness: binary 16:44:13.539 > 마지막 관련 production source 16:29:02.618. 최종 offline compile exit 0(22 unchanged), verify exit 0(22 match). 과거 0.1.0~0.10.0 60파일의 bytes/SHA256 기준선을 보존한다. 새 A/B 0.11.0만 추가했으며 기존 source/IR/manifest를 덮어쓰지 않는다.

## 변경 범위·남은 인수·정리

직접 source 연결 = scenario `bundle/{mod,management_axis_conditions,management_event_conditions}.rs`; runtime `kernel/state.rs`, `kernel/campaign/manage/{mod,input,thesis,package,package_axes,package_target}.rs`; engine/archived loader = `replay/kernel_run.rs`, `bundle_cli.rs`. 시험/판본 정합 = scenario bundle_management/events/axes·bundle_entry/stages, runtime package_programs의 owner/state/events·registry/binding/reuse fixture 및 A/B 0.11.0 자산. 전체 diff에는 이전 I39~I43과 다른 작업의 기존 변경이 있으므로 이를 이번 신규 수정으로 세지 않는다.

17:09:05 실측 shared release 6,894,539,657B·8,271파일, debug 없음, C: 여유 305,642,024,960B, CLI 19,008,000B. 17:23:09 시험 소유 prefix 8종 잔여 0, 최종 compile/verify 후 과거 60파일 bytes/SHA256 재대사 변경 0. 일반 tempfile::tempdir 표본은 RAII Drop으로 정리하며 공용 임시 폴더의 타 작업 자료를 추정 삭제하지 않는다. 새 scratch/worktree/build 사본/download/운영 데이터 사본 없음. 직접 삭제/확보 0B이며 shared target·기존 미커밋 변경을 보존한다. TempDir 자동 정리의 확보 용량은 따로 측정하지 않는다. 문서 생성/공백 검사는 아래 마감 결과로 기록한다. 모든 own Cargo/clippy/safety는 terminal이다.

문서 마감: PLAN/I43·ARCH/패키지 경계·상세 계획/최신 인계·STATUS와 이 결과를 반영했다. 기존 생성기로 파생 HTML 5장 갱신 exit 0, 최종 `--check` exit 0(parse_failures/evidence_missing/state_mismatch 모두 0), scoped tracked `git diff --check` exit 0 및 소유 새 source/test/result 13파일 명시적 whitespace 오류 0. 기존 bigpicture 147,790자/120,000자 경고는 유지하고 browser visual QA는 미실행이다. 기존 체크포인트 눈금/경제성 상태를 올리지 않았다. 새 기동·운영 상태·성능/경제성 실측·설치·비밀·FINAL·commit/push 없음. 전체 목표는 active이며 ② 실행 환경/데스크·① 연구·여러 ③ 패키지 전체 완성을 계속 진행한다.

구역/익절/러너·revision 및 정상 신규 거래 전체 인수는 이번 조건 연결의 통과로 대체하지 않는다. 일반 관리 조건의 전체 허용 속성/시점·STF swing/pullback의 분 사이 유효 기간과 실제 first-fill 선행 근거 공급도 전체 지원표/정상 입력 인수에서 대조해야 한다. 현재 프로덕션 신규 증가 guard를 해제하지 않으며 전체 I43/실행 환경/경제성 완료로 기록하지 않는다.
