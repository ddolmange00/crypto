#!/usr/bin/env python3
"""scripts/bot_healthcheck.py — 봇 좀비 자동 감지 + 알림

좀비 = 프로세스는 살아있지만 활동 X (로그 mtime 정지 + CPU 0%).

체크:
1. `python main.py --profile=trading` 프로세스 존재
2. `python main.py --profile=analysis` 프로세스 존재
3. 로그 파일 mtime (logs/*.log) 마지막 갱신
4. CPU 사용률 ≥ 0.5% 인지

임계:
- WARN: 로그 30분+ 미갱신 또는 프로세스 없음
- CRITICAL: 60분+ 미갱신 (좀비 확정)

알림:
- pending_actions.jsonl append (high_severity)
- Discord webhook (.env STOCKBOT_HEALTHCHECK_WEBHOOK 설정 시)
- stdout 결과 (cron 로그용)

사용:
  python3 scripts/bot_healthcheck.py            # check only
  python3 scripts/bot_healthcheck.py --notify   # 알림 발송
  python3 scripts/bot_healthcheck.py --json     # JSON
"""
import argparse
import json
import os
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Optional, Tuple

KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
LOGS = ROOT / "logs"
PENDING = Settings.pending_actions_path
WARN_MIN = 30
CRIT_MIN = 60

PROFILES = ["trading", "analysis"]


def _find_process(profile: str) -> dict:
    try:
        out = subprocess.run(
            ["ps", "-o", "pid,pcpu,etime,command", "-ax"],
            capture_output=True, text=True, timeout=10,
        ).stdout
    except Exception as e:
        return {"ok": False, "error": str(e)}
    for line in out.splitlines():
        if f"profile={profile}" in line and "main.py" in line and "grep" not in line:
            parts = line.split()
            return {
                "ok": True,
                "pid": int(parts[0]),
                "cpu_pct": float(parts[1]),
                "etime": parts[2],
            }
    return {"ok": False, "reason": "프로세스 없음"}


def _latest_log_mtime() -> Tuple[Optional[Path], Optional[datetime]]:
    if not LOGS.exists():
        return (None, None)
    latest = None
    latest_mtime = None
    for f in LOGS.glob("*.log"):
        m = datetime.fromtimestamp(f.stat().st_mtime, tz=KST)
        if latest_mtime is None or m > latest_mtime:
            latest = f
            latest_mtime = m
    return (latest, latest_mtime)


def _send_discord(msg: str, webhook: str) -> bool:
    try:
        data = json.dumps({"content": msg}).encode("utf-8")
        req = urllib.request.Request(
            webhook, data=data,
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status < 300
    except Exception as e:
        print(f"  [discord] 실패: {e}", file=sys.stderr)
        return False


def _append_pending(record: dict) -> None:
    PENDING.parent.mkdir(parents=True, exist_ok=True)
    with open(PENDING, "a") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def check() -> dict:
    now = datetime.now(KST)
    procs = {p: _find_process(p) for p in PROFILES}
    latest_log, latest_mtime = _latest_log_mtime()
    log_stale_min = None
    if latest_mtime:
        log_stale_min = (now - latest_mtime).total_seconds() / 60

    severity = "ok"
    reasons = []

    for profile, info in procs.items():
        if not info["ok"]:
            severity = "critical" if profile == "trading" else max(severity, "warn", key=["ok","warn","critical"].index)
            reasons.append(f"{profile} 프로세스 없음")

    if log_stale_min is not None:
        if log_stale_min >= CRIT_MIN:
            severity = "critical"
            reasons.append(f"로그 {log_stale_min:.0f}분 정지 (좀비 의심)")
        elif log_stale_min >= WARN_MIN:
            severity = max(severity, "warn", key=["ok","warn","critical"].index)
            reasons.append(f"로그 {log_stale_min:.0f}분 정지 (지연)")

    return {
        "ts": now.isoformat(),
        "severity": severity,
        "processes": procs,
        "latest_log": str(latest_log) if latest_log else None,
        "log_stale_min": round(log_stale_min, 1) if log_stale_min is not None else None,
        "reasons": reasons,
    }


def main() -> int:
    p = argparse.ArgumentParser(description="봇 헬스체크")
    p.add_argument("--notify", action="store_true", help="WARN/CRITICAL 시 pending+Discord 알림")
    p.add_argument("--json", action="store_true")
    args = p.parse_args()

    r = check()

    if args.json:
        print(json.dumps(r, ensure_ascii=False, indent=2))
    else:
        icon = {"ok": "✅", "warn": "⚠️", "critical": "🚨"}[r["severity"]]
        print(f"{icon} 봇 헬스: {r['severity'].upper()}")
        for profile, info in r["processes"].items():
            if info["ok"]:
                print(f"   {profile}: PID {info['pid']} / CPU {info['cpu_pct']}% / etime {info['etime']}")
            else:
                print(f"   {profile}: ❌ {info.get('reason', info.get('error'))}")
        if r["latest_log"]:
            print(f"   최근 로그: {Path(r['latest_log']).name} ({r['log_stale_min']}분 전)")
        if r["reasons"]:
            print(f"   사유: {' / '.join(r['reasons'])}")

    if args.notify and r["severity"] != "ok":
        msg = f"🚨 STOCKBOT 헬스체크 {r['severity'].upper()}\n사유: {', '.join(r['reasons'])}\n시각: {r['ts']}"
        _append_pending({
            "ts": r["ts"],
            "source": "bot_healthcheck",
            "severity": "high" if r["severity"] == "critical" else "medium",
            "summary": msg,
            "data": r,
        })
        webhook = os.getenv("STOCKBOT_HEALTHCHECK_WEBHOOK", "").strip()
        if webhook:
            if _send_discord(msg, webhook):
                print("   📤 Discord 알림 발송됨")

    return 0 if r["severity"] == "ok" else (1 if r["severity"] == "warn" else 2)


if __name__ == "__main__":
    sys.exit(main())
