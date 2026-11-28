#!/usr/bin/env python3
"""scripts/ops/crypto_ctl.py — CRYPTO_PROJECT V3 운영 제어 CLI (봇 단일 진입점).

사용:
    python3 scripts/ops/crypto_ctl.py bot start|stop|restart|status

설계 원칙
---------
1. **제어 대상은 봇 하나뿐**(2026-08-17 U-i, `:9102` 대시보드 은퇴 **완료**). 라이브 UI 는
   데스크(`scripts/ops/crypto_desk.py`, :9103)이고 그것은 `dashboard/crypto_reader.py` 를
   인프로세스로 직독한다 — 웹서버 껍데기(`dashboard/app.py`)는 삭제됐고 `dash`/`all`
   타깃도 함께 사라졌다(`dashboard/crypto_reader.py` 는 데스크의 데이터 계층이라 존치).
2. **`.env` 자동 소싱** — 봇 프로세스는 `infra/notify.py` 가 `os.getenv` 만 읽고
   `load_dotenv` 를 하지 않으므로(실코드 확인), `.env` 를 소싱하지 않고 기동하면
   텔레그램 알림 4종이 전부 silent no-op 이 된다. 이 CLI 가 소싱을 대행한다.
   **값은 어떤 경로로도 출력·로깅하지 않는다** — `configured=True/False` 만 표시.
3. **오탐 방지(중요)** — 이 기기에는 다른 프로젝트(STOCKBOT_V3 등)가 같은 형태의
   `-m <module>` 프로세스로 떠 있을 수 있다. 따라서 모듈명 매칭만으로는 절대 판정하지
   않고, **프로세스 cwd 가 이 프로젝트 루트인지**를 반드시 교차 확인한다. cwd 가
   확인됐고 루트가 아니면 hard-exclude. 상세 = `find_processes` / `ProcessMatch.proofs`.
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
import errno
import json
import os
import re
import shlex
import signal
import sqlite3
import subprocess
import sys
import time
import tomllib
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parent))
import native_run_watch  # noqa: E402 - sibling ops module: keepalive failure gate + operator alert

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT / ".env"
LOG_DIR = ROOT / "logs"
DATA_DIR = ROOT / "data" / "auto_trade_runtime"

BOT_LOCK = DATA_DIR / "runtime.lock"
BOT_LOG = LOG_DIR / "v3_runtime.log"

RUNTIME_DB = DATA_DIR / "runtime.sqlite3"
OBSERVATIONS_DB = DATA_DIR / "observations.sqlite3"

# 라이브 UI = 데스크(:9103, scripts/ops/crypto_desk.py). 값 SSOT 는 그쪽이고 여기서는
# 안내 문구용으로만 읽는다(같은 env 키를 그대로 존중해 두 표면이 어긋나지 않게).
DESK_PORT = int(os.environ.get("CRYPTO_DESK_PORT") or 9103)

# 봇 인자 = 라이브 프로세스(PID 5600, 2026-07-20 05:03:18 기동) 실측 형태와 동일.
BOT_MODULE = "auto_trade.app"
BOT_ARGS = ["run", "--data-dir", "data/auto_trade_runtime"]
BOT_PYTHONPATH = ROOT / "00_auto_trade" / "src"

_IS_WINDOWS = sys.platform == "win32"

# 관측 하트비트가 이 초를 넘으면 "봇이 멈춘 것"으로 경고한다.
# 근거: flow_observations 는 scan tick 마다 append 되며 실측 age 는 ~18초였다.
HEARTBEAT_WARN_SEC = 300.0

DEFAULT_GRACE_SEC = 20.0
# native resident: a clean stop writes one full checkpoint before closing (resident/command.rs). Measured
# 2026-10-07: consecutive debug-build checkpoints ~30 s apart (85 MB), stop-file poll <= 5 s; every 20 s stop
# was force-killed mid-write (.checkpoint-39200-9.partial 61/85 MB) and the next resume started from an older
# checkpoint. Still a bounded wait; the hard kill follows it.
NATIVE_STOP_GRACE_SEC = 120.0
DEFAULT_LOG_LINES = 8
# Unverified initial diagnostic resource bounds; no trading parameter or logfile rewrite.
LOG_TAIL_CHUNK_BYTES = 64 << 10
LOG_TAIL_MAX_BYTES = 1 << 20

# Resident config parser and ledger payload bounds match native owners.
NATIVE_CONFIG_BYTES = 128 << 10
NATIVE_AUTHORITY_BYTES = 16 << 10
DEFAULT_NATIVE_CONFIG = "config/v3/resident.toml"
NATIVE_OPERATOR_ACTIONS = frozenset({"kill-manual", "kill-clear"})
_V3_CONTRACTS_SRC = ROOT / "python" / "src"
_NATIVE_OPERATOR_SOURCE = "native:scripts.ops.crypto_ctl.queue_native_operator"
_NATIVE_ACTIVATION_SOURCE = "native:scripts.ops.crypto_ctl.queue_native_activation"


# ──────────────────────────────────────────────────────────────────────
# 출력 헬퍼
# ──────────────────────────────────────────────────────────────────────

def _console_safe(msg: str, encoding: str | None = None) -> str:
    """Keep Windows legacy consoles from crashing on emoji/status glyphs."""
    target = encoding or getattr(sys.stdout, "encoding", None) or "utf-8"
    return msg.encode(target, errors="replace").decode(target, errors="replace")


def say(msg: str = "") -> None:
    print(_console_safe(msg), flush=True)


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
        # Windows console tools often emit cp949; never crash the status path on decode.
        proc = subprocess.run(
            list(cmd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return proc.stdout or ""


def proc_cwd(pid: int) -> Optional[str]:
    """프로세스 cwd. psutil 우선, POSIX 는 lsof 폴백. 확인 불가면 None."""
    try:
        import psutil

        return psutil.Process(pid).cwd()
    except Exception:
        pass
    if _IS_WINDOWS:
        return None
    out = _run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"])
    for line in out.splitlines():
        if line.startswith("n"):
            return line[1:].strip()
    return None


def port_listener_pids(port: int) -> List[int]:
    """``port`` 를 LISTEN 중인 PID 목록 (psutil 우선, POSIX lsof 폴백).

    기본값을 두지 않는다 — 구 기본값은 은퇴한 대시보드 포트였고, 호출부가 어느 포트를
    묻는지 코드에 남지 않으면 표면이 바뀔 때 조용히 엉뚱한 포트를 본다.
    """
    pids: List[int] = []
    try:
        import psutil

        for conn in psutil.net_connections(kind="inet"):
            if conn.status != psutil.CONN_LISTEN:
                continue
            if not conn.laddr:
                continue
            if int(conn.laddr.port) != int(port):
                continue
            if conn.pid:
                pids.append(int(conn.pid))
        return sorted(set(pids))
    except Exception:
        pass
    if _IS_WINDOWS:
        return []
    out = _run(["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fp"])
    for line in out.splitlines():
        if line.startswith("p"):
            try:
                pids.append(int(line[1:].strip()))
            except ValueError:
                continue
    return sorted(set(pids))


def lock_pid() -> Optional[int]:
    """`runtime.lock` 이 담고 있는 PID(= 락을 잡은 봇 프로세스).

    Windows layout (``ProcessLease``): byte0 = lock pad, bytes1+ = ``"{pid}\\n"``.
    Readers must ``seek(1)`` so they never touch the locked pad region.
    """
    try:
        with BOT_LOCK.open("rb") as handle:
            if _IS_WINDOWS:
                handle.seek(1)
            data = handle.read()
    except OSError:
        return None
    if not data:
        return None
    head = data.decode("ascii", errors="ignore").strip().splitlines()
    if not head:
        return None
    try:
        return int(head[0].strip())
    except ValueError:
        return None


def lock_is_held(path: Path = BOT_LOCK) -> bool:
    """Return the actual lock state without trusting the persistent PID text.

    ``ProcessLease`` deliberately keeps one stable path; a clean stop releases the
    lock but leaves the last PID as forensic text. Treating that text as a stale-lock
    fault produced a permanent false alarm while the bot was correctly off.
    """
    if str(BOT_PYTHONPATH) not in sys.path:
        sys.path.insert(0, str(BOT_PYTHONPATH))
    from auto_trade.storage.process_lock import try_probe_lock_held

    return bool(try_probe_lock_held(path))


def _fmt_etime(create_time: Optional[float]) -> str:
    if create_time is None:
        return "?"
    elapsed = max(0, int(time.time() - float(create_time)))
    days, rem = divmod(elapsed, 86400)
    hours, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    if days:
        return f"{days}-{hours:02d}:{mins:02d}:{secs:02d}"
    return f"{hours:02d}:{mins:02d}:{secs:02d}"


class ProcessEnumerationUnavailable(RuntimeError):
    """이 인터프리터로는 프로세스 목록을 열람할 수 없다(Windows 에서 psutil 부재·고장).

    "열람 불가"를 빈 목록으로 돌려주면 status 는 "미가동", stop 은 "종료할 프로세스 없음"
    이라는 **거짓 정상**을 만든다(2026-09-05 실사고: 봇 PID 3112 가 하트비트 8초로 가동 중인데
    `./ctl bot status` 가 🚨 미가동을 찍음 — 래퍼가 psutil 없는 시스템 python3 로 실행됨).
    실패는 실패로 보이게 한다.
    """


def process_enumeration_check() -> None:
    """프로세스 열람 수단이 있는지 **어떤 상태 변경보다 먼저** 확인한다.

    POSIX 는 ``ps`` 폴백이 있어 항상 가능하다. Windows 는 psutil 이 유일한 수단이므로
    없으면 :class:`ProcessEnumerationUnavailable` 를 던진다(빈 목록 반환 금지).
    """
    if not _IS_WINDOWS:
        return
    try:
        import psutil  # noqa: F401
    except ImportError as exc:
        raise ProcessEnumerationUnavailable(
            "이 인터프리터에는 psutil 이 없어 프로세스 목록을 열람할 수 없습니다 "
            f"(python={sys.executable}). 봇 가동 여부를 판정하지 않습니다 — "
            "`./ctl bot <action>`(프로젝트 venv 우선) 또는 "
            "`.venv-win\\Scripts\\python scripts/ops/crypto_ctl.py bot <action>` 으로 실행하십시오."
        ) from exc


def _ps_lines() -> List[tuple]:
    """[(pid, etime, command), ...] — psutil 우선, POSIX ``ps`` 폴백.

    Windows 에서 psutil 열람이 불가하면 빈 목록이 아니라
    :class:`ProcessEnumerationUnavailable` 를 던진다(조용한 폴백 = 거짓 "미가동").
    """
    rows: List[tuple] = []
    process_enumeration_check()
    try:
        import psutil

        for proc in psutil.process_iter(["pid", "cmdline", "create_time"]):
            try:
                info = proc.info
                cmdline = info.get("cmdline") or []
                if not cmdline:
                    continue
                command = subprocess.list2cmdline(cmdline) if _IS_WINDOWS else " ".join(cmdline)
                rows.append(
                    (int(info["pid"]), _fmt_etime(info.get("create_time")), command)
                )
            except (psutil.Error, TypeError, ValueError, KeyError):
                continue
        return rows
    except Exception as exc:
        if _IS_WINDOWS:
            raise ProcessEnumerationUnavailable(
                f"psutil 프로세스 열람이 실패했습니다 ({type(exc).__name__}: {exc}). "
                "봇 가동 여부를 판정하지 않습니다."
            ) from exc
    out = _run(["ps", "-axww", "-o", "pid=,etime=,command="])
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


def _command_has_module(command: str, module: str) -> bool:
    """``-m auto_trade.app`` 토큰 매칭 (Windows 경로·따옴표 허용)."""
    if f"-m {module}" in command:
        return True
    # Windows list2cmdline may quote: -m "auto_trade.app"
    needle = f'-m "{module}"'
    if needle in command:
        return True
    # argparse-style split fallback
    parts = command.replace('"', " ").replace("'", " ").split()
    for i, part in enumerate(parts):
        if part == "-m" and i + 1 < len(parts) and parts[i + 1] == module:
            return True
    return False


def _command_has_bot_runtime(command: str) -> bool:
    """Match only the long-lived V3 runner, never one-shot/admin app CLIs."""

    parts = command.replace('"', " ").replace("'", " ").split()
    try:
        module_at = next(
            i for i, part in enumerate(parts[:-1])
            if part == "-m" and parts[i + 1] == BOT_MODULE
        )
    except StopIteration:
        return False
    args = parts[module_at + 2 :]
    if not args or args[0] != "run":
        return False
    data_dir_value: Optional[str] = None
    for index, arg in enumerate(args[1:], start=1):
        if arg == "--data-dir" and index + 1 < len(args):
            data_dir_value = args[index + 1]
            break
        if arg.startswith("--data-dir="):
            data_dir_value = arg.split("=", 1)[1]
            break
    if not data_dir_value:
        return False
    candidate = Path(data_dir_value)
    if not candidate.is_absolute():
        candidate = ROOT / candidate
    try:
        return candidate.resolve() == DATA_DIR.resolve()
    except OSError:
        return False


def find_processes(target: str) -> List[ProcessMatch]:
    """`target` = "bot" 의 **이 프로젝트 소유** 프로세스만 반환.

    판정 규칙(오탐 방지):
      1. argv 에 `-m auto_trade.app run --data-dir <우리 store>` 가 있어야 한다.
      2. cwd 가 확인됐는데 이 프로젝트 루트가 아니면 **hard-exclude**(타 프로젝트 배제).
      3. 소유 증명(proof) 이 최소 1개 있어야 한다:
         - "cwd"  : cwd == 프로젝트 루트
         - "lock" : PID == data/auto_trade_runtime/runtime.lock 의 PID
      4. 자기 자신(이 CLI)과 crypto_ctl 라인은 제외.
    """
    if target != "bot":
        raise ValueError(f"unknown target: {target}")
    module = BOT_MODULE

    self_pid = os.getpid()
    lock = lock_pid()
    root_resolved = ROOT.resolve()

    matches: List[ProcessMatch] = []
    for pid, etime, command in _ps_lines():
        if pid == self_pid:
            continue
        if not _command_has_module(command, module):
            continue
        if not _command_has_bot_runtime(command):
            continue
        if "crypto_ctl.py" in command:  # 이 CLI 자신 / 자식 헬퍼 제외
            continue

        cwd = proc_cwd(pid)
        # 규칙 2 — cwd 를 알고 있는데 우리 루트가 아니면 남의 프로세스다.
        if cwd is not None:
            try:
                if Path(cwd).resolve() != root_resolved:
                    continue
            except OSError:
                continue

        proofs: List[str] = []
        if cwd is not None:
            proofs.append("cwd")
        if lock is not None and pid == lock:
            proofs.append("lock")

        if not proofs:
            # cwd 미확인 + 다른 증명 없음 → 소유 불명. 죽이지 않는다(fail-closed).
            continue
        matches.append(ProcessMatch(pid, etime, command, cwd, proofs))
    return _collapse_parent_child_matches(matches)


def _collapse_parent_child_matches(matches: List[ProcessMatch]) -> List[ProcessMatch]:
    """Windows venv/multiprocessing often shows parent+child with the same ``-m`` cmdline.

    Prefer the lock holder when known; otherwise keep the child (leaf) process only so
    status does not false-alarm "duplicate bot".
    """
    if len(matches) <= 1:
        return matches
    try:
        import psutil
    except Exception:
        return matches

    by_pid = {m.pid: m for m in matches}
    lock = lock_pid()
    if lock is not None and lock in by_pid:
        return [by_pid[lock]]

    # Drop any match whose parent is also in the match set (keep leaves / orphans).
    keep: List[ProcessMatch] = []
    for m in matches:
        try:
            parent = psutil.Process(m.pid).ppid()
        except Exception:
            keep.append(m)
            continue
        if parent in by_pid:
            continue
        keep.append(m)
    return keep or matches


def pid_alive(pid: int) -> bool:
    try:
        import psutil

        return psutil.Process(pid).is_running() and psutil.Process(pid).status() != psutil.STATUS_ZOMBIE
    except Exception:
        pass
    if _IS_WINDOWS:
        # os.kill(pid, 0) is not reliable on all Windows Python builds.
        out = _run(["tasklist", "/FI", f"PID eq {pid}", "/NH"])
        return str(pid) in out
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _terminate_pid(pid: int, *, force: bool) -> None:
    """Graceful (force=False) then hard kill (force=True). Platform-specific."""
    if _IS_WINDOWS:
        cmd = ["taskkill", "/PID", str(pid)]
        if force:
            cmd.extend(["/F", "/T"])
        # Hide the brief taskkill console that otherwise flashes on stop/teardown.
        ops_dir = str(Path(__file__).resolve().parent)
        if ops_dir not in sys.path:
            sys.path.insert(0, ops_dir)
        import win_process as _wp  # type: ignore

        result = _wp.run_hidden(cmd, timeout=15)
        if result.returncode != 0:
            detail = ((result.stdout or "") + " " + (result.stderr or "")).strip()
            raise OSError(f"taskkill failed for PID {pid} (exit {result.returncode}): {detail}")
        return
    sig = signal.SIGKILL if force else signal.SIGTERM
    os.kill(pid, sig)


def _request_windows_bot_stop() -> bool:
    """Ask the hidden Windows runtime to run its normal async cleanup path."""

    if not _IS_WINDOWS:
        return False
    if str(BOT_PYTHONPATH) not in sys.path:
        sys.path.insert(0, str(BOT_PYTHONPATH))
    from auto_trade.storage.windows_stop import signal_stop_event

    return bool(signal_stop_event(DATA_DIR))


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
        from auto_trade.storage.kill import reason_demands_flatten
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
    if lines <= 0:
        return []
    try:
        with path.open("rb") as stream:
            position = stream.seek(0, os.SEEK_END)
            chunks: List[bytes] = []
            read_bytes = newline_count = 0
            while position > 0 and read_bytes < LOG_TAIL_MAX_BYTES and newline_count <= lines:
                size = min(position, LOG_TAIL_CHUNK_BYTES, LOG_TAIL_MAX_BYTES - read_bytes)
                position -= size
                stream.seek(position)
                chunk = stream.read(size)
                chunks.append(chunk)
                read_bytes += len(chunk)
                newline_count += chunk.count(b"\n")
    except OSError:
        return []
    tail = b"".join(reversed(chunks)).decode("utf-8", errors="replace").splitlines()
    if position > 0:
        # The leading fragment may begin inside a UTF-8 character or physical log line.
        tail = tail[1:]
    selected = tail[-lines:]
    if position > 0 and len(selected) < lines:
        selected.insert(0, f"[로그 tail 범위 제한: 마지막 {LOG_TAIL_MAX_BYTES}bytes만 확인]")
    return selected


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

    print_authority_comparison(ks, DEFAULT_NATIVE_CONFIG)

    pos = open_positions()
    say(f"  열린 포지션: {pos if pos is not None else '미확인'}")

    tail = log_tail(BOT_LOG, log_lines)
    say(f"  로그: {BOT_LOG}")
    for line in tail:
        say(f"      | {line}")
    if not tail:
        say("      | (표시 생략: --log-lines 0)" if log_lines <= 0 else "      | (읽을 로그 없음 또는 조회 불가)")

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


# ──────────────────────────────────────────────────────────────────────
# start / stop
# ──────────────────────────────────────────────────────────────────────

# Keep inherited log handles alive for the lifetime of this CLI process. Closing the
# parent's stdout handle immediately after Popen has killed detached Windows children
# in the field (broken pipe / silent exit with no traceback).
_SPAWN_LOG_HANDLES: List[object] = []


def _spawn(cmd: List[str], log_path: Path, env: Dict[str, str], dry_run: bool) -> Optional[int]:
    printable = subprocess.list2cmdline(cmd) if _IS_WINDOWS else " ".join(cmd)
    if dry_run:
        say("  [dry-run] 기동하지 않음. 실행할 명령:")
        say(f"      cwd={ROOT}")
        say(f"      {printable}")
        say(f"      stdout/stderr → {log_path} (append)")
        return None
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    popen_kwargs: dict = {
        "cwd": str(ROOT),
        "env": env,
        "stderr": subprocess.STDOUT,
        "stdin": subprocess.DEVNULL,
    }
    if _IS_WINDOWS:
        ops_dir = str(Path(__file__).resolve().parent)
        if ops_dir not in sys.path:
            sys.path.insert(0, ops_dir)

        # Bot must use python.exe (not pythonw): -m auto_trade.app + asyncio is more
        # reliable under the console subsystem. CREATE_NO_WINDOW still hides the flash.
        # Avoid DETACHED_PROCESS — it interacted badly with inherited log handles.
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | getattr(
            subprocess, "CREATE_NO_WINDOW", 0x08000000
        )
        # The BOT's priority class is pinned explicitly (astra A6b #1, 2026-09-13): Windows lets a
        # child inherit its parent's class, and since hot-fix 7 the Desk runs BELOW_NORMAL — a bot
        # started through the Desk's control button or its observe-mode auto-restore helper
        # (desk -> ctl -> bot) would otherwise start demoted below the display layer it must win
        # against. NORMAL here is the floor; ops may raise a live bot above it under host
        # saturation (session §4.39), never lower it.
        flags |= getattr(subprocess, "NORMAL_PRIORITY_CLASS", 0x00000020)
        startupinfo = subprocess.STARTUPINFO()
        startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        startupinfo.wShowWindow = 0
        popen_kwargs["creationflags"] = flags
        popen_kwargs["startupinfo"] = startupinfo
        # Python 3.7+ on Windows can pass redirected stdio with close_fds=True.
        # Keep the explicit log handle as stdout, but do not leak unrelated
        # capture pipes from a synchronous ``ctl bot start`` caller into the
        # long-lived bot process.
        popen_kwargs["close_fds"] = True
    else:
        popen_kwargs["start_new_session"] = True

    # Do NOT close this handle when _spawn returns — Windows child inherits it.
    handle = log_path.open("a", encoding="utf-8")
    _SPAWN_LOG_HANDLES.append(handle)
    handle.write(f"\n===== crypto_ctl start {stamp} :: {printable} =====\n")
    handle.flush()
    popen_kwargs["stdout"] = handle
    proc = subprocess.Popen(cmd, **popen_kwargs)
    return proc.pid


def python_bin() -> str:
    """봇을 띄울 인터프리터.

    기본값은 이 CLI 를 실행한 인터프리터이고, `CRYPTO_OPS_PYTHON` 으로 덮어쓸 수 있다.
    Windows 에서는 프로젝트 ``.venv-win\\Scripts\\python.exe`` 를 우선하고,
    없으면 기존 ``.venv\\Scripts\\python.exe`` 를 사용한다
    (시스템 Python 에 deps 가 없을 때 운영 기동이 깨지지 않게).
    """
    override = os.environ.get("CRYPTO_OPS_PYTHON")
    if override:
        return override
    if _IS_WINDOWS:
        candidates = (
            ROOT / ".venv-win" / "Scripts" / "python.exe",
            ROOT / ".venv" / "Scripts" / "python.exe",
        )
        match = next((path for path in candidates if path.is_file()), None)
        if match is not None:
            return str(match)
    else:
        venv_py = ROOT / ".venv" / "bin" / "python"
        if venv_py.is_file():
            return str(venv_py)
    return sys.executable or ("python" if _IS_WINDOWS else "python3")


# ──────────────────────────────────────────────────────────────────────
# 자동매매 의사(desired state) — keepalive 가 존중하는 단 하나의 진실
# ──────────────────────────────────────────────────────────────────────
# 대표님 계약(2026-09-05): "keepalive 로 하는데, 내가 수동으로 봇을 종료시키면 다시 안 켜지고, 내가
# 다시 켰을 때부터 keepalive 로." 데스크의 자동매매 토글과 같은 파일(존재 = ON)을 공유한다
# (`scripts/ops/crypto_desk.py:_AUTOTRADE_FLAG` — 형식 동일). 규칙:
#   * `bot start`   = 사람의 기동 의사 → 플래그 ON 을 durable 기록 후 기동
#   * `bot stop`    = 사람의 종료 의사 → 플래그 OFF(파일 제거) 후 종료 — 이후 keepalive 는 부활시키지 않는다
#   * `bot restart` = 종료 의사가 아니라 재기동 → 플래그를 건드리지 않는다
#   * `bot keepalive` = 스케줄러용. 플래그 ON 일 때만 `start` 와 동일(이미 살아 있으면 no-op),
#                       OFF 면 아무것도 하지 않고 rc=0 (관제 잡이 "failed" 거짓 신호를 내지 않게)
AUTOTRADE_FLAG = ROOT / "data" / "auto_trade_runtime" / "autotrade_enabled"


def autotrade_desired() -> bool:
    """자동매매 의사. 파일 존재 = ON. 판정 불가(OSError)는 ON 으로 읽어 봇을 남긴다(데스크와 같은 방향)."""
    try:
        return AUTOTRADE_FLAG.is_file()
    except OSError:
        return True


def set_autotrade_desired(enabled: bool, dry_run: bool) -> None:
    stamp = datetime.now().astimezone().isoformat(timespec="seconds")
    if dry_run:
        say(f"  [dry-run] 자동매매 의사 → {'ON' if enabled else 'OFF'} ({AUTOTRADE_FLAG})")
        return
    if enabled:
        AUTOTRADE_FLAG.parent.mkdir(parents=True, exist_ok=True)
        AUTOTRADE_FLAG.write_text(
            f"on\n# 자동매매 ON — ctl bot start ({stamp}). keepalive 가 이 의사를 존중해 사망 시 재기동합니다.\n",
            encoding="utf-8",
        )
        say("  자동매매 의사: ON 기록 (keepalive 활성)")
        return
    try:
        AUTOTRADE_FLAG.unlink()
        say("  자동매매 의사: OFF 기록 — keepalive 는 다시 켜지 않습니다 (`bot start` 로 재개)")
    except FileNotFoundError:
        say("  자동매매 의사: 이미 OFF")


def keepalive_bot(dry_run: bool) -> int:
    say("── 자동매매 봇 keepalive ──")
    if not autotrade_desired():
        say("  자동매매 의사 OFF (수동 종료 상태) — 기동하지 않습니다.")
        return 0
    return start_bot(dry_run, record_desire=False)


def start_bot(dry_run: bool, *, record_desire: bool = True) -> int:
    say("── 자동매매 봇 기동 ──")
    if record_desire:
        set_autotrade_desired(True, dry_run)
    procs = find_processes("bot")
    if procs:
        say(f"  이미 실행중 (PID {', '.join(str(p.pid) for p in procs)}) — 중복 기동하지 않습니다.")
    else:
        lock = lock_pid()
        if lock_is_held():
            owner = str(lock) if lock is not None else "미확인"
            say(f"  ⚠️  runtime.lock 을 PID {owner} 이 잡고 있습니다. 기동을 중단합니다.")
            return 1
        env_map = load_env_file()
        say(f"  {env_report(env_map)}")
        cmd = [python_bin(), "-m", BOT_MODULE] + BOT_ARGS
        env = child_env(with_dotenv=True, extra_pythonpath=[BOT_PYTHONPATH])
        pid = _spawn(cmd, BOT_LOG, env, dry_run)
        if pid is not None:
            say(f"  ✅ 기동 PID {pid} (로그 {BOT_LOG})")
    say(f"  UI: 관제 데스크 http://127.0.0.1:{DESK_PORT} (CryptoTrader 앱)")
    return 0


def _stop_procs(
    label: str,
    procs: List[ProcessMatch],
    grace: float,
    dry_run: bool,
    *,
    windows_graceful_request=None,
    graceful_request=None,
) -> int:
    if not procs:
        say(f"  {label}: 미가동 — 종료할 프로세스 없음")
        return 0
    pids = [p.pid for p in procs]
    soft_label = (
        "resident stopfile" if graceful_request is not None else "local named-event"
        if graceful_request is not None or (_IS_WINDOWS and windows_graceful_request is not None)
        else ("taskkill" if _IS_WINDOWS else "SIGTERM")
    )
    hard_label = "taskkill /F" if _IS_WINDOWS else "SIGKILL"
    if dry_run:
        say("  [dry-run] 종료하지 않음. 수행할 절차:")
        for proc in procs:
            say(
                f"      1) {soft_label} → PID {proc.pid} "
                f"(소유증명 {'+'.join(proc.proofs)}, cwd={proc.cwd})"
            )
        say(f"      2) 최대 {grace:.0f}초 대기하며 종료 확인 (0.5초 간격 폴링)")
        say(f"      3) 유예 후에도 생존 시 {hard_label} → PID {', '.join(str(p) for p in pids)}")
        return 0

    requested = False
    if graceful_request is not None:
        # A failed ownership-proven stopfile must not fall through to an unrelated stop method.
        try:
            requested = bool(graceful_request())
        except OSError as exc:
            say(f"  ⛔ resident stopfile 요청 실패 ({exc})")
            return 2
        if not requested:
            return 2
        say("  resident stopfile → native graceful cleanup 요청")
    elif _IS_WINDOWS and windows_graceful_request is not None:
        try:
            requested = bool(windows_graceful_request())
            if requested:
                say("  local named-event → runtime graceful cleanup 요청")
            else:
                say("  ⚠️ graceful-stop event 없음 — 호환 종료로 전환")
        except OSError as exc:
            say(f"  ⚠️ graceful-stop 요청 실패 ({exc}) — 호환 종료로 전환")

    if not requested:
        for pid in pids:
            try:
                _terminate_pid(pid, force=False)
                say(f"  {'taskkill' if _IS_WINDOWS else soft_label} → PID {pid}")
            except ProcessLookupError:
                say(f"  PID {pid} 이미 종료됨")
            except PermissionError:
                say(f"  ⚠️ PID {pid} 권한 없음 — 건너뜀")
            except OSError as exc:
                say(f"  ⚠️ PID {pid} 종료 시도 실패 ({exc})")

    deadline = time.time() + grace
    while time.time() < deadline:
        if not any(pid_alive(pid) for pid in pids):
            say(f"  ✅ {label} graceful 종료 완료")
            return 0
        time.sleep(0.5)

    survivors = [pid for pid in pids if pid_alive(pid)]
    for pid in survivors:
        try:
            _terminate_pid(pid, force=True)
            say(f"  ⚠️ 유예 {grace:.0f}초 초과 → {hard_label} → PID {pid}")
        except (ProcessLookupError, PermissionError, OSError):
            pass
    if survivors:
        time.sleep(0.25)
    remaining = [pid for pid in survivors if pid_alive(pid)]
    if remaining:
        say(f"  ❌ {label} 종료 실패 — 생존 PID {', '.join(str(pid) for pid in remaining)}")
        return 1
    return 0


def stop_bot(grace: float, dry_run: bool, *, record_desire: bool = True) -> int:
    say("── 자동매매 봇 종료 ──")
    if record_desire:
        # 사람의 종료 의사 — keepalive 가 되살리지 않도록 먼저 durable 기록한다(종료 도중 크래시해도 유지).
        set_autotrade_desired(False, dry_run)
    # 종료 전 상태 공시 — 대표님이 판단할 수 있게.
    pos = open_positions()
    ks = kill_state()
    say(f"  종료 전 상태: 열린 포지션={pos if pos is not None else '미확인'} | "
        f"kill_entries={ks['kill_entries'] if ks else '미확인'}")
    if pos:
        say(f"  ⚠️  열린 포지션 {pos}건이 있습니다. 종료해도 포지션은 durable store 에 "
            f"남고 재기동 시 boot reconcile 로 복귀합니다.")
    return _stop_procs(
        "bot",
        find_processes("bot"),
        grace,
        dry_run,
        windows_graceful_request=_request_windows_bot_stop if _IS_WINDOWS else None,
    )


@dataclass(frozen=True)
class NativeConfig:
    path: Path
    ledger: Path
    lifecycle: Path
    control_inbox: Path
    storage_policy: Path

    @property
    def lock(self) -> Path:
        path = Path(str(self.ledger) + ".lock")
        if path.is_symlink():
            raise ValueError("native ledger lease cannot be a symlink")
        _native_path(str(path))
        return path

    @property
    def desired(self) -> Path:
        path = self.lifecycle / "autotrade_enabled"
        if path.is_symlink():
            raise ValueError("native lifecycle desire cannot be a symlink")
        return path


def _native_path(value: object, *, allow_repository_root: bool = False) -> Path:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ValueError("native path must be nonblank text")
    path = Path(value)
    if ".." in path.parts:
        raise ValueError("native parent path is forbidden")
    root = ROOT.resolve(strict=True)
    resolved = (path if path.is_absolute() else root / path).resolve()
    if not resolved.is_relative_to(root) or (resolved == root and not allow_repository_root):
        raise ValueError("native path escapes repository")
    return resolved


def read_native_config(value: str = DEFAULT_NATIVE_CONFIG) -> NativeConfig:
    path = _native_path(value)
    with path.open("rb") as stream:
        raw = stream.read(NATIVE_CONFIG_BYTES + 1)
    if len(raw) > NATIVE_CONFIG_BYTES:
        raise ValueError("resident config byte limit")
    config = tomllib.loads(raw.decode("utf-8"))
    if (config.get("schema") != "crypto.v3.resident.v1" or not isinstance(config.get("name"), str)
            or not config["name"].strip() or len(config["name"].encode("utf-8")) > 128):
        raise ValueError("resident config schema/name")
    for field in ("seed_at_us", "checkpoint_every_us", "max_checkpoint_file_bytes", "max_checkpoint_tokens",
                  "max_snapshot_entries", "max_snapshot_text_bytes", "max_pending_events",
                  "max_pending_bytes", "retained_minutes", "trend_bars", "tick_e8"):
        value = config.get(field)
        if type(value) is not int or value < (0 if field == "seed_at_us" else 1):
            raise ValueError(f"resident config invalid {field}")
    paths = {field: _native_path(config.get(field), allow_repository_root=field == "checkpoint_root") for field in (
        "lake_root", "holdout_ledger", "mmr_table", "strategies_root", "registry_manifest",
        "storage_policy", "architecture", "ledger_path", "genesis_path", "origin_path", "checkpoint_root",
        "readmodel_root", "control_inbox")}
    if len({paths[field] for field in ("ledger_path", "genesis_path", "origin_path", "control_inbox")}) != 4:
        raise ValueError("resident writer/source paths alias")
    directory = config.get("checkpoint_directory")
    if (not isinstance(directory, str) or not directory or any(c in directory for c in "\\:")
            or directory.startswith("/") or any(p in ("", ".", "..") for p in directory.split("/"))):
        raise ValueError("resident checkpoint directory")
    return NativeConfig(path, paths["ledger_path"], _native_path("data/runtime_v3/lifecycle"),
                        paths["control_inbox"], paths["storage_policy"])


def queue_native_operator(config: NativeConfig, action: str, args: argparse.Namespace) -> int:
    """ONE allowlisted CLI call site; an inbox commit is QUEUED, never Kernel confirmation."""
    if action not in NATIVE_OPERATOR_ACTIONS:
        raise ValueError("unsupported native operator action")
    if getattr(args, "entries_only", False) and action != "kill-manual":
        raise ValueError("--entries-only applies to kill-manual only")
    reason = getattr(args, "reason", None)
    nonce = getattr(args, "nonce", None)
    if not isinstance(reason, str) or not reason.strip():
        raise ValueError('native operator command requires --reason "<note>"')
    if nonce is not None and (not isinstance(nonce, str) or not nonce.strip()):
        raise ValueError("native operator nonce must be nonblank text")
    mode = ("KILL_CLEAR" if action == "kill-clear" else
            "KILL_ENTRIES" if getattr(args, "entries_only", False) else "KILL_FLATTEN")
    # stdlib-only contracts; loading them neither imports Arm A nor reads credentials.
    if str(_V3_CONTRACTS_SRC) not in sys.path:
        sys.path.append(str(_V3_CONTRACTS_SRC))
    from crypto_contracts.operator_inbox import inbox_path, operator_command

    data_root = _native_path("data")
    if not data_root.is_dir():
        raise ValueError("native operator data root must already exist")
    writer_path = _native_path(str(inbox_path(data_root)))
    if writer_path != config.control_inbox or _native_path(str(config.control_inbox)) != writer_path:
        raise ValueError("resident control_inbox differs from the single writer canonical path")
    if args.dry_run:
        say(f"  [dry-run] native operator {mode}: 기록하지 않음; inbox={writer_path}")
        return 0
    record = operator_command(mode, reason, _NATIVE_OPERATOR_SOURCE,
                              data_root=data_root, nonce=nonce, storage_policy=config.storage_policy)
    say("  native operator " + json.dumps({
        "status": "QUEUED", "seq": record.seq, "nonce": record.nonce,
        "command": record.command, "reason": record.reason,
        "requested_by": record.requested_by, "requested_at_us": record.requested_at_us,
    }, ensure_ascii=False, separators=(",", ":")))
    say("  기록 성공은 적용/권한 해제 증거가 아닙니다. 확정 cut의 applied_inbox_seq "
        "(Kernel.last_inbox_seq)와 실제 AuthorityChanged를 구분해 확인하십시오"
        "(no-op은 mode 변경 행이 없음).")
    return 0


def queue_native_activation(config: NativeConfig, args: argparse.Namespace) -> int:
    """Fixed local caller; original PackageActivation body is separate from kill commands."""
    if (getattr(args, "reason", None) is not None or getattr(args, "nonce", None) is not None
            or getattr(args, "entries_only", False)):
        raise ValueError("activation time/nonce come from its original request; kill options are forbidden")
    request_path = _native_path(getattr(args, "activation_request", None))
    if not request_path.is_file():
        raise ValueError("activation request must be an existing repository file")
    if str(_V3_CONTRACTS_SRC) not in sys.path:
        sys.path.append(str(_V3_CONTRACTS_SRC))
    from crypto_contracts.operator_inbox import (
        MAX_ACTIVATION_REQUEST_BYTES, inbox_path, package_activation, read_activation_request,
    )

    data_root = _native_path("data")
    if not data_root.is_dir():
        raise ValueError("native activation data root must already exist")
    writer_path = _native_path(str(inbox_path(data_root)))
    if writer_path != config.control_inbox or _native_path(str(config.control_inbox)) != writer_path:
        raise ValueError("resident control_inbox differs from the single writer canonical path")
    with request_path.open("rb") as stream:
        raw = stream.read(MAX_ACTIVATION_REQUEST_BYTES + 1)
    request, _body, request_hash = read_activation_request(raw)
    if args.dry_run:
        say(f"  [dry-run] native activation: 기록하지 않음; inbox={writer_path}, "
            f"command_id={request['command_id']!r}, request_hash={request_hash}")
        return 0
    record = package_activation(raw, _NATIVE_ACTIVATION_SOURCE, data_root=data_root,
                                storage_policy=config.storage_policy)
    from dataclasses import asdict

    say("  native activation " + json.dumps({
        "status": "QUEUED", "transport_seq": record.seq, "command_id": record.command_id,
        "nonce": record.nonce, "request_hash": record.request_hash,
        "requested_at": request["requested_at"], "requested_by": record.requested_by,
        "submitted_at_us": record.submitted_at_us,
        "storage_admission": asdict(record.storage),
    }, ensure_ascii=False, separators=(",", ":")))
    say("  이것은 local transport 기록입니다. transport_seq는 kill cursor가 아니며 "
        "원래 RegistryJournal/Tape의 확정 PackageActivation 수신증만 적용/거부를 증명합니다.")
    return 0


def prepare_native_inbox(config: NativeConfig, args: argparse.Namespace) -> int:
    """Bootstrap the missing transport through its one writer; no request or runtime start."""
    if str(_V3_CONTRACTS_SRC) not in sys.path:
        sys.path.append(str(_V3_CONTRACTS_SRC))
    from crypto_contracts.operator_inbox import (
        NATIVE_PREPARATION_CALLER, inbox_path, initialize_operator_inbox,
    )

    data_root = _native_path("data")
    if not data_root.is_dir() or _native_path(str(inbox_path(data_root))) != config.control_inbox:
        raise ValueError("resident inbox preparation requires the existing canonical data root/path")
    if config.control_inbox.exists():
        raise FileExistsError("native inbox already exists; preparation cannot replace history")
    if args.dry_run:
        say(f"  [dry-run] native empty inbox: 생성하지 않음; inbox={config.control_inbox}")
        return 0
    admission = initialize_operator_inbox(NATIVE_PREPARATION_CALLER, data_root=data_root,
                                           storage_policy=config.storage_policy)
    from dataclasses import asdict

    say("  native inbox " + json.dumps({"status": "PREPARED_EMPTY", "commands": 0,
        "activations": 0, "storage_admission": asdict(admission)}, ensure_ascii=False))
    say("  전송함 스키마만 준비했습니다. 권한·킬·registry·소비 cursor는 변경하지 않습니다.")
    return 0


def _native_binary() -> Path:
    # The resident uses the measured optimized profile (ARCHITECTURE §5 performance contract).
    # No implicit debug fallback: its 131 s recovery checkpoint exceeded the 120 s stop grace.
    return _native_path("rust/target/release/crypto-runtime.exe" if _IS_WINDOWS else
                        "rust/target/release/crypto-runtime")


def _native_argv(command: str) -> list[str]:
    return [p.strip('"') for p in shlex.split(command, posix=not _IS_WINDOWS)]


def _native_report(command: str, config: NativeConfig) -> Optional[Path]:
    try:
        argv = _native_argv(command)
        if len(argv) < 2 or _native_path(argv[0]) != _native_binary() or argv[1] != "resident":
            return None
        args = argv[2:]
        # Exact root-owned native resident contract; admin/dry-run commands cannot match.
        if args.count("--run") != 1 or args.count("--config") != 1 or args.count("--report") != 1:
            return None
        if args.count("--for") != 1 or len(args) != 7:
            return None
        if _native_path(args[args.index("--config") + 1]) != config.path:
            return None
        report = _native_path(args[args.index("--report") + 1])
        if report.parent != config.lifecycle or report.suffix != ".json":
            return None
        return report
    except (ValueError, IndexError, OSError):
        return None


def _native_lock_operation(fd: int, *, unlock: bool = False) -> None:
    if _IS_WINDOWS:
        import msvcrt
        os.lseek(fd, 0, os.SEEK_SET)
        msvcrt.locking(fd, msvcrt.LK_UNLCK if unlock else msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(fd, fcntl.LOCK_UN if unlock else fcntl.LOCK_EX | fcntl.LOCK_NB)


def native_lock_is_held(path: Path) -> Optional[bool]:
    try:
        fd = os.open(path, os.O_RDWR)  # Never create/truncate the ledger owner's lease.
    except FileNotFoundError:
        return False
    except OSError:
        return None
    try:
        try:
            _native_lock_operation(fd)
        except OSError as exc:
            return True if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK) else None
        _native_lock_operation(fd, unlock=True)
        return False
    finally:
        os.close(fd)


def _native_lock_pid(config: NativeConfig) -> Optional[int]:
    try:
        with config.lock.open("rb") as stream:
            raw = stream.read(4097)  # Diagnostic owner identity only; OS lock remains authority.
        if len(raw) > 4096:
            return None
        owner = json.loads(raw)
        if (type(owner.get("pid")) is int and owner["pid"] > 0
                and isinstance(owner.get("boot_id"), str)
                and re.fullmatch(r"resident-[0-9a-f]{64}", owner["boot_id"])):
            return owner["pid"]
    except (OSError, ValueError, AttributeError):
        pass
    return None


def find_native_processes(config: NativeConfig) -> List[ProcessMatch]:
    owner = _native_lock_pid(config) if native_lock_is_held(config.lock) is True else None
    matches = []
    for pid, etime, command in _ps_lines():
        if pid == os.getpid() or _native_report(command, config) is None:
            continue
        cwd = proc_cwd(pid)
        if cwd is not None:
            try:
                if Path(cwd).resolve() != ROOT.resolve():
                    continue
            except OSError as exc:
                raise ProcessEnumerationUnavailable("native cwd 검증 불가") from exc
        proofs = (["cwd"] if cwd is not None else []) + (["ledger-lock"] if pid == owner else [])
        if proofs:
            matches.append(ProcessMatch(pid, etime, command, cwd, proofs))
        else:
            raise ProcessEnumerationUnavailable(f"native PID {pid} cwd/ledger lease 소유 미확인")
    return matches


def _native_json(raw: object) -> object:
    def unique_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate native JSON key")
            result[key] = value
        return result
    return json.loads(raw, object_pairs_hook=unique_pairs)


def native_authority(config: NativeConfig) -> Optional[dict]:
    """Latest durable AuthorityChanged row, bounded and RO; current checkpoint cursor is separate."""
    db = _ro_connect(config.ledger)
    if db is None:
        return None
    try:
        db.execute("PRAGMA query_only=ON")
        db.execute("BEGIN")
        meta = db.execute("SELECT format,genesis_run_key FROM ledger_meta WHERE id=1").fetchone()
        if not meta or meta[0] != "crypto.v3.ledger.v1" or not re.fullmatch(r"[0-9a-f]{64}", meta[1]):
            return None
        row = db.execute("SELECT seq,available_at_us,CASE WHEN length(CAST(payload AS BLOB)) <= ? "
                         "THEN payload ELSE NULL END FROM ledger WHERE kind='AuthorityChanged' "
                         "ORDER BY seq DESC LIMIT 1", (NATIVE_AUTHORITY_BYTES,)).fetchone()
        if row is None or type(row[0]) is not int or row[0] <= 0 or type(row[1]) is not int:
            return None
        payload = _native_json(row[2])
        state = payload["state"]
        if (set(payload) != {"inbox_seq", "state"} or set(state) != {
                "kill_epoch", "mode", "reason", "tripped_at", "available_at"}
                or type(state["kill_epoch"]) is not int or state["kill_epoch"] < 1
                or state["mode"] not in ("CLEAR", "KILL_ENTRIES", "KILL_FLATTEN")
                or not isinstance(state["reason"], str) or not state["reason"].strip()
                or any(type(state[k]) is not int or state[k] < 0 for k in ("tripped_at", "available_at"))
                or state["available_at"] != row[1] or state["tripped_at"] > state["available_at"]
                or (payload["inbox_seq"] is not None and (
                    type(payload["inbox_seq"]) is not int or payload["inbox_seq"] < 1))):
            return None
        return {**state, "ledger_seq": row[0], "inbox_seq": payload["inbox_seq"]}
    except (sqlite3.Error, ValueError, TypeError, KeyError, AttributeError):
        return None
    finally:
        db.close()


def print_authority_comparison(arm: Optional[dict], config_path: str) -> Optional[dict]:
    try:
        native = native_authority(read_native_config(config_path))
    except (OSError, ValueError):
        native = None
    arm_mode = None
    if arm is not None:
        if not arm["kill_entries"]:
            arm_mode = "CLEAR"
        else:
            flatten = kill_flattens(arm)
            arm_mode = None if flatten is None else "KILL_FLATTEN" if flatten else "KILL_ENTRIES"
    say(f"  Arm A authority: mode={arm_mode or '미확인'}, epoch={arm['kill_epoch'] if arm else '미확인'}")
    if native is None:
        say("  native v3 durable authority: 미확인 (config/원장 AuthorityChanged 조회·검증 불가)")
        say("  authority 비교: 미확인 — 해제나 동기화로 해석하지 않습니다.")
    else:
        say(f"  native v3 durable authority: mode={native['mode']}, epoch={native['kill_epoch']}, "
            f"reason={native['reason']!r}, ledger_seq={native['ledger_seq']} "
            f"(마지막 AuthorityChanged inbox_seq={native['inbox_seq']})")
        mismatch = arm is None or arm_mode != native["mode"] or arm["kill_epoch"] != native["kill_epoch"]
        say("  authority 비교: " + ("⚠️ 불일치/미확인 — 두 authority를 별도로 확인하십시오." if mismatch
                                  else "mode·epoch 일치 (각각 독립된 authority)"))
    return native


@contextmanager
def _native_lifecycle_lease(config: NativeConfig, dry_run: bool):
    if dry_run:
        yield
        return
    config.lifecycle.mkdir(parents=True, exist_ok=True)
    lease = config.lifecycle / "ctl.lock"
    if lease.is_symlink():
        raise ValueError("native lifecycle lease cannot be a symlink")
    fd = os.open(_native_path(str(lease)), os.O_RDWR | os.O_CREAT, 0o600)
    try:
        _native_lock_operation(fd)
        try:
            yield
        finally:
            _native_lock_operation(fd, unlock=True)
    finally:
        os.close(fd)


def _native_desire(config: NativeConfig, enabled: bool, dry: bool) -> None:
    if dry:
        say(f"  [dry-run] native 운영 의사 → {'ON' if enabled else 'OFF'} ({config.desired})")
    elif enabled:
        _native_path(str(config.desired)).write_text(str(config.path) + "\n", encoding="utf-8")
    else:
        _native_path(str(config.desired))
        config.desired.unlink(missing_ok=True)


def _native_duration(value: str) -> str:
    # Match native CLI's bounded positive duration argument; no shell evaluation.
    if not re.fullmatch(r"[1-9][0-9]*(?:s|m|h)", value):
        raise ValueError("native --for requires a positive duration (s/m/h)")
    return value


def start_native(config: NativeConfig, args: argparse.Namespace, *, record_desire: bool) -> int:
    duration = _native_duration(getattr(args, "native_for", "24h"))
    procs = find_native_processes(config)
    if procs:
        say(f"  native 이미 실행중 (PID {', '.join(str(p.pid) for p in procs)}) — 중복 기동 차단")
        if record_desire:
            _native_desire(config, True, args.dry_run)
        return 0 if len(procs) == 1 else 2
    held = native_lock_is_held(config.lock)
    if held is not False:
        say(f"  ⛔ native ledger lease {'점유 중' if held else '미확인'} — 기동 중단")
        return 2
    binary = _native_binary()
    if not binary.is_file():
        say(f"  ⛔ native binary 미확인 ({binary})")
        return 2
    report_arg = getattr(args, "native_report", None)
    report = (_native_path(report_arg) if report_arg else
              config.lifecycle / f"resident-{uuid.uuid4().hex}.json")
    if report.parent != config.lifecycle or report.suffix != ".json":
        raise ValueError("native report must be a .json file in owned runtime_v3/lifecycle")
    if report.exists() or Path(str(report) + ".stop").exists():
        raise ValueError("native report/stopfile already exists; existing evidence is preserved")
    cmd = [str(binary), "resident", "--config", str(config.path), "--run", "--for", duration,
           "--report", str(report)]
    pid = _spawn(cmd, _native_path(str(LOG_DIR / "native_resident.log")),
                 child_env(with_dotenv=False), args.dry_run)
    if record_desire:
        _native_desire(config, True, args.dry_run)
    if pid is not None:
        if not args.dry_run:
            native_run_watch.record_launch(config.lifecycle, report, operator_start=record_desire)
        say(f"  native 기동 PID {pid}; report={report}")
    return 0


def stop_native(config: NativeConfig, args: argparse.Namespace, *, record_desire: bool) -> int:
    procs = find_native_processes(config)
    if not procs and native_lock_is_held(config.lock) is not False:
        say("  ⛔ native 소유 프로세스 미확인 + ledger lease 점유/미확인 — 종료 판정 보류")
        return 2
    if record_desire:
        _native_desire(config, False, args.dry_run)

    def request_stop() -> bool:
        reports = {_native_report(proc.command, config) for proc in procs}
        if None in reports:
            raise OSError("native process report ownership changed")
        for report in reports:
            stopfile = _native_path(str(report) + ".stop")
            # Exclusivity preserves any existing operator file. Runtime receives only this run's fact.
            fd = os.open(stopfile, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, b"ctl native graceful stop\n")
                os.fsync(fd)
            finally:
                os.close(fd)
        return True

    grace = NATIVE_STOP_GRACE_SEC if args.grace == DEFAULT_GRACE_SEC else args.grace  # explicit --grace wins
    return _stop_procs("native", procs, grace, args.dry_run, graceful_request=request_stop)


def dispatch_native(action: str, args: argparse.Namespace) -> int:
    try:
        config = read_native_config(getattr(args, "config", DEFAULT_NATIVE_CONFIG))
        if action in NATIVE_OPERATOR_ACTIONS:
            return queue_native_operator(config, action, args)
        if action == "activate":
            return queue_native_activation(config, args)
        if action == "prepare-inbox":
            return prepare_native_inbox(config, args)
        if action == "status":
            procs = find_native_processes(config)
            _print_procs("native resident", procs)
            held = native_lock_is_held(config.lock)
            say(f"  native ledger lease: {'점유 중' if held is True else '해제됨' if held is False else '미확인'}")
            authority = print_authority_comparison(kill_state(), str(config.path))
            say("  native 종합: 프로세스·durable authority 관측; 시장 하트비트/실행 건강은 별도 확인")
            return 0 if authority is not None and (bool(procs) == (held is True)) else 2
        with _native_lifecycle_lease(config, args.dry_run):
            if action == "keepalive":
                if not config.desired.is_file():
                    say("  native 운영 의사 OFF — 기동하지 않습니다.")
                    return 0
                desire = _native_path(str(config.desired))
                if desire.stat().st_size > NATIVE_CONFIG_BYTES:
                    raise ValueError("native lifecycle desire byte limit")
                if desire.read_text(encoding="utf-8").strip() != str(config.path):
                    raise ValueError("native keepalive config differs from durable lifecycle desire")
                if not find_native_processes(config) and not native_run_watch.assess_restart(
                    config.lifecycle, now=time.time(), say=say,
                    alert=lambda text: (not args.dry_run) and native_run_watch.send_operator_alert(
                        text, load_env_file(), ROOT),
                ):
                    return 0
            if action in ("stop", "restart"):
                rc = stop_native(config, args, record_desire=action == "stop")
                if rc != 0 or action == "stop":
                    return rc
            return start_native(config, args, record_desire=action == "start")
    except (OSError, ValueError, sqlite3.Error, ImportError, ProcessEnumerationUnavailable) as exc:
        say(f"  ⛔ native 제어 판정 보류: {exc}")
        return 2


# ──────────────────────────────────────────────────────────────────────
# 디스패치
# ──────────────────────────────────────────────────────────────────────

def dispatch(target: str, action: str, args: argparse.Namespace) -> int:
    """target × action 을 실제 절차로 푼다.

    제어 대상은 봇 하나다(:9102 대시보드 은퇴 완료 — `dash`/`all` 타깃 제거).
    순서 규칙: restart 는 **정지 → 기동**(같은 대상을 한 명령 안에서 두 번 건드리지 않는다).
    """
    del target  # 타깃은 "bot" 하나뿐 — argparse 가 이미 강제한다
    grace, dry, lines = args.grace, args.dry_run, args.log_lines
    rc = 0

    # 프로세스 열람이 불가하면 어떤 판정·상태 변경(자동매매 의사 플래그 포함)보다 먼저 멈춘다.
    # 빈 목록으로 진행하면 status="미가동"·stop="종료할 프로세스 없음"·restart=lock 충돌이라는
    # 거짓 결과가 나온다(2026-09-05 실사고 — 라이브 봇은 정상 가동 중이었다).
    try:
        process_enumeration_check()
    except ProcessEnumerationUnavailable as exc:
        say(f"  ⛔ 프로세스 열람 불가 — {exc}")
        say("  ▶ 종합: 판정 보류(봇 가동 여부 미확인 — 미가동이 아니다).")
        return 2

    if getattr(args, "backend", "arm-a") == "native":
        return dispatch_native(action, args)
    if action in NATIVE_OPERATOR_ACTIONS or action in ("activate", "prepare-inbox"):
        say("  native operator 명령에는 --backend native가 필요합니다(Arm A 변경 없음).")
        return 2

    if action == "status":
        return status_bot(lines)

    if action == "keepalive":
        return keepalive_bot(dry)

    if action in ("stop", "restart"):
        # restart 는 종료 의사가 아니다 — 플래그를 건드리지 않는다(keepalive 계약 참조).
        rc |= stop_bot(grace, dry, record_desire=(action == "stop"))

    if action == "stop":
        return rc

    if action == "restart":
        say("")
    rc |= start_bot(dry, record_desire=(action == "start"))
    return rc


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="crypto_ctl",
        description="CRYPTO_PROJECT V3 운영 제어 — 봇 기동·종료·상태",
        epilog="native kill-manual/kill-clear는 대표님 승인 후 호출하는 요청 기록이며 적용 확인은 별도입니다.",
    )
    parser.add_argument("target", choices=["bot"])
    parser.add_argument("action", choices=["start", "stop", "restart", "status", "keepalive",
                                           "kill-manual", "kill-clear", "activate", "prepare-inbox"])
    # 2026-10-25: Arm A 저장소(data/auto_trade_runtime)는 Drive 콜드 사본 뒤 삭제 — 기본 대상은 v3 native 상주 엔진
    parser.add_argument("--backend", choices=["arm-a", "native"], default="native")
    parser.add_argument("--config", default=DEFAULT_NATIVE_CONFIG, help="native resident TOML (repo root 기준)")
    parser.add_argument("--for", dest="native_for", default="24h",
                        help="native resident 최대 실행 시간 (예: 1h; 기본 24h, unverified initial)")
    parser.add_argument("--report", dest="native_report", help="native runtime_v3/lifecycle/*.json 보고 경로")
    parser.add_argument("--dry-run", action="store_true",
                        help="실제로 기동·종료·operator 기록하지 않고 수행할 절차만 출력")
    parser.add_argument("--grace", type=float, default=DEFAULT_GRACE_SEC,
                        help=f"SIGTERM 후 SIGKILL 까지 유예 초 (기본 {DEFAULT_GRACE_SEC:.0f})")
    parser.add_argument("--log-lines", type=int, default=DEFAULT_LOG_LINES,
                        help=f"status 에서 보여줄 로그 tail 줄수 (기본 {DEFAULT_LOG_LINES})")
    parser.add_argument("--reason", help="native kill-manual/kill-clear 원래 운영자 사유(필수)")
    parser.add_argument("--nonce", help="native operator 원래 멱등키; 같은 내용 재시도에 재사용")
    parser.add_argument("--entries-only", action="store_true",
                        help="native kill-manual만: 신규 증가 차단; 전체 감축 래치 해제 아님")
    parser.add_argument("--activation-request", help="native activate: 원래 PackageActivation JSON 파일")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.action not in NATIVE_OPERATOR_ACTIONS and (args.reason is not None or
                                                      args.nonce is not None or args.entries_only):
        parser.error("operator options apply to native kill-manual/kill-clear only")
    if args.action != "activate" and args.activation_request is not None:
        parser.error("--activation-request applies to native activate only")

    say(f"CRYPTO_PROJECT ops :: {args.target} {args.action}"
        f"{' [dry-run]' if args.dry_run else ''}  (root={ROOT} | python={sys.executable})")
    say("")
    return dispatch(args.target, args.action, args)


if __name__ == "__main__":
    raise SystemExit(main())
