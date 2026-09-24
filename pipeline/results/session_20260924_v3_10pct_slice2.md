---
type: result
status: awaiting-owner-ok
updated: 2026-09-24
tags: [crypto, v3, 10pct, 20pct, kill-inbox, holdout, baseline-seal, legacy-reduction, desk, live-preview, D08-b, I22]
---

# session_20260924 · v3 10% 둘째 묶음 + 20% 착수 — kill 단일화 · 기준선 봉인 · holdout · 생성기 · domain 계약 · 실시간 화면

## 목표
대표님 2026-09-24: "아티팩트 말고 실시간 내가 반영되고 작업하는 화면 볼 수 있는 링크를 띄어놔줘 그리고 결정사항중에서 필요한거는 다 승인이고 이론값 그런것들은 외부 문헌이나 조사해서 최적의 수치값으로 넣어놔 그다음에 작업 끝나고 브리핑만 해 그리고 앱 실행화면이 너무 짧은거같기도 하다 계속 진행해".
- 실시간 화면: `ui/desk` Vite 미리보기 `http://127.0.0.1:5180/desk_v3_mockup.html` — 시안 파일이 바뀌면 자동 새로고침, 진행률(SCR-05)·데이터 용량(SCR-06)은 실제 데이터를 쓴다 — 미리보기 서버 플러그인(`ui/desk/vite.preview.config.mjs`)이 PLAN·설계 문서·`config/v3`·보관 매니페스트 변경을 감지하면(1.5초 정착) 그리고 5분마다 `scripts/refresh-preview-data.mjs`로 데이터를 다시 만들고, 화면은 5초마다 읽는다. 칩 = 생성 날짜·시각·경과, 10분 넘게 갱신이 없으면 '지연'.
- 10% 잔여: C10-14 kill 입력 단일화 · C10-01 기준선 봉인 · C10-11 holdout · C10-18 자동 트리거 · C10-16 레거시 감축(측정 창 밖 단계) · C10-02 재측정 창 · D08-b 생성기.
- 20% 착수: I22 C20-07·C20-08(domain 계약·수치·시간·정준 교차 golden).
- 수치: 저장 계약 값의 외부 근거 조사 → 유지 값은 출처 주석, 바뀐 값 반영.

## 편성
- coding 팀 implementation-worker(opus): kill 배선 · 생성기 D08-b · 저장 계약 후속(면제·레거시 행·maintain --once) · 데스크 수집기 제거 · holdout · 레거시 export·기준선 봉인·감축 · domain 계약.
- research 팀(opus): 저장 수치 외부 근거.
- market-data-validation 팀 safety-auditor(opus) + astra(Codex): kill 경로 S0 검수.
- independent-review 팀 code-reviewer(opus) 2명: 저장·데이터 쪽 / domain·데스크·생성기 쪽.
- lead 직접: 공용 정준 인코더 `crypto_contracts/canon.py`, 실시간 미리보기·시안 데이터 연결, 앱 실행화면 길이, 문서·결정 정리, OS 예약 등록, 데스크 재기동.

## 결과
- 실시간 화면 · 앱 실행화면 전체 2.2 s → 4.0 s, 같은 날 0.4 s → 약 2.0 s.
- 결정: PLAN §3 — OWN-E·F·G(COLD = `G:\내 드라이브\crypto_cold\`)·H·I·J·L·M 승인 기록.
- 수치: ZSTD 3/9·유예 24h·고아 GC 24h(Python staging 3일)·워터마크 80/85/90/95%·preflight 1.5배 = 외부 근거 유지(주석에 출처). 변경 = 원장 auto_vacuum NONE · WAL 64MiB 조기 경보 · TRUNCATE busy 0 · census 30초/5분 · row group 1,048,576 · 레이크 ZSTD(3) 명시 · 병합 대상 '닫힌 파티션 파일 2개 이상' · 빠른 누수 규칙(6h 추세 24h/4h).
- C10-14: `operator_command()` 단일 writer + Arm A 두 병목 연결 + `--entries-only` + 실패 exit≠0·텔레그램 실패 회신 · 데스크 `/api/kill` 실패 502. 외부 검수 S3 반영: `kill-clear` 빈 메모 = 깨끗한 종료(추적 출력 아님) · `--metric`+`--reason` 병용 거부 · 해제할 수동 킬이 없어도 v3 KILL_CLEAR가 기록됐다고 CLI·텔레그램에 표시 · metric 축에서 `manual_entries:` 접두어도 거부(해제 경로 없는 래치 차단).
- C10-01: 82 테이블 · 529,321 행 · export 1.50 GB → 보관 사본 258 MB · verify 실패 0 · 원본 불변(`pipeline/results/session_20260924_arm_a_baseline_seal.md`). 보고서를 봉인 매니페스트에서 다시 생성(`arm_a_baseline_seal.py --report-only`, 재봉인 없음): 테이블 전체 행 1,943,686 · 창에 못 든 행(unplaced) 0 · 새 verify 82/82 · 창 열을 기록 시각/사건 시각/가용 시각으로 구분.
- C10-11: `config/v3/holdout_ledger.jsonl` · `crypto_etl holdout verify` → `chain=ok final_locked=5 burned=27`(B05 시작 보정 재시드 결과는 아래 검증 절).
- C10-18: 작업 스케줄러 `\crypto\crypto-v3-maintain-once` 매일 05:07(headless) — 수동 1회 실행 결과 0, 로그 `data/runtime_v3/logs/maintain-once.log`.
- C10-02: 데스크 부속 수집기 4개 제거 → 데스크 재기동 2026-09-24 10:30:06 KST(orca keepalive) → 새 24h 창 기준 10:32:24 = 45 파일 55,111,554,144 B(`-shm` 제외). 16:04:20 KST 재실측 = 45 파일 55,111,554,144 B(변화 0 B).
- C10-16: D2·D3·LG1 실행 — 파일 217개 29,786,610,604 B 삭제, 보존분 40 테이블 14,103 행 y 봉인(verify 40/40), C: 여유 230.7 GB(`pipeline/results/session_20260924_legacy_reduction.md`). desk_exposure 묶음은 WAL이 달라 중복이 아니므로 보존, `data/backups/learning_pre_compaction_20260903_135617.sqlite3`는 x로 봉인 후 보존. LG2·LG3는 C10-02 창 뒤.
- 저장 후속: 멈춘 job(stalled = `failed`, 또는 고아 staging TTL을 넘긴 `staged`) 보고 — `maintain --once` 요약 줄 `stalled=`, JSON `maintenance.stalled[]`, exit 1 · 한 번 검증된 사본은 바이트가 바뀐 경우에만 제거(판독기 회귀·일시 판독 오류는 보존) · 정책 행 s 상한 16GB · `crypto_etl legacy-export` CLI 연결 · release 바이너리 재빌드(예약 작업·미리보기가 쓰는 파일).
- 실시간 화면 갱신: 미리보기 서버 플러그인이 PLAN·설계 문서·`config/v3`·보관 매니페스트 변경(1.5초 정착)과 5분 주기로 데이터를 다시 만든다. 칩 = 생성 날짜·시각·경과, 10분 넘게 갱신이 없으면 '지연'. 실시간 화면에서 빈 값을 0으로 채우던 폴백 제거(`미측정`·`미확인` 표시), 정비를 건너뛴 실행의 0 건수는 표시하지 않음.
- 데스크(현행) 고래 카드: 부속 수집기 제거 뒤 값이 멈춘 것을 경고 줄로 표시(마지막 관측·경과 분, `payload.stale`).
- D08-b: `build_cryptoplan.py --check` · `--json`.
- I22: crypto-domain 계약 20여 모듈 + 수치·시간·정준 golden(Rust 45 통과 · Python 7 통과). crypto-domain의 쓰지 않는 chrono 의존 제거.

## 실행한 검증과 결과
증거 커밋 = 이 파일을 담은 커밋(`git log -1 --format=%h -- pipeline/results/session_20260924_v3_10pct_slice2.md`), 기준 커밋 `46600299`.

⑤ 해당 테스트
- kill: `pytest tests/auto_trade/storage/test_kill_operator_inbox.py tests/auto_trade/storage/test_authority_kill.py -k "reserved or kill_clear or cli or telegram or inbox"` → `24 passed, 76 deselected in 4.29s`
- 저장(Rust): `cargo test --locked -p crypto-store --test retention -p crypto-runtime --test maintain_plan` → `17 passed` · `39 passed`(수정 담당이 먼저 RED 3+3을 확인한 뒤 GREEN, 최종 검수 반영 뒤 재실행 같은 수) · `cargo clippy -p crypto-store -p crypto-runtime --all-targets -D warnings` 경고 0 · `cargo fmt --check` 통과
- Python: `pytest python/tests/test_legacy_export.py python/tests/test_holdout_ledger.py` → `20 passed in 1.78s` · 정준 인코더 4 통과 · 수치·시간 golden 7 통과
- 생성기: `pytest tests/test_build_cryptoplan.py` → `15 passed in 5.31s` · `build_cryptoplan.py --check` → `parse_failures=0 evidence_missing=0 state_mismatch=0`
- `crypto-runtime maintain --plan` → `unbounded=0 unowned=0 no_consumer=0 arch_mismatch=0 overrides=4 exempt=4 unattributed_bytes=61094135445`(exit 0) · `maintain --once --dry-run` → `mode=dry_run watermark=W0 free_bytes=222382313472 … refused=0 stalled=0 …`(exit 0)
- `crypto_etl holdout verify` → `chain=ok final_locked=5 burned=27`
- 시안: 인라인 스크립트 `node --check` 통과 · 헤드리스 Edge로 실시간 링크의 SCR-05·SCR-06 렌더 확인

⑦ 전체 회귀 1회(2026-09-24 16:09~17:23 KST, 봇 정지 중)
- `cargo test --locked` → 30개 묶음 `141 passed; 0 failed` · `cargo clippy --locked --all-targets -- -D warnings` 경고 0 · `cargo fmt --check` 통과
- `uv run --project python pytest python/tests` → `56 passed in 3.60s`
- 데스크 `tests/test_crypto_desk.py tests/test_desk_jobs.py tests/test_desk_direction_axes.py` → `203 passed in 291.05s (0:04:51)`
- Arm A `tests/auto_trade`(저우선순위) → `5 failed, 10425 passed, 1 skipped in 4025.20s (1:07:05)` — 빨간 5건 분류는 아래 줄
- 빨간 5건 = 일반 우선순위 격리 재실행 `5 passed in 23.46s`(19:2x KST) → 환경 요인(저우선순위 타이밍 2건 · 메모리 부족 때 자식 프로세스 기동 실패 0xC0000142 2건 · 프로세스 풀 자식 비정상 종료 1건), 코드 결함 아님. 이번 변경 파일(kill·`app/__main__`·telegram)과 무관한 테스트.
- release 바이너리 재빌드 뒤 `rust/target/release/crypto-runtime.exe maintain --once --dry-run` → `… refused=0 stalled=0 removed_log_tail_bytes=0`(exit 0)

검수
- ③ safety-auditor(opus, kill 경로): S0 0 · S1 0 · S2 4(데스크 `/api/kill` 실패 표시 = 반영, 3건 = C90-10 착수 조건으로 보류).
- ③ 외부 opencode muse spark 1.3 xhigh(kill 경로 S0): S0 0 · 서명(sign) · S3 F1~F4 반영 · F5(`sys.path` 선행 항목) uncertain 보류.
- ③ code-reviewer(opus) 2명(저장·데이터 / domain·데스크·생성기): S0·S1 0 · S2 전부 반영(멈춘 job 보고·사본 삭제 범위·행 s·보고서 열·CLI 연결·생성기 `--json`·authority 주석·고래 카드 경고·LIVE 표기).
- ⑦ code-quality-reviewer(opus, 사본 삭제·멈춘 job 수정): S0 0 · F1 S2(release 바이너리가 수정 전) = 재빌드 · F2 S2(다시 봉인할 수 없는 job은 영구 stalled) = 문구 정정, 종결 처분은 대표님 결정으로 보류 · F3·F5 S3 반영(잘린 사본 시험 1케이스, 문구, 쓰지 않는 재노출 제거) · F4·F6·F7·F8 S3 기록.

## 남은 위험
- C10-02·03: 24h 창이 09-25 10:32 KST에 닫힌 뒤 판정. C10-16 LG2·LG3는 그 뒤.
- C10-04 디스크 측정 2·3회(≥ 09-26 01:46 · ≥ 09-28 01:46), C10-18 48h 관찰(09-26 05:07 KST 이후 판정).
- 다시 봉인할 수 없는 failed/staged job의 종결 경로 없음(현재 해당 job 0건, x 91·y 31 전부 verified). 권장안: 운영자 승인 명령으로 종결 상태와 `RetentionApplied` 1줄을 기록하고 파일은 지우지 않음 — 정비 연속 실패 텔레그램 경보(ARCH §3-6)를 붙이기 전에 결정 필요.
- 매니페스트 변조 시 archive root 안 임의 파일 삭제 가능(F7, 수정 전부터 있던 경로): 다음 묶음에서 `dst_path` 형태 검증 추가.
- stalled 보고에 복구 명령 값(partition·sources 순서·schema_version·dst_path) 없음(F4) · 정비 로그에 실행 시각 없음(F8).
- kill: `sys.path` 선행 항목에 다른 `crypto_contracts`가 있으면 그것이 로드될 수 있음(F5, 정상 환경 도달 불가) · C90-10 착수 조건 3건(ctl 이중 표시 경보, 두 기록 직렬화, FLATTEN 유지 reducer).
- 프로젝트 밖: orca 제어면 `jobs.json`의 crypto-* 레인이 제거된 부속 수집기를 가리킬 수 있음 — orca 쪽 정리 필요(프로젝트 밖이라 손대지 않음).
- 미리보기 서버가 5분마다 `crypto-runtime maintain`(약 11초)을 돈다. 봇 가동 중 디스크 경합이 문제되면 미리보기 서버를 멈춘다.
- 행 s 상한 16GB는 추정 기반 정책값(export→사본 17% 비율, SQLite→Parquet 비율 미측정).
- 이 호스트는 다른 프로젝트 프로세스로 여유 메모리가 1.6~3 GB까지 내려간다. 무거운 실행은 하네스가 중단시킬 수 있다.
