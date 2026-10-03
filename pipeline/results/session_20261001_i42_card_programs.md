# I42 — 패키지 국면·카드 생성 조건 실제 소비 (2026-10-01)

## 목표·현재 판정

② 전체 패키지 실행 환경을 우선 완성하는 목표의 I42를 이어간다. 패키지 등록/metadata를 실제 조건 통과로 쓰던 소비 경계를 보완하고, 선언된 국면/create와 생성 시 room/TTL 제한을 ScenarioBook에서 소비한다. I42는 부분 진행이며 recipe/entry·invalidate·재가격 제한, I43 관리, 전체 교체/복구/상주/데스크 인수는 남는다. 목표 완료나 경제성 승격이 아니다.

## 반영한 코드

- `crypto-scenario/src/bundle/{program,facts}.rs`: bounded postfix 평가기, 참/거짓/미확인, NOT unknown 유지, operand/stack/condition index/owner 검증, 시간 증거 및 원자별 trace. 초안의 잘못된 `index_of` 참조를 iteration ordinal로 수정했다. raw evidence는 callback이 true를 반환해도 record-only로 거부한다. 명시적인 Direction/Health/Maturity::Unknown도 거짓으로 세탁하지 않는다. 결측 관측도 확인 시각/유효 기간을 보존한다.
- `book/{packages,package_create,input,create}.rs`: actual candidate의 view/event/phase/alignment/variant·symbol capability·TF별 관측을 명시적으로 전달한다. selector는 binding과 모든 attempted program assessment를 반환한다. 생성 허용/거부 기록에 pin·regime/create truth/atoms·limits·시각·symbol/TF·view/track·cause를 담는다. common card gate 뒤 package의 더 엄격한 room floor를 추가 검사하고 TTL을 cap한다. 공통 여지/비용/기하/중복 규칙을 완화하지 않는다. package room 거부는 별도 `PACKAGE_ROOM_FAIL`로 구분한다.
- `strategy_registry/cards.rs`: retained full bundle의 실제 regime/create Program을 평가하고 true인 후보의 declared recipe 순서를 적용한다. 명시 priority/key·catch-up 세대 경계를 유지한다. metadata 적격과 program 결과를 구분한다.
- `replay/driver{,/step,/kernel_api}.rs`: lane별 최근 확정 trend observation 한 개를 보유한다. 다음 TF close가 유효 기간 끝이며, 실패/결손 close는 이전 healthy 값 대신 명시 missing으로 교체한다. 실제 close에서만 갱신하고 H1의 판단이 최신 확정 H4를 읽도록 SymbolStep에 공급한다. 설정에 없는 TF 관측은 만들어내지 않는다.
- `ReplaySink` 및 kernel `LineSink`/기존 diagnostic/perf/file sinks: package decision 기록을 명시적으로 전달한다. 성능 sink의 폐기는 성능 측정에만 명시돼 있고 kernel writer는 보관한다. current/catch-up book 경로의 평가를 `PackageEvaluated` durable 전이로 전달하는 코드를 추가했다. 새로운 매매 action/executor가 아니다.
- domain transition 및 store lane: `PackageEvaluated`를 P2로 배정한다. 기존 원장 큐/우선순위/상한/워터마크 적용을 유지한다. static trace의 canonical payload/serde 왕복 검증과 실제 kernel의 원장 기록 E2E는 구분한다.
- engine `crypto-runtime.kernel.v11`, REFERENCE_A/B `0.3.0` 신규 불변 선언. v9/0.1.0·v10/0.2.0 자산은 보존하고 archive loader/compile whitelist에 알려진 v10을 유지했다. actual entry/manage가 아직 unbound이므로 `PACKAGE_PROGRAMS_UNBOUND` 증가 차단은 유지한다.

## 검증 기록

최초 clippy는 ViewEntry의 `view.grade`를 사용해야 하는 필드 접근 오류에서 exit 1이었다. 다음 clippy에서는 새 시험이 compile_package에 잘못된 인자를 전달해 exit 1이었다. 생산 계약을 바꾸지 않고 올바른 필드와 실제 함수 서명으로 수정했다.

이후 `cargo clippy --manifest-path rust/Cargo.toml --locked --offline --release -j 2 -p crypto-runtime -p crypto-scenario -p crypto-domain -p crypto-store --lib --bins --test package_binding --test bundle_programs --test strategy_registry --test kernel_reuse --test bundle_cli -- -D warnings`: exit 0. 이것은 타입/정적 검사이며 시험 실행 성공이 아니다.

release `cargo test --no-run`의 격리 16개 target 빌드: exit 0, 11m12s. 동일 실행 핸들 7805를 terminal exit까지 관측했고 출력 대기 때문에 재시작하지 않았다.

fresh `crypto-runtime.exe bundle compile --root strategies`: exit 0. A/B 0.3.0 frozen IR/manifest 2개 버전을 생성했고 기존 4개 버전은 unchanged. `bundle verify --root strategies`: exit 0, 6개 버전 match. 새 A/B는 DRAFT·UNMEASURED이며 경제성 승격 아님.

위 16개 target을 `--no-run` 없이 실제 실행: exit 0, 실패 0. target별 통과 = approval 13, contracts_campaign_shadow 6, contracts_map_scenario 9, arch_deps 18, arch_kernel_purity 15, bundle_cli 3, kernel_reuse 5, package_binding 9, strategy_registry 6, book_trigger_adapter 2, bundle_programs 5, entry_intent 13, scenario_book 23, strategy_bundles 7, no_private_capability 7, ledger 14. 이 숫자는 실행 범위의 기록이며 목표 완료의 근거로 전용하지 않는다.

최종 clippy는 위 정적 검사 범위에 crypto-py lib/bin 소비자를 추가하여 `--locked --offline --release -j 2 ... -- -D warnings`: exit 0(15.14s). Python 연구/bridge가 바뀐 계약을 컴파일할 수 있다는 범위이며 Python 연구 환경 인수는 아니다.

새 시험의 검증 범위:

- 순수 evaluator: three-valued 논리, future/expiry/미정 stamp·semantic unknown의 NOT, hostile stack, condition owner/index, instruction ordinal, record-only evidence.
- 실제 registry→ScenarioBook: 동일 유한 book 입력에서 A/B 국면의 기대 차이와 생성 거부 trace. 새 declaration의 create filter·room floor·TTL 차이 및 실제 다음 close의 expiry. 이는 전체 Tape entry→fill→manage E2E가 아니다.
- actual ScenarioDriver: 빈/gapped history의 H4 관측 stamp·H1 시점의 유지·다음 H4 close 교체. positive healthy 생산자부터 진입까지의 인수로 확대하지 않는다.
- 기존 pin/명령/복구·common card/intent·원장·approval·architecture/private-capability 계약을 변경 영향에 맞춰 선택했다. operating-lake `kernel_order`/`kernel_stage` 전체 target은 실행하지 않는다.

## 남은 일

1. pin의 invalidate program과 creation 이후 room 제한 재검사, 실제 recipe condition 전체 속성/선행/reset 및 entry stage program 소비.
2. 실제 capability coverage와 production의 정상 상위-TF 관측을 포함한 동일 Tape/PIT·진입 차이 인수. 현재 FactSnapshot capability adapter는 OHLCV_1M/BOOK_TICKER/FUNDING만 명시하며 다른 capability는 Unsupported unknown이다.
3. pinned management/ScenarioChangeRequest→revision(I43). 그 전까지 신규 BUILD/PYRAMID 차단 유지.
4. 실제 신규 entry부터 시작한 A/B 교체·부분체결·기존 관리·durable 재기동, full-state/suffix 복구·상주/Desk/실패/soak 인수.
5. large expression trace의 P2 저장 상한/content-addressed 증거 계약, 운영 golden/debug-release·성능/저장 예산 측정, 연구 R10~R12 인수. 이번 참조/격리 입력의 범위를 넘어 완료를 선언하지 않는다.

## 자원·권한·정리

빌드 전 2026-10-01 08:37:46 KST 실측: 공유 target 6,700,858,948B, C: 여유 317,947,969,536B. 이때 crypto command line을 가진 cargo/rustc는 조회에서 미발견이었다. 공유 release target 하나와 기존 lock/cache를 사용했다. 새 dependency·설치·scratch/worktree/target 사본·다운로드·운영 store 복사·비밀 변경·bot/collector/live-store replay 기동·kill 해제/전량 청산·commit/push 없음. 시험 TempDir는 소유 fixture 수명에 따라 정리하고 직접 삭제/확보 용량은 미측정/0B를 구분한다.

최종 자원 실측 2026-10-01 09:05:10 KST: shared target 6,727,721,411B(6.73GB·8GB 미만), 8,109파일, debug 없음, C: 여유 317,474,340,864B. crypto command line의 cargo/rustc는 조회에서 미발견. 소유 fixture TempDir 자동 정리 외 직접 삭제 0B, 확보 용량 미측정. 보존할 shared release build와 frozen package artifacts만 남겼으며 임시 target/worktree/download 사본을 만들지 않았다.

최종 문서 반영: PLAN I42 🟡 및 후속 범위, plan §1-14/§2 I42, ARCH §2-1·역사적 I41 경계·engine 의미 버전·§6 원장 전이, STATUS를 현재 결과에 맞춰 갱신했다. 기존 generator로 5장 HTML 재생성 exit 0, --check exit 0(parse_failures=0, evidence_missing=0, state_mismatch=0). cryptoplan-bigpicture.html 147,790자/120,000자 초과의 기존 OWN-B 경고는 유지했고 브라우저 시각 검수는 미실행이다.

선택 범위 git diff --check exit 0(Windows LF/CRLF 변환 안내만), 신규 source/fixture/artifact/session whitespace 위반 0. safety_invariant_check.py --paths <변경 경로> --skip-env-keys exit 0 PASS. 이 정적 스캐너 결과를 Rust 실행·가동 증거로 대체하지 않으며 Rust 안전 경계는 실제 arch_deps/arch_kernel_purity/no_private_capability 격리 실행 결과로 구분한다.
