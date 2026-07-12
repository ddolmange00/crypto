"""IMP-101 — Orphan position adoption (dynamic SL/TP/persona).

핵심: SL/TP 배수를 컨텍스트(ADX/추세정렬/변동성/tier)에서 동적 산출.
하드코딩된 배수 X — 페르소나 분기 + regime 보정 검증.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Tuple

import pytest

from trade.execute.base import Position, PositionSide
from trade.manage.position_adopter import (
    PERSONA_COUNTER_SCALP,
    PERSONA_SCALP_BURST,
    PERSONA_SCALP_REVERT,
    PERSONA_SWING_TREND,
    adopt_orphan_positions,
    compute_dynamic_levels,
    find_orphan_position_symbols,
    is_apply_enabled,
)


@dataclass
class _Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float = 1000.0


@dataclass
class _Snapshot:
    symbol: str
    mark_price: float
    candles_15m: Tuple[_Candle, ...] = field(default_factory=tuple)
    candles_1h: Tuple[_Candle, ...] = field(default_factory=tuple)


def _candles_trending(n: int, start: float, step: float, range_size: float = 1.0):
    """단조 상승/하락 캔들 — ADX 강한 추세 형성."""
    out = []
    price = start
    for _ in range(n):
        nxt = price + step
        high = max(price, nxt) + range_size / 2
        low = min(price, nxt) - range_size / 2
        out.append(_Candle(
            timestamp=datetime(2026, 5, 24, tzinfo=timezone.utc),
            open=price, high=high, low=low, close=nxt,
        ))
        price = nxt
    return tuple(out)


def _candles_range(n: int, base: float, atr_size: float = 1.0):
    """좌우 진동 → ADX 약함."""
    out = []
    for i in range(n):
        price = base + ((-1) ** i) * 0.1  # 작은 진폭
        high = price + atr_size / 2
        low = price - atr_size / 2
        out.append(_Candle(
            timestamp=datetime(2026, 5, 24, tzinfo=timezone.utc),
            open=price, high=high, low=low, close=price,
        ))
    return tuple(out)


def _make_position(symbol="BTCUSDT", side=PositionSide.LONG, entry=100.0,
                   qty=0.1, leverage=5, stop_loss=None, signal_engine=""):
    return Position(
        symbol=symbol,
        quantity=qty,
        entry_price=entry,
        leverage=leverage,
        side=side,
        stop_loss=stop_loss,
        signal_engine=signal_engine,
    )


# ── 페르소나 분기 ───────────────────────────────────────────

def test_swing_trend_persona_when_adx_strong_and_trend_aligned():
    """ADX 강 + 1h EMA50 정렬 + LONG → SWING_TREND. SL 와이드, TP2 runner."""
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=160.0,
        # 15m 30봉 강한 상승
        candles_15m=_candles_trending(35, start=100, step=2.0, range_size=1.0),
        # 1h 60봉 명확한 상승 (close > EMA50)
        candles_1h=_candles_trending(60, start=50, step=2.0, range_size=1.0),
    )
    pos = _make_position(side=PositionSide.LONG, entry=160.0)
    result = compute_dynamic_levels(pos, snap)
    assert result is not None
    persona, sl, tp1, tp2, atr = result
    assert persona == PERSONA_SWING_TREND
    # SWING_TREND: SL=2.0×ATR (BTC: 보정 없음), TP2=4.0×ATR ×1.10(BTC swing 보너스)
    # 단 vol_bp 보정 작용 가능 — assert는 페르소나 + TP 구조만
    assert tp2 > tp1 > pos.entry_price  # LONG TP 방향
    # TP2가 SCALP_REVERT 의 1.4×ATR 보다 훨씬 큼
    assert (tp2 - pos.entry_price) / atr > 2.0


def test_counter_scalp_persona_when_against_trend():
    """SHORT 인데 1h 상승 추세 → COUNTER_SCALP. 매우 타이트."""
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=160.0,
        candles_15m=_candles_trending(35, start=100, step=2.0, range_size=1.0),
        candles_1h=_candles_trending(60, start=50, step=2.0, range_size=1.0),
    )
    pos = _make_position(side=PositionSide.SHORT, entry=160.0)
    result = compute_dynamic_levels(pos, snap)
    assert result is not None
    persona, sl, tp1, tp2, atr = result
    assert persona == PERSONA_COUNTER_SCALP
    # SHORT: SL 위, TP 아래
    assert sl > pos.entry_price
    assert tp1 < pos.entry_price


def test_scalp_revert_persona_when_low_adx():
    """ADX 낮음 (횡보) → SCALP_REVERT. 빠른 익절."""
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_candles_range(40, base=100.0, atr_size=0.5),
        candles_1h=_candles_range(60, base=100.0, atr_size=0.5),
    )
    pos = _make_position(side=PositionSide.LONG, entry=100.0)
    result = compute_dynamic_levels(pos, snap)
    assert result is not None
    persona, sl, tp1, tp2, atr = result
    assert persona == PERSONA_SCALP_REVERT
    # SCALP_REVERT: TP1=0.7×ATR — small_alt 보정 없음 (BTC)
    assert (tp1 - pos.entry_price) / atr == pytest.approx(0.7, abs=0.05)


# ── Tier 보정 ───────────────────────────────────────────

def test_small_alt_gets_tighter_sl_than_btc():
    """동일 페르소나/조건에서 small-alt는 SL 0.85× 보정."""
    snap_btc = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_candles_range(40, base=100.0, atr_size=0.5),
        candles_1h=_candles_range(60, base=100.0, atr_size=0.5),
    )
    snap_alt = _Snapshot(
        symbol="DOGEUSDT", mark_price=100.0,
        candles_15m=_candles_range(40, base=100.0, atr_size=0.5),
        candles_1h=_candles_range(60, base=100.0, atr_size=0.5),
    )
    pos_btc = _make_position(symbol="BTCUSDT", entry=100.0)
    pos_alt = _make_position(symbol="DOGEUSDT", entry=100.0)

    _, sl_btc, _, _, atr_btc = compute_dynamic_levels(pos_btc, snap_btc)
    _, sl_alt, _, _, atr_alt = compute_dynamic_levels(pos_alt, snap_alt)
    # 동일 ATR/페르소나면 small_alt SL 거리가 더 짧음
    assert (pos_alt.entry_price - sl_alt) < (pos_btc.entry_price - sl_btc)


# ── 안전망 ───────────────────────────────────────────

def test_max_sl_pct_hard_cap():
    """entry 대비 SL 거리가 max_sl_pct(5%) 초과하면 강제 캡."""
    # 매우 큰 ATR 시나리오 (10) → 1.5×10=15 > 5% of entry(100)=5
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_candles_trending(35, start=10, step=3.0, range_size=20.0),
        candles_1h=_candles_range(60, base=100.0, atr_size=0.5),
    )
    pos = _make_position(entry=100.0)
    result = compute_dynamic_levels(pos, snap)
    assert result is not None
    _, sl, _, _, _ = result
    assert sl >= 95.0  # 5% cap → SL >= entry-5


def test_safety_tightens_sl_when_mark_below_atr_sl():
    """LONG 진입 후 mark 가 ATR-SL 아래로 떨어졌으면 mark 직근으로 타이트화."""
    # 변동성 작은 range 캔들, mark만 진입가보다 훨씬 아래
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=80.0,  # entry 100 보다 20 아래
        candles_15m=_candles_range(40, base=100.0, atr_size=1.0),
        candles_1h=_candles_range(60, base=100.0, atr_size=1.0),
    )
    pos = _make_position(entry=100.0)
    result = compute_dynamic_levels(pos, snap)
    _, sl, _, _, _ = result
    # SL이 mark(80) 직근으로 이동 — entry-5%=95 cap이 먼저 적용되어
    # sl ≈ 95 일 수도 있음. mark < sl 분기는 sl을 mark-0.5*ATR 로 만듦
    # 어쨌든 SL은 mark 근처여야 (entry 한참 위는 안 됨)
    assert sl < 96.0


# ── 인수 호출 (full flow) ───────────────────────────────────────────

def test_adopt_writes_persona_into_signal_engine():
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_candles_range(40, base=100.0, atr_size=0.5),
        candles_1h=_candles_range(60, base=100.0, atr_size=0.5),
    )
    pos = _make_position(entry=100.0)
    adopted = adopt_orphan_positions({"BTCUSDT": pos}, {"BTCUSDT": snap}, enabled=True)
    assert adopted == ["BTCUSDT"]
    assert pos.signal_engine.startswith("ADOPTED_")
    assert pos.stop_loss is not None
    assert pos.take_profit_1 is not None
    assert pos.take_profit_2 is not None
    assert pos.initial_stop_loss == pos.stop_loss
    assert pos.opened_at is not None


def test_adopt_skips_already_managed():
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_candles_range(40, base=100.0, atr_size=0.5),
        candles_1h=_candles_range(60, base=100.0, atr_size=0.5),
    )
    pos = _make_position(stop_loss=95.0, signal_engine="TrendPullback")
    adopted = adopt_orphan_positions({"BTCUSDT": pos}, {"BTCUSDT": snap}, enabled=True)
    assert adopted == []
    assert pos.stop_loss == 95.0


def test_adopt_skips_when_context_insufficient():
    # 1h 캔들 0개 → with_trend None → SCALP_BURST 기본 분기로 작동
    # 단 15m 캔들도 부족하면 None 반환
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=tuple(),
        candles_1h=tuple(),
    )
    pos = _make_position()
    adopted = adopt_orphan_positions({"BTCUSDT": pos}, {"BTCUSDT": snap}, enabled=True)
    assert adopted == []
    assert pos.stop_loss is None


def test_disabled_skips_all(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADOPTION_ENABLED", "0")
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_candles_range(40, base=100.0, atr_size=0.5),
        candles_1h=_candles_range(60, base=100.0, atr_size=0.5),
    )
    pos = _make_position()
    adopted = adopt_orphan_positions({"BTCUSDT": pos}, {"BTCUSDT": snap})
    assert adopted == []
    assert pos.stop_loss is None


def test_default_adoption_manages_current_exchange_position(monkeypatch):
    monkeypatch.delenv("CRYPTO_ADOPTION_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_ADOPTION_APPLY", raising=False)
    monkeypatch.delenv("CRYPTO_ADOPTION_CONFIRM", raising=False)
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_candles_range(40, base=100.0, atr_size=0.5),
        candles_1h=_candles_range(60, base=100.0, atr_size=0.5),
    )
    pos = _make_position()
    assert find_orphan_position_symbols({"BTCUSDT": pos}) == ["BTCUSDT"]
    adopted = adopt_orphan_positions({"BTCUSDT": pos}, {"BTCUSDT": snap})
    assert adopted == ["BTCUSDT"]
    assert pos.stop_loss is not None
    assert pos.signal_engine.startswith("ADOPTED_")


def test_env_enabled_without_legacy_apply_still_manages_current_position(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADOPTION_ENABLED", "1")
    monkeypatch.delenv("CRYPTO_ADOPTION_APPLY", raising=False)
    monkeypatch.delenv("CRYPTO_ADOPTION_CONFIRM", raising=False)
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_candles_range(40, base=100.0, atr_size=0.5),
        candles_1h=_candles_range(60, base=100.0, atr_size=0.5),
    )
    pos = _make_position()
    assert is_apply_enabled() is True
    adopted = adopt_orphan_positions({"BTCUSDT": pos}, {"BTCUSDT": snap})
    assert adopted == ["BTCUSDT"]
    assert pos.stop_loss is not None


def test_env_disabled_keeps_position_unmanaged(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADOPTION_ENABLED", "0")
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_candles_range(40, base=100.0, atr_size=0.5),
        candles_1h=_candles_range(60, base=100.0, atr_size=0.5),
    )
    pos = _make_position()
    assert is_apply_enabled() is False
    adopted = adopt_orphan_positions({"BTCUSDT": pos}, {"BTCUSDT": snap})
    assert adopted == []
    assert pos.stop_loss is None


def test_legacy_apply_confirmation_vars_do_not_gate_current_position_adoption(monkeypatch):
    monkeypatch.setenv("CRYPTO_ADOPTION_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_ADOPTION_APPLY", "0")
    monkeypatch.setenv("CRYPTO_ADOPTION_CONFIRM", "not-used-for-current-position")
    assert is_apply_enabled() is True
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_candles_range(40, base=100.0, atr_size=0.5),
        candles_1h=_candles_range(60, base=100.0, atr_size=0.5),
    )
    pos = _make_position()
    adopted = adopt_orphan_positions({"BTCUSDT": pos}, {"BTCUSDT": snap})
    assert adopted == ["BTCUSDT"]
    assert pos.stop_loss is not None


def test_with_trend_none_falls_back_to_scalp_burst():
    """1h 캔들 부족 → with_trend=None → SCALP_BURST 기본 분기."""
    snap = _Snapshot(
        symbol="BTCUSDT", mark_price=100.0,
        candles_15m=_candles_trending(35, start=80, step=1.0, range_size=1.0),
        candles_1h=tuple(),  # 1h 없음
    )
    pos = _make_position(entry=100.0)
    result = compute_dynamic_levels(pos, snap)
    assert result is not None
    persona, _, _, _, _ = result
    # ADX 강할 수도 있지만 with_trend None → SWING_TREND 진입 불가 → BURST/REVERT
    assert persona in (PERSONA_SCALP_BURST, PERSONA_SCALP_REVERT)


# ── W5-S6b #3 (adoption-TOCTOU): scan adopt 순회가 broker._position_guard 스냅샷 하 수행 ──

def test_scan_adoption_runs_under_position_guard(monkeypatch):
    """find→adopt→find 전 구간이 _position_guard 보유 상태에서 수행되는지 pin."""
    import contextlib
    from bot_app.scan import _find_and_adopt_orphans_locked

    class _GuardSpyBroker:
        def __init__(self, positions):
            self._positions = positions
            self.guard_held = False
            self.guard_entered = 0

        @contextlib.contextmanager
        def _position_guard(self):
            self.guard_held = True
            self.guard_entered += 1
            try:
                yield
            finally:
                self.guard_held = False

        @property
        def positions(self):
            return dict(self._positions)

    pos = _make_position(stop_loss=None, signal_engine="")
    broker = _GuardSpyBroker({"BTCUSDT": pos})
    seen_under_guard = []

    import trade.manage.position_adopter as _pa
    real_find = _pa.find_orphan_position_symbols
    real_adopt = _pa.adopt_orphan_positions

    def _spy_find(positions):
        seen_under_guard.append(broker.guard_held)
        return real_find(positions)

    def _spy_adopt(positions, snaps, **kw):
        seen_under_guard.append(broker.guard_held)
        return real_adopt(positions, snaps, **kw)

    monkeypatch.setattr(_pa, "find_orphan_position_symbols", _spy_find)
    monkeypatch.setattr(_pa, "adopt_orphan_positions", _spy_adopt)

    unmanaged, adopted, remaining, attempted = _find_and_adopt_orphans_locked(broker, {})
    assert attempted is True
    assert unmanaged == ["BTCUSDT"]
    assert adopted == []                # snapshot 없음 → defer
    assert remaining == ["BTCUSDT"]
    assert broker.guard_entered == 1    # 단일 스냅샷(락 1회) — find↔adopt 사이 TOCTOU 창 없음
    assert seen_under_guard == [True, True, True]   # find, adopt, find 전부 guard 하
    assert broker.guard_held is False   # 종료 후 해제


def test_scan_adoption_survives_concurrent_del(monkeypatch):
    """동시 del 경합 시뮬 — guard(RLock) 직렬화로 'dict changed size' 크래시 없이 완주."""
    import threading
    import contextlib
    from bot_app.scan import _find_and_adopt_orphans_locked

    lock = threading.RLock()

    class _RaceBroker:
        def __init__(self, positions):
            self._positions = positions

        @contextlib.contextmanager
        def _position_guard(self):
            with lock:
                yield

        @property
        def positions(self):
            with lock:
                return dict(self._positions)

    positions = {
        f"SYM{i}USDT": _make_position(symbol=f"SYM{i}USDT", stop_loss=None)
        for i in range(20)
    }
    broker = _RaceBroker(positions)

    stop = threading.Event()
    errors = []

    def _mutator():
        i = 0
        while not stop.is_set():
            i += 1
            try:
                with broker._position_guard():
                    key = f"MUT{i}USDT"
                    broker._positions[key] = _make_position(symbol=key, stop_loss=None)
                    broker._positions.pop(key, None)
            except Exception as exc:  # noqa: BLE001
                errors.append(exc)
                return

    t = threading.Thread(target=_mutator, daemon=True)
    t.start()
    try:
        for _ in range(50):
            _find_and_adopt_orphans_locked(broker, {})  # snapshot 없음 → 순회만(defer)
    finally:
        stop.set()
        t.join(timeout=5)
    assert errors == []


def test_scan_adoption_guardless_broker_fallback():
    """_position_guard 미보유 브로커(테스트 더블) → nullcontext 기존 무락 경로(거동 불변)."""
    from bot_app.scan import _find_and_adopt_orphans_locked

    class _Plain:
        def __init__(self, positions):
            self._positions = positions

        @property
        def positions(self):
            return dict(self._positions)

    pos = _make_position(stop_loss=None)
    broker = _Plain({"BTCUSDT": pos})
    unmanaged, adopted, remaining, attempted = _find_and_adopt_orphans_locked(broker, {})
    assert attempted is True and unmanaged == ["BTCUSDT"] and remaining == ["BTCUSDT"]


def test_scan_adoption_disabled_blocks_without_adopt(monkeypatch):
    """adoption disabled + orphan 존재 → adopt 미시도(attempted=False) — 호출부 진입차단 계약."""
    from bot_app.scan import _find_and_adopt_orphans_locked

    monkeypatch.setenv("CRYPTO_ADOPTION_ENABLED", "0")

    class _Plain:
        def __init__(self, positions):
            self._positions = positions

        @property
        def positions(self):
            return dict(self._positions)

    pos = _make_position(stop_loss=None)
    broker = _Plain({"BTCUSDT": pos})
    unmanaged, adopted, remaining, attempted = _find_and_adopt_orphans_locked(broker, {})
    assert attempted is False and adopted == [] and remaining == ["BTCUSDT"]
    assert pos.stop_loss is None  # 미시도 확인
