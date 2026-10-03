# I43 — STF 관리 근거의 분 사이 유효 기간

## 목표·경계

② 전체 전략패키지 paper-shadow 실행 환경/실제 데스크 → ① 같은 Rust 커널 연구 → 여러 ③ 패키지의 전체 목표를 유지한다. 이번은 기존 계획 §1-14-7의 다음 작업인 actual STF swing/pullback의 NextStfClose 유효 기간 연결이다. 구역/TP/runner·revision/주문·정상 신규 거래·복구/상주/데스크/최종 인수는 별도로 남는다. 신규 증가의 PACKAGE_PROGRAMS_UNBOUND, 공통 보호/감축·승인/회계 경로는 유지한다.

직전 계획 턴은 정본 실행 큐/완료 기준을 갱신한 진행이다. 2026-10-01 17:38:39 KST 호스트 시각과 own Cargo 미가동을 확인한 뒤 현재 source를 재대조했다. 운영 데이터/봇/collector/kill·의존 설치·비밀/FINAL·commit/push·타 프로젝트 변경은 없다.

## 현재 source 변경

- scenario management_conditions: 실제 resume 확정 봉에서 다음 STF 마감까지 known 근거를 허용하고 valid_until을 명시한다. 다음 마감에서 만료한다. pivot 확인 시각은 resume 봉 이후일 수 없으며 future/순서/정확한 symbol/TF/opened_at/가격 검증을 유지한다.
- runtime input/facts: actual STF close의 기존 pullback producer 결과를 EvalMemo에 전달한다. 공통 continuation과 package가 같은 결과를 재사용하여 별도로 pivot를 다시 계산하지 않는다. 공통 fresh trigger/ratchet/runner 의미는 변경하지 않는다.
- runtime state/package: 캠페인마다 PackageStfProof 한 건(bar/new STF swing/pullback)을 보존한다. 실제 STF 마감에만 갱신하고 다음 마감에 만료한다. missing/gapped close에 이전 근거를 연장하지 않는다. 관측된 swing 부재와 근거 프레임 부재를 구분한다. M15 swing은 이 cache의 STF 근거가 아니다. 기록 전용 RF 권한/owner·pin 거부/공통 보호는 유지한다.
- 판단 의미 버전은 engine v20·참조 A/B 0.12.0이며 이전 v19를 archived loader에 보존한다. 변경 전 A/B 0.1.0~0.11.0의 66개 source/IR/manifest byte/SHA256 기준선을 확보했다.
- 순수 조건 시험은 마감 다음 분/다음 마감 직전/정확한 reset·future 및 M15 source 거부를 검증한다. 실제 kernel 시험은 k_trail=2 합성 분봉의 확정 pivot→swing/pullback→다음 분→다음 마감 및 한 분 누락을 소비한다. 복원 캠페인 fixture이며 정상 새 entry부터의 거래 인수를 대체하지 않는다.

## 검증 기록

- 초기 핵심 2 target no-run Cargo session 22612 exit 0(9m55s). 이는 빌드이며 동작 시험이 아니다. terminal 결과 수거 후 사용하지 않는 StfBar import를 제거했다. own Cargo active 중 Rust를 수정하지 않는다.
- 변경 생산 경로 7개의 safety invariant check session 47443 exit 0(PASS). 선택 경로 안전 검사이며 전체 환경/동작 완료를 증명하지 않는다.
- 초기 새 CLI offline compile: 기존 22 unchanged·새 A/B 0.12.0 2 written, verify: 24 match. 이후 변경은 unused import와 시험 입력/기대 기록이며 최종 CLI freshness/compile/verify는 회귀 종료 후 재확인한다.
- 초기 actual 시험을 짧은 이름+--exact로 실행한 호출은 0 tests/25 filtered이며 실행 증거가 아니다. 곧바로 정확한 필터로 재실행해 actual kernel의 swing/pullback→다음 분→다음 마감/누락 사례 1개 exit 0을 확인했다. 초기 pure bundle_management 10개 exit 0도 확인했다. 이후 실제 fixture를 이전 저점보다 높은 pullback 저점으로 명확히 하고 다음 마감 receipt를 필수로 요구했다. 수정한 최종 입력의 동작 판정은 아래 회귀에 남긴다.
- 최종 source의 관련 10 target+lib/bins clippy session 59138 exit 0(14.62s), -D warnings. 변경 전 과거 자산 기준선 66개와 현재 66개의 byte/SHA256 대사 변경 0.
- 최종 관련 10 target 동작 회귀 Cargo session 12555 exit 0(빌드 21m58s). package_binding·bundle_management·bundle_entry·bundle_stages·strategy_registry·kernel_reuse·bundle_cli·arch_deps·arch_kernel_purity·no_private_capability 모두 통과했다. 수정한 실제 높은 저점의 swing/pullback→다음 분 유지→다음 마감/누락 만료 및 필수 next-close receipt도 통과했다. 운영 lake 대상 context_layer/kernel_order/kernel_stage는 실행하지 않았다. 관측 timeout으로 재시작하지 않고 같은 handle의 terminal 결과를 수거했다.
- 최종 production 7 paths safety session 82153 exit 0(PASS). PLAN/ARCH/상세 plan/STATUS와 파생 HTML 5장 갱신 exit 0, --check exit 0(parse_failures/evidence_missing/state_mismatch 모두 0), scoped tracked diff --check exit 0. 기존 bigpicture 147,790자/120,000자 경고는 유지하고 browser visual QA는 미실행이다. 소유 시험 prefix 8종 잔여 0을 확인했으나 최종 회귀 이후 재확인해야 한다.
- 당시 18:04:24/후속 18:06:49 재확인: Cargo session 12555와 PID 44880/30252는 running이었다. 같은 실행의 종료 결과를 위와 같이 수거했다. 운영 봇 상태 측정이 아니며 새 Cargo/재시작으로 대체하지 않았다.
- 18:21:06 최종 CLI freshness: binary 18:19:44.208 > 최신 runtime/scenario production source 17:56:46.803. 최종 offline compile exit 0(24 unchanged)·verify exit 0(24 match), 이후 과거 66파일 byte/hash 최종 대사 변경 0.

```text
cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime -p crypto-scenario -p crypto-shadow --test package_binding --test bundle_management --test bundle_entry --test bundle_stages --test strategy_registry --test kernel_reuse --test bundle_cli --test arch_deps --test arch_kernel_purity --test no_private_capability
```

## 다음 생산자·소비자 확인 범위

- PYRAMID: recipe compiler는 실제 event별 build-zone use/base/width 및 max_pyramid_adds 상한을 검증하고 RecipeIr 본문에 보존한다. runtime entry/pyramid는 원래 management owner를 가져오지만 현재 가격 계획은 common policies.pyramid를 evaluate_pyramid_event에 전달한다. 확인한 이 경로에서 더 좁은 recipe 띠와 1회 max-add 제한의 소비가 남는다(0회는 compiler가 empty events를 요구하므로 현재 event permissions 차단과 구분). 다음 연결은 exact owner의 width를 common retest offset 또는 pullback offset/cap과 min으로 적용하고 실제 추가 횟수 제한을 같은 후보 경계에 적용하는 것이다. 별도 가격/승인/effect 경로를 만들지 않는다.
- 확인 창/시간 연속성: BarBook::read_closed는 FINALIZED 봉만 반환하고 GAPPED는 목록의 hole이다. manage/input::read_trail_swings 및 manage/facts::read_pullback_trigger는 이 slice를 compute_confirmed_pivots에 전달하며 해당 pivot 함수는 배열 인덱스의 이웃을 검사한다. 이 정적 추적을 실제 장애 시험 결과로 바꾸지 않는다. 다음은 H1 가격 [106,105,104,101,103,105]에서 세 번째 시간봉에 한 분을 빼는 actual kernel fixture로, k=2 확인 창이 missing H1을 건너뛰어 proof를 만들지 않는지 검증하는 것이다. 근거 결손과 관측된 false를 구분하고, 영향을 받지 않은 확정 근거 보존/연속 봉 이후 회복도 인수한다. 이는 이번 NextStfClose 수명 시험의 다음 source/지원표 작업이다.

## 남은 일·정리

최종 source의 관련 동작 회귀·clippy/safety·fresh CLI/자산 불변 대사를 위 범위로 확인했다. 일반 pullback 근거 부재는 Unknown이며 전체 속성/확인 창 연속성/first-fill 공급/실제 target RETEST·I42 정상 history/여러 패키지 및 신규 거래 인수는 남는다. 구역·TP/runner·revision/주문·복구/상주/실제 데스크·② 전체 인수/① 연구/여러 ③도 남는다. 이번 유효 기간 변경을 I43/②/경제성 완료로 기록하지 않는다.

18:28:00 최종 실측: shared release 6,894,616,283B·8,271파일, debug 없음, C: 여유 304,177,504,256B, CLI 18,999,296B. 소유 시험 prefix 8종 잔여 0. 공유 rust/target 하나를 사용하고 신규 scratch/worktree/download/build 사본/운영 데이터 사본 0, 직접 삭제/확보 0B. RAII 임시물 자동 정리의 확보 용량은 따로 측정하지 않는다. 기존 미커밋 변경/운영 거래 증거를 보존한다. own Cargo/clippy/safety는 모두 terminal이며 새 운영 기동/정지·kill·의존/비밀·FINAL·commit/push 변경 없다. 최종 문서 마감은 아래에 기록한다.
