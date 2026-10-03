# 2026-10-01 — I43 원래 owner의 PYRAMID 구역·체결 횟수 제한

## 목표·현재 범위

전체 목표는 ② 패키지 paper-shadow 실행 환경/실제 데스크→① 같은 Rust 커널 연구→여러 ③ 전체 패키지 제작이다. 이번은 I43의 원래 entry owner가 선언한 PYRAMID 구역 폭·횟수 제한을 실제 후보 계획에 소비하는 작업이다. first-fill/actual RETEST·TP/runner·revision·정상 신규 거래·전체 복구/상주/데스크 인수를 대신하지 않는다.

선행 v22 actual 11H/관련 7 target 실행·28 bundle 검증·과거 78파일 불변은 같은 확인 창 세션 결과에 마감했다. v23 수정 전 과거 A/B 0.1~0.14의 source/IR/manifest 84파일 크기/해시 기준선을 확보했다.

## 생산자→소비자와 변경

- 기존 compiler는 recipe build zone의 use/base/width 및 max_pyramid_adds를 제한한다. 기존 runtime 후보는 exact package pin→read_management_recipe로 원래 owner를 읽지만 공통 PyramidPolicy만 실제 planner에 전달했다. 공통 budget의 adds_filled는 일부라도 체결된 추가를 한 번 센다.
- `crypto-campaign/src/pyramid/package.rs`는 원래 recipe의 declared event/disable/max count와 해당 event의 유일한 zone use/base/positive width를 확인한다. owner width는 retest offset 또는 pullback cap/offset을 공통보다 좁히기만 한다. 후보 계획은 기존 evaluate_pyramid_event로 이어져 trigger/room/eligibility/size/R0/공통 최대 횟수·예약 계약을 재사용한다. 새로운 executor·budget·탐지기를 만들지 않는다.
- `crypto-runtime/.../entry/pyramid.rs`는 실제 pinned entry recipe 본문을 이 adapter에 전달하고 package 거부를 기존 drop 사유로 남긴다. 승인·중복·risk gate·shadow effect·kill 및 전역 PACKAGE_PROGRAMS_UNBOUND는 유지한다. 정상 신규 거래 허용/기동 완료가 아니다.
- 의미 신원 v23/참조 A·B 0.15.0 source 추가, archived loader에 v22 보존, current fixture 9곳 갱신. 과거 버전은 덮어쓰지 않는다. 0.15.0 frozen IR/manifest는 최종 fresh CLI 빌드 뒤 생성·검증해야 한다. DRAFT/UNMEASURED 유지.

## 실행 검증

최종 관련 8 target+lib/bins clippy exit 0(9.41s). 변경 production 5 paths safety session 18339 최종 exit 0(PASS)을 수거했다. source 컴파일/정적 안전 증거이며 동작 통과를 대신하지 않는다.

`crypto-campaign/tests/pyramid/package.rs`는 기존 공통 시장/예산/예약 fixture를 사용한다. long/short·retest/pullback에서 0.10→0.025 폭의 실제 post/cap·수량 변화와 R0/공통 layer cap·timebox를 검사한다. max=1의 실제 예약→두 부분체결→취소 뒤 추가 거부, 미체결 open-order 차단·kill·공통 max=2를 확인한다. 더 좁은 공통 가격 유지와 ambiguous/invalid numeric zone·disable/undeclared/zero max 거부도 검사한다. 실제 retest LSM producer 전체 발화나 정상 첫 거래 시험으로 주장하지 않는다.

```text
cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-campaign --test pyramid -- --test-threads=2
```

초기 session 20030은 exit 1(1m51s), 기존 common 7건 통과·새 3건 실패였다. 정확한 실패는 `pyramid.event: RetestAfterTAccept: a declared event has its build zone and continuation proof`다. 새 fixture가 event/zone만 추가하고 필수 RETEST 지속 근거를 함께 선언하지 않았던 문제이며 common planner 실패나 생산 정책 결함으로 바꾸어 보고하지 않는다.

terminal 확인 뒤 fixture에 기존 B의 실제 proof_t_accept/proof_retest_hold/proof_retest_reject 선언을 함께 재사용하고 compiler validation을 유지했다. wrong base/enable-over-common 거부 사례도 보완했다. 후속 campaign pyramid clippy session 11371 exit 0(11.86s). 수정 후 위 동일 동작 시험을 새로 시작했으며 결과를 수거 전 통과로 기록하지 않는다. 이후 관련 runtime/scenario/architecture 회귀·fresh CLI/30 bundle·과거 84파일 불변을 인수한다. Rust source는 own Cargo 실행 중 수정하지 않는다.

## 변경 파일·남은 일·정리

새 campaign adapter/시험 모듈, 기존 pyramid mod/시험 target·runtime entry pyramid·engine/archived loader·current fixture 9곳·A/B 0.15.0 source, 기존 PLAN/상세 plan/ARCH/STATUS/이 결과와 파생 화면을 갱신한다. 공통 지침/AGENTS를 수정하지 않는다.

이번 PYRAMID 동작/자산/관련 회귀→first-fill/actual RETEST 지원 인수·TP/runner→revision/late fill→정상 생산자/복수 후보/readiness/첫 전체 거래→전체 복구/상주/실제 데스크/공유 계좌·교체/장애/5일 인수→연구/여러 패키지 제작이 남는다. 종료일/전체 완료율/경제성을 주장하지 않는다.

공유 rust/target 하나만 사용한다. 새 scratch/worktree/build 사본/download/운영 데이터 사본 0, 직접 삭제/확보 0B. 격리 시험 외 봇·collector·운영 store replay/kill·의존 설치/비밀·FINAL·commit/push 변경 없음. 최종 자원/소유 임시물/문서 검증은 아래 마감 커서에 기록한다.

## 최종 선택 검증과 실행 중인 다음 커서

fixture 보완 후 동일 pyramid 동작 session 51473 exit 0(24.17s), 실제 common/package 10건 통과했다. long/short와 두 이벤트의 post 105.20→105.05 / 94.80→94.95·cap/quantity 차이, R0/layer cap/timebox, 일부 체결 두 번에도 count=1·owner max=1 거부, common open-order/kill 및 max=2의 다음 후보 허용을 확인했다. 시험은 common planner/실제 budget reservation/fill에서 실행됐으며 정상 신규 kernel 진입을 인수한 것은 아니다.

최종 11 target+lib/bins clippy exit 0(0.84s). 앞선 명령에서 no_private_capability가 crypto-shadow target임을 빠뜨려 target 선택 오류 exit 1이었고, 실제 경로 확인 후 crypto-shadow를 포함한 아래 명령이 통과했다. compiler/안전 검사 실패를 숨기거나 코드 계약을 완화한 것이 아니다. source safety 최종 PASS를 유지한다.

```text
cargo clippy --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-campaign -p crypto-runtime -p crypto-scenario -p crypto-shadow --test pyramid --test package_binding --test bundle_management --test bundle_entry --test bundle_stages --test strategy_registry --test kernel_reuse --test bundle_cli --test arch_deps --test arch_kernel_purity --test no_private_capability --lib --bins -- -D warnings
cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-campaign -p crypto-runtime -p crypto-scenario -p crypto-shadow --test pyramid --test package_binding --test bundle_management --test bundle_entry --test bundle_stages --test strategy_registry --test kernel_reuse --test bundle_cli --test arch_deps --test arch_kernel_purity --test no_private_capability --no-run
```

후속 no-run session 92533은 live다. 20:16:08 같은 handle을 재조회하고 own Cargo 42592/34360·rustc 40360/31876를 확인했다. 다른 Cargo 계열의 소유 판정/중지를 하지 않는다. 빌드 timeout을 terminal로 해석하거나 재시작하지 않는다. 관련 runtime 동작·fresh CLI/30 bundle 검증은 아직 미실행으로 보존한다. 20:15:48 과거84파일 byte/hash 대사 변경 0, 소유 시험 prefix 8종 TempDir 잔여 0이다.

20:12:44 자원: shared release 6,906,540,946B·8,319파일·debug 없음, C: 여유 303,341,658,112B. 새 build 사본/scratch/worktree/download·운영 자료 사본 0, 직접 삭제/확보 0B. 활성 shared target은 보존하며 빌드 중 변동 용량을 정리 성과로 주장하지 않는다.

다음 TP/runner 읽기 전용 추적: Rust에서 take_profit_events의 직접 필드 참조는 recipe 타입과 nonempty compiler 검사에서 확인했다. 실제 target event는 runtime ManageInput→common manage/matrix→runtime Reduce/Tactical/Exit 효과로 이어지고 runner_fraction/runner_rule은 공통 판정으로 공급된다. 이 범위에서 package TP 선언을 그 실제 결정 경로가 소비한 증거는 미발견이다. 소비 구현·현재 계약의 선택 행동/의무 감축 소유 검토가 다음 작업이며 임의 runner override·의무 보호/감축 veto를 만들지 않는다. actual first-fill/RETEST producer와 revision/정상 거래 인수도 계속 열린다.

최종 문서 검증: 기존 HTML 5장 갱신 exit 0, --check exit 0(parse_failures=0 evidence_missing=0 state_mismatch=0), scoped tracked diff --check exit 0 및 새 module/test/report whitespace 오류 0. 기존 bigpicture 147,790자/120,000자 경고 유지, browser visual QA 미실행. 이 문서 정합을 runtime 인수로 전용하지 않는다.

20:20:52 최종 커서: 같은 session 92533은 여전히 live, own Cargo 42592/34360·rustc 52644/39184 확인. CLI 19:46:19.039 < 최신 production source bundle_cli.rs 20:03:14.216으로 v23 freshness 미충족이다. 오래된 CLI로 0.15.0을 생성/검증하지 않는다. 다음은 같은 handle 수거→최종 source와 CLI freshness→30 bundle/과거84파일 불변→관련 실제 runtime/architecture 동작 검증이다. 현재 common/package 10건 동작은 확인됐지만 이 build와 runtime/자산 전체 인수는 아직 진행 중이다. 전체 목표는 유지하며 완료로 선언하지 않는다.

## 후속 실제 수거·fixture 보완

관련 11 target no-run session 92533은 exit 0(15m33s)으로 종료했다. CLI 20:28:06.319는 최신 production source 20:03:14.216 이후 빌드다. 새 CLI compile은 기존 28 unchanged/신규 2 written, verify는 30 match다. 20:42 이후 과거84파일의 byte/SHA256 최종 대사 변경 0을 확인했다.

실제 11 target 실행에서 package_binding 26, strategy_registry 6, bundle_cli 3, pyramid 10, arch_deps 18, arch_kernel_purity 15, no_private_capability 7건은 통과했다. bundle_management는 3통과/7실패, bundle_entry 6실패, bundle_stages 5실패, kernel_reuse 4통과/1실패다. 실패 원인은 실제 소스/오류 대조 결과 네 시험 파일의 engine v22 기대값이 현재 v23 자산/출력과 충돌한 것이다. 이를 production 결함이나 통과 결과로 기록하지 않는다.

bundle_entry/bundle_management/bundle_stages의 AvailablePrimitives를 v23으로 맞추고 kernel_reuse의 실행 metadata 기대값은 KERNEL_ENGINE_VERSION을 참조하도록 보완했다. 실제 목표 Accept 뒤 LEVEL_HELD 재접촉을 만드는 package_binding 시험도 추가했다. 이 시험은 기존 synthetic warm-history와 복원 campaign/주입 target을 사용하며 정상 첫 신규 진입 증거가 아니다. 공통 T1RejectRunner 종료를 유지하면서 package RETEST 읽기를 확인한다. RETEST 소비 결함은 이 시험의 실제 결과를 수거한 뒤 판정한다.

추가 시험 helper의 미사용 HOUR import로 targeted clippy가 exit 1을 반환했다. 그 import만 제거한 뒤 같은 5 target clippy는 exit 0(2.27s)이다. 수정 후 5 target 실제 시험은 Cargo session 94829로 진행 중이다. 이 재실행 및 실제 RETEST 결과는 아직 미확정이며 신규 증가 guard/전체 I43·② 인수는 유지한다. 새 production 의미/engine/package 판본 변경은 없다.

후속 session 94829은 exit 1로 종료했다(build 5m53s). 수정된 기존 시험은 kernel_reuse 5·bundle_entry 6·bundle_management 10·bundle_stages 5 및 package_binding의 기존26건 전부 통과했다. 새 actual RETEST 한 건만 실패했다. 실제 H4 LEVEL_HELD/L06·REJECT 형태·선행 H3 ACCEPT/L10은 생성되었지만 package event oriented=REJECT/predecessor=None/build truth=FALSE로 재현되었다. 이 실패는 owner 폭/횟수 adapter의 실패가 아니라 후속 target 조건 소비 결함이다. 신규 RETEST 보완은 별도 `session_20261001_i43_target_retest.md`에 기록한다. v23 owner adapter의 위 범위 동작·30자산·과거84파일 불변 검증은 닫되 전체 I43/정상 신규 거래/readiness는 닫지 않는다.
