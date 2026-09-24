---
type: result
status: awaiting-owner-ok
updated: 2026-09-24
tags: [crypto, storage, legacy-reduction, disk-gate, C10-04, C10-15, C10-16]
---

# session_20260924 · I20-d C10-15 처분 매니페스트(삭제 0) + I20-b C10-04 디스크 게이트 1회차

## 목표
- plan I20-d C10-15: `data/` 레거시 감축 대상(D1~D11) + ARCHITECTURE §3-9 LG1~LG7의 대상 경로마다 처분 매니페스트(삭제 0)를 작성한다.
- plan I20-b C10-04: 디스크 게이트(C: 여유 ≥ 115GB ∧ runway ≥ 30일, 48h 이상 간격 `df` 3회) 1회차 측정을 기록한다.
- 이번 세션은 **읽기 전용 측정만** 했다. 삭제·이동·SQLite 오픈 없음(크기는 전부 `du -sb`/`stat -c`).

## 역할
operations-knowledge 팀 · 슬롯 runtime-monitor. 경고를 숨기지 않고 원인을 연결한다 / 운영 데이터를 지식 정본에 복사하지 않는다(이 파일은 세션 결과이며 지식 정본이 아니다).

---

## 1. C10-04 디스크 게이트 — 1회차

| 항목 | 값 |
|---|---|
| 측정 시각 | 2026-09-24 01:46:16 +0900 (`date`) |
| C: 여유(바이트) | 219,645,530,112 B |
| C: 여유(GiB / GB) | 204.56 GiB / 219.65 GB |
| C: 전체 / 사용 | 1,022,730,694,656 B 전체 · 803,085,164,544 B 사용 (79%) |
| 게이트 임계값 | 여유 ≥ ⌈1.5 × 76.5⌉ = 115GB ∧ runway ≥ 30일 (plan I20-b) |

**이전 측정과의 관계(지어내지 않고 그대로 인용)**: 대표님 승인 텍스트 기준 이전 측정은 2026-09-23 09:45 17GB, 12:40 160GB이며 **"불안정 FAIL"로 이미 판정됨**(연속 두 값 차 > 20GB = 불안정 규칙, plan I20-b). 그 쌍은 48h 간격도 아니고 규칙상 무효이므로, 이번 측정(2026-09-24 01:46, 204.56GiB)은 **새 3회 시리즈의 1회차**로 기록한다. runway = (첫 값 − 끝 값) ÷ 경과일이며 **48h 이상 간격 3회가 모여야 계산 가능**하다 — 2회차는 2026-09-26 01:46 이후, 3회차는 2026-09-28 01:46 이후에 실행해야 규칙을 만족한다. 현재 1개 값만으로는 PASS/FAIL 판정 불가(§1-1 수용 명령 ④ 미충족, runway 계산 불가 상태로 남긴다).

단일 값 기준 여유(204.56GiB ≈ 219.65GB)는 115GB 임계값을 넘지만, 이는 게이트 통과 조건의 절반(여유)만 만족한 것이고 runway 조건은 이번 1회차만으로 판정할 수 없다.

---

## 2. data/ 최상위 항목 전부 (`du -sb data/*`)

| 경로 | 바이트 | GiB |
|---|---|---|
| data/archive | 21,553,264 | 0.02 |
| data/auto_trade_runtime | 55,098,729,595 | 51.31 |
| data/backups | 342,446,080 | 0.32 |
| data/desk_jobs | 6,901,760 | 0.01 |
| data/direction_feed | 112,607,232 | 0.10 |
| data/reference | 20,668,076 | 0.02 |
| data/replay | 24,654,833,076 | 22.96 |
| data/replay_archive | 8,512,185,078 | 7.93 |
| **data/ 합계** | **88,769,924,161** | **82.68** |

`data/` 합계는 8개 최상위 `du -sb` 값을 직접 합산해 검증했다(개별 항목 합 = 88,769,924,161 B, 재귀 `du -sb data` 전체 명령은 파일 수가 많아(아래 §5 참고) 이번 세션 내 완료되지 못해 백그라운드에서 중단, 합산값으로 대체).

**09-23 조사값(84.5GiB)과의 차이**: 82.68 GiB − 84.5 GiB = **−1.82 GiB (감소)**. 대표님 승인 텍스트에 활성 writer가 계속 쓰고 있다는 관측(§6)에도 불구하고 총량은 09-23보다 줄었다 — 원인 미확인(가설: 자동 rotation/TTL이 일부 동작 중이거나 09-23 측정 시점에 포함됐던 임시분이 정리됨). 이번 세션은 읽기 전용 측정만 했으므로 원인 조사는 범위 밖으로 남긴다.

---

## 3. 처분 매니페스트 — plan I20-d D1~D11 (삭제 0)

열: 단계(D/LG) · 경로 · 현재 바이트(GiB) · mtime · 분류 · 소비자 · 처분 · 예상 절감(추정) · 선행조건 · 승인(빈칸) · 상태

| D/LG | 경로 | 바이트(GiB) | mtime | 분류 | 소비자(ARCH 근거) | 처분(plan 조치) | 예상 절감(추정) | 선행조건 | 승인 | 상태 |
|---|---|---|---|---|---|---|---|---|---|---|
| D1 / LG6 | `C:/pt`(crypto 몫, stockbot 미발견 — 아래 §4) | 376,076,385 (0.35, 5개 폴더 권한거부 과소측정) | 2026-09-23 18:39:38 | 임시(테스트 basetemp) | 0 | 진행 중 워커 0 확인 → 크립토 basetemp·미사용 worktree 삭제(재측정 뒤 잔량만) | 최대 약 55GB(09-23 기준, 이미 대부분 집행됨) | OWN-J | | 삭제 0 |
| D2 / LG1 | `data/replay/runs/replay-cd259c4ab1da71d9` | 22,645,718,183 (21.09) | 2026-09-21 18:59:47 | GARBAGE(ARCH LG1 명시) | 0(매매 소비자 0, 정리 로직 없음) | 매매 테이블(fills·effects·funding·scenarios, 1MB 미만)+run 식별자만 Parquet 추출 → run 제거 | 약 22.6GB | OWN-I | | 삭제 0 |
| D3 / LG1 | `.../replay-bed7a25c0e862959` + 기타 run 9개 + desk_exposure 번들 중복 2개 | bed7a25 6,483,414,727(6.04) + 기타9개 657,514,577(0.61) + 번들중복 842,733,098(0.78) = 합 7,983,662,402(7.44) | bed7a25 2026-09-21 19:26:35 · 번들 2026-09-15 12:3x | GARBAGE(ARCH LG1 명시) | 0(예외 120,510회 루프에도 중단장치 없음) | execution·declaration·요약(~20KB)·report.json만 보존, 원본 run 제거 | 약 7.4GB(plan) — 번들 실측 0.78GB는 plan 추정 0.37GB보다 큼(불일치, §6) | OWN-I | | 삭제 0 |
| D4 / LG2 | `runtime.sqlite3` + `observation_snapshots.sqlite3` | runtime 23,227,363,328(21.63) + snapshots 1,929,560,064(1.80) = 25,156,923,392(23.43) | runtime 2026-09-23 13:16:09 · snapshots 2026-09-23 07:53:15 | 임시(빈 페이지, 원본 데이터는 거래 증거) | 원본 데이터는 runtime 엔진이 소비 중(활성) — 빈 페이지 자체는 소비자 0 | I20 봉인 뒤 `VACUUM INTO` 새 파일 → 행수·해시 대사 → 교체 | 약 17.7GB(빈 페이지 16.4+1.33) | I20 봉인 뒤, OWN-I | | 삭제 0 |
| D5 / LG3 | `source_availability.sqlite3` + `capture_completeness.sqlite3` | source_avail 12,468,117,504(11.61) + capture 2,808,705,024(2.62) = 15,276,822,528(14.23) | source_avail 2026-09-23 14:03:16 · capture 2026-09-23 14:21:08 | 진단(REST 응답 원문, 메타 3중) | 0(ARCH: 매매 소비자 0) | I20-f 압축 보관(일 파티션) → 해시 대사 → 원본 제거 | 약 14GB | OWN-I | | 삭제 0 |
| D6 / LG1 | `ollama_desk_brief.sqlite3` | 8,316,571,648(7.74) | 2026-09-16 13:23:28(9-16 이후 정지 — 생산자 사멸 정황과 일치) | GARBAGE(고아, ARCH LG1) | 0(reader·writer 0, 09-15 `1df94d47` 뒤) | 압축 보관 1회(약 0.15~0.3GB) 뒤 원본 제거 | 약 8.0~8.3GB | OWN-I | | 삭제 0 |
| D7 / LG3 | `liquidation_estimates.sqlite3` | 3,440,050,176(3.20) | 2026-09-22 00:35:30 | 진단(파생 추정치) | 0(보존 함수 호출자 0) | 48h 초과 행 압축 보관 → 새 파일 | 약 3.4GB | OWN-I | | 삭제 0 |
| D8 / LG4 | `research/lab/Kraken_OHLCVT.zip` | 7,885,068,519(7.34) | 2026-09-16 14:24:05 | 재계산 가능(재취득 가능 원천, DP-9) | 0(사용 7% 미만, I21 레이크 적재 전) | 코어 페어 추출(Parquet 0.6~0.7GB, I21 입력) → zip+SHA256 매니페스트 COLD 이동 | 약 7.2GB | OWN-G·OWN-I | | 삭제 0 |
| D9 / LG5 | `.git` | 4,402,232,259(4.10) | 2026-09-24 02:01:30(활성 — 진행 중 커밋 활동) | 임시(개발 산출물) | 해당없음(개발 도구) | `refs/codex/turn-diffs` 삭제 + `gc --prune=now` | 약 4.3GB | OWN-J(Codex 세션 영향 확인 선행) | | 삭제 0 |
| D10 / LG5 | `rust/target` | **측정 불가 — 현재 경로 없음** | — | 재계산 가능(빌드 산출물) | 해당없음(빌드 도구) | C10-08 뒤 `cargo clean` 1회, 이후 상한 8GB | 약 3.9GB(plan 09-23 6.2GB 기준, 미실측) | OWN-F | | 삭제 0(대상 부재) |
| D11-a / LG3 | `scan_dispositions.sqlite3` | 766,648,320(0.71) | 2026-09-23 07:53:21 | 진단(I36 증거로 이관만) | 0(현재), I36 dual-run 진단용 이관 대상 | 압축 보관 | 약 0.7GB | OWN-I | | 삭제 0 |
| D11-b / LG3 | `learning.sqlite3` | 576,655,360(0.54) | 2026-09-20 08:59:50 | 진단 | 0 | 압축 보관 | 약 0.58GB | OWN-I | | 삭제 0 |
| D11-c / LG3 | `calibration.sqlite3` | 546,189,312(0.51) | 2026-09-23 14:21:14 | 진단 | 0 | 압축 보관 | 약 0.54GB | OWN-I | | 삭제 0 |
| D11-d / LG3 | `hyperliquid_observations.sqlite3` | 569,475,072(0.53) | **2026-09-24 01:45:21(측정 5분 전 — 활성 writer, §6)** | 진단 | 0 | 압축 보관 | 약 0.55GB | OWN-I | | 삭제 0 |
| D11-e / LG1 | `data/backups` | 342,446,080(0.32) | 2026-09-03 13:59:13 | GARBAGE(사전 보정 백업, superseded) | 0 | 매니페스트 → 삭제 | 약 0.34GB | 10% 전 승인 즉시 | | 삭제 0 |
| D11-f / LG3 | `data/direction_feed/direction_feed.sqlite3` | 112,640,000(stat, 0.10) | **2026-09-24 01:50:04(측정 4분 전 — 활성 writer, §6)** | 진단 | 0 | 압축 보관 | 약 0.11GB | OWN-I | | 삭제 0 |
| D11-g / LG5 | `logs/` | 344,467,831(0.32) | 2026-09-21 21:11:39 | 임시(회전 없음) | 해당없음 | 회전 + zstd | 약 0.34GB | OWN-J | | 삭제 0 |
| D11-h / LG5 | `pipeline/results/*.stderr.txt`(28개 파일) | 106,037,841(0.10, `pipeline/results` 디렉터리 전체는 473,814,976 B=0.44GiB — stderr만 별도 합산) | — | 임시(실패 루프 stderr) | 해당없음 | 상한 부여 | 약 0.49GB(plan, 디렉터리 전체 기준으로 보임) | OWN-J | | 삭제 0 |
| D11-i / LG5 | `research/lab`(Kraken zip 제외) | 425,989,380(0.40) | 2026-09-17 06:52:28 | 임시(캐시) | 해당없음 | TTL 정리 | 약 0.3~0.4GB | OWN-J | | 삭제 0 |
| D11-j / LG5(plan 미기재, 추가 발견) | 구 `.tmp` + `.tmp_pytest_s16*`(8개) + `.venv`(레거시, `.venv-win`과 별도) | `.tmp` 221,432,902(0.21, 일부 pytest 하위 권한거부 과소측정) + `.tmp_pytest_*` 8개 대부분 권한거부로 0(과소측정) + `.venv` 177,881,853(0.17) = 확인분 합 399,314,755(0.37) | `.tmp` 2026-09-16 23:38:27 · `.venv` 2026-08-08 15:04:20 | 임시(구 venv·테스트 산출물) | 0 | gc·회전·압축(plan D11 "구 .venv·.tmp 0.4GB"에 해당, plan 표엔 경로 미명시 — 이번 세션에서 실제 경로 확인) | 약 0.4GB(plan) | OWN-J | | 삭제 0 |

**LG7(Arm A 잔여)**: ARCHITECTURE §3-9 표 자체가 특정 경로 없이 "runtime 잔여 약 6.8GB 등"으로만 기재하고 "크기 미측정"이라 적혀 있다. 확인한 범위에서 이 항목에 대응하는 별도 경로를 특정할 수 없었다 — 지어내지 않고 "경로 미특정, 측정 불가"로 남긴다.

---

## 4. `C:/pt` 세부 (D1, 삭제 없음)

| 경로 | 바이트 | 비고 |
|---|---|---|
| bench_sla | 491,969 | |
| heavy_run.lock | 0 | |
| lowprio.py | 2,894 | |
| pytest_supply_supervisor | 5,788,521 | |
| tM1 | 12,084,180 | |
| wt_f1 | 0(과소측정 — `.pytest_cache` 권한거부) | |
| wt_live_ui_polish | 58,250,651 | |
| wt_s1 | 0(과소측정 — `.pt4`·`.pytest_cache` 권한거부) | |
| wt_s2 | 0(과소측정 — `.pt3`·`.pytest_cache` 권한거부) | |
| wt_s3 | 0(과소측정 — `.pytest_cache` 권한거부) | |
| wt_t2 | 0(과소측정 — `.pt` 권한거부) | |
| wt_ui_current_polish | 27,551,299 | |
| wt_ui_original_migrate | 189,642,851 | |
| wt_ui_vnext | 82,264,020 | |
| **합계(확인분, 하한)** | **376,076,385 (0.35GiB)** | wt_f1/s1/s2/s3/t2 5개는 하위 캐시 디렉터리 권한거부로 실제보다 작게 잡힘 |

**stockbot 몫**: 이번 실측 범위(C:/pt 최상위 14개 항목)에서 stockbot으로 식별되는 폴더를 발견하지 못했다(확인한 범위에서 미발견 — 전부 crypto 접두사: `wt_f1/s1/s2/s3/t2`, `tM1`, `wt_ui_*`, `bench_sla`, `pytest_supply_supervisor`, `lowprio.py`, `heavy_run.lock`). plan D1 표의 "stockbot 약 9GB 포함" 문구는 09-23 정리 이전 70GB 기준이며, 2026-09-23 완료 커밋(`a5f22fca`, 70GB→425MB) 이후 stockbot 몫이 남아있는지는 이번 측정으로 확인되지 않는다.

`data/archive/pt_legacy_20260923/`(09-23 정리 보관본, 삭제 대상 아님): 21,553,264 B(0.02GiB) — `MANIFEST.json` + 12개 zip(worktree별 압축본). `data/archive` 최상위 합계와 일치.

---

## 5. 측정 미완료 항목 (지어내지 않음)

- `data/replay/datasets`: 261,141개 파일(find로 확인) — `du -sb` 실측 완료: **1,281,604,187 B (1.19GiB)**, plan 추정 1.28GB와 일치.
- `data/replay_archive` 전체: **8,512,185,078 B (7.93GiB)** 실측 완료(대형 파일 수로 지연됐으나 세션 내 완료).
- `data/` 전체 재귀 `du -sb data`(단일 명령): 파일 수가 많아(주로 `data/replay/datasets` 261K개) 이번 세션 시간 안에 끝나지 않아 중단. 8개 최상위 항목 개별 합산(§2, 88,769,924,161 B)으로 대체 — 개별 항목은 모두 실측했으므로 합산값의 신뢰도는 동일하다.
- `rust/target`: 측정 시도 시점에 **경로 자체가 없었다**(`stat`/`du` 모두 "No such file or directory"). `rust/Cargo.lock`·`Cargo.toml` mtime이 2026-09-24 01:51로 이번 세션 시작 직후였고, OWN-F(대표님 2026-09-24 승인 설치·의존 변경) 작업이 동시에 진행 중일 가능성이 있다 — 다른 에이전트 파일이라 침범하지 않고 "없음(동시 작업 중 정황, 이미 처리됐거나 경로 변경)"으로만 기록한다. plan 09-23 실측값 6.2GB는 참고용으로만 인용, 이번 세션 실측 아님.

---

## 6. 관측 사항(경고를 숨기지 않는다)

- **활성 writer 정황**: 측정 중(`date` 01:46:16 → 01:51:51 → 01:57:05) `data/auto_trade_runtime/hyperliquid_observations.sqlite3`(mtime 01:45:21)와 `data/direction_feed/direction_feed.sqlite3`(mtime 01:50:04)의 mtime이 세션 진행 중 시각과 겹쳤다. 이는 무언가가 지금 이 스토어에 쓰고 있다는 뜻이다. `./ctl bot status` 등 상태 확인은 이번 작업 범위(읽기 전용 du/stat/df/date만) 밖이라 실행하지 않았다 — I20 표에는 "봇 정지 실측"이 전제(LG0)이므로, 봇 가동 여부 확인은 대표님 또는 담당 에이전트가 별도로 해야 한다.
- **D3 번들 중복 실측(0.78GB) vs plan 추정(0.37GB) 불일치**: `session_20260911_desk_exposure_execution_bundle`(841,219,210 B) 하나만으로 plan 추정 총합을 넘는다. 축소 집행 전 재확인 필요.
- **`.git` mtime = 측정 시각과 거의 동시(02:01:30)**: 다른 세션/에이전트가 동시에 커밋 활동 중인 정황 — 이번 세션은 `git status`/`git diff` 등을 실행하지 않았으므로(범위 밖) 영향 없음.
- **rust/target 부재**: §5 참고, C10-08(OWN-F) 동시 작업 가능성.

---

## 7. 합계 요약

| 항목 | 바이트 | GiB | 비고 |
|---|---|---|---|
| `data/` 합계 | 88,769,924,161 | 82.68 | §2, 8개 최상위 합산 |
| `data/` 밖 레거시 대상(D1 C:/pt + D8 Kraken zip + D9 `.git` + D11 logs/pipeline stderr/research cache) | 13,907,649,350 | 12.95 | D10(rust/target) 미실측이라 제외 |
| 레거시 전체(참고, D10 제외) | 102,677,573,511 | 95.63 | data/ 합계 + data/ 밖 합계 |
| 09-23 조사값(84.5GiB)과의 차이(data/ 기준) | −1.82 GiB | | §2 참고, 원인 미확인(가설만) |
| C: 여유(1회차) | 219,645,530,112 | 204.56 | §1, runway는 48h 간격 3회 필요(2회차 ≥ 09-26 01:46) |

---

## 남은 위험
- 디스크 게이트는 1회차뿐이라 PASS/FAIL 미확정. 2·3회차(≥48h 간격)가 나와야 runway 계산·판정 가능.
- `rust/target` 부재 원인(동시 작업 가설)을 확인하지 않았다 — 다음 세션에서 재측정 필요.
- 활성 writer 정황(§6)은 I20 "봇 정지 실측" 전제와 배치될 수 있다 — 대표님/담당 에이전트 확인 필요.
- D3 desk_exposure 번들 실측이 plan 추정보다 커서, 압축 보관 전 재확인 없이 예상 절감치를 그대로 쓰면 과소 계상된다.
- `C:/pt`의 wt_f1/s1/s2/s3/t2 5개 폴더는 권한거부로 과소측정됐다 — 실제 하한만 확인, 상한 불명.
- 삭제·이동·VACUUM은 이번 세션에서 전혀 실행하지 않았다(상태 = 전부 "삭제 0").

---

## C10-16 실행 — 2026-09-24 (data/auto_trade_runtime 밖: D2 · D3 · LG1)

승인 근거: PLAN.md §3 OWN-I "레거시 데이터 삭제·이동 — 승인 2026-09-24 — 단계마다 처분 매니페스트 → 보관·원본 대사 → 별도 호출로 삭제". 순서: ① 처분 매니페스트(경로·바이트·mtime·sha256) → ② 보존분 legacy export → `crypto-runtime archive seal` → `archive verify` 3중 일치 (SQLite 원본 행 논리 해시 = Arrow 사본 논리 해시 = Rust seal 논리 해시) → 삭제 직전 경로·크기 재확인(217건 차이 0) → ③ 별도 호출로 삭제 → ④ `du -sb` 전후. `data/auto_trade_runtime`은 읽지도 쓰지도 않았다(C10-02 측정 창). 도구: `rust/target/release/crypto-runtime.exe`, `python/src/crypto_etl/legacy_export.py`.

### 단계별 처분

| 단계 | 대상 | 보존(방법) | 제거 | 전 B | 후 B |
|---|---|---|---|---|---|
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9`(5년 5m 재생, 29%에서 외부 kill) | 매매 테이블 31개(runtime 28 + risk_decisions 3, capture_receipts 2,182,419행 제외) → y 봉인 · run 식별자 `data/replay/handles/24796d0b1e12.json` 제자리 | 파일 27개 + 디렉터리 | 22,645,718,183 | 0 |
| D3 | `data/replay_archive/…/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959`(예외 120,510회 루프) | 요약 `pipeline/results/…/historical_full_pair_20260911/{declaration,execution,child_processes,process_sample_01}.json` 제자리 | 파일 29개 + 빈 상위 `runs/arm-a`·`runs` | 6,483,414,727 | 0 |
| D3 | `data/replay/runs/` 나머지 run 9개 store | 각 run `report.json` 9개 제자리(36,883 B) | store·wal·shm·lock 파일 161개 | 657,514,577 | 36,883 |
| D3 | desk_exposure 번들 중복(`data/replay_archive/session_20260911_desk_exposure_execution_bundle`) | **전부 보존(삭제 0)** — 아래 '제거하지 않은 것' | 0 | 841,219,210 | 841,219,210 |
| LG1 | `data/backups/learning_pre_compaction_20260903_135617.sqlite3`(learning 저장소 2026-09-03 13:56 압축 전 백업) | 유일본으로 취급: 전 테이블 9개 → x 봉인, **원본 보존(삭제 0)** | 0 | 342,446,080 | 342,446,080 |

- 삭제 합계: 파일 217개 · 29,786,610,604 B. 제거 디렉터리: `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959`, `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a`, `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs`, `data/replay/runs/replay-cd259c4ab1da71d9`.
- `du -sb` 전 → 후(전 = 삭제 전 한 번의 `du -sb` 호출 값을 경로별로 합산, `data/replay` 24,654,833,076·`data/replay_archive` 8,512,185,078 합계는 위 §2 C10-15 실측과 일치 · 후 = 경로마다 별도 호출): `data/replay/runs` 23,303,232,760 → 36,883 · `data/replay_archive` 8,512,185,078 → 2,028,770,351 · `data/backups` 342,446,080 → 342,446,080 · `data/archive` 1,783,715,409 → 2,158,942,826(보존 staging + 보관 사본). `data/replay` 전체는 datasets 261,141개 파일 탓에 재측정하지 않고 24,654,833,076 − 23,303,195,877 = 1,351,637,199 B로 계산(측정 아님).
- C: 여유 230,749,106,176 B(2026-09-24T05:57Z `df -B1`).

### 보존분 봉인 (job_id · verify)

40개 테이블 · 행 14,103 · 테이블 전체 행 14,103 · unplaced 합계 0 · export 340,337,360 B · 보관 사본 34,546,475 B · verify 3중 일치 40/40(이 표 생성 때 다시 실행). 열은 C10-01 봉인 보고와 같다: 행 = 사본 행 수, 테이블 전체 행 = 스냅샷의 테이블 행 수(`consistency.table_rows`), unplaced = 창 열 NULL·형식 불일치로 어느 창에도 못 든 행(전체 사본은 —), 논리 해시 = SQLite 원본 행에서 계산한 값(= Arrow 사본 = Rust seal), export job = staging 디렉터리 이름. 이 절의 보존분은 모두 전체 사본이다.

| store | partition | 창 / 전체 사본 사유 | 행 | 테이블 전체 행 | unplaced | 키 최소 | 키 최대 | export job | 논리 해시 | job_id | 보관 사본 | 보관 사본 sha256 | verify | 비고 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/risk_decisions.capture_receipts` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 45 | 45 | — | ["025ae1356a309bace8a87b59efa58f9e8768dd0a28529029088fb46ebc3e79aa"] | ["f4c5a39679774d3ce7819e0bf2da271c558170b939756b1a59a16345f254beaf"] | `24f7c2a453e7be2618f8283c6d9d157f` | `d26607a7d1ff92754b60a8a6c1c309be64848de57a8fa5b7e7d59ca851ce0453` | `837b3b6b74a3df6565a6eb66b6589f5f` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/risk_decisions.capture_receipts/part-29.parquet` | `da4a53d14d97f81f0f32ccb0981ceb95e8650e46a5f5f66e0d1df8ea309d18b0` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/risk_decisions.risk_decisions` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 45 | 45 | — | [1] | [45] | `08a4ebc1dd692b601264d4c28630c0e6` | `87174e4a8012750b45d10f7b8ba39c105ac503ebe475930ac92968414d66e023` | `9b73d1f78dc809579a0ec2c8999c100a` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/risk_decisions.risk_decisions/part-30.parquet` | `5345d2898a9d112a538ccfc9b2f1fca56e05966b21ba15047c071dd327789a80` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/risk_decisions.sqlite_sequence` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 1 | 1 | — | [1] | [1] | `01138f6f1f706891195f873bc2572058` | `9c705ce36a4bd8504b330d63abb2e8fd1ccb39909a29c3c17bf87a3da18e9b98` | `2c993f53c16bd9c9e9250c2a2937aed8` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/risk_decisions.sqlite_sequence/part-31.parquet` | `0cb3765d64dffe9f3514763e1207a76472281de9b8a985b07b264dc9d77d955e` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.authority_versions` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 1 | 1 | — | [1] | [1] | `9ddbf8704c60057b70543979beb392f6` | `9641a335c4f3d6b1a87ecd67ff9c3119e31edace4d5c7844f1f8898b2063a536` | `a4d3ea7037b10806fb46869a6db73c78` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.authority_versions/part-1.parquet` | `0e084b471e43e5c6ebe96e1673472633633a0d9e7766fbe526125e22998a159f` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.binding_telemetry` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 50 | 50 | — | [1] | [50] | `7cf62c60afc9d6556bda86d69cdecff7` | `d2f1cfddd30cbffad76d021f7fae94a96405d5646e43e116940d9b052818bb69` | `add60928f830bb0d9e1ec0ecb81d9205` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.binding_telemetry/part-2.parquet` | `152330fa5aeb98dd02b432ff167b77100669aef685c2bd33f0a3a0dd59be2f39` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.binding_telemetry_effects` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 30 | 30 | — | ["approval-13278fe0320a303ef18eb4a8"] | ["approval-fa63a166c01f2570386ea433"] | `459f80cd9dcb6477eecf204f6ce002c4` | `bfc8f7ad08bfec6352e33a0a8c38c96aec87bfebcfbb2daee30481ddbdd9238b` | `14f6e0fc250fd788ea95d00ff988ef9b` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.binding_telemetry_effects/part-3.parquet` | `1c5e34a39889d2cd93ae513aebc72c7b8886db735d18cff064e507b5da4db9fa` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.effect_approvals` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 96 | 96 | — | ["approval-13278fe0320a303ef18eb4a8"] | ["mnga-protect:mng-f252adde006f8331f0f89ffb:36490e3f58b4"] | `b77aac3f61201ba3addca501876b1fc0` | `cf92d8bf1c20b457d20c1bbc43bdce6cafc6713d5706979200ad36152a239717` | `11d003988c73c2b8c85ee3b69d7a598d` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.effect_approvals/part-4.parquet` | `aa22eec5fbdc3abe2d9e0531e7939965cc0a9f086f700d44487d028877b772ca` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.effect_outbox` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 96 | 96 | — | ["effect:approval-13278fe0320a303ef18eb4a8"] | ["effect:mnga-protect:mng-f252adde006f8331f0f89ffb:36490e3f58b4"] | `01ac1df4f814993e3a231c2037e26325` | `f6dfb93d80176f4ebf6b699f820acc87d075a043d7c4eeab80f1d2e5fcaf3da2` | `d40da1f3d96e7a3fd12696b94aea6f30` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.effect_outbox/part-5.parquet` | `443e0825b6b21ff11ebc082581a1a83fbf16eda0ddb6ffc7f40ab87d285c1133` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.effect_transitions_v1` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 640 | 640 | — | ["0076c9c98f43c419fed65aa96bd144d8ff59f10b1b585783e04c6ad05276c464"] | ["ff10408f5379dd276580f51941827908fa9c955e40e96b739e99a7545d72cb42"] | `f47ecd1884590ff889ef5d2e229289d1` | `563a532aab1f165939fb099955fe944b6e7ddcb82082474b109b6a485d0681e6` | `58988d4e4764d6a0bfff57f8933f0631` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.effect_transitions_v1/part-6.parquet` | `058a5603656d2865ad97696ac6671ab181ce64449b51a9c96aa15700fb97472a` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.execution_events` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 236 | 236 | — | ["entry-fill-v1\|v3e-01b13770e0711d3b0bbcc3b7\|filled"] | ["shadow-f70fbc017984f7ecc5d66d78e0e05de8"] | `1562859f9f0e7b77cab234c9b33e60f3` | `a3534b5031d2d1b71485f1ae2fa1cd290b4fa038b45556b8d166a712539e1cd8` | `504a76031a78868fbab769868175a5d6` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.execution_events/part-7.parquet` | `96c82dd7f63bf268a6176f85ff019a7f33393b64539afcd03274596f31e21974` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.execution_order_facts` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 96 | 96 | — | ["mng-protect:mng-1100a105c44e4737d6fdff51:a305592da17f"] | ["v3e-f93ef201b0d9366f1bb4335d"] | `895fa509a0131d5ea82396fedad9548e` | `787d4ae43c992d8c7a8fdaa3ccc8dd972d5ed7e3d0cd10b1000e44b5d6579d96` | `4f44ab4d598359d870d30ebde2a994a5` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.execution_order_facts/part-8.parquet` | `02f6edba1a5914c7ee9f58a81d58ff4ad43822857b239264f5f791d7ffeacfbe` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.execution_projections` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 96 | 96 | — | ["mng-protect:mng-1100a105c44e4737d6fdff51:a305592da17f"] | ["v3e-f93ef201b0d9366f1bb4335d"] | `205a631de73e1ceabc701423792b142c` | `8d4e5aa6a7470b9ceac3eb1db9f64d02062e721b9d2883a99f7d5ce79121718d` | `aedcf0c62c9965ba67109592fd19a81b` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.execution_projections/part-9.parquet` | `bbfec2c719ef21385131f74586811a48d24bcf43d446d19a43726b39db690a9c` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.intents` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 0 | 0 | — | null | null | `6fed6544fc593d82efd8084440f28d5e` | `49647b046497029b9a2cb3a480ed81ee04b626e5e87d64c57c28d74cf317db9d` | `1a3c9042e509818c928540ad1187915c` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.intents/part-10.parquet` | `b3b7787f34118129ad5b8f5482795c0dabfe7efbe4b59baf4d97c98254c17011` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.ownership_leases` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 2 | 2 | — | ["effect-outbox"] | ["v3-runtime-owner"] | `1414e0e25e54be567a2319cff6a8f3d0` | `cbe6ae633ae039626307b7b123d6a2cc220556bc6059ff7cf5d891148386cea3` | `ba80352eb90174b6d9688197c9b525b7` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.ownership_leases/part-11.parquet` | `6ccfa16cd6141148abfb54dd4853ccda9f352dcfdbc73b7b379ffaa76f5b7f51` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.passive_conflict_resolution_outcomes` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 0 | 0 | — | null | null | `2f854b0d5875747cf9247e35f01b4e13` | `7d54bf1894dbcc79697f89c437857ac6f203909b8ed4c57698b20a77697772c0` | `56f19796c22da8a9f84541dd1eb63713` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.passive_conflict_resolution_outcomes/part-12.parquet` | `9d398f2e5d5f0d481eb7207ad9638fc00c8cfde55f7da6449dc72f497e2ca6a5` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.passive_conflict_resolution_requests` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 0 | 0 | — | null | null | `129ea3a8db848910348654e03f48e016` | `73cec0b491203c4d713d80fa21861506e2e884ef26cd3c2f777a79d0d47df050` | `c5f288d9147e5c497c6f5ccecacc2852` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.passive_conflict_resolution_requests/part-13.parquet` | `b7f2b657fc4eac4a0a7fb27e1e4ff11ebfd61934a067419d3d08652bcc411126` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.passive_order_projections` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 0 | 0 | — | null | null | `f1f373f37d13b7b4aba3f0f9b636ec64` | `29b9f8fee0fe5cd46a14767007f6ed984aae851ed1dcb25f3b43792706251c25` | `1f0dedc7bddc59180bf00f79482e0e1e` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.passive_order_projections/part-14.parquet` | `36959d2dd6a82955558561d28fc588714924ddb9b4d825cc354edb027f957a82` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.position_signal_arrivals` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 22 | 22 | — | ["scenario-7b77aeaafeb0a1eb2f3b:leg1:BTCUSDT:short","12b832980dce379ceb4a18e9e6b21e31f2ae34f1a702e04daad0f386c2deef2b"] | ["scenario-7b77aeaafeb0a1eb2f3b:leg1:BTCUSDT:short","fef20f9c03c9b4ef3cf17427653e8231942dd1095969f659a0bdf1a29edb432b"] | `f3858792345a752533cb30320e6d5416` | `80949d73ceb2eadf58f8e6e20b8872db356af5af4f5d22d1b5e37b5375821d3d` | `b8ccd49cc3b81adef6d775f65c46b5e9` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.position_signal_arrivals/part-15.parquet` | `c283992a790704e012da4a34f64353688d891ecdb03126e525d090ae35d8f885` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.post_risk_dispositions` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 0 | 0 | — | null | null | `6fccf89df2e2df7c1bfd1657e9c3b6ff` | `741895599ae640d9ae1e927c76c145593d95aafa27786bc4e129bf1f73b50186` | `77c42ae41ad83a9771a589fb2d7a08a9` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.post_risk_dispositions/part-16.parquet` | `49e50fd9c622e0d59a0dd928683211a69d171fbbef4e3f8a90b624d283ee2ed9` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.protective_eval_watermarks` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 1 | 1 | — | ["scenario-7b77aeaafeb0a1eb2f3b:leg1:BTCUSDT:short"] | ["scenario-7b77aeaafeb0a1eb2f3b:leg1:BTCUSDT:short"] | `32a5dce12af0ef91d5c85e93d684fc85` | `dd05d5b0752e90fd16bf7899f8b28bc68608ec640b255bfd6e32873c2d0f9f57` | `8f6f779031bff8749562cb1379523398` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.protective_eval_watermarks/part-17.parquet` | `ed94a1039de295eeca309d07d4afe43f209097244c961e03205d6d91027c4f7f` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.risk_reservations` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 30 | 30 | — | ["reservation-018255336db3f0d918abb413"] | ["reservation-fb950a57ee579533e041b7e9"] | `8cf532433f0a9f187bc81c6cda9aab97` | `18d2e7206c1cb011b1320a36c2cb9e138726d8b4e8348152ad80a8d105f863c1` | `83759b9fe68d5b92dffd72b14c8049ad` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.risk_reservations/part-18.parquet` | `503160252352e2a0dc1eab07726bc83956acb80be5ab20931e2def681cf61e52` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.scenario_legs` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 2 | 2 | — | [15] | [16] | `c91fd8ee7e4a056339884b7b965ec100` | `071a4e861d8015805e22117b2c277dd25a8cc8b1353f743be6d76c12135958c0` | `1542db42e192d69afa6dc2145c9201b4` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.scenario_legs/part-19.parquet` | `91157ff4fad9c585c2f05bd706af9e871e7f529fcd9144508e12bd75c5e8c16a` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.scenarios` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 2 | 2 | — | ["scenario-1750681fd8344d31671a"] | ["scenario-7b77aeaafeb0a1eb2f3b"] | `a4c47b389cb34950fb7c3bcb23f0eb87` | `ace9a003273550f8b1e0be6e4e4a4dbf813f42b1df675bd7fa1d1a94998a0ec7` | `c63fa404abe2d1b344ec03674abcf26f` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.scenarios/part-20.parquet` | `8553081f219ade13fd3d07552da4f1f2c696c4022f5725eca725bf8abafc4762` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_account_fills` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 65 | 65 | — | ["entry-fill-v1\|v3e-01b13770e0711d3b0bbcc3b7\|filled"] | ["shadow-f70fbc017984f7ecc5d66d78e0e05de8"] | `c75a09c5ddbb24fa54ecede8888d3915` | `244033779c9d2055073bd8abd5087b6593186e9ddbbb26087cb3e0b88c08625d` | `9f7472b8a20d029bb4da0374348438b2` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_account_fills/part-21.parquet` | `e2f4e53e502ad36bb807208ce81becccdc9d402fbc313b0d116d2b55ee976670` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_account_positions` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 1 | 1 | — | ["scenario-7b77aeaafeb0a1eb2f3b:leg1:BTCUSDT:short"] | ["scenario-7b77aeaafeb0a1eb2f3b:leg1:BTCUSDT:short"] | `da96029522d49b2df77de27d2b7c165c` | `8d1866625ae5ae7bd5fe071337b9fcae326ab7a2e0d030328f8401877a3eb6b8` | `e416d2b016ae4468df63ac479b75644d` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_account_positions/part-22.parquet` | `c36c3c6d6c8000a8c9fcdfae6e2e4cb832cc2f2984e0733fc908c79890819976` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_account_state` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 1 | 1 | — | [1] | [1] | `e187879d3992490c15dc78956297420b` | `23e806c511a22cacb48261482aa78f06e27a59e8bfc8257ba1a8078d9ce23f76` | `0cce1a2a1b5693fd44f97055ea652187` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_account_state/part-23.parquet` | `77affe26e054b6f0e9cdafdc88ba71e20d3bd318b730ef4c8aeef2f0b6245b39` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_fill_economics_revisions_v1` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 0 | 0 | — | null | null | `f86d1325ba76d88f03593c788d4cc95d` | `76f122f3ff95ebe18bd6425ac77f281eb1de404bc9a33112eae6b11410770d95` | `460cb4edc128f80227b983a3352d6d71` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_fill_economics_revisions_v1/part-24.parquet` | `0792f573b23fc57ebe368e9bab3cf33f16a20fe4cb7dd6f4ff85465719cba6e3` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_funding_accrual` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 0 | 0 | — | null | null | `6fd1d0df3eecc574b7ee584981966311` | `0cb7e628fb8235c920694c4b2e06fd6ac1b87834d83a6dac70b5a720fe1462c7` | `909bd04302e465b4f6116a73d6629c86` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_funding_accrual/part-25.parquet` | `9f77601e146da29d64dd67c5b70e873baf5db2a54a290b15e2f49c1c01d8981a` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_funding_coverage_v1` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 25 | 25 | — | ["scenario-0af33c2e7d0ffa909048:leg1:BTCUSDT:long"] | ["scenario-fbd49c820e7c764a48dc:leg1:BTCUSDT:short"] | `0af5cb80c915775eaad452ee72bdc470` | `8abce36cba1b6b18a38260143edd6df88a722003c31c453bfcf5f7a59c367c4d` | `940c570dafbbe7740311846c72873208` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_funding_coverage_v1/part-26.parquet` | `9768a5764f03166eaf3204766f817f85e4fc305d0fcddb467a6cd0e6298bb6fb` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_funding_settlements` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 623 | 623 | — | ["scenario-0af33c2e7d0ffa909048:leg1:BTCUSDT:long",1629446400] | ["scenario-fbd49c820e7c764a48dc:leg1:BTCUSDT:short",1638777600] | `089b68fb393b7bc3504de25f140defe6` | `b1bd16eea2d1792def38e6e5252b22b5bdb37354deb55fbdcb0d21a638e4af09` | `b90651dea3f0ebcadaf3e00455c476cf` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.shadow_funding_settlements/part-27.parquet` | `854b06885069c65f2189a7fcb007b82532a9dc51242dc29b56064851f368bf54` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| y | `legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.sqlite_sequence` | full copy: C10-16 D2: trading table of failed replay run replay-cd259c4ab1da71d9 (killed at 29%) | 1 | 1 | — | [1] | [1] | `dfd80efe7912865adc694a00ab8c2e08` | `cd4fdc54ddca36c3ca42f87e868f53fee655a9de0f19c54f30592a7c47ef276b` | `f470cf75dbbff4d941b01fe47c5dab9d` | `RAW_ROLLING/y/legacy_reduction_20260924/D2-replay-cd259c4ab1da71d9/runtime.sqlite_sequence/part-28.parquet` | `7c1f5df68714a9909a43ac4f7f065d476b908279345049a691240f64d01a8a49` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| x | `legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/capture_receipts` | full copy: C10-16 LG1: data/backups pre-compaction learning backup 2026-09-03 (kept, redundancy not provable) | 7799 | 7799 | — | ["00018edf3e0904e51515291a51584b08e17d4d708d76bccd03487656ae7df0b0"] | ["fff43fd716f13f3e53ffdbfa1d2d36aa4f3b696c6ac0479600c26feeba772e57"] | `c134e5e4524c3677db6eda3b467a7cbc` | `10a1914514f65b74c5c65431279d06a27bc94be0fb11dcf26b514478a40b3a18` | `fd0b579e335cd867a988dd0a6e5cb607` | `SOR_PERMANENT/x/legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/capture_receipts/part-83.parquet` | `3f053193224491bfd6221083d8f6163b44ef6f60a2c94b12a123145c91433339` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| x | `legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/counterfactual_outcomes_v1` | full copy: C10-16 LG1: data/backups pre-compaction learning backup 2026-09-03 (kept, redundancy not provable) | 0 | 0 | — | null | null | `7dbf38fff525ddc009e1c3efb9c3b361` | `b7ed3705365a8d004e937cc43cb080860a0d8fbe88b913c2fb3b43f6ec8537c2` | `0dc1ac32c5b4dc67b4adc5a999ab6236` | `SOR_PERMANENT/x/legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/counterfactual_outcomes_v1/part-84.parquet` | `cd51bf70e4a9034e1fbfa10d32672d897f09a5fbd74e33d0354d17d3ce4b88a2` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| x | `legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/decision_contexts` | full copy: C10-16 LG1: data/backups pre-compaction learning backup 2026-09-03 (kept, redundancy not provable) | 912 | 912 | — | ["manage-0032cefe79717080c20d4cce"] | ["manage-ffad2eb6de0ff57300b442d9"] | `58ea9aba83da3b19e621e0a88265f5d0` | `de3de660a4d536e0a22f256c70d6e6470789264e5ccd4a62d3145119018be4c4` | `8fa6bc286d86150df8c2b317b33708bd` | `SOR_PERMANENT/x/legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/decision_contexts/part-85.parquet` | `7beed6b4b4e29e997843acc8ebb73e93f095294231bff14bd01dbb997c02451b` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| x | `legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/evidence_events` | full copy: C10-16 LG1: data/backups pre-compaction learning backup 2026-09-03 (kept, redundancy not provable) | 1349 | 1349 | — | [1] | [1349] | `0d5d89ac11bc4da763d30b8ae518b25b` | `1afff2a7ff6cbe47678b14bf8c6fb13f91112592afa3a27744720757331902a9` | `e52298e645bd4110711419f6ab54583b` | `SOR_PERMANENT/x/legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/evidence_events/part-86.parquet` | `cff7667fb1ce348e51c46139e7fd494835324c21d78d0a610709551de0a0ce16` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| x | `legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/exit_reviews` | full copy: C10-16 LG1: data/backups pre-compaction learning backup 2026-09-03 (kept, redundancy not provable) | 10 | 10 | — | ["scenario-05f23b606a8e39830ee5:leg1:XRPUSDT:long"] | ["scenario-f50364194eb21ba01012:leg1:BNBUSDT:short"] | `7861a61de19d999f2a33eaf827683f02` | `348b202bf5f6e1cdf533f7b8dae2f5f9309380ed272d4699071f862f4a09c01e` | `78e875512a39d9bff67a1cd242022bb8` | `SOR_PERMANENT/x/legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/exit_reviews/part-87.parquet` | `9b44cccd4e39c0bd539d818035ee9b927e02cfa96586ac72daa30b2bb109a9d9` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| x | `legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/graduation_proposals` | full copy: C10-16 LG1: data/backups pre-compaction learning backup 2026-09-03 (kept, redundancy not provable) | 0 | 0 | — | null | null | `1009208c962945339a13399ad74b9ab5` | `ebab6bb982441e19f5d37217f9c340481855b9a369a2a89c8ff19bdd6e0747a1` | `771de8931390ef9aecb4538c98a46501` | `SOR_PERMANENT/x/legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/graduation_proposals/part-88.parquet` | `15c5a922c5774e7541e26652f83ad9e8c78f0217a7137b2861f63da659e709df` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| x | `legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/manage_decisions` | full copy: C10-16 LG1: data/backups pre-compaction learning backup 2026-09-03 (kept, redundancy not provable) | 912 | 912 | — | ["manage-0032cefe79717080c20d4cce"] | ["manage-ffad2eb6de0ff57300b442d9"] | `8acc01f46dd9f05d387750c4a2af8e42` | `453db7c65029c41eee0e60a5d851e89460ab0d2bd2d85870d010d0dcf3409700` | `7fa64734d4478b265b45a618d17248f1` | `SOR_PERMANENT/x/legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/manage_decisions/part-89.parquet` | `9b28e444278537f51456e78245f1d4870581bc008a45911bc7ad99c23013ba3c` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| x | `legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/manage_decisions_seq` | full copy: C10-16 LG1: data/backups pre-compaction learning backup 2026-09-03 (kept, redundancy not provable) | 912 | 912 | — | [1] | [912] | `6b5e2fe579a40b1beb3c2fb437073255` | `5fc643de49b90077ec97cfeba8a624101f88a7a4931b46c37b931d6a250e9c08` | `48f241b56e18cec38947578fd03b7299` | `SOR_PERMANENT/x/legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/manage_decisions_seq/part-90.parquet` | `8be54e7661074ded8572dc32e8031803a7649b93c1bd439288e635593c1e2750` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |
| x | `legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/sqlite_sequence` | full copy: C10-16 LG1: data/backups pre-compaction learning backup 2026-09-03 (kept, redundancy not provable) | 2 | 2 | — | [1] | [2] | `04e1b3e6b1d6faf98b81b8f90f4e4903` | `3fd2bf1d34851d923d9903caf3f6e9a9e00eed4736ebf8143ed83b214dcfa014` | `0ebba5daace58849d84e76dd217f2db8` | `SOR_PERMANENT/x/legacy_reduction_20260924/LG1-learning_pre_compaction_20260903_135617/sqlite_sequence/part-91.parquet` | `714345566459986026a662bf171d283f0f5e11b05b35f829f525622f2957b1d1` | rows_equal=true logical_hash_equal=true sha256_equal=true |  |

- D2-replay-cd259c4ab1da71d9 원천 정체성 `risk_decisions.sqlite3`: 읽기 모드 immutable · db sha256 `02cf4984958ca0287f84f6e747c72685a8bda194885151ebd43305eba9544c64`
- D2-replay-cd259c4ab1da71d9 원천 정체성 `runtime.sqlite3`: 읽기 모드 wal_snapshot · db sha256 `5a3bf869de7346ff0b8784db5463bb342bd18870c2fbcd5cff7956af40a12fd4` · wal sha256 `023e428eb28b433825e6c6000397ca7d85528ce1c6d57bd953c2ae95f15c17b9`
- LG1-learning_pre_compaction_20260903_135617 원천 정체성 `learning_pre_compaction_20260903_135617.sqlite3`: 읽기 모드 immutable · db sha256 `f28442fffdb54ae123e690603c9e33f1d62ea5ce63a35c26b26c8ade69e6c610` · wal sha256 `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`

### 제자리 보존 파일 (삭제 전·후 sha256 동일 확인)

| 경로 | 바이트 | sha256 |
|---|---|---|
| `data/replay/handles/24796d0b1e12.json` | 425 | `d5bd7603368cad544357724bb8f16e9fe054f6ff7062c5263c8387206ca69c2f` |
| `pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/declaration.json` | 2197 | `0f65dc976ffbc06e6c108878441ec41a9ac769bbd70ea63bbe22ee13380eb9f5` |
| `pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/execution.json` | 10565 | `36ee14224cd63d1b6e603b7b2b8ff31551d118ca92b4566ca658570057faccf6` |
| `pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/child_processes.json` | 5209 | `814f93d8b0dd8cc978cfff2814e9425f84d2349ed36676d7a601b7083f51d5d9` |
| `pipeline/results/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/process_sample_01.json` | 661 | `69f79c79db5d151b03f2b7742e2eb73775b3d3beab7ad366216f34ffe7f0e946` |
| `data/replay/runs/replay-08412e748fd417dc/report.json` | 4088 | `ad6d360acf89e42feff4451da04d8f4ca132d60039db37b42e3ddf22dea8edfc` |
| `data/replay/runs/replay-1765ac77eb9121fc/report.json` | 4236 | `d553e059abacb2010a6017125b44e99d9142824d07842bdb1035893bcb4f2908` |
| `data/replay/runs/replay-5340cae0d5b026ff/report.json` | 4081 | `a38ef41170d30a02f2d6c299dd471c841b029bb0b24c086cc05b8590c3f328c3` |
| `data/replay/runs/replay-830489b33598850e/report.json` | 4196 | `887dae03f58afe74fc59adc82468acfbb956b6507fa681e81469b1baca8a47a9` |
| `data/replay/runs/replay-832ab511e83e15f6/report.json` | 4095 | `50d3b73f9bd3e09a905e24db7dd66834cd6924d3bd08c32f3522c6d701a038ed` |
| `data/replay/runs/replay-9ad41bc0fa7cd689/report.json` | 4092 | `2de1787f796bf84c7ad7f358ea62557355a5fc82a84ffa4626517d5ebf93b8fb` |
| `data/replay/runs/replay-ab20152fd1f9fc3c/report.json` | 4092 | `5c7099ed4c1daeac3313c8b9d8cc044451f076ef397162a28612f59648f27b68` |
| `data/replay/runs/replay-b6a37b2da282bb70/report.json` | 3799 | `7f076e0a1163b9c1a5b9f5234281292d5625dfd5923a880a16ecc874626f95c2` |
| `data/replay/runs/replay-e7bd0efa7f73db43/report.json` | 4204 | `4ad1101426cbe9846bec7b0c4b6194d737d6cc4b8aacde2e4a6d55db545e35ca` |

### 제거하지 않은 것 (이유)

- **desk_exposure 번들**: plan D3의 '중복 복사 0.37GB'는 `s12/capture_20260912T150151/150536/151357`의 `runtime/1/runtime.sqlite3`(각 186,126,336 B, sha256 `906aba74…` 동일)을 가리킨다. 그러나 세 capture의 `runtime.sqlite3-wal`은 서로 다르다(`ef319ac2…` · `1c4ccd47…` · `0f4084f4…`, capture_proof.json 기록과 일치) — 원천이 쓰기 중이던 bed7a25 runtime이라 capture마다 커밋 상태(db + wal)가 다른 스냅샷이다. 파일 전부가 같은 capture 단위는 historical_trials·passive_measurements 10개(37,173,288 B)뿐이었다. 전제('중복')가 실측과 달라 이 대상은 삭제하지 않았다. 번들의 나머지(소스 zip·스크립트·고유 capture)도 중복이 아니어서 그대로 둔다 — 줄이려면 capture별 논리 해시 대사 또는 대표님 결정이 필요하다.
- **LG1 `data/backups`**: 원본(`data/auto_trade_runtime/learning.sqlite3`)은 살아 있으나 2026-09-03 압축 뒤 구조가 바뀌어(decision_contexts → skeleton+blob) 행 동일성으로 중복을 증명할 수 없고, 증명하려면 C10-02 측정 창 중인 `data/auto_trade_runtime`을 읽어야 한다. 유일본으로 취급해 x(SOR_PERMANENT)로 봉인만 하고 원본은 그대로 둔다(0.34GB 미절감).

### 삭제 목록 (217개 · 경로 · 바이트 · sha256, 매니페스트 2026-09-24T05:48:46Z)

| 단계 | 경로 | 바이트 | sha256 |
|---|---|---|---|
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/calibration.sqlite3` | 69632 | `80b3050b8d17f4a3b1027f404d2f2f32a70f4f3b3ab812dbf7606efb6bfb8d85` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/calibration.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/calibration.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/capture_completeness.sqlite3` | 8454721536 | `bded971188a26ed3dd5059d1a49f40d06e99030a3d0f5cb2b64cc4de3c293a1d` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/capture_completeness.sqlite3-shm` | 32768 | `e7913c3ceb56c045cf7e64453e3dca7f1ccd0f2615fbcc291c009bd9f110b4ad` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/capture_completeness.sqlite3-wal` | 4198312 | `a0185f085703d0f73b276b3d3a054414eb52dcffec01ad31b174de075151963e` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/gex_observations.sqlite3` | 4096 | `42f67cde08aaa4db17432058fdd3521a7199a1dfd4afe740ca486d6b49226302` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/gex_observations.sqlite3-shm` | 32768 | `117276c6c16926ab4efb87440bb1005bb657c0c44905bffdc7ce18f659fcc6e0` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/gex_observations.sqlite3-wal` | 24752 | `d939350f2d3eb7672f0217a3391bde210544ba1fa29efd0f238e0bda3bb9b2e4` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/learning.sqlite3` | 10751639552 | `01e7eff0523c5dfcf625bae8ea7d2c9acf02527c3207542d6a714cb2d5f9e068` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/learning.sqlite3-shm` | 32768 | `ccebb14a643c24628e29fefee3dd6280374d29ba1702bdf3b90c9d5eb5337118` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/learning.sqlite3-wal` | 4494952 | `a0b1bfb9590fe0d598626b4eb8f66d480418cf1b38912da4ed162d2db894fbe6` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/macro_observations.sqlite3` | 16384 | `f45600fe0e06657a1ced169eb2e01a2a76ced3252e392f4d9b180b67c0093ef9` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/observation_snapshots.sqlite3` | 88985600 | `5713977e5a4e542e0a4146564433022f2b29983562cb64538ca2c074c5d98858` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/observation_snapshots.sqlite3-shm` | 32768 | `cc7cf832c88dba6a763cac684c69c058fe7fa71e73e44c345f54f18ac6343c84` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/observation_snapshots.sqlite3-wal` | 4177712 | `17f43d847b77a754c6629d133d0e25292504aafef5edb852a3e79fcd3499821b` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/observations.sqlite3` | 2088960 | `9d1c699f1eb09543207700071e07cb5f3f10743cf244946cced003b0a25c7122` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/observations.sqlite3-shm` | 32768 | `33381ca62b2cff3ac6e6603e61434d2c64e647347ec1fc713a91f6211a9fbd00` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/observations.sqlite3-wal` | 4375472 | `5029bbf4e85defdad73106d84665fd7e33d054e1ad6b618f8ba83b46cefa4dc0` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/risk_decisions.sqlite3` | 114688 | `02cf4984958ca0287f84f6e747c72685a8bda194885151ebd43305eba9544c64` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/runtime.lock` | 7 | `ead1667907b294d678fca623f8ed1196385d102636971e12c87c3f3184e96e03` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/runtime.sqlite3` | 3170230272 | `5a3bf869de7346ff0b8784db5463bb342bd18870c2fbcd5cff7956af40a12fd4` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/runtime.sqlite3-shm` | 32768 | `ce4175037669fa000c85593a84dae9295727e4ffe42a36e39ed78f6f978d1ff9` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/runtime.sqlite3-wal` | 5030552 | `023e428eb28b433825e6c6000397ca7d85528ce1c6d57bd953c2ae95f15c17b9` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/scan_dispositions.sqlite3` | 151052288 | `a58f5877f180ec5a412a61be5e445b7b51dbeaf9915f56ed6ea4bad92fa1f0e2` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/scan_dispositions.sqlite3-shm` | 32768 | `fcd065efe45a4de3a9a85868a16ff4a07f61e1126670a0ccf1a7d976ec26e4a6` |
| D2 | `data/replay/runs/replay-cd259c4ab1da71d9/scan_dispositions.sqlite3-wal` | 4231272 | `b9714ae5081cc847ef5198e66684c495212e53123a128b4ac340e2b1920cd537` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/calibration.sqlite3` | 69632 | `80b3050b8d17f4a3b1027f404d2f2f32a70f4f3b3ab812dbf7606efb6bfb8d85` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/capture_completeness.sqlite3` | 1662087168 | `7c8fcf57cfa4884c465004e1833c84241df18b180efb46d3089921113e998fb2` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/capture_completeness.sqlite3-shm` | 32768 | `5fb50768f3fc0186dfd2e9d62413f49390059aea255d0fb5743951cbeb7db828` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/capture_completeness.sqlite3-wal` | 4194192 | `226f1d484c460a0ad7fd4cf33f76f3908f0ae4bc4ee328851fe590d5108c97e3` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/gex_observations.sqlite3` | 4096 | `42f67cde08aaa4db17432058fdd3521a7199a1dfd4afe740ca486d6b49226302` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/gex_observations.sqlite3-shm` | 32768 | `fb2690a3d9b02e161eef2a3044068acad058667fa21beb44af25a8d54e1a99b1` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/gex_observations.sqlite3-wal` | 24752 | `d005aaab7483d6c3d482d08971140dff7c4ee8f3f56c37600cf2db63712aa666` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/learning.sqlite3` | 571076608 | `b275013ff19a2fbf26dfca54828a16eb68e9af25ed59be9bd2fe16a54d291882` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/macro_observations.sqlite3` | 16384 | `4d00e1006fb5da31529b6b2d0adb674c513a8d055d7a6f4f3526ee3490cdbd79` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/observation_snapshots.sqlite3` | 3393785856 | `f116a87ee7ce4480c4f910fe5b89065e7d0cb026b11fd8eaed01f8694bfe6988` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/observation_snapshots.sqlite3-shm` | 32768 | `71f5ad936d4665733e108fa5c7410d08645dda6c736bdbfa2d4386daf1b555ef` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/observation_snapshots.sqlite3-wal` | 4721552 | `40c34e3e611d1e04c29d92f92c336b8d53881dd920bc4632e131d00506868f1b` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/observations.sqlite3` | 3444736 | `13c47b344bcba412e12e80a248c5a67bb7b148840bddf93c4f95cd697f24b0e6` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/observations.sqlite3-shm` | 32768 | `745302b5e46c70175c1f0eeff7dfd7386a69933077bc5e238d54a158153df54c` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/observations.sqlite3-wal` | 4161232 | `ae686f2716fcb61cbf2c653b61396c7bcdcb8550dd8b792889a6b7bf43b11d4a` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/passive_measurements.sqlite3` | 5799936 | `06dc15bda9de16cf4f74645a137a337af9858ce2393f2198bb703080810070c1` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/passive_measurements.sqlite3-shm` | 32768 | `7178576f7356a239fcf25b7d69f32857ce9b35d3b3fbd0166a9f1bdee0a654c4` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/passive_measurements.sqlite3-wal` | 4128272 | `2eaa0545c379c877d91c3d0cc162009737270cd11b5012a2042e0f143497bc10` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/risk_decisions.sqlite3` | 12570624 | `51fd91cc5f963ab832e642d54f8d5d2169cd4cb6a0b106782c1747659dcb2780` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/risk_decisions.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/risk_decisions.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/runtime.lock` | 7 | `34c2e2c3da2ac29bae9dc233434a2796078426f89eab062cc110874735ffe9ff` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/runtime.sqlite3` | 267800576 | `ed677c83991c452f795cc9a079edb7b85564b2cce0f5fb5643c8cf68344c4cdb` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/runtime.sqlite3-shm` | 32768 | `21781a7728de50dd96dfab7f89a340efab6aa3558e573f0564a68c93c3763b1f` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/runtime.sqlite3-wal` | 4231272 | `22e93696929595c8898d7b8dc88577e6c574d207649313502140bcaa1229522c` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/scan_dispositions.sqlite3` | 538783744 | `9dde315c7b71c26cd9e9dee923b0118412208bf113bb7d3d87ff753b1b35d13c` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/scan_dispositions.sqlite3-shm` | 32768 | `977c305b0d241b7bc5b32fab62e21d44698a6eb569d57371ffe6bd11a4e06e9d` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/scan_dispositions.sqlite3-wal` | 4461992 | `606c36d1d6ca54f3fcc9141c7901bfb2dc258beae568bc7584ace6fb14a877d2` |
| D3-bed7a25 | `data/replay_archive/session_20260911_algorithm_continuation_bundle/s12_ab/historical_full_pair_20260911/runs/arm-a/replay-bed7a25c0e862959/watch_dispositions.sqlite3` | 1789952 | `74fc6a3525ff8f6a64245d70c1bf39f597acb3b94b85ba5dda0f7d0d7967e898` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/calibration.sqlite3` | 69632 | `80b3050b8d17f4a3b1027f404d2f2f32a70f4f3b3ab812dbf7606efb6bfb8d85` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/capture_completeness.sqlite3` | 4456448 | `8092ba983077fdb3ef631876c9cd468facb0bf04e14427cbc1591e28dbb752d1` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/gex_observations.sqlite3` | 20480 | `4635cc5f6304a01e042a5cd9dd66e4e6656e5573dcc66eea354123a234dc8be2` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/learning.sqlite3` | 126976 | `cca4bd4bdedcd115a3f61d9cb71a48e87ad529b62dfd737b066a485dbdda2a20` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/learning.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/learning.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/macro_observations.sqlite3` | 16384 | `f45600fe0e06657a1ced169eb2e01a2a76ced3252e392f4d9b180b67c0093ef9` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/observation_snapshots.sqlite3` | 16707584 | `655e9527b691f25f617c13396fa0dd633fa57185acf7e251a3740f16b905d6cc` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/observation_snapshots.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/observation_snapshots.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/observations.sqlite3` | 241664 | `3f30049561f2206084ddbf725dbd053022e66129e809da6d5605c6a9f20ea43e` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/risk_decisions.sqlite3` | 32768 | `e1dbc4d1e4c872c67444d40cd66da1edb7ca62d6053d98d3cdaa5a3c1207d2f7` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/runtime.lock` | 7 | `1fdbd546bbc684334df339a36f9c04e9b3d726ed838dc65bbdd8d0fc2fe0287e` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/runtime.sqlite3` | 331776 | `8646f77f53adc10b2e60626b3899f2d754a459a285250a9b331377e5e22d2b36` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/runtime.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/runtime.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/scan_dispositions.sqlite3` | 5578752 | `08a07d2664faef7896e14542d94e05c8adedce76a0eb17e8f289497e6415007d` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/scan_dispositions.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/scan_dispositions.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-08412e748fd417dc/watch_dispositions.sqlite3` | 16384 | `15bcbf62187a07517ea3af2cd178410bd4555e01e54e589039e55822fbed1e2f` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/calibration.sqlite3` | 69632 | `80b3050b8d17f4a3b1027f404d2f2f32a70f4f3b3ab812dbf7606efb6bfb8d85` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/capture_completeness.sqlite3` | 19845120 | `037d780c959a8e11dc0c49a9c1696debf7156a205d4d13fbc0d199701bbdea49` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/gex_observations.sqlite3` | 20480 | `4635cc5f6304a01e042a5cd9dd66e4e6656e5573dcc66eea354123a234dc8be2` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/learning.sqlite3` | 4603904 | `1b57dc42adf42f4cb67916d922148e066e11f8088a77f0262be18c5c3dfa600c` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/macro_observations.sqlite3` | 16384 | `f45600fe0e06657a1ced169eb2e01a2a76ced3252e392f4d9b180b67c0093ef9` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/observation_snapshots.sqlite3` | 73531392 | `d0470e7647e4cc9d7d55bcad5136e655ace9f70af9572aecaf1ae5461a95a99b` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/observation_snapshots.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/observation_snapshots.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/observations.sqlite3` | 991232 | `f220ee01316e698d845e7f4eb41afc72fbfb9fdb042baff8c744e0a3e037aff0` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/risk_decisions.sqlite3` | 98304 | `79b47ec43f0d9d214277cf699879a3c43fc5656e64300f5d4f98fbfaa0c1e848` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/runtime.lock` | 7 | `a48e9c721890eeb1458ff145a7e9d96fefd9b1399fcc676bc048f6325619cf39` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/runtime.sqlite3` | 585728 | `ffd5789f08669fcd1c3ae87402b3ed96a9adf42168e290fc5a2c73a739f18c84` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/runtime.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/runtime.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/scan_dispositions.sqlite3` | 23691264 | `22166ebf97cbe0ffca9e5a4b59adeb1d4d2e6ab52379f370c4dc5207675e4506` |
| D3-runs9 | `data/replay/runs/replay-1765ac77eb9121fc/watch_dispositions.sqlite3` | 327680 | `0c113cc915a1fe184aeee452110c1d219c716fd96ffaa47752da034e08eecd24` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/calibration.sqlite3` | 69632 | `80b3050b8d17f4a3b1027f404d2f2f32a70f4f3b3ab812dbf7606efb6bfb8d85` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/capture_completeness.sqlite3` | 4464640 | `8798e3f425134a412daa776ff2ad7d1526e4cabd76c80b594e0c2add936e27ab` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/gex_observations.sqlite3` | 20480 | `4635cc5f6304a01e042a5cd9dd66e4e6656e5573dcc66eea354123a234dc8be2` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/learning.sqlite3` | 126976 | `cca4bd4bdedcd115a3f61d9cb71a48e87ad529b62dfd737b066a485dbdda2a20` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/macro_observations.sqlite3` | 16384 | `f45600fe0e06657a1ced169eb2e01a2a76ced3252e392f4d9b180b67c0093ef9` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/observation_snapshots.sqlite3` | 16707584 | `b87219c6dbe1b08049cd308fefe4c8b27d8850c45ff34539ee2d16e5830643bc` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/observation_snapshots.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/observation_snapshots.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/observations.sqlite3` | 241664 | `3f30049561f2206084ddbf725dbd053022e66129e809da6d5605c6a9f20ea43e` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/risk_decisions.sqlite3` | 32768 | `e1dbc4d1e4c872c67444d40cd66da1edb7ca62d6053d98d3cdaa5a3c1207d2f7` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/runtime.lock` | 7 | `5d669d007333e35c3a2c7b1b5414420f6c83b2a7e27d4c1c904d037c1ef078ad` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/runtime.sqlite3` | 331776 | `8646f77f53adc10b2e60626b3899f2d754a459a285250a9b331377e5e22d2b36` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/runtime.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/runtime.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/scan_dispositions.sqlite3` | 5578752 | `eb401aab5d6e952590fe2b53033cb00d4c0ca72e990aed13ebe739b13b9be499` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/scan_dispositions.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/scan_dispositions.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-5340cae0d5b026ff/watch_dispositions.sqlite3` | 16384 | `15bcbf62187a07517ea3af2cd178410bd4555e01e54e589039e55822fbed1e2f` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/calibration.sqlite3` | 69632 | `80b3050b8d17f4a3b1027f404d2f2f32a70f4f3b3ab812dbf7606efb6bfb8d85` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/capture_completeness.sqlite3` | 19009536 | `702debe8dbc261d895b8675577be4e0fa2744ae6b87f36a7358db0c7a2faa5af` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/gex_observations.sqlite3` | 20480 | `4635cc5f6304a01e042a5cd9dd66e4e6656e5573dcc66eea354123a234dc8be2` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/learning.sqlite3` | 126976 | `cca4bd4bdedcd115a3f61d9cb71a48e87ad529b62dfd737b066a485dbdda2a20` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/macro_observations.sqlite3` | 16384 | `f45600fe0e06657a1ced169eb2e01a2a76ced3252e392f4d9b180b67c0093ef9` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/observation_snapshots.sqlite3` | 73531392 | `3e05c4a5d2e51bbc3792604b031bc3c8ebbaee9e7f33ac1a3ec8bd317431ea3e` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/observation_snapshots.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/observation_snapshots.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/observations.sqlite3` | 991232 | `f220ee01316e698d845e7f4eb41afc72fbfb9fdb042baff8c744e0a3e037aff0` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/risk_decisions.sqlite3` | 32768 | `e1dbc4d1e4c872c67444d40cd66da1edb7ca62d6053d98d3cdaa5a3c1207d2f7` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/runtime.lock` | 7 | `dd0b5d896de836205bf1baa1d2564ff8cbc502850107c55b4ced927b43f218fb` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/runtime.sqlite3` | 331776 | `87c5544dd34e91107049ce50eefc39d309ab4bc78d70411a91253af506c32ffb` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/runtime.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/runtime.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/scan_dispositions.sqlite3` | 25124864 | `148053366c42259678bbe6b97958c65adb7b60dc381e040129bc3d99e5175d41` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/scan_dispositions.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/scan_dispositions.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-830489b33598850e/watch_dispositions.sqlite3` | 90112 | `f901187037bf771dde572c45d4908488df7441b3d68e8646b44f985c1efc259e` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/calibration.sqlite3` | 69632 | `80b3050b8d17f4a3b1027f404d2f2f32a70f4f3b3ab812dbf7606efb6bfb8d85` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/capture_completeness.sqlite3` | 19009536 | `447c80db4788d934eaec86bb0cd9dd75aa25657b9cf00b3ce0a90566bfc0a8d9` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/gex_observations.sqlite3` | 20480 | `4635cc5f6304a01e042a5cd9dd66e4e6656e5573dcc66eea354123a234dc8be2` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/learning.sqlite3` | 126976 | `cca4bd4bdedcd115a3f61d9cb71a48e87ad529b62dfd737b066a485dbdda2a20` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/macro_observations.sqlite3` | 16384 | `f45600fe0e06657a1ced169eb2e01a2a76ced3252e392f4d9b180b67c0093ef9` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/observation_snapshots.sqlite3` | 73531392 | `54fd1847d3e4542b76d8094c5669115c1a7feb1f77e60b20f50bd55d41251d50` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/observation_snapshots.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/observation_snapshots.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/observations.sqlite3` | 991232 | `f220ee01316e698d845e7f4eb41afc72fbfb9fdb042baff8c744e0a3e037aff0` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/risk_decisions.sqlite3` | 32768 | `e1dbc4d1e4c872c67444d40cd66da1edb7ca62d6053d98d3cdaa5a3c1207d2f7` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/runtime.lock` | 7 | `e31aa91ebda16c38e1cf4189d388ac3c1afe352c650d8e6f312e339eb9a6931a` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/runtime.sqlite3` | 331776 | `08d52347cda069ef1004186e4cb69ae7dc2e2e650a87a756a772d03a389575b1` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/runtime.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/runtime.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/scan_dispositions.sqlite3` | 25145344 | `fd421f0d477e76252a10ffdbb4fb6c495ea40cb67a01e4bdef14c421e9f69997` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/scan_dispositions.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/scan_dispositions.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-832ab511e83e15f6/watch_dispositions.sqlite3` | 90112 | `1211a69e232513f4e55492eeef0bd143663085b620ed7d0d1100a05a63866b2b` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/calibration.sqlite3` | 69632 | `80b3050b8d17f4a3b1027f404d2f2f32a70f4f3b3ab812dbf7606efb6bfb8d85` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/capture_completeness.sqlite3` | 4464640 | `1b1b09ff6412b808cc0c27e9096776a93002901f2650333dc4612871e2e2064a` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/gex_observations.sqlite3` | 20480 | `4635cc5f6304a01e042a5cd9dd66e4e6656e5573dcc66eea354123a234dc8be2` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/learning.sqlite3` | 126976 | `cca4bd4bdedcd115a3f61d9cb71a48e87ad529b62dfd737b066a485dbdda2a20` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/macro_observations.sqlite3` | 16384 | `f45600fe0e06657a1ced169eb2e01a2a76ced3252e392f4d9b180b67c0093ef9` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/observation_snapshots.sqlite3` | 16707584 | `655e9527b691f25f617c13396fa0dd633fa57185acf7e251a3740f16b905d6cc` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/observation_snapshots.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/observation_snapshots.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/observations.sqlite3` | 241664 | `3f30049561f2206084ddbf725dbd053022e66129e809da6d5605c6a9f20ea43e` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/risk_decisions.sqlite3` | 32768 | `e1dbc4d1e4c872c67444d40cd66da1edb7ca62d6053d98d3cdaa5a3c1207d2f7` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/runtime.lock` | 6 | `53dce09dfc0c7ae58b7390a5b2619438692daef4b0de0233265360dc7c1074d7` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/runtime.sqlite3` | 331776 | `8646f77f53adc10b2e60626b3899f2d754a459a285250a9b331377e5e22d2b36` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/runtime.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/runtime.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/scan_dispositions.sqlite3` | 6033408 | `0826927acd3afa96f10fc06dd6791bf59203d558bd8b2fcfcdce630d18387279` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/scan_dispositions.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/scan_dispositions.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-9ad41bc0fa7cd689/watch_dispositions.sqlite3` | 16384 | `15bcbf62187a07517ea3af2cd178410bd4555e01e54e589039e55822fbed1e2f` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/calibration.sqlite3` | 69632 | `80b3050b8d17f4a3b1027f404d2f2f32a70f4f3b3ab812dbf7606efb6bfb8d85` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/capture_completeness.sqlite3` | 4472832 | `11d7ea595f2b97fc0f8ba21b2ecca59564aced0e5621246b7631a771ce4d4587` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/gex_observations.sqlite3` | 20480 | `4635cc5f6304a01e042a5cd9dd66e4e6656e5573dcc66eea354123a234dc8be2` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/learning.sqlite3` | 126976 | `cca4bd4bdedcd115a3f61d9cb71a48e87ad529b62dfd737b066a485dbdda2a20` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/macro_observations.sqlite3` | 16384 | `f45600fe0e06657a1ced169eb2e01a2a76ced3252e392f4d9b180b67c0093ef9` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/observation_snapshots.sqlite3` | 16707584 | `fc73437041069349ccfd554a5c2db52965b8a17726549975c116b23e82c06aca` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/observation_snapshots.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/observation_snapshots.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/observations.sqlite3` | 241664 | `3f30049561f2206084ddbf725dbd053022e66129e809da6d5605c6a9f20ea43e` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/risk_decisions.sqlite3` | 32768 | `e1dbc4d1e4c872c67444d40cd66da1edb7ca62d6053d98d3cdaa5a3c1207d2f7` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/runtime.lock` | 7 | `495d3b70fbc7a416643512f1f3c720c6b54f77578c3f85eb077a92ecceadd71b` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/runtime.sqlite3` | 331776 | `8646f77f53adc10b2e60626b3899f2d754a459a285250a9b331377e5e22d2b36` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/runtime.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/runtime.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/scan_dispositions.sqlite3` | 5345280 | `a4b4fd66a5097db2384d5d3ac732e9a4e0b6c69e5610223428292ea181e2b82b` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/scan_dispositions.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/scan_dispositions.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-ab20152fd1f9fc3c/watch_dispositions.sqlite3` | 16384 | `15bcbf62187a07517ea3af2cd178410bd4555e01e54e589039e55822fbed1e2f` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/calibration.sqlite3` | 69632 | `80b3050b8d17f4a3b1027f404d2f2f32a70f4f3b3ab812dbf7606efb6bfb8d85` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/capture_completeness.sqlite3` | 3063808 | `42494f2e4faf37bf4be512fa033c945d9126e3e697c5bd4999c724d14dff2a22` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/gex_observations.sqlite3` | 20480 | `4635cc5f6304a01e042a5cd9dd66e4e6656e5573dcc66eea354123a234dc8be2` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/learning.sqlite3` | 28950528 | `6804e1ca8b39827c5ea52007d1c058a157e04ed09d32712fb9a290e7f8abd409` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/macro_observations.sqlite3` | 16384 | `f45600fe0e06657a1ced169eb2e01a2a76ced3252e392f4d9b180b67c0093ef9` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/observation_snapshots.sqlite3` | 7135232 | `1593399f64774444116dad283e0985795e6273ce2edf44568fe7c8c89ac2e49a` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/observation_snapshots.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/observation_snapshots.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/observations.sqlite3` | 106496 | `8fd69182e7c5291d0b4e8fe267d393c0194cc83f43295479e81d7a76b05fa0b7` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/risk_decisions.sqlite3` | 49152 | `e83db069cc66e6d6125fe1dfefc678ff1028fa7437a72f8ee01c5c8f1c0f68cb` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/runtime.lock` | 7 | `019614f16308fce86445077427ee3eef590f60b5afdcd60d03a17097f49b80db` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/runtime.sqlite3` | 1024000 | `5241070934744891c01f91478d6281816f656c2f60fbb8e8b9dc8f2220862a6b` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/runtime.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/runtime.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/scan_dispositions.sqlite3` | 23556096 | `132dedc766eaae0778bc9087a964b5ee20a4656dfd21c95f2fde40947c9f7a53` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/scan_dispositions.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-b6a37b2da282bb70/scan_dispositions.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/calibration.sqlite3` | 69632 | `80b3050b8d17f4a3b1027f404d2f2f32a70f4f3b3ab812dbf7606efb6bfb8d85` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/capture_completeness.sqlite3` | 19054592 | `79610b9dff07e2c05c30e8e8778c5c9cc671096602da7baeb9c0bc1805743c01` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/gex_observations.sqlite3` | 20480 | `4635cc5f6304a01e042a5cd9dd66e4e6656e5573dcc66eea354123a234dc8be2` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/learning.sqlite3` | 458752 | `72083ced90f8ef3db1f4297e97a6a8e9f888c661ec0114ae40a14d756f952a61` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/learning.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/learning.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/macro_observations.sqlite3` | 16384 | `f45600fe0e06657a1ced169eb2e01a2a76ced3252e392f4d9b180b67c0093ef9` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/observation_snapshots.sqlite3` | 73531392 | `25152906784c49ab685b5615d15ef1523d3159d577a619ce09120e4526b7305e` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/observation_snapshots.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/observation_snapshots.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/observations.sqlite3` | 991232 | `f220ee01316e698d845e7f4eb41afc72fbfb9fdb042baff8c744e0a3e037aff0` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/risk_decisions.sqlite3` | 32768 | `0d4032af3749b47e385c7a4558a34c332d2b7e4e402b508ce0606bc2343ab7d3` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/runtime.lock` | 7 | `e00e8f9cb629247461a1aac134047580b792b6f084645744e489553a68e3d042` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/runtime.sqlite3` | 356352 | `a88eecf1b27e37ee96db9250fca1e693122d58f3edaf9641473a5fe6613f5451` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/runtime.sqlite3-shm` | 32768 | `fd4c9fda9cd3f9ae7c962b0ddf37232294d55580e1aa165aa06129b8549389eb` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/runtime.sqlite3-wal` | 0 | `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/scan_dispositions.sqlite3` | 24879104 | `dd02ef4f69756ac0947760096c4e3118d29fd5a39b4ce167fc9663a22e76d16a` |
| D3-runs9 | `data/replay/runs/replay-e7bd0efa7f73db43/watch_dispositions.sqlite3` | 49152 | `3ffaf03136d84a4ff08750699b85a1b94f73c26e00d14a488f08741c73a441be` |

### C10-16 남은 위험
- 보존분 staging `.arrows`(y `_legacy_staging/diagnostic` 1.05MB, x `_legacy_staging/evidence` LG1분)는 24h 유예 뒤 `maintain --once`가 지운다. y 보관 사본은 RAW_ROLLING(365일 `# unverified initial`) 뒤 정책 삭제 대상이다.
- 삭제된 run store(D2 capture_receipts 2,182,419행·learning 10.75GB·capture_completeness 8.45GB 등, bed7a25 전체, run 9개 store)는 복구 불가다. D2는 매매 테이블만, D3는 요약·report.json만 남았다(plan 조치 그대로).
- desk 번들 0.84GB와 LG1 0.34GB는 미절감으로 남았다(위 이유). C10-16의 나머지 단계(D4~D8·D11 저장소 압축 보관)는 `data/auto_trade_runtime` 대상이라 C10-02 측정 창 뒤로 미룬다.
