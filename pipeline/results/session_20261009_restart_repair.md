# 정지 후 현재 포지션 재개

목표: shadow 포지션을 실제 저장한 진입·수량·보호 상태에서 이어받고 현재 공개 가격으로 기존 손절·청산을 관리한다. 차트·분석 이력 전체와 큰 스냅샷 추가 저장을 관리의 선행 조건으로 만들지 않는다.

## 현재 결과와 범위

**저장된 shadow 포지션을 현재 경제 owner로 이어받고 현재 공개 가격으로 관리하며, 정상 분석으로 복귀하는 연결을 수정했다. 실제 ctl 정상 정지 → 수정본 재기동 후 복구 완료와 그 이후 새 CORE5 분봉 처리를 확인했다.** 2026-10-09 12:01:41 KST native PID 6572 가동, 실행파일 SHA256 `d95f4e6f5033d2cbb4b2bb07f9ca6ba4935f86543ff49c5e70d938b04056ae57`, fresh health RUNTIME READY, control READABLE, ledger queue 0, WAL READY/TRUNCATED/failed attempts 0이었다. 기존 KILL_ENTRIES epoch 1을 유지했다.

11:52 정상 종료 보고서에는 분석 1,434 cut·현재 mark 8,910건·경제 prefix 확정·queue/pending boundary 0·runtime/projection error null이 있다. 11:53:09 수정본 기동은 기존 SQLite position owner를 읽었고, 11:59:07.558815 Finished(through 11:59:00) 뒤 12:00:08.231246 새 CORE5 cut을 확정했다. 기존 보유 상태를 초기화하거나 새 포지션을 운영 데이터에 넣지 않았다.

운영 보유분은 0개였다. 실제 운영 포지션의 청산 성공을 주장하지 않는다. 양수 수량의 저장/재시작/현재가 손절 및 중복 방지는 격리 SQLite 사례에서 확인했다. **검증 범위는 정상 종료 후 재기동이다.** 새 주기 full analysis checkpoint 발행 연결과 미완결 quote 효과의 abrupt-crash suffix 전체 replay는 구현/검증하지 않았다. 분석은 기존 인증된 full checkpoint에서 따라잡으며 이번 기동에서 약 5분 58초 걸렸다. 즉시 전체 분석 준비나 모든 장애 복구를 주장하지 않는다.

아래 04시 position-only 상태, 09~11시 실패 및 배포 확인 전 표기는 과거 단계 기록이다. 11:18 Finished 직후 실제 FAILED였던 실행을 복귀 기록만으로 성공이라고 판단한 오류도 아래에 보존했다. 현재 결과는 11:53 수정본과 그 이후 운영 관측에 근거한다. 현재 실행은 계속 가동 중이며 종료 보고서 `resident-20261009-analysis-resume-5.json`을 CLOSED 근거로 사용하지 않았다.

## 반영한 구현

- 진입·체결·손절 변경 등의 원래 AccountingBoundary가 확정될 때 같은 기존 SQLite writer/transaction에서 현재 경제 owner 하나를 `position_resume`에 갱신한다. 기존 append-only 원장 행은 바꾸지 않는다. 원래 1MiB commit 상한에 projection bytes도 포함한다. 조용한 가격 관측마다 snapshot을 append하지 않는다. 앞선 fence가 미확정이면 다음 candidate로 덮지 않는다.
- 재시작은 현재 owner, 원래 fence의 decision digest, 원장 chain, 원래 native fill/funding source를 대조한다. 뒤에 미완결 경제 효과가 있으면 오래된 수량으로 관리하지 않는다. 이 suffix는 기존 전체 recovery로 넘긴다. **새 quote 효과의 미완결 crash prefix까지 재개 성공을 검증하지 않았다.**
- 옛 운영 저장소는 최초 한 번 인증된 checkpoint의 position section만 읽는다. 다른 chart/map/history section은 streaming deserialize에서 건너뛴다. 작은 Arrow/ZSTD positions artifact와 원장 pointer로 출처를 봉인한다. 다음 재시작은 SQLite 현재 owner를 읽는다. 전체 checkpoint 선택은 positions namespace를 제외한다.
- 원래 공개 시장 데이터 receiver/recorder loop를 사용한다. Tape write-ahead 실패, 미래/오래된 가격을 실행 근거로 쓰지 않는다. freshness는 원래 transport timeout 예산이다.
- 킬/inbox·package activation·capability·retention은 원래 deterministic reducer를 사용한다. 원래 effect gate에서 승인한 청산 intent를 실제 last-trade 가격에 원래 taker 모델로 체결하고 기존 reduce booking으로 반영한다. 손절은 실제 mark와 E_rt를 비교하고 funding inventory-change 검사, net reduce limit, quantity/tick 정밀도, 원래 stop-version 중복 key 및 booking을 사용한다.
- 한 dequeue 시각의 control·여러 심볼 mark/trade를 같은 state/work에 적용하고 AccountingBoundary 하나로 확정한다. 현재가 체결에는 실제 quote 시각/stop version을 저장한다. 분봉을 만들어내거나 기존 분봉 체결 검증을 약화하지 않는다. quote 기록이 비어 있는 기존 ProtectionBook Debug와 snapshot wire는 유지한다.
- 같은 원래 WAL/Tape 유지보수 owner와 storage watermark를 이어 쓴다. 새 broker, private API, execution venue, dependency, background loop, kill 해제는 추가하지 않았다.
- 앞선 종료/저장 수정도 유지했다. 정상 정지는 확정된 경제 prefix와 Tape fsync를 요구하며 큰 추가 checkpoint를 요구하지 않는다. 인증된 Range/Finished marker 뒤의 중복 checkpoint를 제거했다. 정기 저장의 파일 byte 상한 거부만 typed budget 실패로 보고한다. 필수 새 admission, IO, writer 및 무결성 오류를 성공으로 숨기지 않는다.

주요 변경: `rust/crypto-store/src/ledger/{writer,reader}.rs`, `rust/crypto-runtime/src/kernel/{position_resume.rs,position_resume/legacy.rs,ledger.rs,ledger/snapshot.rs,mod.rs,protection.rs,economics.rs}`, `rust/crypto-shadow/src/{fills.rs,protection/eval.rs,protection/snapshot.rs,protection/eval/snapshot.rs}`, `rust/crypto-runtime/src/live/recorder/resident/command/{position_config,position_run}.rs`, `resident/{command.rs,services.rs,services/maintenance.rs,services/tape_maintenance.rs}`. 이전 종료 변경은 `live/error.rs`, `kernel/snapshot/artifact/companion.rs`, `live/recorder/{checkpoint.rs,sink.rs}`, `checkpoint/recovery/market/{phase.rs,phase/services.rs,resume.rs}`, `resident/checkpoint_budget.rs`, `projection/observation.rs`에도 있다.

## 실행한 검증

- 최신 사례 `cargo test --manifest-path rust/Cargo.toml --locked --offline -j1 -p crypto-runtime --features live --lib positions_sql_restart_protects_from_current_price_without_history` PASS (2026-10-09 03:17 KST). 한 사례에서 가격 손절과 inbox FLATTEN을 각각 검증했다. 진입 100·수량 1·손절 80을 실제 저장하고 차트/분석 lane 없이 복구한다. 현재가 70 손절 또는 승인된 FLATTEN + 실제 trade 100으로 수량 0을 기장한다. writer를 닫고 다시 복구한 summary/수량/authority/원장 tail이 유지되며 같은 손절이 반복되지 않는다.
- 구현 과정에서 registry fixture 신원 오류, 현재가 체결을 분봉 체결로만 검증하던 snapshot 오류, 같은 시각의 control/fill이 각각 fence를 만들던 오류가 발견됐다. 각각 원인을 수정한 뒤 해당 사례를 다시 실행했다. 같은 실패 구현을 유지한 채 시험만 반복하지 않았다.
- 최신 production clippy(runtime/store/shadow lib, live feature, `-D warnings`) PASS; 변경 파일 safety invariant check PASS; scoped `git diff --check` PASS (03:18 KST). lib-test의 기존 `with_p0_yield_limit` dead_code와 Windows linker 메시지는 남아 있다.
- 이전 전체 recovery/종료 사례 및 이전 회귀 통과는 이전 코드의 근거다. 새 quote/control 경로의 전체 회귀 통과로 재표기하지 않는다.

## 운영 관측

초기 수정 실행 파일의 01:30 start → stop은 프로세스가 내려갔으나 report FAILED였다. Z5 잔여 9,788,998 B보다 큰 추가 full checkpoint와 health의 pointer/time pair가 원인이었다. 이를 정상 운영으로 기록하지 않았다.

마지막 직접 `ctl bot status --backend native` 관측(03:03 KST): native 미가동, ledger lease 해제됨. native durable authority는 ctl이 미확인으로 보고했다. 다른 레인의 Arm A FLATTEN 103을 native authority로 대체하지 않는다. 최신 실행 파일의 실제 결과는 아래에 갱신한다.

파일 삭제 정책의 reader grace는 포지션 재개 조건으로 사용하지 않는다. 거래 원본 삭제와 저장 상한 증가는 실행하지 않았다.

## 재료 정리

이 작업의 읽기 전용 임시 진단 소스 3개와 해당 debug example 산출물 8개를 정확한 파일 경로로 제거했다. 회수한 파일 크기 합계 **155,684,639 B**. 운영 원장·Tape·보고·stop marker는 보존한다. 공유 `rust/target` 하나를 재사용했다. 다른 research 변경과 다른 세션의 자료를 보존했다. commit/push/의존성 설치 없음.

### 03:39 기동 실패와 수정

03:38 첫 release 빌드는 성공했으나, 03:39:47 실제 native start(PID 3572)는 `checkpoint limit: invalid caller budgets`로 종료됐다. positions artifact의 파일 상한을 기존 1MiB commit 상한에 맞추면서 frame 상한을 함께 좁히지 않은 구현 오류였다. `max_frame_bytes <= max_file_bytes`를 같은 기존 상한 안에서 맞췄다. 저장 상한을 올리지 않았다. 03:43:38 ctl stop으로 실패한 기동의 desire ON도 해제했다.

추가로 raw aggTrade는 기존 recorder가 자동 Tape 저장하는 입력이 아니므로, Tape 오류 수가 0이라는 조건만으로 청산 가격의 write-ahead를 증명할 수 없었다. 현재 실행 파일에 쓰는 경로를 수정했다. 활성 reduce 요청(또는 원래 FLATTEN reducer)이 있는 심볼의 실제 TradeFact만 원래 DecisionCut에 포함하고, Tape write 성공 뒤 같은 cut에서 청산한다. 원래 trade time, aggTrade ID, E/receipt 시각과 quality를 보존하고 미래/PIT 불일치 입력은 사용하지 않는다. 전체 raw tick 저장 경로를 추가하지 않았다.

03:54 이후 수정된 runtime production clippy PASS, 변경 파일 safety invariant check PASS, scoped diff check PASS. 전체 cargo fmt check는 기존 다른 파일의 포맷 차이를 보고했으며 수정 파일만 rustfmt를 적용했다. 최종 release 빌드는 04:13:12 실행 파일 생성 후 성공했으며 18m 13s 걸렸다. Windows linker 메시지만 남았다. 아래에 실제 수정본 기동 결과를 기록한다.


### 최신 수정본 실제 start → stop → start

- 최종 실행 파일: `rust/target/release/crypto-runtime.exe`, 47,736,320 B, 04:13:12 KST. release 성능 설정을 바꾸지 않았다.
- 첫 실행: ctl start 04:14:00, PID 22772, `data/runtime_v3/lifecycle/resident-20261009-current-positions-2.json`. 최초 current position publication은 5,344 B의 인증된 Arrow/ZSTD 파일 하나, SQLite body 11,905 B였다. 차트/분석 전체 recovery의 선행 단계를 수행하지 않고 position owner로 들어갔다.
- 첫 정지: ctl graceful stop 성공, report ended 04:15:23. `phase=CLOSED`, `confirmed_phase=POSITION_MANAGEMENT`, `stop_reason=StopFile`, `runtime_error=null`, `projection_error=null`. `position_marks_consumed=354`, `mark_basis=CURRENT_PUBLIC_MARK`, CORE5 공개 가격 있음. `prefix_confirmed=true`, `queued_rows=0`, `pending_boundaries=0`, `writer_failure=null`. checkpoint_writes=1은 최초 작은 position publication이며 종료 시 full checkpoint 추가 없음.
- 첫 정지 후 SQLite anchor=1794, body=12,040 B, campaigns=0, pending exits=0. native authority는 원래 `KILL_ENTRIES`, epoch 1이다. 해제하거나 다른 레인의 Arm A `KILL_FLATTEN` epoch 103으로 덮지 않았다.
- 두 번째 실행: ctl start 04:15:45, PID 29768, report 예정 경로 `data/runtime_v3/lifecycle/resident-20261009-current-positions-3.json`. 이 실행은 아직 종료하지 않았으므로 CLOSED 보고서가 있다고 주장하지 않는다.
- 04:16:22 ctl status: PID 29768 가동, cwd 소유 확인, native ledger lease 점유. 새 로그 구간은 configuration 968ms이며 추가 position checkpoint 생성 메시지가 없다. 같은 시점 health generation 4427, 새 heartbeat, ledger WAL READY/TRUNCATED, failed attempts=0, checkpoint writes=0. WS public/market의 source_received_at도 이 두 번째 실행 시각으로 갱신된다. worker 표기는 Recovering/Depth AwaitingData가 남아 있으므로 전체 transport 동기화 완료로 기록하지 않는다.
- 운영 저장소에 보유 포지션이 0개다. 운영 기동에서는 현재 owner 조회/공개 데이터 소비/정지 확정/재기동을 확인했고, 실제 진입 100·손절 80의 수량 감소와 중복 방지는 앞의 격리 SQLite 사례에서 확인했다.

남은 범위는 앞과 같다. 분석/신규 진입으로 자동 넘기는 연결은 미완료이며, 미완결 quote 효과의 crash prefix는 검증하지 않았다. phase 사유를 기존 control_reason 필드에 싣기 때문에 health의 CONTROL_INBOX 행은 `UNREADABLE`과 `POSITION_MANAGEMENT;ANALYSIS_RECOVERY_PENDING`을 표시한다. 이것을 전체 정상 운영이나 실제 inbox IO 실패로 대체해서 해석하지 않는다. ctl의 native authority 조회는 AuthorityChanged 이력이 없어 여전히 미확인으로 표시되며, 위 native authority는 인증된 position owner 및 실제 report에 근거한다.

참고: 마지막 기동 전 로그에는 03:41:01 keepalive의 추가 실패 기동도 있다. 두 실패 모두 수정 전 파일의 caller-budget 오류였고 03:43 stop 이후에는 그 실패 파일을 다시 기동하지 않았다. 기존 로그·원장 행은 수정/삭제하지 않았다.

최종 인계 관측: 04:19:41 KST ctl status에서 native PID 29768 가동, cwd 소유 및 ledger lease 점유를 다시 확인했다. 본 작업 임시 진단 소스 3개는 모두 없음을 확인했다. 회수 용량 155,684,639 B와 공유 target 유지 범위는 위와 같다. 중단했던 본 작업 compiler/cargo도 종료됐으며, 봇은 두 번째 기동 상태로 남겨 두었다.


### 09시 정상 분석 재개 연결 수정 — 배포 확인 전

대표님 추가 요청은 위 position-only 중간 상태를 넘겨 주지 말고 정지 후 정상 분석·관리를 이어 가라는 것이다. 복구 경로가 빈 lane을 가진 관리 루프에서 영구적으로 끝나던 것이 원인이었다.

- 기존 original full checkpoint에서 원래 analysis/history/core/input owners를 기존 인증 함수로 복원하고, 더 최신인 durable position owner를 같은 커널에 덮어 쓴다. 이미 청산된 포지션을 옛 분석 snapshot의 수량으로 되살리지 않는다. 원래 writer 하나만 연결한다.
- 기존 companion/schema/budget/seed/cursor 검증을 그대로 재사용한다. 원본 Tape 시작점·체크포인트 cut/count·현재 EOF prefix·admission의 선행 cut을 대조한다. 복구한 core의 pending sources와 실제 durable ingest allocator를 이어 쓴다.
- 최신 mark/trade는 분석 분봉 사이에도 기존 보호·reduce booking으로 처리한다. 분봉이 준비되면 기존 coherent order book, worker health, capability, scenario, campaign, risk 및 accounting fence를 갖는 원래 decision path가 실행된다. 분석 catch-up은 기존 holdout/Range admission/fsync/late-input 정책을 사용한다.
- health control_reason에 ANALYSIS_RECOVERY_PENDING을 임의로 넣던 부분을 제거했다. 종료 report는 실제 분석 cut 수와 catch-up 상태를 표시한다. kill 해제, private API, 별도 broker, 저장 상한 증가는 없다.
- 09:24 격리 사례 current_positions_and_original_analysis_resume_together PASS. 실제 원장에 진입 100·수량 1·손절 80의 original analysis checkpoint를 저장한 후 mark 70으로 청산한다. 원래 CP의 보유 수량 1을 확인하고 최신 position owner를 덮어 쓰면 수량 0이다. 원래 coherent-book/Tape decision method에서 다음 late native minute를 소비하고 minute tail이 진전한다. 수량 0·KILL_ENTRIES가 유지되고 같은 stop FillObserved가 재발생하지 않는다. fixture 오류(분 그리드가 아닌 boundary, fixture authority가 CLEAR인데 KILL_ENTRIES로 가정)를 수정한 뒤 이 최종 사례를 수행했다.
- 09:22 production runtime clippy PASS(이후 반환형 Vec 변경은 09:24 사례로 컴파일/실행 확인). 09:26 변경 production 파일 safety invariant check PASS.
- 09:25 release 최적화 빌드 진행. 기존 04:13 실행 파일의 PID 29768은 유지하고, 같은 target 안의 작업 전용 실행 파일로 빌드하여 가동 파일을 덮어 쓰지 않는다. 새 실행 파일의 실제 재시작/분석 재개 결과는 아직 확인 전이다.

주의: 이 연결은 기존 original analysis checkpoint를 다시 읽어 bounded minute catch-up을 수행한다. 이 관리 driver에서 새 주기 full analysis checkpoint를 발행하는 연결과 미완결 quote crash suffix의 전체 replay는 구현/검증하지 않았다. 이를 무제한 운영 또는 모든 장애 복구 완료로 주장하지 않는다.

09:32 검토에서 최신 quote 보호를 원래 minute fill 초기화보다 먼저 실행하면 current stop의 step_facts가 지워지는 문제와 원래 pending-stop 적용 순서 변화가 발견됐다. quote 보호를 기존 minute 체결·funding 정산·pending-stop 적용 뒤, 기존 protection/scenario 판정 앞에 배치했다. empty-quote 일반 step의 기존 순서도 보존한다. 중간 release compiler를 소유 PID를 확인하고 중지한 뒤 수정본으로 빌드한다.

09:32 수정 production runtime clippy PASS. 09:34 확장된 동일 목표 사례 PASS: 실제 common coherent-book/Tape full cut에서 분봉 low 90(손절 80 미접촉)과 현재 mark 70을 받아 수량 0, realtime_stop_filled=true, FillObserved 하나와 AccountingBoundary 하나, pending boundary 0을 확인했다. 위 이전 재시작/분석 사례도 함께 통과했다. 같은 오류 구현을 유지한 채 반복 시험한 것이 아니라 체결 순서 변경의 구체적인 효과를 확인했다. 09:34 최종 release build 재개.

### 09:53 분석 연결본 기동 실패와 원인 수정

09:53 release 빌드 성공(18m 57s), 실행파일 47,770,624 B, SHA256 `49a04901fce10a83dde97664d2ffb934b9dea186a0427df3d9245c1fe263e703`. ctl graceful stop으로 PID 29768을 종료하고 작업 파일을 교체했다. 09:53:52 native start(PID 39268)는 `decision Tape: raw recorder Tape identity mismatch`로 종료됐다. 빌드/격리 사례 통과를 실제 기동 성공으로 보고하지 않는다.

09:55:41 ctl stop으로 실패 기동의 desire ON을 해제했다. 이전 확인된 가격 관리 실행파일(SHA256 `111115736be67af80328d78742ede03a388cc7e0085df677995c11119f48c3bd`)로 복원한 뒤 09:55:52 native start(PID 14048)를 수행했다. 10:07 ctl status에서 가동 및 native ledger lease 점유를 확인했다. 이는 임시 position-only 운영이며 분석 재개 완료가 아니다.

읽기 전용 Tape 진단에서 최초 거부 행은 TapeSeq 187650, R6 MARK_SAMPLE, ingest 19698906이었다. 거래소 source 시각 1791486857000000이 실제 receipt/available 1791486856901099보다 98,901us 앞선 관측이다. 원래 full analysis checkpoint 이후 가격 관리 루프가 보존한 공개 기록이며, 실행 입력이나 원장 행을 수정하지 않았다.

체크포인트 anchor 인증 전용 PositionedTapeReader를 추가했다. 체크포인트까지의 raw 기록과 모든 native decision cut은 기존 PIT 검증을 유지한다. 이후 raw capture는 실행 입력으로 재생하지 않으며, physical sequence/CRC/hash/EOF prefix, 원래 stream/key/symbol/venue/received-available 일치 및 durable ingest reservation 검증을 유지한 채 보존한다. 이 전용 경로에서만 post-checkpoint raw source<=receipt 검사를 분리했다. 일반 replay reader와 실제 current trade/native cut의 미래 시각 차단은 그대로다.

10:07 격리 사례 `checkpoint_suffix_keeps_clock_skew_capture_without_admitting_it_as_input` PASS. 위 실제 공개 기록과 같은 99ms clock skew가 일반 replay 및 sealed checkpoint prefix에서는 거부되고, anchor 이후에서는 Capture만 반환되는 것을 확인했다. ingest key 변조는 계속 거부되며 EOF prefix를 인증하지 않는다. 수정 production clippy 및 safety invariant check PASS, scoped diff check PASS. 같은 target/release 성능 설정으로 실행파일 재빌드 중이며 실제 수정본 기동은 아직 확인 전이다.

### 10:27 수정본 실제 기동에서 발견한 소비 상태 불일치

10:26 release 빌드 성공(19m 00s), SHA256 `12fcc68cde278f48c413f08c60888c9b68776b1815797174a6091d29db63aaee`, 47,770,624 B. ctl graceful stop으로 임시 가격 관리 PID 14048을 종료한 뒤 10:27:17 수정본 start(PID 32324)를 수행했다. 새 관리 루프에 들어가 새 하트비트와 READABLE control inbox를 확인했지만 첫 분석 cut에서 `retention audit gap, rewind or changed anchor`로 실패했다. report `resident-20261009-analysis-resume-2.json`은 FAILED, analysis_cuts=0, position_marks_consumed=2였다. 관리 루프 진입을 정상 분석 완료로 보고하지 않는다.

10:29 ctl stop으로 실패 기동 desire를 해제하고 이전 확인된 가격 관리 실행파일로 복원했다. 임시 native start(PID 33640, `resident-20261009-current-positions-5.json`) 후 10:41 ctl status에서 가동과 ledger lease 점유를 확인했다.

읽기 전용 원본 Tape 진단에서 실패 cut은 TapeSeq 360135, decision_at=1791509337882578, boundary=1791428340000000이었다. original analysis checkpoint의 pending에는 retention previous.line 0..7이 남아 있었다. 현재 durable position owner는 실제 native RetentionApplied 이력과 같은 cursor line 256, SHA256 `749597f3756707c119e05c41803730763848d70cf80e968e3ae1cc72c91604f0`을 갖고 있었다. 최신 경제 owner를 덮어 쓴 뒤 옛 local pending의 소비 상태를 대조하지 않았던 구현 오류다.

`DecisionInputs::reconcile_confirmed_retention`을 연결했다. original pending audit가 최신 cursor 이하이면 같은 원장 RetentionApplied 행의 typed body digest와 비교하고, 최신 cursor와 같은 native 행까지 확인한 뒤 해당 pending만 메모리에서 제거한다. external payload도 기존 검증 reader로 읽는다. 원장/원본 checkpoint/거래 증거는 바꾸지 않고, 커널의 gap/rewind 거부도 유지한다. market boundary/last decision cursor는 건너뛰지 않는다.

10:44 확장된 `current_positions_and_original_analysis_resume_together` PASS. original checkpoint에 audit 1을 pending으로 저장하고, 현재가 손절과 audit 1·2를 같은 현재 owner에 확정한다. 복구 시 수량 0과 cursor 2가 유지되며, native 일치 증거로 오래된 pending audit 1만 제거하고 원래 market cursor를 유지한다. job_id를 바꾼 미입증 pending은 거부하며 제거하지 않는다. 기존 common full native cut의 minute tail 진전·수량 0·stop 중복 없음 및 현재 quote stop fact/fence 사례도 같은 실행에서 유지됐다. 사례 작성 중 missing source_event_time fixture 오류를 실제 source_time과 맞춘 뒤 확인했다. Production clippy PASS, scoped diff check PASS. 수정 실행파일 재빌드 중이며 정상 분석 가동은 아직 완료 전이다.

이 단계까지 추가로 정리한 첫 clock-skew 진단 소스·debug exe/PDB 3개: 파일 크기 합계 31,767,770 B. 두 번째 retention 진단 임시물과 실패 실행파일은 최종 확인 후 정리한다.


### 11:03 정상 분석·정지와 11:18 재기동 후 중복 분봉 오류

- 실행파일 47,928,320 B, SHA256 `dc00875a6d591969c4d4d2f110a53be0686acb5adf943eb0761d495a6531fc80`, release 17m 29s, 11:02:34 생성. 최적화 프로파일 변경 없음.
- 11:03:06 start(PID 17628), 11:12:50 graceful stop. `resident-20261009-analysis-resume-3.json`: CLOSED/DECISION/StopFile, 1,394 committed cuts, 1,747 current position marks, runtime/projection error null, KILL_ENTRIES epoch 1, open campaigns 0, financial prefix confirmed, queued rows 0, pending boundaries 0. ledger WAL TRUNCATED, failed attempts 0. 추가 full checkpoint 쓰기 0.
- 11:13:20 start(PID 18780), 11:18:02.399637 실제 TapeSeq 409502 Finished, confirmed through 11:18:00, 선행 CORE5 cut 409501. 그러나 11:18:03 FAILED 보고서 `resident-20261009-analysis-resume-4.json`: confirmed_phase DECISION, 1,400 cuts, `confirmed bar correction requires reconstruction`. Finished는 지속 가동의 근거가 아니었다.
- 11:21:03 기존 제어면의 새 start 마커/PID 16036을 읽기 전용 status로 확인했다. 본 작업에서 이 기동 명령을 수행했다고 기록하지 않는다. 동일 dc008 실행파일이며 11:24 health RUNTIME READY, control READABLE, queue 0, Entries epoch 1이었다. ctl 자체의 durable authority 표시는 AuthorityChanged 부재로 미확인이다.
- 실제 raw R1 TapeSeq 409399와 409735는 같은 BTC open 1791512220000000에 서로 다른 종가/거래량이다. 첫 응답 receipt 1791512281344192(종가 8198410000000, volume 16768900000), 반복 응답 receipt 1791512282444376(종가 8199130000000, volume 15981800000). 이미 원래 Core의 BarDeduper가 선택을 끝낸 분봉을 신규 analysis observer로 다시 넘긴 오류다. 원본 행은 변경하지 않았다.
- Core의 기존 R1 완료 cursor 및 R3 selector 완료 cursor를 새 quote observer에 연결했다. 같은 심볼·같은 REST minute source에서 완료 cursor 이하인 반복 응답은 raw Tape 보존 이후 기존 native source의 선택 경계에 따라 분석 재입력을 막는다. 다음 minute, 현재 public mark, 새/미선택 input의 correction·PIT 검증은 유지한다.
- 앞선 retention 읽기 전용 진단 임시 소스/debug exe/PDB 3개 제거 합계 31,862,395 B. safety invariant check PASS(10:45).


11:32 중복 REST minute 회귀 사례 `selected_rest_minutes_survive_overlap_and_admit_next_minute` PASS. 원래 확정 bar/official mark를 저장한 뒤 서로 다른 종가의 반복 REST 응답을 받더라도 기존 input snapshot/cursor/pending이 그대로이며 다음 minute의 bar/mark는 추가된다. 원래 선택 경계가 없는 changed pending bar는 계속 거부한다. fixture의 1970년 millis 입력을 실제 수신 decoder가 허용하는 현재 범위의 분 그리드로 고친 뒤 실행했다. Production clippy PASS, source safety invariant check PASS, scoped diff check PASS. 같은 최적화 설정으로 release build 진행 중이다.

11:33 만료된 첫/두 번째 실패 release 실행파일 2개 제거: 95,541,248 B. 현재 실행파일 및 이전 확인된 position-only 복원 파일, 공유 target은 보존한다. 이 시점까지 완료된 임시물 제거 합계 314,856,052 B(파일 크기 합계; 동시 writer가 있는 디스크의 전후 차이를 주장하지 않는다).


### 11:53 중복 분봉 수정본으로 실제 정지 후 재기동

- 최종 release 빌드 성공(18m 24s). 실행파일 47,929,344 B, SHA256 `d95f4e6f5033d2cbb4b2bb07f9ca6ba4935f86543ff49c5e70d938b04056ae57`. 동일 최적화 프로파일/공유 target 유지.
- 11:52:56 ctl graceful stop 완료. `resident-6ef5b05ea8944536a371fc8be515f882.json`: CLOSED/DECISION, 1,434 analysis cuts, 8,910 current marks, runtime/projection error null, confirmed financial prefix, queue/pending boundaries 0, wallet 유지, open campaigns 0, Entries epoch 1. 첫 정상 복구 이후 새 분봉 처리는 v2 chunk/seal을 포함한 원본 Tape에서 확인했다(v1만 읽으면 큰 결정의 BAR를 놓친다).
- stop 이후 기존 현재 SQLite owner는 anchor 1836, body 13,743 B, campaigns 0, KILL_ENTRIES epoch 1이었다. map 등 비경제 원장 tail chain 3373을 현재 position anchor로 대체하지 않는다.
- 기존 dc008 실행파일은 본 작업의 임시 복원 파일로만 옮기고 새 d95f4 실행파일을 canonical 경로에 적용했다. 11:53:09 ctl start(PID 6572), report 예정 `resident-20261009-analysis-resume-5.json`. 11:53:22 status에서 cwd 소유·ledger lease 점유·프로세스 가동을 확인했다. 아직 종료하지 않은 실행의 CLOSED report가 있다고 기록하지 않는다. 복구 이후 새 분봉 지속 처리 확인은 진행 중이다.


### 최종 실제 재기동 이후 새 분봉·현재가·상태 확인

- 수정본 d95f4 실행에서 TapeSeq 454770: 11:59:07.558815 KST Finished, confirmed through 1791514740000000(11:59:00). 원래 holdout/admission/Tape 경로의 실제 기록이다.
- 복구 이후 TapeSeq 455368: CORE5 전체 분봉 boundary 1791514800000000(12:00:00), decision 1791514808231246(12:00:08.231246). v2 chunk 455366에 BTC·ETH·SOL·XRP·BNB의 실제 BAR(open 1791514740000000)가 있고 마지막 seal에서 cut을 확정했다. 복구 이전 cut/heartbeat만으로 새 분석을 주장하지 않는다.
- 같은 관측의 새 public mark TapeSeq 455688, receipt 1791514849303531(12:00:49.303531). 복구 직후 반복 REST row의 correction 오류로 종료되지 않고 이후 분봉·현재가를 계속 소비했다.
- 12:01:41 status: PID 6572, uptime 8m32s, repository cwd 소유, ledger lease 점유. canonical 실행파일 hash d95f4 재확인. health gen 11830, runtime as_of 1791514872107123, heartbeat 1791514887202995, RUNTIME READY/Entries epoch 1, CONTROL_INBOX READABLE, LEDGER_QUEUE 0. WAL READY/TRUNCATED, attempts 2/failed attempts 0, wal_alarm false, wal_degraded false. ctl durable authority 출력은 여전히 미확인이므로 해제/동기화로 해석하지 않는다.
- 본 작업의 만료된 복원 실행파일 2개와 최종 읽기 전용 진단 소스/exe/PDB 3개를 정확한 검증 경로로 제거했다: 110,773,903 B. 작업 전체 임시물 제거 **24개, 파일 크기 합계 425,629,955 B**. 현재 실행파일과 그에 대응하는 PDB, 단일 공유 target의 필요한 산출물, 운영 원장/Tape/lifecycle evidence는 보존했다. 다른 세션/프로젝트 자료·기존 research 변경을 보존했다. commit/push/의존성 설치 없음.
