# I44 / I34-b — resident genesis와 원래 seed 조립

- 일시: 2026-10-06 KST
- 상태: 구현·격리 검증 완료 범위는 아래와 같다. I44/I34-b 및 전체 목표는 진행 중.
- 목적: 기존 CORE5 owned Kernel이 재시작할 때 원래 실행 신원·seed·정책으로 복구되도록 연결한다. 실제 가동이나 경제성 검증을 대체하지 않는다.
- 이전 증거: [full artifact](session_20261006_checkpoint_artifact.md), [lineage 압축·Tape receipt](session_20261006_checkpoint_compaction.md).

## 변경된 동작

기존 replay는 끝이 정해진 전체 Tape hash로 RunKey를 만든다. 미래 공개 입력이 계속 추가되는 resident 실행에 가짜 Tape hash를 넣지 않고, 명시적인 crypto.v3.ResidentRunIdentity.v1 domain에서 원래 seed cut·venue·CORE5 source identity·최종 SemanticFingerprint를 결합한다. source identity는 실제 native BarBook의 aggregator/retained bars/unread와 context를 bounded chunk로 해시한다. 전체 kernel/recorder/input/stream 정책, 실제 읽은 MMR·registry·global auxiliary owner도 fingerprint에 결합한다. release bundle이나 프로세스 PID는 신원에 넣지 않는다.

PreparedResident는 원래 input owner를 한 번만 Kernel로 넘긴다. from_us == to_us == original M1 seed_at, CORE5 rank order, fixture command/injection/fault 없음이 필요한 입력 조건이다. 가짜 미래 horizon이나 새로운 wall clock을 원래 seed로 취급하지 않는다.

ResidentSeed::load는 모든 심볼의 원래 seed 구간을 기존 holdout guard로 먼저 검사한다. LakeMonths의 decision_at을 seed_at으로 고정하고 실제 available_at에 따른 visible row를 읽는다. seed 이후 새 봉이나 늦게 들어온 원래 봉 때문에 whole-lake seal이 달라져도 같은 원래 native input이면 같은 신원이다. 원래 입력 내용이 다르면 pinned descriptor 대조에서 거부한다.

공통 설정 로더 assemble_kernel_config는 기존 recipes/MMR/specs/context/registry 조립을 재사용한다. identity callback에 실제 로딩한 네 auxiliary owner 참조를 전달하고, 완성된 fingerprint로 registry를 조립한다. registry_input은 실제 로딩한 RegistrySetup과 callback 전후 대조한다. 기존 replay RunKey::derive의 입력식과 해시 구성은 유지했다. kernel 판단 수식·engine v47·기존 package 자산은 이번 작업에서 변경하지 않았다.

ResidentGenesis 파일 API는 caller의 byte budget 안에서 읽고, schema/CORE5/grid/content-derived key를 검증한다. 게시 시 create_new를 사용하며 같은 파일은 검증 후 동일 handle을 다시 sync한다. 이는 이전 write_all 뒤 sync 실패 가능성에도 다시 내구성 확인을 하려는 것이다. 다른/변조/잘린 파일은 덮어쓰지 않는다. Unix에서는 parent directory도 sync한다. Windows에서는 파일 sync이며 directory fsync나 전원 장애 인수를 주장하지 않는다. directory 생성·소유 경로·보존 관리와 실제 최초 descriptor 게시 caller는 운영 조립에 남아 있다.

create_fresh_kernel은 같은 genesis의 실제 검증된 빈 SQLite 원장만 받는다. 다른 genesis나 기록이 있는 원장은 fresh로 생성하지 않는다. native 초기 authority KILL_ENTRIES를 유지하고 writer 없이 반환한다. recover_kernel은 같은 원래 seed/config와 기존 full-state coordinator를 연결하여 physical checkpoint·전체 원본 Tape prefix·durable suffix를 대조한다. 복구된 Kernel도 writer 없이 반환한다. 이것은 입력 세션까지 복구한 상주 재개 API가 아니다.

## 실제 검증

모든 fixture는 TempDir의 격리 lake/Tape/SQLite를 사용했다. 운영 lake/원장을 시험 자료로 읽거나 복사하지 않았다. 설정과 불변 전략 자산만 기존 저장소에서 읽었다. 시험의 작은 history/resource 값은 boot plumbing 검증용이며 운영 예산이나 전략 준비 완료를 뜻하지 않는다.

- resident_bootstrap: 4 통과, 6.24초.
  - 같은 실제 원래 owner/config의 안정적인 신원; seed·미래 context coverage·정책·활성 macro coverage 변경의 pinned 거부; post-seed native bar 거부.
  - bounded descriptor read/publish, 같은 파일 재게시, 변경 파일 보존·거부.
  - SQL genesis 불일치 거부 후 같은 seed의 정상 fresh 생성, KILL_ENTRIES 유지, 실제 WriterSink cut, nonempty 원장 fresh 거부.
  - 실제 native bar + typed public capability 변화의 3개 cut을 Tape/SQLite에 기록. 첫 cut의 full artifact를 저장한 뒤 두 cut의 durable suffix를 복원하여 completed_steps=3·마지막 physical cut·DecisionHash·최종 summary 일치. 원래 Kernel을 해제한 후 복원했으며, 다음 동일 native bar도 일치했다. 복구 중과 그 다음 sinkless step 뒤 원장이 변하지 않은 것도 확인했다.
- resident_seed_loading: 1 통과, 2.25초.
  - CORE5 각 60분의 실제 staging/ingest fixture. BTC 중간 minute 하나는 원래 누락.
  - seed 이후 봉을 추가하고 원래 누락 minute을 revision-zero / available_at > seed로 늦게 넣어도 원래 snapshot과 pinned 신원 유지.
  - 별도 작은 lake의 seed 전에 보이는 다른 실제 원본은 snapshot이 달라지고 pinned 거부.
  - 격리 FINAL_LOCK 원장은 seed load 거부.
- kernel_reuse: 기존 5 통과, 16.94초. MMR/comment, registry/package/source 변경, sealed reuse 계약.
- arch_deps 18, arch_kernel_purity 15, i47_identity 4 통과. 기존 default-off fingerprint fixture 비교 포함.
- cargo clippy -D warnings: crypto-runtime live lib + resident_bootstrap/resident_seed_loading/kernel_reuse 통과. non-live lib도 통과.
- safety_invariant_check.py: 변경 production 5경로 PASS. 소유 Rust 7파일 rustfmt --check 및 scoped diff --check PASS.

대표 실행 명령은 공통으로 --manifest-path rust/Cargo.toml --locked --offline -j1, runtime 시험은 --test-threads=1이었다.

초기 실패도 원인에 맞게 수정했다. 처음 새 fixture에는 기본 정책이 요구하는 macro/calendar/daily/surprise 자료가 빠져 있어 격리 자료를 추가했다. 빈 history의 단순 봉만으로는 durable suffix가 생기지 않아 실제 typed capability 변화로 원장 전이를 만들었다. revision > 0는 기존 store의 RevisionZero 계약이 거부했으므로 해당 규칙을 바꾸지 않고 실제 허용된 늦은 revision-zero 원본으로 PIT를 검증했다. production 폴백·권한 해제·합격선 완화로 시험을 통과시키지 않았다.

## 변경 파일

Production:

- rust/crypto-runtime/src/replay/kernel_run.rs
- rust/crypto-runtime/src/live/recorder/mod.rs
- rust/crypto-runtime/src/live/recorder/resident.rs
- rust/crypto-runtime/src/live/recorder/resident/seed.rs
- rust/crypto-runtime/src/live/recorder/resident/identity.rs

Tests:

- rust/crypto-runtime/tests/resident_bootstrap.rs
- rust/crypto-runtime/tests/resident_seed_loading.rs

PLAN.md, ARCHITECTURE.md의 RunKey 표/현재 I44 경계, plan/scenario_first_v3.md를 갱신했다. 이전 rich full-file 439,141,232 → 396,603,648 bytes(-9.6865%) 증거와 캐시 보존 지침은 유지했다. 이번의 작은 fixture로 rich fixture나 운영 성능을 다시 인수했다고 주장하지 않는다.

## 다음 실제 연결과 제한

현재 record --run은 capture-only다. descriptor API는 원래 운영 seed/registry/context artifact의 영속 보존이나 원본 archive reader 확보를 뜻하지 않는다. 실제 운영 bootstrap caller가 pinned descriptor를 읽고 같은 원본을 확보해야 한다.

현재 DecisionSession::new는 next boundary/pending 입력/retained bar identity/open mark builder를 초기화한다. execute_decision_recorder도 내부에서 새 RecorderCore를 만들므로 ingest sequence·census·books·rollup을 초기화한다. 이를 복원된 Kernel에 단순 연결하면 입력 상태를 잃는다. 또한 full_state는 durable ledger 이후의 WAL cut을 검증하되 적용하지 않는다. 필요한 연결은 동일 cut의 Kernel+input/session/core 상태 복원 → 남은 원래 WAL cut 대사 → 단일 writer lease/authority 연결이다. ingest_seq와 physical Tape seq는 서로 다르며, Tape 행 수로 수신 순번을 복원할 수 없다. 중단 중 봉·미저장 depth/census 상태의 처리, live context/R9, archive prefix, 실제 Desk·자원/장애 인수도 열려 있다.

## 자원과 정리

시험 TempDir는 종료 시 자동 정리됐다. 2026-10-06 01:26:48 KST scratch 확인에는 이전부터 남아 있던 네 정리 거절 폴더와 existing_packages.json만 있었다. 이번 작업의 임시 자료 총 byte와 공유 디스크 순 확보량은 별도 측정하지 않았다. 수동 삭제는 0 bytes다. 기존 정리 거절 대상을 다시 삭제하지 않았다.

같은 시각 C: 여유는 261,199,069,184 bytes였다. 기존 단일 rust/target을 사용했고 재사용할 빌드 캐시는 보존했다. dependency 설치/변경, runtime·collector·replay runner 기동, kill 해제, 주문/자금/비밀 설정, commit/push는 하지 않았다.

