# I41 — 전체 본문 레지스트리·활성 명령·핀 조회·Tape 복구 경계

## 목표와 판정

② package-driven paper-shadow 실행 환경/Desk → ① 같은 커널 연구 → 여러 ③ 전체 전략 패키지라는 목표를 유지한다. 이번은 I41의 registry/명령/핀 API와 실제 커널 감사/복구 경계 구현이다. I41 ⬜ → 🟡이며 전체 I41 완료가 아니다. 기존 first-recipe entry/campaign 경로를 이번 신규 API로 전환한 상태는 아니다.

C90-28의 priority/적격·명령 멱등/부분 적용 방지에는 격리 증거를 확보했다. 실제 제안 충돌 arbitration과 startup 신원은 남았다. C90-29는 A/B body/pin lookup과 **무체결** 실제 커널 command recovery 증거다. 기존 캠페인·부분체결·대기 intent/order를 만들어 교체·복구했다는 증거로 쓰지 않는다. 전체 90/100 인수·역사 70%·경제성 상태를 올리지 않는다.

## 구현과 실제 경로

- domain에 `ActivePackage`, `RegistrySnapshot`, `PackageActivation`, `PackagePin`, `ActivationReceipt/Verdict`를 추가했다. 활성 binding은 불변 key·content/IR hash·명시 priority·심볼/TF 제한이고 pin은 IR schema·engine·7 primitive·common policy·policy/config·registry generation까지 보존한다.
- runtime `PackageRegistry`는 검증된 전체 `BundleCatalog`와 bounded journal을 Arc로 공유한다. step의 `DecisionState.clone`에서 전체 frozen body/receipt map을 매 tick 복사하지 않는다. journal 쓰기는 변경 시 Arc::make_mut로 분리한다. 성능 개선 수치를 측정/주장하지 않는다.
- `RegistryLimits`로 버전 수·frozen bytes·활성 수·receipt 수·request bytes를 assembly에서 필수 지정한다. fixture 예산은 시험용이며 상주 예산을 확정한 값이 아니다. 자동 삭제/nonce forgetting/새 파일별 저장 경로를 만들지 않았다.
- 활성 집합 전체를 검증한 뒤에만 generation을 올린다. expected generation/kill epoch·genesis/time·key/hash·engine/primitive/common policy·심볼/TF·lifecycle·필수 capability READY를 검사하고 실패는 집합을 부분 적용하지 않는다. canonical i64를 넘는 generation도 prospective hash 단계에서 실패해 기존 상태를 보존한다. 관측에 없는 capability는 MISSING이고 step에서 받은 열화 관측이 초기 READY보다 우선한다.
- 같은 command ID/nonce/request hash가 journal에 있으면 원래 receipt를 반환해 새 전이/세대를 만들지 않는다. ID/nonce를 다른 내용으로 재사용하면 거부한다. budget 소진 시 새 변경을 거부하고 기존 command retry는 계속 원래 결과를 돌려준다. 상한 밖 새 거부를 무기한 기억하지는 않으며 별도 durable lookup/paging은 I34-b에 남는다.
- 후보 pin은 priority 내림차순·key 순이며 bundle과 해당 recipe의 variant/kind를 함께 확인한다. input 디렉터리 순서를 선택으로 쓰지 않는다. 활성화된 각 세대의 binding을 bounded journal에 남겨 가짜/미래 세대 pin을 거부한다. A 비활성화 뒤 A pin의 body는 조회되지만 `can_increase`는 false다. 조회 오류를 실제 management PROTECT_ONLY로 배선한 것은 아니다.
- `Research/FrameworkQualification` 적격은 기술 검증이며 경제성 승격이 아니다. `PromotedPaper`는 verified evidence admission을 R12에서 공급하기 전 거부한다. 현재 reference A/B의 DRAFT·UNMEASURED를 승격된 전략으로 표시하지 않는다.

실제 배선: typed `EventPayload::PackageActivation` → R11 process 범위·PIT body 검증 → authority/capability 적용 후 커널 step registry reducer → P0 `DurableTransitionKind::PackageActivation` receipt → ledger chain → checkpoint summary의 registry journal → 기존 `recover_kernel` Tape 재실행/원장 검증. 명령은 kill-clear/full-exit가 아니며 authority latch를 바꾸지 않는다. 운영 inbox/Desk가 이 새 이벤트를 쓰는 경로는 아직 추가하지 않았다.

표준 `replay::kernel_run::build_kernel_config`와 기존 synthetic_config는 빈 registry를 명시한다. 직접 구성한 fixture KernelConfig에만 검증된 registry를 넣었다. 과거 default output은 registry가 pristine일 때 optional summary 필드를 직렬화하지 않아 유지한다. 새 명령/실행 목적/초기 catalog·active 집합을 정식 RunKey에 묶는 startup assembly는 다음 I41 배선이다. 새 초기 상태가 자동으로 fingerprint에 들어갔다고 주장하지 않는다. 기존 커널 판단 의미를 바꾼 full consumer 전환의 engine bump/immutable package 새 버전은 그때 함께 수행해야 한다.

## 변경 파일

| 범위 | 파일 |
|---|---|
| domain 계약/schema | `rust/crypto-domain/src/strategy_activation.rs`, `src/lib.rs`, `src/transition.rs`, `schemas/control/package_activation.v1.json` |
| catalog 불변 조회 | `rust/crypto-scenario/src/bundle/mod.rs`(immutable iter) |
| registry 검증/명령/선택 | `rust/crypto-runtime/src/strategy_registry/{mod,admission,commands,selection}.rs`, `src/lib.rs` |
| 실제 kernel 연결 | `rust/crypto-runtime/src/kernel/{mod,state,event,authority}.rs` |
| 빈 초기 상태 명시 | `rust/crypto-runtime/src/replay/kernel_run.rs`, `tests/kernel_fixture/mod.rs` |
| durable receipt lane | `rust/crypto-store/src/ledger/lane.rs`(PackageActivation P0) |
| 격리 시험 | `rust/crypto-runtime/tests/strategy_registry.rs` |
| 기록 | `ARCHITECTURE.md`, `PLAN.md`, `plan/scenario_first_v3.md`, `aibrain/state/STATUS.md`, 기존 cryptoplan 화면 |

지정된 작업원장 `C:/Users/ddolm/orca/control/tasks/crypto.jsonl`에 V3-I41 in_progress 한 행을 append하며 기존 행을 보존한다.

기존 미커밋 변경을 보존했고 AGENTS/지침·의존성·API key/.env·운영 store는 변경하지 않았다. commit/push·봇/collector/replay live-store 기동·kill-clear/full-exit 실행은 없다. fixture의 typed activation은 운영 요청이 아니다.

## 실행한 검증

명령 공통 = `--manifest-path rust/Cargo.toml --locked --offline --release`. 운영 lake/holdout/계좌 데이터는 읽지 않았다. 작은 기존 MMR 설정·참조 package 파일과 소유 TempDir만 사용했다.

- 최종 `cargo test -p crypto-runtime -p crypto-scenario -p crypto-shadow --test strategy_registry --test bundle_cli --test strategy_bundles --test arch_deps --test arch_kernel_purity --test no_private_capability --test kernel_reuse`: 각각 6/3/7/18/15/7/3 passed, exit 0. 초기 registry run과 Arc/history 보완 뒤 최종 실행을 구분하며 중복 실행을 다른 검증으로 세지 않는다.
- registry 6건: A→B→empty와 원래 complete body 조회/위조 세대 거부; 원래 command 멱등·ID/nonce 충돌·epoch/부분 적용·receipt/request budget; scope/TF/hash/version·MISSING/STALE·promoted evidence 거부·common policy·canonical generation overflow; 반대 catalog 삽입/active 요청 순서의 priority 일치; **actual kernel** R11 commands→P0 ledger/checkpoint→recover_kernel의 journal/chain/summary·kill latch 동일; 미래/process scope 위반의 무변경.
- actual recovery fixture는 빈 symbol lanes와 무포지션으로 A command·동일 retry·B command 3 barrier를 실행하고 새 TempDir ledger/checkpoint를 기록했다. checkpoint 복구는 2 chained receipt 전량을 확인했다. 포지션/부분체결/주문 정합·resident/replay parity·증분 full-state restore는 시험하지 않았다.
- 최종 `cargo clippy -p crypto-runtime --lib --bins --test strategy_registry --test kernel_order -- -D warnings`: exit 0. kernel_order는 이 명령에서 컴파일 검사다.
- `safety_invariant_check.py --paths` 변경 범위 `--skip-env-keys`: PASS. Rust 안전 전수 증거로 대체하지 않으며 fresh arch/private-capability 시험과 구분한다.
- `cargo test -p crypto-runtime --test kernel_order s0_`: 4 passed, 6 filtered out. synthetic fixture의 미래 bar/mark 거부·catch-up의 미래 fill 배제·closed campaign 주문/stop 정합을 확인했다. 다른 6건/운영 lake 시험은 실행하지 않았다.
- activation JSON Schema는 typed 계약 mirror를 추가·JSON parse 확인했다. 표준 validator 전수 검증과 실제 operator inbox writer는 이번 범위에서 실행/구현하지 않았다.

- cryptoplan 생성 및 `--check`: exit 0, parse_failures/evidence_missing/state_mismatch 0, 역사 70% 유지. 기존 bigpicture 147,790자(120,000자 상한 초과) OWN-B 경고는 유지, 브라우저 검수 미실행. `git diff --check`: exit 0.

## 남은 필수 작업

1. I41 startup: 명시 초기 활성 manifest·catalog/active/context identity를 source capture/fingerprint/RunKey에 연결하고, symbol/TF/capability를 실제 어댑터의 현재 사실로 구성한다. 초기 집합 변경도 동일 신원 계약을 지킨다.
2. I41/I42: 카드 생성의 full package pin→EntryIntent→campaign/order에 전달, first-recipe 선택 제거 및 실제 conflict arbitration·멱등/공유 자본 승인. 지금 selector API/pin lookup을 실제 판단 소비 완료로 읽지 않는다.
3. I41/I43: deactivate/교체의 대기 증가 intent·작업 주문·부분체결/late-fill 정합, 기존 A 캠페인 관리/보호는 A 본문 유지. 조회 오류를 실제 PROTECT_ONLY로 연결한다. config 변경은 원래 정책/config 보존, engine/schema 변경은 보호전용 복구 계약을 이행해야 한다.
4. I44: 현재 checkpoint는 summary+Tape 재실행이다. 전체 상태 checkpoint/증분 재생·호환/손상·history artifact 공급은 여전히 남음.
5. I34-b/I35/I46: bounded durable command-index paging·operator inbox/Desk ACL/감사·resident 프로세스/저장/명령 장애 배선. malformed/oversized package 이벤트가 전체 step을 중단할 수 있으므로 독립 ingress 거부 및 supervisor 보호 계약도 이 통합에서 검증해야 한다.
6. I42/I43 전체 조건/관리 소비·I45 체결이 있는 A/B 교체 E2E·I37 최종 soak/인수 뒤 R10/R11 연구와 R12 실제 승격/다중 패키지까지 이어간다. 경제성 원장을 단순 PASS/ref 문자열로 신뢰하지 않는다.

Rollback은 이번 변경 부분만 선행 dirty 변경과 구분해 복원한다. append-only 운영 원장/거래 증거 수정은 없다. I40 frozen A/B v0.1.0 산출물을 덮어쓰지 않았다.

## 작업 재료 정리

시험 소유 `crypto_i41_registry_` TempDir는 drop 시 정리한다. 별도 target/venv/worktree/다운로드/scratch를 만들지 않았다. 추가 삭제로 확보한 용량은 0B이고 test fixture 정리 용량은 별도 합산하지 않았다. 공유 release target을 사용한다. 2026-10-01 06:15:47 KST 최종 공유 target 실측 6,508,192,931B(6.51GB), 7,365파일, debug 없음·Z11 8GB 미만. 같은 호출에서 C 드라이브 여유 319,409,131,520B를 확인했다.
