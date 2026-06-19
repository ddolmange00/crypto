"""engine/infra/state/singleton_guard.py — 봇 다중 가동 차단.

⭐ 2026-05-24 신설 — 근본 원인 수정: 다중 봇 인스턴스 가동 → trade_log 동시 쓰기 +
broker._positions cache 분리 → orphan/duplicate ledger 사고 (2026-05-24 SOL SHORT 4건
duplicate + orphan 6건 발생) 영구 차단.

작동 방식:
1. 봇 시작 시 lock 파일 점검 — 존재 + PID alive → abort (이미 가동 중)
2. stale lock (프로세스 죽었는데 파일 남음) → 자동 정리 + 진행
3. 정상 시작 → 자신의 PID 기록
4. 종료 시(atexit) → lock 파일 제거

원자성:
- ``os.O_EXCL`` 플래그로 lock 파일 생성 — 다중 인스턴스 race condition 안전
- atexit 등록 + SIGTERM/SIGINT 핸들러 등록 (종료 시 정리)

토글:
- env ``CRYPTO_SINGLETON_GUARD_ENABLED=0`` → 미적용 (테스트용)

검증:
- pgrep -f '[Pp]ython.*bot\\.py' 결과가 PID 매칭 시 정상.
- lock 파일과 ps 결과 불일치 시 stale 정리.
"""
from __future__ import annotations

import atexit
import logging
import os
import signal
import sys
from pathlib import Path
from typing import Optional

logger = logging.getLogger("crypto.engine.infra.state.singleton_guard")


def is_enabled() -> bool:
    raw = os.environ.get("CRYPTO_SINGLETON_GUARD_ENABLED", "1").strip().lower()
    return raw in ("1", "true", "yes", "on")


def lock_path() -> Path:
    raw = os.environ.get(
        "CRYPTO_SINGLETON_LOCK_PATH",
        "/tmp/cryptobot.lock",
    )
    return Path(raw)


def _pid_alive(pid: int) -> bool:
    """주어진 PID 가 살아있는지 확인. os.kill(pid, 0) — 시그널 0 = liveness check."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except (ProcessLookupError, OSError):
        return False


def _read_lock(path: Path) -> Optional[int]:
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8").strip()
        return int(text)
    except (ValueError, OSError):
        return None


def _write_lock_atomic(path: Path, pid: int) -> bool:
    """O_EXCL 플래그로 lock 파일 원자적 생성 — race condition 안전.

    Returns:
        True if 생성 성공, False if 이미 존재 (race lost).
    """
    try:
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(str(path), flags, 0o644)
        try:
            os.write(fd, str(pid).encode("utf-8"))
        finally:
            os.close(fd)
        return True
    except FileExistsError:
        return False
    except OSError as exc:
        logger.warning("[singleton_guard] lock write fail: %s", exc)
        return False


def _release_lock(path: Path, owner_pid: int) -> None:
    """소유 PID 일치 시만 제거 — race 안전."""
    try:
        existing = _read_lock(path)
        if existing == owner_pid:
            path.unlink(missing_ok=True)
    except OSError as exc:
        logger.warning("[singleton_guard] lock release fail: %s", exc)


def acquire_or_exit() -> Optional[Path]:
    """봇 진입점에서 호출. 다중 가동 시 sys.exit(2).

    Returns:
        성공 시 lock_path (호출자가 참조용). 비활성 시 None.
    """
    if not is_enabled():
        logger.info("[singleton_guard] disabled — skipping")
        return None

    path = lock_path()
    my_pid = os.getpid()

    # 1) 기존 lock 점검
    existing_pid = _read_lock(path)
    if existing_pid is not None:
        if existing_pid == my_pid:
            # 같은 프로세스 두 번 진입? — 비정상이지만 OK
            logger.warning("[singleton_guard] self-PID lock found (re-entry?)")
            return path
        if _pid_alive(existing_pid):
            logger.error(
                "❌ [singleton_guard] 봇 이미 가동 중: PID=%d. 중복 가동 차단.\n"
                "   기존 봇 종료: kill %d  또는  bash scripts/restart_bot.sh --force",
                existing_pid, existing_pid,
            )
            sys.exit(2)
        # stale lock — 자동 정리
        logger.warning(
            "[singleton_guard] stale lock 정리 (PID=%d 죽음) → 진행",
            existing_pid,
        )
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    # 2) atomic write
    ok = _write_lock_atomic(path, my_pid)
    if not ok:
        # race 패배 — 다른 인스턴스가 ms 차이로 먼저 잡음
        winner = _read_lock(path)
        logger.error(
            "❌ [singleton_guard] race condition — 다른 봇이 먼저 잡음 PID=%s",
            winner,
        )
        sys.exit(2)

    logger.info("[singleton_guard] lock 획득 PID=%d path=%s", my_pid, path)

    # 3) 종료 시 자동 정리
    atexit.register(_release_lock, path, my_pid)

    # 4) SIGTERM/SIGINT 핸들러 — sys.exit 통해 atexit 발동
    def _sig_handler(signum, _frame):
        logger.info("[singleton_guard] signal %d 수신 → 종료", signum)
        sys.exit(0)

    try:
        signal.signal(signal.SIGTERM, _sig_handler)
        signal.signal(signal.SIGINT, _sig_handler)
    except (ValueError, OSError):
        # 메인 스레드 아닌 경우 signal 등록 X — atexit 로만 충분
        pass

    return path
