# Session 결과 — IMP-350 healthcheck 프로세스 매칭 엄격화 (2026-06-04)

- Date: 2026-06-04 KST
- Mode: read-only 진단 도구 수정 (7-Q observability, codex_optional)
- Goal: 최초 hierarchy eval(session_20260604_0811) "Apply now" 권고 — `cryptobot_healthcheck.py` 약한 프로세스 매칭.

## 근본 원인 (0-A 검증)

- `scripts/cryptobot_healthcheck.py::_find_bot_process` 가 `"bot.py" in line and "python" in line.lower() and "grep" not in line` 로 ps 라인을 매칭 → **봇이 아닌 프로세스 오인**:
  - screen 래퍼 `SCREEN -dmS cryptobot ... exec python3 -u bot.py > ...` (argv 에 bot.py+python 포함)
  - 무관 helper: Codex `SkyComputerUseClient` 가 argv JSON 에 `/Users/ljm/CRYPTO_PROJECT`·`bot.py`·`python` 포함 → 오인
- restart_bot.sh 는 엄격 `BOT_PATTERN='^[^ ]*[Pp]ython[^ ]* -u bot\.py$'` 로 실제 봇만 매칭(정상 1개 카운트).

## 변경 (`scripts/cryptobot_healthcheck.py`)

- `import re` + `_BOT_CMD_RE = re.compile(r"^\S*[Pp]ython\S* -u bot\.py$")` (restart_bot.sh BOT_PATTERN 과 동일 SSOT).
- `_find_bot_process`: `ps -o pid,pcpu,etime,command -ax` 의 **command 필드(parts[3])** 를 `_BOT_CMD_RE` 로 매칭. 첫 토큰이 [Pp]ython 실행파일 + `-u bot.py$` 인 프로세스만. 다중 매칭 시 첫 PID + `n_matches`/`warning`(Telegram 409 위험) 노출.

## 검증

- 라이브: `_find_bot_process()` → `{ok: true, n_matches: 1, pid: 11204}` (실제 봇만). 교차확인 — 구버전이 오인했을 SCREEN 래퍼(11201)·Codex helper(15882) 정확히 제외.
- healthcheck e2e: `✅ ok / PID 11204` 정상.
- 신규 `tests/test_imp350_healthcheck_process_match.py` 6 (실봇 경로/대문자 Python/screen·login·helper·main.py·인자동반 제외/smoke) + 전체 회귀 통과.

## 롤백 / 영향

- 읽기 전용 진단 도구(cron/수동). 롤백 = 실행 안 함(주문/정책/.env/봇 무변경). **봇 재시작 불요**.
- 향후 봇 런처가 무인자 `-u bot.py` 가 아닌 인자 동반으로 바뀌면 패턴 갱신 필요(restart_bot.sh 와 동시) — SSOT 동기 유지.

## Phase 영향

- 7-Q observability 정합. hierarchy eval P1 항목(healthcheck 오판) 해소. session_bootstrap stale(별건 7-Q) 미해결 잔존.
