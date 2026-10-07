# I44 — 같은 수신 루프에서 복구 대기와 판단 실행 연결

2026-10-06 작업. 인증된 cold 시장 복구 owner를 기존 receiver/tasks의 driver로 연결했다. CORE5 조회·체결 ID·게시 원본 대사를 기다린 뒤 같은 Core/Store/Kernel/pending 입력을 기존 DecisionSession 실행 경로로 이동한다. 운영 transport를 기동하거나 전체 상주 복구를 인수한 결과는 아니다.

변경:

- RecoveryDecisionRun은 Market/Decision/Failed 상태와 실제 ledger writer를 소유한다. 생성 시 physical writer binding을 확인하며, 판단 handoff 직전에도 원래 checkpoint pointer·전체 tail·현재 Tape cut 검사를 수행한다. 입력·timer·handoff·native cut 오류는 재진입을 차단한다.
- TradeRecoveryReadiness는 아직 필요한 원본 게시, CORE5 query coverage와 native timer가 남은 상태를 Waiting으로 구분한다. 새 ID gap, native owner 누락, acknowledged publication보다 뒤처진 cursor는 오류다. 다른 심볼이 아직 대기 중이어도 모든 심볼의 오류를 검사한다. held mark가 남아도 handoff를 기다린다.
- 기존 run.rs 루프에 recorder 내부 driver를 연결했다. 기존 capture/fresh/resumed entrypoint는 같은 borrowed driver를 사용하며 새 recovery entrypoint도 동일한 루프 본문을 호출한다. 전환 시 receiver, worker, subscription, Core/Store, 현재 ingest allocator를 새로 만들지 않는다. native execute_ready와 단일 Kernel::step을 그대로 사용한다.
- TransportClaim은 이미 준비한 route seed와 현재 epoch, public book floor, 두 시각 경계, 이전 사용 여부를 모두 확인한 뒤 한 번 소비한다. 모든 WsRoute::ALL lane이 필요하다. 실제 equal-epoch WS 입력도 transport_observed로 기록하여 다시 연결을 여는 데 재사용하지 못하게 한다. 작은 seed map 외에 시장 이력을 복제하지 않는다.
- stop이 이미 true이면 policy 검증 뒤 transport 준비·client 생성 이전에 반환한다. 수신 본문의 오류는 기존 JoinSet shutdown 후 반환한다. recovery에서 decision으로 바뀔 때 restart/fence를 재적용하지 않는다.

실행한 검증:

- 공유 rust/target, CARGO_BUILD_JOBS=1, 기존 소유 scratch의 TEMP/TMP를 사용했다. 공통 Cargo 인수는 --manifest-path rust/Cargo.toml --locked --offline -j1이다.
- cargo test -p crypto-runtime --features live --lib --test live_census --test live_decision_session: lib56/census28/session43 PASS. build52.28s, 각각 실행0.05/3.70/0.85s. Windows linker의 import library 생성 안내 warning 외 미해결 테스트 실패는 없다.
- 실제 TempDir Store/Tape/SQLite/checkpoint를 만든 뒤 원래 owner를 폐기하고 cold recovery를 수행했다. CORE5 일부 조회만 끝났을 때 Market/cut1/pending1과 원장 전체가 보존된다. 마지막 BNB query가 도착하면 같은 owner가 Decision/cut2/pending0으로 전환한다. route epoch는 그대로이고 새 durable ingest namespace(next>=4096)가 후퇴하지 않으며 원장 prefix도 보존된다.
- malformed receipt와 유효한 receipt 안의 native ID gap은 각각 실패로 고정되고 후속 입력/timer/advance가 거부된다. 경제 원장은 시도 전 전체 행과 같다. 최초 gap fixture는 요청101/응답102여서 receipt 자체가 먼저 거부됐다. 요청/응답102와 기존 native cursor100으로 수정해 실제 ID101 누락 및 trade_gaps=1을 검증했다. 생산 validator는 완화하지 않았다.
- 실제 파일에서 복원한 recovery driver에 preset-stop entrypoint를 호출했다. Core 전체 snapshot, pending/cut, Tape 전체 행, SQLite tail/행이 보존되고 잘못된 policy는 stop 상태에서도 거부된다. stop=false 운영 loop는 실행하지 않았다.
- TransportClaim unit3은 실제 native prepare_transport_restart와 WsConnected를 사용한다. 최초 claim의 owner bytes 불변, 재claim 거부, 시각 역행/누락 lane 거부 후 정상 claim, 실제 같은 epoch connection 관측 뒤 claim 거부를 확인했다. 네트워크나 가짜 인증 artifact를 사용하지 않았다.
- runtime live lib+census/session clippy -D warnings PASS(10.93s). 생산9경로 safety invariant PASS. 소유 Rust12경로 rustfmt --check 및 scoped git diff --check PASS.
- 동일 루프의 state 이동, input/evaluate/advance 오류의 latch와 shutdown, transport 재사용 차단 경로를 읽기 전용 검토했다. 이는 운영 실행 증거와 구분한다.

변경 경로:

- rust/crypto-runtime/src/live/recorder/core/publication.rs, sink/publication.rs.
- checkpoint/recovery.rs, checkpoint/recovery/market.rs, market/resume.rs, 새 market/phase.rs와 phase/transport.rs.
- run.rs와 새 run/driver.rs.
- tests/live_decision_session/checkpoint/market_recovery.rs 및 새 market_recovery/phase.rs, transport.rs.
- 기존 PLAN·ARCHITECTURE·승인 세부계획의 I44 문단, 이 결과 파일과 승인된 작업원장.

남은 실제 연결:

- Kernel의 ContextSeries는 아직 원래 seed에 결합한다. Store의 재게시 대사나 이번 phase 전환만으로 최신 OI/funding 등 경제 소비가 갱신되지는 않는다. 기존 consumer에 native PIT/receipt·영속 복구 증거를 연결해야 한다.
- 다음 연결 후보로 funding을 추적했다. resident의 seed → OwnedSymbolSource → SymbolLane/ScenarioDriver에서 같은 series를 비용·RF4/RF6·관리·campaign funding 기장이 읽는다. 기존 EventPayload/DecisionInputs에는 이 context 관측을 cut에 담는 계약을 추가해야 한다. 구현 전 검토 사항은 bounded live tail과 원래 seed의 공동 view·snapshot/dedup이며, historical admit_at_barrier로 늦은 실제 receipt를 이미 닫힌 과거 cut에 당기거나 단일 row로 interval 전체 coverage를 만들면 안 된다. 이 항목은 코드 연결 결과가 아닌 다음 작업의 조사 결과다.
- publication guard를 유지한 재-checkpoint, 장기 pending 처리, 원래 seed 영속 보존과 기존 미예약/봉인 origin 이관, CLI resident 조립 및 전체 C90-34/35·자원 인수가 남는다. 실제 live loop 안의 전환은 이번에 실행하지 않았다.
- CORE5 전략·진입/분할/불타기/관리, Desk 관찰·차트 완성을 이 단계로 대체하지 않는다. 이번 시험은 실가동이나 수익성 증거가 아니다.

정리: 2026-10-06T07:00:21.8377279+09:00 C: 여유253,121,503,232bytes. 소유 scratch에는 기존 crypto_i43_gate_pzLp1v, crypto_i43_gate_xR7fEd, crypto_i43_net_BLslVc, crypto_i43_net_py2fTl과 existing_packages.json만 남았다. 테스트 TempDir는 자동 정리됐으며 자동 회수량은 미측정이다. 수동 삭제·측정된 수동 회수량은 0bytes다. 재사용 빌드 캐시와 다른 작업자의 자료는 보존했다. 운영 봇/collector 기동·재시작, 운영 replay, kill 해제, 의존성 설치, 사용자 데이터 삭제, commit/push는 실행하지 않았다.
