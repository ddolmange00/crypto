"""Kill switch with KillMode enum and disk-persistent frequency deque.

Ported from STOCKBOT_V2/utils/kill_switch.py and adapted for CRYPTO_PROJECT.

State file: data/kill_switch.json
Freq deque:  data/cache/freq_kill_deque.json

mode:
  - 'entry_only' — block new entries only, exits always allowed
  - 'all_block'  — block everything (emergency stop)

Freq-kill: same symbol traded >= N times within M minutes triggers entry_only.
Env overrides:
  CRYPTO_FREQ_KILL_WINDOW_MIN  (default 10)
  CRYPTO_FREQ_KILL_COUNT       (default 5)
"""
from __future__ import annotations

import contextlib
import json
import logging
import os
import threading
from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Optional, Union

from engine.infra.common.atomic_io import atomic_write_json  # R1-4: atomic write SSOT (영속 동작 보존)
from engine.time_utils import iso_now_kst
from config.settings import Settings  # 경로 SSOT (DATA_LAYER_AUDIT §5-B/§5-D)

# 경로 SSOT: 과거 dirname×3 이 engine/ 에서 멈춰 engine/data/ 에 kill/freq state 오기록한 버그(2026-06-21
# ×4 수정) 의 근본 = 모듈별 깊이 하드코딩. canonical Settings.<X>_path 로 수렴해 재발 차단.
# str 유지: 본 모듈 + conftest(_isolate_kill_switch 가 str(tmp) 로 patch) 가 str 경로 전제.
_KILL_PATH = str(Settings.kill_switch_path)
_FREQ_PATH = str(Settings.freq_kill_path)

# W4 L-F (sim-kill-path-global-swap 봉합, deep-review S2 latent_coupling): 백테는 상태경로를
# 격리해야 하는데 과거엔 이 모듈 전역(_KILL_PATH/_FREQ_PATH)을 프로세스-전역으로 치환했다 →
# 같은 프로세스의 *다른* 스레드(라이브 monitor/scan)가 그 시간창 동안 tmp 를 읽어 kill 이 눈멀 수
# 있는 잠재 벡터. 스레드-로컬 override 로 국소화: 격리를 요청한 스레드(백테)만 tmp 를 읽고, override
# 미설정 스레드(라이브)는 항상 모듈 전역(실경로)을 읽는다 — 우회가 아니라 *상태 소스 스코프*만 축소.
# should_block_entry/exit 판정 로직은 불변. 미설정 스레드는 byte-identical(전역 그대로).
_PATH_OVERRIDE = threading.local()


def _kill_path() -> str:
    """현 스레드의 kill 상태 경로 — 스레드-로컬 override 우선, 없으면 모듈 전역(라이브 실경로)."""
    return getattr(_PATH_OVERRIDE, "kill_path", None) or _KILL_PATH


def _freq_path() -> str:
    """현 스레드의 freq-deque 경로 — 스레드-로컬 override 우선, 없으면 모듈 전역."""
    return getattr(_PATH_OVERRIDE, "freq_path", None) or _FREQ_PATH


@contextlib.contextmanager
def isolated_state_paths(kill_path: str, freq_path: str):
    """현재 스레드에서만 kill/freq 상태 경로를 override(백테 격리 전용). 다른 스레드는 불변 —
    전역 스왑과 달리 라이브 스레드가 blind window 없이 실 kill 파일을 계속 읽는다.

    ⚠️ 불변식(safety REFUTE S2, 2026-07-12): 이 컨텍스트는 **백테/연구 스레드 전용** — 라이브
    주문 스레드에서 진입하면 그 스레드가 with-블록 동안 실 kill 파일에 blind 가 된다(정책 3
    위반 벡터). 신규 호출부 추가 = 안전 검수 필수. 또한 백테 run 내부에서 스레드를 스폰하면
    override 가 상속되지 않아 실 경로에 write 누수 — run 은 단일 스레드 유지(스폰 금지)."""
    _prev_kill = getattr(_PATH_OVERRIDE, "kill_path", None)
    _prev_freq = getattr(_PATH_OVERRIDE, "freq_path", None)
    _PATH_OVERRIDE.kill_path = kill_path
    _PATH_OVERRIDE.freq_path = freq_path
    try:
        yield
    finally:
        _PATH_OVERRIDE.kill_path = _prev_kill
        _PATH_OVERRIDE.freq_path = _prev_freq


logger = logging.getLogger(__name__)


class KillMode(str, Enum):
    ENTRY_ONLY = "entry_only"
    ALL_BLOCK = "all_block"

    def __str__(self) -> str:
        return self.value


_DEFAULT_MODE = KillMode.ENTRY_ONLY

_FREQ_LOCK = threading.Lock()
_TRADE_FREQ: deque = deque()
_FREQ_LOADED = False
_FREQ_WINDOW_KEEP_MIN = 30

# IMP-291: 메인 kill state 의 set/compare-and-clear 직렬화용.
# (auto-recover 의 read→check→reset 사이에 다른 thread 가 새 kill 을 세워도
#  fresh kill 을 지우지 않도록 — TOCTOU 방지. set_kill 도 동일 락으로 직렬화.)
_KILL_LOCK = threading.RLock()


def _coerce_mode(raw) -> KillMode:
    if isinstance(raw, KillMode):
        return raw
    try:
        return KillMode(raw)
    except (ValueError, TypeError):
        return _DEFAULT_MODE


def _freq_window_min() -> int:
    try:
        return max(1, int(os.getenv("CRYPTO_FREQ_KILL_WINDOW_MIN", "10")))
    except (TypeError, ValueError):
        return 10


def _freq_count_threshold() -> int:
    try:
        return max(1, int(os.getenv("CRYPTO_FREQ_KILL_COUNT", "5")))
    except (TypeError, ValueError):
        return 5


def _persist_freq_deque() -> None:
    """Atomic write of freq deque to disk. Caller must hold _FREQ_LOCK."""
    try:
        _fp = _freq_path()
        os.makedirs(os.path.dirname(_fp), exist_ok=True)
        payload = [
            {"ts": ts.isoformat(), "symbol": sym, "side": sd}
            for (ts, sym, sd) in _TRADE_FREQ
        ]
        atomic_write_json(_fp, payload, indent=None)  # R1-4 SSOT (compact 보존)
    except Exception as exc:
        logger.debug("freq deque persist failed (ignored): %s", exc)


def _load_freq_deque() -> None:
    """Restore freq deque from disk on first use."""
    global _FREQ_LOADED
    if _FREQ_LOADED:
        return
    _FREQ_LOADED = True
    _fp = _freq_path()
    if not os.path.exists(_fp):
        return
    try:
        with open(_fp, "r", encoding="utf-8") as f:
            entries = json.load(f)
        if not isinstance(entries, list):
            return
        now = datetime.now(timezone.utc)
        cutoff = now - timedelta(minutes=_FREQ_WINDOW_KEEP_MIN)
        restored = 0
        for e in entries:
            try:
                ts = datetime.fromisoformat(e["ts"])
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                if ts < cutoff:
                    continue
                _TRADE_FREQ.append((
                    ts,
                    str(e.get("symbol", "")).upper(),
                    str(e.get("side", "")).upper(),
                ))
                restored += 1
            except Exception:
                continue
        if restored:
            logger.info("freq deque restored — %d entries", restored)
    except Exception as exc:
        logger.debug("freq deque load failed (ignored): %s", exc)


def _reset_freq_state() -> None:
    """Test helper — clears in-memory deque and disk file."""
    global _FREQ_LOADED
    with _FREQ_LOCK:
        _TRADE_FREQ.clear()
        _FREQ_LOADED = True
        try:
            _fp = _freq_path()
            if os.path.exists(_fp):
                os.remove(_fp)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Core state I/O
# ---------------------------------------------------------------------------

def _kill_fail_closed_enabled() -> bool:
    """IMP-361 [S0]: kill 상태 파일 손상 시 진입 fail-closed 여부 (default ON).

    OFF(0/false/no/off)로 명시할 때만 비활성. 미설정/기타값은 ON.
    Rollback: CRYPTO_KILL_FAIL_CLOSED_ENABLED=0.
    """
    raw = os.getenv("CRYPTO_KILL_FAIL_CLOSED_ENABLED")
    if raw is None:
        return True
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _load_kill_data() -> "tuple[Optional[dict], bool]":
    """Read kill state file, distinguishing missing from corrupt.

    Returns (data, read_failed):
      - file missing      → (None, False)  정상 미발동 (kill 없음)
      - read/parse failed → (None, True)   불확실 (파일 존재하나 손상)
      - ok                → (dict, False)
    """
    _kp = _kill_path()
    if not os.path.exists(_kp):
        return None, False
    try:
        with open(_kp, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            return None, True
        return data, False
    except Exception:
        return None, True


def is_kill_active() -> bool:
    # 동작 불변: 파일 미존재 → False, 읽기 실패 → False (fail-open 판정은
    # should_block_entry 에서만 IMP-361 로 처리하여 청산 경로 영향 차단).
    data, _read_failed = _load_kill_data()
    if data is None:
        return False
    return bool(data.get("active", False))


def get_kill_info() -> dict:
    _kp = _kill_path()
    if not os.path.exists(_kp):
        return {"active": False, "reason": "", "ts": "", "mode": _DEFAULT_MODE}
    try:
        with open(_kp, "r", encoding="utf-8") as f:
            data = json.load(f)
        return {
            "active": bool(data.get("active", False)),
            "reason": data.get("reason", ""),
            "ts": data.get("ts", ""),
            "mode": _coerce_mode(data.get("mode")),
        }
    except Exception:
        return {"active": False, "reason": "", "ts": "", "mode": _DEFAULT_MODE}


def get_kill_mode() -> KillMode:
    _kp = _kill_path()
    if not os.path.exists(_kp):
        return _DEFAULT_MODE
    try:
        with open(_kp, "r", encoding="utf-8") as f:
            return _coerce_mode(json.load(f).get("mode"))
    except Exception:
        return _DEFAULT_MODE


def should_block_entry() -> bool:
    """Returns True if new position entries should be blocked.

    IMP-361 [S0]: 파일이 존재하는데 읽기/파싱 실패면 kill 상태 불명 → 진입을
    FAIL-CLOSED (보수적 차단). 기존엔 except→False(fail-OPEN)로 디스크 손상 시 kill
    안전망이 무시되고 진입이 통과했다. 청산(reduce_only)은 should_block_exit 가 별도
    판정하며 read 실패로 막히지 않는다(포지션 갇힘 방지 — IMP-362/363 와 정합).
    복구: set_kill/reset_kill 가 파일을 원자적으로 재기록하므로 /reset 으로 해제 가능.
    Rollback: CRYPTO_KILL_FAIL_CLOSED_ENABLED=0.
    """
    data, read_failed = _load_kill_data()
    if data is not None and bool(data.get("active", False)):
        return True
    if read_failed and _kill_fail_closed_enabled():
        logger.error(
            "kill_switch 상태 읽기 실패 — 진입 FAIL-CLOSED (손상: %s). reset_kill 로 복구 필요.",
            _kill_path(),
        )
        return True
    return False


def should_block_exit() -> bool:
    """Returns True if exits should also be blocked (ALL_BLOCK mode only)."""
    return is_kill_active() and get_kill_mode() == KillMode.ALL_BLOCK


def protective_exit_carveout_enabled() -> bool:
    """F3 (G18 생존갭): ALL_BLOCK 이어도 *보호 SL*(reduce_only=포지션·risk 축소)은 발화시킨다.

    근본: ALL_BLOCK 은 SL/TP 자동청산까지 막아 **포지션을 SL 없이 가둔다** → 급변 시 무방비
    (파산선 사수 위반). reduce_only 는 정의상 *risk 만 줄인다*(증액 불가) — IMP-362/363 이 이미
    같은 이유로 reduce_only 를 equity/symbol 게이트에서 면제. 본 carve-out 은 그 면제를 ALL_BLOCK
    에도 적용: **보호 SL 은 발화·신규진입과 관리(연장/TP/트레일/LLM)는 계속 차단**.

    default ON(생존 우선). =0 이면 기존 blanket block(byte-identical 롤백). codex_required.
    """
    return os.getenv("CRYPTO_ALL_BLOCK_PROTECTIVE_SL_CARVEOUT", "1").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def format_kill_status(short: bool = True) -> str:
    """Human-readable Korean kill switch label. Empty string when inactive."""
    info = get_kill_info()
    if not info.get("active"):
        return ""
    mode = info.get("mode") or _DEFAULT_MODE
    mode_val = mode.value if isinstance(mode, KillMode) else str(mode)
    if short:
        labels = {"entry_only": "진입차단", "all_block": "전면차단"}
    else:
        labels = {
            "entry_only": "신규진입 차단 (청산은 허용)",
            "all_block": "매매 전면 차단 (긴급정지)",
        }
    return labels.get(mode_val, "차단상태불명")


def set_kill(
    active: bool,
    reason: str = "",
    mode: Union[str, KillMode] = "entry_only",
) -> dict:
    """Atomically persist kill switch state to disk."""
    mode_enum = _coerce_mode(mode)
    data = {
        "active": bool(active),
        "reason": str(reason or ""),
        "ts": iso_now_kst(),
        "mode": (mode_enum if active else _DEFAULT_MODE).value,
    }
    with _KILL_LOCK:
        atomic_write_json(_kill_path(), data, indent=2)  # R1-4 SSOT (mkdir+tmp+replace 동일)
    action = "발동" if active else "해제"
    logger.warning("킬스위치 %s — %s (mode=%s)", action, reason or "-", data["mode"])
    return data


def reset_kill(reason: str = "manual reset") -> dict:
    return set_kill(False, reason=reason)


def reset_kill_if_reason(expected_reason: str, new_reason: str = "auto reset") -> bool:
    """IMP-291: 현재 active kill 의 reason 이 expected_reason 과 정확히 일치할 때만 해제.

    auto-recover 의 read→check→reset 을 락 안에서 원자적으로 수행 → 그 사이 다른 thread 가
    새 (non-health) kill 을 세웠다면 reason 이 달라져 해제하지 않는다(fresh kill 보호, TOCTOU 방지).

    Returns: 실제로 해제했으면 True.
    """
    with _KILL_LOCK:
        info = get_kill_info()
        if not info.get("active"):
            return False
        if info.get("reason", "") != expected_reason:
            return False
        set_kill(False, reason=new_reason)
        return True


# ---------------------------------------------------------------------------
# Frequency-based auto kill
# ---------------------------------------------------------------------------

def prune_freq_kill(now: Optional[datetime] = None) -> bool:
    """Prune stale freq entries and auto-disarm if deque empties.

    Call periodically from scheduler to recover from freq-kills even when
    no new trades are attempted.

    Returns True if auto-disarm was executed.
    """
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff = now - timedelta(minutes=_FREQ_WINDOW_KEEP_MIN)
    disarmed = False
    with _FREQ_LOCK:
        if not _FREQ_LOADED:
            _load_freq_deque()
        while _TRADE_FREQ and _TRADE_FREQ[0][0] < cutoff:
            _TRADE_FREQ.popleft()
        if not _TRADE_FREQ:
            try:
                info = get_kill_info()
                if info["active"] and str(info.get("reason", "")).startswith("매매빈도"):
                    set_kill(False, reason="freq_kill cooldown (deque empty after prune)")
                    disarmed = True
            except Exception:
                pass
    return disarmed


def check_freq_kill(symbol: str, side: str, now: Optional[datetime] = None) -> bool:
    """Record a trade attempt and trigger kill if frequency cap is hit.

    Args:
        symbol: e.g. "BTCUSDT"
        side:   "BUY" or "SELL"
        now:    override for testing

    Returns True if kill was just triggered.
    """
    if not symbol:
        return False
    if now is None:
        now = datetime.now(timezone.utc)
    elif now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    window_min = _freq_window_min()
    threshold = _freq_count_threshold()
    sym = symbol.strip().upper()
    side_u = (side or "").strip().upper()
    cutoff_window = now - timedelta(minutes=window_min)
    cutoff_keep = now - timedelta(minutes=_FREQ_WINDOW_KEEP_MIN)

    with _FREQ_LOCK:
        if not _FREQ_LOADED:
            _load_freq_deque()
        while _TRADE_FREQ and _TRADE_FREQ[0][0] < cutoff_keep:
            _TRADE_FREQ.popleft()
        if not _TRADE_FREQ:
            try:
                info = get_kill_info()
                if info["active"] and str(info.get("reason", "")).startswith("매매빈도"):
                    set_kill(False, reason="freq_kill cooldown (deque empty after prune)")
                    logger.info("freq_kill auto-cooldown — disarmed after prune")
            except Exception:
                pass
        _TRADE_FREQ.append((now, sym, side_u))
        count = sum(
            1 for ts, t, _s in _TRADE_FREQ if t == sym and ts >= cutoff_window
        )
        _persist_freq_deque()

    if count >= threshold:
        try:
            set_kill(
                active=True,
                reason=f"매매빈도 cap 도달: {sym} {count}회/{window_min}분",
                mode="entry_only",
            )
        except Exception as exc:
            logger.error("freq_kill set_kill failed: %s", exc)
        return True
    return False


# ---------------------------------------------------------------------------
# Legacy dataclass shim — keeps old KillSwitch() usage working in tests
# ---------------------------------------------------------------------------

@dataclass
class KillSwitch:
    """Backward-compatible in-memory kill switch (tests / simple use cases).

    For production use, prefer the module-level set_kill / is_kill_active functions
    which persist state to disk and survive restarts.
    """
    tripped: bool = False
    reason: Optional[str] = None
    tripped_at: Optional[datetime] = None

    def trip(self, reason: str) -> None:
        self.tripped = True
        self.reason = reason
        self.tripped_at = datetime.now(timezone.utc)

    def reset(self) -> None:
        self.tripped = False
        self.reason = None
        self.tripped_at = None
