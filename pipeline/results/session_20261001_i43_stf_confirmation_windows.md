# I43 — STF 피벗 확인 창의 시간 연속성과 관측 상태

## 목표·경계

② 전체 전략패키지 paper-shadow 실행 환경/실제 데스크→① 같은 Rust 커널 연구→여러 ③ 패키지 목표의 현재 I42/I43 조건 지원 작업이다. 직전 목표 턴은 현재 소스/실패 증거를 대조해 기존 정본 계획과 완료 기준을 갱신한 progress다. 이번은 그 계획의 실제 결손 창 보완 인수이며 전체 I43/② 인수가 아니다.

운영 봇/collector/운영 store replay·kill·비밀/의존·FINAL·commit/push·타 프로젝트 변경은 수행하지 않는다. PACKAGE_PROGRAMS_UNBOUND·공통 보호/감축·승인/회계 경계를 유지하고 운영 데이터를 복사하지 않는다.

## 결함 재현과 보완 소스

- BarBook::read_closed는 FINALIZED 봉 목록을 반환하고 GAPPED 시간봉은 빠진다. 관리의 read_trail_swings/read_pullback_trigger가 이 slice를 public compute_confirmed_pivots에 전달한다. 기존 함수의 인덱스 이웃 판정은 누락된 H1을 건너뛸 수 있다.
- 선행 actual kernel 시험 Cargo session 79583 exit 1: H1 가격 [106,105,104,101,103,105]의 H3에서 한 M1을 누락하면 H4 저점의 왼쪽 확인 창이 불완전한데 H6에서 swing을 확정했다. 실패 문구 = `the gap cannot be compacted out of a pivot window`. 이는 생산자→kernel의 실제 격리 실행 증거다.
- crypto-map public pivot는 같은 series/TF·finalized·close==next.open인 연속 구간 안의 2k+1 확인 창만 사용한다. 원래 slice 인덱스·high-before-low 순서는 유지한다. k=0/usize overflow는 empty/not-observed로 닫는다. 기존 map producer의 run별 계산은 같은 계약을 보존한다.
- is_pivot_confirmation_observed와 runtime EvalMemo→PackageStfProof.swing_observed→ManagementAxisFrame.stf_swing_observed를 연결한다. 관측 창 결손은 Unknown, 관측된 비발화는 False, 실제 확인된 swing은 True로 구분한다. STF 근거의 분 사이 수명/next-close 만료와 M15 분리도 유지한다.
- pullback resume의 첫 beyond close는 실제 직전 STF 봉과 현재 봉의 시간 연속성을 요구한다. 직전 봉을 빼고 그 이전 finalized 봉을 대신 사용하거나 없음을 true로 취급하지 않는다.
- actual GAP 입력을 10H로 늘려 H6 Unknown→H8 연속 창 회복/False→H10 실제 higher-low 확인/True와 receipt를 대조한다. 정상 STF 수명 시험과 map gap-local/pure axis 시험도 함께 검증한다. 복원 캠페인 시험이며 정상 첫 entry 전체 거래를 대체하지 않는다.

## 변경 파일·버전

생산: crypto-map/src/producers/pivots.rs; crypto-runtime/src/kernel/campaign/manage/{input,facts,package,package_axes}.rs 및 kernel/state.rs; crypto-scenario/src/bundle/management_axis_conditions.rs. 판단 의미 버전 = kernel v21, v20 archived loader 보존. 참조 A/B 0.13.0 및 관련 fixture의 current version은 v21로 맞추되 기존 자산을 덮어쓰지 않는다. 과거 A/B 0.1~0.12의 72개 source/IR/manifest byte/hash 기준선은 선행에 확보했다.

시험: crypto-map/tests/producers_gaps.rs; crypto-runtime/tests/package_programs/management_stf_lifetime.rs; crypto-scenario/tests/bundle_management_axes/mod.rs 및 현재 버전 참조 fixture. schema의 새 permission/action을 만들거나 공통 예산을 늘리지 않는다.

## 실행 검증 커서

2026-10-01 19:01:41 KST 호스트 실측 후 source를 재대조했다. 이번 source build는 Cargo session 1954:

```text
cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-map -p crypto-runtime -p crypto-scenario -p crypto-shadow --test producers_gaps --test package_binding --test bundle_management --test bundle_entry --test bundle_stages --test strategy_registry --test kernel_reuse --test bundle_cli --test arch_deps --test arch_kernel_purity --test no_private_capability --no-run
```

아직 실행 시험 통과가 아니다. 같은 handle의 terminal 결과를 수거한 뒤 fresh CLI compile/verify·과거72파일 불변 대사·실제 대상 시험과 production safety를 수행한다. own Cargo가 active인 동안 Rust를 수정하지 않는다. 운영 lake context_layer/kernel_order/kernel_stage는 실행하지 않는다. 중복 build/공유 target 사본/새 dependency 설치는 하지 않는다.

### 확인 창 10H 입력의 최종 결과

- no-run Cargo session 1954 terminal exit 0(21m00s). source를 더 수정하지 않은 상태의 fresh target exe를 직접 실행했다. package_binding 26·bundle_management 10·producers_gaps 4를 포함한 선택 11 target 모두 exit 0이다. 다른 target = bundle_entry·bundle_stages·strategy_registry·kernel_reuse·bundle_cli·arch_deps·arch_kernel_purity·no_private_capability. 실행 횟수는 검증 범위이며 품질 점수가 아니다.
- actual kernel의 H6 Unknown→H8 False→H10 True와 actual STF lifetime/next-close gap expiry가 통과했다. 원래 failing GAP 창을 actual kernel에서 보완 확인한 것이며 정상 신규 entry 성공을 뜻하지 않는다.
- 최종 선택 11 target+lib/bins clippy -D warnings exit 0(2.94s), production 9 paths safety session 73327 exit 0(PASS), scoped Rust diff --check exit 0.
- CLI freshness: binary 19:15:05.416 > 최신 생산 source 18:48:38.465(package_axes.rs). offline compile exit 0(24 unchanged·A/B 0.13.0 2 written), verify exit 0(26 match). 선행 과거72파일 byte/hash 대사 변경 0; 최종 대사는 작업 마감 때 다시 기록한다.
- 19:25:21 실측: shared release 6,899,617,711B·8,284파일·debug 없음·C: 여유 303,742,930,944B. 소유 시험 prefix 8종 잔여 0, 새 scratch/worktree/download/build 사본/운영 자료 사본 0, 직접 삭제/확보 0B.

### 추가 11H 입력 — 공통 continuation 시계

검수 중 read_trail_swings의 new_swing 판정이 stf_close와 마지막 배열 pivot index를 확인하지만 실제 마지막 봉 close==decision_at은 별도로 요구하지 않는 것을 발견했다. out.closed_stfs는 GAPPED 마감도 포함한다. 따라서 이 시점에 실제 확인 전인 가능성은, actual swing이 H10에서 확정된 뒤 H11이 결손이면 package cache는 비지만 공통 continuation memo가 예전 swing으로 last_proof_at을 H11로 갱신하는 것이다.

같은 actual GAP fixture를 11H로 늘리고 H11에 한 M1을 누락했다. H6/H8/H10의 기존 기대 결과를 유지하고 H11의 package proof=None·common last_proof_at=H10을 요구한다. 10H 통과를 이 추가 입력 통과로 대체하지 않는다. 앞선 no-run/clippy가 terminal인 것을 확인한 뒤 시험 파일만 수정했다. 추가 actual probe = Cargo session 9607, 정확한 전체 시험명과 --exact/--nocapture로 실행 중이다. 수정 전 실패 재현 여부를 수거한 뒤 확인한 생산 경로만 보완한다. own Cargo active 중 Rust를 수정하지 않는다.

### 실제 실패 재현과 v22 생산 보완

- 추가 actual 11H probe Cargo session 9607 terminal exit 1(3m25s), 실행 1건/25 filtered. package proof=None 검사는 통과했지만 common last_proof_at은 H10 대신 H11이었다. 실패 = `a missing next STF close cannot renew the common continuation proof`, actual Some(Ts(1719831600000000)), expected Some(Ts(1719828000000000)). 이 실패는 선행 10H/선택 회귀 통과에 숨기지 않는다.
- terminal/own Cargo 부재 확인 뒤 production manage/input의 new_swing을 stf_swing_observed에서만 공급하도록 보완했다. 실제 last close==decision_at 및 consecutive confirmation window가 필수다. latest valid swing 보존과 실제 M15 확인은 그대로다. 이전 swing으로 checkpoint continuation clock을 갱신하지 않는 것이 계약이다.
- 의미 신원 = kernel v22·참조 A/B 0.14.0, archived loader에 v21을 보존한다. 변경 전 A/B 0.1~0.13의 78개 source/IR/manifest byte/hash 기준선을 확보했고 선행72파일 최종 대사 변경 0을 확인했다. 0.14.0은 새 source만 생성했으며 구 자산을 덮어쓰지 않았다. 관련 current fixture 9곳은 새 버전으로 맞췄다.
- 최종 관련 11 target+lib/bins clippy session 54829 exit 0(14.08s); 변경 production 3 paths safety session 86144 exit 0(PASS). 수정 후 동작 통과의 대체 증거가 아니다.
- 관련 7 target no-run Cargo session 62972 진행 중. 19:35:53 actual own Cargo 16896/53116·rustc 40296/47572를 확인했다. 같은 handle을 수거하고 fresh CLI/28 bundle·과거78파일 불변·actual 11H 및 관련 동작 회귀를 이어간다. no-run을 동작 시험으로 기록하지 않는다. v21에서 확인한 unchanged map producer/구조 안전 증거와 v22의 새 공통 시계 검증을 구분한다.

```text
cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime -p crypto-scenario --test package_binding --test bundle_management --test bundle_entry --test bundle_stages --test strategy_registry --test kernel_reuse --test bundle_cli --no-run
```

## 참조 A/B 조건의 생산자→소비자 재대조

아래는 이번 읽기 전용 소스 추적 범위다. 소스 연결이 있다는 사실과 실제 정상 첫 거래에서의 인수는 구분한다. 범용 DSL의 모든 조합을 지원한다고 주장하지 않는다.

| 선언·용도 | 실제 공급/소비 경로 | 시각·결손 계약 / 남은 인수 |
|---|---|---|
| A scout reject/sweep, B scout close-break | runtime entry/package의 feed/event→공통 qualify_stage→bundle EntryConditionFrame.source_reading/read_sequence→candidate/program | exact card/recipe/TF/price basis·hit.available_at/expiry·actual Touch/CloseBreak 순서. 선행 결손=Unknown. 정상 warm-history/첫 entry 인수 남음 |
| A confirm HELD, B confirm ACCEPT | 실제 book.triggered_by→qualify_confirmation→exact LevelEvent/bar/track→EntryConditionFrame | 선언된 실제 predecessor가 hit보다 먼저여야 함. name-only 일치 아님. 정상 생산자 전체 인수 남음 |
| A/B CONVICTION swing | STF feed→qualify_conviction→public confirmed pivots→entry build-zone qualification/condition | entry feed는 contiguous/PIT 검증, higher-low/lower-high와 실제 build zone 요구. v21 public pivot 연속성 보완이 같은 producer에 적용됨 |
| A/B pinned hard/risk, B BreakVoid | booking FillFact→book first-fill/pin_thesis→pinned LSM→thesis predecessor memory→ManagementAxisFrame.read_hard/read_risk/read_break_void→axes/program | CampaignClose/NextStfClose/NewEpisode를 구분. 실제 predecessor·동일 Touch·L14 다음 episode 검사. 기존 restored-state 시험과 실제 first-fill E2E는 별도 |
| A/B emergency E_rt | 공통 ProtectionBook의 historical line·S1/S2/S3/S4 JudgeBasis→ManagementMarkProof→emergency axis/receipt | package output은 이미 의무인 protection effect를 veto하지 않음. actual source tag/future/잘못된 line 검사 |
| A RF3/RF4/RF6 soft/add | runtime lane.management_providers의 actual EvidenceRecord cache→read_evidence→soft/add axes | 선택적 RF 결손은 optional Unknown. generic when에서 RF는 RecordOnly이므로 긍정적 진입 허가로 변환하지 않음 |
| A pullback resume·swing | actual STF close→confirmed pivots/read_pullback_trigger→EvalMemo→bounded PackageStfProof→management frame/axes/program | 확인 창 결손=Unknown·관측된 비발화=False·다음 STF 마감 만료. actual higher-low/GAP/회복 최종 실행은 이번 마감 대상 |
| B target Accept/retest | actual target LSM/out.events→record_package_target_events의 event+exact predecessor snapshot→read_target→continuation/program | actual CloseBreak→Accept→Retest 순서, symbol/TF/view/track/방향·NextStfClose. 기존 actual Accept/GAP/retouch 시험은 존재하나 retouch를 actual RetestHold/Reject 발화 인수로 대신하지 않음 |

첫 체결 관련 소스: booking은 실제 fill.filled_at을 opened_at/FillFact로 보존하고 pending_fill_facts를 공급한다. step_theses는 thesis 부재 때 live book/track에서 pin_thesis한 뒤 retained actual event로 seed_package_predecessors한다. 이번은 이 생산 경로 확인이며 새로운 first-fill 성공 시험이 아니다.

PYRAMID 후속 소스: compiler는 event별 build zone use/base/width와 max_pyramid_adds≤common을 검증한다. runtime entry/pyramid는 read_management_recipe로 원래 owner를 읽지만 evaluate_pyramid_event에 common policies.pyramid를 전달한다. common reserve_pyramid는 adds_filled/common max_adds·open BUILD/PYRAMID·continuation 소비·kill/보호·campaign R0를 검사한다. 다음은 이 경계를 재사용해 더 좁은 owner 폭·max=1 제한을 후보 단계에 적용하는 것이다. 공통 budget/가격/승인/effect를 복제하거나 느슨하게 하지 않는다.

## 문서·자원 마감 및 실행 중인 다음 커서

19:42:36 실측: shared release 6,864,837,921B·8,288파일·debug 없음, C: 여유 303,575,494,656B. 소유 시험 prefix 8종 잔여 0. Cargo가 관리하는 공유 build 외 새 build 사본/scratch/worktree/download·운영 데이터 사본 0, 직접 삭제/확보 0B. active build의 변동 용량을 정리 성과로 주장하지 않는다.

과거 A/B 0.1~0.13의 78파일 byte/hash 최종 대사 변경 0. PLAN/ARCH/상세 plan/STATUS와 기존 생성기의 파생 HTML 5장 갱신 exit 0, --check exit 0(parse_failures/evidence_missing/state_mismatch 모두 0), scoped tracked diff --check exit 0, 문서 whitespace 오류 0. 기존 bigpicture 147,790자/120,000자 경고 유지·browser visual QA 미실행. 문서 인수를 매매/플랫폼 동작 인수로 전용하지 않는다.

같은 no-run Cargo session 62972를 재조회해 live handle과 own Cargo 16896/53116·rustc 44204/42428을 확인했다. 관측 timeout으로 재시작하지 않는다. 다음 턴은 같은 handle 수거→최종 source와 CLI freshness→v22 0.14.0 자산 compile/verify(28버전)·과거78파일 불변→actual 11H/관련 7 target 동작 검증이다. v22 source/시험 파일은 이 빌드 중 수정하지 않는다. 현재 v21의 10H/관련11target은 확인됐지만 v22의 새 11H 동작은 미확인이다. 전체 목표는 active이며 축소·완료 선언하지 않는다.

## 남은 일

이번 GAP/회복 인수→조건/source 지원표·first-fill/actual RETEST→원래 owner의 PYRAMID 폭/횟수·TP/runner→revision/주문→정상 생산자/복수 후보/readiness/첫 전체 거래→복구/상주/실제 desk/교체·공유 계좌/장애/5일 인수→연구/반복 패키지 제작을 계속한다. 전체 목표는 active다. 최종 검증·자원·소유 임시물 정리는 아래 마감 결과로 기록한다.

## v22 수정 후 최종 동작·자산 인수(19:55 이후)

같은 no-run session 62972를 수거해 exit 0(18m50s)을 확인했다. CLI 19:46:19.039 > 당시 최신 production source bundle_cli.rs 19:30:48.645로 freshness를 확인한 뒤 오프라인 bundle compile exit 0(26 unchanged + A/B 0.14.0 2 written), verify exit 0(28 match)을 실행했다. A/B 0.1~0.13의 이전 78파일 byte/hash 대사 변경 0이다. 이 인수 뒤 다음 PYRAMID 의미 변경을 v23으로 별도 시작했다.

no-run이 출력한 최종 release test binary 7개를 실제 실행했고 모두 exit 0이다. package_binding 26, bundle_management 10, bundle_entry 6, bundle_stages 5, strategy_registry 6, kernel_reuse 5, bundle_cli 3건이다. 실제 `actual_missing_stf_inside_pivot_window_cannot_confirm_a_swing`은 11H 입력 전체를 실행해 H6 Unknown→H8 False→H10 True와 missing H11의 package proof=None·common last_proof_at=H10을 검증했다. 분 사이 수명/다음 close 만료 actual test도 통과했다. 시험 건수는 범위 기록이며 전체 인수/품질 점수가 아니다.

선행 최종 source clippy/safety 증거를 유지하며 이번 새 소스 수정은 없다. CLI/불변 산출물 및 actual 수정 동작 인수는 닫았지만, actual first-fill/RETEST·owner 구역/횟수·TP/runner·revision·정상 신규 거래·전체 I43/②/경제성은 남는다. 다음 owner 제한 구현의 증거는 `session_20261001_i43_pyramid_owner_limits.md`다. 기동·운영 상태·kill·비밀·의존 설치·FINAL·commit/push 변경 없음. 새 scratch/worktree/build 사본/download·운영 데이터 사본 0, 직접 삭제/확보 0B. 공유 target은 다음 승인된 구현에서 그대로 재사용한다.
