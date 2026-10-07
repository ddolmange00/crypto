"""Hourly refresh of the lake macro artifacts the desk calendar reads (`crypto_etl macro daily|expectation|actual|surprise`).

Single owner of `data/lake/macro/*.v1.json` refreshes (the removed Arm A `macro-releases` job had become a no-op).
FRED_API_KEY is read from `.env` into this process only and never printed; Kalshi needs no key. Calendar dates are
rebuilt daily (first run after 00:00 UTC). Commander job `crypto-macro-refresh`.
"""
from __future__ import annotations

import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PY = ROOT / "python" / ".venv" / "Scripts" / "python.exe"
LAKE = ROOT / "data" / "lake"


def load_env_key(name: str) -> str | None:
    env = ROOT / ".env"
    if not env.is_file():
        return None
    for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
        key, sep, value = line.partition("=")
        if sep and key.strip() == name:
            return value.strip().strip('"').strip("'") or None
    return None


LOCK = ROOT / "data" / "runtime_v3" / "macro_refresh.lock"


def main() -> int:
    # one writer at a time: a run still going (manual or job) owns the lake macro files
    try:
        fd = os.open(LOCK, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode()); os.close(fd)
    except FileExistsError:
        if time.time() - LOCK.stat().st_mtime < 3600:
            print("다른 갱신이 진행 중 — 건너뜀")
            return 0
        LOCK.unlink(missing_ok=True)
        return main()
    try:
        return run()
    finally:
        LOCK.unlink(missing_ok=True)


def run() -> int:
    env = dict(os.environ)
    key = os.environ.get("FRED_API_KEY") or load_env_key("FRED_API_KEY")
    if key:
        env["FRED_API_KEY"] = key
    env["PYTHONPATH"] = str(ROOT / "python" / "src")
    # expectation re-reads every Kalshi ladder (minutes) → once a day; actual/surprise hourly only while a recent release
    # (last 3 days) still has no actual, otherwise once a day.
    import json
    age = lambda name: time.time() - (LAKE / "macro" / f"{name}.v1.json").stat().st_mtime if (LAKE / "macro" / f"{name}.v1.json").is_file() else 1e9
    steps = ["daily"]
    if age("macro_calendar") > 86400:
        steps.insert(0, "calendar")
    if age("macro_expectation") > 20 * 3600:
        steps.append("expectation")
    pending = False
    try:
        rows = json.loads((LAKE / "macro" / "macro_actual.v1.json").read_text(encoding="utf-8"))["rows"]
        have = {(r["kind"], r["release_at_us"]) for r in rows if r.get("status") == "MEASURED"}
        cal = json.loads((LAKE / "macro" / "macro_calendar.v1.json").read_text(encoding="utf-8"))["events"]
        pending = any(time.time() - 3 * 86400 < e["release_at_us"] / 1e6 < time.time() and (e["kind"], e["release_at_us"]) not in have for e in cal)
    except (OSError, ValueError, KeyError):
        pending = True
    if pending or age("macro_actual") > 20 * 3600:
        steps += ["actual", "surprise"]
    rc = 0
    for step in steps:
        if step in ("daily", "actual") and not key:
            print(f"{step}: FRED_API_KEY 없음 — 건너뜀")
            continue
        done = subprocess.run([str(PY if PY.is_file() else sys.executable), "-m", "crypto_etl", "macro", step, "--lake-root", str(LAKE)],
                              cwd=ROOT / "python", env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1500)
        tail = (done.stdout + done.stderr).strip().splitlines()[-1:] if (done.stdout or done.stderr) else []
        print(f"{step}: rc={done.returncode} {tail[0][:200] if tail else ''}")
        rc = rc or done.returncode
    return rc


def detach() -> int:
    """The commander runs jobs one after another; a 10-minute FRED/Kalshi pass must not hold the bot keepalive.
    The job starts the worker detached (log: logs/crypto_macro_refresh.log) and returns at once."""
    if LOCK.exists() and time.time() - LOCK.stat().st_mtime < 3600:
        print("갱신이 이미 진행 중")
        return 0
    log = open(ROOT / "logs" / "crypto_macro_refresh.log", "ab")
    flags = 0x00000008 | 0x00000200  # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    child = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "--worker"], cwd=ROOT, stdout=log, stderr=log, stdin=subprocess.DEVNULL, creationflags=flags)
    print(f"갱신 시작 pid={child.pid}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main() if "--worker" in sys.argv else detach())
