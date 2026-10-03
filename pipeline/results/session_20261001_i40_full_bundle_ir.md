# I40 — 전체 전략패키지 계약·컴파일 IR·봉인 본문 로딩

## 목표와 상태

대표님 D-39·D-40의 ② 실행 환경/데스크 → ① 연구 → 여러 ③ 전체 패키지 순서를 유지한다. I40 = ⬜ → 🟡. 국면·시나리오·진입·진입 후 관리·검증 계보를 한 패키지로 보존하는 계약과 오프라인 컴파일/로더를 구현했다. 현재 커널 판단 경로의 `load_recipe_catalog`는 그대로이며 새 bundle을 활성화/평가하지 않는다. I41~I43 실제 소비와 I45 교체 E2E는 계속 열린 상태다. 전체 90/100 인수·경제성·플랫폼 완성을 선언하지 않는다. 기존 70%는 역사 체크포인트 7/10이다.

## 구현

- `crypto.v3.strategy_bundle.v1` TOML 선언과 `crypto.v3.strategy_bundle_ir.v1` 정준 JSON, `crypto.v3.strategy_bundle_manifest.v1`을 추가했다. 모든 섹션/공통 소유자를 명시하며 누락·unknown field·float·비호환 engine/primitive·범위·금지 권한을 거부한다.
- engine v9와 MAP/LSM/TREND/SCENARIO/ENTRY/MANAGEMENT의 v3_initial owner 버전, RECIPE_ADAPTER v1 호환표를 고정했다. 이번 단계는 기존 커널 판단을 변경하지 않아 engine 버전을 추가로 올리지 않았다.
- 기존 9 recipe는 삭제/수정하지 않는다. 검증된 본문 전체를 IR에 임베드하고 모든 stage feed와 관리 5축(hard/emergency/soft/add blocker/continuation)을 조건 인덱스로 해석한다. reset/cancel/reentry·수치·구축/익절/runner/SL 등 기존 본문 의미를 그대로 보존한다.
- All/Any/Not·닫힌 Fact·recipe condition ref를 postfix 프로그램으로 컴파일한다. 카드 전 condition ref·타 recipe 소유 조건·미선언 capability·빈 All/Any는 실패한다. raw Evidence Fact는 I14 기록 전용 경계로 컴파일을 거부한다. 검증된 기존 recipe 관리 증거 축을 새 raw evidence authority로 확대하지 않는다.
- 공통 room/TTL 및 recipe 범위를 강화 방향만 허용한다. kill/risk/dispatch·stage cancellation/expiry/reentry·mandatory protection은 닫힌 공통 소유자 enum이다. 관리 build/pyramid/promote/replan은 추가 필터이며 공통 강제 종료/보호/위험 감소를 억제할 권한을 주지 않는다. 실제 적용은 I42/I43에서 검증한다.
- content hash는 정준 선언과 내용 고정 recipe ref, IR hash는 전체 IR·embedded bodies·공통 scenario/campaign policy hash·engine을 묶는다. source hash는 파일 무결성이다. 동일 선언의 반복·주석·DecimalText 표현은 content/IR hash를 바꾸지 않고 공통 정책 의미 변경은 IR hash를 바꾼다.
- immutable catalog는 중복 ID/version을 거부한다. frozen loader는 임베드된 선언/recipe를 다시 컴파일해 IR의 인덱스·본문·바이트를 대조한다. 원본 TOML/recipe가 없어도 봉인 본문을 읽는다. 변조 IR를 source로 폴백하지 않는다.
- 오프라인 `bundle compile/verify` 명령을 추가했다. 모든 source/기존 출력의 사전 대조 후 `create_new`·sync로 기록하며 다른 동일 버전의 산출물을 덮어쓰지 않는다. 동시 생성 충돌도 동일 바이트만 허용한다. 중간 IO 실패의 원자적 다중파일 교체를 주장하지 않으며 불완전/상이 산출물은 로더가 거부한다.
- 경제성 PASS/promotion의 증거 ref는 형태/필수성 검사다. ref 원장의 경제성 판정을 확인했다는 뜻이 아니다. 실제 승격 admission은 I41/R12의 열린 계약이며 A/B는 DRAFT·UNMEASURED이다.

## 변경 파일

| 범위 | 경로 |
|---|---|
| domain 식별/호환 | `rust/crypto-domain/src/strategy.rs`, `src/lib.rs` |
| 선언/표현/어댑터/검증/IR | `rust/crypto-scenario/src/bundle/{source,expression,recipe_ir,validate,compile,mod}.rs`, `src/lib.rs` |
| 기존 compiler 공유 | `rust/crypto-scenario/src/recipe/compile.rs`(정준 helper crate visibility), `recipe/bounds.rs`(Serialize derive) |
| 파일 compiler/loader·CLI | `rust/crypto-runtime/src/bundle_cli.rs`, `src/bin/crypto-runtime/bundle_cli.rs`, `src/bin/crypto-runtime.rs`, `src/lib.rs`, `src/recipe_cli.rs`(기존 helper crate visibility) |
| 격리 시험 | `rust/crypto-scenario/tests/strategy_bundles.rs`, `rust/crypto-runtime/tests/bundle_cli.rs` |
| source/IR schema mirror | `strategies/schema/strategy_bundle.v1.json`, `strategy_bundle_ir.v1.json` |
| 참조 자산 | `strategies/packages/REFERENCE_{A,B}/0.1.0/{bundle.toml,bundle.spkir.json,bundle_manifest.json}` |
| 기록 | `ARCHITECTURE.md`, `PLAN.md`, `plan/scenario_first_v3.md`, `aibrain/state/STATUS.md`, 기존 cryptoplan 생성 화면 |

지정된 작업원장 `C:/Users/ddolm/orca/control/tasks/crypto.jsonl`에 V3-I40 in_progress 1행을 append했고 기존 행은 보존했다.

기존 미커밋 변경을 보존했다. 지침 수정·commit/push·의존성 변경·봇/collector/replay 기동·kill 상태 변경·거래 원장 변경은 없다.

## 실행한 검증

실행한 Rust 명령은 모두 `--manifest-path rust/Cargo.toml --locked --offline --release`이며 기존 설치 환경과 공유 target을 썼다.

- `cargo test -p crypto-scenario -p crypto-runtime -p crypto-shadow --test strategy_bundles --test recipe_packages --test bundle_cli --test arch_deps --test arch_kernel_purity --test no_private_capability --test kernel_reuse`: 각 7/15/3/18/15/7/3 passed, exit 0. schema/IR·변조/중복/누락/권한/호환·9 recipe body/축·파일 불변성·source 없는 로딩·의존/순수성·private capability 금지·기존 격리 kernel identity 회귀를 검사했다.
- 미선언 capability의 Not 내부 참조 거부를 보완한 최종 `cargo test -p crypto-scenario -p crypto-runtime --test strategy_bundles --test bundle_cli`: 7+3 passed, exit 0. 추가 실행을 다른 테스트의 새 실행 증거로 세지 않는다.
- 최종 `cargo clippy -p crypto-scenario -p crypto-runtime --lib --bins --test strategy_bundles --test bundle_cli -- -D warnings`: exit 0.
- 실제 fresh `rust/target/release/crypto-runtime.exe bundle compile --root strategies`: A/B 모두 written, exit 0. `bundle verify --root strategies`: A/B 모두 match, exit 0. 매매 runtime 시작이 아닌 오프라인 package 파일 명령이다. 기존 9 recipe 파일을 다시 쓰지 않았다.
- `safety_invariant_check.py --paths` 변경 Rust 범위 `--skip-env-keys`: PASS. Python 스캐너를 Rust 전수 안전 검사로 해석하지 않으며 Rust architecture/private-capability 시험과 구분한다.
- cryptoplan 생성/`--check`: exit 0, parse_failures/evidence_missing/state_mismatch 모두 0. 역사 70% 유지. 기존 bigpicture 147,790자(120,000자 상한 초과) OWN-B 경고는 그대로이며 브라우저 시각 검수는 하지 않았다. `git diff --check`: exit 0.
- schema JSON 파싱과 compiler test의 source/IR root 필드·required 정합 검사 통과. 별도 표준 JSON Schema validator는 설치되어 있지 않아 전수 표준 검증을 실행하지 않았다. 타입/정책 admission의 실제 정본은 Rust compiler와 재컴파일 loader다.

운영 lake/holdout을 이용한 replay/golden·debug/release 대조·상주 측정·수익성 연구를 실행하지 않았다. CLI 시험은 소유 TempDir의 A/B 작은 선언 사본뿐이고, 실제 운영 데이터 사본은 없다.

## 실제 참조 산출물

| 묶음 | content hash | IR hash | 조건/진입 stage/본문 | IR 크기 |
|---|---|---|---|---|
| REFERENCE_A/0.1.0 | `9e455b8dcfb440eee88f4a2edb4acf5723e87823cf600be20816aeeae0c2a8ea` | `faa5bae5edff0b3d6b6b768492df85274d134161da64a9bfbf5582d838f9f124` | 12/3/A | 16,171B |
| REFERENCE_B/0.1.0 | `ba74a00d0a3a65014c6a53dfd49148405cb7259880348f6af7ab1275992ea3ca` | `00f2f07761cd34c788babf7e707fea65472ef08824aa89ea40f3ed9f9dac4368` | 14/3/B | 17,376B |

공통 정책 hash = `e1d175c1c8cd915b9fb0cd1a6e606e17eabde2172e32c5f5a44e5008de1d4a58`. 두 선언 모두 core 5심볼·H1/H4, engine v9, DRAFT·UNMEASURED다. A/B가 현재 시나리오 baseline의 경제성/결정 경로와 같다고 주장하지 않는다. full reference parity와 차이/교체 기대값은 I45에서 실제 consumer에 연결해 확인한다.

## 다음과 남은 제한

1. I41: 명시 활성 집합·registry generation·적격/선택·전체 본문 handle과 카드/intent/주문/campaign pin, 비활성화 대기 증가 intent 정합, 기존 캠페인 구 버전 보존. 현재 새 catalog는 compiler loader이며 activation registry가 아니다.
2. I42/I43: 국면/시나리오/진입 프로그램과 전체 관리 본문을 실제 판단에서 읽고, 공통 safety를 유지한 revision/원인 기록으로 연결한다. I40의 완전 본문 보존을 실제 소비 증거로 대체하지 않는다.
3. I44/I34-b·I35/I45·I46/I37: checkpoint/복구·resident/authority/저장·desk 명령·A/B 교체 E2E·장애/soak/최종 인수. I39 기존 golden 재동결/debug-release/상주 예산은 계속 미실행이다.
4. 이후 R10/R11 연구 runner/실험·holdout와 R12/I33 승격/다중 패키지. 범위를 I40으로 축소하지 않는다.
5. 선언/IR은 bool 프로그램과 기존 recipe/common matrix 조합을 지원한다. 임의 코드, 새 raw evidence gate, 공통 보호/action 확장 및 기존 포지션 정책 migration은 이번 구현 계약에 없다.

Rollback은 이번 변경 부분을 선행 dirty 변경과 구분해 복원한다. 이미 작성한 참조 package 버전에 의미를 덮어쓰지 않는다. 운영/거래 evidence는 변경하지 않았다.

## 작업 재료 정리

시험 소유 TempDir는 자동 정리한다. 별도 build/venv/worktree/다운로드/scratch를 만들지 않았다. I40 추가 삭제로 확보한 용량은 0B이며 소유 test fixture의 정리 용량은 별도 합산하지 않았다. 공유 release target 6,455,565,997B(6.46GB), 7,304파일, debug 없음·8GB 미만을 실측했다. C 드라이브 여유 320,721,403,904B는 05:35:57 실측이다. 직전 I39의 6.2GiB debug 정리를 I40 성과로 다시 세지 않는다.
