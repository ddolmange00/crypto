# 섀도우 복구·뼈대 후속 구현 — 2026-10-08

## 2026-10-09 종료 지시 후 마감 — 정상 운영 미완료

대표님이 진행 중인 작업을 마치고 커밋한 뒤 종료하도록 지시했다. 이번 마감은 복구 이력 정리의 누락 연결·운영 빌드·한 번의 재개 확인으로 제한한다. 나머지 뼈대 인수나 추가 개선을 새로 시작하지 않는다.

- **실제 재개 결과:** 10/8 23:41:10 KST `ctl bot start --backend native --for 2h`로 원래 RunKey의 PID38960을 시작했다. 공개 시장 루프까지 진입했으나 신규 판단은 없었고, trade catch-up을 기다렸다. 원장 seq1520의 상태 파일은 10,250,766B다. 원래 chain ordinal1475·DecisionHash `8c4fb327…d06f9b`는 유지됐다. 새 genesis·kill 해제·거래 원장 수정은 하지 않았다.
- **정지 결과:** `ctl bot stop`은 강제 종료 없이 완료됐다. 다만 최종 보고는 `StopFile`, `phase=FAILED`, `confirmed_phase=Market`이며 마지막 상태 저장이 `checkpoint limit: file bytes`로 실패했다. 프로세스 종료 성공을 정상 저장·정상 운영 성공으로 해석하지 않는다. 보고 원본=`data/runtime_v3/lifecycle/resident-d97f9b45f2a94e6cab7724b8b1487a0c.json`.
- **정정:** 23:38 실제 census는 W0였고 기동 자체가 grace까지 차단된 상태는 아니었다. 이전의 기동 불가 설명은 잘못이었다. 문제는 이후 저장 여유다. 정지 후 dry-run은 Z5 `3,211,436,474 / 3,221,225,472B`, 남은 `9,788,998B`를 측정했다.
- **마지막 수정:** `replay/driver/history/snapshot.rs`의 owned 복원에서 원본 identity·bar prefix·pending 검증을 모두 통과한 뒤 기존 current revision retention을 적용한다. 새 판단 전에 필요한 복구 저장에서도 과거 revision을 계속 보유하던 누락 연결을 수정했다. 일반 borrowed replay·원장·원본 파일은 변경하지 않는다.
- **확인:** 기존 `kernel_stream_history`에서 원래 bar prefix로 누적 revision 상태를 재구성해 복원하고, 즉시 재저장한 owner와 이후 미래 판단/chain이 기존 current owner와 동일함을 확인했다. 최종 5 PASS, 시험 19.37s, 빌드 포함 38.649s. 최초 시험 코드는 `KernelConfig.map` 필드명을 잘못 사용해 compile 실패했고 `policies.map`으로 고친 뒤 통과했다. manual safety와 해당 diff whitespace 검사도 통과했다. 배포 빌드는 exit0/789.199s로 완료됐다. 실행파일은 10/9 00:22:12 KST, 46,356,992B, SHA256 `0ab6777adfc2c06590e5e310c784d6a28fe8a605fd21816500347299c8cbb833`다.
- **마지막 운영 확인:** 새 release로 00:23:03 KST `ctl bot start --backend native --for 2m`를 한 번 실행했다(PID43596). 원래 seq1520을 복원해 공개 시장 루프까지 진입했으나 **53.074398초에 `RecorderEnded`·FAILED/Market**, 같은 `checkpoint limit: file bytes`로 종료됐다. 새 상태 저장0·새 판단0이며 원장seq1520, chain1475, 원래 DecisionHash는 그대로다. 따라서 이력 축약 연결의 격리 검증 성공은 현재 저장 여유에서의 운영 성공을 뜻하지 않는다. 완성된 새 파일의 실제 크기는 측정하지 못했다. 보고=`data/runtime_v3/lifecycle/resident-35a0b2f4106e4f5fa7f931c29e873e3e.json`, 요약=`restore_retention_resume_result.json`.
- **최종 운영 상태:** 실패 종료 뒤 `ctl bot stop`으로 기동 의사를 해제했고 00:24:56 KST `ctl bot status`는 미가동·ledger lease 해제를 확인했다. 마지막 실행의 native authority는 Entries/epoch1이었고 종료 뒤 ctl의 durable authority 표시는 미확인이다. 이를 해제나 동기화로 해석하지 않는다. 대표님 종료 지시 이후 추가 수정·재시도·원본 제거는 하지 않는다.
- **커밋/재료 범위:** 이번 복구 작업의 Rust·Desk·operator/COLD 경로와 관련 검증·기록을 함께 보존한다. 별도 연구 코드와 기존 미추적 연구/설계 자료는 커밋에 섞지 않는다. 실행파일은 공용 `rust/target` 하나를 사용했고 추가 build tree는 없다. 이번 마감의 운영 원본 삭제와 수동 회수는 0B다. 소유 확인된 Rust fixture는 scope 종료로 자동 정리되며 byte는 미측정이다. 기존 자동 승인 검토가 `blocked by policy`로 거절한 네 pytest fixture 518,895B는 재시도 없이 보존한다. 근거 로그는 인계 자료로 기존 task scratch에 남긴다.
- **남은 상태:** 현재 데이터 따라잡기·정상 종료/재개·운영 봉인·장기 인수는 완료되지 않았다. 14개 원본 제거의 기존 승인은 10/9 13:50:07.911 KST 이후 같은 파일 집합을 재검증하는 범위로 남는다. seq1520으로 원장이 진행했으므로 예전 seq1519 계획 digest를 현재 값이라고 재사용하지 않는다. 이번 마감에서는 제거를 실행하지 않는다.

## 23:10 후속 — 최초 Tape 조립·buffer/시장 복구 중단 경계

**23:32 실행파일·원본 대사 마감:** release exit0/**837.346s**, `rust/target/release/crypto-runtime.exe` **23:27:23 KST·46,356,480B**, SHA256 **`7f1eabba66f952a8683015f2bbee4ec961a096b1e4ddae911c60c3f97b6d920f`**. 새 실행파일의 실제 `archive plan-checkpoints`는 exit0/**11.892s**이고 기존 승인 digest·정확한14개 집합/bytes·grace·RunKey/seq1519/DecisionHash가 동일했다. 원본8파일의 path/bytes/SHA도22:39 및 실행 전후와 같았다. 최초 비교 스크립트는 파일값 외의 예전 `changed/measured_at` 메타데이터까지 같은지 검사해 실패했으며, 실제 파일 pin 집합을 비교한 후 동일을 확인했다. 계획/보호·소스 기준은 완화하지 않았다. 운영 취소/제거/재가동0이다. 최종 `ctl`(23:32)은 미가동·ledger lease 해제·native authority 미확인으로 앞선 관측과 같다. artifact=`tape_open_interrupt_release_{build.log,result.json}`, `tape_open_interrupt_native_plan{.json,.stderr.log,_result.json,_comparison.json}`, `tape_open_interrupt_source_pins_{before,after}.json`. 아래 빌드중 문장은 각 시점의 이력이다.

상주 `ledger-and-store-attachment`에서 전체 원본을 읽는 경로와, Tape가 CP 뒤로 증가했을 때 저장 buffer의 원래 prefix를 다시 인증하는 경로에 기존 bootstrap stop probe를 연결했다. 이는 아래22:32에 추적한 두 구체 경계의 구현이며, 전체 bootstrap120초·운영 재가동 인수를 완료한 것은 아니다. 기존5초 stop-file polling을 재사용하며 새 watcher/loop·상한 완화·원장 변경은 없다.

- Store/Tape 최초 조립은 기존 archive/ingest lease·정확한 전체 prefix·닫힌 원본 증명을 그대로 검증한다. IPC IO와 schema/batch/행, 닫힌 원본 SHA, sealed Parquet SHA/batch/행에서 중단을 확인한다. decoder가 중단 오류를 torn tail 또는 짧은 정상 EOF로 오인하지 않도록 reader 거절을 고정한다. 성공한 writer에는 startup probe를 남기지 않아 후발 stop이 기존 정상 종료 쓰기를 취소하지 않는다.
- 상주 command의 최초 Tape 행, cold 복구 Tape 범위와 publication lineage 판독에도 controlled locked reader를 연결했다. 시장 복구는 아홉 buffer family의 대사와 core/selector/transport 준비 뒤 마지막 중단 확인까지 성공한 후보만 함께 채택한다. snapshot/wire/hash/보존·실행 권한은 바꾸지 않았다.
- 최초 runtime 시험에서 일회성 중단 probe22가 성공 반환으로 흘러가는 오류를 재현했다. `for row in records`가 필요한 prefix 직후의 다음 행을 먼저 요청하고 본문에서 `break`하여 그 결과 오류를 버렸다. 저장된 끝 순번을 조건으로 `while`에서 필요한 행만 요청하고 EOF/행 오류를 반드시 확인하도록 수정했다. 이는 public 읽기 제어의 경계 결함이며, 실제 상주의 latched stop은 후속 검사에서도 계속 거절하므로 과거120초 강제 종료의 단독 원인이라고 주장하지 않는다.

**격리 검증:** 실제 IPC/봉인/아카이브 Tape **62 PASS/43.37s**. 성공 경로에서 관측한 모든 중단 경계에 각각 일회성 오류를 넣어 짧은 성공 prefix0·원본 bytes/seq/ingest highwater 보존·writer lease 해제·후속 정상 복원을 확인했다. 위 결함 수정 후 runtime lib **120 PASS/6.24s**, Store census **28 PASS/5.58s**, 실제 decision session/cold/시장 복구 **86 PASS/186.15s**, resident bootstrap **12 PASS/7.06s·기존 대규모 seed1 ignored**. 9종 nonempty buffer의 중단 원자성과 실제 CORE5 원장·미게시6행·시장 복구 owner 폐기/재조립을 포함한다. 새 저장 버퍼 시험의 최초 실패는 `tape_open_interrupt_native_tests.log`, 수정 후는 `_native_tests_v2.log`이며 삭제하지 않았다.

변경 소유: `crypto-store/checkpoint/read_control.rs`, `retention/durable.rs`, `tape/{reader,writer,sealed/cursor}.rs`; `crypto-runtime/live/recorder/{sink,sink/restore,checkpoint/recovery/market,resident/command}.rs`; 기존 Tape/Store snapshot/market shutdown 시험. `verify_native_recovery`에는 선택적인 읽기 전용 Tape 중단 계측을 추가했으며, writer·transport를 열지 않고 원본 physical bytes와 원장/source pin을 전후 대사한다. 이 진단은 아직 새 빌드/실측 전이다. 공용 해시 회귀·clippy·release도 현재 진행 중이며 최종 결과는 아래에 이어 기록한다.

**23:13 검사·실제 RO 계측:** 공용 checkpoint20/0.69s·retention42/0.47s·audit4/0.03s PASS, Store clippy7.36s·runtime live lib/bin/example/통합 target clippy26.82s PASS, production/진단10경로 manual safety PASS 및 diff whitespace exit0. 새 debug 진단 build3.95s PASS(MSVC `.lib/.exp` 안내만 있음). 실제 원본 seq1519·RunKey/chain ordinal1475·DecisionHash를 먼저 확인하고, 동일5초 후 중단을 Tape record reader에 주입했다. **요청5,000ms→오류 반환5,073ms(추가73ms)**, 짧은 성공 prefix 반환0이며 실제 `RAW_ROLLING/h/year=2026/month=10/part-1.parquet` 읽기에서 거절했다. Tape12파일/41,866,832B 및 DB/WAL/config/genesis/origin/holdout/policy/ARCH8파일의 bytes/SHA 전후 불변이다. **writer/transport0·operating writes0**이며 파일 목록 탐색/원본 owner 복원/Store attach/전체 bootstrap 정지 시간을 이73ms에 포함하지 않는다. 전체 진단 wall32.263s, source owner17,204ms, exit0/23:12:57 KST. `native_tape_read_interruption{.json,.stderr.log,_result.json}`, 검사 로그 접두사=`tape_open_interrupt_`. 현재 **release 빌드 중**이다.

23:11 `ctl` 실측은 native 미가동·원장 lease 해제·native durable authority 미확인, Arm A KILL_FLATTEN epoch103이다. authority 미확인을 해제로 해석하지 않는다. 운영 승인14개·원본1,212,460,976B·계획 `6af173db…a18f41`·**10/9 13:50:07.911 KST** grace는 그대로다. 이번 작업은 운영 원본 제거·취소·재가동을 실행하지 않았다. 최초 파일 목록/catalog 탐색·저장 census·owner 내부 동기 계산/단일 OS IO, 실제 전체120초/2h/5일·장기 owner/RSS/저장 plateau·COLD/Desk 인수는 계속 열린 상태다.

**장기 owner 경계의 추가 구체화:** 기존 원본 CP의 인증된21:27 census와 같은 config를 계산한 결과 H1 봉은 BTC/ETH/SOL27,194·XRP27,193·BNB4,642개, 현 cap65,536개다. 최소 추가 여유38,342봉은 **이 개별 H1 개수 상한**만의 값이며 다른 owner·zone/member·snapshot/저장 상한이나 실제 가동 가능 기간을 보장하지 않는다. `OwnedSeries::append`와 runtime `append_minute`는 cap 도달 시 `rebase required`로 거절하고, 원천 봉/ATR/run·누적 swing 반응을 오래된 순서대로 잘라내는 경로는 이번에 추가하지 않았다. 후속은 절대 인덱스/원본 prefix·Wilder 경계 상태·현재 zone/member 및 campaign 참조를 보존하는 전환과, 전환 전후 미래 전체 판단·물리 cold 복원의 동일성이다. 현재 revision 축약의 성공을 전체 RSS plateau로 확장하지 않는다. artifact=`original_map_capacity_summary.json`(원래 census/config SHA 포함).

**재료 정리:** 새 Rust TempDir fixture는 정상 scope 종료로 정리된다(회수 byte 별도 미측정). 공용 `rust/target` 하나만 사용했다.23:15 크기는11,858,188,619 논리 bytes이며 현재 열린 인수에서 다시 쓰는 캐시는 유지한다.23:32 scratch85,150,742B, 앞서 자동 승인 검토가 `blocked by policy`로 거절한 네 pytest fixture156파일/518,895B는 그대로다(추가 사유 없음). 해당 경로 삭제를 다른 도구로 재시도하지 않았고 수동 회수0B다. 소유/크기 재확인=`tape_open_interrupt_cleanup_inventory.json`. 운영 원본14개는 이 임시물 정리와 별도이며 기존 승인과grace를 유지한다.

## 22:25 후속 — 중단된 체크포인트 정리의 취소·재승인 경로

**22:39 실행파일·실제 원본 대사 마감:** release 빌드 exit0/**867.260s**, `rust/target/release/crypto-runtime.exe` **22:37:11 KST·46,336,000B**, SHA256 **`6ee8597ddd7c481b49e038f14adeafcbd403b41ca36346e623d69a6df272b62f`**. 최종 취소 CLI help도 확인했다. 새 실행파일의 `archive plan-checkpoints`는 exit0/**12.626s**로 실제 원본을 인증했고, 승인 계획 **`6af173db434432d35169e9a91605dcd416690e6ac53539abd706c6d9c5a18f41`**·후보14개(원장seq2,1318~1322,1358~1360,1403~1407)·원본1,212,460,976B·grace **1791521407911ms**가 동일했다. 취소 이력 필드는 absent이며 RunKey/seq1519/DecisionHash도 동일하다. DB/WAL/config/genesis/origin/현재CP/catalog/retention log의8개 bytes/SHA 전후 불변. 원본 제거·운영 취소·새 native 가동은0이다. RO 계획의 `removal_authorized=false`는 이 명령이 권한을 부여하지 않는다는 계약이며, 대표님의16:58 명시 승인을 다시 요구한다는 뜻이 아니다. 승인14개는 grace 후 원본 재검증으로 실행한다. artifact=`checkpoint_cancel_release_{build.log,result.json}`, `checkpoint_cancel_native_plan{.json,.stderr.log,_result.json,_comparison.json}`, `checkpoint_cancel_{source_pins_before,audit_pins_before,source_pins_after}.json`. 아래22:25 빌드중 문장은 그 시각의 기록이다.

**추가 결함:** 승인 배치가 `Prepared` 도중 멈춘 뒤 대상 중 하나가 현재/월 SOR/basis로 보호되면, 기존 실행기는 재개를 거부한다. 동시에 다른 미완료 배치는 새 계획의 실행을 막으므로 정비가 계속 막힐 수 있었다. 기존 원본 제거 보호를 유지하면서, 해당 준비를 명시적으로 취소하고 새로 검토한 계획으로 이어가는 경로를 구현했다. **운영의 승인14개 계획에는 취소를 실행하지 않았다.**

- `archive cancel-checkpoint-retirement --approved-plan <digest> --reason <text>`는 기존 원장·archive writer lease 안에서 원래 RunKey·승인 원장 prefix·첫 준비의 전체 파일 집합을 확인한다. 새 원본 제거0B이며 기존 원장·catalog·포인터를 수정하지 않는다. 취소는 기존 감사 로그의 `CheckpointRetirementCancelled` 한 행이고 bytes 전후/회수는 모두0이다.
- 제거 직후 완료 기록 전에 중단됐다면, **전체 준비가 완료된 배치에 한해** 검증된 packed+basis와 준비 당시 물리 SHA를 대조하고 누락된 `SourceRemoved`를 먼저 복원한다. 부분 준비 중 발생한 파일 소실은 승인된 제거로 추정하지 않는다. 이미 전부 완료된 계획은 취소로 다시 이름 붙이지 않는다. 준비·완료·취소의 순서/중복은 전체 배치 단위로 검증한다.
- 재시도는 기록을 더 쓰지 않고 최초 취소 사유를 반환한다. 취소된 승인은 이후 보호 조건이 풀려도 재사용할 수 없다. 다음 계획은 마지막 동일 RunKey 취소 cursor를 digest에 포함하므로 파일·원장이 그대로여도 새 승인이 필요하다. 취소 이력이 없으면 해당 필드를 wire/digest에서 생략해 기존 승인값을 유지한다. torn suffix는 RO 계획에 반영하거나 수정하지 않으며, 기존 writer가 검증된 prefix 뒤의 미확정 부분만 복구한다.
- 취소의 fsync도 native P3 ACK가 아니다(`native_p3_commit_verified=false`). 기존 R11→Tape→P3 경로가 같은 typed proof와 cursor를 소비하며, kill/캠페인/주문 권한을 부여하지 않는다. 취소 사유512B는 초기 metadata 자원 상한이며 초과/공백/제어문자를 잘라 저장하지 않고 거부한다.

**실행 검증:** 실제 Store 생산자의 준비 중·전체 준비 뒤·unlink 뒤·완료 기록 뒤 중단, 새 보호 대상, 누락/변조 사본, 미인증 prefix, 로그 예산, 취소 후 재개/재승인, 잘못된 journal 전이는 **10 PASS/0.50s**다. 기존 checkpoint **20 PASS/0.77s**, retention **42 PASS/0.50s**, audit **4 PASS/0.03s**. 상주 명령 통합은 **12 PASS/8.06s·기존 대규모 seed1건 ignored**이며, 기존 승인 digest 보존·파일/원장 동일·writer 잠금/공간 가드·취소 후 다른 digest를 확인했다. 통합 시험의 부분 준비는 명시적인 격리 fixture이고 Store 시험에서 실제 생산자 중단을 검증했다. 취소 기록의 실제 Tape/P3/물리 CP 복원·재생은 기존 사례와 함께 **4 PASS/0.14s**, DecisionHash·권한·중복 ACK 계약 동일이다. 최초 통합 실행은 fixture 잠금 파일 이중 생성으로1실패했고, 기존 fixture 잠금 파일을 보존해 재사용한 뒤 위 결과를 얻었다.

store clippy **PASS/6.34s**, runtime live lib/bin/두 통합 target clippy **PASS/24.71s**, production15경로 manual safety PASS. 로그=`checkpoint_cancel_{check,store_tests_v2,store_regression,store_clippy,native_tests,native_tests_v2,runtime_clippy,safety}.log`. 취소 CLI 도움말을 실제 취소 권한에 맞춘 후 bin clippy와 release 빌드를 시작했다. **22:25 시점 release 빌드 중이며 현재 가동 증거가 아니다.**

변경 소유: `crypto-store/retention/{log,checkpoint_audit,audit}.rs`, `checkpoint/retirement/{cancellation,journal,journal/state,validation}.rs`와 기존 export; `crypto-runtime`의 resident command `{checkpoint_cancellation,checkpoint_retention,checkpoint_retirement}` 및 기존 archive CLI; crate-local 중단 시험과 `resident_bootstrap/checkpoint_retention`, `kernel_retention_audit`, 공용 격리 준비 fixture. 별도 runtime/스케줄러·의존성·운영 journal 파일을 추가하지 않았다. 최종 CLI 도움말 교정 후 bin clippy도 **PASS/8.15s**, 해당 경로의 diff whitespace 검사 exit0이다.

**종료 지연의 다음 구체 경계(22:32 코드 추적, 실행 인수 아님):** 상주 `command.rs`의 `ledger-and-store-attachment`→`StoreRollupSink::open_with_archive`→`TapeWriter::open_with_archive_admission/open_composed`→`TapeReader::scan_closed_sources`는 전체 원본 연속성/ingest lease를 동기 판독한다. 현재 행 observer는 `ingest.observe`이며 bootstrap stop probe를 받지 않는다. 같은 probe를 이 원래 조립 경로의 파일·batch·행·닫힌 원본 hash 경계까지 전달하고, 중단 시 writer를 반환하지 않는 격리 검증이 필요하다. 또한 `begin_market_reconciliation`→`prepare_checkpoint_buffers`→`validate_buffer_tape`는 Tape가 CP 뒤로 증가한 경우 원래 CP prefix까지 재인증하며 현재 이 루프에도 probe가 없다. Tape가 늘지 않았을 때는 저장된 prefix 비교로 끝나는 분기이므로 항상 전체 재스캔한다고 해석하지 않는다. 이 두 원인 후보를 복구 읽기 완료 시험으로 대신하지 않는다. 초기 저장소 census와 owner 내부 계산/단일 OS IO도 전체120초 인수의 남은 범위다.

**운영/잔여:** 22:20 전후 ctl 실측은 native 미가동·원장 lease 해제, native durable authority는 ctl에서 미확인이다(21:05 인증 복원의 KILL_ENTRIES epoch1과 구별). 승인14개/1,212,460,976B·계획 `6af173db…a18f41`와 **10/9 13:50:07.911 KST** grace는 유지한다. release 뒤 원본 계획을 RO 재대조한다. 일별 자동 보존·전체 owner/RSS/저장 plateau·전체 bootstrap120초·실제2h/5일·COLD/Desk 인수는 계속 남는다. 지도 코드는 추가로 읽었지만 변경하지 않았다: `ZoneState::core/evaluate_join/update_on_bar_close`가 옛 swing 구성원을 미래 병합/반응에 사용하고, `OwnedSeries` 복원은 전체 원천 봉으로 ATR bit/인덱스를 검증한다. 카드 lookback을 이 owner들의 TTL로 적용하면 현재 정본 의미가 달라진다. 후속 축약은 원본 이력·절대 인덱스·Wilder 경계 상태·활성 참조를 함께 보존하고 미래 전체 전이로 비교해야 한다.

## 21:31 후속 — 게시 읽기 중단 release 완성, 원본 지도 owner 보유량 실측

**게시 읽기 중단 수정의 실행파일 반영을 마쳤다. 운영 재가동이나 뼈대 전체 완료는 아니다.** `ctl` 경로의 `rust/target/release/crypto-runtime.exe`는 **21:23:41 KST**, **46,284,800B**, SHA256 **`9d306e932ec992f9373a0d705466582fa065493b20ba1aa039d5f901f625918e`**다. 빌드 exit0/**894.749s**(MSVC `.lib/.exp` 안내1건). 아래20:09 release 및21:05 빌드중 기록은 그 시각의 이력이다. `publication_interrupt_release_{build.log,result.json}`에 기록했다.

### 실제 원본의 남은 보유량

기존 `measure_native_map_retention`에 구역 상태/생산자·시간봉별 봉 수/JSON 크기·naked POC 수를 추가했다. 기존 원장 writer lease를 공유 모드로 유지하므로 writer/체크포인트 회수와 겹치지 않는다. 원본 CP seq1519를 같은 native decoder로 인증하고 각 owner를 복원→현재 revision 보존→재복원하며, 현재 facts digest 및 복원 snapshot 동일을 확인한다. 원천 데이터의 JSON 사본은 저장하지 않고 직렬화 byte 수만 계산한다.

**21:27:34 exit0, wall122.140s(내부121.996s), CORE5 모두 동일 복원.** 원장 DB/WAL·resident config·genesis/origin·원본 CP의 실제 SHA/크기 전후 불변. seq1519·DecisionHash `8c4fb327…f9b`도 이전과 동일하다. 이는 정지시킨 원본의 component census이며 운영 종료 지연/RSS/전체 복구/장기 plateau 수치가 아니다.

| 원본 CP의 지도 owner 합계 | 실측 |
|---|---:|
| 보유 원천 봉(H1/H4/D1/W1/MO1) | 147,315 |
| 원천 봉 배열 JSON | 40,644,900B |
| 전체 구역 | 14,385 |
| 살아 있는 구역 | 2,082 |
| 해체된 구역 | 12,303 |
| 살아 있는 전체 구성원 | 22,819 |
| 살아 있는 SwingPivot 구역 | 1,940 |
| 현재 SwingPivot revision의 reaction/touch 항목 | 22,601 / 18,657 |
| 미충족 naked POC 구성원/인증된 watch | 107 |

해체 구역은 VolumeProfile6,662·NakedPoc3,616·PeriodLevel2,025개이며 SwingPivot 해체는 이 표본에서0개다. 기존 revision 보존 계측 **707,785→14,385개**, stream DTO JSON **887,468,214→75,818,053B**도 재확인했다. 이 JSON 감소를 전체 프로세스 RSS나 실제 운영 CP 크기 감소로 바꾸어 표시하지 않는다.

다음 보존 수정의 근거/완료 조건:

1. `stream/series.rs::append`는 모든 봉/ATR/인덱스를 축적한다. `stream/series/snapshot.rs::restore_series`는 전체 원래 봉으로 Wilder recurrence의 모든 float bit를 대사한다. 단순 tail 절단/ATR 재seed는 허용하지 않는다. 절대 인덱스·gap·연속 계산 상태와 원본 prefix 인증, 현재 pivot/held 참조를 함께 보존하는 경계를 먼저 구현해야 한다.
2. `cluster.rs::apply_retirement`는 해체 표시 뒤 배열/ID 색인/마지막 revision을 유지한다. 해체 구역의 종결 기록을 축약할 때 현재/활성 pin과 발급 ID 충돌 검사, borrowed 전체 역사 조회의 계약을 지킨다. 현재 카드 소비자 `members.rs::read_parent_revisions`는 살아 있는 구성원의 부모를 읽으므로 **12,303개 해체 구역이 현재 진입 판단을 직접 좌우한다고 주장하지 않는다**.
3. 해체 구역만 줄여도 살아 있는 스윙의 구성원·touch/reaction과 원천 봉이 계속 남는다. 이들을 임의 TTL로 없애면 grade/geometry/반응 의미가 달라질 수 있다. 생산자→카드/캠페인 pin 소비와 원본 복원의 동일성을 함께 검증해야 한다. naked watch는 snapshot에서 구성원과 일대일 대사했고 이번 실측은107개지만, 이 한 점을 장기 상한/증가 정지의 증거로 쓰지 않는다.

artifacts=`map_owner_census{.jsonl,.stderr.log,_result.json,_totals.json,_source_pins_before.json,_source_pins_after.json}`. diagnostic build **PASS/10.12s**, clippy `-D warnings` **PASS/1.07s**. 최종 production/진단10경로 manual safety invariant PASS(`publication_interrupt_safety_final.log`). 새 동작 fixture를 가장한 운영 데이터 복사·봇 기동·원장 쓰기는 없었다. 추가 fixture 디렉터리는 만들지 않았고 기존 scratch 삭제 거절도 우회하지 않았다.

21:35 마감 확인: `ctl`은 native 미가동·ledger lease 해제, Arm A KILL_FLATTEN epoch103 및 native durable authority 미확인을 보고했다. 이 미확인을 킬 해제로 해석하지 않는다. 앞선 인증 복원 표본의 KILL_ENTRIES epoch1과 현재 가동 관측은 구분한다. 이번 소유 build/test/진단 프로세스는 모두 종료했다. 단일 target14,029파일/12,064,894,168B, 작업 scratch1,076파일/84,983,316B, link/error0, C:여유197,931,610,112B였다(`publication_interrupt_resource_census.json`; 파일 논리 크기 합계이며 allocated disk/RSS 아님). 추가 수동 회수0B이며 공용 target은 후속 빌드와 ctl 실행파일에 재사용한다. 기존 pytest fixture4개 정리는 앞선 자동 승인 검토의 `blocked by policy` 거절로 수행하지 않았다(구체 사유 미제공). 결과/계획 diff 공백 검사는 exit0, commit/push는 하지 않았다.

**잔여 운영 조건은 그대로다.** 승인된14개 원본만10/9 13:50:07.911 KST 이후 재검증하여 처리한다. 같은 genesis의 P3 ACK/재개·봉인·정지/재개, 전체 bootstrap120초 stop·실제2h DurationElapsed·5일 soak, 장기 owner/RSS/저장 plateau, 외부 COLD 전체 판독, Desk/F05·I45/I46/I39/I37은 계속 열린 상태다. 새 전략·수익성 완료로 올리지 않는다.

## 21:05 후속 — 게시 이력 읽기의 중단 연결과 실제 원본 재검증

기존 bootstrap의 `publication-history` 단계는 전체 CP/Tape 복원이 끝난 뒤에도 호출자 stop probe 없이 lake/완료 staging을 읽었다. 원본 읽기에 연결한 같은 `CheckpointReadControl`을 이 단계에도 전달했다. 파일·manifest 항목·bounded Parquet batch·행·staging job/Arrow 행 경계에서 확인하며, 원본 해시 및 Arrow 물리 읽기도 `ControlledReader`로 감싼다. 중단된 후보는 반환하지 않고 완성된 `PublicationHistory`에는 probe를 남기지 않는다. 원본 SHA/논리 hash/EOF·row/file/job/byte 예산·holdout·원본 capture 범위는 유지한다. 별도 스레드나 실행 경로를 만들지 않았다.

- 변경: `crypto-store`의 checkpoint control 가시성, `lake/publication.rs`, `lake/part/publication.rs`, `lake/publication/staging.rs`, `lake/staged_rows.rs`; 상주 `resident/command.rs`의 기존 복구 단계 연결. 새 경계 시험은 `tests/lake/publication/read_control.rs`다.
- 실제 Parquet+Arrow fixture의 성공 경로에서 관측한 모든 probe 경계에 각각 중단을 주입했다. 부분 성공 반환0·원본 bytes 불변·후속 정상 읽기 동일, 완성된 proof의 후발 stop 독립성을 확인했다. 최종 lake **65 PASS/2.36s**; runtime 실제 Store/재게시/정합 census **28 PASS/3.85s**. runtime28건 뒤 manifest의 제외 항목에도 probe를 확인하도록 루프를 보강했으며, 최종 store65건·clippy·진단 빌드가 이 보강을 포함한다.
- store lib/lake clippy **PASS/6.46s**, runtime live lib/example/census clippy **PASS/21.04s**, production/진단8경로 manual safety invariant PASS. 새 debug 진단 build **PASS/80s**(MSVC `.lib/.exp` 안내 외 오류0). 로그 접두사=`publication_interrupt_`.
- `verify_native_recovery`를 확장해 원래 guarded recorder 복원 직후 동일 capture/lineage/window/예산으로 실제 게시 자료를 RO 판독했다. **21:05:25 exit0, wall186.347s**. 원본 owner15,224ms, Tape 범위32,949ms, recorder132,897ms, 게시 자료4,623ms. seq1519/ordinal1475/DecisionHash·RunKey, 완료cut3,058·pending2·WAL0·열린 캠페인0·KILL_ENTRIES epoch1은 동일했다. 게시 proof에 유지된 trade 행1,190개이며 **누락 행을 coverage 완료 증거로 취급하지 않는다**.
- DB/WAL/config/genesis/origin/holdout/policy/ARCH source pin 전후 불변, writer/transport 시작0·operating writes0. artifact=`native_publication_recovery{.json,.stderr.log,_result.json}`. 이 표본은 debug의 원본 복원/positive publication 판독이며 Store attach·시장 reconciliation·실제 resume·COLD replica/전체120초 stop 인수가 아니다.
- 21:09 `ctl`은 native 미가동·ledger lease 해제를 확인했다. 이번 변경의 release 빌드를 단일 `rust/target`, offline/locked/-j1로 시작했고21:23에 완료했다(위 파일 SHA 참조). 운영 데이터를 이동·삭제하거나 재가동하지 않았다.

단일 OS IO/Parquet decode/manifest JSON decode/owner 내부 동기 계산까지 선점하는 구현은 아니다. 전체 bootstrap 정지 지연과 장기 owner/RSS/저장 plateau는 여전히 실제 인수가 필요하다. 아래 승인14개/grace 및2h·5일·외부 COLD·Desk/전략 준비의 열린 조건을 유지한다.

## 20:38 후속 — 실제 원본 전체 복원 성공, COLD 종료 보고서의 신원 연결 보강

**이번에 확인한 결과:** 기존 seq1519 원장·원본 seed/aux·공동 체크포인트·전체 Tape를 운영 writer 없이 복원했다. `VERIFIED_READ_ONLY`, exit0. 원래 RunKey `a122dda6…56dd`, fingerprint `7b71d2fb…0b8`, DecisionHash `8c4fb327…6f9b`, physical tail1519/chain ordinal1475가 일치했다. 완료cut3,058·checkpoint pending2·미적용 WAL0·열린 캠페인0, 인증된 Store buffer와 시장 정합 대기 상태를 복원했다. native authority는 **KILL_ENTRIES epoch1**이다(`summary.mode=Entries`; `crypto-domain::authority::KillMode`의 직렬화/신규 위험 차단 계약). 이전 `ctl`의 AuthorityChanged 부재는 계속 미확인 표시이며, 이번 인증 복원 결과를 현재 봇이 실행 중이라는 뜻으로 읽지 않는다.

### 원본 복원 경로와 실행 증거

- `PreparedResident::read_original`은 기존 origin/genesis/seed/aux를 같은 resident 준비 경로로 읽는다. 누락 시 현재 lake나 새 genesis로 전환하지 않는다. `ResidentConfig::checkpoint_limits`를 공개해 진단과 상주가 동일 한도를 사용한다.
- 새 `scripts/diagnostics/verify_native_recovery.rs`는 기존 ledger/Tape/archive의 공유 OS lease, caller가 고정한 RunKey/CP digest/원장 tail/chain을 검사하고 동일 `recover_recorder_guarded_observed`를 호출한다. `LedgerReader`의 RO WAL 읽기이며 writer·수집기·runtime loop를 만들지 않는다. source config/원본 descriptor/genesis/holdout/policy/ARCH/DB/WAL 해시와 원장 tail을 전후 대사한다. SQLite SHM index 바이트 불변은 주장하지 않는다.
- 실제 debug 진단은 **20:28:12 종료, wall184.722s**, 내부 총184,293ms였다. 원본 owner15,394ms, Tape 범위32,704ms, recorder 복원136,010ms(artifact49,124ms·owner7,902ms·Tape/원장 suffix78,110ms)다. 적용할 suffix row0, 관측cut3,058이다. **debug 단회 진단 시간이며 운영 release의 성능/120초 stop SLA나 장기 RSS plateau가 아니다.** 실행 중 확인한 RSS 최대 관측치는853,311,488B였고 종료 직전 전체 peak는 수집하지 않았다.
- 기존20:09 release의 `cold-source-pins`도 exit0: Tape **1~180,587**, 종료된 segment12개, prefix `df557fd98470c53b1ff19cf0de4d04884316ccdc783a29cc4fe0eefc89a84e4a`. pin 파일16개/41,886,957B다. 이 파일 집합은 전체 CP/basis/원장을 담은 COLD bundle이 아니다.
- artifact: `pipeline/scratch/20261008_framework_repair/native_original_recovery{.json,.stderr.log,_result.json}` 및 `native_original_tape_pins{.json,.stderr.log}`. 복원 JSON SHA256=`93676c0fbeea655c34a5c6d2205c0c9f1d8fc407544df2af31aa439acc63eb1b`.
- 원장 DB/WAL/resident config SHA는 기존 `d05af1a7…29ef` / `06aa440b…b27` / `3929f814…7e08` 그대로다. 원본 삭제·새 genesis·킬 해제·운영 기동/재기동은 하지 않았다. 보호/체결의 양성 인수를 이번 열린 캠페인0 표본으로 대신하지 않는다.

재실행 명령(RO):
```powershell
rust/target/debug/examples/verify_native_recovery.exe C:/Users/ddolm/orca/crypto config/v3/resident.toml 1519 cc6b2ec3bf7d0499ceddc5057c9e726dc09d195520d5de102d2ba7134e0f58db a122dda611a7a8f78a618588a7c7ef4aeba66450f41d95b03edc62236dba56dd 1519 1475 8c4fb3272e5d0b4d0243b01eb6a6c5304bdcc81373d5cdd2aed48aca41d06f9b
```

### 추가로 발견해 고친 COLD 게시 결함

기존 `publish_native_cold_bundle`는 `read_closure`에서2h 보고서의 RunKey/완료 조건만 확인한 뒤 그 보고서를 버렸다. 그 뒤 읽은 현재 원장 tail/CP와 보고서의 마지막 신원을 대사하지 않아 과거 같은 RunKey의 성공 보고서를 다른 상태의 게시 근거로 쓸 수 있었다. 실제 운영에서 잘못 게시됐다는 증거는 발견하지 않았으며, 아래는 코드 경로와 격리 재현으로 확인한 결함이다.

- `native_closure.validate_closed_report`는 native 실제 종료 표기 `CLOSED`/`Closed`만 받는다. 기간·cut·CP write 수의 정수 계약과 기존2h `DurationElapsed`·Tape 작업 종료/오류 없음 조건을 유지한다.
- 새 `validate_closed_ledger`는 **목적지 생성 전** 보고서의 마지막 CP file/관측 시각·write 수, DecisionHash, 경제 chain ordinal/head·확정 prefix와 현재 원장 tail/CP를 묶는다. same-chain 새 CP, 이후 WAL 효과, 실행 창 밖 CP·시각 불일치·미확정 queue·writer 오류·필수 완료 근거 누락을 거절한다. `sqlite_snapshot.read_ledger`는 CP/tail의 원래 available_at을 추가로 반환한다.
- 이 대사는 SQL 행 비교이며 native DecisionHash 재계산/전체 COLD 판독을 대신하지 않는다. 과거 보고서의 누락 필드를 추정해 채우지 않는다. 현재 실제11분 `StopFile` 보고서는2h 조건에 맞지 않으므로 COLD 전체 게시를 실행하지 않았다. 기존 보고서/원본 파일을 변경하지 않았다.

### 검증·실패 기록·배포 구분

- `cargo check ... --features live --example verify_native_recovery --test resident_bootstrap` PASS/23.45s. 동일 example debug build PASS/3.99s, 관련 example/fixture clippy `-D warnings` PASS/16.86s.
- 기존 실제 original→CP/Tape→absent-origin COLD fixture에 RO API의 정상 신원·origin/genesis/seed/aux 누락·사전 stop 거절을 추가했다. **1 PASS/5.17s**. 첫 test 명령은 모듈 접두사를 빠뜨린 exact filter로0건 실행됐으므로 통과 증거에서 제외했다. 올바른 전체 이름으로 다시 실행했다.
- COLD publisher/SQLite **16 PASS/0.67s**. 새 시험에서 같은 chain의 다른 CP, WAL-only 새 효과, 잘못된 종료 phase/시각·미확정 상태를 거절하고 실제 원본 bytes를 보존했다. 이후 `writer_failure` 누락도 거절하도록 보강한 최종 표적 **1 PASS/0.25s**. 초기 실패2회는 fixture의 이미 존재하는 parent 생성과 ASCII `b` bytes/hex 문자열 혼동이었고 fixture만 교정했다. 제품 거절 조건은 완화하지 않았다.
- 변경 production/진단5경로 manual safety invariant PASS. 로그=`native_original_recovery_{check.log,test.log,test_v2.log,build.log,clippy.log,safety.log}`, `native_cold_report_binding_{tests.log,tests_v2.log,tests_v3.log,final.log}`. 운영 stores를 시험 대상으로 쓰지 않았다.
- 운영 release는 **20:09의46,217,728B/SHA `dace532fc0e0a32e25d26fcb98b4db793c5101fea83a3db613be3277d9c2bf44` 그대로**다. 이번 API/진단은 debug 빌드이며 생산 복원 알고리즘을 별도 구현하지 않았다. Python 게시 보강은 소스 반영이다. 새 release 배포/가동이나 COLD 사본 발행으로 기록하지 않는다.
- 이번 생성 pytest fixture4개는 총156파일/**518,895B**, reparse0·workspace 내부 경로를 확인했다. 이4개만 정리하는 native PowerShell `Remove-Item -LiteralPath ... -Recurse`도 자동 승인 검토가 **`blocked by policy`로 거절**했다(구체 사유 미제공). 우회하지 않아 추가 회수0B이며 기존 거절 scratch도 그대로다. 목록=`native_cold_report_fixture_inventory.json`; 진단/실패 로그는 보존했다.

20:42 최종 확인: `git diff --check` exit0(CRLF 안내만), 마지막 Python 변경의 safety invariant PASS. `ctl`은 native 미가동·writer lease 해제를 재확인했다. 단일target14,000파일/11,884,516,495B, 작업scratch1,052파일/84,942,971B, reparse0, C:여유200,023,351,296B였다. 이는 읽기 전용 재고이며 운영 저장 구역의 여유나 RSS 안정화 수치가 아니다. 이번 build/test/진단 프로세스는 모두 종료했다. 작업 트리에만 반영했으며 commit/push는 하지 않았다.

**열린 인수:** 승인14개 원본은10/9 13:50:07.911 KST grace 이후 재검증·처리한다. 같은 genesis의 P3 ACK/재개·봉인·정지/재개, 실제2h DurationElapsed 및5일 soak, 전체 bootstrap stop 상한, 장기 owner/RSS/저장 plateau, 외부 COLD fullbundle 판독, 실제 Desk/F05·I45/I46/I39/I37은 남아 있다. 이번 결과는 original durable recovery의 실제 표본이며 **뼈대 전체 완료/전략 수익성 입증이 아니다.**

## 20:10 마감 — 보존·복구 중단 릴리스 완성, 운영 인수는 계속 열림

이번 후속 source/격리 검증과 실행파일 생성을 마쳤다. 중단 보강 release는 **20:09:05 KST exit0, 947.690s**, 파일 **46,217,728B**, SHA256 **`dace532fc0e0a32e25d26fcb98b4db793c5101fea83a3db613be3277d9c2bf44`**다. 아래19:13 release 및중단 보강 미포함/빌드중 표시는그시각의이력이며현재파일은이번수정을포함한다. MSVC .lib/.exp 생성 안내가linker_messages 경고1건으로나왔고컴파일오류는없다. 로그=`checkpoint_interrupt_release_{build.log,result.json}`.

실행증거는복구100 PASS/36개월 원본 fixture1건 제외, 저장최종20 PASS, bootstrap2 PASS, 후속catchup6 PASS, 선택store/runtime clippy `-D warnings`, 전체runtime test-target compile, 변경production safety invariant다. 실제seq1519 CP 읽기의5초후중단은5,001ms에부분상태반환없이끝났다. 이는단일파일읽기표본이며전체복구120초/운영2h/5일지속실행의완료증거가아니다.

20:10 `ctl bot status --backend native`는미가동·ledger lease해제, Arm A KILL_FLATTEN epoch103, native authority미확인을보고했다. native AuthorityChanged0행이라는앞선RO근거를해제상태로바꾸어해석하지않는다. 원장DB/WAL/resident config SHA는19:43 및그이전과동일하다. 기존genesis/CP/거래증거·kill설정은변경하지않았으며commit/push/새봇기동은없다.

정리·자원:20:09:14 재고는단일target13,979파일/11,649,684,725B, 이번scratch877파일/84,382,010B, reparse/error0이었다. TempDir fixture는종료시정리했고회수량은별도측정하지않았다. 추가수동회수0B(앞선Cargo13.2GiB 회수와구분). scratch 재귀정리는이전자동승인검토의`blocked by policy` 거절로남아있으며구체사유는반환되지않았다. 다른작업/운영원본을추정하여정리하지않았다.

**다음 인수:** 승인14개원본만10/9 13:50:07.911 KST 이후재검증·처리→P3 ACK/같은genesis 재개·봉인·정지/재개, 전체동기구간의정지지연과2h DurationElapsed, 전체owner/저장/RSS 반복보존경계, COLD 전체복구·F05/I45/I46/I39/I37. source bar/ATR·해체zone/활성pin 보존의근거는아래표다. 뼈대전체완료·전략수익성입증·현재가동을표시하지않는다.

## 19:47 후속 — 복구 내부의 협력적 중단

**소스와 격리 동작 검증을 마쳤으며 운영 기동·전체120초 종료 인수는 아직이다.** `crypto-store::checkpoint::CheckpointReadControl`은 호출자 소유의 명시적 중단 probe다. 전역 상태·감시 스레드·새 daemon 없이 직접 파일, token basis, packed 원본/기준 파일의 인증·물리 read/seek·프레임 해제에 전달한다. probe가 중단하면 후보 전체를 버리며 기존 바이트/예산/인증을 생략하지 않는다. `Read::read_exact`가 Interrupted를 무한 재시도하지 않도록 probe 오류를 재시도하지 않는 IO 오류로 전달한다.

- 상주 `BootstrapProgress`를 `resident/command/bootstrap.rs`로 옮기고 기존 `STOP_FILE_POLL`(5초)을 공유하는 stop-file probe를 원본 aux/seed, full checkpoint, 심볼/owner 복원 경계, Tape 순회, WAL cut 경계에 연결했다. 이미 관측한 정지는 latch한다. `CheckpointRecovery`의 control은 실행 자원이며 직렬화하거나 원본 identity에 포함하지 않는다. offline/기존 호출부는 명시적 기본 control을 사용한다.
- 재사용 basis 의존성 조회/색인 생성에도 같은 probe를 전달했다. 만들어진 basis에는 중단 probe를 보관하지 않는다. 따라서 정상 종료의 마지막 CP 쓰기를 stop file로 거부하지 않는다. WAL은 이미 완료한 cut의 효과를 유지하고 중단된 후보를 반환하지 않으며 다시 cold recovery한다. source·ledger·kill authority를 변경해 복구를 통과시키는 경로는 없다.
- 저장 최종 `checkpoint` **20 PASS/0.74s**: 직접/token-reference/packed 세 형식에서 실제 row256 이후 중단→부분 상태 반환0→동일 원본 재판독 동일, 중단된 basis 생성 거절과 기존 basis의 마지막 CP 게시 허용을 확인했다. `checkpoint_interrupt_store_tests_v3.log`.
- 복구 회귀 **100 PASS, 1 ignored**: `kernel_checkpoint_recovery`2/0.29s, `kernel_state_sections`1/1.59s, `live_decision_session`85/250.25s, `resident_bootstrap`12/10.35s. 실제 WAL 기장 후 중단→후보 폐기→원래CP에서 재복구→중복 기장0·동일 상태, native/companion/봉인 전용 원본의 사전 중단·원장 불변을 포함한다. 제외1건은 CORE5 36개월 원본 인코딩 fixture이며 실행한 것으로 세지 않는다. basis 연결 전 이 회귀를 수행했고, 그 뒤 추가 basis 경로는 저장20건과 bootstrap2건으로 확인했다. `checkpoint_interrupt_runtime_tests.log`.
- 실제 stop-file 유지/공유 probe latch·다음 owner/공개 intake 진입 차단 **2 PASS/0.01s**(bootstrap unit). 새 작업 스레드는 없다. 저장 lib/test clippy `-D warnings` **PASS/0.85s**, runtime live lib·관련4 target·진단 example clippy **PASS/3.69s**. 전체 test target compile과 실제 원본 읽기 중단 계측은 진행 중이다.
- 실패 이력: 최초 runtime check는 history 복구 closure의 `DumpError`/`KernelError` 전달 오류로 실패했고 명시적 결과 타입으로 고쳤다. 정적 검사에서는 새 시험1곳/기존 시험3곳의 unwrap, 기존 catchup2곳의 unwrap 및 장애 주입용 panic, 기존 원본 fixture의 복합 타입/불필요한 변환이 걸렸다. unwrap은 Fallible 전파로 바꿨고 실제 task panic 시험 함수에만 이유를 붙여 해당 lint를 허용했다(장애 주입 보존). 기존 nested Visitor impl 위치도 교정했다. 단위 test 빌드의 기존 `with_p0_yield_limit` dead-code 및 MSVC .lib/.exp 출력 경고는 성공과 구분해 기록한다. 이전 실패 로그를 덮어쓰지 않았다.

물리 read·owner·cut 경계에서 협력적으로 중단하는 구현이다. **OS IO 한 번/owner 내부의 동기 계산·fresh seed 로딩·publication-history 조회 등 모든 단계의 최악120초 보장은 미인수**다. 중단은 현재 bootstrap 오류로 반환되며 정상 CLOSED report를 생성한 것으로 표시하지 않는다. 19:43 원장DB/WAL/config SHA는18:52와 동일했다. 운영 원본 제거0B, 기존 scratch 정리 승인 거절 유지, fixture TempDir는 종료 때 자동 정리(회수량 미측정). 현재 release19:13은 보존 수정까지만 포함하며 이 중단 보강은 아직 미포함이다.

19:54 추가 마감: 전체 runtime test target compile **PASS/1m40s**, 진단 example build **PASS/1m43s**, 정적 검사 뒤 수정한 catchup 시험 재실행 **6 PASS/0.15s**다. 최종 변경5경로 safety invariant **PASS**, 그 전20경로 PASS와 합쳐 현재 production 변경을 확인했다. 읽기 전용 진단 `... 1519 interrupt`는 실제 원본 CP에5,000ms의 측정용 중단 시점을 설정해 **5,001ms에 CANCELLED_BEFORE_RETURN**을 반환했다(기준 시점 뒤1ms, 단일 표본). 전체 native state는 반환하지 않았고 원장 tail이 같았다. CP plain SHA `c07a70258217ada0cd43b1dff9db8527dea2c5908b68ef9db5da78120573fa8b`, DB/WAL/resident config SHA도 모두 이전과 같았다. `native_checkpoint_interrupt_measurement.jsonl`에 원래seq1519·pointer digest·DecisionHash와 함께 기록했다. 이 측정은 프레임 읽기 경로이며 전체 owner 복원/봇 종료120초 증거가 아니다. catchup 검사 뒤 중단 보강 release 빌드를 같은target/incremental0/-j1로 시작했다. 당시 C:여유217,341,382,656B, 컴파일 외 상주 프로세스를 새로 기동하지 않았다.

### 장기 owner 보존의 남은 정확한 경계 — 릴리스 대기 중 읽기 전용 추적

| 경계 | 확인한 생산자→소비자/복구 근거 | 후속 작업의 합격 조건 |
|---|---|---|
| 봉·ATR·절대 cursor | `crypto-map/producers/stream/series.rs::append`의index는bars.len이며 bars/closes/ATR/run을 함께 누적한다. `cluster.rs::apply_bar_close`는그index로봉을 조회하고, `cluster/snapshot.rs::validate_zone`는pivot/confirm/measured_through·held cursor와원래봉/ATR을 직접 대조한다. | 단순prefix drain으로번호를 바꾸지 않는다. 원래 절대 위치·gap·Wilder carry와보존source 증거를 함께 설계하고 살아 있는 reaction/held와pin의연속 판단·CP 복원을 비교한다. |
| ATR 복원 인증 | `stream/series/snapshot.rs::restore_series`는현재 전체 원본봉을 native append로 다시 읽어각ATR float bit와마지막Wilder 상태를 대조한다. 이전실제CP 계측의 이MapStream 복원은심볼별34~467ms였지만 전체원본 decode/부팅 시간은별개다. | carry를 신뢰한다는이유로현재일치검사를 삭제하지 않는다. 축약prefix의인증근거와cold verification을 먼저 정의하며, 근거 없는ATR seed나상한상향으로대체하지 않는다. |
| 해체zone 보존 | `ZoneBook::apply_retirement`는member를제거하고dissolved를표시하지만zones/lineages/ids는보존한다. `measure().zones`와stream cap은해체분을포함한다. `PitFacts::zones()`의공개계약도해체분을포함한다. 반면현재카드경로`members.rs::build_card_views → read_parent_revisions`는살아있는card member의부모만조회한다. | 해체삭제가현재진입판단을바꾼다는사실까지확인한것은아니다. 전체조회/CP/번호·원래이력과활성pin의소비경계를대조해종결기록의축약·외부보관가능범위를정하고현재DecisionHash/복구동일을확인한다. 기존원본계측은총zone14,385개만보고해live/dead 분리수치는아직없다. |

`DeltaTimeline`은과거batch 전체를누적하는형태가아니다. 코드상미래calendar retirement와미충족naked-POC watch를보관하고도래/충족된항목을제거한다. 미충족watch의장기상한/실제규모는별도계측대상이며이를해결된것이나무조건누수로분류하지않는다. 이번표는새매매파라미터·임의TTL·원본삭제승인이아니다.

## 19:14 후속 — 보존 수정 릴리스와 복구 중단 보강 착수

지도 revision·intraday owner 보존 수정을 포함한 release 빌드가19:13:11 KST에 exit0으로 끝났다(1,196.525s). 파일46,203,392B, SHA256 `2443386513119b442a7ed9d7cafedb06799a11c35df70ff8db5e6d78ab79ba56`. MSVC의 `.lib/.exp` 생성 문구가 linker_messages 경고1개로 표시됐고 빌드 오류는 없다. 같은target/incremental0/-j1 사용. 아래18:50의 release 미반영 표시는 이 빌드로 대체하지만, 봇 재개·운영 검증은 수행하지 않았다. 자료=`owner_retention_release_{build.log,result.json}`.

복구 정지 정적 추적: `BootstrapProgress::enter`는 큰 owner 단계 사이에만 stop file을 검사한다. 원본 artifact 읽기·checkpoint decode·Tape 순회·WAL 적용 내부에는 아직 이 stop probe가 전달되지 않았다(해당 호출 경로 확인 범위). 중단 가능한 물리 read와 명시적 복구 control을 연결하고, 중단된 후보 반환 금지·원본 변경0·WAL 완료 cut 이후 재개 정합을 격리 검증한다. 이번에 생성된 release에는 이 후속 변경이 포함되지 않는다.

## 18:50 후속 — 분봉 소비자의 불필요한 월봉 집계 제거

**소스·격리 시험·실제 원본 읽기 전용 계측 완료. 운영 release/가동에는 아직 미반영이다.** 지도 revision 정리 이후에도 source 집계 상태를 조사했다. 원본seq1519의 CORE5 `TriggerSeries`와 비용용 `FiveMinuteBars`가 각각 같은 분봉3,059개·materialized883개·pending7개를 보관하고 있었다. 두 소비자는M5/M15까지만 읽는데 기본 집계기가MO1/W1까지 만들어 월말 봉인을 기다리는 것이 원인이었다. 이 원본의 청산 지도 입력은심볼당116~117행으로 이미 정리되고 있었으며, 모든 owner를 같은 누적 문제로 분류하지 않았다.

### 구현 경계

- `crypto-data/src/bars/{aggregation_scope,aggregator,snapshot}.rs`: 같은 집계 수식·source/revision·GAP/NO_TRADE 판정을 쓰는 명시적 intraday 범위를 추가했다. 분봉 소비자가 소유하는M5/M15만 만들며, pending이 없는 완전한M15 구간의 원시 분봉을 메모리에서 봉인한다. 누락된M15는 실제 늦은 봉으로 복구할 수 있도록 유지한다. **이미 봉인된 완전한 구간의 수정·중복은 명시 거절**한다. 이를 늦은 입력의 자동 승인이나 임의 재작성으로 바꾸지 않는다. 원래 full 집계는D1/W1/MO1 봉인 규칙을 유지한다.
- `kernel/feed{.rs,/snapshot.rs}`와 `replay/inputs{.rs,/snapshot.rs}`만 intraday 소비에 연결했다. 진입 판단의6일M1/M5/M15 이력과 비용 계산의64개M5는 각각의 기존 owner가 그대로 보존한다. 지도·trend용 `BarBook`의 전체 시간대는 줄이지 않았다. 새 타이머·수집기·환경 플래그·의존성·매매 임계값은 없다.
- full snapshot은기존v1·신원값을 유지하고 intraday snapshot은v2다. full reader는v2를 거절하며 intraday 전용 reader만 허용한다. 과거v1은 먼저 그대로 복원하고 다음 native 입력에서 한 번 범위를 줄인다. 현재 원본 CP를 고쳐 새 상태로 덮어쓰지 않았다. 마이그레이션된 NO_TRADE의 최초 부분 날짜 봉인 증거도 유지한다.

### 실행 증거

- 기존 집계/개정/hash/복구/보존 **19 PASS**(각8/5/5/1). 새 `bars_intraday` **3 PASS/0.90s**:72일·두 달 경계·수 주 뒤 누락 봉 복구·동일 cut 수정·과거v1 이동·NO_TRADE 부분 최초 날짜·scope/version 변조 거절. 선택된M5/M15 출력은 원래 full 생산자와 모두 같았다. fixture의 retained source JSON 최대12,090B, 두 누락을 복구한 마지막386B다. 이는 전체 커널 크기가 아니다.
- native input/cost/aggregator identity·32시간 비교 **14 PASS**(2+5+5+2, stream18.88s). 이후 기존 native 집계로 생성한v1 feed/cost를 그대로 복원하고 다음 입력부터 신규 owner와 상태가 같아지는 시험을 추가했으며 trigger target **3 PASS/0.01s**였다.
- 새 scope를 포함한 부분 체결 전체 CP 통합 **1 PASS/272.80s**. 이전과 같은6,200cut·partial index4565·원래 포인터seq10866이며, 물리 CP는15,759,840→**13,751,296B**다. 원래 pin/R0·reduce-only·SL no-retreat·package swap 뒤 관리 및 원장 chain 비교를 유지했다. fixture 비교이며 운영 원본의 물리 압축률로 확대하지 않는다.
- 19일 분봉 시험은 실제 Arrow/ZSTD 파일을5회 게시/재판독/owner 복원하고 계속 입력했다. **1 PASS/3.80s**. 매분M1/M5/M15 보유 상한을 검사하고,6/11/12/13/19일에 필요한6일 이력이 정확히 남아 있음을 확인했다. 관측 최대 보유 개수는17,279/3,454/1,150개, 완전한 source prefix는0개다. 단일BTC feed+cost artifact의 variable-byte 예산은6일1,467,189B→11일2,683,029B→12일1,467,459B→13일1,710,627B→19일1,710,897B, 물리 파일은701,280/1,277,840/699,488/814,400/814,400B였다. 첫 시험의 ‘13일과19일 bytes 완전 동일’ 기대는실패했다. M5/M15의 lazy trim 시점이M1과 달라270B 차이가 났으며 생산 코드를 바꾸지 않고 각TF 상한·필요 이력·두 active window 이내 codec 예산을 검사하도록 교정했다. 누락이 계속 쌓이는 무제한 입력이나 전체 bot RSS의 plateau를 증명한 것은 아니다.
- 최종 data lib/test clippy **PASS/8.77s**, runtime live lib/example·관련4 test target clippy **PASS/41.93s**(`-D warnings`). 변경production/진단10경로 manual safety invariant **PASS**. 새 의존성 설치·운영 기동·원본 제거는 없었다.

### 실제 원본 CP 계측

`measure_native_map_retention ... 1519 owners`는 원래 포인터/파일을 인증한 뒤 input/aux DTO를 읽는다. 분봉 집계기10개를 각각 기존 상태 그대로 복구→intraday 범위 적용→다시 복구해 대사했다. 원본/축약 상태의 각 복구는 모두 동일했다. 변경 전 inventory61.029s, 변경 후 계측59.760s(exit0). 자료=`pipeline/scratch/20261008_framework_repair/native_owner_inventory_{before,after}.jsonl`.

| 계측 범위 | 변경 전 | 변경 후 |
|---|---:|---:|
| CORE5 × feed/cost 집계기의 보유 원시 분봉 합계 | 30,590 | 140 |
| 해당10개 집계기 DTO의JSON bytes 합계 | 12,554,278 | 61,844 |

counting serializer 수치이며 큰 JSON 사본을 쓰지 않았다. 기존 native 분봉/거래/CP 원본 삭제는0B다. 단일 심볼/owner당 남은14분은 열린/불완전 source 구간이며 판단용6일 feed와 별개다. 원본seq1519/DecisionHash `8c4fb3272e5d0b4d0243b01eb6a6c5304bdcc81373d5cdd2aed48aca41d06f9b`를 확인했고 새 커널 실행 결과로 표시하지 않는다.

**남은 경계:** 지도 source bar/ATR/cursor·살아 있는 zone/member·다른 누적 owner와 오래된 CP decode peak, 실제 전체 RSS/저장 안정화, 자동 일/월 보관·grace 이후 승인14개 처리/P3 ACK, 동일 genesis의 운영 재개·F05/I45/I46·I39/I37 인수. 보호 원본이나 전략 의미를 임의 제거해 상한을 맞추지 않는다. 기존 scratch 정리 자동 승인 거절을 우회하지 않았으며 이번 fixture TempDir는 정상 종료 때 정리된다(회수량 미측정).

18:52 원장DB/WAL/resident config SHA는17:45와 모두 같았으며 `git diff --check`가 통과했다. `ctl`은native 미가동·lease 해제·native authority 미확인, Arm A KILL_FLATTEN epoch103을 보고했다. RO 원장에는`AuthorityChanged` 행이0개여서 ctl의 행 기반 판독은미확인이다(해제 상태를 뜻하지 않는다).18:53 지도+분봉 변경을 포함한release 빌드를같은target/incremental0/-j1로 시작했다.18:57 중간 재고는target13,185파일/10,332,553,571B·scratch854파일/84,302,941B·reparse/error0. C:여유231,001,907,200B를 관측했다. Z11의8GiB는 계획 기준이며 운영Z5의공간 여유와 별개다. 이번 추가 회수0B, 기존Cargo 정리13.2GiB와 구분한다.

## 17:46 후속 — 현재 지도 revision 보존과 원본 CORE5 계측

**18:12 후속 검증 완료:** 실제 자연 발생 부분 체결을 쓰는 `kernel_stream_campaign` 첫 비교는 borrowed6,200cut/partial index4565 기준 실행 뒤 owned 초기 seed 생성이 `stream producer capacity reached; rebase required`로 거절됐다(104.52s, 전체 실패). 긴 seed의 모든 batch를 만든 뒤 첫 live cut에서만 revision을 정리하는 경로가 원인이었다. `apply_closed_current`를 초기 seed와 이후 cut의 각 원래 batch 사이에 연결했으며 기존 누적 `apply_closed`와 bar/zone/member 상한은 유지했다. 수정 후 같은 통합 시험은 **1 PASS/265.29s**다. 1,120일 BTC/ETH seed와6,200cut의 모든 DecisionHash가 borrowed 전체 이력 기준과 일치했다. index4565의 실제 부분 체결/CancelPending에서 물리 Arrow/ZSTD CP **15,759,840B**·원래 포인터seq10866을 게시하고 owner를 폐기한 뒤 인증된 파일로 복원했다. 원래 캠페인 pin/R0·reduce-only 보호·long SL no-retreat·후속 package swap/관리와 최종 원장 chain이 동일했다. 격리 fixture이며 운영 재개나 전략 수익성 증거가 아니다. 로그=`map_retention_campaign_test_v2.log`(이 작업 scratch).

같은 수정의 `kernel_stream_history` **5 PASS/19.83s**, `producer_stream_snapshot` **12 PASS/0.26s**를 확인했다. 누적 모드는 revision 상한에서 거절되지만 현재-cut 모드는 같은 상한으로 동일한 현재 facts를 만들며, bar 상한과 실패 latch는 유지된다. shared partial fixture는 기존 **32MiB text 합격선**을 계속 쓴다. production256MiB와의 고정값 대사만 교정했으며 시험 한도를 올리지 않았다. 최종 live lib/example/관련 세 test target clippy `-D warnings` **PASS/33.88s**, 변경 production/진단8경로 manual safety invariant **PASS**다. 첫 실패와 수정 후 성공을 구분하며17:06 release는 여전히 이 변경을 포함하지 않는다.

**소스 구현·격리 복구와 실제 원본의 읽기 전용 component 계측을 확인했다. 운영 배포와 전체 owner/RAM plateau는 아직 아니다.** 17:42 `ctl status`는 native 미가동·ledger lease 해제·native durable authority 미확인, Arm A KILL_FLATTEN epoch103이었다. 17:06 release에는 이 지도 변경이 없다. 승인된14개 원본의24h grace는10/9 13:50:07.911 KST까지 그대로 유지하며 운영 제거0B다.

### 원인과 변경

- 생산자→소비자를 추적했다. `DriverHistory::prepare`는 기존에도 이전 `held` facts를 먼저 해제했다. 현재 native 소비는 `facts.decision_at`의 `revision_at`을 읽지만 `ZoneBook`은 모든 과거 revision을 누적 보관했다. 이를 현재-cut stream에 명시적으로 정리하도록 연결했다. 공개 `MapStream::apply_closed`의 기본 누적 의미와 borrowed replay의 역사 조회 계약은 그대로다.
- `crypto-map/producers/{zone.rs,cluster.rs,stream.rs}`: vector 길이에서 revision을 다시 매기지 않고 마지막 절대 번호의 checked successor를 쓴다. 현재 revision의 geometry·touch·reaction·held·해산 상태, mutable zone/member/cursor는 보존한다. 이미 발급한 불변 facts는 COW로 유지하고 prefix vector capacity까지 해제한다. 오류 latch가 걸린 stream의 정리는 거절한다.
- `snapshot/lineage.rs`, `cluster/snapshot.rs`, `replay/snapshot.rs`: encoding2는 원래 누적 이력, encoding3은 원래 절대 번호에서 시작하는 연속 suffix다. gap/overflow/encoding과 시작 번호 불일치를 거절한다. 공유 복원기가 borrowed replay에도 축약 이력을 허용할 수 있는 경계를 검토 중 확인해 **replay는 누적 이력만 수입**하도록 명시했다. 이전 encoding2의 번호0 검사를 완화하지 않았다. 새 suffix CP는 이 reader가 필요하며 예전 binary로 복구할 수 있다고 주장하지 않는다.
- 기존 seed/Tape/ledger/과거 CP와 현재 package/campaign owner를 변경하지 않았다. 향후 native CP가 축약 stream을 담도록 배선했으며 임의 DTO로 운영 CP를 교체하지 않았다. 초기 seed에서도 매 batch마다 과거 revision을 해제한다. seed의 전체 bar/timeline과 오래된 CP decode peak까지 제거한 것은 아니다.

### 실행한 검증과 계측

- 기존 map `producers_stream`8개 PASS/0.01s. native lineage5개 PASS(정확한 float bits·prefix delta·새 suffix 원점/간격/wrap 거절).
- `kernel_stream_history`5개 PASS/16.78s: 371일 seed+32시간 신규 분봉, 주입 지도 없이 borrowed 전체-history 기준과 매 cut의 전이 및 DecisionHash 동일, +8h1m owner 교체 후 동일. 이 fixture의 CP JSON12,489,147B/capture241ms/decode-restore327ms는 관측값이다.
- 최종 live feature의 `producer_stream_snapshot`11개 PASS/0.22s, `borrowed_history_snapshot`5개 PASS/0.19s, `owned_history_snapshot`1개 PASS/0.12s. 실제 Arrow/ZSTD 파일에서 매 cut fresh owner를 복원하고 다음 입력을 소비했다. 봉 누락·빈 cut의 period/나체 POC 만료·해산 revision·기존 reader 불변·현재 이외 mutable owner 불변·전체 이력 수입 거절을 확인했다. 물리 작은 표본은8,160→7,712B·7,392→7,200B, 다른 표본은3,168B 그대로였다. JSON 감소를 물리 압축률로 전용하지 않는다.
- map/runtime live library·새 진단 example·producer 표적 clippy 최종 PASS/22.57s. 첫 clippy는 진단의 `expect` 사용을 거절했고 오류 반환으로 수정했다. 직접 rustc 링크 시 기존 서로 다른 serde feature 산출물 조합이 실패하여 같은 workspace Cargo example에 등록했다. 의존성을 추가하거나 설치하지 않았고 별도 target도 없다.
- `scripts/diagnostics/measure_native_map_retention.rs`는 원래 RO ledger의 checkpoint seq1519를 검증하고 기존 authenticated bounded decoder로 **심볼 한 개씩** MapStream을 펼친다. 원본/복구된 현재 facts digest와 축약 state 재복구의 직렬화 digest를 대사한다. 파일 게시/커널 기동/원장 쓰기 없이109.855s에 exit0이었다. 전체 상태·companion 복구를 검증한 실행은 아니다. 데이터=`pipeline/scratch/20261008_framework_repair/native_map_retention_measurement.jsonl`.

| 원본 지도 owner | revision 전→후 | stream DTO JSON bytes 전→후 | 현재 facts/축약 재복구 |
|---|---:|---:|---|
| BTC | 182,265→3,551 | 230,196,406→18,679,292 | 동일 |
| ETH | 177,356→3,293 | 233,971,758→18,213,096 | 동일 |
| SOL | 179,511→3,489 | 221,483,309→18,059,267 | 동일 |
| XRP | 144,902→3,375 | 177,120,675→17,695,127 | 동일 |
| BNB | 23,751→677 | 24,696,066→3,171,271 | 동일 |
| 합계 | 707,785→14,385 | 887,468,214→75,818,053 | CORE5 모두 |

위 bytes는 새 JSON 파일을 저장한 양이 아니라 counting serializer로 측정한 stream DTO 크기다. 물리 원본 CP10,349,133B·basis와 전체 bot RSS/전체 kernel CP를 뜻하지 않는다. 진단 중 관측한 process peak working set194,785,280B이며 최종 peak는 미측정이다. bar 수는BTC/ETH/SOL 각각35,323·XRP35,318·BNB6,028로 그대로다. 살아 있는 member와 zone은 줄이지 않았다.

17:45 원본 DB/WAL/config SHA는 이전과 같았다: DB `d05af1a7416bdd2d393ffa8b30196209f99fbf0d81e710f2b5297a45f79e29ef`, WAL `06aa440b7690e19a3a20be1b4c73d144c820133806e6717df046af4dca168b27`, config `3929f8148f70f529daf7ffdf3cba5f7f5cc03d4f7c4e2822b4883a8580dc7e08`. 원래 CP의 tagged hash는 `cc6b2ec3bf7d0499ceddc5057c9e726dc09d195520d5de102d2ba7134e0f58db`, 일반 파일 SHA256은 `c07a70258217ada0cd43b1dff9db8527dea2c5908b68ef9db5da78120573fa8b`로 구분한다. seq1519/DecisionHash `8c4fb3272e5d0b4d0243b01eb6a6c5304bdcc81373d5cdd2aed48aca41d06f9b` 원본 계측이며 새 거래 결과가 아니다.

### 계속 남는 인수

봉/ATR/run과 원래 pivot 인덱스를 보존하는 장기 history 전환, 살아 있는 member/zone·다른 owner, bootstrap/restore peak, 오래 보유한 캠페인 및 실제 전체 CP cold/운영 재개에서의 비교를 이어간다. 자동 일/월 보관·승인14개 grace 이후 원본 대체/P3 ACK·운영 F05/I45/I46·I39 golden/성능·I37 실제5일 soak/전체 COLD/legacy zero를 완료로 바꾸지 않는다. 기존 임시물 정리의 자동 승인 거절은 우회하지 않았으며 운영 원본 회수는0B다. 이번 Rust fixture의 TempDir는 수명 종료 때 정리되며 실제 확보 용량은 측정하지 않았다.

**17:08 최신 확인:** release 빌드가16m19s에 exit0이었다. `./ctl --backend native`가 사용하는 `rust/target/release/crypto-runtime.exe`는17:06:32/46,199,296B, SHA256 `c4c3216a045202131ab0259ce1c2cf58f3faa3a899d08c9d88f143a39c4e571c`다. catalog/계획/크기 경보/R11→P3 및 이번 정리 생산자를 포함한 실행 파일은 준비됐지만 **native 재개는 아직 하지 않았다**. 이 release의 실제 원본 계획도14.224s/exit0으로 debug와 같은 계획 digest·seq1519·DecisionHash·14개 후보를 재현했다(`checkpoint_maintenance_release.json`). DB/WAL/genesis/origin/config SHA는 이전 측정과 동일했다.17:08 `ctl status`는 native 미가동·lease 해제·native durable authority 미확인, Arm A KILL_FLATTEN epoch103을 보고했다. 현재 원본 제거0B이며 승인된14개는 grace 종료 후 처리한다.

빌드 후 같은 target은12,861파일/8,965,547,215B, 작업 scratch는834파일/84,206,375B다. target8GiB는 계획 기준이며 이번 검증/빌드는 incremental을 끈 기존 target을 썼다. 이어질 작업에 재사용하며 실행 중인 별도 Surface의 debug binary를 제거하지 않았다. Rust 격리 시험은 TempDir 수명 안에서 정리되며 회수량은 측정하지 않았다. 기존 scratch 재귀 삭제는 자동 승인 검토의 `blocked by policy` 거절을 우회하지 않아 물리 회수0B다.17:06 `git diff --check`도 PASS다. 전체 목표는 계속 진행 중이며 메모리/자동 정비·실제 운영 인수는 남는다.

**16:58 승인 확인:** 대표님이 검증된 사본이 있는 아래14개 원본만 `2026-10-09 13:50:07 KST` 이후 유예·해시·복원 의존성을 재검증하고 제거하는 것을 승인했다(답변: “오케이 승인”). 정확한 grace 상한은13:50:07.911이며 실제 실행 시 ms 기준을 지킨다. 원장·최신 CP·월 SOR·모든 basis·seed/aux·사본은 유지한다. 승인 범위를 다른 원본이나 새 genesis로 확대하지 않는다. 같은14개에 재승인을 요구하지 않으며 아직 제거하지 않았다.

**실제 계획 재대사:** 최신 debug CLI의 읽기 전용 원본 계획은358.609s에 exit0, 원장seq1519/DecisionHash·계획 digest `6af173db434432d35169e9a91605dcd416690e6ac53539abd706c6d9c5a18f41`가 앞선 계획과 같다.14개/1,212,460,976B·grace 경과0B를 확인했다. 자료=`pipeline/scratch/20261008_framework_repair/checkpoint_maintenance_ready.json`(`as_of_ms=1791445788575`). 정지 writer의 전체 파일/의존성 재검증 시간이며 결정 루프 지연 측정이 아니다. 계획 출력의 승인 blocker는 CLI가 대화 승인을 알 수 없어서 유지하는 정적 필드다. 실제 실행 시 승인 digest를 명시한다. 최종10경로 manual safety invariant PASS다.

## 16:50 후속 — 승인된 체크포인트 원본 대체의 중단 복구·P3 생산자

**소스와 격리 결합 검증은 완료했으며 운영 원본 제거는 0B다.** 이 절이 아래 15시의 ‘지속 intent/완료 생산자 미구현’ 상태를 갱신한다. 마지막 `ctl status`(16:48)는 native 미가동·ledger lease 해제·native durable authority 미확인을 보고했다. 정상 재개/정지의 이전 증거는 유지하며, 이번 코드를 아직 resident에서 가동한 것으로 해석하지 않는다. release 빌드와 실제 원본의 새 읽기 전용 계획은 이 절 작성 시 진행 중이다.

### 변경과 근거

1. `crypto-store/src/checkpoint/retirement{.rs,/journal.rs,/validation.rs}`에서 원본 제거 전에 승인 계획 digest·RunKey·원장 seq/DecisionHash·정확한 원본/사본/basis의 신원을 묶는다. 원래 native writer lease와 archive writer lease를 함께 잡고, 현재·월 SOR·원래 seed/aux·직접 basis·동일 파일 alias 보호를 재계산한다. 원장 포인터/행·catalog를 수정하지 않고, 재검증된 DERIVED 원본 파일만 제거하는 경로다.
2. 별도 작업별 JSON 저장소를 만들지 않았다. 기존 `retention_log.jsonl`에 `CheckpointRetirementPrepared`와 `SourceRemoved`를 쓴다. 첫 준비 행에 **승인된 전체 파일 목록**을 한 번 봉인한다. 모든 준비 행 fsync 뒤에만 제거하며 준비 행의 회수량은0B다. 완료 로그만 남기면 원본 제거 직후 프로세스 사망 시 승인 범위를 잃는 문제가 있어 이 순서를 둔다. 미완성 suffix는 원래 writer의 복구 규칙으로만 정리하고 이미 완성된 감사 행은 고치지 않는다.
3. 재시도는 승인 당시 원장 prefix가 실제 원장에 남았는지 검증한다. 이후 원장 seq/DecisionHash가 늘어도 당시 목록만 완료하며, 새 후보가 추가되거나 새 사본의 grace가 아직 지나지 않아도 그것을 옛 승인에 포함하지 않는다. 검토 중 ‘준비 일부만 남은 뒤 계획이 바뀌면 복구 불가’가 확인돼 첫 행의 전체 목록으로 보강했다. 새로 보호된 대상·다른 미완료 배치·정확한 물리 신원 변경은 거절한다.
4. `command/checkpoint_retirement.rs`와 기존 CLI에 `archive retire-checkpoints --approved-plan <digest>`를 연결했다. 최초 실행은 현재 읽기 전용 계획과 승인 digest가 같아야 한다. 원본 writer/새 실행을 만들지 않는다. 현재 사본·기준본과 원본을 재판독하고 전체 완료 로그의 예정 바이트를 예약한 뒤 기존 owner/zone/free-space gate를 적용한다. 회수 예정 용량을 쓰기 여유로 미리 계산하지 않는다.
5. 구성 시험에서 정책 b가 DERIVED라는 초기 가정은 실패했다. 실제 정책의 `SOR_PERMANENT`는 월 보관 대상의 단일 행 분류이며 `arch_override`에 혼합 계약이 명시돼 있다. 정책을 완화하지 않고 해당 owner를 그대로 확인한 뒤 **월 SOR를 제외한 파일별 DERIVED 선정**을 적용했다. generic SOR/Tape 제거 경로를 열지 않는다.
6. `retention/checkpoint_audit.rs`의 typed proof는 승인 집합·파일 digest·24h grace·0B 준비/완료 바이트 계산·canonical job identity를 검증한다. 새 필드는 기존 generic 감사 행에서 생략되므로 기존 canonical bytes를 바꾸지 않는다. native bounded text 계산에 첫 승인 목록의 경로까지 반영했다. 배치32개/journal16MiB는 `unverified initial` 자원 한도이며 초과 시 거부한다. 완료 로그 fsync와 실제 P3 ACK는 별개여서 결과는 `native_p3_commit_verified: false`다.

### 실행한 검증

- Store 중단 복구4개 **PASS/0.43s**: 첫 준비 행·모든 준비·첫 unlink·첫 완료 뒤 오류, torn 완료 suffix, 새 후보 유입, 기존 원본 손상, 보호 파일/grace/예산/계획 불일치. 원래 typed state는 모든 단계에서 동일하게 읽혔고 완료 후 재시도는 추가 제거·중복 감사0이다. fsync 경계의 주입 오류 시험이며 실제 전원 차단 시험은 아니다.
- native 명령 구성 시험 **PASS/5.25s**: 실제 temp 원장/정책/등록 사본, alias/basis/monthly/current 보존, free-space·grace 거절, 정확한2개 파일의 대체 및 전량 typed 재판독, 원장 tail 불변, 진행한 원장 prefix에서 재시도, 새 현재 본 거절. 초기 owner 분류 실패와 이후 교정을 구분한다.
- 실제 Store 생산자가 남긴 준비/완료 → 원래 Tape → native P3 → 인증된 CP 복원/재생을 포함한3개 **PASS/0.13s**. DecisionHash·authority 보존과 gap/conflict/future/uncommitted queue의 ACK 거절을 확인했다. 운영 P3 소비 증거로 확대하지 않는다.
- 기존 보관42개 **PASS/0.54s**, bounded 감사 reader4개 **PASS/0.03s**. 의존/서명 경계18개와 커널 순수성15개도 통과했다. 최종 Store/runtime live library clippy **PASS/29.83s**; 새 panic 가능 `expect`와 중첩 조건 경고는 교정했다. CLI help에서 `--approved-plan` 필수를 확인했다.
- 주요 변경 파일: 위 Store producer/proof·기존 `retention/log.rs`, `audit.rs`, `mod.rs`, `checkpoint.rs`; runtime 기존 command/plan 및 새 retirement 구성·CLI; Store retirement tests와 기존 감사 fixture; runtime `resident_bootstrap/checkpoint_retention.rs`, `kernel_retention_audit.rs`, 기존 control/operator 감사 fixture. 다른 세션 변경을 되돌리지 않았다.

### 운영 대상과 남은 작업

- 기존 읽기 전용 계획 `6af173db434432d35169e9a91605dcd416690e6ac53539abd706c6d9c5a18f41`의 대상은 seq **2, 1318~1322, 1358~1360, 1403~1407**의14개 DERIVED 원본, 합계 **1,212,460,976B**다. 모든 사본의 grace 완료는 **2026-10-09 13:50:07.911 KST**다. 현재 확보0B이며 이미 게시된28,724,802B 사본·basis·원장 포인터는 보존한다. 원본 제거는 별도 명시 승인 후 같은 원본에서 전체 재검증해야 한다.
- 실제 source 제거→원래 ledger의 P3 ACK→같은 genesis 재개·봉인·최신 cut→정상 종료/재재개는 남는다. 소스 구현만으로 I34-b를 완료하지 않는다. 자동 일별 보존/TTL, 미완료 배치의 대상이 새 보호 본으로 바뀐 경우의 명시 취소/재계획은 별도 남는다. 보호 본을 제거하거나 감사 이력을 고치는 우회는 없다.
- 전체 COLD 게시/복원·owner history/RAM plateau·저장 증가 안정화·운영 F05/I45/I46·I39·실제5일 soak/legacy zero 및 전략 경제성은 열린 상태다. map `OwnedSeries`는 여전히 누적 bar/ATR/run 상태와 `rebase required` 거절을 사용한다. 이 경계를 단순 tail 삭제나 상한 상향으로 해결했다고 주장하지 않는다.
- 16:43 `rust/target` 관측은12,825파일/8,795,694,112B, C: 여유243,544,936,448B였다. incremental을 끈 같은 저장소 target에서 검증했고 별도 빌드 폴더를 만들지 않았다. Z11의8GiB는 계획 기준이다. 앞서 자동 승인 검토가 scratch 재귀 정리를 `blocked by policy`로 거절했으므로 우회하지 않았다. 이번 운영 원본/기존 scratch 회수0B이며 이전 Cargo 정리13.2GiB와 구분한다.

## 목적과 범위

대표님 요청: `session_20261007_desk_v8.md`의 운영 실패를 이어 해결하고, `session_20261008_shadow_framework_audit.md`에서 확인한 뼈대 결함을 마감해 전략 준비로 연결한다. 기준 HEAD `7d0f81341bcc754b41a488406a8c997d8298a626`. 이 문서는 해당 작업의 단일 결과 기록이며 별도 backlog가 아니다.

**2026-10-08 09시 후속: 대표님이 Surface→native 적용과 같은 상태 정지·재개를 승인하여 운영 검증 중이다. 뼈대 전체 완료 아님.** Surface·Desk를 적용했고 기존 native를 정상 정지한 뒤 같은 원장·체크포인트에서 재개했다. kill 해제, 새 genesis, 운영 원본 이동·삭제, 설치, 커밋은 하지 않았다. 기존 연구 변경과 다른 세션 파일은 보존했다. 아래 적용 전 기록은 당시 증거이며 현재 적용 여부는 이 후속 절을 따른다.

**15:43 시점:** COLD 목록이 원본 존재 여부와 관계없이 packed catalog·등록 사본·직접 basis를 포함하고 원장 pointer까지 검증하도록 연결했다. 실제14사본/59파일·3,183,028,983B inventory를 읽기 전용으로 대사했다. 추가로 정지한 원장에 남은 WAL을 소비하는 SQLite backup 경로를 구현했다. 실제 main-only 조회는seq1497, WAL 포함 조회와 새1,314,816B 사본은seq1519이며 전체 행 비교 digest·원래 chain head·최신 CP가 일치한다. **기존 publisher는 WAL 존재 시 거절했으므로 누락 사본이 게시됐다는 증거가 아니다.** 원본 DB/WAL 해시를 보존했고 native 재개·원본 제거·COLD 전체 게시/복구는 하지 않았다. 최종 COLD14, 추가 WAL3+inbox 단일 writer7 시험을 확인했다. 기존 Rust 후속은 여전히 운영 미적용이며13:32 release에는 catalog/계획/크기 경보/P3가 없다. Z5 마지막 census 잔여20,019,108B,14개 사본 grace 완료10/9 13:50:07.911 KST, retirement의 승인·지속 intent/완료 생산자와 실제 P3/COLD·장기 RAM/저장 plateau 인수는 남는다. **뼈대 완료 아님.**

## 15:22~15:43 — 보관 사본의 의존 파일과 WAL 포함 원장 사본

### 발견과 수정

- `checkpoint_closure.py`는 기존에 원본 `.cpipc`가 있으면 그 파일을 우선해 목록에 넣었다. 새 packed catalog를 보관하지 않았고, 원본이 남아 있을 때 등록된 `.packed` 사본도 빠질 수 있었다. `add_packed_catalog`를 `sqlite_snapshot.read_ledger`에 연결해 catalog 자체·모든 등록 사본·직접 단독 basis를 읽고, 등록된 original pointer가 실제 원장에 있는지까지 대사한다. 반복 ledger pointer는 허용하지만 변경된 동일 경로·미등록 원장 신원·중복/비정렬 catalog·외부 소유 경로·byte bound·basis 또는 physical identity 불일치는 거절한다.
- catalog의 physical digest는 **native artifact tag를 포함한 해시**다. COLD receipt의 일반 파일 SHA256과 구분하여 둘 다 검증한다. 원본이 없는 경우에는 사본에서 원래 바이트를 스트리밍 재구성해 기존 원장 digest/길이와 일치시킨다. catalog 한도는 Rust와 같은1MiB, 전체 파일/텍스트/바이트는 기존 caller 한도다. catalog 존재는 원본 제거 권한이 아니다.
- 실제 원본 읽기 점검은 첫 시도에 `standalone source/snapshot has WAL/SHM/journal sidecar`로 정상 거절됐다. `ctl`은 native 미가동·원장 lease 해제였지만 DB1,310,720B/WAL24,752B/SHM32,768B가 남아 있었다. **정상 정지와 WAL 없는 SQLite 파일은 같은 조건이 아니다.** `immutable=1`로 main만 읽으면seq1497, SQLite의 WAL-aware RO 조회는seq1519다. 기존 거절을 지우고 immutable reader를 유지하면22행을 놓칠 수 있으므로 읽기 경로와 사본 생성 경로를 함께 수정했다.
- 신규 `sqlite_source.py`는 기존 native writer lease 안에서 DB/WAL 해시·크기와 SHM 크기를 관측한다. WAL 존재 시 `mode=ro`+`query_only`+read transaction, WAL 부재 시에만 `immutable=1`을 사용한다. WAL에 필요한 SHM 부재·rollback journal·잘린 WAL header·link/reparse·caller 예산 초과는 읽기 전에 거절한다. SHM은 reader가 바꾸는 임시 index여서 권위 있는 내용 해시로 봉인하지 않는다.
- `sqlite_backup`은 동일 관측 원본을 SQLite backup API로 새 standalone DB에 복사한다. visible `page_count`를 목적지 상한과 비교하고, 복사 전후 원본 DB/WAL 해시를 재확인한다. 원본에 `wal_checkpoint`, `VACUUM`, SQL write 또는 sidecar 삭제를 하지 않는다. 완성된 DB 위에 원래 WAL/SHM을 복사하지 않는다. publisher는 사본의 전체 원장 행 비교 digest·tail·CP를 원본 RO 결과와 대사한 뒤에만 receipt를 봉인한다. 이는 native DecisionHash 재계산/전체 cold recovery를 대체하지 않는다.
- `receipt_inventory.py`는 원본 WAL/SHM을 원본 owner/zone/global byte 계산에 더한다. 복사 peak는 main+WAL 크기를 보수적으로 예약한다. 복제본 예산은 실제 standalone DB 크기로 계산한다. 독립 게시 보고서에는 source WAL SHA/bytes를 기록한다. 원본과 복제본의 물리 파일 목록을 혼합하지 않는다.

### 검증과 실제 자료

- COLD 경계 **14 PASS/0.59s**: 기존11개에 실제 SQLite WAL3개를 추가했다. source에만 있는 최신 committed row가 사본에 포함되고 원본 bytes는 동일함을 확인했다. 변경된 WAL·누락 SHM·owner/zone 초과·rollback journal을 거절한다. 같은 묶음에서 catalog가 원본 존재/부재 모두 사본과 basis를 포함하고, 물리 digest/원장 신원이 틀린 catalog를 거절하는 시험도 통과했다.
- 마지막 connection 정리/global budget 보강 후 WAL3개와 기존 operator inbox 단일 writer 계약7개 = **10 PASS/14.53s**. 테스트 수를 전체 인수 완료로 해석하지 않는다. 새 의존성·Rust 빌드/배포는 없었다.
- 최종 변경 Python7경로 manual safety invariant **PASS**,15:46 repository 설정의 `git diff --check` **PASS**. 실행한 검사만 기록하며 전체 Rust/native COLD 인수로 확대하지 않는다.
- 실제 read-only catalog/ledger 대사 **9.125s**:14 receipts·14 physical copies·총59파일·3,183,028,983B. 원장seq1519/chain ordinal1475. 자료=`pipeline/scratch/20261008_framework_repair/packed_cold_inventory.json`. full COLD publication이 아니라 원본 의존성 inventory다.
- 실제 운영 SQLite→작업 소유 scratch의 사본 대사 **0.078s**: 사본1,314,816B, 원본/사본 rows comparison SHA `4c11b1e1e10fd7b96156c566c6c93020829bd07e9b9568660f4c3dc8d43719bd`, tail1519·ordinal1475·원래 chain head `8c4fb3272e5d0b4d0243b01eb6a6c5304bdcc81373d5cdd2aed48aca41d06f9b`. 최신CP는기존 `cc6b2ec3bf7d0499ceddc5057c9e726dc09d195520d5de102d2ba7134e0f58db.cpipc`/10,349,133B다. DB SHA `d05af1a7416bdd2d393ffa8b30196209f99fbf0d81e710f2b5297a45f79e29ef`, WAL SHA `06aa440b7690e19a3a20be1b4c73d144c820133806e6717df046af4dca168b27`는 전후 동일했다. 자료=`actual_wal_cold_check.json`, 진단용 사본=`wal-cold-check/ledger.sqlite3`(둘 다 같은 scratch 하위).
- source-only SHM은 내용 해시 비교 대상이 아니다. 원본 거래 행을 고치지 않았다는 증거를 SHM 파일 바이트 불변 주장으로 확대하지 않는다. 전체 original Tape/커널/시장 state/authority cold restore는 별도 남는다.

### 남은 경계와 정리

1. catalog/COLD 파일 의존성 누락과 WAL 없는 원본만 허용하던 제약은 소스·격리·위 실제 점검 범위에서 해소했다. 원본 제거의 승인·durable intent/완료 기록·P3 **생산자**는 아직 구현하지 않았다. 기존 `NATIVE_RETIREMENT_P3_AUDIT_REQUIRED` blocker를 유지한다. 소비 코드가 있다는 이유로 원본 제거를 허용하지 않는다.
2. 전체 COLD 게시에는 original Tape pins·동일 실행의 완료 조건·독립 저장 목적지·native 재판독 인수가 여전히 필요하다. latest11분 `StopFile` report를2시간 `DurationElapsed` 인수로 바꾸지 않는다. 이번 작은 SQLite 진단 사본은2시간/5일 soak·전체 복원 증거가 아니다.
3. 소유 scratch는15:43 기준832파일/84,138,589B다. 이 작업의 진단/pytest 사본도 해당 경로에 두었다. 앞선 recursive scratch 정리가 자동 승인 검토에서 `blocked by policy`로 거절되어 우회 삭제하지 않았다. 이 절의 scratch/운영 원본 회수0B. 앞 절의 Cargo 빌드 정리 약13.2GiB와 구분한다. SQLite 진단 사본은 전체 COLD 인수 후 폐기 대상이며 영구 보관 자료가 아니다.
4. ARCH §3-2의 Z11 8GiB는 **계획 기준이며 강제 중단선은 아니다**. 앞선 요약의 ‘8GiB 상한’ 표현은 이 의미로 정정한다. 현재 절에서 추가 빌드는 하지 않았다. 뼈대 전체/장기 메모리·저장 plateau·전략 경제성은 미완이다.

**15:18 시점:** 정비 로그→R11 Tape→커널→기존 P3 `RetentionApplied` 소비를 구현하고 원래 Tape 재생/인증된 CP 복원/중복·실패·자원 한도를 격리 시험했다. COLD 목록은 Tape 보관 binding 유무와 별개로 감사 원본/잠금을 보존한다. **운영 미적용**:15:15 읽기 전용 원장은seq1519·기존 DecisionHash이며 `RetentionApplied`0행이다.14:58 `ctl`은 native 미가동·ledger lease 해제·durable authority 미확인을 보고했다. 운영 release는13:32:40 빌드이며 이후 catalog/계획/크기 경보/P3 수정은 아직 포함하지 않는다. 디버그 검증 뒤 Cargo가 runtime/store/map/scenario의 dev 산출물을 약13.2GiB 정리했다. 현재 `rust/target`은6,816,501,619B로8GiB 이내이고, Surface PID16528/debug 실행과 HTTP200을 확인했다. **Z5는 별개로 잔여20,019,108B·운영 원본 확보0**이다.14개 사본의24h grace는2026-10-09 13:50:07.911 KST에 모두 끝난다. checkpoint retirement의 승인·지속 intent/완료 기록·P3 생산자·catalog를 포함한 COLD 의존성은 다음 작업이며 아직 제거하지 않았다. **뼈대 완료 아님.**

## 14:23~15:18 — native 정비 P3 소비·복원·원본 보존과 빌드 정리

### 코드로 닫은 경로

- `crypto-store/retention/audit.rs`는 기존 `retention_log.jsonl`에서 마지막 확인 행과 다음 최대8행을 읽는다. 행당65,536B는 `# unverified initial` 자원 상한이며, 초과·미완성 행·비정준 JSON·미래 시각·해시/바이트 계산 불일치는 자르거나 수정하지 않고 거부한다. 원래 archive writer의 **공유 OS 잠금**을 잡은 동안만 읽는다. 줄바꿈이 보인 시점과 fsync 완료를 혼동하지 않으며 writer 작업 중은 `WRITER_BUSY`로 유보한다.
- native 소비 신원은 `(line,start,end,sha256)` 고정 크기 cursor다. 마지막 확인 행/새 suffix를 검증하며, 이미 소비한 옛 행 전체를 매초 다시 스캔하지 않는다. `(job_id,action)` 유일성은 기존 archive writer의 전체 로그 검증 계약을 유지한다. 이 cursor를 원본 파일 변경/삭제 승인으로 사용할 수 없다.
- 생산 경로는 기존 `ResidentServices::read_control` 주기→`DecisionInputs`→원래 ingest 순번/Tape→`EventPayload::RetentionAudit`(R11·ClockTick)→`kernel/retention.rs`→기존 P3 레인이다. P3 payload는 `RetentionAuditFact{previous,record}`로 원래 canonical record를 그대로 보존한다. 원장에 별도 임의 append하는 우회 경로는 없다.
- `DecisionState`와 기존 authenticated snapshot에 cursor를 넣었다. 미사용 cursor는 직렬화에서 생략하고 옛 CP의 부재값은 origin으로 해석한다. pending 원본은 heap text/행 수 예산 안에서 원래 receipt·sequence·payload hash를 보존해 복원한다. 같은 pending 행은 새 ingest 순번을 예약하기 전에 걸러내며, 내용이 바뀐 같은 행은 session/recovery 실패 latch를 거친다.
- 커널이 적용한 cursor와 실제 durable ACK는 구분한다. P3가 큐에 남으면 기존 checkpoint 거부 계약이 그대로 작동한다. 재생은 원래 Tape fact로 같은 P3/DecisionHash를 만들고, 감사 fact가 kill 해제·operator inbox 소비·매매 효과를 만들지 않는 것을 확인했다.
- 실제 읽기 실패는 `RETENTION_AUDIT` health 사유와 기존 Storage capability 저하로 드러낸다. 정상 writer 대기는 오류 복구로 오인하지 않는다. 매매 신호/수치·새 타이머·외부 실행기는 추가하지 않았다.
- `native_cold_bundle/native_closure.py`는 Tape archive binding이 없어도 존재하는 감사 원본과 `.writer.lock`을 inventory에 넣는다. `sqlite_snapshot.py`는 원장에 `RetentionApplied`가 있는데 두 원본이 inventory에 없으면 COLD 게시를 거부한다. 이는 소스/목록 계약 검증이며 실제 운영 COLD 게시·복구 인수 증거는 아니다. **packed catalog와 retirement intent/완료 증거의 closure 편입은 아직 남는다.**

### 검증과 현재 운영 증거

- Store audit **4 PASS/0.03s**: bounded suffix, 잘린/교체된 확인 anchor, 미완성/비정준/미래/초과 입력, fsync 완료 전 writer 잠금 유보. 원본 파일을 읽기 시험이 수정하지 않는다.
- 실제 격리 Tape/SQLite/CP 통합 **2 PASS/0.08s**: P3 commit→인증 CP 파일 read/restore→원래 Tape 전체 재생의 DecisionHash 일치; 중복0추가·gap/conflict/PIT 거절; W4 큐가 남은 CP 게시 거절; authority/inbox 불변.
- Native lib `retention` 선택 **3 PASS/0.07s**(신규 pending/2048회 poll 중복 시험2개+기존 funding retention1개). 원래 pending 복원·자원 한도·원본 식별자 변조 거절, 재조회 후 ingest/Tape 위치 불변과 충돌 실패 latch를 확인했다.
- 기존 joint checkpoint/복구 **44 PASS/12.62s**. 마지막 market-phase 오류 latch 보강 후 해당 복구 경로 **17 PASS/4.83s**를 다시 확인했다. 같은 diff 전체 회귀를 반복한 것은 아니다.
- COLD publisher 경계 **11 PASS/0.57s**. 초기 fixture는 누락 파일의 실제 `FileNotFoundError`와 fixture의 기존 parent 생성 전제를 잘못 기대해 실패했다. fixture를 맞춘 뒤 통과했으며 제품 거부 기준을 완화하지 않았다. 앞선 Rust 통합 fixture의 Tape 예약은64MiB segment+헤더보다 큰 기존128MiB fixture quota로 정정했다(운영 정책 불변).
- 최종 runtime/store live lib clippy **PASS/12.21s**, Python safety invariant **PASS**, 정상 repository CRLF 설정의 `git diff --check` **PASS**. 진단 중 일회성 `core.autocrlf=false` override가 기존 CRLF를 trailing whitespace로 오판한 출력은 source 결함이나 수정 근거로 채택하지 않았다.
- 운영 감사 원본은 읽기 전용 조사에서244행/183,299B, 최대 행785B·최대 source path1개였다. canonical/연결/바이트 계산 오류0, 마지막 행SHA `4198643a5e0aa9a942a9e86d535f32d7b6e999b946c203bc1bfcbc1747ebc791`, 전체 파일SHA `77771e0bf7b2eea02d3f889cf36882b300cfbb5b9367decc15f8757bd1f6630d`다. 이것은 신규 native 소비의 운영 실행 결과가 아니다.
-15:15 원장 RO 조회: seq1519, DecisionHash `8c4fb3272e5d0b4d0243b01eb6a6c5304bdcc81373d5cdd2aed48aca41d06f9b`, `RetentionApplied`0행. 원래 genesis/origin descriptor/resident config의 SHA256은 앞서 기록한 값과 같다. native 재개·새 genesis·킬 조작·운영 원본 이동/삭제는 없었다.

### 저장/정리와 다음 작업

- 추가 census `pipeline/scratch/20261008_framework_repair/storage_plan_p3.json`: Z5 3,201,206,364 /3,221,225,472B·partial=false. 이 저장 공간은 build cache 정리로 늘지 않는다.
- 같은 census에서 Z11 `rust/target`이20,971,234,660B로8GiB 초과했다. 직접 조사에서 debug 증분 캐시는약11GB였고 실행 중 Surface가 `target/debug/crypto-surface.exe`를 사용 중이었다. 빌드 종료/정확한 절대 경로·reparse 부재를 확인한 뒤 Cargo의 **package 한정 dev clean**으로 runtime9.3GiB, store/map/scenario3.9GiB(도구 보고)를 정리했다. release·Surface 실행 파일은 유지했으며 PID16528/HTTP200을 확인했다. 최종 target은 **6,816,501,619B <8,589,934,592B**다. 검사한 최신 debug native binary도 제거됐으므로 다음 native 운영 적용은 최신 소스의 새 빌드가 필요하다.
- 앞선 scratch 재귀 삭제는 자동 승인 검토에서 `blocked by policy`로 거절되었다. 같은 삭제를 우회하지 않았다. 현재 작업 scratch는686파일/82,428,463B·reparse0이며 보존한다. 이 scratch 정리 확보는0B, 위 Cargo 빌드 정리와 별개다.
- 다음 구현은 동일14개 원본에 대한 **지속되는 retire intent→검증/유예/보호 파일 제외→정확한 파일별 완료→기존 감사 로그→native P3**다. 승인된 계획을 재시도/부분 중단 뒤에도 같은 파일 집합에만 적용해야 한다. 원래 ledger pointer·basis·월 SOR·genesis는 변경하지 않는다. copy catalog는 삭제 권한이 아니며, 원본 제거의 명시 승인과24h 유예는 아직 충족되지 않았다.
- 실제 로그 소비/현행 health·크기 경보·F05 관측은 최신 binary로 운영 재개한 뒤 판정한다. owner RAM/텍스트 plateau·기준본 교체·TTL/원장 회전·운영 COLD/2h·5일 soak 및 기존 열린 I34/I44/I45/I46/I39/I37 인수는 완료로 바꾸지 않는다.

## 13:32~14:08 — 보존 계획·검증 수신증·실제 크기 경보

### 확정한 운영 사실과 보존 경계

- `packed_catalog.v1.json`은 checkpoint writer lease 안에서 게시하는 단일 bounded metadata 파일이다(1MiB caller ceiling, 실제14수신증/9,555B). 각 수신증은 원래 pointer, physical copy, 직접 basis, 최초 검증 시각을 고정한다. 재시도는 최초 시각을 앞당기거나 다시 시작하지 않으며, 파일과 복원된 원래 digest를 재확인한다. 이것은 삭제 권한이나 trading 원장 이벤트가 아니다.
- 실제14개는 원장 seq `2,1318~1322,1358~1360,1403~1407`이다. Native readonly `archive plan-checkpoints`가 원장·원래 seed/aux·모든 CP dependency와 사본을 대사했다. **전체 CP pointer44개+원래 입력2개**다. 앞선 “46개 CP 파일” 수치에는 입력2개가 포함되었으며 원장 CP가46행이라는 뜻이 아니다.
- 대사 전후 원장 tail은 physical seq1519, DecisionHash `8c4fb3272e5d0b4d0243b01eb6a6c5304bdcc81373d5cdd2aed48aca41d06f9b`로 같다. 계획 digest는 `6af173db434432d35169e9a91605dcd416690e6ac53539abd706c6d9c5a18f41`; 정확한 경로/원본·사본·basis hash/크기/보존 이유는 `pipeline/scratch/20261008_framework_repair/checkpoint_maintenance_plan.json`에 있다.
- 전체44개는 최근48개 범위에 있으므로 **논리 상태는 전부 유지**한다. 일별 선택은seq2·1261·1519, 월 SOR는seq1519다. 직접 basis와 최신/월 상태의 원본 보호 집합은seq1·1317·1357·1402·1454·1519다. 별도 seed/aux도 보호한다. 원장에 동일 파일 pointer가 반복될 때 원본 크기를 중복 합산하지 않는다.
-14개 원본 합1,212,460,976B, 압축본 합28,724,802B다. 원본 retire가 승인되고 유예/감사/재검증을 통과하면 현재 사용량에서 원본 합만큼 감소한다. 압축을 시작하기 전과 비교한 순감소 잠재량은1,183,736,174B이며 **현재 물리 확보는0**이다. 조회 시 grace가 끝난 후보는0개다.
- 최근48·일30·월 보존 **선택기와 읽기 전용 계획은 구현**, 실제 TTL/rotation/원본 unlink는 미구현·미실행이다. 월 원본의 COLD 요건을 daily 물리 대체와 혼동하지 않는다. 신원 없는 `.packed` 사본이 있으면 그 basis 의존성을 추정하지 않고 계획을 거절한다.
- `RetentionApplied`를 원장에 임의 append하면 Checkpoint 외 모든 행을 포함하는 DecisionHash와 원래 Tape 복구 경로가 어긋난다(`ledger/record.rs::is_chained`, `checkpoint/recovery/wal.rs`, `recovery/full_state.rs`). 기존 generic archive의 별도 log가 native Tape/P3 소비 완료를 보장하지 않는다. 현재 계획은 `EXPLICIT_ORIGINAL_REMOVAL_APPROVAL_REQUIRED`, `NATIVE_RETIREMENT_P3_AUDIT_REQUIRED`를 출력한다. 이 배선과 COLD의 정비 증거 보존을 먼저 완성해야 하며, 소스만 있는 제거 기능으로 우회하지 않는다.

### 실제 게시 용량 경보와 화면 검증

- checkpoint 생성 함수는 fsync된 파일의 **원장 pointer commit이 성공한 뒤에만** 해당 `CheckpointFile`을 반환한다. decision·market recovery·recovery decision wrapper가 같은 결과를 전달하며 ResidentServices가 이를 health/report/log로 기록한다. 생성 중 파일 로그는 `ledger_pointer=pending`을 계속 명시한다. 실패한 pointer를 게시 성공으로 취급하지 않는다.
- 기존 ARCH의8MB는 storage 단위 계약상8MiB다. 원래 상한을 늘리거나 파일을 잘라내지 않고, 초과 시 `SIZE_ALERT / CHECKPOINT_EXCEEDS_8MIB_ALERT`와 실제 bytes/hash를 기존 health 열에 전달한다. Desk는 시스템 경고 수·서비스 상태에 **실제 크기/8MiB 경보 기준**을 표시한다. 옛 projection의 bytes 부재는0이 아니라 `실제 게시 용량 미확인`이다. 이 변경의 native 운영 관측은 재개 전이므로 미인수다.
- 현재 파일 재고에서44개 CP 중39개가 물리 파일8MiB를 넘는다. 앞서 만든 작은 CP 사본 때문에 원래 pointer 크기를 물리 크기로 오인하지 않도록 읽기 전용 계획에는 logical/physical 경보를 따로 표시한다. 경보 구현이 장기 파일/RAM plateau의 증거는 아니다.
- 실제 운영 Chrome GET 검증에서 시작 화면 skip 후 남은 RAF가 제거된 DOM을 갱신하며 예외를 내는 것을 재현했다. `desk.js`에서 RAF/timeout/입력 listener의 종료 소유를 묶어 고쳤다. Surface 새 typed reader는 적용했고 현재 프로세스는PID16528(13시 배포 시 실측), 9103 제어면은 건드리지 않았다.
- 최종 Desk production assets는 `index-DNqpyEy-.js`·`index-CyymUdgF.css`다. 기존 assets를 삭제하지 않고 게시했다.14:08 실제 Surface/Desk에서68 GET·변경 요청0·브라우저/렌더 오류0; 카드0·옛 생성 평가 미확인을 그대로 확인했다. Fixture는 최신 production assets를 사용해 **18검사/176 GET/변경0/오류0**를 확인했다(크기 경고/부재값 포함). 초기 추가 fixture1개는 탭 전환 RAF 전에 검사해 실패했고 두 프레임 뒤 실제 화면을 검사하도록 정정했다. 제품 기준을 낮춘 수정이 아니다.

### 이 후속의 실행 검증

- Store checkpoint **18 PASS/0.69s**: 기존 physical/token compaction·catalog 검증에 최근48/일30/윤년·월 경계/역행 event time/미래·중복·caller ceiling 거절 포함.
- Native 원장 보존 계획 격리 **1 PASS/4.34s**: writer lease 거절, 원본/원장/catalog 불변, 직접 basis·최신 월 상태 보호, 같은 원본 중복합산 방지, grace 경계, 미등록/손상 사본 거절.
-8MiB health typed-column/unknown 경계 **1 PASS**, checkpoint·복구 표적 **44 PASS/14.32s**. 신규 반환값이 기존 queue/실패 latch·partial/WAL/cold·market quarantine·original pointer 계약을 우회하지 않는 범위를 확인했다.
- `cargo check` live binary PASS, 보존 계획 구현 시 runtime/store lib clippy PASS(21.11s); 이후 크기 경보 소스의 최종 clippy는 다음 검증에서 갱신한다. 컴파일 경고 중 기존 test-only `with_p0_yield_limit` dead code와 Windows linker stdout은 남는다. Store의 기존 nested Visitor impl 경고도 별개다.
- JS7 PASS·Svelte0오류0경고·production build PASS(644ms), 위18 fixture/실제 운영 browser PASS. 처음 읽기 전용 계획 컴파일에서 RunKey/DecisionChain/Vec API 사용4건을 교정한 뒤 check·실제 원장 대사를 통과했다.

14:17 후속 실측: 최종 크기 경보 소스를 포함한 runtime/store live lib clippy **PASS/10.78s**, `git diff --check` PASS다.14시대 `ctl bot status --backend native`는 미가동·ledger lease 해제·native durable authority 미확인(exit1)을 다시 확인했다. Readonly `maintain --plan --json`은exit0, Z5 **3,201,206,364 / 3,221,225,472B**, 잔여 **20,019,108B**·partial=false다. 보존 계획/copy 게시와 원래 genesis(`287C…E2D4`), origin descriptor(`D241…D2FB`), resident config(`3929…7E08`)의SHA256은 변함없다. 실제 해시 전체는 위 운영 검증 기록 및 진단 출력과 대사했다.

14:16 소유 임시 재고는583파일/82,231,246 논리bytes·reparse0·소유 QA Chrome0이었다(그 뒤 readonly 저장 계획 JSON1개 추가). 기존 자동 승인 검토의 `blocked by policy`를 우회하거나 삭제를 재시도하지 않았다. 이 작업의 확보 용량은0이며, 임시물은 동일 scratch에 보존한다. 이는 운영 Z5의 원본 제거 후보와 다른 자료다. Surface는 승인된 운영 서비스로 존치하고 타 프로젝트의 Cargo/프로세스는 건드리지 않았다.

남은 순서: **native 정비 P3/감사 복구와 원본 제거 owner → grace+명시 승인 뒤 같은 원장 재개 → owner 이력/RAM·정상 저장량 plateau → 운영 F05/명령·I45/I46 → I39/I37 최종 인수**. 기존 사용자 승인 범위는 같은 원장 stop/start·Surface 배포이며 원본 제거·새 genesis·kill 해제로 넓히지 않는다.24h를 기다리는 동안에도 위 배선/독립 인수 작업을 이어간다.

## 13시 — 실제 생성 평가 전달·압축 원본 재판독·제어 입력 준비

### F05: 카드 전 단계도 엔진의 실제 평가로 설명

- `kernel/scenario_observation.rs`, `replay/driver/{step,kernel_api}.rs`, `kernel/{symbol,input_snapshot}.rs`에서 성공한 book 평가와 실제 ledger submit 이후 심볼/sTF의 마지막 평가를 보존한다. CORE5×H1/H4의 최대10 lane, lane당256행·JSON128KiB이며 누락 수를 표시한다. 이 값은 표시 증거이며 신규 위험 승인에 쓰지 않는다.
- 원래 평가 시각·track/view·LevelEventKey·후보 종류·생성 거절/비용 포함 risk geometry·전체 package pin·국면/create 평가 원자를 `SCENARIO_EVALUATION/CREATION_REFUSAL/CREATION_PACKAGE/CREATION_ATOM`으로 전달한다. 현재 cut 시각으로 오래된 평가를 바꾸지 않는다. cold snapshot에도 같은 증거를 보존하며 과거 snapshot 필드 부재는 미확인이다.
- **실제 결함 추가 확인:** ViewSet 또는 last price가 없으면 `build_parts`가 `None`을 반환해 생성 평가 관측 자체를 빠뜨렸다. 같은 실제 decision 경계의 `UnavailableScenarioInput`을 연결해 MissingViews/MissingPrice/MissingViewsAndPrice를 전달한다. 입력 누락을 “후보가 없었다”로 꾸미지 않는다.
- WHYNOT 스키마는22→45열이다. Surface는 정확한 옛22열을 null로 확장하고 신규 완전 스키마를 읽는다. 중간 스키마·타입 변경은 거절한다. UI는 원래 평가 시각·누락 수·거절/조건 원문을 카드0 상태에서도 보여준다. `entry_allowed` 패키지 무효화 검사 통과를 최종 진입 허용으로 표시하지 않는다.
- 검증: kernel projection **7 PASS**(최종0.15s), package binding **42 PASS**(178.59s)+신규256행/128KiB 경계 **1 PASS**, 실제 가격 T67 gate **1 PASS**, JS 표시 **7 PASS**, Svelte **0 errors/0 warnings**, fixture 브라우저 **15검사 PASS/175 GET/변경 요청0/JS 오류0**. 시작 overlay를 실제 키 입력으로 닫고 해당 생성 평가를 스크롤해 시각 검토했다. 초기 DOM 성공만으로 가려진 화면을 통과로 취급하지 않았다. 모바일은 기존1034px 문서 폭이 남아 있고390px 반응형 완료가 아니다.
- 초기 package binding은32 PASS/10 FAIL이었다.9개는 fixture가 카탈로그에 없는0.39.0을 요구해 지원되는0.49.0으로 정정했다.1개는 체결 후 RoomFail을 패키지 무효화로 예상한 옛 기대였다. STRATEGY T66/T67과 실제 구현은 **각 stage 실제 주문가에서 room gate**, package review는 논지 무효화를 판단하므로 기대만 수정했다. frozen 선·pin·RoomFail·stage gate 검사는 유지했고 거래 정책은 바꾸지 않았다.
- 실행 중 Surface exe가 잠겨 Cargo bin 복사는 os error5로 실패했다. 그 호출에서 새로 컴파일된 `readmodel-3242f85a8ddf6bc6.exe`를 직접 실행해 **6 PASS**(0.03s)를 확인했다. Cargo 전체 성공으로 세지 않는다. 배포 순서는 새 Surface reader→새 native projection이며 이 절의 native/UI 운영 적용은 아직이다.

### I34-b: 과거 checkpoint의 byte-exact 물리 압축

`crypto-store/src/checkpoint/packed/{chunks,reader,writer}.rs`의 `CV3BP001`은 과거 단독 `CV3CP001`의 원래 바이트를 **직접 존재하는 단독 기준본 한 개**의 인증된 구간과 inline 바이트로 표현한다. 원장에 기록된 원래 path/byte수/tagged SHA는 그대로다. 원본이 있을 때는 원본을 읽고, 없을 때만 정해진 `.cpipc.packed` 사본에서 그 원래 바이트를 복원한다. 존재하는 원본의 손상을 다른 파일로 숨기지 않는다. 참조 사슬/순환·비정상 범위·caller 예산 초과를 거절하며 SHA/길이를 해독 전·중·후 확인한다. CV3CP002의 단독 basis가 이런 물리 압축일 때도 COLD 의존 파일을 모두 포함한다.

copy 전용 `archive pack-checkpoint`는 stopped writer의 원래 lease를 잠그고 기존 원장 seq의 source/basis를 읽는다. 기존 storage ownership/실제 Z5 peak/free guard를 적용하고 staging+최종 이름에 보수적으로2×상한을 예약한다. bounded CDC index로 쓰고, fsync→byte/hash 재판독→write-once 게시한다. 명령은 원본·basis·원장 행을 삭제/수정하지 않는다. 파일별 저장 이름/원래 포인터는 `pipeline/scratch/20261008_framework_repair/packed_readback.json`에 있다.

| 대상 원장 CP seq | 유지하는 basis seq | 의미 |
|---|---:|---|
| 2 | 1 | 이전 단독 checkpoint의 동일 byte/hash 압축 사본 |
| 1318~1322 | 1317 | 같은 연속 구간의5개 사본 |
| 1358~1360 | 1357 | 같은 연속 구간의3개 사본 |
| 1403~1407 | 1402 | 같은 연속 구간의5개 사본 |

**운영 14개 합:** 원본 **1,212,460,976 bytes**, 사본 **28,724,802 bytes**, 원본을 적법하게 retire한 뒤의 순 감소 가능량 **1,183,736,174 bytes**. **지금 확보량은0**이고 원본14개·basis4개 및 현재 basis `1ffd3c4e…e5b4e4`는 모두 남아 있다. Python COLD parser로14개를 직접 재구성해 원래 digest와 바이트수를 독립 대조했고 physical closure 재해시도 확인했다(13:19, 원장 seq/행수1519/1519). 이는 전체 운영 native COLD 복구를 수행한 결과가 아니다.

검증: Store checkpoint **13 PASS**(최종0.63s), native 원래 CP·packed CP를 포함한 original-unavailable COLD **2 PASS**(5.40s), native live checkpoint recovery **41 PASS**(6.54s), Python COLD **10 PASS**(0.69s), runtime live lib clippy PASS(38.18s). 격리 packed fixture는 원본 없이 사본+basis만으로 복원, 기존 byte/hash로 재인코딩 일치, 변경/누락/범위/byte budget 거절, 실제 후속 native Tape cut/원장 summary 동일성을 검사했다. source 삭제를 운영에서 한 것은 아니다.

**retirement 조건 미완:** ARCH §3-6의24h reader grace와 보존/압축 수신증, 정확한 원본 파일 제거의 명시 승인, 새 reader 배포가 필요하다. sidecar mtime만으로 수신증·grace 시작을 증명하지 않는다. 최신48/일30/월 SOR 보존 선택과 모든 retained pointer의 basis 폐쇄도 자동 정비에 결합해야 한다. 원본은 지금 제거하지 않는다. 월 SOR는 COLD 확인 조건도 유지한다. 이 압축은 과거 공간 회수 수단이며 ZoneBook/revision·history RAM plateau나 앞으로의 무한 증가 해결을 대신하지 않는다.

### 제어·봉인 보고와 검증 도구 보완

Tape `P0Pressure` 후 실제 Published에서도 `error`가 남는 보고를 `TapeMaintenanceObservation`으로 분리했다. 새 성공 종료를 실제 관측했을 때만 현재 오류를 해제하고 실패 수·마지막 실패는 보존한다. idle poll/옛 성공으로 지우지 않는다. 표적1 PASS, 운영 미배포다.

`activation_inbox_operator inbox is missing`의 파일 경로는 실제 config의 `data/runtime_v3/control_inbox.sqlite3`다. 기존 writer는 명령을 최초 append할 때만 스키마를 만들었다. **명령을 만들지 않고 빈 transport만 준비하는** 단일 writer 함수와 `./ctl bot prepare-inbox --backend native`를 추가했다. 기존 파일/이력을 덮지 않고, 기존 Z5/page/journal/free guard를 적용한다. runtime의 원래 소비 cursor 검사·킬·registry generation은 그대로다. 자동 시작 시 조용히 재생성하지 않는 명시 준비 명령이다. 현재는 소스/격리 검증만 완료했으며 운영 파일 생성은 후속이다.

Python 첫 수집은 `crypto_contracts` import 경로 누락으로 실패해 기존 `python/src`를 명시했다(설치0). 이후66 PASS/2 FAIL은 이미 cfg(test)로 격리된 activation fixture와 구현된 RO recovery/COLD reader를 오래된 스캐너 allowlist가 인지하지 못한 것이었다. 각 실제 reader와 부모의 `#[cfg(test)]` 연결을 확인해 정확한 경로만 등록했다. 단일 SQLite connection owner·외부 테이블 쓰기 금지·원래 caller 제한은 유지한다. 최종 관련 **68 PASS**(2.71s), prepare는 명령0/activation0/원장·lifecycle 미변경 및 기존 파일 byte 보존을 확인했다.

JSON schema generator는 Windows에서도 LF를 쓰도록 수정했다. 생성 WHYNOT의 CRLF로 발생한 `git diff --check` 오류는 재생성 후 해결했다. Python COLD 대상 safety invariant PASS. 새 bootstrap 및 이후 변경은 최종 대상 검사에서 추가한다.

13:24~13:27 후속 실측: read-only `maintain --plan --json` exit0의 Z5는 **3,201,168,137/3,221,225,472B**, 잔여20,057,335B였다. 이후 승인된 복구 작업 범위에서 단일 CLI의 dry-run→prepare-inbox를 실행했고 **28,672B**의 빈 transport를 생성했다. RO SQLite: operator0·activation0·integrity_check=ok. 원장/킬 명령을 append하지 않았다. 이 파일을 포함한 계산상 Z5 잔여는20,028,663B이며 추가 census 전 별도 실측으로 부르지 않는다. 수정 Python 대상 safety invariant PASS 및 `git -c core.safecrlf=false diff --check` PASS다. core.safecrlf는 줄바꿈 변환 경고만 끄며 whitespace 검사를 완화하지 않았다.

## 11시 저장 구조 보완 — 인증된 단독 기준본의 토큰 재사용

`crypto-store::checkpoint`에 `CV3CP002`를 추가했다. 변경되지 않은 typed token 구간은 검증된 단독 `CV3CP001`의 offset/row 범위와 SHA-256로 참조하고 변경 구간만 기존 Arrow IPC/ZSTD로 저장한다. 일반 `write_checkpoint`의 기존 byte/hash 형식은 유지한다. 도메인 owner의 가격/ATR/revision/이력/핀을 축소하지 않고, 기존 caller token/text/scalar/frame/depth 및 복원 owner 검증을 계속 적용한다. 기준본 사슬은 허용하지 않는다. 기준본 인덱스는 고정폭 vector의 실제 capacity 합을 caller byte ceiling으로 제한하고 파일 전체를 메모리에 적재하지 않는다.

resident는 새 directory 후보가 아닌 복구에 사용한 원장 pointer 또는 그 파일이 인증한 단독 기준본을 선택한다. decision·catchup·quarantine·종료 CP 모두 같은 저장 경로를 사용한다. 현재 Z5 동적 쓰기 상한, 실제 쓰기 전 byte 검사, fsync 후 immutable publish, 성공 뒤 원장 pointer 순서를 보존한다. COLD publisher/reader에는 기준본 목록 폐쇄와 누락/변조 거부를 연결했다. 아래 운영 검증에서 적용했으며 기존 파일/원장 행을 수정하지 않고 새 CP·포인터만 원래 writer로 추가했다.

읽기 전용 release 측정(`checkpoint_reuse_measure`): 기준본 `95af94ef…084c8`, 원본 `1ffd3c4e…e5b4e4`의 52,195,158 token 전체를 새 encoder의 byte counter에 통과시켰다. 원본 87,654,016bytes → 새 형식 **3,674,648bytes**, 인덱스 capacity **1,835,008bytes**. 기준본 인덱스 준비 4,227ms, source 인증/재인코딩/재인증 측정 8,083ms. 새 checkpoint 파일 게시나 typed native 복원 성능 결과로 확대하지 않는다. source를 삭제/이동하지 않았고 파일 복사나 전체 JSON 재료를 만들지 않았다.

검증: Store checkpoint **11 PASS**(0.47s): 길이가 달라진 prefix·중간 변경·새 tail 후 복원→원래 standalone 형식 재인코딩 digest 일치, 128-bit/float bits 보존, 파일/확장 token/text/caller owner 상한, 미게시 partial 정리, 기준본 누락/변조/다른 root·참조 위치/hash·경로 탈출·trailing 거절. Native `live_decision_session checkpoint::` **41 PASS**(6.86s): 새 형식을 포함해 CORE5 미게시 buffer·원본 receipt·active/retained/sealed Tape 복원과 quarantine 재CP/재복구, pending 단일 소비 및 기존 원장 chain 보존. Python COLD publisher **9 PASS**(0.53s), runtime/store lib clippy PASS, Python safety 및 diff whitespace 검사 PASS. COLD native absent-origin 격리 검증과 실제 resident 재개는 후속 기록에서 판정한다.

남은 경계: 이미 쌓인 약 3.13GB Z5 원본은 그대로다. 이 수정은 앞으로 쓰는 CP의 중복을 줄이는 것이며 최근48/일별30일/월 SOR 보존·기준본 교체/압축 및 bounded history/RAM과 장기 증가 정지는 아직 인수하지 않았다.

형식 호환성: 첫 `CV3CP002` 원장 포인터 게시 뒤에는 그 decoder를 포함한 binary가 필요하다. 기존 단독 파일은 계속 읽지만, 예전 `CV3CP001` 전용 binary로 새 포인터를 복구할 수는 없다. 전략 패키지 교체/rollback과 checkpoint reader 배포는 구분하며 binary 수정/rollback에도 신형 reader를 유지해야 한다.

추가 확인: `resident_bootstrap` **10 PASS/1 ignored**(11.76s), `resident_seed_loading` **3 PASS**(3.76s). 새 참조형 파일의 전체 native COLD 시험은 원래 namespace를 unavailable로 만든 격리 환경에서 원본 RunKey/원장/후속 Tape cut/pending·summary를 복원했고, receipt에 있던 기준본 파일을 빼면 명시 거절했다. ignored full CORE5 장기 시험을 실행한 것으로 기록하지 않는다.

### 11:44~11:59 같은 원장 운영 적용

release 빌드 16m45s/exit0, 파일 45,199,872bytes(11:42:40). 원래 genesis SHA `287c3734f4f00d55509c272284460f28061e2520919eccb1c9b389804f8de2d4`, descriptor `d24182a3fd1eb1bb37db46f0778f85d18c543ae7672e60e371b6aef96d5ad2fb`, resident config `3929f8148f70f529daf7ffdf3cba5f7f5cc03d4f7c4e2822b4883a8580dc7e08`를 기동 직전 대조했다. RunKey `a122dda6…6ba56dd`, engine v58/패키지 1.0.11/H1·H4/kill epoch1을 유지했다.

첫 PID31032는 원래 standalone CP seq1454를 복구했다. 기준본 `1ffd3c4e…e5b4e4` 87,654,016bytes의 인덱스 실제 capacity 1,835,008bytes·준비6,816ms. 새 Market CP `bd150dcc…4885e9` 1,663,501bytes를 게시했다. 복구 중 stop 요청 뒤 34,115ms에 Closed/Decision·runtime/projection 오류0으로 종료했다. decision cut은 기존2,986 그대로이고 pending345이므로 이 실행만으로 현재 cut 도달을 주장하지 않는다. 종료 CP `0341fdff…508c1f` 2,083,040bytes, 보고 `resident-f65b7ad64b8b4a0583d783dcfd948218.json`.

두 번째 PID16520는 그 새 CV3CP002 seq1456에서 복구했다(artifact 인증/해독8,496ms, owner1,901ms, Tape/원장17,094ms). 11:50~11:58 Surface의 현재 native cut·PublicWS/MarketWS/Depth Ready·CORE5 OrderbookL2 Ready를 확인했다. 복구 대기 CP 1.99~2.01MB에서 현재 cut CP 10,229,445→10,242,384bytes로 증가했다. 11:58 stop은 **21,879ms**, 최종 Closed/Decision, cut3,058/pending2/CP6, runtime/projection 오류0이다. 종료 CP `cc6b2ec3bf7d0499ceddc5057c9e726dc09d195520d5de102d2ba7134e0f58db` **10,349,133bytes**, encode/publish4,047ms·총4,520ms. DecisionHash `8c4fb3272e5d0b4d0243b01eb6a6c5304bdcc81373d5cdd2aed48aca41d06f9b`, chain1475, KILL_ENTRIES/epoch1, 열린 재고0·net0이다. 보고 `resident-767fe6e325584be79c42324cb67f64ec.json`.

이 보고의 `activation_inbox_operator inbox is missing`는 남아 있다. Tape 정비는 last_outcome=Published/dispatches3/종료된 worker3이지만 과거 P0Pressure(error/last_failure/worker_failures1)가 함께 남아 있어 현재 장애와 이력 구분을 추가 점검한다. 성공 봉인만으로 이 보고를 오류0이라고 표시하지 않는다. 12시 읽기 전용 ctl은 native 미가동·lease 해제, maintain plan의 Z5는 **3,172,443,335/3,221,225,472bytes**다. 원본 삭제·이동·상한 상향·kill 해제는 없으며 8MB 초과 경보/보존·회전과 장기 plateau는 계속 열린 인수다.

## 10:11~10:25 후속 — WS 운영 복구와 Z5 체크포인트 거절

WS 보완 release 빌드는 10:10:42 완료(10분 20초, 45,185,536 bytes)했다. 10:11:16 같은 상태 재개(PID 9716, `resident-8c85ac37426e40e4a66aec689c6c97d0.json`) 뒤 약 30초에 public loop에 도달했다. 10:13 Public/Market WS 모두 Ready와 새 decision, 10:14에는 Depth worker와 CORE5 `OrderbookL2` 모두 Ready를 확인했다. 이전 watch/drop을 초기화한 뒤 **실제 새 소켓 입력으로 복구한 증거**다. 호가 복구 직전 AwaitingData만으로 별도 Depth 결함을 단정하지 않았다.

10:15:03 정상 정지: **14,047ms**, Closed/StopFile, confirmed_phase Decision, 2,954 cuts, pending 7, CP 5, runtime/projection error null. 마지막 decision `1791422048220591`, chain seq 1,374/hash `10b84bf1f891d012f1f3b0d51e8a6c742719255d7d43874f4c45ff8e159796cc`. 마지막 artifact `95af94ef8c464d12981d9572d931e05ca78dd86283961781021f5f73e94084c8` 87,420,736 bytes, encoding 2,248ms, capture/검증 235ms, 총 2,546ms였다. 원본 prefix가 달라진 CP에서는 Tape 인증 약 8.4~8.7초가 그대로 수행됐다. 원본 genesis/descriptor/config hash, RunKey, fingerprint, KILL_ENTRIES/epoch 1 유지. 캠페인·보유 수량은 0. `activation_inbox_operator inbox is missing`은 별도 미완 사항이다.

새 Tape manifest generation 9/job `eacbe2015a595eefca2a097391f1a07c`도 독립 대조했다. `tape/20261008/00-0000`~`00-0003.arrows` 4개 원본의 각각 SHA256·bytes, Parquet의 SHA256·bytes, 합 1,764행의 순서·전체 Arrow 값이 일치했다. 원본 제거 없음. 여러 원본을 명시된 순서로 합치는 읽기 전용 감사 스크립트와 기존 설치된 `py -3.12`/PyArrow를 사용했다. 최초 단일 원본 전용 감사의 assertion 실패는 봉인 실패가 아니며, 뒤의 전량 대조로 확인했다.

**다음 복구 중 stop 표본은 실패다.** 10:15:28 PID 31052(`resident-c316ae0f9e36488b8ccb3bbcd3c9539f.json`) 재개 후 `resident checkpoint budget: publication exceeds physical zone peak`로 FAILED/RecorderEnded/Market에서 끝났다. CP 0, 기존 2,954 cuts/pending 8. CLI 정지 2,774ms/exit 0을 정상 종료 인수로 세지 않는다. 원본은 유지했고, 10:19 ctl에서 native 미가동·lease 해제를 확인했다.

원인 경로는 `ResidentServices::validate_checkpoint_publication` → `checkpoint_budget::validate_publication`이다. 실제 파일 대신 설정된 **최대 768MiB(805,306,368 bytes)**를 매번 새 파일의 예상 사용량으로 요구했다. 10:24 read-only `maintain --plan --json` exit 0: Z5 사용 **2,431,994,061**, 상한 **3,221,225,472**, 잔여 **789,231,411 bytes**. 실제 약 87MB CP는 들어갈 수 있으나 최대치 예약은 초과였다. 원본/부분 파일/보관본을 합산하는 가드 자체는 유지해야 한다.

수정은 측정한 잔여 구역 용량과 기존 파일 상한 중 작은 값을 **기존 streaming HashWriter의 사전 쓰기 한도로 전달**한다. 원장 pointer 앞 fsync·digest·hard-link 게시 순서는 유지한다. 초과 파일은 게시하지 않으며 자신이 만든 staging만 기존 RAII가 정리한다. 부분 측정·디스크 preflight 실패는 계속 거절한다. genesis의 seed/aux/initial 3개 사전 예약은 기존 엄격한 계약을 유지한다. 거절 로그에는 used/planned/cap 또는 available/required bytes를 넣었다. 정상/복구/입장 승인/종료의 모든 resident CP 호출이 이 한도를 받는다.

경계 시험은 실제 파일 인코더를 사용해 원본 두 개(합 8,192 bytes)를 보존한 채 12,288-byte 구역의 남은 4,096 bytes 안에서 작은 CP 게시·전체 복원을 확인했다. 큰 CP는 `file bytes`에서 거절, pointer/남은 staging 0, 디스크 여유 0은 거절했다. checkpoint budget 1 PASS, resident bootstrap 10 PASS/대형 codec 1 ignored, seed loading 3 PASS, runtime lib clippy PASS. 운영용 보완 release는 현재 빌드 중이다.

**이 수정은 장기 저장 완료가 아니다.** 현 checkpoint 30개만 2,430,609,456 bytes이고, 48개 × 약 87MB는 Z5 상한을 초과한다. 최신 48개가 보존 대상인 동안 단순 TTL 삭제로는 해결되지 않는다. 원본을 이동/삭제하거나 상한을 올리지 않았다. 증분·공유 불변 이력 저장, 거래 owner의 정확한 bounded state, 월 SOR와 일/시간 파생본 보존·복구의 실제 연결을 함께 완성해야 한다. 전체 history를 반복 저장하는 상태를 plateau로 보고하지 않는다.

후속 읽기 전용 조사에서 30개 모두 원장 `Checkpoint.state` 또는 원래 seed/auxiliary에서 참조하며 missing pointer·미참조 CP는 0이었다. 처음 진단 스크립트가 잘못된 `file` 필드로 조회한 결과는 폐기했고, 실제 `CheckpointRecord.state` 계약·필드 집합·포인터 1개 이상 검증을 적용한 뒤 대사했다. CP 두 개 `2c64176a…eb8ea5`→`95af94ef…4084c8`의 압축 프레임 SHA 비교에서는 12,723개/87,318,936 IPC bytes 중 동일 프레임이 0이었다. 현재 고정 token 수 프레임은 앞쪽 owner 길이 변화가 뒤의 프레임 경계까지 이동시킬 수 있다. 따라서 단순 compressed-frame dedup만 붙여 저장 문제가 해결된다고 가정하지 않는다.

장기 변경의 구체 경계: `stream/series`는 ATR·gap 인덱스까지 보존하고, `ZoneBook::resolve_zone`는 화면 lookback 밖의 live zone도 다음 member 배정에 읽는다. `pivots.rs`의 pivot은 `retires_at=None`, naked POC는 첫 재방문까지 유지한다. 화면의 180/365일 lookback만으로 거래 owner를 삭제하면 다음 LevelId/구역 배정이 바뀔 수 있다. 먼저 불변 원래 history와 native 이후 변경을 별도 인증된 원본/증분으로 나누는 저장 표현을 검토하고, resident 메모리에서는 실제로 미래에 참조되지 않는 state만 원본 핀과 정확한 recurrence를 보존해 압축해야 한다. baseline/reference 손상·경로 탈출·cycle·최대 복원 크기·cold bundle의 reference closure 및 후속 cut 동치가 인수 조건이다. 이는 구현 완료 주장이 아니다.

### 10:37~10:47 운영 인수 결과와 현재 정지 상태

Z5 잔여 용량 전달을 포함한 release 빌드 PASS(12분 05초, 10:36:54, 45,187,072 bytes). 이 소스의 운영 배포·검증은 아래와 같다.

| 실행 | 관측 결과 |
|---|---|
| 10:37 PID 25076, `resident-263f4615757745eb8f7ced7dbd2dceb5.json` | 원래 CP seq 1402로 복구. 기존 거절 지점을 넘어 87,321,184-byte 파일과 원장 CP seq 1403 게시. 복구 중 stop **20,979ms**, Closed/StopFile/Market, runtime/projection error null, 2,954 cuts·pending 144·CP 2. 마지막 artifact `348d126755607dcf9786bc415cbd8757e026e841225a22dd2be0cc3670cacffe` 87,468,800 bytes/seq 1404에 pending 상태 보존. 총 checkpoint 13,235ms. 이전 decision/hash 그대로 유지 |
| 10:38:49 PID 19348, `resident-5f1a43e33430445584262b1cf2c7e161.json` | **위 복구 중 종료 파일 seq 1404에서 다시 복구**. artifact 해독 4초대, owner 1,156ms, Tape+원장 10,631ms, recorder 전체 15,839ms. 새 현재 cut 및 Public/Market/Depth 새 수신, CORE5 OrderbookL2 Ready. 10:46:11 heartbeat/decision age 각각 3초, autotrade_on=false |
| 10:46 정상 정지 | **15,622ms**, Closed/StopFile/Decision, 2,986 cuts·pending 7·CP 6, runtime/projection error null. 마지막 decision `1791423968235764`, hash `8da0e51d11c41e01cb55b925bf87801f953e627cf21128a184989228f46bbe64`. 종료 artifact `1ffd3c4e9521bd28ba31c34e9259d6b3a548dbe882165689153fcf0cece5b4e4` 87,654,016 bytes, encode 2,664ms/capture 315ms/총 3,053ms. 종료 시각 `1791424000836154`. 이후 ctl에서 native 미가동·lease 해제 확인 |

10:38:51 genesis SHA `287C3734F4F00D55509C272284460F28061E2520919ECCB1C9B389804F8DE2D4`, original descriptor SHA `D24182A3FD1EB1BB37DB46F0778F85D18C543AE7672E60E371B6AEF96D5AD2FB`, resident config SHA `3929F8148F70F529DAF7FFDF3CBA5F7F5CC03D4F7C4E2822B4883A8580DC7E08`은 처음과 같았다. 킬 해제·새 genesis·운영 원본 이동/삭제는 없었다.

**현재 native는 저장 구조 후속 작업을 위해 정상 정지 상태다.** 10:47:55 Z5 사용 3,131,834,813 / 상한 3,221,225,472 bytes, 잔여 **89,390,659 bytes**다. 전체 CP 하나 정도의 여유이므로 지금 형식으로 다시 상주하면 반복 checkpoint 중 실제 상한에 도달할 수 있다. 프로세스를 켜 두고 이를 저장 인수 성공으로 넘기지 않았다. 최신 checkpoint·원장·Tape는 그대로 보존한다.

정지 뒤 10:48 기존 설치 PyArrow를 사용해 같은 52,109,353-token CP를 **메모리에서만** 재프레이밍/압축했다. 운영 CP 작성·수정은 없었다. 원래 파일 87,420,736 bytes. Python 대조군(4,096 rows/ZSTD 3)은 82,719,928 bytes/2.610초였으므로 Rust 인코더와 같은 바이트/속도라고 가정하지 않는다. 16,384 rows/3은 66,465,776 bytes/3.015초, 65,536 rows/3은 62,056,688 bytes/3.094초, 65,536 rows/9는 56,360,568 bytes/9.578초. 가장 큰 raw frame 1,735,824 bytes로 기존 4MiB 이내였다. **프레임 확대·압축 레벨 변경만으로는 ≤8MB/48개 보존·현재 잔여 문제를 해결하지 못한다.** 이를 임시 상한 우회로 배포하지 않았다. 다음 저장 구현은 전체 불변 이력의 반복 저장 자체를 제거하는 쪽이어야 한다.

## 승인 후 운영 검증 — 09시 실행

- 09:00~09:01 Surface 정식 helper teardown→빌드→ensure. 새 Surface PID 8908, 공개 book relay PID 12560. `ui/desk/dist` 운영 Vite 빌드 적용, Svelte 생성 타입 갱신. `crypto-surface` Cargo build PASS(3.56초). 실제 `/control`에서 heartbeat/decision 시각 분리, 기존 8열 map을 null 확장해 읽는 것을 확인했다. 9103 제어면은 건드리지 않았다.
- 기존 native PID 35096을 `./ctl bot stop --backend native`로 정상 종료: **43,804ms**, exit 0, 09:02:09 KST. 보고서 `resident-468d94ab46c641c4b145f7a36ca83964.json`: CLOSED/StopFile, 2,881 cuts, CP 15, runtime_error 없음. 마지막 chain seq 1,302/head `cf2136bb8f3e84dd792194d0f63225c1a2c26b6741d8b17aab148eeeeac595cd`, authority Entries/epoch 1. 이는 이전 binary의 정상 운영 정지이며 새 복구 중 stop 인수를 대신하지 않는다.
- 기존 상태를 보존하고 native Cargo build PASS(6.86초), 09:06:38 `./ctl bot start --backend native`: PID 28008, 보고 경로 `resident-91b742c6c0ed480f9e8842d6f6776da9.json`. 원본 인증 21,428ms, ledger/Store 연결 54,493ms, Tape 범위 인증 41,334ms, recorder 복원 223,841ms, publication history 14,378ms, 시장 정합 조립 78ms 뒤 공개 입력 loop에 진입했다. **새 실시간 판단 cut 도달은 이 표본에서 아직 미확인**이다.
- 시장 정합 대기 중 원래 cut을 보존한 재CP `1da41b12eb2bc3285598148b814bbec59ad8d79356d8aac00b2dc631f606c01b.cpipc` 86,982,512 bytes 게시, encode/publish 23,290ms. physical 파일 시각 09:14:42 KST, 이후 health의 CP writes=1 관측. 신규 cut이나 주문 증거로 세지 않는다.
- 두 번째 artifact `e6afa7a2e365dc09803b1fd4cf57deae3649a5e355b2655f4f58ead5a6ff1b96.cpipc` 87,011,472 bytes, encode/publish 27,807ms. 이는 전체 capture/검증 시간을 포함하지 않는다. 09:17:45 복구 중 정지를 요청했으나 **124,361ms 뒤 ctl의 120초 유예 초과 taskkill /F**로 끝났다(09:19:47). ctl exit 0이어도 graceful 인수 실패다. 09:23 재조회에서 native 미가동·원장 lease 해제 확인. 이 실행의 새 판단 cut은 관측하지 못했다. 원장/체크포인트를 새 genesis로 교체하지 않았다.
- 배포 전후 구분: `data/archive/_manifest/h.json`에는 이미 **7개 verified 보관 작업**(원본 삭제 시각 전부 null)이 있었다. `data/lake/tape/_catalog.json`과 Parquet 7개도 존재하며 최초 파트 파일 시각 03:04:50 KST. 따라서 Claude 인계의 "운영 봉인 성공 0"을 현재 상태로 계속 반복할 수 없다. 모두 이번 native 배포 전 생성됐고 새 EOF 수정의 운영 성공으로 귀속하지 않는다. 이전 종료 보고서의 P3 dispatch 3,526/worker failure 3,512, last outcome Published/last failure P0Pressure는 성공과 반복 대기가 함께 있었음을 보여 준다. 해당 파일들의 독립 hash/readback 대사는 후속이다.

배포 전 원본 기준 SHA256: genesis `287C3734F4F00D55509C272284460F28061E2520919ECCB1C9B389804F8DE2D4`, original-input descriptor `D24182A3FD1EB1BB37DB46F0778F85D18C543AE7672E60E371B6AEF96D5AD2FB`, resident.toml `3929F8148F70F529DAF7FFDF3CBA5F7F5CC03D4F7C4E2822B4883A8580DC7E08`. RunKey `a122dda611a7a8f78a618588a7c7ef4aeba66450f41d95b03edc62236dba56dd` 유지, fingerprint `7b71d2fb9fa791e0e0662e1c53f4db794b3362abc9c4877e2bc1f6fb4e9310b8`. 최종 종료 시 재대사 필요.

### 복원 비용 후속 수정(아직 운영 미적용)

`Kernel::restore_captured_owned_state`가 원본 seed 전체 지도/lineage를 재계산한 다음 인증된 checkpoint의 지도 owner로 교체하고 있었다. 원본 BarBook 정규화·source hash와 전체 config/context binding은 그대로 산출하되, **복원 전용 비공개 history는 거래 읽기/append/capture를 거부**하고 실제 checked owner import에서만 사용 가능 상태가 되도록 바꿨다. 원본 seed·schema·ledger pointer·ATR/zone/held/pending 검사는 그대로다. wire/RunKey/전략 의미는 바꾸지 않는다.

수정본 격리 시험: physical legacy/compact checkpoint와 다음 native cut 동일성 2 PASS(0.42초), resident 원본/companion/sealed/cold replica·변조/예산 거부 10 PASS(30.01초), 대형 원본 codec 시험 1 ignored. 운영 중 exe 잠금으로 Cargo bin 복사는 실패했고 새 시험 exe를 직접 실행했다. 이후 작은 내부 read guard 보강과 복원 단계별 시간 로그는 재빌드 검증 중이다. 이 소스 수정의 운영 성능 개선은 아직 측정하지 않았다. 기존 unoptimized debug resident의 비용과 비교할 release 빌드를 같은 `rust/target`에서 `--locked --offline -j 2`로 시작했으며, debug/release 판단 신원 대조 전 운영 profile은 변경하지 않았다.

09:19 강제 종료 후 추가한 경계: ready FIFO drain에서도 sibling supervisor에 yield, native driver가 동일 operator stop 파일을 동기 작업 경계에서 직접 확인, checkpoint/handoff가 끝난 뒤 다음 admission/poll/정기 checkpoint를 시작하기 전 재확인한다. 이미 시작한 원자적 native cut이나 checkpoint는 중간에 잘라내지 않는다. 종료용 최신 joint checkpoint 의무도 유지한다.

`sink/restore.rs`의 “Verify once” 경로는 실제로 매번 전체 Tape를 스캔하고 있었다. 이제 같은 독점 writer·동일 cut·동일 prefix digest/next sequence·이전보다 늦은 관측 시각에 한해서 성공한 물리 검증을 재사용한다. 새 metadata 한 행, 다른 cut, 이전 시각이면 다시 원본을 인증한다. persistent DTO나 원장에는 이 캐시를 저장하지 않는다. 시장 checkpoint의 capture/검증 시간과 원장 pointer 확정까지의 전체 시간을 별도 로그로 추가했다. 이 추가 수정은 아직 운영 미적용이며 시험 중이다.

### 09:35 재개 및 추가 검증(진행 중)

- debug 보완본은 같은 상태로 09:35:37 시작(PID 26952, `resident-e2ce2f115a20427f94f10b9946654ebb.json`). 초기 설정 4,854ms, 원본 인증 22,246ms, ledger/Store 연결 56,362ms, Tape 범위 인증 42,540ms. checkpoint seq 1,319의 실제 artifact 해독 53,390ms, native owner 복원 11,749ms 통과. 전체 복구 완료·실시간 cut·stop 결과는 아직 대기 중이다. 이 측정 중에는 별도의 release 컴파일이 진행 중이었다.
- 상태가 변하지 않은 완료 checkpoint 직후 정지가 관측되면 같은 종료 checkpoint를 반복 인코딩하지 않는다. 기존 `close_checkpointed`를 사용하며 resident handoff/arming/admission도 이를 무효화하도록 보강했다. 입력·평가·control·native owner 변경 뒤에는 재저장이 필요하다. close의 원본 Tape/시각/확정 상태 검증은 유지했다.
- recorder 단위 60 PASS(8.51초), 변경된 Tape EOF 거절을 포함한 checkpoint 통합 41 PASS(12.95초). 중복 종료 저장 변경 후 시장 복구·종료 17 PASS(3.06초). 최신 physical legacy/compact+후속 cut 2 PASS(0.28초), owned history 1 PASS(0.12초), resident 원본/companion/cold/sealed 10 PASS(17.21초), 대형 codec 1 ignored. stop이 `advance` 중 도착했을 때 다음 admission checkpoint를 시작하지 않는 시험과 sibling stop 시험 2 PASS(0.01초). 마지막 두 경계의 의미는 같고 helper 추출/해당 시험은 09:35 binary 이후 소스다.
- **골든 회귀는 성공으로 보고하지 않는다:** 저장된 expected는 v8, 현재 실행은 다른 fingerprint여서 두 실제 벡터가 `FingerprintBumped`로 실패했다(152.27초). 원래 expected/refreeze 이력은 수정하지 않았다. 현재 debug 결과를 release와 직접 대조할 별도 기준으로 보존한다: fx0918b decision `f4e4c6f5784d1eaa10b7e68a7265018686561cf65ef33d81118741971a7cb69a`/49 transitions, btc_2026_08 `3ba6b1b71beffe6979fa866932ce9ff7f285fbdab7f63d4452614edea6584011`/3,460 transitions. 두 벡터 모두 내부 병렬 2회 결과는 일치했다. 정본 골든 갱신의 인수는 미완으로 남긴다.
- 기존 Tape archive 7개를 **독립 읽기 전용** 검증했다(`verify_tape_archive.py`, 4.85초): 원본과 보관본 각각 SHA256·bytes 일치, 총 146,186행의 row count 및 전체 Arrow 값 일치, 모든 `source_removed_at_ms=null`. manifest 상태만 신뢰한 결론이 아니다. 운영 새 봉인의 증거와는 구분한다.
- ctl durable authority가 미확인인 이유도 읽기 전용으로 확인했다: 현재 원장에는 `AuthorityChanged` 행이 없어서 그 행만 조회하는 CLI가 `None`을 반환한다. 다른 저장소의 authority로 보완하지 않았다. native 보고의 내부 `Entries`는 **`KILL_ENTRIES`**(신규 위험 차단)이며 진입 허용 상태를 뜻하지 않는다(`crypto-domain/src/authority.rs`).

### 09:44 정상 종료와 09:49 release 재개

09:35 debug 실행은 복구 중 stop을 **81,939ms에 정상 종료**했다(09:44:03.943). 보고서 Closed/StopFile, confirmed_phase=Market, 2,881 cuts·pending 95, CP writes 1, runtime/projection error null. artifact `83544855a8dd633a27659e0b1d9aaede4a9eb26debe551870c37eec5ff3d772e` 87,008,592 bytes, 원장 pointer seq 1,320. 실제 Tape 인증 104,141ms, capture/검증 106,291ms, encode/게시 25,081ms, pointer 확정까지 총 131,435ms였다. **한 CP가 120초보다 길므로 이 정지 표본 성공만으로 모든 시작 위치에서의 상한을 입증하지 않았다.**

release 1차 전체 빌드는 31분 04초에 완료됐다. 기존 `rust/target` 사용, release 산출 2,419파일·1,835,244,054 논리 bytes, 당시 C 여유 237,747,740,672 bytes. 의존성 설치 없이 locked/offline 빌드다. 실제 현재 두 골든 벡터의 debug/release 결과를 직접 비교해 RunKey·fingerprint·Tape hash·DecisionHash·전이 수·중간 3개 checkpoint hash가 모두 일치했다(`compare_profiles.py`). release 골든 실행 20.96초, 동결 v8 기준에는 동일하게 2 FAIL(FingerprintBumped)/1 PASS이며 기준 갱신하지 않았다. release 물리 복구 2 PASS, 원본/cold/sealed 10 PASS/대형 codec 1 ignored. 시간은 동시 빌드가 있는 단회 관측이라 ARCHITECTURE의 정식 성능 예산 잠금 측정으로 세지 않는다.

`scripts/ops/crypto_ctl.py`의 native 정식 실행 파일을 `rust/target/release/crypto-runtime[.exe]`로 변경했다. debug fallback이나 새 실행 토글은 없다. CLI 계약 시험 34 PASS(1.33초), 해당 Python safety invariant PASS. 새 프로세스를 시작하기 전 이전 native 미가동/lease 해제를 확인했다.

09:49:20 release 시작(PID 33044, `resident-fd5b135ecea04808b6e30703c9cc408e.json`). 이 1차 release는 09:23 컴파일한 복원 최적화와 앞선 row/selector/EOF 수정이다. **뒤에 추가한 정확한 EOF 캐시·직접 stop 경계·종료 CP 재사용을 포함하는 최신 release는 별도로 빌드 중**이다. ledger/Store 연결 7,035ms, Tape 범위 5,388ms, artifact 해독 5,059ms, native owner 1,649ms, Tape+durable suffix 14,252ms, recorder 전체 21,105ms, publication history 2,621ms, 시장 정합 10ms 뒤 약 43초에 공개 loop에 도달했다. 첫 artifact 인코딩 3,308ms/87,005,328 bytes.

**09:51:34 읽기 전용 실측: 같은 원장의 새 native cut 전진 확인.** `decision_at_us=1791420683106587`, DecisionHash `d982c03786668e7b4f3355e9279a0fedfe7e5ee296fa17a8542a3fcc03009537`, chain seq 1,324. Surface decision/heartbeat age 10초, RunKey·fingerprint 기존값 유지, cardbook gen 2,934/state EMPTY/total 0. 실제 카드를 UI에서 만들어 보완하지 않는다. 내부 authority Entries/epoch 1, autotrade_on=false는 그대로다. 새 genesis 없이 정지·복구·백필·현재 판단으로 연결한 운영 증거이며 아직 새 운영 봉인 및 최종 보완본의 두 번째 정지·재개 인수는 진행 중이다.

09:49 직전 genesis/original-input descriptor/resident.toml SHA256 모두 위 배포 전 기준과 같았다.

### 09:51 새 봉인·실제 checkpoint 및 09:58 정상 종료

이번 release 실행에서 Tape archive manifest가 generation 7→8로 전진했다. 새 job `50f530b1779dcb4eba8662a286af3232`, 원본 `tape/20261007/23-0000.arrows`, 23,100행을 별도 읽기 전용 스크립트로 다시 대조했다(1.26초). 원본·Parquet 각각 SHA256/bytes, 행 수, 전체 Arrow 값이 일치했다. source 57,513,352 bytes/SHA `7bd92026f20d80bac248fd130eb0d85d0efa13a60f8622e262974d692f468284`, Parquet 3,112,260 bytes/SHA `de6e9e83c1339f0575b18fac4efac7af2f0d2b2c74e16db35ce82531d006daf5`. `hour_complete=true`, ingest seq 146,187~169,286, source_removed=null. 앞선 7개와 달리 **이번 재개 뒤 새로 성공한 운영 봉인**이다.

09:51 physical checkpoint `6be0b7945c455b48b6be5ffc652b3afa8cd91677a4382ec0ba23479e3f76fccd`를 읽기 전용으로 조사했다(87,322,448 bytes, 52,047,903 tokens, text/binary 32,307,832 bytes). CORE5 모두 selector `last_emitted=1791420600000000`, backfill `through=1791420660000000`, `finished=true`로 **마지막 실제 mark의 open+1분과 완료 경계가 일치**했다. bar/mark buffer 각 250행을 포함한 전체 저장 버퍼 표본에서 cutoff 이후 available_at은 없었다. 이는 이 checkpoint의 실측이며 모든 미래 저장에 대한 증명으로 확대하지 않는다. history section은 48,322,183 tokens/17,962,169 text bytes로 03:58보다 증가했으므로 장기 plateau 미완 판정은 그대로다.

09:58:02 종료 보고서 `resident-fd5b135ecea04808b6e30703c9cc408e.json`: **17,969ms graceful**, Closed/StopFile, confirmed_phase=Decision, 2,937 cuts, pending 2, CP 5, runtime/projection error null. 마지막 cut `1791421028392009`, hash `6f140ce1f307972069c45af5ad71d2d90e66dedf841ea4557879f4adf2e4e6e3`, seq 1,334. Tape maintenance dispatch 2/Published, worker failures 0, ledger maintenance TRUNCATED/실패 0. 명령 inbox missing은 별도 control_reason으로 남아 있으며 자동매매 허용으로 보완하지 않았다. 내부 KILL_ENTRIES/epoch 1 유지.

### 재시작 후 WS 재구독 누락 수정 — 10시

새 cut이 전진해도 WS Public/Market와 Depth worker가 AwaitingData에 남는 추가 결함을 찾았다. `RecorderCoreSnapshot.dropped_ws`는 이전 실행의 silent-kind 집합을 복원한다. 기존 `prepare_transport_restart`는 이를 지우지 않았고, `plan_ws_subscriptions`는 옛 census watch 시각을 그대로 사용해 첫 연결 전에 모든 종류를 제외할 수 있었다. REST 전진을 전체 입력 복구 성공으로 오인하면 안 된다.

`core/transport_resume.rs`에서 **구독 재시도와 watch 시작 시각만** 초기화한다. 실제 last_frame/deliveries/state/회복 hysteresis는 보존한다. 느린 checkpoint/admission 시간이 새 연결의 무응답 시간으로 계산되지 않도록 실제 worker admission(`arm_worker_supervision`) 때도 watch를 시작한다. 시퀀스·확정 minute·sample fencing·호가 세대 무효화·kill 권한은 유지한다.

실패 재현: cold snapshot→긴 중단→긴 startup 준비 뒤 첫 구독 목록이 `{}`인 시험을 확인했다. 수정 후에는 persisted drop 유무 모두 CORE5×WS5의 정확한 25쌍이 요청되며, 새 프레임이 없으면 MISSING/수신 0을 유지하고 정상 silence window가 지나면 다시 구독에서 빠진다. `live_core_snapshot` 14 PASS, `live_census` 28 PASS, `live_book_kernel` 4 PASS, runtime lib clippy PASS. 실제 소켓 수신 여부는 수정본 release 적용 뒤 별도로 검증한다. 앞선 보완 release는 24분 41초에 빌드 완료했고, 이 WS 수정까지 포함한 release를 후속 빌드 중이다.

아키텍처 의존 경계 18 PASS, 커널 순수성/Surface 원장 접근 금지 15 PASS도 확인했다. 이는 거래 경제성·장기 운영 완료 증거와 구분한다.

### 전략 준비의 지원 계약 확인 — F06~F10

운영 WS 수정의 worker-failure 인수도 7 PASS(215.21초): 수신 태스크가 끝나거나 panic한 뒤 원래 R11 사실/시퀀스를 보존하고, 실제 공통 승인으로 채운 재고의 감축·보호를 유지하며, 새 위험 증가를 막는 시험을 포함한다. 조용한 선택 입력만으로 공통 DATA_GAP을 만드는 시험과 실제 worker loss는 구별된다.

| 경계 | 현재 지원 계약 및 이번 근거 | 변경할 때 필요한 범위 |
|---|---|---|
| F06 관측/거래 앵커 | D-43의 H1/H4 관측 뷰는 남고 blocking 적격은 별도다. `views_targets`/`views_targets_t1` 각 5 PASS. M1/M5/M15 진입 확인·sweep/reclaim·breakdown 대칭은 `trigger_grammar` 22 PASS | 15m 시나리오 TF·일반 provisional 앵커 지원은 현재 패키지 수치 수정만으로 생기지 않는다. 정책 선언·PIT·핀/호환성 확장이 필요 |
| F07 패키지 경쟁 | **자격·국면·recipe scope를 통과한 priority 1위가 슬롯을 점유한 뒤 계획 floor를 적용**한다. 새 결합 시험에서 같은 지도는 낮은 floor 단독일 때 SB 카드 생성, 높은 floor 1위+낮은 floor 2위일 때 카드 0/PackageRoomFail, 2위 평가 원본은 eligible+PACKAGE_PRIORITY_RANKED_OUT. `package_programs::limits` 2 PASS | “실행 가능한 첫 패키지”로 바꾸려면 우선순위와 계획 적격성의 순서 자체를 버전 선언해야 한다. 현재 동작을 fallback 누락 버그로 임의 변경하지 않음 |
| F08 후보 재평가 | 새 시험에서 D1 결손으로 양쪽 후보 거절→checkpoint 왕복→D1 복구/같은 Touch에 새 시각을 줘도 재진입 0→새 Touch에서는 SB 생성. 복원/비복원 최종 book 동일. `scenario_book` 전체 24 PASS | 소모된 사건의 일시 Unknown을 보류/재평가하려면 pending-candidate 수명·만료·source 갱신·중복/복구 계약을 선언해야 함. “입력 복구되면 자동 재평가”라고 표시하면 안 됨 |
| F09 공통 안전/패키지 관리 | 공통 권한/관리 owner를 닫힌 enum으로 제한하는 컴파일러 및 기존 9 recipe 관리 의미 보존 시험 `strategy_bundles` 7 PASS. worker loss 후 실제 재고 보호·감축도 위 7건에 포함 | 패키지 관리 자유도와 최종 executor/kill/protection을 혼동하지 않음. 전체 A/B 교체·공유 자본 인수(I45/I46)를 이 선택 시험으로 대체하지 않음 |
| F10 데이터 소비 | `i48_context_consumption` 7 PASS: 4 선택 provider의 실제 정책 값·원본 시각·phase·Unknown/미래/만료·동일 경제 계열 중복 제거·선택 union 확인. 일반 required capability 지원은 `bundle/support.rs`의 OHLCV1m/BookTicker/Funding 닫힌 집합 | 수집 존재·optional evidence·일반 필수 capability·실제 진입/관리 소비는 별개. WS 운영 재구독과 데이터 수신을 별도로 인수 |

새 F07 시험을 실행하면서 기존 limits fixture가 v47의 `REFERENCE_A/0.39.0`를 현재 v58 compiler에 넣어 **호환성 오류로 평가 전에 끝나는 문제**도 확인했다. 그 테스트의 입력만 현 v58 정본 `0.49.0`를 사용하도록 바꿨다. 실제 불변 패키지 파일·승격 상태·기존 동결 golden은 변경하지 않았다. book fixture의 가격 기하는 명시된 `before_v58()` 기준을 그대로 쓰므로, 이 시험은 순서/계약 인수이고 현 시장 수익성 비교가 아니다.

## 인계 오류의 원인과 수정

> 아래는 첫 수정 전 조사와 초기 시험의 기록이다. 이후 해결·배포·운영 결과는 위 시간별 후속 절이 갱신하며, 당시의 ‘미구현/미측정’ 문구를 현재 완료 상태로 사용하지 않는다.

### 1. `invalid store buffer row time/key`

실패한 실행의 실제 row 값은 로그에 없어 **그 행 자체의 원인은 확정하지 못했다**. 다만 실제 생산 경로에서 같은 오류를 재현했다.

- `live/recorder/context.rs`는 분 중간에 받은 OI 통계·포지셔닝·펀딩을 다음 분 종가 시점부터 사용하도록 `available_at`을 보수적으로 설정한다. 예: T+30초에 이미 받은 OI snapshot → available_at=T+60초.
- `sink/snapshot.rs::validate_windows`는 이 값을 실제 수신 시각으로 간주해 캡처 시각보다 크면 거절했다. 정상 입력으로 체크포인트가 실패할 수 있었다.
- 수정은 세 instantaneous context stream에 한정한다. 관측한 분이어야 하고, available_at은 정확히 그 분 close여야 한다. 미래 OHLC·official mark·잘못된 시각은 계속 거절한다. 소비자의 available_at 게이트와 원본 시각은 변경하지 않는다.
- 실제 ContextRollups→Store sink→Arrow checkpoint 왕복 시험에서 재현·수정 확인. +1µs 잘못된 availability, 미래 분, 미래 official mark의 거절도 확인했다.

### 2. 백필 through와 mark tail 불일치

아카이브 `v58_20261008c`를 읽기 전용으로 검사했다. 실패 전 마지막 체크포인트 `023d354bec8795adeebf3a6bc68fed23612502e51112b59e3b9ce004c0c728b7.cpipc` 자체는 일치했다: selector last_emitted=02:08 open, proof through=02:09, finished=false. 이후 원본 Tape에는 XRP/BNB official mark, native cut(28051), 02:10 through의 Finished(28052)가 있었다.

원인 경로는 guarded cold/WAL의 `prepare_recorded_closed_minute_sources`: 기존 구현은 proof만 전진시키고 실제 mark selector를 복원하지 않았다. 그러므로 “원래 체크포인트가 나오지 않은 분까지 완료로 저장됐다”보다는 **복구 시 proof만 재생되어 selector가 한 분 뒤처졌다**가 이 증거에 맞는다.

수정:

- 인증된 whole page와 native cut의 정확한 OHLC·receipt로 원래 selector를 재생한다.
- selector에서 나온 행을 미게시 Store buffer 의무로 함께 복원한다. cut 완료를 lake 게시 완료로 간주하지 않는다.
- 원본 버퍼와 같은 key의 값이 다르면 거절하고, pending/held row 중복도 조정한다. 예산 검증 후 커널 cut과 함께 반영한다.
- 실제 원장/원본 Tape/물리 체크포인트 fixture로 cold와 WAL, 효과 중복 방지, 재체크포인트, 두 번째 cold 복구를 검증했다. selector close=through 및 경제적 chain 불변을 확인했다.

변경 경로: `rust/crypto-runtime/src/live/recorder/{core/backfill.rs,checkpoint/recovery.rs,checkpoint/recovery/wal.rs,sink/snapshot.rs,sink/recovery_guard/snapshot.rs}`.

### 3. 최초 Tape hour 봉인 불가

아카이브 c에서 종료 표시가 없는 원본 7개를 조사했다. 모두 완전한 IPC 메시지 경계의 EOF였다. 부분 메시지 손상이 관측된 것은 아니었다. writer Drop에는 EOS 기록이 없어 오류 종료/강제 종료 후 이 상태가 생길 수 있다.

수정은 replacement writer의 독점권 아래 더 이상 append하지 않는 원본에 적용한다. 전체 SHA/bytes, 물리 sequence/prefix, row 수, IPC의 마지막 완전한 메시지 경계를 인증한 경우 EOF를 허용한다. 원본 바이트를 덧붙이거나 고치지 않는다. 부분 메시지·EOS 뒤 추가 바이트·변경된 hash는 계속 거절한다.

봉인→압축 보관 경로도 같은 원본 certificate를 소비한다. generic staging/export API는 EOS를 계속 요구한다. 내부 Tape worker만 실제 path/bytes/SHA에 결속된 certificate를 제시할 수 있다.

검증: 전체 Tape 59 PASS(50.83초), generic retention 42 PASS(0.88초). crash fixture의 whole/part 봉인, archive 게시, 원본 바이트 불변, 보관본 cold read를 포함한다. **실제 운영 봉인 성공은 아직 미측정**이다.

### 4. catchup 중 stop 기아

`run.rs`의 최대 1,500 cut 동기 루프는 stop 값을 읽지만, 그 값을 갱신하는 sibling future가 poll될 기회를 주지 않았다. 각 원자적 cut 사이에 yield하고 stop/channel 종료를 확인하도록 바꿨다. 새 상주 태스크는 만들지 않았다. P0 압력 guard도 cut 단위로 유지한다.

시험은 즉시 처리 가능한 catchup과 sibling stop watcher를 같은 select에서 실행한다. 첫 cut 뒤 stop이 도착하면 다음 cut을 실행하지 않는 것을 확인했다.

초기 동기 복구에도 `BootstrapProgress`를 추가했다. 원본 인증→원장/Store 연결→checkpoint/Tape 인증→recorder 복구→WAL 복구→게시 이력→시장 정합→공개 시세 loop의 **단계 경계에서** 같은 operator stop 파일을 확인한다. 도중에 도착한 정지를 다음 단계/수집 기동까지 무시하던 경로를 막고, 각 단계 소요 시간을 남긴다. stop 파일과 원본은 지우지 않는다. 단계 내부의 동기 작업을 선점 중단하는 구현은 아니다. 중단은 명시적인 `bootstrap stopped after ...` 오류로 반환한다.

`CapturedRecorderCheckpoint::write_file`은 실제 artifact의 SHA/bytes·인코딩+게시 시간·관측/판단 시각을 한 번 기록한다. 추가 인코딩/파일 스캔은 하지 않는다. 이 로그는 artifact 게시 결과이고 원장 pointer 확정 전이므로 `ledger_pointer=pending`을 명시했다. capture 비용이나 전체 종료 시간의 측정으로 대신 사용하면 안 된다.

**제한:** cold artifact 인증/초기 복구의 긴 동기 구간 및 최종 체크포인트 저장 시간 전체에 대한 운영 stop≤120초는 아직 입증되지 않았다. 실제 단계별 시간으로 오래 걸리는 구간을 특정하고 그 내부에 취소 경계를 전달해야 한다. 이 수정만으로 모든 복구 단계의 종료 문제를 해결했다고 판정하지 않는다.

### 5. 체크포인트 크기와 장기 상한

실제 cpipc를 bounded streaming read로 분해했다. 수신용/운영 writer를 열지 않았다.

| 체크포인트 | 파일 bytes | token 수 | text/binary bytes |
|---|---:|---:|---:|
| 아카이브 c 사고 직전 | 87,928,896 | 51,997,905 | 34,221,092 |
| 현 genesis 02:58 저장 f314bd80… | 88,189,216 | 52,101,882 | 34,480,722 |
| 같은 genesis 03:58 저장 394d7cdf… | 85,751,312 | 51,392,662 | 29,502,426 |

아카이브 c와 현 파일은 같은 genesis 연속 측정이 아니므로 둘을 증가율로 사용하지 않는다. **같은 genesis의 02:58→03:58에는 전체 파일이 감소했지만 history section은 48,254,058→48,265,180 tokens, 17,874,197→17,886,732 bytes로 증가했다.** 총파일의 감소를 지도 이력 plateau 증거로 쓰면 안 된다. 02:58 BTC stream ZoneBook만 10,201,964 tokens였다. 위 text/binary bytes는 컬럼 토큰의 UTF-8/바이너리 길이 합이며 JSON 문자열 크기나 프로세스 RSS가 아니다.

`OwnedHistory`/`MapStream::OwnedSeries`에는 rolling eviction 대신 `max_bars_per_tf` 초과 시 rebase required 거절이 있다. ZoneBook도 zone/revision 상한에서 거절한다. 따라서 **상한을 올렸다고 크기가 자연히 멈춘다고 할 근거가 없다**. 현재 보장은 유한 cap에서 거절한다는 것뿐이다. 원래 ATR recurrence·zone revision/identity·캠페인 pin을 보존하는 장기 상태 압축/전환과 실측이 남는다. 원본 history를 임의 삭제하거나 새 genesis로 바꿔 해결한 것으로 처리하지 않는다.

구체적으로 `producers/zone.rs::record_revision`은 `revisions.len()`에서 다음 revision을 만든다. 이전 revision을 단순 제거하면 이후 identity가 바뀐다. `stream/series.rs`와 snapshot 복원은 원래 ATR 상태·연속 구간 및 retained bars의 결속을 검증한다. 따라서 필요한 것은 다음 계약을 만족하는 압축이다.

- 거래 결정에 필요한 lookback, 아직 만료하지 않은 member·naked POC, 현재 카드/캠페인이 pin한 구역의 원본 revision을 구분한다.
- ATR의 정확한 누적 상태·직전 봉·gap 경계와 각 producer의 미래 참조 범위를 보존한다. 이력 시작부터 ATR을 다시 계산하거나 단순 suffix로 교체하지 않는다.
- 제거할 과거 revision은 불변 보관본의 hash/prefix와 이어지고, revision 번호는 retained vector 길이와 분리한다. 동일 RunKey·원래 패키지 pin·원장 연결을 유지한다.
- 압축 전/후 후속 native cut의 판단·effect·revision 신원 동일성, checkpoint cold/WAL 복구, 오래 보유한 캠페인 관리까지 비교한다. memory/파일/text/token의 정상 상한 및 일/주/월 경계도 실측한다.

이는 이번 변경에 구현하지 않았다. 기존 감사·`ARCHITECTURE.md`의 부분 구현 상태와 같이 I34-b/I44/I37의 필수 잔여이며 전략 수치 연구로 넘길 일이 아니다.

## 데스크·Surface 후속 구현

| 감사 ID | 반영 내용 | 남은 한계 |
|---|---|---|
| F01 | 자체 ATR 기반 LONG/SHORT 계획 생성 제거. 실제 cardbook의 entry/논지·비상선/T1/T2/net room/lifecycle/revision/package pin과 stage/검토 기록 사용 | 시세·옵션·구조의 관찰 분석은 별도 표기로 존치. 엔진 경제성 입증 아님 |
| F02 | RUNTIME row의 `heartbeat_us`로 생존 판정. 판단 `as_of`와 별도 age 제공. 권한과 최종 진입 승인을 구분하고 missing capability를 정상으로 표시하지 않음 | 운영 중인 기존 Surface는 아직 옛 바이너리. 과거 projection만으로 정확한 현재 프로세스 건강을 보증하지 않음 |
| F03 | 8,000행 제한 제거, Surface 계약의 50,000행 상한까지 완전 페이지 조회. `gen` pin + 서버 409, 중복/누락 검증. 경제 축의 cut/fingerprint 일치, 실패 시 마지막 성공 시각·원본 행 보존 | health는 독립 heartbeat 게시 세대이므로 경제 축과 별도. 세대가 계속 바뀌면 제한된 재시도 후 조회 실패를 명시 |
| F04 | level ID로 여러 TF 뷰를 합치지 않음. view key·TF별 가격 범위·phase·grade·blocking·relative_position 전달 | 기존 8열 map.v1에는 새 값이 없으므로 null. 새로운 사실을 추정하지 않음 |
| F05 | 실제 package review/평가 원자와 카드 0·미확인·조회 실패를 구분. 누락돼 있던 native 시나리오 생성 거절 누적 집계도 whynot에 연결 | **현재 심볼·현재 후보별 생성 거절 원본 전달은 미완.** 전체 누적 집계를 현재 카드가 없는 직접 원인으로 사용하지 않음 |

`ui/desk/src/lib/scenario-projection.js`는 가격/판단을 다시 산출하지 않는 표시 어댑터다. 표시 순서만 실제 진입 기준가까지의 거리로 정하고 그 기준을 화면에 쓴다. 정렬에 사용한 **엔진 시세·가격 종류·원본 시각**을 표시하며, 엔진 시세가 없으면 거리 정렬을 보류한다. 별도 관찰 피드 가격으로 조용히 대체하지 않는다. 단계·이유를 card ID로 한 번 묶어 카드마다 전체 행을 다시 검색하지 않는다. 커널의 패키지 우선순위·경제적 조건·진입 권한은 변경하지 않았다.

Surface는 정확히 기존 8열 map.v1과 신규 완전 스키마만 읽는다. 중간 9/10열, 타입/순서 변경은 계속 거절한다. 새 필드 null도 기존 디코드 예산에 포함한다. **배포는 호환 reader를 가진 Surface 먼저, native projection 다음이 필요하다.** 현재 기존 Surface가 새 11열을 읽으면 거절하므로 native만 먼저 교체하면 데스크 지도가 일시적으로 실패한다. 9103 제어면은 이 작업에서 건드리지 않았다.

현재 후보별 거절 설명을 완성하려면 실제 `SymbolStepOut`의 `FunnelLine`/package decision을 원래 cut·symbol·track/view·event·package pin과 함께 bounded projection으로 전달해야 한다. 최근 평가가 없는 경우와 거절된 경우를 구분하고, cold 복구에서는 원본 원장의 해당 cut 또는 인증된 checkpoint를 사용해야 한다. 데스크에서 이유를 추측하는 구현은 제거했지만 이 네이티브 전달은 아직 구현하지 않았다.

## 적용 전 확인한 운영 표본

2026-10-08 **04:41 KST** 읽기 전용 조회:

- `./ctl bot status --backend native`: PID 35096, cwd 소유 증명, uptime 약 2시간 2분. **exit 1**이며 native durable authority는 미확인으로 출력했다. 이를 미가동이나 킬 해제로 읽지 않는다.
- 별도 Surface GET: RUNTIME `READY`, authority `Entries`, kill epoch 1, heartbeat_us `1791402098212408`; control `runtime_live=true`, `autotrade_on=false`. 이는 health projection 표본이며 위 CLI의 durable 검증을 대체하지 않는다.
- 최신 start 마커는 02:38:32. 이번 작업에서 해당 프로세스를 정지/재기동하거나 실행 파일을 교체하지 않았다. 소스 수정이 실제 가동에 반영됐다고 보고하지 않는다.

## 검증 기록과 후속 조건

- recorder lib **60 PASS**(최종 6.08초). 정상 pre-close context artifact 왕복, 기존 버퍼 거절, catchup stop, bootstrap 중 도착한 stop의 다음 단계 차단 포함.
- guarded original page cold/WAL/recheckpoint 시험 **1 PASS**(최종 1.46초; covered cut 유무 모두 실행). 최종 코드에서 다시 확인했다.
- 전체 live_decision_session은 **81 PASS / 2 FAIL**(271.41초)이었다. pending identity를 completed retention 한도로 거절한다는 옛 기대, 늦은 sample을 무시하는 대신 오류를 요구하는 옛 기대가 실패했다. 이미 존재하는 전용 catchup/restart 시험에서 실제 pending budget·고정 fact·source correction·lookahead 거절을 다루고 있어 해당 옛 기대만 정정했으며 두 표적은 각각 PASS했다. **정정 후 전체 83개를 다시 실행한 것은 아니다.**
- Tape **59 PASS**, retention **42 PASS**, runtime seal **9 PASS**. 원본 crash EOF 봉인·보관본 복구와 torn/trailing bytes 거절 포함.
- native kernel projection **7 PASS**(최종 0.09초), architecture dependency **18 PASS**, kernel purity **15 PASS**. 표시가 경제 chain/state를 바꾸지 않는 기존 회귀 포함.
- Surface heartbeat **1 PASS**, typed readmodel/HTTP **5 PASS**. 기존 map의 unknown 필드, 부분 스키마 거절, 페이지 세대 변경 409 포함.
- Node 표시 계약 **6 PASS**, Svelte **0 errors / 0 warnings**, Vite 격리 빌드 PASS. 운영 `ui/desk/dist`는 변경하지 않았다.
- 격리 HTTP fixture + 소유한 headless Chrome으로 실제 새 빌드의 카드/상세/미진입 표를 검증했다. 네이티브 가격·revision·pin·이유, 응답 실패 후 카드 유지, 정상 카드 0개, 하트비트와 정체된 판단 분리, JS/화면 예외 0을 확인했다. 실제 feed의 GET 표본을 사용하되 native 카드/상태는 통제 fixture이므로 운영 UI 인수로 대체하지 않는다. 모바일 카드 접근은 확인했으나 기존 넓은 레이아웃(390px 설정에서 문서 1034px)은 그대로여서 모바일 레이아웃 완료를 주장하지 않는다. 브라우저의 변경 요청은 0건이었다.
- runtime/store/surface `clippy --lib -- -D warnings` PASS. `git diff --check` PASS. 요구된 `safety_invariant_check.py --paths ... --skip-env-keys`는 PASS했지만 Python 전용 스캐너여서 Rust 안전 검증으로 세지 않았다. Rust 범위는 위 architecture 시험과 실제 코드 검토다.
- Windows 실행 중 native exe 잠금 때문에 Cargo의 bin 복사 단계가 access denied였다. 운영 프로세스를 중단해 우회하지 않았다. 새로 컴파일된 `live_decision_session` 시험 바이너리를 직접 실행했다. Cargo 전체 성공으로 기록하지 않는다.
- 생성/표시 문제의 수정이 전략 정확성·경제성의 검증은 아니다. F06~F10의 지원 범위·선택/재평가·공통 안전 대 패키지 관리·실제 데이터 소비 인수와 I37 물리 5일 soak/복원은 위 복구 시험으로 대체되지 않는다.

## 뼈대 완료로 판정하기 전에 남은 것

> 초기 인수 목록을 보존한 이력이다. 현재 승인 범위·해소한 항목·남은 인수는 문서 상단 최신 후속 절과 PLAN을 따른다.

1. **같은 상태의 실제 운영 재개·봉인.** Surface 호환 변경과 native를 순서대로 적용하고 원장/RunKey/genesis/authority를 보존한 정지→재개를 실행한다. mark tail=proof through, 새 native cut, 실제 certificate/압축 보관 성공 및 두 번째 정지→재개까지 확인한다. 거절되면 원인을 해결하며 새 genesis로 덮지 않는다. 현재 승인 질문에는 native 정지/재개만 포함했으므로 Surface 운영 변경은 적용 범위에 명시해야 한다.
2. **복구 중 stop의 전체 상한.** 단계별 관측과 checkpoint artifact 시간으로 긴 owner를 특정한다. 내부 취소 경계를 추가할 때는 원자적 native cut/원장 boundary 이후에 중단하고, 재개에서 pending/publication 의무가 보존되는 것을 검증한다. 이번 경계 검사만으로 ≤120초를 보장하지 않는다.
3. **상주 이력 rebase·저장 plateau.** 위 identity/ATR/pin 계약을 유지하는 장기 압축·전환, 정상 보존·봉인/압축 경로, 디스크/메모리/파일 크기 상한의 장기 실측을 완성한다. 256MiB text cap 상향을 해결로 취급하지 않는다.
4. **실제 후보별 거절·재평가 설명과 지원 계약.** F05 남은 native 전달 및 F06~F10을 인수한다. 허용하지 않는 15m 앵커/정책을 지원한다고 표시하지 않는다. confluence 가중치나 승률 최적화는 이 작업과 별도 전략 연구다.
5. **기존 최종 인수.** I45/I46의 패키지 교체·공유 자본·실패/명령, I37의 failure matrix·실제 5일 soak·백업 cold 복원. 테스트 개수나 코드 존재로 완료 체크하지 않는다.

새 backlog/plan 파일은 만들지 않았다. 후속 작업은 기존 I34-b/I44/I35/I42/I45/I46/I37 및 승인된 `plan/scenario_first_v3.md`에서 이어간다. 현재 diff를 무조건 `git revert HEAD`로 되돌리면 다른 작업을 손상할 수 있으므로 rollback은 이번 수정 파일/블록을 기존 변경과 구분해 수행해야 한다.

정리 상태: 소유한 QA Chrome 프로세스 0개, reparse point 0개, 정확한 저장소 내부 경로를 확인했다. 그러나 `pipeline/scratch/20261008_framework_repair`에 대한 네이티브 PowerShell 재귀 정리 명령이 **자동 승인 검토에서 `blocked by policy`로 거절**됐다. 상세 사유는 제공되지 않았다. 따라서 격리 UI 빌드·브라우저 프로필·진단 스크립트/출력 등 **227파일, 논리 길이 합 20,540,148 bytes(약 19.6MiB)**는 보존 상태이며, 이 정리로 확보한 용량은 0이다. 원래 목적은 이번 격리 검증, 만료 조건은 검증 종료 시점이었으나 삭제 제한으로 미정리했다. 다른 방식으로 우회 삭제하지 않았다. 공용 빌드 경로 `rust/target`, 기존 의존성, 다른 세션 scratch, 운영/아카이브 원본도 유지했다.

10:49 정리 재고 갱신: 이번 소유 scratch는 338파일/48,514,146 논리 bytes다. 후속 시험 증거·읽기 전용 진단 스크립트가 추가됐다. 이전 자동 승인 거절을 우회하거나 삭제를 재시도하지 않았고 확보 용량은 계속 0이다. Cargo·진단·ctl 실행 세션은 모두 종료했고 native도 위 정상 종료 상태다. read-only 진단 재료의 만료는 I34-b 검증·결과 문서 통합 완료 및 정리 권한 확보 때다.
