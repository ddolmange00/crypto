"""Native resident run watch — what the keepalive reads before it restarts the v3 resident.

Why (2026-10-20 audit): the keepalive restarted the resident on process absence alone. A run that
died with `runtime_error`, a hard kill that left no report, or the same failure three times in a
row (10-12 13:17/13:26/13:36) restarted silently, with nothing on 정민님's phone. A sister bot lost
a whole market session that way.

Contract:
- The last run launched by ctl is recorded in `<lifecycle>/keepalive_watch.json` (owned file).
- Its outcome is read from its own report: OK = `DurationElapsed`/`StopFile` without
  `runtime_error`; FAILED = `runtime_error` set or another stop reason; NO_REPORT = the process is
  gone and the report was never written (hard kill / crash).
- Each failed run is alerted once (Telegram, existing `TELEGRAM_*` credentials via
  `storage/notify.py` `send_telegram_message`). A failed delivery is not marked, so the next
  keepalive retries it.
- After a failure the next start waits a back-off (5, 10, 20, 40, 60 min); after
  `MAX_CONSECUTIVE_FAILURES` failures in a row the keepalive stops restarting and alerts once;
  `ctl bot start --backend native` (an operator start) clears the streak.
- Nothing here places, cancels or amends an order; it only decides whether ctl may spawn the
  resident and tells the operator.
"""
from __future__ import annotations

import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Optional

MAX_CONSECUTIVE_FAILURES = 3  # unverified initial: 10-12 needed 4 tries after a reboot; 3 alerts first
BACKOFF_MINUTES = (5, 10, 20, 40, 60)  # unverified initial: keepalive polls every 5 min
WATCH_FILE = "keepalive_watch.json"
OK_STOPS = frozenset({"DurationElapsed", "StopFile"})


@dataclass(frozen=True)
class RunOutcome:
    report: str
    kind: str  # OK | FAILED | NO_REPORT | RUNNING_OR_UNKNOWN
    detail: str
    ended_at: float  # epoch seconds; report end or file time


def _load(path: Path) -> Dict[str, object]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _store(path: Path, data: Dict[str, object]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)


def read_outcome(report: Path, *, launched_at: float) -> RunOutcome:
    """Outcome of one launched run (call only when no resident process is alive)."""
    if not report.is_file():
        return RunOutcome(str(report), "NO_REPORT", "보고서 없이 종료(강제 종료·크래시 추정)", launched_at)
    body = _load(report)
    if not body:
        return RunOutcome(str(report), "FAILED", "보고서를 읽지 못함", report.stat().st_mtime)
    ended = body.get("ended_at_us")
    ended_at = float(ended) / 1e6 if isinstance(ended, (int, float)) else report.stat().st_mtime
    error = body.get("runtime_error")
    stop = str(body.get("stop_reason"))
    if error:
        return RunOutcome(str(report), "FAILED", f"{stop}: {str(error)[:300]}", ended_at)
    if stop in OK_STOPS:
        return RunOutcome(str(report), "OK", stop, ended_at)
    return RunOutcome(str(report), "FAILED", f"정지 사유 {stop}", ended_at)


def record_launch(lifecycle: Path, report: Path, *, operator_start: bool) -> None:
    path = lifecycle / WATCH_FILE
    data = _load(path)
    data["last_report"] = str(report)
    data["launched_at"] = time.time()
    if operator_start:
        data["consecutive_failures"] = 0
        data["halt_alerted"] = False
    _store(path, data)


def send_operator_alert(text: str, env: Dict[str, str], root: Path) -> bool:
    """Telegram via the existing sender; False when credentials are absent or delivery failed."""
    token, chat = env.get("TELEGRAM_BOT_TOKEN", "").strip(), env.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        return False
    src = str(root / "00_auto_trade" / "src")
    if src not in sys.path:
        sys.path.insert(0, src)
    try:
        from auto_trade.storage.notify import send_telegram_message
        from auto_trade.storage.telegram_ssl import telegram_urlopen
    except Exception:  # noqa: BLE001 - an import failure must not stop the keepalive decision
        return False
    outcome = send_telegram_message(
        base_url="https://api.telegram.org", token=token, chat_id=chat, text=text,
        transport=telegram_urlopen, timeout_seconds=10.0,
        redact=lambda v: str(v).replace(token, "***"),
    )
    return bool(outcome.ok)


def assess_restart(
    lifecycle: Path, *, now: float, alert: Callable[[str], bool], say: Callable[[str], None],
) -> bool:
    """Keepalive gate: True = ctl may spawn now. Updates the watch file and alerts."""
    path = lifecycle / WATCH_FILE
    data = _load(path)
    last = data.get("last_report")
    if not isinstance(last, str):
        return True  # first ctl-recorded launch: nothing to judge
    outcome = read_outcome(Path(last), launched_at=float(data.get("launched_at") or now))
    judged = data.get("judged_report")
    streak = int(data.get("consecutive_failures") or 0)
    if judged != last:
        streak = 0 if outcome.kind == "OK" else streak + 1
        data["consecutive_failures"] = streak
        data["judged_report"] = last
        data["last_outcome"] = {"kind": outcome.kind, "detail": outcome.detail}
        data["alerted_report"] = data.get("alerted_report") if outcome.kind != "OK" else None
    if outcome.kind != "OK" and data.get("alerted_report") != last:
        text = (f"[crypto 섀도우] 상주 엔진 비정상 종료 ({outcome.kind})\n{outcome.detail}\n"
                f"연속 실패 {streak}회 — "
                + ("재시도를 멈췄습니다. 확인 뒤 ctl bot start." if streak >= MAX_CONSECUTIVE_FAILURES
                   else f"{BACKOFF_MINUTES[min(streak, len(BACKOFF_MINUTES)) - 1]}분 뒤 자동 재기동."))
        if alert(text):
            data["alerted_report"] = last
            if streak >= MAX_CONSECUTIVE_FAILURES:
                data["halt_alerted"] = True
        else:
            say("  ⚠️ 운영 알림 발송 실패(자격증명 없음 또는 전송 실패) — 다음 keepalive 에서 재시도")
    _store(path, data)
    if outcome.kind == "OK" or streak == 0:
        return True
    if streak >= MAX_CONSECUTIVE_FAILURES:
        say(f"  ⛔ 연속 실패 {streak}회 — keepalive 재기동 중단 (사람 start 로만 재개). 마지막: {outcome.detail}")
        return False
    wait_s = BACKOFF_MINUTES[min(streak, len(BACKOFF_MINUTES)) - 1] * 60
    if now - outcome.ended_at < wait_s:
        say(f"  ⏳ 직전 실행 실패({outcome.kind}) — 재기동 대기 {int(wait_s - (now - outcome.ended_at))}초 남음")
        return False
    return True
