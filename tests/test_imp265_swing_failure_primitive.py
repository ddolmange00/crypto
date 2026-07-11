"""Step 2 심화 배치5 — swing-failure primitive (HTFSwingFailure) + 死 RSI 필터 제거 tests."""
from __future__ import annotations

from trade.strategy.engines.setup_primitives import swing_failure_conditions
from engine.decide.signal.engine_profile import (
    extract_condition_evidence,
    get_profile,
    weighted_condition_strength,
)
from engine.execute.execution.setup_quality_gate import has_verified_profile
from trade.strategy.engines.trend_pullback import TradeSignal


def test_htf_emit_wiring_present():
    """HTFSwingFailure 의 SHORT/LONG 두 분기가 모두 setup_conditions 를 emit 하는지."""
    raw = open("trade/strategy/engines/htf_swing_failure_signal.py", "rb").read()
    assert raw.count(b"setup_conditions=_setup_cond") == 2  # SHORT + LONG
    assert raw.count(
        b"from trade.strategy.engines.setup_primitives import swing_failure_conditions"
    ) == 2


def test_swing_failure_strong_short():
    out = swing_failure_conditions(penetration=10, reversal_close=10, atr=10, rsi=65, side="short")
    assert out["swing_penetration"] == 1.0
    assert out["reversal_close_strength"] == 1.0
    assert abs(out["rsi_reversal_room"] - 1.0) < 1e-9  # (65-50)/15


def test_swing_failure_long_reversal_rsi_sign():
    # reversal long → 과매도(낮은 RSI)에서 여지 큼 (generic 과 반대 부호)
    out = swing_failure_conditions(penetration=5, reversal_close=5, atr=10, rsi=35, side="long")
    assert out["swing_penetration"] == 0.5
    assert abs(out["rsi_reversal_room"] - 1.0) < 1e-9  # (50-35)/15
    # RSI 50 (중립) → reversal room 0
    out2 = swing_failure_conditions(penetration=5, reversal_close=5, atr=10, rsi=50, side="long")
    assert out2["rsi_reversal_room"] == 0.0


def test_swing_failure_edge_safe():
    out = swing_failure_conditions(penetration=5, reversal_close=5, atr=0, rsi=50, side="short")
    assert out["swing_penetration"] == 0.0
    assert out["reversal_close_strength"] == 0.0
    # 음수 penetration 방어
    out2 = swing_failure_conditions(penetration=-3, reversal_close=-3, atr=10, rsi=60, side="short")
    assert out2["swing_penetration"] == 0.0
    assert out2["reversal_close_strength"] == 0.0
    assert all(0.0 <= v <= 1.0 for v in {**out, **out2}.values())


def test_htf_profile_registered_and_verified():
    p = get_profile("HTFSwingFailure")
    assert p.name == "HTFSwingFailure"
    assert set(p.key_conditions) == {
        "swing_penetration", "reversal_close_strength", "rsi_reversal_room"
    }
    assert has_verified_profile("HTFSwingFailure") is True


def test_htf_emitted_priority_and_neutral_fallback():
    conds = {"swing_penetration": 1.0, "reversal_close_strength": 0.8, "rsi_reversal_room": 0.6}
    sig = TradeSignal(
        symbol="BTCUSDT", side="short", entry_price=100.0, stop_loss=101.0,
        take_profit_1=98.0, take_profit_2=96.0, reason="x",
        engine_name="HTFSwingFailure", setup_conditions=conds,
    )
    ev = extract_condition_evidence("HTFSwingFailure", None, sig)
    assert ev == conds
    assert abs(weighted_condition_strength("HTFSwingFailure", ev) - (2.4 / 3)) < 1e-3
    # emit 없음 → 빈 evidence → 중립
    sig2 = TradeSignal(
        symbol="BTCUSDT", side="short", entry_price=100.0, stop_loss=101.0,
        take_profit_1=98.0, take_profit_2=96.0, reason="x", engine_name="HTFSwingFailure",
    )
    assert extract_condition_evidence("HTFSwingFailure", None, sig2) == {}
