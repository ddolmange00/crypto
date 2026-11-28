"""Commander-center operator verbs for the native resident — one ctl call, then wait for proof.

The commander's `command` services run a command and probe right after it. A native kill/clear is
only QUEUED by ctl (single-writer operator inbox) and applies at the resident's next completed
cut, so each verb here runs the allowlisted `ctl` call and then waits on the read-only surface
(`/api/v1/control`, crypto-surface :9113) until the authority actually changed.

Verbs (state model, 대표님 2026-10-07):
  bot-on / bot-off             resident lifecycle desire (ctl start/stop); keepalive honours it
  autotrade-on / autotrade-off authority CLEAR / KILL_ENTRIES (new entries only; held positions
                               keep their protection and management)
  kill-on / kill-off           KILL_FLATTEN (block + flatten) / release back to KILL_ENTRIES —
                               the release never re-enables entries by itself
  shadow-on / shadow-off       all shadow engines together — TERDIEN V3 breakout + ZONE3-SP v1 support + BTC 20-day-low short
                               pullback, one mixed account (정민님 2026-10-28 "둘 섞어라"); the desk
                               feed job runs it every 5 min only while on — virtual ledger, no orders

This script never edits the ledger or inbox directly; ctl is the only writer.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PYTHON = ROOT / ".venv-win/Scripts/python.exe"
CTL = ROOT / "scripts/ops/crypto_ctl.py"
ENGINE_PY = ROOT / "python/.venv/Scripts/python.exe"  # 엔진은 numba·polars 가 있는 분석 venv(데스크 피드 job 과 같은 인터프리터)
SHADOW_ENGINES = (ROOT / "scripts/ops/crypto_breakout_v3.py", ROOT / "scripts/ops/crypto_zone3_sp.py",
                  ROOT / "scripts/ops/crypto_turtle_short.py")  # 10-28 둘 섞음 → 10-29 BTC 묶음(+ 20일 신저가 숏) — 켜기·끄기는 세 엔진 같이
CONTROL_URL = "http://127.0.0.1:9113/api/v1/control"
APPLY_WAIT_S = 150.0  # one cut (60 s) + projection publish + margin
POLL_S = 3.0
DRY_RUN = False  # --dry-run: ctl prints the procedure, records nothing; no apply wait


def read_control() -> dict | None:
    try:
        with urllib.request.urlopen(CONTROL_URL, timeout=3) as response:
            return json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, urllib.error.URLError):
        return None


def run_ctl(*args: str) -> int:
    cmd = [str(PYTHON if PYTHON.is_file() else sys.executable), str(CTL), "bot", *args,
           "--backend", "native", *(["--dry-run"] if DRY_RUN else [])]
    completed = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=120)
    for line in (completed.stdout + completed.stderr).splitlines():
        if line.strip():
            print(line)
    return completed.returncode


def wait_for(field: str, expected: bool) -> bool:
    deadline = time.monotonic() + APPLY_WAIT_S
    while time.monotonic() < deadline:
        control = read_control()
        if control is not None and control.get(field) is expected:
            return True
        time.sleep(POLL_S)
    return False


def queue_authority(action: str, reason: str, entries_only: bool = False) -> int:
    args = [action, "--reason", reason]
    if entries_only:
        args.append("--entries-only")
    return run_ctl(*args)


def require_live() -> dict | None:
    control = read_control()
    if control is None:
        print("데스크 서버(:9113) 미응답 — 상태를 확인할 수 없어 명령을 보내지 않습니다.")
        return None
    return control


def bot_on() -> int:
    return run_ctl("start")


def bot_off() -> int:
    return run_ctl("stop")


def authority_change(action: str, reason: str, field: str, expected: bool,
                     entries_only: bool = False) -> int:
    control = require_live()
    if control is None:
        return 2
    rc = queue_authority(action, reason, entries_only)
    if rc != 0 or DRY_RUN:
        return rc
    if not control.get("runtime_live"):
        print("봇이 실시간으로 돌고 있지 않아 명령은 대기열에 남았습니다 — 봇이 켜지면 첫 컷에 적용됩니다.")
        return 0
    if wait_for(field, expected):
        print("적용 확인: " + json.dumps(read_control(), ensure_ascii=False))
        return 0
    print(f"명령은 기록됐지만 {APPLY_WAIT_S:.0f}초 안에 적용이 확인되지 않았습니다 — 데스크에서 확인하십시오.")
    return 1


def autotrade_on() -> int:
    control = require_live()
    if control is None:
        return 2
    if control.get("kill_flatten"):
        print("킬스위치가 켜져 있습니다 — 킬스위치를 먼저 해제하십시오(해제 후 자동매매는 꺼진 상태).")
        return 2
    return authority_change("kill-clear", "커맨더센터 — 자동매매 켜기", "autotrade_on", True)


def autotrade_off() -> int:
    return authority_change("kill-manual", "커맨더센터 — 자동매매 끄기(신규 진입만 차단)",
                            "autotrade_on", False, entries_only=True)


def kill_on() -> int:
    return authority_change("kill-manual", "커맨더센터 — 킬스위치(진입 차단·포지션 청산)",
                            "kill_flatten", True)


def kill_off() -> int:
    control = require_live()
    if control is None:
        return 2
    # CLEAR then ENTRIES are queued back to back and applied in inbox order at the same cut, so
    # releasing the switch lands on "autotrade off" without an entry window.
    rc = queue_authority("kill-clear", "커맨더센터 — 킬스위치 해제")
    if rc != 0:
        return rc
    rc = queue_authority("kill-manual", "커맨더센터 — 킬스위치 해제 후 자동매매 꺼진 상태 유지",
                         entries_only=True)
    if rc != 0 or DRY_RUN:
        return rc
    if not control.get("runtime_live"):
        print("봇이 실시간으로 돌고 있지 않아 명령은 대기열에 남았습니다 — 봇이 켜지면 첫 컷에 적용됩니다.")
        return 0
    return 0 if wait_for("kill_flatten", False) else 1


def shadow_set(on: bool) -> int:
    rc = 0
    for engine in SHADOW_ENGINES:
        if DRY_RUN:
            print(f"[dry-run] {engine.name} {'--enable' if on else '--disable'}"); continue
        completed = subprocess.run([str(ENGINE_PY), str(engine), "--enable" if on else "--disable",
                                    "--reason", f"커맨더센터 — 섀도우 엔진 {'켜기' if on else '끄기'}"],
                                   cwd=ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
        for line in (completed.stdout + completed.stderr).splitlines():
            if line.strip():
                print(line)
        rc = rc or completed.returncode
    return rc


VERBS = {"bot-on": bot_on, "bot-off": bot_off, "autotrade-on": autotrade_on,
         "autotrade-off": autotrade_off, "kill-on": kill_on, "kill-off": kill_off,
         "shadow-on": lambda: shadow_set(True), "shadow-off": lambda: shadow_set(False)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("verb", choices=sorted(VERBS))
    parser.add_argument("--dry-run", action="store_true", help="ctl --dry-run; nothing recorded")
    args = parser.parse_args()
    global DRY_RUN
    DRY_RUN = args.dry_run
    return VERBS[args.verb]()


if __name__ == "__main__":
    raise SystemExit(main())
