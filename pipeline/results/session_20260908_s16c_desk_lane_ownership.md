---
type: session-result
status: partial
date: 2026-09-08
slice: S16-c
branch: feature/v2-rebuild
tags: [crypto, desk-v2, control, jobs, idempotency]
---

# S16-c — 데스크 상시 레인 소유권 이전

> **최신 판정:** 아래 §10 "검수 반영"이 §1~§9의 잡 단독 소유·4잡·185-test 판정을 대체한다.
> 잡과 데스크 스레드는 공존하며 동일 receipt를 claim한다. 커밋·데스크 재기동은 대표님 지시대로 보류했다.

## 1. 결과

상시 생산 레인 4개의 기존 함수에 one-shot 계약을 추가하고 `desk_jobs.py <lane> --once`가 이를 import해
호출하도록 구현했다. control `jobs[]`에 4개를 등록했고 doctor 및 수동 오케스트레이터 픽업은 통과했다.
`serve()`는 notifier만 시작하며 네 생산 스레드는 더 이상 만들지 않는다.

정기 자동 발화까지는 완료하지 못했다. 현재 오케스트레이터는 07:50 KST에 시작한 `regime-daily` 안에서
다음 틱으로 진행하지 못하고 있으며, 그 실행이 끝나더라도 기존 `crypto-desk-keepalive`와 신규 4잡이 같은
cron 분에 겹친다. 현 오케스트레이터는 한 tick에서 첫 crypto job 종료 후에도 `busy`를 해제하지 않으므로
뒤 crypto job을 전부 `exclusive-per-project`로 skip한다. `control/` 수정 허용 범위가 crypto jobs append로
한정되어 있어 scheduler 구현이나 기존 keepalive schedule은 변경하지 않았다.

## 2. 변경·신설 파일

- 신설: `scripts/ops/desk_jobs.py` — 4레인 CLI, KST 요약, 종료코드, 레인×주기 슬롯 원자 영수증.
- 수정: `scripts/ops/crypto_desk.py` — 기존 4개 스레드 본체의 `once=True` 경로·구조화 결과, `serve()`의
  4생산 스레드 제거, notifier 유지.
- 수정: `scripts/ops/desk_data.py` — direction 원장 생산 주체 설명을 control job으로 교정.
- 수정: `tests/test_crypto_desk.py` — `serve()` 실호출에서 notifier 단독 기동 계약.
- 신설: `tests/test_desk_jobs.py` — 4레인 import 호출, 종료코드·요약, 연속 호출 idempotency, jobs 스키마.
- 수정: `C:/Users/ddolm/orca/control/registry/jobs.json` — crypto job 4개 append. 기존
  `crypto-shadow-keepalive`·`crypto-desk-keepalive` 객체는 변경하지 않음.
- 수정: `01_flow_V3/PLAN.md`, `01_flow_V3/CHECKLIST.md` — 구현 증거와 정기 발화 blocker 반영.
- 신설: 본 세션 결과.

운영 영수증은 gitignored `data/desk_jobs/desk_jobs.sqlite3`의 `desk_job_once(lane, slot_start_utc)` PK에
기록한다. 첫 프로세스가 `BEGIN IMMEDIATE`에서 슬롯을 claim하고, 같은 슬롯의 후속 호출은 이전 상태가
`OK`·`ERROR`·`RUNNING` 중 어느 것이든 생산 함수를 다시 호출하지 않는다.

## 3. 4레인 `--once` 실측·idempotency

| 레인 | 첫 성공 KST | 첫 처리 | 두 번째 호출 | 종료코드 | 원장 대조 |
|---|---|---:|---|---|---|
| `direction-recorder` | 08:17:49~08:17:58 | 5행 | 08:17:58, 0행, `idempotent_skip=true` | `0,0` | CLI 요약 5행. 구 데스크 스레드가 같은 시각 64행을 별도 기록해 전역 count는 `73046→73115`; 두 번째 CLI는 receipt `previous_status=OK`에서 함수 미호출 |
| `briefing-observations` | 08:21:11~08:21:12 | 매크로 11행·공개 인물 0행 | 08:21:12, 0행, `idempotent_skip=true` | `0,0` | `macro_release_snapshots 321→332`, `public_figure_posts 24→24`, 양쪽 `briefing_source_health` 행 수 `4/2` 유지 |
| `llm-scheduler` | 08:22:00~08:23:01 | 생산자 3개 성공 | 08:23:02, 0건, `idempotent_skip=true` | `0,0` | `desk_brief_history 53→54`, attempts `184→185`, manage `78→81`, reviews `38→38`; 두 번째 증가 0 |
| `hyperliquid-cohort` | 08:30:46~08:31:10 | capture 1건, 지갑 80/80 | 08:31:33, 0건, `idempotent_skip=true` | `0,0` | `hl_capture_runs 309→310`, receipts/members/accounts 각 `24720→24800`, positions `152762→153335`, consensus `49578→49750`; 두 번째 증가 0 |

Hyperliquid의 첫 로컬 시도(08:19)는 Codex 샌드박스 외부 소켓 차단으로 종료코드 1이었다.

```text
TransportNetworkError ... <urlopen error [WinError 10013] 액세스 권한에 의해 숨겨진 소켓에 액세스를 시도했습니다>
```

이를 성공으로 간주하지 않았다. 08:30 새 슬롯에서 커맨더센터의 기존 job 실행 경로가 등록된 동일 command를
비샌드박스 subprocess로 실행해 80/80 성공·returncode 0을 남겼고, 같은 경로의 즉시 두 번째 실행이 0건으로
억제되는 것까지 확인했다.

## 4. `jobs.json` append 원문

briefing은 이번 지시의 단일 합성 레인으로 등록했다. 설계상 두 하위 레인 중 더 빠른 공식기관 RSS 5분 주기를
보존해 `*/5 * * * *`를 사용한다.

```json
{
  "id": "crypto-direction-recorder",
  "project": "crypto",
  "label": "방향 14축 상시 기록(5분)",
  "command": [
    ".venv-win/Scripts/python.exe",
    "scripts/ops/desk_jobs.py",
    "direction-recorder",
    "--once"
  ],
  "schedule": "*/5 * * * *",
  "timeout_sec": 240,
  "concurrency": "exclusive-per-project",
  "approval": null,
  "on_failure": "record-and-continue",
  "requires_health": true
}
```

```json
{
  "id": "crypto-llm-scheduler",
  "project": "crypto",
  "label": "LLM 복기 사이클(30분)",
  "command": [
    ".venv-win/Scripts/python.exe",
    "scripts/ops/desk_jobs.py",
    "llm-scheduler",
    "--once"
  ],
  "schedule": "*/30 * * * *",
  "timeout_sec": 900,
  "concurrency": "exclusive-per-project",
  "approval": null,
  "on_failure": "record-and-continue",
  "requires_health": true
}
```

```json
{
  "id": "crypto-hyperliquid-cohort",
  "project": "crypto",
  "label": "Hyperliquid 검증 코호트 갱신(15분)",
  "command": [
    ".venv-win/Scripts/python.exe",
    "scripts/ops/desk_jobs.py",
    "hyperliquid-cohort",
    "--once"
  ],
  "schedule": "*/15 * * * *",
  "timeout_sec": 300,
  "concurrency": "exclusive-per-project",
  "approval": null,
  "on_failure": "record-and-continue",
  "requires_health": true
}
```

```json
{
  "id": "crypto-briefing-observations",
  "project": "crypto",
  "label": "매크로·공개 인물 브리핑 관측(5분)",
  "command": [
    ".venv-win/Scripts/python.exe",
    "scripts/ops/desk_jobs.py",
    "briefing-observations",
    "--once"
  ],
  "schedule": "*/5 * * * *",
  "timeout_sec": 300,
  "concurrency": "exclusive-per-project",
  "approval": null,
  "on_failure": "record-and-continue",
  "requires_health": true
}
```

## 5. doctor 출력

실행: control root에서 `python doctor/doctor.py`.

```text
  ok    projects 10건
  ok    jobs 14건
  ok    surfaces 6건
  ok    TEAM_IDS 정합 11팀 · 정본 1곳 · 사본 0

doctor: PASS (4 ok, 0 warn)
```

## 6. 오케스트레이터 픽업

`C:/Users/ddolm/orca/control/orchestrator/runs.jsonl`에 신규 Hyperliquid job의 실제 command와 성공이 남았다.

```text
2026-09-08T08:30:45+09:00 manual crypto-hyperliquid-cohort — 커맨더센터에서 지금 실행
2026-09-08T08:30:45+09:00 start  crypto-hyperliquid-cohort
command = C:\Users\ddolm\orca\crypto\.venv-win\Scripts\python.exe scripts/ops/desk_jobs.py hyperliquid-cohort --once
2026-09-08T08:31:10+09:00 done   crypto-hyperliquid-cohort returncode=0 seconds=25.0
2026-09-08T08:31:33+09:00 done   crypto-hyperliquid-cohort returncode=0 seconds=0.3 idempotent_skip=true
```

정기 픽업은 미확인이다. 마지막 정기 기록은 07:50:02 `regime-daily start`이고 done/failed가 없으며 heartbeat도
07:50:02에 멈췄다. 또한 현 레지스트리·cron을 정적으로 대조하면 crypto due 순서는 다음과 같다.

```text
00: crypto-desk-keepalive, direction, llm, hyperliquid, briefing
05: crypto-desk-keepalive, direction, briefing
15: crypto-desk-keepalive, direction, hyperliquid, briefing
30: crypto-desk-keepalive, direction, llm, hyperliquid, briefing
```

`orchestrator.py:184-208`은 첫 crypto job 후 `busy.add("crypto")`를 하고 tick 종료 전 해제하지 않는다.
따라서 기존 keepalive가 먼저 실행되면 신규 4잡은 모두 skip된다. 이는 doctor가 잡지 않는 실행 의미 결함이다.

## 7. 데스크 소비·스레드 경계

- `serve()`의 배경 스레드 이름은 `desk-notifier` 하나다. 실제 `serve()`를 fake server로 호출해 잠갔다.
- direction 소비는 `desk_data.direction_feed_stats()`가 SQLite `mode=ro`로 읽는다.
- macro/public/Hyperliquid 및 `ollama_*.sqlite3` 소비는 `dashboard.crypto_reader`의 기존 read projection을
  `crypto_desk` route가 계속 사용한다. 명시적 수동 LLM refresh route는 유지했으며, 상시 생산 루프는
  `serve()`에서 제거하고 예약 생산 호출자를 `desk_jobs.py`로 이전했다.
- 현재 :9103 프로세스는 lead 재기동 전이므로 메모리에 로드된 구 4스레드가 계속 돈다. 소스 변경의 실제
  데스크 프로세스 반영은 lead 재기동 후다.

## 8. 검증

지정 명령:

```powershell
& .\.venv-win\Scripts\python.exe -B -X utf8 -m pytest -o addopts="" -q -p no:cacheprovider tests/test_crypto_desk.py tests/test_desk_jobs.py tests/test_desk_time_axis.py tests/test_desk_active_plans.py tests/test_desk_direction_axes.py
```

요약행:

```text
185 passed in 17.89s
```

추가 검증:

- `py_compile`: 변경 Python 5파일 통과.
- Ruff fatal 선택 `E9,F63,F7,F82`: `All checks passed!`
- `git diff --check`: S16-c tracked 변경에서 오류 0.
- safety invariant: `.env`는 금지 경계·권한 거부라 공식 `--skip-env-keys`로 실행. `0 errors`, 기존
  `desk_data.py`의 Binance public GET 문자열 2건만 warning.

## 9. 미해결

1. 정기 오케스트레이터가 현재 `regime-daily` 장기 실행에서 다음 tick으로 진행하지 못한다.
2. 그 실행이 끝나도 same-minute `exclusive-per-project` busy 때문에 신규 4잡이 자동 skip된다. 해결에는
   `control/orchestrator/orchestrator.py`의 busy 수명 교정 또는 기존/new cron 오프셋 변경이 필요하지만 둘 다
   이번 허용 범위 밖이다.
3. 현재 데스크 프로세스의 구 스레드 제거 발효는 lead 재기동이 필요하다. 이번 세션은 `--ensure`,
   `--teardown`, `./ctl`, 봇을 호출하지 않았다.
4. 첫 Hyperliquid 샌드박스 실패 receipt는 감사 흔적으로 보존했다. 08:30 성공 receipt가 후속 정상 실행을
   증명한다.
5. S03 dirty 범위 `00_auto_trade/**`·`tests/auto_trade/**`와 `.env`·`config/**`는 수정하지 않았다.
6. commit은 수행하지 않았다.

## 10. 검수 반영 (sol 작성 → Claude opus REFUTE, 2026-09-08)

### 10.1 항목 1~6 판정

| # | 판정 | 반영 근거 | 남은 일 |
|---|---|---|---|
| 1 cron 충돌 | **반영** | direction `:02/:07…`, macro `:03/:13…`, public figures `:04/:09…`, Hyperliquid `:06/:21…`, LLM `:11/:41`; range 문법 0; 신규 5잡 모두 `held_by_service: dashboard`; doctor PASS | 없음 |
| 2 스레드 복원+receipt 공유 | **반영** | `serve()`가 notifier 외 생산 스레드 4개를 다시 시작한다. direction/LLM/Hyperliquid/briefing의 각 반복은 `desk_jobs.run_lane(..., producer="thread")`를 거치며 job과 같은 `(lane, slot_start_utc)` PK를 claim한다. job 선행→thread skip 실제 테스트와 4-thread 기동 테스트로 잠금 | 현재 :9103 반영은 재기동 후(이번 작업에서 금지) |
| 3 direction exit code | **반영** | `panel.failures`, `available=false`, 0행을 `errors`로 승격해 rc 1. JSON 요약에 top-level+details `rows`, `failed_axes`; 60행 미만이면 `warning` | 비샌드박스 65행 재확인은 lead 수행 |
| 4 macro cadence | **반영** | 합성 one-shot 제거. `macro-releases`와 `public-figures`를 분리하고 macro 성공/실패 receipt에 `_macro_refresh_seconds`가 산출한 `next_due_at_utc`를 영속한다. due 전 호출은 `NOT_DUE` idempotent skip, 최대 86400초 보호 유지 | 없음 |
| 5 LLM timeout/stale/manual | **반영** | 3×720초=2160초 최악치에 240초 여유를 둬 registry/receipt timeout 2400초. 2460초 뒤 `STALE_RUNNING` 회수 가능. lane 전체 fresh RUNNING은 다음 슬롯도 차단하고 stale worker의 늦은 finish는 `started_at` CAS로 거부. `/api/llm/refresh`의 `_trigger_llm_cycle()`도 shared receipt 경유 | 없음 |
| 6 무음화 | **반영** | Hyperliquid 응답 top-level, direction `feed`, `/api/briefing.producer_status`의 macro/public, `/api/markets`의 macro/public subsection, `/api/llm/reviews` top-level에 `last_produced_kst`, `age_min`, `producer` 추가. 성공 receipt가 없거나 구 summary에 주체가 없으면 0/추정값 대신 `null` | 현재 데스크 프로세스의 HTTP 반영은 재기동 후 |

### 10.2 변경 파일

- `scripts/ops/desk_jobs.py`
- `scripts/ops/crypto_desk.py`
- `scripts/ops/desk_data.py`
- `tests/test_desk_jobs.py`
- `tests/test_crypto_desk.py`
- `C:/Users/ddolm/orca/control/registry/jobs.json` — 아래 crypto 신규 5엔트리만 변경, keepalive·타 프로젝트 무수정
- `pipeline/results/session_20260908_s16c_desk_lane_ownership.md` — 본 절

S03 dirty 범위 `00_auto_trade/**`·`tests/auto_trade/**`, `01_flow_V3/PLAN.md`,
`01_flow_V3/CHECKLIST.md`, 오케스트레이터 본체는 수정하지 않았다.

### 10.3 `jobs.json` 최종 crypto 생산 5엔트리 원문

```json
{
  "id": "crypto-direction-recorder",
  "project": "crypto",
  "label": "방향 14축 상시 기록(5분)",
  "command": [
    ".venv-win/Scripts/python.exe",
    "scripts/ops/desk_jobs.py",
    "direction-recorder",
    "--once"
  ],
  "schedule": "2,7,12,17,22,27,32,37,42,47,52,57 * * * *",
  "timeout_sec": 240,
  "concurrency": "exclusive-per-project",
  "approval": null,
  "on_failure": "record-and-continue",
  "requires_health": true,
  "held_by_service": "dashboard"
}
```

```json
{
  "id": "crypto-macro-releases",
  "project": "crypto",
  "label": "공식 매크로 발표 관측(동적 보호 케이던스)",
  "command": [
    ".venv-win/Scripts/python.exe",
    "scripts/ops/desk_jobs.py",
    "macro-releases",
    "--once"
  ],
  "schedule": "3,13,23,33,43,53 * * * *",
  "timeout_sec": 300,
  "concurrency": "exclusive-per-project",
  "approval": null,
  "on_failure": "record-and-continue",
  "requires_health": true,
  "held_by_service": "dashboard"
}
```

```json
{
  "id": "crypto-public-figures",
  "project": "crypto",
  "label": "공개 인물 브리핑 관측(5분)",
  "command": [
    ".venv-win/Scripts/python.exe",
    "scripts/ops/desk_jobs.py",
    "public-figures",
    "--once"
  ],
  "schedule": "4,9,14,19,24,29,34,39,44,49,54,59 * * * *",
  "timeout_sec": 300,
  "concurrency": "exclusive-per-project",
  "approval": null,
  "on_failure": "record-and-continue",
  "requires_health": true,
  "held_by_service": "dashboard"
}
```

```json
{
  "id": "crypto-hyperliquid-cohort",
  "project": "crypto",
  "label": "Hyperliquid 검증 코호트 갱신(15분)",
  "command": [
    ".venv-win/Scripts/python.exe",
    "scripts/ops/desk_jobs.py",
    "hyperliquid-cohort",
    "--once"
  ],
  "schedule": "6,21,36,51 * * * *",
  "timeout_sec": 300,
  "concurrency": "exclusive-per-project",
  "approval": null,
  "on_failure": "record-and-continue",
  "requires_health": true,
  "held_by_service": "dashboard"
}
```

```json
{
  "id": "crypto-llm-scheduler",
  "project": "crypto",
  "label": "LLM 복기 사이클(30분)",
  "command": [
    ".venv-win/Scripts/python.exe",
    "scripts/ops/desk_jobs.py",
    "llm-scheduler",
    "--once"
  ],
  "schedule": "11,41 * * * *",
  "timeout_sec": 2400,
  "concurrency": "exclusive-per-project",
  "approval": null,
  "on_failure": "record-and-continue",
  "requires_health": true,
  "held_by_service": "dashboard"
}
```

### 10.4 검증

지정 pytest는 샌드박스가 기본 `%TEMP%/pytest-of-ddolm` 접근을 거부해 저장소 내부 격리
`--basetemp C:/Users/ddolm/orca/crypto/.tmp_pytest_s16c_20260908a`만 추가했다. 테스트 대상·옵션은 동일하다.

```text
........................................................................ [ 36%]
........................................................................ [ 73%]
.....................................................                    [100%]
197 passed in 27.59s
```

추가 검증:

```text
py_compile: 변경 Python 5파일 통과
ruff --select E9,F63,F7,F82: All checks passed!
git diff --check (tracked S16-c 파일): 오류 0
safety_invariant_check --skip-env-keys: 0 errors, 기존 desk_data public Binance GET 2 warnings
orchestrator.cron_due actual parser: PASS; keepalive_collisions=[]; new_lane_overlaps=[]
```

control root doctor 재실행:

```text
  ok    projects 10건
  ok    jobs 15건
  ok    surfaces 6건
  ok    TEAM_IDS 정합 11팀 · 정본 1곳 · 사본 0

doctor: PASS (4 ok, 0 warn)
```

### 10.5 각 레인 `--once` 실측 (Codex 샌드박스, 참고용)

| 레인 | 결과 | rc | 판정 |
|---|---|---:|---|
| direction-recorder | `rows=5`, `failed_axes=50`, 60행 미만 warning | 1 | 외부 소켓 차단을 더 이상 5행 성공으로 위장하지 않음. lead 비샌드박스 65행 재확인 대기 |
| macro-releases | `NOT_DUE`, `next_due_at_utc=2026-09-09T00:33:05+00:00` | 0 | `_macro_refresh_seconds` 보호로 idempotent skip |
| public-figures | `processed=0`, `sources=2`, errors 0 | 0 | 정상 실행·신규 중복 행 없음 |
| hyperliquid-cohort | `TransportNetworkError/WinError 10013`, processed 0 | 1 | 샌드박스 소켓 차단을 실패로 보존 |
| llm-scheduler | desk brief·manage shadow·trade review 3/3 성공, 약 83초 | 0 | 2400초 job 예산 안 |

사전/사후 mtime·크기 대조: direction·receipt·LLM 원장은 의도대로 갱신됐고, 실패한 Hyperliquid 원장은
불변이었다. macro는 not-due라 불변이었다. 커밋, `--ensure`, `--teardown`, `./ctl`, 데스크/봇 재기동은
호출하지 않았다. 오케스트레이터 하트비트 문제는 타 프로젝트 공용 범위라 수정하지 않았다.

### 10.6 보류

- **재기동 금지 유지:** 현재 :9103은 기존 메모리 코드를 계속 실행한다. 본 소스의 4스레드+신선도 API 발효는
  lead의 후속 승인 재기동에서만 확인한다.
- **비샌드박스 재실측:** direction 약 60~65행/5심볼과 Hyperliquid 80/80은 lead가 재실행한다.
- pytest 격리용 `.tmp_pytest_s16c_20260908[a-d]`는 환경 정책이 재귀 삭제를 차단해 untracked로 남았다.
  제품·운영 데이터가 아니며 커밋 대상에서 제외한다.

END_OF_S16C_FIX
