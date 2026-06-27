#!/usr/bin/env python3
"""scripts/cryptobot_healthcheck.py — CRYPTOBOT 봇 좀비 자동 감지

총괄 directive 816fa623 (2026-05-18) — STOCKBOT 28시간 좀비 사고 학습 적용.
STOCKBOT의 bot_healthcheck.py는 `main.py --profile=trading` 패턴이라
CRYPTOBOT(`bot.py` 단일 entry) 구조에 안 맞음 → 본 wrapper 신설.

좀비 = 프로세스는 살아있지만 활동 정지 (이벤트 루프 deadlock 등).

감지 신호:
1. `python bot.py` 프로세스 존재 여부 (ps)
2. CPU 사용률 (idle 봇도 monitor_loop 30s + scan_loop 300s로 주기 활동 → CPU > 0%)
3. data/state/*.json 갱신 시각 (kill_switch.json, position_state.json 등)
4. reports/binance_virtual_orders.jsonl 또는 trade_journal.jsonl mtime

임계:
- WARN: 프로세스 살아있지만 60분+ 상태 파일 미갱신 (스캔만 돌고 거래/이벤트 없을 수 있음 — 정상 가능)
- CRITICAL: 프로세스 없음 또는 CPU 0% + 상태 파일 120분+ 정지 (좀비 확정)

알림:
- data/pending_actions.jsonl append (high_severity)
- stdout (cron 로그)

사용:
  python3 scripts/cryptobot_healthcheck.py
  python3 scripts/cryptobot_healthcheck.py --json
  python3 scripts/cryptobot_healthcheck.py --notify

cron 등록 (5분 주기):
  */5 * * * * cd /Users/ljm/CRYPTO_PROJECT && python3 scripts/cryptobot_healthcheck.py --notify >> data/healthcheck.log 2>&1
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import List, Optional

KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent.parent.parent
# 경로 SSOT (DATA_LAYER §5-D-2): settings 수렴 → D-2 폴더 mv 자동 추종. standalone 실행 robust.
import sys as _sys  # noqa: E402
if str(ROOT) not in _sys.path:
    _sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402


def _rel(p) -> str:
    return Path(p).resolve().relative_to(ROOT.resolve()).as_posix()


PENDING = Settings.pending_actions_path

# 좀비 감지 임계
WARN_MIN = 60
CRIT_MIN = 120
CPU_IDLE_THRESHOLD = 0.1  # 0.1% 미만이면 idle 의심

# 갱신 추적할 상태 파일 (모니터 루프가 주기 업데이트하는 것)
STATE_FILES = [
    "data/state/position_state.json",   # PositionStateStore — 매 monitor_loop (settings 필드 없음, 제자리)
    _rel(Settings.kill_switch_path),    # kill_switch persist — freq 발동 시
    _rel(Settings.journal_path),        # 매 시그널/체결 이벤트
    _rel(Settings.binance_virtual_order_log),  # 실제 주문
]


# IMP-350: 실제 봇 프로세스만 매칭하는 엄격 패턴 — restart_bot.sh BOT_PATTERN 과 동일 SSOT.
# 첫 토큰이 [Pp]ython 실행파일이고 `-u bot.py` 로 끝나는 command 만. macOS Xcode Python 은
# 대문자 `Python`, screen 래퍼(`SCREEN -dmS ... exec python3 -u bot.py`)·login wrapper·
# 무관 helper(argv 에 bot.py 포함) 는 첫 토큰이 python 이 아니거나 `-u bot.py$` 로 안 끝나
# 제외된다. (구버전: `"bot.py" in line and "python" in line` → 래퍼/무관 프로세스 오인.)
_BOT_CMD_RE = re.compile(r"^\S*[Pp]ython\S* -u bot\.py$")


def _find_bot_process() -> dict:
    """ps command 필드를 restart_bot.sh BOT_PATTERN(엄격)으로 매칭해 실제 봇 프로세스만 검색.

    다중 매칭(Telegram 409 위험)이면 첫 PID 반환 + n_matches 로 노출.
    """
    try:
        out = subprocess.run(
            ["ps", "-o", "pid,pcpu,etime,command", "-ax"],
            capture_output=True, text=True, timeout=10,
        ).stdout
    except Exception as e:
        return {"ok": False, "error": str(e)}
    matches = []
    for line in out.splitlines():
        parts = line.split(maxsplit=3)
        if len(parts) < 4:
            continue
        command = parts[3]
        if not _BOT_CMD_RE.match(command):
            continue
        try:
            matches.append({
                "pid": int(parts[0]),
                "cpu_pct": float(parts[1]),
                "etime": parts[2],
            })
        except (ValueError, IndexError):
            continue
    if not matches:
        return {"ok": False, "reason": "프로세스 없음 (python -u bot.py)"}
    result = {"ok": True, "n_matches": len(matches), **matches[0]}
    if len(matches) > 1:
        result["warning"] = f"다중 가동 {len(matches)}개 — Telegram 409 Conflict 위험"
    return result


def _latest_state_mtime() -> tuple:
    """STATE_FILES 중 가장 최근 mtime + 경로."""
    latest_path = None
    latest_mtime = None
    for rel in STATE_FILES:
        p = ROOT / rel
        if not p.exists():
            continue
        m = datetime.fromtimestamp(p.stat().st_mtime, tz=KST)
        if latest_mtime is None or m > latest_mtime:
            latest_path = p
            latest_mtime = m
    return latest_path, latest_mtime


def _append_pending(record: dict) -> None:
    PENDING.parent.mkdir(parents=True, exist_ok=True)
    with open(PENDING, "a") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def check() -> dict:
    now = datetime.now(KST)
    proc = _find_bot_process()
    latest_path, latest_mtime = _latest_state_mtime()
    state_stale_min = (now - latest_mtime).total_seconds() / 60 if latest_mtime else None

    severity = "ok"
    reasons: List[str] = []

    # 1. 프로세스 존재
    if not proc.get("ok"):
        severity = "critical"
        reasons.append(proc.get("reason", "프로세스 없음"))
    else:
        # CPU idle 의심
        cpu = proc.get("cpu_pct", 0.0)
        if cpu < CPU_IDLE_THRESHOLD:
            # CPU 매우 낮음 — 상태 파일 정지 함께 보면 좀비 의심
            reasons.append(f"CPU={cpu}% (idle 의심)")

    # 2. 상태 파일 정지
    if state_stale_min is not None:
        if state_stale_min >= CRIT_MIN:
            severity = "critical"
            reasons.append(f"상태 파일 {state_stale_min:.0f}분 정지 (좀비 확정)")
        elif state_stale_min >= WARN_MIN:
            if severity != "critical":
                severity = "warn"
            reasons.append(f"상태 파일 {state_stale_min:.0f}분 정지 (지연)")

    return {
        "ts": now.isoformat(),
        "severity": severity,
        "process": proc,
        "latest_state_file": str(latest_path) if latest_path else None,
        "state_stale_min": round(state_stale_min, 1) if state_stale_min is not None else None,
        "reasons": reasons,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="CRYPTOBOT 봇 좀비 자동 감지")
    parser.add_argument("--json", action="store_true", help="JSON 출력")
    parser.add_argument("--notify", action="store_true",
                        help="critical/warn 시 pending_actions.jsonl append")
    args = parser.parse_args()

    result = check()

    if args.json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        icon = {"ok": "✅", "warn": "⚠️", "critical": "🛑"}.get(result["severity"], "?")
        print(f"{icon} [{result['ts']}] CRYPTOBOT healthcheck — {result['severity']}")
        if result["process"].get("ok"):
            p = result["process"]
            print(f"   PID {p['pid']} / CPU {p['cpu_pct']}% / etime {p['etime']}")
        if result.get("state_stale_min") is not None:
            print(f"   상태 파일 갱신: {result['state_stale_min']}분 전 ({result['latest_state_file']})")
        if result["reasons"]:
            for r in result["reasons"]:
                print(f"   - {r}")

    if args.notify and result["severity"] in ("warn", "critical"):
        _append_pending({
            **result,
            "source": "cryptobot_healthcheck",
            "action_required": True,
        })

    if result["severity"] == "critical":
        return 2
    if result["severity"] == "warn":
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
