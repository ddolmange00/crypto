# 2026-10-05 — 공개 수신 판단 세션·단일 Tape 소유·늦은 마크 보존

## 목표와 결과 범위

기존 recorder 수신 루프가 실제로 받은 CORE5 확정봉·마크를 동일 Kernel/shadow 경로에 전달하도록 연결했다. `execute_decision_recorder`는 기존 WS/REST/수신 큐·sequencer를 재사용하고, caller가 준비한 `DecisionSession`을 매 수신/시계 tick에 호출한다. 같은 `StoreRollupSink`가 capture 행과 exact decision cut을 하나의 TapeWriter에 기록한다.

이는 호출 가능한 실제 수신 루프 조립 및 격리 저장/재생 검증이다. `record --run` CLI는 아직 capture-only이며 resident 신원·seed·전체 상태 복구를 만들어 주지 않는다. 봇/collector/네트워크 수신 루프를 기동하지 않았다. 이 결과를 상주 가동·지연/RSS 실측·수익성 증거로 표시하지 않는다.

## 변경

- `live/recorder/{core,run,mod}.rs`: 단일 dequeue 뒤 `FrameObserver`, 공통 loop의 `RecorderConsumer` 호출. 실패 시 worker shutdown을 거치는 반환 경로. capture-only 기존 호출은 빈 consumer를 사용한다.
- `live/recorder/{inputs.rs,inputs/marks.rs,session.rs}`: 원래 receipt/sequence를 보존하는 M1 barrier·대기 입력. CORE5 모두 도착 또는 기존 timeout, 미도착 mask, 미래 receipt 보류, late 봉 표기, 동일 봉/표본 no-op, 확인된 교정·상한 오류 latch. 대기 수/bytes·minute identity 보존·mark official/grace는 caller 명시 값이며 실측 기본 예산을 새로 주장하지 않는다.
- S1/S2 mark는 기존 builder의 첫 부분 분 폐기·OHLC 수식을 쓴다. 다음 표본이 없어도 close+grace 뒤 받은 극값만 확정한다. 완료 분의 같은 마지막 표본 재전송은 no-op, 새 표본/교정은 거부한다. 서로 다른 수신 작업이 receipt 역순으로 dequeue돼도 합쳐진 S1/S2/S3 fact는 모든 의존 receipt의 최댓값 이후에만 가용하다. 공식 S3 receipt는 별도 보존한다.
- Mark capability는 실제 consumed S3/S1/S2 source census를 읽고, native bar의 S4만 있을 때 bar census를 쓴다. Kline 부재가 정상 수신 S3까지 MISSING으로 만들지 않는다. R9 개별 체결 readiness를 rollup 성공으로 대신하지 않는다.
- `live/recorder/{decision_sink,decision,sink,start}.rs`: `DecisionCutSink`를 TapeWriter·StoreRollupSink·watermark gate에 구현했다. 전체 cut을 한 번 append하고 성공한 뒤 Kernel을 호출한다. count/cursor/retention 산술은 효과 적용 전에 확인한다. Tape/Kernel 실패 시 입력을 commit하지 않고 같은 session의 후속 결정을 거부한다.
- `decision_tape.rs` 및 `decision_tape/{bounds,chunks,recorder}.rs`: 작은 cut의 v1 bytes는 그대로 유지한다. 큰 cut은 순서·offset·내용 digest가 묶인 chunk와 최종 barrier/count/whole-content seal로 표현한다. record 수/크기·전체 cut 크기를 preflight하고 자르거나 부분 적용하지 않는다. 한 cut은 한 Tape append이며 기존 writer 경계가 소유한다. 기본 codec 최대치는 writer의 64KiB × 4096행 상한에서 유래하며 상주 메모리 실측 예산이 아니다.
- 혼합 Tape의 `decode_recorder_steps`는 caller가 넘긴 전체 기대 순번 범위를 먼저 확인한다. 알려진 capture 행만 완성된 cut 사이에서 건너뛴다. 알 수 없는 행/버전, 빠진 첫·끝·중간 행, 순서 교체, chunk 사이 끼어든 capture, 누락 seal은 오류다. capture 원본 payload의 의미 검사는 normalizer가 소유하며, 재생이 소비하는 것은 검증된 exact cut이다.
- `kernel/symbol.rs`: 늦게 도착한 R3가 같은 분의 기존 S4를 지우지 않도록 보존한다. 기존 동작은 늦은 S2만 들어오면 보호/펀딩이 더 오래된 종가로 후퇴할 수 있었다. 의미 변경이므로 `replay/kernel_run.rs` engine을 v47로 올렸다.
- `bundle_cli.rs`의 v46 archive 읽기를 보존하고 v47 참조 A/B 0.39.0·MAJOR_REJECTION/MAJOR_ACCEPTANCE 1.0.1을 새로 생성했다. 기존 패키지 수정이나 활성화가 아니다. 자체 버전과 engine/primitives pin 외 전략 규칙·recipe 변경은 없다. 현재 engine을 고르는 fixture와 `i47` OFF fingerprint의 version 문자열도 갱신했다.

`tests/decision_tape.rs`, `tests/live_decision_session.rs`가 codec 및 원래 public-shaped decoder→core→session→Tape/SQLite 경로를 검증한다. 후자는 기본 KernelPolicies·빈 owned seed·genesis kill 유지 조건이며 거래 성립 증거로 쓰지 않는다. 정상 이력 거래 회귀는 별도 기존 target에서 수행한다.

## 실행 검증

기존 `rust/target` 한 곳에 `--locked --offline -j 1`을 적용했다. TEMP/TMP는 기존 소유 `pipeline/scratch/major_structure_20261005`다. 패키지 CLI compile/verify는 연결이나 런타임 활성화가 없는 오프라인 명령이다.

| 명령/target | 결과·확인 범위 |
|---|---|
| `cargo check --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-runtime --features live --lib` | 최초 세션 연결 compile exit 0; 이후 최종 코드는 아래 test/clippy로 확인 |
| `cargo test --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-runtime --features live --test decision_tape --test live_decision_session --test live_book_kernel` | 14/8/2 passed. v1 bytes·큰 cut roundtrip·seal/PIT/누락/순서/상한 거부, 전체 혼합 Tape range, 실제 Tape/SQLite 행/hash 재생 일치, 무수신 mark·늦은 S4·writer 실패 latch |
| `rust/target/debug/crypto-runtime.exe bundle compile --root strategies` | 새 패키지 4개 written, 기존은 unchanged. 실행 전 존재하던 268개 package 파일의 SHA256가 실행 후 모두 같음 |
| `rust/target/debug/crypto-runtime.exe bundle verify --root strategies` | 82개 match, exit 0 |
| 생산 17경로 `safety_invariant_check.py --skip-env-keys --paths ...` | PASS. 비밀 환경 파일은 읽지 않음 |
| 생산/시험 Rust 26경로 `rustfmt --edition 2024 --config skip_children=true --check ...` | exit 0 |
| 해당 경로·권위 문서 `git diff --check` | exit 0; CRLF 변환 안내는 내용 오류 아님 |

추가 회귀도 같은 `cargo test --manifest-path rust/Cargo.toml --locked --offline -j 1 -p crypto-runtime --features live` 명령의 아래 target으로 실행했다.

| 최종 target | 결과·확인 범위 |
|---|---|
| `live_decision_session` | 10 passed. S3 단독 readiness·완료 뒤 같은 표본 재전송/새 표본 거부·retention 산술 생성 단계 거부 보강 포함 |
| `kernel_funding` / `kernel_funding_source` / `kernel_funding_correction` | 8/7/10 passed. 과거 mark 경계·원래 정산 선택·핀/현금 원장·원본 보정·보호/kill |
| `i47_identity` / `bundle_cli` / `strategy_registry` | 4/3/6 passed. OFF fingerprint의 engine 변경 외 필드 동일, 기존 artifact 덮어쓰기 거부, 교체/권한/receipt·checkpoint·재생 |
| `package_binding` / `kernel_reuse` | 41/5 passed. 실제 program 평가·pin/readiness/진입/관리/runner/교체·writer/복구 경계, identity/cache 정합 |
| `kernel_first_trade` / `major_structure` / `major_kernel` | 1/5/1 passed. 정상 이력의 공통 진입·native fill·관리/청산, CORE5 양방향 조건 및 새 v47 MAJOR 패키지 실제 소비 |
| `live_census` | 24 passed. 기존 capture/mark rollup/단일 sink/워터마크·stop 경계와 로컬 WS fixture |
| `arch_deps` / `arch_kernel_purity` | 18/15 passed. 계층·의존·순수성 계약 |
| 위 생산 `--lib` 및 변경 영향 15개 시험 target의 `cargo clippy ... -- -D warnings` | exit 0. 중첩 조건문 2곳과 시험 chain의 Copy 값 보존 표현을 보완하고 lint 예외는 추가하지 않음 |

clippy 보완 뒤 `live_decision_session`만 재실행하여 최종 timer/시험 변경을 확인했다. 기존 무관한 전체 회귀를 반복하지 않았다.

첫 통합 compile의 E0502는 시험이 `kernel.chain()` 참조를 보유한 채 mutable session을 만들던 문제였다. 예상 chain을 값으로 보존하여 수정했다. 통과한 MSVC 링크에서도 `.lib/.exp` 생성 문구가 `linker_messages` warning으로 출력된다.

gpt-6.1-sol 두 에이전트가 codec·mark helper·source pin 유지와 한정 시험 파일을 분담했다. 읽기 검수에서 효과 이후 cursor 산술, 무수신 mark 미완성, Mark capability 혼동, 늦은 R3의 S4 손실을 구체 반례로 확인하고 보완했다. 정적 검수는 실행 증거와 구분한다.

## 남은 경계

1. 고정 resident genesis 신원, seed 로더와 revision 대사, full-state checkpoint+suffix 복구, 운영 CLI/ctl bootstrap. 유한 Tape 전체 hash를 resident 신원으로 임시 대체하지 않는다. 현재 복구는 기존 summary 대조+genesis 재생 경계이며 full-state 인수가 아니다.
2. live context/funding·operator inbox/authority·워커 supervisor, 입력/디스크 장애 시 신규 위험 차단과 보호 지속. 이번 session은 실패 후 재사용을 거부하지만 전체 보호 지속 supervisor를 제공하지 않는다. W4에서 capture를 중단하는 기존 CLI 동작을 상주 프로세스에 그대로 옮기지 않는다.
3. R9 개별 체결의 공개 L2와 맞는 수량 의미, 시장가 depth 소비, 봉 사이 사건과 보호/감축 지연. 이번 큰-cut codec은 대량 입력을 보존할 형식이며 실시간 개별 체결이 이미 커널에 배선됐다는 뜻이 아니다.
4. 장기 history rebase/교정과 실제 자원 예산, 보관 봉인·정비, projection/snapshot/WS와 실제 데스크·지표 토글.

## 자원·정리

대표님 지시대로 곧 다시 쓸 빌드 캐시는 유지했다. 8GB 계획값을 임의 삭제 기준으로 삼지 않았으며 새 build 사본·worktree·다운로드 원본을 만들지 않았다. 실제 공유 호스트 여유를 읽고 cargo 동시 명령은 한 개로 제한했다. 최종 시험 종료 후 2026-10-05 18:46:56 KST 확인한 C: 여유는 270,695,428,096 bytes, OS 가용 메모리는 5,804,668 KB였다. 해당 시점의 공유 호스트 값이며 이번 작업의 peak RSS/확보 용량으로 사용하지 않는다. 소유 scratch에는 기존 `existing_packages.json` 50,384 bytes만 남았으며 시험 TempDir은 자체 정리됐다. 명시 삭제로 확보한 용량은 0 bytes다.

직전 작업에서 `existing_packages.json` 임시물 삭제가 자동 승인 검토에 `blocked by policy`로 거부됐으며 상세 사유는 제공되지 않았다. 이 작업에서는 재시도하거나 우회하지 않았다. 기존 사용자/다른 세션 변경·운영 데이터·거래 증거를 보존했으며 기동/중지·kill 해제·설치·commit/push를 수행하지 않았다.
