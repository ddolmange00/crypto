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

import json
import logging
import os
import threading
import time
from dataclasses import dataclass
from typing import Callable, List, Optional

from engine.infra.common.atomic_io import atomic_write_json  # R1-4 atomic write SSOT

logger = logging.getLogger(__name__)


def _load_peak(path: str) -> Optional[float]:
    """디스크에서 equity peak 복원. 부재/손상 → None(fail-safe 재초기화).

    재시작 유실(A-3 in-memory) 해소용. 손상 파일은 조용히 무시하고 새 peak 로 재출발한다.
    """
    try:
        if not os.path.exists(path):
            return None
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        peak = float(data.get("peak"))
        return peak if peak > 0 else None
    except Exception as exc:  # noqa: BLE001 — 손상 파일 → fail-safe 재초기화
        logger.warning("[live_dd] peak load failed (fail-safe reinit): %s", exc)
        return None


def _save_peak(path: str, peak: float) -> None:
    """equity peak 를 atomic write 로 디스크 영속. 실패는 debug 무시(다음 갱신 시 재시도)."""
    try:
        atomic_write_json(path, {"peak": float(peak), "ts": time.time()}, indent=None)
    except Exception as exc:  # noqa: BLE001 — 영속 실패는 런타임 추적을 막지 않음
        logger.debug("[live_dd] peak persist failed (ignored): %s", exc)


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


def get_peak_sanity_max() -> float:
    """disk peak plausibility 상한 — disk peak 대비 현재 initial equity 의 함의 DD 허용 최대(fraction).

    초과 시 disk peak 폐기 + initial equity 재초기화(lead 판정 2026-07-07): demo 잔고 리셋과
    stale peak 이 충돌하면 기동 직후 허위 dd(→ 허위 entry_only kill)가 발생하므로 사전 차단.
    실제 대형 DD ≥ kill 문턱(15%)은 kill_switch 자체가 디스크 영속(fail-CLOSED)이라 보호 유실 없음.
    """
    return _env_float("CRYPTO_DD_PEAK_SANITY_MAX", 0.25)


@dataclass
class DrawdownState:
    """현재 DD 상태 스냅샷.

    ⚠️ ``dd_pct`` 단위 = **소수 fraction** (0.10 = 10% drawdown — 퍼센트 값 아님).
    taper env(CRYPTO_DD_TAPER_START/FULL)·kill 임계(CRYPTO_LIVE_DD_*_PCT)와 동일 단위.
    """
    peak: float
    current: float
    dd_pct: float          # (peak - current) / peak  ∈ [0, 1] — fraction (0.10=10%), % 아님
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
        persist_path: Optional[str] = None,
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
        # 디스크 영속 peak(선택 — persist_path 주입 시에만). 재시작 유실 해소(A-3 → 6.4 P3-⑤ 배선).
        # 순수 단위 테스트는 persist_path 없이 생성 → 디스크 무관(기존 거동 보존).
        self._persist_path: Optional[str] = str(persist_path) if persist_path else None
        _disk_peak = _load_peak(self._persist_path) if self._persist_path else None
        _init_peak = initial_peak if initial_peak and initial_peak > 0 else None
        # implausibility 가드 (lead 판정 2026-07-07): disk peak 대비 현재 equity 의 함의 DD 가
        # sanity 상한(기본 0.25) 초과 → stale peak(demo 잔고 리셋 등)로 판정, disk peak 폐기 후
        # initial equity 재초기화. 허위 dd → 기동 직후 허위 entry_only kill 방지.
        # 실제 대형 DD ≥15% 는 kill_switch 가 디스크 영속(fail-CLOSED)이라 보호 유실 없음.
        if _disk_peak is not None and _init_peak is not None and _disk_peak > 0:
            _implied_dd = (_disk_peak - _init_peak) / _disk_peak
            if _implied_dd > get_peak_sanity_max():
                logger.info(
                    "[live_dd] disk peak %.2f implies DD %.1f%% vs initial equity %.2f "
                    "(> sanity max %.1f%%) — stale peak 폐기, initial equity 로 재초기화",
                    _disk_peak, _implied_dd * 100, _init_peak,
                    get_peak_sanity_max() * 100,
                )
                _disk_peak = None
                # 디스크의 stale peak 도 즉시 덮어써 재기동마다 가드 재발동 방지(상태 정합).
                if self._persist_path:
                    _save_peak(self._persist_path, _init_peak)
        # 디스크 peak vs 현재(초기) equity 중 max — 보수적으로 높은 쪽을 peak 으로 채택.
        _candidates = [p for p in (_disk_peak, _init_peak) if p is not None and p > 0]
        self._peak: Optional[float] = max(_candidates) if _candidates else None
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
            peak_advanced = False
            if self._peak is None or equity > self._peak:
                self._peak = equity
                peak_advanced = True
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
        # peak 영속·콜백은 lock 밖에서 실행 (IO/deadlock 회피). peak 갱신 시에만 디스크 write.
        if peak_advanced and self._persist_path:
            _save_peak(self._persist_path, state.peak)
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
        persist_peak: Optional[float] = None
        with self._lock:
            if new_peak is not None and new_peak > 0:
                self._peak = new_peak
                self._current = new_peak
                self._dd_pct = 0.0
                persist_peak = new_peak
            self._delev_triggered = False
            self._kill_triggered = False
        if persist_peak is not None and self._persist_path:
            _save_peak(self._persist_path, persist_peak)

    def current_dd_pct(self) -> Optional[float]:
        """현재 drawdown 비율(thread-safe). peak 미형성 → None(fail-open — 사이징 taper 무감쇠).

        ⚠️ 반환 단위 = **소수 fraction** (0.10 = 10% drawdown — 퍼센트 값 아님).
        taper env(CRYPTO_DD_TAPER_START/FULL)와 동일 단위 — 소비자가 ×100/÷100 변환하면 20배 오독.
        사이징 taper(drawdown_damper.get_dd_factor) 소비용 getter. 절대 사이즈를 늘리지 않는다.
        """
        with self._lock:
            if self._peak is None or self._peak <= 0:
                return None
            return self._dd_pct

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


# ── active-monitor registry (사이징 taper 브리지) ──────────────────────
# executor 의 사이즈 배수 사슬은 monitor 인스턴스를 직접 참조하지 않는다(생성 시점 상이).
# bot.py 가 monitor 생성 시 register → executor 는 get_current_dd_pct() 로 현재 dd 를 읽는다.
# 미등록/미가동/peak 미형성 → None(fail-open, 감쇠 없음).
_active_monitor: Optional["LiveDrawdownMonitor"] = None
_active_monitor_lock = threading.Lock()


def register_active_monitor(monitor: Optional["LiveDrawdownMonitor"]) -> None:
    """활성 LiveDrawdownMonitor 등록(bot.py 부팅 시). None → 등록 해제."""
    global _active_monitor
    with _active_monitor_lock:
        _active_monitor = monitor


def get_current_dd_pct() -> Optional[float]:
    """등록된 활성 monitor 의 현재 dd_pct. 미등록/미가동/peak 미형성 → None(fail-open).

    사이징 taper 소비용 thread-safe 브리지. 사이즈를 늘리는 데 쓰이지 않는다.
    """
    with _active_monitor_lock:
        mon = _active_monitor
    if mon is None:
        return None
    return mon.current_dd_pct()


__all__ = (
    "DrawdownState",
    "LiveDrawdownMonitor",
    "is_enabled",
    "get_deleverage_threshold",
    "get_kill_threshold",
    "get_interval_sec",
    "get_peak_sanity_max",
    "register_active_monitor",
    "get_current_dd_pct",
)
