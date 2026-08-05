#!/usr/bin/env python3
"""scripts/ops/crypto_ctl.py — CRYPTO_PROJECT V3 운영 제어 CLI (봇 · 대시보드 단일 진입점).

사용:
    python3 scripts/ops/crypto_ctl.py bot   start|stop|restart|status
    python3 scripts/ops/crypto_ctl.py dash  start|stop|restart|status
    python3 scripts/ops/crypto_ctl.py all   start|stop|restart|status

설계 원칙
---------
1. **봇 기동 = 대시보드 동반 기동**(이미 살아 있으면 재사용, 중복 기동 금지).
   `--no-dash` 로 봇만 기동 가능하고, `dash` 계열 명령으로 대시보드 독립 제어.
2. **`.env` 자동 소싱** — 봇 프로세스는 `infra/notify.py` 가 `os.getenv` 만 읽고
   `load_dotenv` 를 하지 않으므로(실코드 확인), `.env` 를 소싱하지 않고 기동하면
   텔레그램 알림 4종이 전부 silent no-op 이 된다. 이 CLI 가 소싱을 대행한다.
   **값은 어떤 경로로도 출력·로깅하지 않는다** — `configured=True/False` 만 표시.
3. **오탐 방지(중요)** — 이 기기에는 STOCKBOT_V3 등 다른 프로젝트가 동일한
   `-m dashboard.app` 모듈명으로 떠 있다(실측: PID 6138, cwd=/Users/ljm/STOCKBOT_V3).
   따라서 모듈명 매칭만으로는 절대 판정하지 않고, **프로세스 cwd 가 이 프로젝트
   루트인지**를 반드시 교차 확인한다. cwd 가 확인됐고 루트가 아니면 hard-exclude.
   상세 = `_iter_processes` / `ProcessMatch.proofs`.
4. **실거래 불변** — 이 CLI 는 어떤 거래 관련 인자·env 도 *새로* 만들지 않는다.
   봇 인자는 실측된 라이브 기동 형태와 byte 동일하고, `.env` 는 이미 존재하는
   파일을 그대로 주입할 뿐이다(교환소 키 없음 — testnet 키는 2026-07-17 삭제됨).

상태 판정(`status`)의 목적
--------------------------
2026-07-20 사고: 프로세스는 살아 있는데 kill 래치(`kill_entries=1`)로 신규 진입이
하루 종일 차단됐고 아무도 몰랐다. 그래서 `status` 는 "프로세스 살아있음"으로
끝내지 않고 **①관측 하트비트 신선도 ②kill 래치 상태 ③열린 포지션 수**를 함께
보여준다. 세 가지가 모두 정상일 때만 "일하고 있다"고 말할 수 있다.
"""

from __future__ import annotations

import argparse
import fcntl
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / ".env"
LOG_DIR = ROOT / "logs"
DATA_DIR = ROOT / "data" / "auto_trade_runtime"

BOT_LOCK = DATA_DIR / "runtime.lock"
BOT_LOG = LOG_DIR / "v3_runtime.log"
DASH_LOG = LOG_DIR / "dashboard.log"

RUNTIME_DB = DATA_DIR / "runtime.sqlite3"
OBSERVATIONS_DB = DATA_DIR / "observations.sqlite3"

DASH_PORT = int(os.environ.get("CRYPTO_DASHBOARD_PORT") or 9102)

# 봇 인자 = 라이브 프로세스(PID 5600, 2026-07-20 05:03:18 기동) 실측 형태와 동일.
BOT_MODULE = "auto_trade.app"
BOT_ARGS = ["run", "--data-dir", "data/auto_trade_runtime"]
BOT_PYTHONPATH = ROOT / "00_auto_trade" / "src"

DASH_MODULE = "dashboard.app"

# 관측 하트비트가 이 초를 넘으면 "봇이 멈춘 것"으로 경고한다.
# 근거: flow_observations 는 scan tick 마다 append 되며 실측 age 는 ~18초였다.
HEARTBEAT_WARN_SEC = 300.0

DEFAULT_GRACE_SEC = 20.0
DEFAULT_LOG_LINES = 8


# ──────────────────────────────────────────────────────────────────────
# 출력 헬퍼
# ──────────────────────────────────────────────────────────────────────

def say(msg: str = "") -> None:
    print(msg, flush=True)


def _fmt_age(seconds: Optional[float]) -> str:
    if seconds is None:
        return "미확인"
    seconds = max(0.0, float(seconds))
    if seconds < 90:
        return f"{seconds:.0f}초 전"
    if seconds < 5400:
        return f"{seconds / 60:.1f}분 전"
    return f"{seconds / 3600:.1f}시간 전"


# ──────────────────────────────────────────────────────────────────────
# .env 소싱 (값 비노출)
# ──────────────────────────────────────────────────────────────────────

_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def load_env_file(path: Path = ENV_FILE) -> Dict[str, str]:
    """`.env` 를 dict 로 파싱한다. 값은 호출측에서도 절대 출력하지 않는다.

    python-dotenv 에 의존하지 않는다(운영 CLI 가 서드파티 부재로 죽으면 안 됨).
    """
    result: Dict[str, str] = {}
    if not path.exists():
        return result
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return result
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not _KEY_RE.match(key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        result[key] = value
    return result


def env_report(env: Dict[str, str]) -> str:
    """소싱 결과 요약 — **키 개수와 configured 여부만**. 값은 절대 포함하지 않는다."""
    token = bool(env.get("TELEGRAM_BOT_TOKEN", "").strip())
    chat = bool(env.get("TELEGRAM_CHAT_ID", "").strip())
    return (
        f".env 소싱: {len(env)}개 키 주입 (값 비노출) | "
        f"TELEGRAM_BOT_TOKEN configured={token} | "
        f"TELEGRAM_CHAT_ID configured={chat} | "
        f"텔레그램 알림={'활성' if (token and chat) else '비활성(silent no-op)'}"
    )


def child_env(*, with_dotenv: bool, extra_pythonpath: Sequence[Path] = ()) -> Dict[str, str]:
    env = dict(os.environ)
    if with_dotenv:
        env.update(load_env_file())
    paths = [str(p) for p in extra_pythonpath]
    existing = env.get("PYTHONPATH", "")
    if existing:
        paths.append(existing)
    if paths:
        env["PYTHONPATH"] = os.pathsep.join(paths)
    return env


# ──────────────────────────────────────────────────────────────────────
# 프로세스 탐지 — 이 프로젝트 소유만 (오탐 방지의 핵심)
# ──────────────────────────────────────────────────────────────────────

class ProcessMatch:
    def __init__(self, pid: int, etime: str, command: str, cwd: Optional[str],
                 proofs: List[str]) -> None:
        self.pid = pid
        self.etime = etime
        self.command = command
        self.cwd = cwd
        self.proofs = proofs

    def __repr__(self) -> str:  # pragma: no cover - 진단용
        return f"<ProcessMatch pid={self.pid} proofs={self.proofs}>"


def _run(cmd: Sequence[str], timeout: float = 10.0) -> str:
    try:
        proc = subprocess.run(list(cmd), capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout or ""


def proc_cwd(pid: int) -> Optional[str]:
    """`lsof` 로 프로세스 cwd 를 읽는다. 확인 불가면 None(=미확인)."""
    out = _run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"])
    for line in out.splitlines():
        if line.startswith("n"):
            return line[1:].strip()
    return None


def port_listener_pids(port: int = DASH_PORT) -> List[int]:
    out = _run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fp"])
    pids: List[int] = []
    for line in out.splitlines():
        if line.startswith("p"):
            try:
                pids.append(int(line[1:].strip()))
            except ValueError:
                continue
    return pids


def lock_pid() -> Optional[int]:
    """`runtime.lock` 이 담고 있는 PID(= flock 을 잡은 봇 프로세스)."""
    try:
        raw = BOT_LOCK.read_text(encoding="ascii", errors="ignore").strip()
    except OSError:
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def lock_is_held(path: Path = BOT_LOCK) -> bool:
    """Return the actual flock state without trusting the persistent PID text.

    ``ProcessLease`` deliberately keeps one stable inode; a clean stop releases flock but leaves
    the last PID as forensic text. Treating that text as a stale-lock fault produced a permanent
    false alarm while the bot was correctly off.
    """
    try:
        fd = os.open(str(path), os.O_RDWR)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def _ps_lines() -> List[tuple]:
    out = _run(["ps", "-axww", "-o", "pid=,etime=,command="])
    rows = []
    for line in out.splitlines():
        parts = line.strip().split(None, 2)
        if len(parts) < 3:
            continue
        try:
            pid = int(parts[0])
        except ValueError:
            continue
        rows.append((pid, parts[1], parts[2]))
    return rows


def find_processes(target: str) -> List[ProcessMatch]:
    """`target` in {"bot","dash"} 의 **이 프로젝트 소유** 프로세스만 반환.

    판정 규칙(오탐 방지):
      1. argv 에 `-m <module>` 토큰이 있어야 한다.  (필요조건, 불충분)
      2. cwd 가 확인됐는데 이 프로젝트 루트가 아니면 **hard-exclude**.
         → STOCKBOT_V3 의 `-m dashboard.app`(cwd=/Users/ljm/STOCKBOT_V3) 배제.
      3. 소유 증명(proof) 이 최소 1개 있어야 한다:
         - "cwd"  : cwd == 프로젝트 루트
         - "lock" : PID == data/auto_trade_runtime/runtime.lock 의 PID (봇 전용)
         - "port" : PID 가 우리 대시보드 포트를 LISTEN (대시보드 전용;
                    STOCKBOT 대시보드는 9101 이라 충돌하지 않음)
      4. 자기 자신(이 CLI)과 `ps`/`grep` 라인은 제외.
    """
    if target == "bot":
        module = BOT_MODULE
    elif target == "dash":
        module = DASH_MODULE
    else:
        raise ValueError(f"unknown target: {target}")

    token = f"-m {module}"
    self_pid = os.getpid()
    lock = lock_pid() if target == "bot" else None
    listeners = set(port_listener_pids()) if target == "dash" else set()

    matches: List[ProcessMatch] = []
    for pid, etime, command in _ps_lines():
        if pid == self_pid:
            continue
        if token not in command:
            continue
        if "crypto_ctl.py" in command:  # 이 CLI 자신 / 자식 헬퍼 제외
            continue

        cwd = proc_cwd(pid)
        # 규칙 2 — cwd 를 알고 있는데 우리 루트가 아니면 남의 프로세스다.
        if cwd is not None and Path(cwd).resolve() != ROOT:
            continue

        proofs: List[str] = []
        if cwd is not None:
            proofs.append("cwd")
        if lock is not None and pid == lock:
            proofs.append("lock")
        if pid in listeners:
            proofs.append("port")

        if not proofs:
            # cwd 미확인 + 다른 증명 없음 → 소유 불명. 죽이지 않는다(fail-closed).
            continue
        matches.append(ProcessMatch(pid, etime, command, cwd, proofs))
    return matches


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


# ──────────────────────────────────────────────────────────────────────
# 런타임 상태 조회 (전부 read-only — 라이브 store 오염 금지)
# ──────────────────────────────────────────────────────────────────────

def _ro_connect(path: Path) -> Optional[sqlite3.Connection]:
    if not path.exists():
        return None
    try:
        return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=3.0)
    except sqlite3.Error:
        return None


def kill_state() -> Optional[dict]:
    conn = _ro_connect(RUNTIME_DB)
    if conn is None:
        return None
    try:
        # #1 축 분리: 자동(metric) 축과 운영자 manual 축은 독립이고 kill_entries 는 둘의 OR 다.
        # manual_reason 은 마이그레이션 이후 컬럼이라 없는 DB 도 있으므로 존재 확인 후 읽는다.
        columns = {
            row[1] for row in conn.execute("PRAGMA table_info(authority_versions)")
        }
        manual_column = "manual_reason" if "manual_reason" in columns else "''"
        row = conn.execute(
            "SELECT kill_entries, kill_epoch, kill_reason, "
            f"{manual_column} FROM authority_versions WHERE singleton_id = 1"
        ).fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if row is None:
        return None
    return {
        "kill_entries": row[0],
        "kill_epoch": row[1],
        "kill_reason": row[2],
        "manual_reason": row[3] or "",
    }


def kill_flattens(state: Optional[dict]) -> Optional[bool]:
    """이 kill 이 전 포지션을 청산하는가 — 봇의 처분 정책 SSOT 에 물어서 판정.

    ``None`` = 판정 불가(봇 모듈을 못 읽음). 모르면 모른다고 말한다 — 문자열을 여기에 복제해서
    "아마 진입만 막힐 것"이라고 단정하는 순간, 정책이 바뀌면 이 CLI 가 조용히 거짓말을 시작한다
    (2026-07-27: ``daily_loss:`` 가 청산 권한을 얻었는데 모든 운영 표면이 "진입 차단"만 말하고
    있었다). ``infra/kill.py`` 의 ``reason_demands_flatten`` 이 유일한 판정자다.
    """
    if not state or not state["kill_entries"]:
        return False
    try:
        if str(BOT_PYTHONPATH) not in sys.path:
            sys.path.insert(0, str(BOT_PYTHONPATH))
        from auto_trade.infra.kill import reason_demands_flatten
    except Exception:  # noqa: BLE001 — 봇 모듈 미가용: 추정하지 않고 미확인으로 보고한다
        return None
    return bool(
        reason_demands_flatten(str(state.get("manual_reason") or ""))
        or reason_demands_flatten(str(state.get("kill_reason") or ""))
    )


def open_positions() -> Optional[int]:
    conn = _ro_connect(RUNTIME_DB)
    if conn is None:
        return None
    try:
        row = conn.execute("SELECT COUNT(*) FROM shadow_account_positions").fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    return int(row[0]) if row else None


def heartbeat_age_sec() -> Optional[float]:
    """마지막 관측(flow_observations) 이후 경과 초 — 봇이 *실제로 일하는지*의 증거."""
    conn = _ro_connect(OBSERVATIONS_DB)
    if conn is None:
        return None
    try:
        row = conn.execute("SELECT MAX(observed_at) FROM flow_observations").fetchone()
    except sqlite3.Error:
        return None
    finally:
        conn.close()
    if not row or row[0] is None:
        return None
    return time.time() - float(row[0])


def log_tail(path: Path, lines: int) -> List[str]:
    if not path.exists():
        return []
    try:
        content = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    return content.splitlines()[-lines:]


# ──────────────────────────────────────────────────────────────────────
# status
# ──────────────────────────────────────────────────────────────────────

def _print_procs(label: str, procs: List[ProcessMatch]) -> None:
    if not procs:
        say(f"  {label}: ❌ 미가동")
        return
    for proc in procs:
        say(f"  {label}: ✅ 실행중 PID {proc.pid} | uptime {proc.etime} "
            f"| 소유증명 {'+'.join(proc.proofs)}")
        say(f"      cwd={proc.cwd or '미확인'}")
    if len(procs) > 1:
        say(f"  ⚠️  경고: {label} 프로세스가 {len(procs)}개 중복 기동됨 "
            f"(PID {', '.join(str(p.pid) for p in procs)}) — `restart` 로 정리하십시오.")


def status_bot(log_lines: int) -> int:
    say("── 자동매매 봇 (V3 paper-shadow) ──")
    procs = find_processes("bot")
    _print_procs("bot", procs)

    lock = lock_pid()
    if lock is not None:
        alive = pid_alive(lock)
        held = lock_is_held()
        if held:
            note = "flock 점유 중" + (" · PID 생존" if alive else " · PID 표시 불일치")
        else:
            note = "flock 해제됨 · 마지막 PID 기록만 보존"
        say(f"  runtime.lock PID 기록: {lock} ({note})")
    else:
        say("  runtime.lock PID: 미확인")

    hb = heartbeat_age_sec()
    if hb is None:
        say("  관측 하트비트: 미확인 (observations.sqlite3 조회 불가)")
    elif hb > HEARTBEAT_WARN_SEC:
        say(f"  관측 하트비트: 🚨 {_fmt_age(hb)} — 임계 {HEARTBEAT_WARN_SEC:.0f}초 초과. "
            f"프로세스가 살아 있어도 관측이 멈췄습니다.")
    else:
        say(f"  관측 하트비트: ✅ {_fmt_age(hb)} (정상 — 봇이 시장을 읽고 있음)")

    ks = kill_state()
    if ks is None:
        say("  kill 상태: 미확인 (runtime.sqlite3 조회 불가)")
    elif ks["kill_entries"]:
        reason = ks["manual_reason"] or ks["kill_reason"]
        say(f"  kill 상태: 🚨 **진입 차단 래치 ON** "
            f"(kill_entries=1, epoch={ks['kill_epoch']}, reason={reason!r})")
        flattens = kill_flattens(ks)
        if flattens is None:
            say("      → 프로세스는 살아 있으나 **신규 진입이 전부 차단**된 상태입니다. "
                "(청산 여부는 미확인 — 봇 kill 정책 모듈을 읽지 못했습니다)")
        elif flattens:
            say("      → **신규 진입 차단 + 다음 manage tick 에 전 포지션 청산**되는 사유입니다.")
        else:
            say("      → 프로세스는 살아 있으나 **신규 진입이 전부 차단**된 상태입니다 "
                "(열린 포지션의 청산·손절 보호는 계속 동작).")
        say("      → 해제: python3 -m auto_trade.app kill-clear   (사유 확인 후)")
    else:
        say(f"  kill 상태: ✅ 정상 (kill_entries=0, epoch={ks['kill_epoch']})")

    pos = open_positions()
    say(f"  열린 포지션: {pos if pos is not None else '미확인'}")

    tail = log_tail(BOT_LOG, log_lines)
    say(f"  로그: {BOT_LOG}")
    for line in tail:
        say(f"      | {line}")
    if not tail:
        say("      | (비어 있음)")

    # 한 줄 종합 판정 — 대표님이 이 줄만 봐도 되게.
    working = bool(procs) and hb is not None and hb <= HEARTBEAT_WARN_SEC
    if not working:
        say("  ▶ 종합: 🚨 봇이 일하고 있지 않습니다.")
    elif ks and ks["kill_entries"]:
        if kill_flattens(ks):
            say("  ▶ 종합: 🚨 봇은 살아 있으나 **kill 이 신규 진입 정지 + 전 포지션 청산**을 "
                "요구하는 상태입니다.")
        else:
            say("  ▶ 종합: ⚠️ 봇은 살아서 관측 중이나 **kill 래치로 신규 진입 정지** 상태입니다.")
    elif ks is None:
        # codex T2 S1(2026-08-04): kill 미확인은 "정상"이 아니다 — 미확인은 미확인으로 종합한다.
        say("  ▶ 종합: ⚠️ 봇은 살아서 관측 중이나 **kill 상태를 확인하지 못했습니다** "
            "(runtime.sqlite3 조회 불가 — 진입 차단 여부 미상).")
    else:
        say("  ▶ 종합: ✅ 봇이 살아서 정상 가동 중입니다.")
    return 0


def status_dash(log_lines: int) -> int:
    say("── 대시보드 ──")
    procs = find_processes("dash")
    _print_procs("dash", procs)

    listeners = port_listener_pids()
    ours = {p.pid for p in procs}
    if listeners:
        for pid in listeners:
            mark = "✅ 우리 프로세스" if pid in ours else "⚠️ 우리 소유로 확인되지 않음"
            say(f"  :{DASH_PORT} LISTEN PID {pid} ({mark})")
    else:
        say(f"  :{DASH_PORT} LISTEN 없음 — 대시보드 접속 불가")
    say(f"  URL: http://127.0.0.1:{DASH_PORT}")

    tail = log_tail(DASH_LOG, log_lines)
    say(f"  로그: {DASH_LOG}")
    for line in tail:
        say(f"      | {line}")
    if not tail:
        say("      | (비어 있음)")
    return 0


# ──────────────────────────────────────────────────────────────────────
# start / stop
# ──────────────────────────────────────────────────────────────────────

def _spawn(cmd: List[str], log_path: Path, env: Dict[str, str], dry_run: bool) -> Optional[int]:
    printable = " ".join(cmd)
    if dry_run:
        say(f"  [dry-run] 기동하지 않음. 실행할 명령:")
        say(f"      cwd={ROOT}")
        say(f"      {printable}")
        say(f"      stdout/stderr → {log_path} (append)")
        return None
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    with log_path.open("a", encoding="utf-8") as handle:
        handle.write(f"\n===== crypto_ctl start {stamp} :: {printable} =====\n")
        handle.flush()
        proc = subprocess.Popen(
            cmd,
            cwd=str(ROOT),
            env=env,
            stdout=handle,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            start_new_session=True,
        )
    return proc.pid


def python_bin() -> str:
    """봇·대시보드를 띄울 인터프리터.

    실측: 라이브 봇(PID 5600)·대시보드(PID 42598) 모두 /usr/bin/python3 (3.9.6) 이며
    fastapi/uvicorn 이 설치돼 있다. 기본값은 이 CLI 를 실행한 인터프리터이고,
    `CRYPTO_OPS_PYTHON` 으로 덮어쓸 수 있다.
    """
    return os.environ.get("CRYPTO_OPS_PYTHON") or sys.executable or "python3"


def start_dash(dry_run: bool) -> int:
    say("── 대시보드 기동 ──")
    procs = find_processes("dash")
    if procs:
        say(f"  이미 실행중 (PID {', '.join(str(p.pid) for p in procs)}) — 중복 기동하지 않고 재사용합니다.")
        return 0
    if port_listener_pids():
        say(f"  ⚠️  :{DASH_PORT} 를 우리 소유로 확인되지 않은 프로세스가 점유 중입니다. "
            f"기동을 중단합니다 (`dash status` 로 확인하십시오).")
        return 1
    cmd = [python_bin(), "-m", DASH_MODULE]
    # 대시보드는 .env 를 필요로 하지 않는다(비밀값 노출면 최소화 — app.py 도 load_dotenv 안 함).
    # 다만 봇 패키지(auto_trade)는 import 가능해야 한다: 대시보드가 봇의 SSOT 를 "직독" 하는
    # 패널들(예: observe/macro_calendar 의 FOMC/CPI/NFP 일정)이 있고, 경로가 없으면 그 import 가
    # 조용히 실패해 패널이 빈 채로 뜬다(2026-07-22 실측: 일정 패널이 계속 비어 보이던 원인).
    # 스케줄을 대시보드에 복제하는 것은 SSOT 이원화라 금지 — 경로를 열어 봇 모듈을 그대로 읽는다.
    env = child_env(with_dotenv=False, extra_pythonpath=[ROOT, BOT_PYTHONPATH])
    pid = _spawn(cmd, DASH_LOG, env, dry_run)
    if pid is not None:
        say(f"  ✅ 기동 PID {pid} → http://127.0.0.1:{DASH_PORT} (로그 {DASH_LOG})")
    return 0


def start_bot(dry_run: bool, with_dash: bool) -> int:
    say("── 자동매매 봇 기동 ──")
    procs = find_processes("bot")
    if procs:
        say(f"  이미 실행중 (PID {', '.join(str(p.pid) for p in procs)}) — 중복 기동하지 않습니다.")
    else:
        lock = lock_pid()
        if lock is not None and pid_alive(lock):
            say(f"  ⚠️  runtime.lock 을 PID {lock} 이 잡고 있습니다. 기동을 중단합니다.")
            return 1
        env_map = load_env_file()
        say(f"  {env_report(env_map)}")
        cmd = [python_bin(), "-m", BOT_MODULE] + BOT_ARGS
        env = child_env(with_dotenv=True, extra_pythonpath=[BOT_PYTHONPATH])
        pid = _spawn(cmd, BOT_LOG, env, dry_run)
        if pid is not None:
            say(f"  ✅ 기동 PID {pid} (로그 {BOT_LOG})")
    if with_dash:
        say("")
        start_dash(dry_run)
    return 0


def _stop_procs(label: str, procs: List[ProcessMatch], grace: float, dry_run: bool) -> int:
    if not procs:
        say(f"  {label}: 미가동 — 종료할 프로세스 없음")
        return 0
    pids = [p.pid for p in procs]
    if dry_run:
        say(f"  [dry-run] 종료하지 않음. 수행할 절차:")
        for proc in procs:
            say(f"      1) SIGTERM → PID {proc.pid} (소유증명 {'+'.join(proc.proofs)}, cwd={proc.cwd})")
        say(f"      2) 최대 {grace:.0f}초 대기하며 종료 확인 (0.5초 간격 폴링)")
        say(f"      3) 유예 후에도 생존 시 SIGKILL → PID {', '.join(str(p) for p in pids)}")
        return 0

    for pid in pids:
        try:
            os.kill(pid, signal.SIGTERM)
            say(f"  SIGTERM → PID {pid}")
        except ProcessLookupError:
            say(f"  PID {pid} 이미 종료됨")
        except PermissionError:
            say(f"  ⚠️ PID {pid} 권한 없음 — 건너뜀")

    deadline = time.time() + grace
    while time.time() < deadline:
        if not any(pid_alive(pid) for pid in pids):
            say(f"  ✅ {label} graceful 종료 완료")
            return 0
        time.sleep(0.5)

    survivors = [pid for pid in pids if pid_alive(pid)]
    for pid in survivors:
        try:
            os.kill(pid, signal.SIGKILL)
            say(f"  ⚠️ 유예 {grace:.0f}초 초과 → SIGKILL → PID {pid}")
        except (ProcessLookupError, PermissionError):
            pass
    return 0


def stop_bot(grace: float, dry_run: bool) -> int:
    say("── 자동매매 봇 종료 ──")
    # 종료 전 상태 공시 — 대표님이 판단할 수 있게.
    pos = open_positions()
    ks = kill_state()
    say(f"  종료 전 상태: 열린 포지션={pos if pos is not None else '미확인'} | "
        f"kill_entries={ks['kill_entries'] if ks else '미확인'}")
    if pos:
        say(f"  ⚠️  열린 포지션 {pos}건이 있습니다. 종료해도 포지션은 durable store 에 "
            f"남고 재기동 시 boot reconcile 로 복귀합니다.")
    return _stop_procs("bot", find_processes("bot"), grace, dry_run)


def stop_dash(grace: float, dry_run: bool) -> int:
    say("── 대시보드 종료 ──")
    return _stop_procs("dash", find_processes("dash"), grace, dry_run)


# ──────────────────────────────────────────────────────────────────────
# 디스패치
# ──────────────────────────────────────────────────────────────────────

def dispatch(target: str, action: str, args: argparse.Namespace) -> int:
    """target × action 을 실제 절차로 푼다.

    순서 규칙: **전부 정지시킨 뒤 전부 기동**한다. (기동→정지→기동 처럼
    같은 대상을 한 명령 안에서 두 번 건드리지 않는다.)
      - bot  start/restart : 봇 + (기본) 대시보드 동반 기동. `--no-dash` 로 봇만.
      - bot  stop          : 봇만. 대시보드는 그대로 둔다(독립 제어 원칙).
      - all  restart       : 봇·대시보드 모두 정지 → 봇 기동(대시보드 동반).
    """
    grace, dry, lines = args.grace, args.dry_run, args.log_lines
    bot_starts_dash = (target == "all") or not args.no_dash
    rc = 0

    # ── status: 조회만, 순서 무관 ──
    if action == "status":
        if target in ("bot", "all"):
            rc |= status_bot(lines)
        if target in ("dash", "all"):
            if target == "all":
                say("")
            rc |= status_dash(lines)
        return rc

    # ── 1단계: 정지 ──
    if action in ("stop", "restart"):
        if target in ("bot", "all"):
            rc |= stop_bot(grace, dry)
        if target in ("dash", "all"):
            if target == "all":
                say("")
            rc |= stop_dash(grace, dry)

    if action == "stop":
        return rc

    # ── 2단계: 기동 ──
    if action == "restart":
        say("")
    if target in ("bot", "all"):
        # start_bot 이 대시보드 동반 기동까지 책임진다(중복 기동 방지 포함).
        rc |= start_bot(dry, with_dash=bot_starts_dash)
    elif target == "dash":
        rc |= start_dash(dry)
    return rc


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="crypto_ctl",
        description="CRYPTO_PROJECT V3 운영 제어 — 봇/대시보드 기동·종료·상태",
    )
    parser.add_argument("target", choices=["bot", "dash", "all"])
    parser.add_argument("action", choices=["start", "stop", "restart", "status"])
    parser.add_argument("--dry-run", action="store_true",
                        help="실제로 기동·종료하지 않고 수행할 절차만 출력")
    parser.add_argument("--grace", type=float, default=DEFAULT_GRACE_SEC,
                        help=f"SIGTERM 후 SIGKILL 까지 유예 초 (기본 {DEFAULT_GRACE_SEC:.0f})")
    parser.add_argument("--log-lines", type=int, default=DEFAULT_LOG_LINES,
                        help=f"status 에서 보여줄 로그 tail 줄수 (기본 {DEFAULT_LOG_LINES})")
    parser.add_argument("--no-dash", action="store_true",
                        help="`bot start` 시 대시보드를 함께 기동하지 않음")
    args = parser.parse_args(list(argv) if argv is not None else None)

    say(f"CRYPTO_PROJECT ops :: {args.target} {args.action}"
        f"{' [dry-run]' if args.dry_run else ''}  (root={ROOT})")
    say("")
    return dispatch(args.target, args.action, args)


if __name__ == "__main__":
    raise SystemExit(main())
