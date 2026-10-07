# CORE5 구조 진입·관리 패키지 직접 구현

## 목표와 범위

대표님 2026-10-05 지시: BTC 중심 CORE5의 롱·숏 시나리오, 단계 구축, 익절·러너, 근거 있는 승자 확대를 구현한다. 연구·백테스트를 구현의 대체 목표로 삼지 않는다. 이 기록은 새 구조 패키지의 선언·공통 평가 경로와 관련 검증을 다룬다. 전체 자동매매 환경·실시간 데스크·수익성의 완료 기록은 아니다.

## 반영

- `strategies/packages/MJR_REJECTION/1.0.0/`: 기존 S/A 문법을 재사용한 새 대칭 SB-R/RF-R 레시피. M5 거부 또는 M1 스윕 회복→sTF HELD→새 확정 swing으로 구축하고, 새 방향성 PULLBACK_RESUME을 승자 확대 근거로 선언했다. 필수 하드 무효화·비상 보호·T 사건 익절은 공통 계약을 유지한다.
- `strategies/packages/MAJOR_REJECTION/1.0.0/`: 위 레시피의 전체 패키지. CORE5·H1/H4, 양방향 거부. 관리의 fresh pullback 조건과 공통 WITH/promoted·수익 재고·위험 승인 모두를 통과해야 추가 위험이 가능하다.
- `strategies/packages/MAJOR_ACCEPTANCE/1.0.0/`: 기존 B 레시피의 전체 패키지. CORE5·H1/H4, RB-R/SX-A. 이탈 뒤 리테스트 지정가, 확인된 ACCEPT, 목표 수용 뒤 새 타깃 여지와 공통 승인에 따른 RETEST 확대를 사용한다. 단순 돌파 종가 추격을 추가하지 않았다.
- 두 전체 패키지는 `DRAFT`·`UNMEASURED`. 초기 수치는 기존 공통값을 재사용하고 미측정으로 표기했다. 원래 A/B 불변 버전은 수정하지 않았다.
- `rust/crypto-runtime/tests/major_structure.rs`, `major_structure/management.rs`: 실제 닫힌 봉 trigger→후보 평가와 패키지 관리 프로그램→공통 manager 경로를 검증한다.
- `major_kernel.rs`, `major_kernel_fixture/mod.rs`: 기존 6,200봉 정상 이력을 그대로 사용해 거부/BTC 롱, 수용/ETH 숏을 각각 빈 genesis에서 검증한다. 공통 승인·자본 예약→native TradeThrough 체결→소유 핀→관리·보호→실제 감축이 이어져야 통과한다. 복원 포지션·강제 체결·mock 승인 입력은 사용하지 않는다.
- `first_trade_fixture/mod.rs`, `package_binding_fixture/catalog.rs`: 참조 A/B 전용 시험의 카탈로그를 ID로 제한했다. 새 패키지 추가가 기존 참조 시험에 암묵적으로 다른 전략을 활성화하지 않게 했다. 기존 인수 단정과 예산은 유지했다.
- `ARCHITECTURE.md`, `config/v3/storage_policy.toml`, `PLAN.md`, `plan/scenario_first_v3.md`: 대표님 후속 지시에 맞춰 빌드 캐시 8GB를 계획 기준으로 명시했다. 실제 여유·메모리·다음 재사용 여부로 판단하며, 곧 재생성할 캐시를 지우거나 수치 초과만으로 작업을 중단하지 않는다. 저장 정책의 소유자·관측과 거래 증거 보존은 유지한다.

## 실행 근거

- 현재 소스 CLI 빌드: `cargo build --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-runtime --bin crypto-runtime` → exit 0.
- `recipe compile --root strategies` → 기존 9개 unchanged, 새 MJR_REJECTION written, refused/mismatched 0. 이 명령은 기존 실행 파일로 먼저 수행했으며 아래 현재 소스 full-bundle compile이 레시피를 다시 검증했다.
- 현재 소스 CLI `bundle compile --root strategies` → 새 2개 written, 기존 76개 unchanged. `bundle verify --root strategies` → 모두 match.
- `cargo test --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-runtime --test major_structure -- --test-threads=1` → exit 0. CORE5 각각 SB-R/RF-R/RB-R/SX-A의 실제 봉 조건, 미래 봉/원인 사건 결손 거부, 불타기 경로 구분, fresh·방향성 근거 결손 거부, kill/data gap/공통 적격 차단, 필수 익절·러너·비상 처리 보존을 확인했다. 관리 시험의 공통 적격 입력은 fixture이므로 이 결과만으로 실제 risk gate→체결을 인수하지 않는다.
- 최초 위 시험 컴파일은 루트 test 모듈의 잘못된 `pub(super)` 가시성으로 실패했다. 소유 시험 helper의 가시성을 수정한 뒤 재실행했다. 생산 코드나 합격 기준을 바꾸지 않았다.
- `arch_deps`, `arch_kernel_purity` → 통과. 단일 의존 방향·private/signing 의존 금지·커널 순수성·surface 원장 접근 금지를 확인했다.
- `kernel_first_trade` → 통과(107.77초). 기존 참조 패키지의 정상 producer→신규 진입/체결→교체→원래 핀 관리→종료·원장 정합이 새 카탈로그 항목 때문에 달라지지 않았다.
- `package_binding` → 41 passed(548.15초). 기존 활성 선택·핀·호환성·선언·관리 계약 회귀를 확인했다.
- `cargo test --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-runtime --features live --test major_kernel --test live_census --test live_ws_routes --test live_ws_transport -- --test-threads=1` → exit 0. 새 패키지 `major_kernel`은 91.58초에 통과했다. 함께 실행한 공개 WS 검증은 별도 `session_20261005_public_ws_routes.md`에 기록했다.
- `major_kernel` 첫 실행은 receipt의 `recipe`가 직렬화된 문자열인데 시험이 객체로 읽어 실패했다. 생산자 `PackageEntryRecord`의 실제 타입을 확인해 해당 시험 접근만 수정한 뒤 위 명령으로 통과했다. 생산 진입 조건·사이징·체결 규칙은 변경하지 않았다.
- `maintain_plan real_policy_matches_architecture_without_defects --exact` → passed. 빈 격리 루트에서 실제 정책과 ARCH 계약의 일치를 확인했으며 운영 정비는 실행하지 않았다.
- `crypto-shadow --test no_private_capability` → 7 passed. 공개 시장 데이터 경로는 허용하고 private/order/signing 능력은 거부하는 작업 트리 검사를 통과했다.
- `cargo clippy --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-runtime --features live --test major_structure --test major_kernel --test live_census --test live_ws_routes --test live_ws_transport --test kernel_first_trade --test package_binding -- -D warnings` → exit 0. 첫 검사에서 새 시험의 Copy 타입 불필요 clone 한 건을 발견해 제거한 뒤 통과했다.
- 변경 Rust 파일 rustfmt 검사를 통과했다. 레시피/패키지·Rust 시험만 대상으로 한 수동 safety는 PASS. WS 생산 코드까지 포함한 최종 safety는 **0 errors, 1 warning**: 기존 공개 REST host `https://fapi.binance.com`를 범용 검사기가 endpoint 경고로 분류했다. 위 private capability 가드와 폐쇄된 공개 GET allowlist로 확인했으며 검사 우회·예외 추가는 하지 않았다. `--skip-env-keys`를 사용해 비밀 값은 읽지 않았다.
- 최초 및 최종 검증에서 작업 전 저장한 기존 패키지 파일 255개의 SHA-256과 대조 → 변경 0. 최종 현재 소스 CLI `bundle verify`도 78개 모두 match.

| 산출 | content hash |
|---|---|
| MJR_REJECTION 1.0.0 | `1d093af9103e53666f5c7a768c60e07ff3c0577b60d939f62ce584d32a9051b5` |
| MAJOR_REJECTION 1.0.0 | `1180b85c786e1d21db1b5ad1803ccb97d493264a581954deabcc80155b61501e` |
| MAJOR_ACCEPTANCE 1.0.0 | `32bfe48d429de715987c44130eb12609965af75a5fd71d7ec293aa0902bbcd15` |

## 남은 범위와 인계

1. 새 패키지의 정상 가격 이력→카드→공유 승인→native 체결→관리·감축을 확인했다. 새 시험은 WriterSink=None이므로 새 패키지의 원장 영속화·복구·전체 종료까지 인수한 것은 아니다. CORE5×4 진입 조건은 별도 primitive 시험 범위이며 정상 kernel 체결 시험은 위 두 사례다. registry 운영 활성·경제성 승격은 하지 않았다.
2. L2 입력 추적: 공개 WS decoder는 U/u/pu와 delta를 받지만 recorder는 ID 연속성까지만 처리한다. `crypto-data`의 snapshot+diff 복원→소비 시점 top-N BookFact→기존 커널이 다음 연결이다. 원시 틱 저장·체결량 추정·별도 실행 경로를 만들지 않는다. 현재 BookFact 소비 경로 자체는 이미 존재한다.
3. 실제 데스크: 관측 가능한 driver/bar/book/capability 객체는 있지만 runtime projection→Arrow readmodel→surface→실제 화면 연결이 남는다. 기존 mockup의 합성 데이터를 실시간이라고 보고하지 않는다. Svelte/차트 및 WS 의존성 변경·설치는 별도 명시 권한이 필요하다.
4. 호가 복원만으로 시장가 깊이 소진 모형이 완성되지 않는다. 기존 reduce-only 시장가는 다음 봉 가격·slip 모형이므로 주문 정책 확장과 실제 깊이 모의 체결은 별도 인수한다.
5. BTC 신호를 알트 정렬에 반영하는 기존 경로는 유지했다. 자본 배분의 BTC tie-break를 무조건 BTC 우선 할당이나 상관 군집 위험 제한으로 과장하지 않는다.

## 자원·정리

- 공유 호스트의 다른 Cargo 작업이 끝난 뒤 단일 작업(`-j 1`)으로 기존 `rust/target`을 재사용했다. 새 빌드 사본이나 worktree는 만들지 않았다.
- 16:39:04 KST C: 여유 `258,600,034,304` bytes. 측정 시점 값이며 이후 상태는 별도 측정한다.
- 증분 캐시와 릴리스 심볼 정리 명령은 자동 승인 검토에서 거부되었다. 대표님 승인 뒤 릴리스 심볼만 대상으로 한 명령도 `blocked by policy`로 거부되었고 상세 이유는 제공되지 않았다. 삭제 실행 0, 확보 용량 0 bytes. 우회하지 않고 재사용 캐시를 보존했다.
- 시험 종료 후 이번 소유 임시 경로 `pipeline/scratch/major_structure_20261005/`만 제거하는 명령도 자동 승인 검토에서 `blocked by policy`로 거부되었다. 재시도·우회하지 않았다. 최종 읽기 확인: 기존 패키지 비교용 `existing_packages.json` 1개, 50,384 bytes가 남는다. 이번 명시 정리로 확보한 용량은 0 bytes다. 테스트 TempDir은 종료 시 자체 정리되어 이 폴더에 남지 않았다.
- 운영 기동·중지·재기동, kill 해제, 실주문, 의존성 설치, commit/push는 수행하지 않았다.
