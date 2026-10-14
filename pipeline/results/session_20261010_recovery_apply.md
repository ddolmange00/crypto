# 2026-10-10 복구 수정 운영 적용 — Z5 확보·인계 실패·새 genesis

## 목표

대표님 지시(A안): 상주 건강·Z5 확인 → 10-09 복구 마무리 변경 커밋 → 운영 적용(정지·release·기동·첫 checkpoint·재기동 확인).
대표님 추가 지시(16:4x): 섀도우는 검증용, 과한 섀도우 전용 작업은 하지 않는다.

## 수행

- 커밋 `fcf22aed`(75파일: rust/crypto-runtime·shadow·store, PLAN.md, 10-08/10-09 결과 문서). `cargo check -p crypto-runtime --features live --all-targets` PASS(test dead_code 경고 1). research `timeframes.py`·GPTfeedback·0916 묶음 등 다른 작업물은 제외.
- 정지 전 실측: 10-09 11:51 release가 keepalive(`crypto-native-keepalive`, 5분, `lifecycle/autotrade_enabled` 있을 때만)로 10-10 11:56 재기동돼 가동 중. 24h 보고서: CLOSED·2,875 cut·campaign 0·Tape 봉인 P0Pressure 63/171·`authority_mode=Entries`.
- Z5(원장·체크포인트, 3 GiB): 3,215,710,242 B 사용, 여유 5.5 MB. 새 코드의 인계 checkpoint는 Z5 잔여를 파일 상한으로 쓰고 보류 시 `legacy handoff checkpoint deferred; no market effects admitted`로 실패(`position_run/checkpoint.rs`) → 적용 차단 요인.
- `maintain --once --dry-run`의 refused 38건(1.44 GB)은 체크포인트가 아니라 Tape(store h) — `\\?\` 확장 경로가 store 위치 패턴과 불일치하는 정비 결함(Z2 여유 충분, 미수정).
- 15:40 `ctl bot stop --backend native` 정상 종료(StopFile, prefix 확정, 미확정 행 0). `archive plan-checkpoints`(stopped writer 필요)로 packed 사본+basis가 있는 원본 14개(1,212,460,976 B, basis·current 아님, grace 경과) 인증 → 삭제 없이 Z5 밖으로 이동(tagged SHA = SHA-256("crypto.v3.KernelStateArtifact.v1"‖0x00‖bytes)·크기 대조). 이동 후 plan rc=0(원본 부재 14·packed로 인증), `maintain --plan` clean, Z5 여유 1.218 GB.
- release 빌드(jobs=2) 18m57s, sha256 앞 16자 `35e6894b3133cb35`.
- 16:03 기동: 인계 checkpoint 저장 `position-analysis/8023d2e0…` 11,530,250 B(원장 seq 5899, 경보선 8 MiB 초과). 이전 바이너리는 10-08 이후 분석 정지(`ANALYSIS_RECOVERY_PENDING`) 상태였고 새 바이너리가 10-08 낮부터 분석을 따라잡아 16:27 호가 READY 회복.
- 16:40 `ctl bot restart` → **복구 실패**: `kernel input snapshot: market capability differs from decision owner`.

## 재기동 실패 원인(확정)

- `Kernel::restore_current_positions`(`kernel/position_resume.rs`)가 `self.state = state`로 DecisionState 전체(capability 포함)를 현재 포지션 owner(position_resume, 경계 seq 4816)로 교체하고, 레인 시장 입력 cursor는 10-08 분석 checkpoint(seq 1454) 값으로 남긴다.
- 원장 Capability 사건 접기: ORDERBOOK_L2 5심볼 = 레인 READY(@1454) vs owner RECOVERING(@4816·@5898). 레인 `apply_capability`는 non-Ready만 반영하므로 인계 뒤 동기화가 없으면 쌍이 깨진 채 캡처된다. 실행 중엔 검증이 없어 첫 실행은 정상, 복원 검증(`kernel/input_snapshot.rs:95`)에서 거절.
- 공통 복구는 최신 state checkpoint(5899)를 고르므로 그 계보는 그대로 재개 불가.
- 기존 시험 `current_positions_and_original_analysis_resume_together`는 양쪽 capability가 같은 fixture라 미검출.
- 인계 경로는 legacy 원장에서만 1회 실행되므로 새 genesis 뒤에는 운영에서 도달하지 않는다. 대표님 지시(섀도우 과잉 작업 금지)에 따라 코드 수정 없이 결함으로 기록.

## 새 genesis

- 대표님 승인(1안). 상태를 `data/runtime_v3_archive/v58_20261010a/`로 이동(삭제 0, README): ledger·checkpoints(원본 14개 합침, manifest)·tape·readmodel, 봉인 Tape 보관 tier(`data/archive/RAW_ROLLING/h` 90 parts + `_manifest/h.json` → `archive_tier/`), 봉인 Tape(`data/lake/tape` 93파일 → `lake_tape/`). 공용 `data/archive/retention_log.jsonl`은 그대로(h 행 65개가 보관본을 가리킴).
- 이번 genesis에서 새로 드러난 이동 대상: 이전 genesis(10-07·10-08) 때는 운영 봉인 성공이 0이라 봉인 Tape가 없었다. 봉인 Tape가 남아 있으면 `empty ledger has an existing Tape` → (archive tier만 옮기면) `archive manifest precedes its original Tape publication`.
- 운영 실수: 16:54 기동이 실패한 뒤 운영 의사가 ON으로 남아 keepalive가 16:56에 재기동 → 그 프로세스가 보관 파일을 잡아 이동 1회 거부. 이후 매 시도 전에 의사 OFF.
- 17:05 기동: 초기 checkpoint 26,736,640 B(standalone) → basis 색인 → public-market-loop. 10-06부터 따라잡기(레이크 10-05까지, 이후 REST), 17:45 ORDERBOOK_L2 5/5 READY로 실시간 도달. 데스크 surface는 `GENERATION_REGRESSION`(전 축 UNAVAILABLE) → `crypto_surface.py --teardown/--ensure` 후 READY.
- 17:45 `ctl bot restart` → **두 번째 복구 실패**: `consumed seed cannot reconstruct its original tail again`(`live/recorder/inputs/catchup.rs`). 계보의 체크포인트가 genesis 초기본 하나뿐(주기 저장은 따라잡기 중 보류, 첫 예정 18:05 이후)인데, 그 초기본에서 복원하면 "결정 없음·확정 cursor == seed"라 seed 꼬리 재구성 분기를 타고, 복원된 입력에는 이미 따라잡기 증명이 있어 거절된다. genesis 뒤 첫 주기 checkpoint 전에 죽으면 재개 불가라는 좁은 구간 결함 — 섀도우 과잉 작업 금지 지시에 따라 미수정·기록. 계보는 `v58_20261010b/`로 이동(README).
- 17:49 새 genesis 재기동 + surface 재시작. 실시간 도달 뒤 첫 주기 checkpoint(1시간 주기, `checkpoint_every_us = 3600000000`)를 기준으로 재기동 확인 예정.

## 실행한 검증

- 위 cargo check, release build, `maintain --plan`(정지 전·이동 후·genesis 전 clean), `archive plan-checkpoints` 2회, 원장·Tape 읽기 전용 관측. 새 단위 시험은 추가하지 않음.

## 남은 위험

- (기록 예정) 새 genesis의 실시간 도달·주기 checkpoint·재기동 공통 복구 결과.
- 인계 경로 capability 동기화 결함(위) — legacy 원장 인계 시에만 도달.
- genesis 초기 checkpoint만 있을 때 재개 불가(위) — 첫 주기 checkpoint 전 장애 시 새 genesis 필요.
- 새 genesis 때 옮겨야 하는 것이 늘었다: 원장·checkpoints·tape·readmodel + `data/lake/tape`(봉인 Tape) + `data/archive/RAW_ROLLING/h`·`_manifest/h.json`. 기동 실패 뒤에는 운영 의사 파일이 남아 keepalive가 5분마다 재시도하므로 의사 OFF 먼저.
- Tape 정비 `\\?\` 경로 패턴 불일치로 source removal 거절(Z2).
- checkpoint 보존 정책(최근 48)과 Z5 상한 3 GiB 모순(83 MB × 48 ≈ 4 GB), 원본 retirement는 `archive retire-checkpoints`(명시 승인 digest) 경로가 있으나 미사용.
- Tape 봉인 P0Pressure 거절 비율(10-09~10 실행 37%).
- commit/push·실주문·킬 해제·비밀/의존성 변경 없음.

## 18:0x~19:1x 인수인계 뒤 재기동 확인과 원인 수정 (Claude 세션 8aa4b6e5, crypto-77에서 인계)

담당: 대표님이 Codex 세션 종료 후 이 세션에 이어서 맡김. 같은 시각 crypto-77 세션도 같은 적용을 진행 중이었고, 협의 후 crypto-77은 손을 뗐다(19:0x). 이 문서는 이 세션이 이어서 고친다.

### 운영 관측 (17:49 genesis 계보 `a122dda6…`)
- 18:05 실시간 도달(판단 나이 16초). 18:48:44 첫 주기 checkpoint `f9191de5…` 27,327,474 B(genesis 초기본 26,736,640 B). 크기 경보선 8 MiB 초과는 계속.
- 18:48:56 `ctl bot stop`(StopFile·CLOSED·checkpoint 오류 없음) → release 재빌드는 메모리 부족으로 Claude Code가 셸을 종료해 산출물이 바뀌지 않았다(바이너리 그대로 `35e6894b…`, 재빌드는 미실행).
- 19:03 재기동 1(기존 바이너리): **성공**. legacy position_run 경로로 들어가 인계 checkpoint `position-analysis/4600249e…`(27,251,810 B, 원장 seq 2309)를 쓰고 약 100초 만에 실시간(판단 나이 2초).
- 19:05 재기동 2: **실패** `kernel input snapshot: market capability differs from decision owner`(16:40과 같은 증상). 즉시 `ctl bot stop`으로 운영 의사 OFF, lease 해제 확인. **19:06부터 상주 정지 중.**

### 정정
- 위 "인계 경로는 legacy 원장에서만 1회 실행되므로 새 genesis 뒤에는 운영에서 도달하지 않는다"는 틀렸다. 새 genesis의 상주 정규 checkpoint는 `position-analysis/` 밑이 아니라서 `try_resume_positions`가 **새 genesis 뒤 첫 재기동마다** legacy position_run 경로를 탄다(19:03 실측). 17:45 실패도 이 경로였다.

### 원인과 수정 (작업 트리, 미커밋)
1. **17:45 "consumed seed cannot reconstruct its original tail again"**: position_run 재기동이 checkpoint에서 복원한 진행 중 startup proof(genesis 초기본·따라잡기 중 capture)를 무시하고 두 번째 proof를 무조건 arm했다. 공통 복구(`RecoveryDecisionRun::new`)처럼 활성 proof를 재사용하도록 `arm_restart_catchup`(position_run.rs)로 분리. 시험 `position_restart_reuses_the_active_startup_proof_of_its_checkpoint` — 수정 끄면 실패(`finished startup proof lacks authenticated confirmed rearm tail`), 켜면 통과.
2. **19:05·16:40 "market capability differs from decision owner"**: `position_resume` 행은 accounting boundary 때만 갱신된다. 이번 계보는 boundary seq 507(17:55:24, 따라잡기 중, capability 전부 RECOVERING)이 마지막이었고, 분석 checkpoint는 seq 2308(18:48:44, 레인 READY)이다. `Kernel::restore_current_positions`가 `self.state = state`로 capability까지 53분 전 값으로 바꿔 레인 cursor와 어긋난 쌍이 인계 checkpoint(2309)에 들어갔다. 수정: capability는 분석 owner 값을 유지(`kernel/position_resume.rs`). 근거: capability는 매 step `market::record_states`가 레인 cursor와 맞추고 capture마다 `input_snapshot`이 그 쌍을 검증하는 시장 관측 상태다. 회계 요약(`build_summary`)에 들지 않는다. boundary 뒤 effect·P0 행(AuthorityChanged·PackageActivation·HumanOverride 포함)이 있으면 `read_current_positions`가 `PositionResumeSuffix`로 거절하므로 포지션·주문·킬 상태는 이 수정으로 바뀌지 않는다(킬 우회 경로 없음 확인). 검증기(`input_snapshot.rs:95`)는 그대로 둔다. 시험 `current_positions_and_original_analysis_resume_together`에 position 행만 BTC ORDERBOOK_L2 RECOVERING인 분기 추가 — 수정 끄면 실패(`left: {(BTC, OrderbookL2): Recovering} right: {}`), 켜면 통과.
3. **Tape 정비 source removal 상시 거절**: 상주는 repo root를 canonicalize(`\\?\C:\…`)해 seal job source를 기록하고 `maintain --once`는 `std::path::absolute`(`C:\…`)로 비교해 `Path::starts_with`가 prefix 성분에서 항상 불일치했다(10-07~10 정비 로그 refused 3·15건, Z2 축소 0). `archive::validate_source_locations`가 양쪽을 같은 표기로 바꿔 비교. 시험 `source_location_check_accepts_verbatim_and_plain_spellings_of_one_path`(다른 위치·다른 드라이브는 계속 거절).
4. 부수: 지난 작업의 `with_p0_yield_limit` dead_code 허용 범위 수정(seal.rs).

### 실행한 검증
- `cargo test -p crypto-runtime --features live --lib restart_tests` 10 passed. `--test maintain_plan source_location` 1 passed. 수정 1·2는 끈 상태에서 실패를 확인했다.
- `cargo clippy -p crypto-runtime --features live --all-targets -D warnings`: 이번 변경 외 기존 항목으로 실패 — `try_resume_positions` 인자 9개(fcf22aed), `kernel_fixture` 모듈 중복 로드, `control/tests/mod.rs` unwrap. 미수정.
- 운영 바이너리는 아직 수정 전(`35e6894b…`). release 재빌드·배포 미실행.

### 현재 계보는 수정 바이너리로도 재개 불가
- 공통 복구는 항상 최신 full checkpoint를 고른다(`resident/command.rs` checkpoints().rev()). 최신인 2309(인계본)에 이미 어긋난 쌍이 저장돼 있어 같은 검증에서 거절된다. 2308로 되돌리는 선택 옵션은 없다.
- 길: (가) 새 genesis(이동 목록 위 §새 genesis와 같음, 승인 필요) (나) 최신 checkpoint가 복원 검증에서 거절되면 직전 checkpoint로 내려가는 복구 코드 추가(증상 은폐 위험이 있어 설계 판단 필요).

### Z5 runway
- checkpoint 1개 26.7~27.3 MB(새 계보), 이전 계보 최대 83 MB. 1시간 주기·자동 퇴역 없음(`archive retire-checkpoints`는 정지 writer + 승인 digest 필요). 3 GB 상한까지 약 36~110시간. 차면 주기 checkpoint가 `PHYSICAL_CHECKPOINT_BYTE_BUDGET`으로 보류되고 재기동은 오래된 checkpoint에서 긴 따라잡기를 한다. 보존 정책(최근 48 + 일 1 × 30일)이 상한과 모순 — 대표님 결정 필요.

## 19:4x~20:4x 수정본 운영 확인 (대표님 승인: 재빌드 + 새 genesis, 이어서 genesis 1회 추가 승인)

### 20:03 genesis (release `639a2ba0…`, 보관 `v58_20261010d`)
- 17:49 계보는 `v58_20261010c`로 이동(봉인 Tape·RAW_ROLLING/h 포함, README).
- 20:14 실시간. **20:14 재기동 1 = genesis 초기 checkpoint에서 재개 성공**(17:45 실패 조건, 수정 1 운영 확인). 인계 checkpoint `f5541ec1…` 395,080 B.
- 20:16 재기동 2(공통 복구): owner-restoration·tape suffix 통과(**수정 2 capability 운영 확인**) → market-reconciliation에서 `rollup sink: buffer root/policy/source/cutoff differs`.
- 원인(수정 3): position_run이 `capture_id = resident-<기동 시각>`, 공통 경로는 `resident-<run_key>`. 인계 checkpoint의 sink 버퍼에 다른 capture가 저장돼 무조건 거절. `build_capture_id`로 두 경로 통일.

### 20:37 genesis (release `3929570a…`, 보관 예정 `v58_20261010e`)
- 20:38 실시간. 20:39 재기동 1 성공(인계 checkpoint `2957febb…`, 20:40 실시간).
- 20:41 재기동 2(공통 복구): owner-restoration·tape suffix 통과(observed_cuts 18·applied_suffix_rows 74) → publication-history에서 `lake file …binance_um-BTC-bars_1m-63f00461…/part-000000.arrows disagrees with its manifest record: duplicate publication identity differs`. 20:42 의사 OFF.
- 원인: 같은 계보(capture `resident-a122dda6…`) 안에서 fresh 실행(20:38:33 job `0d53cfe8…`, 내용 sha `bc0b14be…`)과 position_run(20:40:17 job `63f00461…`, `7f49ed8e…`)이 같은 창(BTC bars_1m 10-06 17:00)을 서로 다른 수신 시각으로 두 번 발행했다. position_run은 공통 경로의 publication history 대조(`PublicationHistory::load_for_capture` → `begin_market_reconciliation`) 없이 sink를 새로 열고, 재사용한 따라잡기 proof로 이미 발행된 창을 다시 발행한다. 수정 3 전에는 capture가 달라 이력 필터가 이를 가렸다(데이터 중복은 그대로 남음).
- 판단: position_run은 Codex 설계상 **옛 운영 원장의 1회 이전**용이다(`session_20261009_restart_repair.md`: 옛 저장소는 최초 1회 인증된 checkpoint의 position section만 읽고, `position-analysis/` 봉인 뒤 재시작은 공통 복구). 새 genesis의 초기 checkpoint는 이미 포지션·분석을 함께 담은 full state인데 `position-analysis/` 밖에 써서 매 계보 첫 재기동이 이전 경로로 빠졌다. 네 번째로 position_run에 공통 경로 기능을 덧붙이지 않고(평행 복구 경로 금지), **genesis 초기 checkpoint를 `position-analysis/` 이름공간에 쓴다**(`resident/command.rs`). 이 이름공간이 재기동을 공통 복구로 보내고(`try_resume_positions`) anchored Tape reader를 고른다(`recovery/full_state.rs`). 공통 복구는 초기 checkpoint의 활성 proof를 재사용한다(`RecoveryDecisionRun::new`의 `is_catchup_active`).
- 수정 1~3은 legacy 이전 경로용으로 유지한다.

### 확인 범위(정직하게)
- 운영 확인: 수정 1(초기 checkpoint 재개)·수정 2(capability)·수정 3까지 tape suffix 재생 통과.
- 미확인: 이 바이너리로 만든 깨끗한 계보에서 공통 복구의 publication-history·market-reconciliation·실시간 복귀. 다음 genesis가 이를 확인한다.

## 22:1x~23:0x 공통 복구 경로 끝까지 확인 (대표님: 필요한 만큼 반복해 끝까지 검증)

### 22:11 genesis (release `dc7762dc…`, 보관 `v58_20261010f`) — 초기 checkpoint가 `position-analysis/`에 저장됨
- 22:13 재기동 1이 **처음으로 공통 복구 경로**로 들어가 owner·tape suffix·publication-history·market-reconciliation을 통과하고 시장 루프에 진입한 뒤 `RecorderEnded`로 FAILED: `historical publication evidence unavailable: stream=mark_1m symbol=BTC open=1791244740000000 … window=[1791244800000000,…)`.
- 원인(수정 5): 재사용한 startup proof는 seed-tail 재구성 분(10-06 08:59, seed − 1분)부터 다시 받는데, 발행 이력 창 시작은 sink 버퍼만 보고(초기 checkpoint는 버퍼 없음) seed(09:00)로 떨어졌다. `RecorderRecovery::required_publication_start`가 활성 proof의 `start`도 포함하도록 수정. 시험: `assert_restart_cycle` 두 사례에 단언 추가 — 수정 끄면 2건 실패, 켜면 통과.
- 22:34 수정본(`3b284c11…`) 기동 → publication-history에서 `duplicate publication identity differs`(`binance_um-BTC-bars_1m-3430cdb5…`). 원인(수정 6): 레이크는 10-06 08:59 원본을 이미 가진다(BTC·ETH·SOL·XRP·BNB bars_1m·mark_1m 각 1행, revision 0, available 09:00:00.25 — 10-06 historical ingest). genesis는 발행 이력 없이 sink를 열어 seed-tail 분을 새 원본으로 staging에 또 발행했고(매 genesis 반복, 수신 시각만 다름), 이력 창이 09:00부터였을 때는 드러나지 않았다. genesis가 `[seed−1분이 속한 시, seed)` 레이크 발행 이력을 sink에 붙여(`reconcile_publications`) seed-tail 분은 `AlreadyPublished`, seed 이후는 이 계보의 새 발행으로 처리하도록 수정(`resident/command.rs`).

### 22:58 genesis (release `dcdbf184…`) — 현재 가동 계보
- 22:58:58 genesis → 23:00:36 실시간.
- 23:00 재기동 1(공통 복구, checkpoint 1, observed_cuts 8·applied_suffix_rows 74) → 23:02:13 실시간.
- 23:02 재기동 2(공통 복구, checkpoint 1, observed_cuts 16·applied_suffix_rows 148) → 23:03:42 실시간(판단 나이 0초).
- genesis → 재기동 → 재기동 사슬이 처음으로 끝까지 통과했다. 두 재기동 모두 genesis 초기 checkpoint에서 복구했다. 주기 checkpoint(버퍼 있음·proof 완료)에서의 재기동은 첫 주기 checkpoint(약 23:59) 뒤에 확인한다.

### 23:58~03:0x 주기 checkpoint에서 재기동 — 열린 결함
- 주기 checkpoint `b59063f1…` 19,687,399 B, 원장 seq 2420, **capture 00:02:25**(23:02:26 재기동이 주기 기준점을 다시 잡음).
- 00:02 재기동(공통 복구) → 인계 뒤 따라잡기 arm에서 FAILED. 진단 값 추가본으로 02:2x·02:5x 재현(계보 유지, 결정적):
  - `start=1791644520000000 seed=1791244800000000 boundary=1791644580000000 last=Some(1791644532463451) reconstruction=false tails=[BTC..BNB = 1791644460000000]`
  - `native recovery cursor completed_steps=7462 applied_cuts=0 write_ahead_cuts=11`
- 해석: kernel tail = 마지막으로 반영된 1분봉의 **close**(00:01 → 00:00 봉까지 반영). 입력 커서는 00:02:12 분석 step(boundary 00:02)을 지나 00:03. 그 step의 barrier `present_mask`는 비어 있었다 — 00:01 봉(5심볼 KLINE_1M closed)은 00:02:08에 REST로 수신됐지만 그 step에 들지 않았다. 마스크: 23:59·00:00 5/5, 00:01 BTC·ETH, 00:02 없음 → REST 분봉은 자주 한 step 늦게(late) 들어간다. 즉 `tail = confirmed − 1분`은 운영 중 정상 상태이고 checkpoint에도 그대로 담긴다. 따라잡기 arm(`session/catchup.rs`, 02ba37c1부터 존재)은 `tail == confirmed`만 받는다. 19:03 재기동 통과는 그 순간 지연이 없었던 우연이다.
- 일반 REST 폴링은 최근 2행(`one_minute_limit = 2`)만 받아 재기동 뒤 지난 분을 다시 받지 않는다.
- 다음 확인: checkpoint의 pending/source prefix에 00:01 봉이 있는지(있으면 arm이 pending으로 덮인 지연 분을 허용하도록 고침, 없으면 수신→pending 사이 보관 손실을 먼저 고침).
- 상주: 00:04부터 정지(진단 재현 기동 2회는 실패 즉시 의사 OFF).

### 03:3x~04:4x 지연 분 수용 수정과 끝까지 확인
- 재현 값(진단본): checkpoint 2420의 pending에 5심볼 00:01 봉(open 00:01, close 00:02, 수신 00:02:08)이 그대로 있고 source prefix `bar_through = 00:02`. 손실이 아니라 arm 검사만 과잉 엄격이었다.
- 수정 7: `DecisionInputs::accepts_native_tails` — kernel tail이 커서보다 뒤이면, `(tail, start]`의 모든 분이 같은 원본 identity(digest)로 pending에서 다음 step을 기다릴 때만 허용(seed-tail 재구성·tail이 커서보다 앞·두 분 이상 구멍·수신 전 시각·심볼 누락은 계속 거절). live arm(`session/catchup.rs`), position 이전 경로(`position_run.rs`), 복구의 admission marker 재생(`checkpoint/recovery/minute_admission.rs`, 04:00 2차 실패 `minute admission consumer differs from actual CORE5 native history tail`)이 같은 규칙을 쓴다. 시험 `native_tail_one_step_behind_is_accepted_only_when_the_minute_waits_in_pending`.
- 수정 8: 시장 단계 발행 상한(`read_resident_market_ceiling`)이 심볼별 tail이 다르면 거절하던 것을 가장 뒤처진 tail로 바꿈(앞선 심볼의 행은 이력 대조에서 AlreadyPublished).
- 진단 보강(유지): arm 거절 메시지에 start·seed·boundary·last·tails·pending 봉·prefix 값, 복구 뒤 `native recovery cursor completed_steps/applied_cuts/write_ahead_cuts/tails` 진행 줄.

### 운영 확인 (release `adda26ce…`, 22:58 genesis 계보)
| 시각 | 복구 원점 | 결과 |
|---|---|---|
| 03:49 | 주기 checkpoint 2420(지연 상태 포함) | 3시간 45분 따라잡기 후 03:54 실시간 |
| 04:26 | 따라잡기 arm 직후 checkpoint 2421 | applied_cuts 328·write_ahead 186 복구, 04:32 실시간 |
| 04:32 | checkpoint 2528 | 04:36 실시간 |
| 04:36 | checkpoint 2562 | 04:39 실시간, 가동 유지 |

앞선 23:00·23:02(초기 checkpoint)까지 포함해 genesis → 재기동 6회가 모두 실시간 복귀. 현재 상주 가동 중(판단 나이 0초).

### 실행한 검증(최종 코드)
- `cargo test -p crypto-runtime --features live --lib` 133 passed. `--test maintain_plan source_location` 1 passed. 수정 1·2·5는 끈 상태에서 실패 확인.
- 기존 실패(HEAD에서도 동일, 이번 변경과 무관): `tests/funnel.rs` 2건(7일 재생 closed 0), `tests/golden_decision_tape.rs` 2건(결정 해시), `tests/maintain_plan.rs` 4건(행 z·ab 추가 후 기대값 미갱신 3건 — 10-07 데스크 작업 때 내가 남긴 것, stalled 1건). clippy `-D warnings` 기존 항목(`try_resume_positions` 인자 9개 등). 통합시험 전체는 메모리 부족으로 시스템이 중단해 `kernel_book_partial` 이후 미실행.

### 남은 위험
- Z5: checkpoint 1개 19~27 MB, 1시간 주기 + 재기동마다 추가, 자동 퇴역 없음(승인 digest 필요). 3 GB 상한까지 수십 시간 단위 — 보존 정책 결정 필요.
- 이번 세션 새 genesis 4회(20:03·20:37·22:11·22:58), 이전 계보 4개를 `v58_20261010c`~`f`로 보관(삭제 0, README). 그 계보들의 lake staging job은 `data/lake/_staging`에 남아 maintain TTL이 정리.
- 커밋 안 함(작업 트리 12파일).

### 마무리 확인(04:45~05:00)
- 04:45:09 의도적 정지 → 04:51 재기동 7회째 실시간 복귀(checkpoint 2577, applied_cuts 345·write_ahead 66). 노린 창(REST 수신 ~:08 → step 사이, 0.05~4초)은 이번엔 step이 04:45:08.27에 먼저 돌아 맞추지 못했다. 간접 근거: 04:26 복구가 checkpoint 뒤 분석 cut을 포함한 WAL 186개를 pending 대조(`prepare_wal_adoption`)로 채택했다 = anchored 모드에서도 checkpoint 뒤 원시 수신이 pending으로 재구성된다. 그 창의 미반영 봉도 같은 경로로 pending에 들어가 수정 7이 덮는다고 추론 — **운영 미확인**.
- 수정 8(시장 상한 = 최소 tail)은 추론만: `core.rs` `apply_input_observed_before`는 상한을 넘는 mark kline을 보류가 아니라 **거절**한다. 이전엔 tail이 다르면 무조건 실패였고 이제는 그런 mark가 들어올 때만 실패하므로 나빠지지 않았지만 완전한 해결은 아니다(심볼별 상한이 근본 해법).
- 수정 3(Tape source removal) 첫 실제 삭제: grace 1일(`DEFAULT_SOURCE_REMOVAL_GRACE_MS = DAY_MS`) → 10-12 05:07 정기 `maintain --once`. 그 뒤 재기동 1회로 봉인 Tape 읽기 확인 필요.
- 작업 트리에는 진단 메시지 상한(pending 봉 20개+개수)과 혼합 tail 시험이 더 있다. 운영 바이너리(`adda26ce…`)와의 차이는 거절 메시지 형식뿐 — 다음 빌드 때 반영.
- 정리: 내 시험 빌드 증분 캐시 `rust/target/debug/incremental` 11 GB 삭제(Z11 26.62 → 15.51 GB, 아직 상한 8 GB 초과 — `debug/deps` 12 GB). 메모리 부족으로 고아가 된 내 통합시험 프로세스 트리(PID 27816) 종료. 다른 세션(stockbot) 프로세스는 건드리지 않음.
- 현재 저장: Z2 435 MB(4.7%), Z5 189 MB(6.1%).

## 05:1x~06:1x 체크포인트 자동 퇴역 (대표님 승인 "ㄱㄱ")
- 근거: 복구는 항상 원장의 최신 full checkpoint 하나만 읽는다(`resident/command.rs`). 증거는 원장·Tape. 이전 정책(최근 48 + 일 1 × 30일 + 월 1 영구)은 복구에 쓰이지 않는 파일을 쌓아 Z5 3 GB를 수십 시간 만에 채우는 구조였다.
- 구현:
  - `crypto-store/src/checkpoint/superseded.rs`: 지정 디렉터리 바로 아래 `<64hex>.cpipc` 중 keep에 없는 파일을 `retired.jsonl`에 fsync로 먼저 기록한 뒤 삭제. 다른 이름·하위 디렉터리(`original/`)·`.packed`는 건드리지 않음. keep이 비면 거절, `..` 경로 거절, 저널 16 MiB 상한.
  - 상주(`resident/services.rs`): 체크포인트 commit 확인(`acknowledge_checkpoint`) 직후 최신 2개 + basis(기동 때 bind한 standalone)만 남기고 `checkpoints/`·`checkpoints/position-analysis/`의 나머지를 퇴역. 실패하면 파일을 남기고 보고서 `retirement_error`에 기록(상주는 계속). 보고서에 `retained/retired/retired_bytes`.
  - 오프라인 `archive plan-checkpoints`는 저널에 있는 퇴역 파일을 계획 입력에서 뺀다.
  - 정책: `storage_policy.toml` b행·ARCHITECTURE §3-2 b행·저장 계층 표(월 체크포인트 보관 삭제). `maintain --plan` clean.
- 시험: store `only_superseded_checkpoint_files_are_journaled_then_removed`, runtime `committed_checkpoints_keep_the_latest_two_and_their_basis`. crypto-runtime lib 134 passed, crypto-store lib 30 passed.
- 운영(release `b5752955…`): 06:07 기동 → 기동 checkpoint commit 직후 `retired superseded files=6 bytes=151,620,101 kept=3`(212 MB → 93 MB). 06:12 재기동 → 최신(seq 2754)에서 복구, 실시간 복귀, 다시 1개 퇴역. 체크포인트 디렉터리 93 MB(파일 3개)로 고정, Z5 95 MB(3.1%).
- 주의: 실행 중인 상주가 `crypto-runtime.exe`를 잠가 release 링크가 실패한다(06:00 os error 5) → release 빌드 전 상주 정지.


## 10-12 옛 계보 보관본 체크포인트 정리
- 대상: `data/runtime_v3_archive/*/checkpoints/` 및 `position-analysis/`의 `<64hex>.cpipc`(상주 자동 정리와 같은 범위). 14개 계보 126개 파일, 9,277,100,174 B.
- 순서: 계보별 `checkpoints/retired.jsonl`에 먼저 기록(reason `SUPERSEDED_LINEAGE_ARCHIVE`, fsync) → 삭제 → README에 한 줄 덧붙임.
- 남긴 것: 원장, tape·lake_tape·archive_tier·readmodel, `checkpoints/original`, `*.packed`, 매니페스트.
- 결과: 보관 폴더 15.5GB → 5.9GB. `maintain --plan`의 미분류 바이트 75.27GB → 65.99GB. 운영 계보(`data/runtime_v3`)는 손대지 않았고 상주 정상.
- 손대지 않은 것: Arm A `data/auto_trade_runtime`(쓰는 코드가 남아 있음, LG0 선행 조건 미충족), 보관본 Tape 약 5GB(삭제 승인 없음).
- 10-12 Arm A LG1 일부: `data/backups/learning_pre_compaction_20260903_135617.sqlite3`(342,413,312 B + 빈 WAL 0 B·shm 32,768 B, sha256 = 본 파일 f28442fffdb54ae123e690603c9e33f1d62ea5ce63a35c26b26c8ade69e6c610, 2026-09-03 압축 전 백업, 원본 `learning.sqlite3` 존재) 삭제. ARCH LG1 GARBAGE 목록 항목.
- Arm A 나머지는 보류: `ollama_desk_brief.sqlite3` 8.3GB는 빈 페이지 1개뿐인 실데이터(desk_evidence 11,597행)이고 `scripts/ops/crypto_desk.py`가 읽는다. `runtime.sqlite3` 등은 증가 0이며 정석 경로는 LG7(Parquet 봉인 뒤 원본 제거). C: 여유 16%로 LG1·LG2 시점(10%) 전.
