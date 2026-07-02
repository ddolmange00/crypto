"""IMP-C2 (2026-05-25) — Live Drawdown Monitor.

라이브 거래 중 *equity peak vs current* 실시간 추적. 임계 초과 시 경고
콜백 또는 kill_switch 활성화 트리거. 기존 ``drawdown_damper`` (연속
손실 기반 사이즈 축소) 와 *직교* 관계 — 보완적 안전망.

핵심 동작:
    - record_equity(equity) 호출 시 peak 갱신 + current_dd 계산
    - DD 10% (default) → warning/deleverage-intent 콜백
    - DD 15% (default) → kill_switch.activate("entry_only")
    - 회복 시 자동 해제 X — 운영자 수동 reset (안전 우선)

bot.py 통합:
    - daemon thread: 60s 주기 broker.cash_balance + unrealized_pnl 합산 → equity
    - 콜백: on_deleverage / on_kill 으로 외부 hook 가능. bot.py 기본
      on_deleverage 는 텔레그램 경고만 보내며 실제 포지션 감축은 하지 않음.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional

logger = logging.getLogger(__name__)


def is_enabled() -> bool:
    """IMP-C2: Live DD monitor 활성. default ON (2026-07-02 도리 집행: 검증완료 기능=ON, OFF=정비용 rollback) — 안전 강화층(DD 추적→디레버리지/kill)."""
    raw = os.getenv("CRYPTO_LIVE_DD_MONITOR_ENABLED", "1")
    return raw.strip().lower() not in ("0", "false", "no", "off", "")


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        v = int(raw)
        return v if v > 0 else default
    except (TypeError, ValueError):
        return default


def get_deleverage_threshold() -> float:
    return _env_float("CRYPTO_LIVE_DD_DELEV_PCT", 0.10)


def get_kill_threshold() -> float:
    return _env_float("CRYPTO_LIVE_DD_KILL_PCT", 0.15)


def get_interval_sec() -> int:
    return _env_int("CRYPTO_LIVE_DD_INTERVAL_SEC", 60)


@dataclass
class DrawdownState:
    """현재 DD 상태 스냅샷."""
    peak: float
    current: float
    dd_pct: float          # (peak - current) / peak  ∈ [0, 1]
    deleverage_triggered: bool = False
    kill_triggered: bool = False
    sample_count: int = 0
    last_update_ts: float = 0.0


class LiveDrawdownMonitor:
    """Equity peak tracker + threshold callbacks. Thread-safe.

    사용 예 (bot.py daemon thread):
        mon = LiveDrawdownMonitor(
            on_deleverage=lambda st: logger.warning("DD %.1f%% → warning", st.dd_pct*100),
            on_kill=lambda st: kill_switch.activate("entry_only", "live_dd_kill"),
        )
        # 매 cycle:
        mon.record_equity(broker.cash_balance + unrealized_total)
    """

    def __init__(
        self,
        *,
        deleverage_threshold: Optional[float] = None,
        kill_threshold: Optional[float] = None,
        on_deleverage: Optional[Callable[[DrawdownState], None]] = None,
        on_kill: Optional[Callable[[DrawdownState], None]] = None,
        initial_peak: Optional[float] = None,
    ) -> None:
        self._delev_threshold = (
            deleverage_threshold if deleverage_threshold is not None
            else get_deleverage_threshold()
        )
        self._kill_threshold = (
            kill_threshold if kill_threshold is not None
            else get_kill_threshold()
        )
        if self._kill_threshold <= self._delev_threshold:
            logger.warning(
                "[live_dd] kill_threshold (%.3f) <= delev_threshold (%.3f) — "
                "kill never reached without delev first",
                self._kill_threshold, self._delev_threshold,
            )
        self._on_deleverage = on_deleverage
        self._on_kill = on_kill
        self._lock = threading.Lock()
        self._peak: Optional[float] = initial_peak if initial_peak and initial_peak > 0 else None
        self._current: Optional[float] = self._peak
        self._dd_pct: float = 0.0
        self._delev_triggered = False
        self._kill_triggered = False
        self._sample_count = 0
        self._last_update_ts = 0.0
        self._history: List[tuple] = []   # (ts, equity) — debug only

    def record_equity(self, equity: float, ts: Optional[float] = None) -> DrawdownState:
        """equity 갱신 + peak 추적 + 임계 검사.

        Returns: 새 DrawdownState (호출자가 모니터링 용도로 사용).
        """
        if equity <= 0:
            return self._snapshot()
        ts = ts if ts is not None else time.time()
        with self._lock:
            if self._peak is None or equity > self._peak:
                self._peak = equity
            self._current = equity
            self._dd_pct = max(0.0, (self._peak - equity) / self._peak) if self._peak > 0 else 0.0
            self._sample_count += 1
            self._last_update_ts = ts
            if len(self._history) >= 100:
                self._history.pop(0)
            self._history.append((ts, equity))
            # 임계 검사 (idempotent: 한번 trigger 후 동일 cycle 재호출 X)
            do_delev = (
                not self._delev_triggered and self._dd_pct >= self._delev_threshold
            )
            do_kill = (
                not self._kill_triggered and self._dd_pct >= self._kill_threshold
            )
            if do_delev:
                self._delev_triggered = True
            if do_kill:
                self._kill_triggered = True
            state = self._snapshot_locked()
        # 콜백은 lock 밖에서 실행 (deadlock 회피)
        if do_delev and self._on_deleverage is not None:
            try:
                self._on_deleverage(state)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[live_dd] on_deleverage failed: %s", exc)
        if do_kill and self._on_kill is not None:
            try:
                self._on_kill(state)
            except Exception as exc:  # noqa: BLE001
                logger.warning("[live_dd] on_kill failed: %s", exc)
        return state

    def reset(self, new_peak: Optional[float] = None) -> None:
        """수동 reset — DD 회복 후 trigger 재활성."""
        with self._lock:
            if new_peak is not None and new_peak > 0:
                self._peak = new_peak
                self._current = new_peak
                self._dd_pct = 0.0
            self._delev_triggered = False
            self._kill_triggered = False

    @property
    def state(self) -> DrawdownState:
        with self._lock:
            return self._snapshot_locked()

    def _snapshot(self) -> DrawdownState:
        with self._lock:
            return self._snapshot_locked()

    def _snapshot_locked(self) -> DrawdownState:
        return DrawdownState(
            peak=self._peak or 0.0,
            current=self._current or 0.0,
            dd_pct=self._dd_pct,
            deleverage_triggered=self._delev_triggered,
            kill_triggered=self._kill_triggered,
            sample_count=self._sample_count,
            last_update_ts=self._last_update_ts,
        )


__all__ = (
    "DrawdownState",
    "LiveDrawdownMonitor",
    "is_enabled",
    "get_deleverage_threshold",
    "get_kill_threshold",
    "get_interval_sec",
)
