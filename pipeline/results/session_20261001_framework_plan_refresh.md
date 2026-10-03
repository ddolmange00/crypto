# 전체 패키지 환경 우선 실행 계획 — 2026-10-01

## 목표·범위

대표님 요청: ② 트레이딩 데스크·자동매매 환경을 먼저 완성하고, ① 같은 커널 연구 환경을 완성한 뒤 여러 ③ 국면·시나리오·진입·진입 후 관리 패키지를 생성하는 방향으로 현재 부족점과 상세 실행 계획을 수립한다. 이번 작업은 현재 소스의 정적 확인과 기존 계획의 정합 보완이다. 구현·새 매매 시험·운영 기동·경제성 판정을 수행하지 않았다.

## 근거·현재 판정

- 기존 PLAN/STRATEGY/ARCHITECTURE/승인 상세 계획과 10-01 감사·I39/I40/I41 세션 기록을 읽었다. 기존 실행 결과는 해당 세션의 범위이며 이번 실행 결과로 재기록하지 않는다.
- 현재 `replay/kernel_run.rs::build_kernel_config_for_tape_hash`에는 명시 registry manifest의 `RegistrySetup::load/assemble`과 `KernelConfig.package_registry` 전달이 있다. `replay/kernel_input_identity.rs`에는 registry_input 지문이 있고 그 뒤 RunKey를 산출한다. 이전 I41 문서의 startup 미연결 설명보다 소스가 앞서 있다.
- `strategy_registry/bootstrap.rs`는 bounded 설정/catalog 읽기, 초기 집합 정렬, schema/config 검사, 동일 로딩 본문 identity 대조를 수행한다. `tests/kernel_reuse.rs`에 startup 변경/로딩 중 변경/누락/읽기 상한 fixture가 있으나 이번 작업에서 실행하지 않았다.
- `config/v3/strategy_registry.v1.toml`은 FRAMEWORK_QUALIFICATION, 초기 활성 집합은 비어 있다. resource ceiling은 unverified initial이며 상주 실측값으로 부르지 않는다. startup Ohlcv1m READY는 replay 선언 tier이고 실제 전 기간 coverage 검증으로 사용하지 않는다.
- 실제 entry의 `kernel/campaign/entry/trigger.rs:97`은 allowed_recipes.first를 선택하고 공통 policies로 EntryRules를 구성한다. domain CardPin/CampaignPin에는 전체 PackagePin 필드가 없다. registry 선택 API가 실제 진입·관리 소비로 완성됐다는 판정은 하지 않는다. 빈 초기 활성 집합이 legacy 신규 진입까지 막는다는 판정도 하지 않는다.
- `kernel/campaign/manage/mod.rs`는 ScenarioChangeRequest→ScenarioRevision 연결을 잔여로 명시한다. `recovery.rs`는 checkpoint summary 대조와 genesis Tape 재실행이며 full-state checkpoint+suffix 복구와 구분한다.
- `crypto-surface/src/lib.rs`는 의도적인 빈 skeleton이고 ui/desk/package.json은 mockup preview 도구를 설명한다. 확인한 v3 surface/desk 범위에서 실제 운영 API/WS/Svelte 연결 인수는 남았다. 기존 Python desk의 존재와 구분한다.

## 계획 반영

- `PLAN.md`: I41의 startup 소스 현황과 실제 소비·교체 잔여를 구분해 보정. 완료율/완료 판정 변경 없음.
- `plan/scenario_first_v3.md`: 기존 ID로 7개 실행 묶음의 현재 부족점·구현 범위·인수 증거 및 바로 다음 5개 구현 단위를 추가. I41 진행 설명의 startup 상태 보정. 새 backlog 파일은 만들지 않았다.
- `aibrain/state/STATUS.md`: 현재 startup 소스 확인과 새 시험 미실행을 명시하고 다음 작업을 실제 pin 소비·대기 주문 정합으로 보정. 기존 운영 상태 실측 시각·내용은 보존한다.
- `docs/cryptoplan*.html`: 기존 생성기로 계획 화면 동기화한다. 이 문서 화면 생성은 실제 트레이딩 desk 구현이 아니다.

실행 순서: I41 선택/핀 → I42 국면/시나리오/진입 → I43 관리/revision → I44 복구 → I34-b 상주 → I35/I45/I46/I37 데스크·교체·장애·최종 인수 → R10/R11/I33/R12 연구·패키지 제작. 단위별 구체 check와 합격선은 기존 정본을 유지한다. 참조 A/B는 앞에서 사용하되 기술 인수와 경제성 승격을 분리한다. runtime 기동·의존 변경·운영 데이터 삭제·FINAL 개봉 권한은 계획 승인에서 새로 추론하지 않는다.

## 검증·정리

- 기존 생성기로 계획 화면 5장을 갱신했다. 첫 생성에서 추가 heading이 §2 ID 파서 형식과 맞지 않아 parse_failures=1이었다. 실행 순서 절을 §1-14로 옮긴 뒤 재생성하여 parse_failures/evidence_missing/state_mismatch 모두 0을 확인했다.
- 최종 `python/.venv/Scripts/python.exe -B scripts/viz/build_cryptoplan.py --check`: exit 0, parse_failures=0 evidence_missing=0 state_mismatch=0.
- `git diff --check`: whitespace 오류 없음. 기존 파일들의 LF→CRLF 안내는 남는다. 이후 수정은 이 세션 결과의 실제 검증 기록 문장뿐이다.
- 기존 bigpicture 화면 147,790자(상한 120,000자 초과 27,790자) 경고는 남아 있다. 이번 변경으로 생긴 증가가 아니며 별도 OWN-B 범위다. 브라우저 시각 검수는 하지 않았다.

이번 작업 소유 scratch/worktree/다운로드/추가 빌드 폴더는 없고 삭제·확보 용량은 0B다. 지침·매매 코드·의존성·비밀·운영 store·기존 결과 원본은 수정하지 않았다. commit/push와 봇/collector/replay 실행은 없다. 전체 코드 전수 검수·새 Rust/Python 매매 회귀를 수행한 것으로 보고하지 않는다.
