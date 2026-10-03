# I42 — 레시피 조건·셋업·단계 진입 프로그램 소비 (2026-10-01)

## 목표와 판정

② 전체 전략패키지 실행 환경을 이어서 구현한다. 원래 full pin의 레시피 셋업·단계 조건과 bundle stage program을 기존 공통 qualification 이후, intent 소비 이전에 평가하고 근거를 기록한다. I42 전체 인수·실제 신규 진입/관리·가동·경제성 완료가 아니다. I43 및 통합 인수 전 PACKAGE_PROGRAMS_UNBOUND 신규 증가 차단 유지.

직전 목표 턴은 코드/검증 상태를 권위 계획과 세션 기록에 반영한 진행이었다. 이번 턴은 현재 작업 트리·정본·생산자→소비자 경로를 다시 읽고 다음 구현을 수행했다. 다른 미커밋 변경을 보존한다.

## 변경 범위

- scenario bundle/conditions: 실제 common TriggerHit와 원래 레시피의 timeframe·anchor·direction·price_basis·confirmation·available_at를 대조한다. 현재 연결 범위는 common qualified trigger 및 CONFIRMATION의 원래 LevelEvent이다. pinned/target anchor·against 방향·보호/증거/phase 조건 등 이 어댑터가 입증하지 못하는 근거는 Unsupported/Unknown이다. 이름만 맞춰 허용하지 않는다.
- 선행 사건은 같은 track/sTF/symbol/episode의 실제 LevelEvent 이력에서 가용 시각의 엄격한 순서로 읽는다. 서로 다른 사건처럼 중복 사용하지 않고 동일 idempotency key의 서로 다른 본문은 Ambiguous이다. 누락·미래·다른 track/episode의 근거로 통과하지 않는다. retained 이력 결손은 알려진 false로 전환하지 않아 NOT으로 허용을 만들지 않는다.
- 셋업은 card 생성 이후, 공통 hit 이전의 phase/required_sequence 근거를 요구한다. 현재 episode 전 접근 사건은 해당 card lifetime와 episode 시작 이전 범위에서만 읽는다. phase는 지원하는 실제 LSM row의 전이 결과로 판정한다. TOUCH 이름만으로 TESTING이라고 가정하지 않는다.
- reset별 조건 소비 키: NEW_EPISODE·NEW_TOUCH·NEXT_STF_CLOSE·CAMPAIGN_CLOSE를 명시한 epoch와 full package content hash/레시피/조건 본문/card로 canonical digest한다. 기존 TriggerLedger에 append-only 조건 소비를 보존하며 reset은 새 키를 만든다. 과거 소비를 지우지 않는다. 이전 ledger JSON은 기본 빈 조건 집합으로 decode한다.
- bundle/entry: 레시피 stage any_of AND setup AND owner-bound bundle stage when를 평가한다. 필요한 condition만 기록하며 관리 condition table 전체를 매 barrier에 복제하지 않는다. 평가 자체는 주문/예약/trigger 소비를 하지 않는다.
- runtime entry/package·trigger: 기존 공통 qualification 뒤 pinned body를 평가하고 PackageEntryRecord를 P2 PackageEvaluated로 전달한다. entry 적격과 execution_ready를 분리하며 관리 미연결이면 intent 소비 전 거부한다. 이후 통합이 허용된 경로에서만 기존 intent 소비 결과에 조건 소비를 붙인다. 기존 final posting/kill/risk/중복/보호 경로를 대체하지 않는다.
- runtime StepCampaign은 현재 kernel BTC context를 빌려 사용한다. 단계 fact의 alignment는 카드에 고정된 과거 값으로 대신하지 않고 실제 현재 trend 관측과 BTC context로 계산하며 관측 expiry를 보존한다. ledger 전체 clone 없음.
- typed PackageEntryRecord는 desk/research 조회 계약이며 주문 권한이 아니다. pin·card revision·recipe/stage·실제 trigger·setup/조건/program 평가·execution_ready를 담는다.
- 판단/기록 의미 버전은 engine v13, 참조 A/B 0.5.0에 고정한다. v9/0.1.0~v12/0.4.0 8개 과거 불변 자산을 덮어쓰지 않는다. 두 registry grammar fixture의 버전 예산은 실제 보존 10개로 명시했고 frozen byte 예산 192KiB·운영 assembly 예산은 유지했다.

## 검증 기록

초기 타입 검사에서 새 시험의 immutable ledger borrow와 mutation이 겹친 오류를 수정했다. 추가 셋업 코드에서 존재하지 않는 Accepted phase를 쓴 오류는 domain의 실제 enum·LSM 전이 코드를 읽고 row별 결과로 보완했다. writer 시험에서는 실제 LedgerPolicy/LedgerTail 필드·상수를 확인해 잘못된 필드 참조를 수정했다. 합격선이나 운영 정책을 완화하지 않았다.

첫 격리 실행: bundle_entry 4·bundle_programs 5·entry_intent 13·trigger_grammar 22 pass, exit 0, release build 1m51s. 이후 셋업·CONFIRMATION/CONVICTION·실제 writer 시험을 추가했으므로 아래 최종 실행 결과로 판정한다.

최종 구현의 cargo clippy --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime -p crypto-scenario -p crypto-py --lib --bins --test bundle_entry --test package_binding --test strategy_registry --test kernel_reuse -- -D warnings: exit 0. 최종 검사 0.88s.

선택 14 target --no-run release 빌드는 handle 19688로 시작했다. 동일 핸들의 terminal 결과를 확인한 뒤 실행 결과를 기록한다. 운영 lake kernel_order/kernel_stage 전체 target은 실행하지 않는다.

## 남은 인수와 작업 경계

후속 최종 검증 연결: `session_20261001_i42_stage_plan.md`의 v14 최신 소스 선택 회귀에서 bundle_entry 6·package_binding 17(이 세션의 실제 pinned receipt→writer roundtrip 포함)이 모두 pass였다. 후속 source/참조 버전은 v14/0.6.0이고 이 세션의 v13/0.5.0 10개 과거 자산은 보존했다. 이 후속 결과로 현재 writer fixture의 실행을 확인하며 앞 no-run의 당시 미기록 부분을 새 전체 거래/운영 인수로 대체하지 않는다.

current hit 외의 trigger 이력·지원하지 않는 phase/보호/증거/앵커 방향, 실제 capability/coverage 및 정상 H4/H1 생산자, 복수 레시피 후보 전체 소비, package의 skipped stage가 다음 단계 선택/예산에 반영되는지와 build_zones 폭 제한의 실제 가격 소비, 큰 trace 16KiB/CAS·보존 예산·조건 소비의 full checkpoint 복구는 남는다. 현재 find_next_stage는 공통 card.stages/예약 상태를 보고, 단계 cap과 CONVICTION zone은 common policy를 읽는다. pinned recipe의 단계 생략/더 좁은 zone을 전체 소비했다고 주장하지 않는다. 현재 지도 정책은 D1 min_history 365봉 등 정본 warm-up 계약을 요구한다. 짧은 합성 prefix나 주입 관측으로 정상 생산자→신규 진입의 전체 인수를 입증하지 않는다.

순수 common trigger→registry의 pinned IR→typed receipt→격리 실제 ledger writer 시험을 전체 Kernel→entry/fill/manage E2E로 확대하지 않는다. I43 관리/revision, I44 full-state/suffix, I34-b 상주/저장/성능, I35 실제 데스크, I45/I46 전체 교체·공유 자본·회계·장애 및 I37 인수 뒤 R10~R12 연구/패키지 생산 순서를 유지한다.

## 권한과 정리

기존 dependency·공유 rust/target release만 사용한다. 운영 store 조회/복사/수정·봇/collector/live-store replay 기동·kill 해제·비밀 변경·외부 모델/플러그인·설치·commit/push 없음. 새 scratch/worktree/build 사본/download 없음. fixture TempDir는 소유 시험 종료 후 자동 정리 대상이며 실제 terminal 뒤 확인한다. 직접 삭제/확보 용량은 종료 시 기록한다.
