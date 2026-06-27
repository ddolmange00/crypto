#!/usr/bin/env python3
"""scripts/bot_ctl.py — 봇 프로세스 관리 (status/stop, 시작은 사용자 직접)

CLAUDE.md 0-A 정책: 클로드는 `main.py` 직접 실행 금지. 시작은 사용자가 수동.
종료/상태/로그는 자유 가능.

사용:
  python3 scripts/bot_ctl.py status              # 모든 봇 + healthcheck
  python3 scripts/bot_ctl.py stop trading        # trading 봇만 종료
  python3 scripts/bot_ctl.py stop all            # 양 봇 종료
  python3 scripts/bot_ctl.py log trading         # 최신 로그 30줄
  python3 scripts/bot_ctl.py start-cmd trading   # 시작 명령 출력 (사용자가 직접 실행)
"""
import argparse
import os
import signal
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
LOGS = ROOT / "logs"
PROFILES = ["trading", "analysis"]


def _find(profile: str) -> list:
    """profile=X 매칭 main.py 프로세스 목록."""
    try:
        out = subprocess.run(
            ["ps", "-o", "pid,pcpu,etime,command", "-ax"],
            capture_output=True, text=True, timeout=10,
        ).stdout
    except Exception:
        return []
    found = []
    for line in out.splitlines():
        if f"profile={profile}" in line and "main.py" in line and "grep" not in line:
            parts = line.strip().split(None, 3)
            found.append({"pid": int(parts[0]), "cpu": parts[1], "etime": parts[2]})
    return found


def cmd_status() -> int:
    print("=== 봇 상태 ===\n")
    for p in PROFILES:
        procs = _find(p)
        if not procs:
            print(f"  {p}: ❌ 미가동")
        else:
            for x in procs:
                print(f"  {p}: ✅ PID {x['pid']} / CPU {x['cpu']}% / etime {x['etime']}")
    # 로그 최신 mtime
    if LOGS.exists():
        latest = max(LOGS.glob("*.log"), key=lambda f: f.stat().st_mtime, default=None)
        if latest:
            mtime = datetime.fromtimestamp(latest.stat().st_mtime)
            age_min = (datetime.now() - mtime).total_seconds() / 60
            icon = "✅" if age_min < 5 else ("⚠️" if age_min < 30 else "🚨")
            print(f"\n  최근 로그: {latest.name} ({age_min:.1f}분 전) {icon}")
    return 0


def cmd_stop(target: str) -> int:
    targets = PROFILES if target == "all" else [target]
    total_killed = 0
    for p in targets:
        if p not in PROFILES:
            print(f"❌ 알 수 없는 profile: {p}")
            continue
        procs = _find(p)
        if not procs:
            print(f"  {p}: 미가동 (skip)")
            continue
        for x in procs:
            try:
                os.kill(x["pid"], signal.SIGTERM)
                print(f"  {p}: ✅ PID {x['pid']} SIGTERM")
                total_killed += 1
            except Exception as e:
                print(f"  {p}: ❌ PID {x['pid']} 실패 — {e}")
    print(f"\n총 {total_killed}개 프로세스 종료.")
    return 0 if total_killed > 0 else 1


def cmd_log(profile: str, lines: int = 30) -> int:
    if not LOGS.exists():
        print("❌ logs/ 없음")
        return 1
    # profile 매칭 가장 최근 로그
    pattern = f"bot_{profile}_*.log"
    matches = sorted(LOGS.glob(pattern), key=lambda f: f.stat().st_mtime, reverse=True)
    if not matches:
        # fallback: 가장 최근 *.log
        matches = sorted(LOGS.glob("*.log"), key=lambda f: f.stat().st_mtime, reverse=True)
    if not matches:
        print("❌ 로그 파일 없음")
        return 1
    target = matches[0]
    print(f"=== {target.name} (최근 {lines}줄) ===\n")
    try:
        out = subprocess.run(
            ["tail", f"-{lines}", str(target)],
            capture_output=True, text=True, timeout=10,
        ).stdout
        print(out)
    except Exception as e:
        print(f"❌ {e}")
        return 1
    return 0


def cmd_start_cmd(profile: str) -> int:
    print(f"=== {profile} 봇 시작 명령 (사용자가 직접 실행) ===\n")
    ts = datetime.now().strftime("%Y%m%d_%H%M")
    print(f"cd /Users/ljm/STOCKBOT_V2 && \\")
    print(f"nohup python3 main.py --profile={profile} > logs/bot_{profile}_{ts}.log 2>&1 &")
    print()
    print("ℹ️ CLAUDE.md 0-A 정책: 클로드는 main.py 직접 실행 금지. 위 명령을 복사해서 터미널에 실행하세요.")
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description="봇 프로세스 관리")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status")
    s_stop = sub.add_parser("stop")
    s_stop.add_argument("target", choices=PROFILES + ["all"])
    s_log = sub.add_parser("log")
    s_log.add_argument("profile", choices=PROFILES)
    s_log.add_argument("--lines", type=int, default=30)
    s_start = sub.add_parser("start-cmd")
    s_start.add_argument("profile", choices=PROFILES)
    args = p.parse_args()

    if args.cmd == "status":
        return cmd_status()
    if args.cmd == "stop":
        return cmd_stop(args.target)
    if args.cmd == "log":
        return cmd_log(args.profile, args.lines)
    if args.cmd == "start-cmd":
        return cmd_start_cmd(args.profile)
    return 2


if __name__ == "__main__":
    sys.exit(main())
