# 2026-10-02 I43 — native 늦은 체결 신원·해제 예약 정산

## 목표와 확인 범위

지속 목표는 전체② 패키지 paper-shadow 실행 환경/데스크→같은 커널① 연구→여러③이다. 직전 원장 hard failure 작업은 실제 결함 보완·최종 회귀 통과로 진척했다. 이어 EXEC-04/T20의 post-terminal 체결 정합을 진행한다. 운영 기동/상태 변경·외부 주문/서명·설치·새 backlog·commit/push 권한으로 해석하지 않는다.

현행 생산자=crypto-shadow::fills::evaluate_order_bar, 소비=runtime protection::apply_order_bars→booking::book_stage_fill→budget/ledger/debt. terminal finalize_order는 주문 제거·예약 해제·미진입 orphan campaign 제거를 수행하며 closed campaign의 stage fill은 거부한다. record_late_fill의 runtime source 호출은 검색 범위에서 미발견이고 시험 fixture에서 호출을 확인했다. Bar.late로 working increase를 소급 체결시키는 금지는 유지한다. 이 작업은 native producer→WorkingOrder 늦은 체결 reducer와 해제 예약 정산의 계약을 닫는 진행이며, runtime의 내부 원본 보존/도착·새 체결의 실제 캠페인 기장·복구 전체 인수는 후속이다.

## 실제 실패 재현

- 기존 shadow_fills의 합성 호가·aggTrade/봉 fixture를 재사용한 late_settlement 모듈을 추가했다. native queue는 8단위 원래 주문의 첫 봉3단위 부분체결을 만들고 다음 봉의 conservative trade-through는 잔여5단위를 만든다. 임의 ShadowFill을 만들어 정상 사례로 쓰지 않는다. 원래 두 봉 모두 취소 요청 전에 열렸고 receiver는 해당 receipt 없이 요청 후 봉으로 terminal을 확인한 상태다. IO/운영 데이터는 없다.
- 준비38486/3b9df8 exit1 E0599: validated ShadowFill의 접근자는 fields가 아니라 into_fields다. 실제 API에 맞춰 정정했다.
- actual47571/ba27cd exit1(build13.23s): canceled 주문에 native 첫3단위 receipt를 다시 전달하면 booked6·fills2로 증가했다. final receipt의 재전달은 AlreadyFilled로 실패했다. 기존 record_late_fill은 수량/terminal 검사 앞에 체결 멱등 검사가 없었다.
- fills.rs는 이미 보존된 native fill의 `(intent, filled_at)` 신원을 조회한다. native producer는 주문당 한 봉 마감에 booked fill 하나를 만든다. 같은 경제 payload의 재전달은 terminal 검사 전에 no-op이며 late 도착 메타데이터는 경제 신원을 바꾸지 않는다. 같은 신원의 수량/가격/fee/arm 변경은 ConflictingFill, 다른 intent는 ForeignFill로 거부한다. 별도 체결 인덱스/원장·숫자 임계값·실행 adapter를 추가하지 않는다.
- 기존 T20의 초과 수량 사례는 다른 체결 시각으로 구분했다. 같은 신원에서 내용만 다른 것은 이제 충돌이며, 별개 체결의 ExceedsTarget/AlreadyFilled 보호를 유지한다.
- 1차 수정 후 shadow4target60269/6b03be exit0(build39.82s). shadow_fills14는 신규 native 멱등/회복 annotation·FILLED 이후 이전 receipt replay·충돌/foreign3시험과 기존 cancel/partial/stop·비용 계약을 통과했다. effect_gate4·protection9·no_private_capability7도 통과했다.

## 해제 예약 정산 반영·인수 전 상태(06:49 KST)

CampaignBudget의 기존 used_reservations 신원 set을 같은 신원당 grant/체결 누계/최초 release projection으로 확장한다. 원래 승인 intent·target 수량을 저장하고 일반 record_fill은 open reservation에만 적용한다. release가 반환/보존한 최초 Released 근거는 덮어쓰지 않는다. reconcile_released_fill은 검증된 cumulative prefix만 받아 새로 정산된 risk를 반환한다. 반복 prefix는0, foreign/회귀/같은 qty의 다른 risk/원래 grant 초과는 상태 변경 없이 거부한다. 기존 filled-risk 계산을 공유하며 PYRAMID 첫 실제 체결의 add count는1회다. 닫힌 stage/원래 release·R0/미사용 예산과 outstanding risk를 다시 열지 않는다. 별도 per-fill journal은 없다.

production=crypto-shadow/src/fills.rs·crypto-campaign/src/reservation/{mod,build,pyramid_limit,settlement}. 기존 record_fill은 settlement 모듈로 옮겨 새 누계 정산과 risk 계산을 공유한다. 신규 shadow native receipt→해제 budget·debt 시험 및 BUILD/PYRAMID·반복/거부 원자성 시험을 추가했으며79223 실행 결과는 terminal 기록을 따른다. 이 시점에 runtime의 post-terminal receipt 전달/booking은 아직 연결하지 않았다. 패키지150자산은 추가 변경 전 SHA256/크기 baseline653327로 확보했다. 관련 source의 state digest 의미가 바뀌므로 이후 engine/package 신원을 갱신하고 과거 자산을 보존한다.

## 남은 인계

내부 shadow 체결 원본·원래 주문/승인·시각·핀을 terminal 이후에도 보존하고, 같은 booking/보호 경로로 정확히1회 합류시킨다. 제거된 orphan/이미 청산된 캠페인의 terminal을 보존하면서 실제 잔여 재고를 보호·정리하는 경계를 인수한다. 원장 실패/재생·중복/지연/kill·교체 정합도 포함한다. 그 뒤 필수 선언 readiness→정상 첫 전체 거래→full-state/suffix 복구·상주·실제 desk·공유 계좌/장애·5일 인수로②를 닫고①→여러③을 진행한다. PACKAGE_PROGRAMS_UNBOUND와 I43/②/전체 목표 미완을 유지한다.

## 1차 정산 인수와 신원 갱신

- budget/native/debt79223/a1ee9b exit0(build54.67s): reservation11·shadow_fills15·effect_gate4·protection9·no_private_capability7 통과. BUILD의0/20단위 초기 체결 및 CANCELLED/KILLED/EXPIRED 해제→늦은 cumulative30단위 정산/반복, PYRAMID 첫 늦은 체결의 add count1회, foreign/회귀/충돌/quantity·risk 초과의 전체 budget 불변을 확인했다. native queue3+trade-through5의 실제 receipt는 해제 grant에 합류하고 정확한 protection debt/ack를 만들며 WorkingOrder fill/fee는 반복으로 증가하지 않는다. 이1차 입력 뒤 synthetic u(P)/E를 native 원래 주문의100→98 기하로 맞췄으며 최종 source의 결과는 다음 terminal 기록을 따른다.
- 기존 사용한 예약 ID 신원의 set을 같은 cardinality의 projection map으로 확장했다. original release를 별도 수정하거나 per-fill 누계를 두번째 journal로 append하지 않는다. 별도 저장 경로/루프/TTL 숫자를 추가하지 않았으며 runtime 보존/복구 전체 인수는 남는다.
- engine v34/참조 A·B0.26.0 source와 metadata fixture9개 반영, v33도 archive primitive에 포함했다. fresh CLI64159/45b103 exit0(build5m00s). compile4819e7 exit0=50unchanged/2written, verifyd29ee8 exit0=52match. 원래50버전150파일 SHA256/크기 baseline653327과 최종156파일8adaa4의 대사: 과거150파일 변경0.
- 새 shadow child module은 tests/shadow_fills/late_settlement.rs로 배치하고 parent의 명시 path로 읽는다. Cargo가 tests 루트의 child를 별도 integration crate로 오인하지 않도록 정리했다. tests/reservation/settlement.rs도 기존 reservation target의 child다.
- production7경로 manual safety51435/598f97 PASS, 소유20Rust경로 fmt0d3417 exit0. 최종 runtime6/campaign3/shadow4/scenario3(16target)1335는 실행 중이며 결과는 terminal로만 기록한다. 기존 미커밋 변경·과거 자산·shared target을 보존했다.

## 최종 인수와 회계 join 보강(07:22 KST)

- 최종16target1335/69d70c exit0(build10m18s). runtime=arch_deps18·3.02s/arch_kernel_purity15·2.51s/bundle_cli3·0.08s/kernel_reuse5·2.03s/package_binding39·31.59s/strategy_registry6·0.76s. campaign=reservation11/approval13/accounting_identity10; shadow=shadow_fills15/effect_gate4/protection9/no_private_capability7·5.59s; scenario=bundle_entry6/bundle_management12/bundle_stages5. 순수 계산 시험은 각각0.00s 또는 scenario0.01s로 출력됐다. 소요는 운영 지연/성능 예산·경제성의 증거로 쓰지 않는다.
- 명령: cargo test --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime -p crypto-campaign -p crypto-shadow -p crypto-scenario --test package_binding --test strategy_registry --test kernel_reuse --test bundle_cli --test arch_deps --test arch_kernel_purity --test reservation --test approval --test accounting_identity --test shadow_fills --test effect_gate --test protection --test no_private_capability --test bundle_entry --test bundle_management --test bundle_stages.
- 4lib+같은16target cargo clippy … -- -D warnings16682/523d3f exit0(10.57s). 이후 production source 변경0이다. 마지막 보강은 기존 accounting_identity 시험의 late owner를 원래 grant와 맞추고 기존 불일치 사례에서 새 cumulative 정산을 소비하도록 확장한 시험 변경뿐이다.
- 기존 filled-risk 회계 시험은 CONFIRMATION 취소 후 실제 CampaignLedger에5단위 fill을 기장하면 일반 record_fill이 UnknownReservation으로 거부되고 BuildRiskFilled 항등식이 깨지는 사례를 이미 포함한다. 그 원인을 지우지 않고 보존했다. 원래 grant intent의 late receipt→새 정산 후 ledger.validate_against_budget가 일치하며 원래 Closed(Cancelled)/Released·outstanding0을 유지하고 반복 정산0 뒤에도 대사가 일치함을 추가했다. 강화 accounting_identity93973/ed29cb exit0(build10.28s/10계약), 해당 lib/test clippy5cf4c7 exit0(1.46s). 이 보강은 native receipt 전달의 runtime 인수가 아니라 실제 pure CampaignLedger↔Budget 소비 계약이다.
- source7경로 manual safety51435/598f97 PASS 이후 production 변경0, 최종21소유 Rust경로 rustfmt --check --edition 2024 --config skip_children=true51ccaa exit0. scoped git diff --check0e9d37 exit0. 새 child/session의 trailing whitespace는 별도 소유 파일 검사로 확인한다.
- 최종156패키지 자산9c455f 대사: 과거150파일 크기/SHA256 변경0, 추가6파일도 생성 뒤 변경0. fresh CLI64159/45b103·compile4819e7=50unchanged/2written·verifyd29ee8=52match. 새 version은 unreleased worktree 참조이며 active registry/운영 설정을 바꾸지 않았다.
- PLAN/ARCHITECTURE/상세plan/STATUS에 순수 계약 인수와 runtime의 보존/전달·기장/보호·원장/복구 미완을 분리해 반영했다. 기존5 HTML c8b208 재생성 exit0, --check51d0ec exit0(parse_failures/evidence_missing/state_mismatch 모두0). 큰그림147,792자의 기존120,000자 예산 경고는 내용 삭제 없이 유지했다. 화면70%는 과거 checkpoint7/10 집계이고 전체②/①/③의 완료율이 아니다.

## 정리와 다음 실행

07:19:28+09:00 실측 e2233a: shared rust/target/release6,964,950,390B·8,536파일, debug없음, C: 여유329,602,519,040B. 실행한 테스트의 ledger/revision/registry/startup/bounds/bundle/immutable/refuse TempDir prefix 잔여0. 새 scratch/worktree/build 사본/download·운영 자료 사본0, 직접 삭제/확보0B. shadow child를 tests 루트에서 자기 하위 폴더로 옮겨 단독 test crate 오인을 제거했다. shared target과 다른 작업 파일/프로세스를 보존했고 이번 Cargo/clippy/safety/CLI handle은 모두 terminal이다. 외부 skill/plugin/app·의존 설치·운영 기동/킬·비밀/FINAL·실주문·commit/push 변경0이다.

다음은 단일 common shadow 경로에서 내부 receipt의 원본·발생/도착/available_at·원래 order/승인·package/recipe pin·u(P)를 보존하고, terminal/orphan/이미 closed 캠페인의 실제 재고를 정확히1회 기장·보호·정리하는 runtime 소비 연결이다. 이미 끝난 캠페인의 terminal/회계 이력을 덮어쓰거나 새 진입으로 재무장하지 않는다. 원장 실패·반복/지연·A/B 교체·kill·재생/복구도 같은 경로로 인수한다. 이후 필수 선언 readiness→정상 첫 전체 거래→I44/상주/실제 desk/공유 계좌·장애/5일 인수로②를 닫고①→여러③을 진행한다. PACKAGE_PROGRAMS_UNBOUND와 I43/②/전체 목표 미완을 유지한다.
