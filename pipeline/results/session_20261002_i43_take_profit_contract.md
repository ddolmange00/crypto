# 2026-10-02 — I43 TP 선언의 관리 소비와 공통 익절·러너 보호

## 목표와 범위

전체 목표는 ② 전체 전략패키지 paper-shadow 실행 환경/실제 데스크 → ① 같은 Rust 커널 연구 환경 → 여러③ 패키지다. 이번에는 원래 entry owner의 TP 선언이 관리 평가에서 실제로 소비되고 비호환 선언을 구체 사유로 거부하는지, 공통 의무 익절·runner 보호가 실제 효과와 원장까지 유지되는지 인수한다. 이전 계획 브리핑은 구현 진전으로 세지 않고 현재 source를 재확인해 작업했다.

02:04:10 KST 착수 프로세스 조회에서 crypto Cargo/rustc/clippy 항목이 출력되지 않았다. 기존 미커밋 변경을 보존하고 shared rust/target을 사용했다. 참조 A/B42버전126파일의 크기/SHA256을 변경 전에 확보했다. 운영 store·FINAL·bot/collector·runtime 기동·실주문·kill·비밀/설치·commit/push 변경은 없다.

## 재현과 소유 경계

recipe Management.take_profit_events → recipe IR 전체 본문까지는 보존되지만, 확인한 scenario/campaign/runtime source에서 이 선언의 소비는 비어 있음 검사뿐이었다. 공통 MGMT-02/04의 TACTICAL/runner 정책은 이미 연결되어 있으며 STRATEGY에서 의무 감축이다. A/B의 실제 선언은 TOUCH·T1_NEAR_REJECT·REJECT·BREAK_FAIL로 같다. ACCEPT는 HOLD/REPLAN 사건이며 TP 감축을 선언하는 호환 사건이 아니다. 새로운 runner 비율 override·의무 감축 veto·별도 executor를 만들지 않는다.

테스트 준비(7cee1f)는 owner.recipe_id 부분 이동 오류로 exit1이며 실행 증거가 아니다. clone으로 보완한 baseline(46752/10052f)은 build3m45s·동작0.02s·exit1이다. A의 TOUCH 누락 선언에서 실제 resting TACTICAL·단일 reduce 체결·잔량·반복 체결 없음까지는 통과했으나 refusal이 없어 “incompatible TP declaration was ignored”로 실패했다. 선언을 읽지 않는 실제 상태를 재현한 것이다.

## 변경

- scenario bundle/take_profit.rs: exact campaign entry recipe binding을 사용해 공통 TP 사건 계약을 산출한다. 필수4사건 누락/비지원 ACCEPT를 missing/unsupported 집합과 owner/version으로 거부한다. 추측 owner·암묵 선언 대체 없음. 향후 명시 readiness가 같은 검증 경계를 재사용할 수 있다.
- ManagementProgramEvaluation에 typed TakeProfitContract(owner/events)를 포함한다. runtime의 기존 오류→DENIED/PackageUnavailable 경로와 common reducer를 사용하며 공통 보호/의무 감축은 계속한다.
- 관리 receipt를 crypto.v3.package_management.v3으로 올려 exact owner와 지원 사건을 기록한다. 동일 분의 반복 trace 누적 규칙은 바꾸지 않는다.
- 의미 버전 engine v30·참조 A/B0.22.0을 추가하고 v29 archive 호환을 보존한다. 이전 자산을 수정하지 않는다. current fixture9경로·receipt fixture7경로(중복1)를 맞춘다.
- 기존 management fixture에 validated recipe 변경 callback을 추가했다. 테스트에서만 A/B1.0.1을 컴파일하고 bundle dependency의 exact version/hash를 맞춘다. 배포된 A/B1.0.0 레시피는 변경하지 않는다.
- 신규 take_profit 시험은 보호된 복원 inventory 0.2BTC와 공통 target에서 실제 주문/체결·관리 receipt/P2·잔량·손익/비용·중복·잔여 재고 보호를 확인한다. 정상 producer의 첫 신규 진입 증거를 대신하지 않는다.

## 실행 증거

| 실행 | 결과·범위 |
|---|---|
| production6경로 manual safety(23172) | exit0, PASS. scenario take_profit/mod/management와 runtime manage/package, kernel_run, bundle_cli |
| fresh CLI build(13498) | exit0, build6m37s. runtime 시작이 아닌 컴파일 |
| bundle compile(13e992)/verify(039ef6) | exit0,42 unchanged/2 written·44 match. 이전126파일 크기/SHA256 변경0, 전체132파일 |
| 초기 TP 실제 시험(19630/196beb) | exit0, build3m33s·동작0.13s. A/B×WITH/NEUTRAL/AGAINST6개 prefix의 계약·0.08/0.12/0.2BTC tactical fill·runner 잔량·손익/비용·reduce-only·중복0·P2 roundtrip |
| 선택11target(42250/06963d) | exit0, build8m12s. arch_deps18·arch_kernel_purity15·bundle_cli3·kernel_reuse5·package_binding35(75.35s)·strategy_registry6·bundle_entry6·bundle_management12·bundle_stages5·thesis_signal8·no_private_capability7 통과 |
| 추가 보호 체결 시험(84166/c599de) | exit1, build2m39s. 추가 fixture가 보호 시작 분을 누락해 잔여 runner의 즉시 stop fill 기대가 실패(2건). 생산 코드 결함으로 단정하지 않음 |
| 정정 후 TP 실제2시험(49180/1f652b) | exit0, build2m34s·동작0.27s. A/B의 호환6prefix·비호환5형×A/B10prefix: mandatory 각 사건 누락/ACCEPT 추가는 명시 거부·선택 행동 DENIED이지만 의무 TACTICAL/runner 보호 체결 계속. 잔여 inventory 실제 stop 단일 종료, 이미 flat인 AGAINST 반복 fill0, 원래 owner/pin 보존 |
| 선택11target clippy(86654/ca6dce) | exit0,14.00s,-D warnings |

추가 fixture 실패의 source 대조: ProtectionBook.open(first_minute) → next_minute/pending → mark reader는 아직 없는 첫 보호 분에서 Awaiting으로 순서 처리를 대기한다. 원래 입력은 SYNTH_START+1분부터여서 SYNTH_START의 보호 근거가 없었다. 보호 시작 분부터 연속4봉으로 입력을 정정하고 종료 기대는 유지했다. 정책/보호 cursor/최소 금액/공통 reducer를 완화하지 않았다.11target 성공 이후 생산 코드는 변경하지 않고 private TP fixture만 강화/정정했으며 그 실제2시험을 다시 실행했다. 실패 command를 통과로 재표시하지 않는다.

## 남은 범위와 다음 작업

이번은 지원된 공통 TP 계약의 관리 소비·호환 거부와 실제 효과/원장 인수다. 임의 TP 전략 변형 지원이나 전체 I43/② 완료로 표시하지 않는다. 필수 선언 전체 지원·first-fill/복구 입력 적격, PROMOTE/REPLAN의 durable revision, 취소/late fill·예약/보호 정합, 정상 warm-history의 신규 거래·명시 readiness가 남는다. PACKAGE_PROGRAMS_UNBOUND 유지. 이후 full-state/suffix 복구→상주/실제 desk→공유 계좌/장애·5일 soak→연구→여러③ 순서다.

다음 revision source 대조: manage/advance.rs의 apply_promote는 promotions.from/to에 같은 pinned revision을 넣고 alignment를 바꾸며 apply_replan은 campaign target을 직접 바꾼다. kernel/mod.rs의⑧과 확인한 book 입력 경로에는 ScenarioChangeRequest 소비가 남아 있다. request→scenario 단일 writer→durable revision→campaign current revision→projection을 기존 entry pin·E/R0 보존과 cancel handshake에 연결한다.

## 변경 경로·정리

production6경로, private TP 시험1경로와 current fixture15경로, 새A/B0.22.0의6자산, PLAN/기존 상세plan/ARCHITECTURE/STATUS/이 결과 및 기존 파생 화면이다. 지침·다른 프로젝트·운영 증거 원장은 수정하지 않았다.

02:48:19 KST 자원 측정: release6,940,577,486B·8,431파일·debug없음·C: 여유310,371,520,512B. 신규 crypto_i43_take_profit_* TempDir 잔여0, RAII로 작은 격리 ledger만 정리했다. 새 scratch/worktree/build 사본/download·운영 데이터 사본 없음. 직접 삭제/확보0B이며 호스트 여유 증가를 이번 정리 성과로 계산하지 않는다. 이번 Cargo/clippy/safety handle은 terminal이다. 문서/파생 화면·최종 불변 대사는 아래 마감 결과로 기록한다.

기존 생성기(a99f2b) exit0, 후속 --check(27e156) exit0(parse_failures=0·evidence_missing=0·state_mismatch=0). 생산/fixture/새 자산/정본/결과/파생5장을 포함한 소유38경로 scoped git diff --check와 직접 whitespace 검사(b4ecaf) exit0, explicit4파일 rustfmt --check exit0. 최종 이전126파일 크기/SHA256 변경0·전체132파일이다. 기존 bigpicture147,790자/상한120,000자 경고는 유지한다. 생성기의70%는 옛 체크포인트 기록이며 전체 패키지 프레임워크 완료율이 아니다. 브라우저 시각 검수·실제 데스크 인수·운영 bot/kill/포지션 실측은 수행하지 않았다. 전체②→①→여러③는 active이며 정상 신규 거래/readiness와 후속 인수는 열린 상태다.
