"""engine/infra/state/singleton_guard.py — 봇 다중 가동 차단 (flock 기반).

⭐ 2026-05-24 신설 — 근본 원인 수정: 다중 봇 인스턴스 가동 → trade_log 동시 쓰기 +
broker._positions cache 분리 → orphan/duplicate ledger 사고 (2026-05-24 SOL SHORT 4건
duplicate + orphan 6건 발생) 영구 차단.

⭐ 2026-06-22 재설계 (미러 스윕 #17 · Codex thread 019eecc7 = S1) — 기존 O_EXCL + stale-detect +
unlink 패턴은 **stale-simultaneous TOCTOU race** 를 보유했다: 두 봇 A·B 가 같은 stale lock(죽은
PID)을 읽고 각자 ``path.unlink()`` 후 ``O_EXCL`` 생성을 경쟁 → A 가 fresh lock 생성 직후 B 의
늦은 unlink 가 **A 의 fresh lock 을 지워** 둘 다 O_EXCL 성공 → 더블인스턴스(2026-05-24 사고 재현).
→ **fcntl.flock(LOCK_EX | LOCK_NB)** 로 전환한다. advisory 락은 fd(open file description)에 묶여
프로세스 사망(정상 종료·SIGKILL 둘 다) 시 **OS 가 자동 해제**하므로 stale 정리·unlink 자체가
불필요해지고 TOCTOU 가 원천 소멸한다. (Richard Maw "Nobody does pidfiles right" /
pullback_queue·maker_order_registry 의 fcntl.flock 패턴과 동일.)

작동 방식:
1. lock 파일 ``open(O_CREAT)`` — fd 확보 (truncate 안 함: 잡기 전 홀더 PID 클로버 방지).
2. ``flock(LOCK_EX | LOCK_NB)`` 시도 — 실패(BlockingIOError) = 다른 인스턴스 가동 중 → ``sys.exit(2)``.
3. 성공 → 자신의 PID 기록(진단용), **fd 를 프로세스 생존 동안 모듈 전역에 보관**(fd 닫히면 락 해제).
4. 종료(atexit / SIGTERM / SIGINT) → flock 해제 + fd close. **lock 파일은 unlink 하지 않는다**
   — unlink↔flock 사이의 race(파일을 지운 뒤 새 프로세스가 새 inode 를 만들어 락) 가 또 다른
   더블인스턴스 경로이기 때문. 안정 inode 를 rendezvous 로 유지하면 다음 기동이 같은 inode 를 re-lock.

토글:
- env ``CRYPTO_SINGLETON_GUARD_ENABLED=0`` → 미적용 (테스트용).
- env ``CRYPTO_SINGLETON_LOCK_PATH`` → lock 파일 경로 (default ``~/.cryptobot/singleton.lock``).

기본 경로 (2026-06-22, Codex thread 019eeebc S0/S1 보완):
- world-writable ``/tmp`` 회피 → 유저 홈 하위 ``~/.cryptobot/``(0700, 유저소유). 이유:
  ① /tmp-cleaner 가 장기보유 lock 을 reap(>3일 idle) → 재기동이 새 inode 를 락 → 더블인스턴스,
  ② /tmp 의 심볼릭링크/외부소유 파일로 ftruncate 클로버·false-lockout. 유저 홈 0700 은 셋 다 차단.
  HOME 미해석 시 repo ``data/state`` 폴백(둘 다 비-/tmp·로컬 FS).
- 머신-글로벌(유저 1 홈) → per-account 싱글톤 의미 유지(per-checkout 보다 안전).
- open 은 ``O_NOFOLLOW`` + 정규파일(``S_ISREG``) 강제 — env 로 /tmp 를 다시 지정해도 심링크/특수파일 차단.

caveat:
- flock 은 **로컬 FS**에서 신뢰. 구 커널 NFS·일부 네트워크 FS 는 미보장 — lock 경로는 로컬 유지.
- 비-POSIX(``fcntl`` 부재)에선 guard 가 no-op(경고 로깅) — 본 봇은 POSIX(macOS/Linux) 전용.
- 기본 경로가 **유저 홈** 이라 싱글톤 범위 = "유저 1명". 서로 다른 OS 유저가 같은 testnet 계정으로
  동시에 봇을 돌리면 홈이 달라 각자 acquire 한다(Codex 019eeebc S2). 이 배포는 단일 유저(``ljm``)
  전용이라 무관 — 멀티유저가 필요하면 ``CRYPTO_SINGLETON_LOCK_PATH`` 로 공유 보호 경로를 지정한다.
- ``restart_bot.sh --force`` 는 ``pkill`` 로 기존 프로세스를 종료(→ OS 가 flock 자동해제) 후 재기동하므로
  flock 과 호환된다(lock 파일을 ``rm`` 하지 않음).
"""
from __future__ import annotations
from config.settings import PROJECT_ROOT  # 경로 SSOT (DATA_LAYER_AUDIT §5-B): parents[3] → canonical

import atexit
import logging
import os
import signal
import stat
import sys
from pathlib import Path
from typing import Optional

try:
    import fcntl  # POSIX advisory file lock (pullback_queue / maker_order_registry 와 동일 패턴)
    _HAS_FCNTL = True
except ImportError:  # pragma: no cover - non-POSIX (봇은 POSIX 전용)
    _HAS_FCNTL = False

logger = logging.getLogger("crypto.engine.infra.state.singleton_guard")

# 모듈 전역: 획득한 lock fd 를 프로세스 생존 동안 보관한다. fd 가 닫히면 flock 이 해제되므로
# 반드시 전역에 살려둔다(지역 변수면 GC → 조기 해제 → 더블인스턴스). 재진입 idempotent 가드도 겸한다.
_LOCK_FD: Optional[int] = None
_LOCK_PATH_HELD: Optional[Path] = None


def is_enabled() -> bool:
    raw = os.environ.get("CRYPTO_SINGLETON_GUARD_ENABLED", "1").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _default_lock_path() -> Path:
    """기본 lock 경로 — 머신-글로벌(유저 홈) · 유저소유 0700 · tmp-cleaner 비대상.

    world-writable /tmp 회피(Codex 019eeebc S0/S1): tmp-cleaner reap → 새 inode 더블인스턴스,
    심링크/외부소유 클로버·false-lockout 을 모두 차단. HOME 미해석 시 repo data/state 폴백.
    """
    try:
        base = Path.home() / ".cryptobot"
    except RuntimeError:  # pragma: no cover - HOME 미해석(희소)
        base = PROJECT_ROOT / "data" / "state"
    return base / "singleton.lock"


def lock_path() -> Path:
    raw = os.environ.get("CRYPTO_SINGLETON_LOCK_PATH")
    if raw:
        return Path(raw)
    return _default_lock_path()


def _harden_lock_dir(parent: Path) -> None:
    """lock 부모 디렉터리가 group/world-writable 면 0700 으로 조임(외부 unlink/replace 벡터 축소).

    이미 존재하던 디렉터리는 ``mkdir(mode=0o700)`` 가 권한을 안 바꾸므로 보강한다(Codex 019eeebc S2).
    실패(타유저 소유 등)는 **경고만** — flock 자체가 핵심 보장이므로 fail-closed 하지 않는다(false lockout 회피).
    """
    try:
        mode = parent.stat().st_mode
    except OSError:
        return
    if mode & (stat.S_IWGRP | stat.S_IWOTH):
        try:
            os.chmod(parent, 0o700)
            logger.warning(
                "[singleton_guard] lock 디렉터리 %s 가 group/world-writable → 0700 으로 조정", parent
            )
        except OSError as exc:
            logger.warning(
                "[singleton_guard] lock 디렉터리 %s 가 group/world-writable 이나 chmod 실패: %s "
                "— 외부 unlink/replace 위험, 경로 권한 점검 권장", parent, exc,
            )


def _read_lock(path: Path) -> Optional[int]:
    """lock 파일에 기록된 PID 읽기 — **진단용**(어느 PID 가 잡고 있나 메시지). 락 판정은 flock 이 한다.

    파일이 없거나 / 홀더가 아직 PID 미기록 / 손상이면 None.
    """
    if not path.exists():
        return None
    try:
        text = path.read_text(encoding="utf-8").strip()
        return int(text)
    except (ValueError, OSError):
        return None


def _release_locked_fd() -> None:
    """atexit / 시그널 종료 시 flock 해제 + fd close. **unlink 하지 않는다**(flock↔unlink race 방지).

    OS 가 프로세스 사망 시 flock 을 자동 해제하므로 이 정리는 정상 종료의 명시적 클린업일 뿐이다
    (비정상 종료에도 안전). 이미 해제됐거나 fd 가 닫혔으면 no-op.
    """
    global _LOCK_FD
    fd = _LOCK_FD
    _LOCK_FD = None
    if fd is None:
        return
    try:
        if _HAS_FCNTL:
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        os.close(fd)
    except OSError:
        pass


def acquire_or_exit() -> Optional[Path]:
    """봇 진입점에서 호출. 다른 인스턴스가 가동 중이면 ``sys.exit(2)``.

    Returns:
        성공 시 lock_path (호출자 참조용). 비활성 시 None.
    """
    global _LOCK_FD, _LOCK_PATH_HELD

    if not is_enabled():
        logger.info("[singleton_guard] disabled — skipping")
        return None

    # 같은 프로세스 재진입 — 이미 보유 중이면 idempotent 반환.
    # (같은 프로세스가 다른 fd 로 같은 파일을 flock 하면 LOCK_NB 가 거부되므로 자가차단을 회피한다.)
    if _LOCK_FD is not None:
        logger.warning("[singleton_guard] already held in this process (re-entry)")
        return _LOCK_PATH_HELD

    path = lock_path()
    my_pid = os.getpid()

    if not _HAS_FCNTL:  # pragma: no cover - non-POSIX (봇은 POSIX 전용)
        logger.warning(
            "[singleton_guard] fcntl 미가용(non-POSIX) — guard no-op. 더블인스턴스 미보장."
        )
        return path

    # 1) lock 파일 open (truncate 안 함 — 락 잡기 전 홀더 PID 를 클로버하지 않음).
    #    O_NOFOLLOW: 최종 경로가 심볼릭링크면 거부(/tmp 심링크로 임의 파일 ftruncate 클로버 차단).
    #    부모 디렉터리는 0700(유저소유) — world-writable /tmp 회피와 정합. mode 0600(world 비공개).
    try:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        _harden_lock_dir(path.parent)  # 기존 디렉터리가 group/world-writable 면 0700 으로 조임
        flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(str(path), flags, 0o600)
    except OSError as exc:
        # lock 파일조차 못 열면(심링크·권한·외부소유) singleton 보장 불가 → fail-closed.
        logger.error("❌ [singleton_guard] lock 파일 open 실패: %s — 기동 중단", exc)
        sys.exit(2)

    # 1b) 정규 파일만 허용 — fifo/소켓/디바이스가 경로에 놓이면 거부(O_NOFOLLOW 가 못 잡는 유형).
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            logger.error("❌ [singleton_guard] lock 경로가 정규 파일이 아님 — 기동 중단")
            os.close(fd)
            sys.exit(2)
    except OSError as exc:
        logger.error("❌ [singleton_guard] lock fstat 실패: %s — 기동 중단", exc)
        os.close(fd)
        sys.exit(2)

    # 2) 비차단 배타 락. 예외 분류:
    #    - InterruptedError(EINTR): 시그널 인터럽트 → 재시도(아래). CPython 의 fcntl.flock EINTR
    #      자동재시도 보장이 버전·문서상 불명확(Codex 019eeebc S1)하므로 contention 으로 오인하지
    #      않도록 명시 재시도한다(C층이 이미 재시도하면 이 분기는 도달조차 안 함 = 무해).
    #    - BlockingIOError(EAGAIN/EWOULDBLOCK): 다른 인스턴스 보유 → 차단(sys.exit 2).
    #    - 그 외 OSError(ENOLCK/EOPNOTSUPP 등 = 락 미지원·자원부족): contention 아님 → errno 구분 로깅 후 fail-closed.
    _locked = False
    for _attempt in range(5):
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            _locked = True
            break
        except InterruptedError:
            continue  # EINTR — 시그널 인터럽트, 재시도
        except BlockingIOError:
            holder = _read_lock(path)  # 진단용(홀더가 아직 PID 미기록이면 None)
            logger.error(
                "❌ [singleton_guard] 봇 이미 가동 중: PID=%s. 중복 가동 차단.\n"
                "   기존 봇 종료: kill %s  또는  bash scripts/restart_bot.sh --force",
                holder, holder if holder is not None else "<pid>",
            )
            try:
                os.close(fd)
            except OSError:
                pass
            sys.exit(2)
        except OSError as exc:
            # ENOLCK/EOPNOTSUPP 등 — 이 FS 에서 flock 미지원/자원부족. contention 으로 오인하지 않는다.
            logger.error(
                "❌ [singleton_guard] flock 실패(errno=%s): %s — lock FS 가 flock 미지원? "
                "CRYPTO_SINGLETON_LOCK_PATH 를 로컬 FS 로 지정. 기동 중단(fail-closed).",
                getattr(exc, "errno", None), exc,
            )
            try:
                os.close(fd)
            except OSError:
                pass
            sys.exit(2)
    if not _locked:
        # 연속 EINTR 5회 — 비정상(시그널 폭주 등) → fail-closed.
        logger.error("❌ [singleton_guard] flock EINTR 반복(5회) — 기동 중단(fail-closed).")
        try:
            os.close(fd)
        except OSError:
            pass
        sys.exit(2)

    # 3) 락 획득 — PID 기록(진단용) + fd 전역 보관(프로세스 생존 동안 락 유지)
    try:
        os.ftruncate(fd, 0)
        os.write(fd, f"{my_pid}\n".encode("utf-8"))
    except OSError as exc:
        # PID 기록 실패는 진단 정보 손실일 뿐 — 락 자체는 보유 중이므로 진행한다.
        logger.warning("[singleton_guard] PID 기록 실패(락은 보유): %s", exc)

    _LOCK_FD = fd
    _LOCK_PATH_HELD = path
    logger.info("[singleton_guard] lock 획득 PID=%d path=%s", my_pid, path)

    # 4) 종료 시 명시적 해제(OS 자동해제와 별개로 정상종료 클린업 — unlink 안 함)
    atexit.register(_release_locked_fd)

    # 5) SIGTERM/SIGINT 핸들러 — sys.exit 통해 atexit 발동(클린 해제 + 로깅)
    def _sig_handler(signum, _frame):
        logger.info("[singleton_guard] signal %d 수신 → 종료", signum)
        sys.exit(0)

    try:
        signal.signal(signal.SIGTERM, _sig_handler)
        signal.signal(signal.SIGINT, _sig_handler)
    except (ValueError, OSError):
        # 메인 스레드 아닌 경우 signal 등록 X — atexit + OS 자동해제로 충분
        pass

    return path
