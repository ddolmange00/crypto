# I44 — 원래 대기 입력과 경제 cut의 판단 경로 재연결

2026-10-06 작업. 인증된 시장 복구 owner를 기존 DecisionSession 실행 경로에 연결했다. 원래 pending 입력·누적 cut·최신 ingest 순번을 보존하고, 실제 원장의 pointer와 tail을 다시 확인한 writer만 부착한다. 상주 transport loop 안의 phase 전환과 live context 소비 완성은 계속 열린 작업이다.

변경:

- RecorderMarketRecovery::resume_decisions(writer, at)는 기존 실패/Store drop/Tape failure 상태, WAL 적용과 경제 확인, 관측 cutoff, CORE5 실제 trade query/ID/timer 확인, 남은 held mark를 검사한다. Store가 계속 소유한 Tape를 통해 실제 마지막 decision cut과 전체 물리 prefix를 확인한다. 재수집 중 추가된 정상 raw record·durable lease는 유지한다.
- writer의 run genesis·cached full tail뿐 아니라 실제 원장의 원래 checkpoint row와 verify 결과를 대사한다. 모든 writer/cut 검사와 native input binding이 끝난 뒤 quarantine을 해제하고, 손실 counters 변화가 없을 때만 같은 Kernel에 writer를 부착한다. 같은 경제 chain이라도 새 checkpoint pointer가 추가되어 physical tail이 바뀌면 거부한다.
- Core의 마지막 decision position만 인증된 마지막 economic cut으로 결합한다. 원래 시장 누적 상태·route epoch·현재 sequencer를 checkpoint 당시 값으로 되돌리지 않는다. 새 session으로 대체하거나 원래 입력을 복제하지 않는다.
- recorder-private RecoveredDecisionSession은 seed+(cuts+1)×M1 경계, 원래 last decision과 Kernel/Core cut, 현재 next sequence보다 작은 pending sequence, 동일 mark 정책, ledger queue0/no failure를 검사한다. 매 실행은 original DecisionInputs를 O(1) move로 기존 DecisionSession에 잠시 넣어 기존 execute_ready를 호출하고, 성공·실패 모두 갱신된 입력/cut/position/latch를 되돌려 가진다. 매 tick snapshot·직렬화·큰 clone은 없다.
- RecoveredDecisionRecorder는 같은 Core/Store/Kernel로 apply_input, evaluate, execute_ready를 제공하는 동기식 owner다. 기존 barrier→book/capability enrichment→decision Tape→Kernel::step 경로를 사용한다. 새로운 전략별 실행 경로, 임의 DTO 재조립, mutable Kernel 외부 노출은 추가하지 않았다. 운영 transport를 자동 시작하지 않는다.
- OI/Premium/OI history/Positioning/Funding/Hyperliquid context의 native Store 출력을 PublicationHistory guard에 연결했다. 기존 row와 내용 전체가 같고 receipt만 늦은 재수신은 원본을 보존하며 억제한다. 내용 변경·receipt 후퇴·확인되지 않은 역사 row는 거부한다. 원래 builder/cursor를 가상으로 전진시키거나 누락 기간 전체의 coverage를 주장하지 않는다.

실행한 검증:

- 공유 rust/target, CARGO_BUILD_JOBS=1, 기존 소유 scratch TEMP/TMP. 공통 인수 --manifest-path rust/Cargo.toml --locked --offline -j1. synthetic 입력과 실제 TempDir Store/Tape/checkpoint/ledger만 사용했다.
- cargo test -p crypto-runtime --features live --lib --test live_decision_session --test live_census: lib53/census28/session41 PASS(build11.68s; run0.05/3.48/0.87s). same-chain changed-pointer 분기 추가 뒤 해당 actual handoff test 재실행 PASS(build3.56s/run0.66s).
- checkpoint-only 실제 재개: CORE5 첫 cut 뒤 원래 pending ETH minute60을 함께 checkpoint하고 소유자를 폐기했다. cold market 재수집이 실제 Store의 새 ingest lease를 예약한 뒤 writer handoff가 cut1/pending1·next>=4096을 유지한다. 다음 native cut은 cut2/pending0으로 이어지고 원장 prefix 전체가 그대로다. 동일 native restart·Store reopen·입력·cut을 실행한 비교군과 전체 Kernel sections가 같다.
- checkpoint 이후 durable suffix가 있는 경우도 별도 비교했다. cp185s에 ETH minute60과 SOL minute120이 pending이며, suffix cut190s가 ETH만 소비한다. 실제 파일 복원에서 마지막 economic cut2와 아직 남은 SOL을 handoff하고, 다음 cut244s가 SOL을 한 번 소비해 cut3/pending0이 된다. 비교군 전체 Kernel sections와 같고 suffix까지의 원장 prefix가 변경되지 않는다.
- incomplete CORE5 coverage, 다른 실제 ledger tail의 writer는 handoff를 거부한다. 추가 분기는 원래 writer로 같은 checkpoint file pointer를 다시 append하여 경제 chain은 같고 physical tail만 늘린 뒤 handoff를 시도한다. 거부되며 시도 직전의 changed tail·전체 ledger rows가 그대로다.
- 실제 native REST OI history·global/top ratio join·Funding 3종을 먼저 staging하고, fresh sink/history에서 receipt가 늦은 동일 원본을 재수신했다. 원본3행 억제, 추가job0, staging 파일 bytes 불변을 확인했다. OI·global ratio·top ratio·funding 값 변경 네 분기는 완성된 충돌 row의 observer 전달 이전에 거부하고 Core를 실패로 고정한다. funding의 interval 계산용 첫 정상 prefix frame만 observer에 도달하는 native 순서를 확인했다.
- runtime live lib+census/session clippy -D warnings PASS(8.14s). 생산9경로 safety invariant PASS. 소유 Rust13경로 rustfmt --check·scoped diff 확인. Store lib clippy -D warnings도 PASS(1.58s).
- 새 fixture의 history window가 cutoff를 넘은 오류, funding의 정상 prefix observer 기대값 오류, 동적 임시 배열의 Rust borrow 오류를 실제 실패로 확인하고 fixture를 수정했다. 원래 생산 검증 조건은 완화하지 않았다. 최종 대상 테스트와 runtime lint에 미해결 오류는 없다.

변경 경로:

- runtime checkpoint/recovery.rs, checkpoint/recovery/market.rs 및 새 market/resume.rs.
- runtime session.rs, 새 session/resume.rs, inputs.rs, core/observation.rs.
- runtime sink.rs, store lake/publication.rs의 6종 출력 guard.
- 새 tests/live_census/publication_context.rs와 parent hook, 새 tests/live_decision_session/checkpoint/market_recovery/resume.rs와 parent hook.
- 기존 PLAN·ARCHITECTURE·승인 세부계획의 I44 문단, 이 결과 파일, 승인된 작업원장.

남은 실제 연결:

- 기존 run.rs::execute_recorder_loop는 Core/Store/consumer를 각각 빌리고 시작마다 prepare_restart를 호출한다. 복구 owner가 이미 소유한 세 상태를 같은 receiver/tasks 안에서 recovery→decision으로 넘기는 phase 조립이 필요하다. 새 loop를 띄우거나 기존 재개 함수를 두 번 호출하면 epoch/fence와 pending transport를 다시 바꾸므로 그렇게 대체하지 않는다. 이번 동기식 owner를 전체 상주 재개 완료로 세지 않는다.
- ResidentSeed::load의 ContextSeries는 PreparedResident::take_sources를 통해 원래 OwnedSymbolSource에 빌려진다. 현재 Store의 재발행 억제는 이 고정 seed의 최신 OI/funding 등 경제 소비를 갱신하지 않는다. 새 데이터의 native PIT 입력·영속 증거·전략/관리 소비 연결을 완성해야 한다.
- publication guard를 가진 Store의 재-checkpoint는 여전히 원래 snapshot 계약상 거부된다. 이 상태를 안전하게 봉인/영속화하는 설계와 장기 복구 중 pending 소비, 원래 seed 보존·봉인 origin 이관도 남는다. 전체 C90-34/35·자원 인수, CORE5 전략/정교한 진입/불타기/관리와 관찰 Desk·차트 완성을 이 복구 단계로 대체하지 않는다. 실가동이나 수익성 증거는 이번 검증에 없다.

정리: 2026-10-06T06:46:46.0363544+09:00 C: 여유253,134,184,448bytes. 소유 scratch는 기존 네 crypto_i43_* 폴더와 existing_packages.json(50,384bytes)만 유지한다. 테스트 TempDir는 자동 정리됐고 자동 회수량은 미측정, 수동 삭제/측정된 수동 회수량0bytes다. 재사용 빌드 캐시와 다른 작업자의 자료를 보존했다. 운영 봇/collector 기동·재시작, 운영 replay, kill 해제, 의존성 설치, 사용자 데이터 삭제, commit/push는 실행하지 않았다.
