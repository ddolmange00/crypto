"""Step 2 심화 배치5 — MR-band engine-emitted setup_conditions (KeltnerRSI) tests."""
from __future__ import annotations

from trade.strategy.engines.setup_primitives import mr_band_conditions
from engine.decide.signal.engine_profile import (
    extract_condition_evidence,
    get_profile,
    weighted_condition_strength,
)
from engine.execute.execution.setup_quality_gate import has_verified_profile
from trade.strategy.engines.trend_pullback import TradeSignal


def _sig(conds=None, side="long"):
    return TradeSignal(
        symbol="BTCUSDT", side=side, entry_price=100.0, stop_loss=99.0,
        take_profit_1=102.0, take_profit_2=104.0, reason="x",
        engine_name="KeltnerRSI", setup_conditions=conds,
    )


# ── 프리미티브 정규화 ─────────────────────────────────────────────────────────
def test_mr_strong_long():
    out = mr_band_conditions(penetration=10, atr=10, rsi_curr=65, rsi_ob=70, rsi_os=30, side="long")
    assert out["mr_band_reclaim"] == 1.0          # 1×ATR 침범
    assert abs(out["rsi_50_momentum"] - 0.75) < 1e-9  # (65-50)/(70-50)


def test_mr_weak_long_just_crossed():
    out = mr_band_conditions(penetration=3, atr=10, rsi_curr=51, rsi_ob=70, rsi_os=30, side="long")
    assert abs(out["mr_band_reclaim"] - 0.3) < 1e-9
    assert abs(out["rsi_50_momentum"] - 0.05) < 1e-9


def test_mr_short_mirror():
    out = mr_band_conditions(penetration=10, atr=10, rsi_curr=35, rsi_ob=70, rsi_os=30, side="short")
    assert out["mr_band_reclaim"] == 1.0
    assert abs(out["rsi_50_momentum"] - 0.75) < 1e-9  # (50-35)/(50-30)


def test_mr_edge_safe():
    out = mr_band_conditions(penetration=5, atr=0, rsi_curr=60, rsi_ob=70, rsi_os=30, side="long")
    assert out["mr_band_reclaim"] == 0.0          # atr 0 → 0
    # rsi_ob==50 방어
    out2 = mr_band_conditions(penetration=5, atr=10, rsi_curr=60, rsi_ob=50, rsi_os=30, side="long")
    assert out2["rsi_50_momentum"] == 0.5         # denom 0 → 중립
    assert all(0.0 <= v <= 1.0 for v in {**out, **out2}.values())


def test_mr_no_negative_penetration():
    # penetration<0 (밴드 안쪽) → reclaim 0 (방어)
    out = mr_band_conditions(penetration=-2, atr=10, rsi_curr=60, rsi_ob=70, rsi_os=30, side="long")
    assert out["mr_band_reclaim"] == 0.0


# ── 프로필 등록 + emitted 소비 ────────────────────────────────────────────────
def test_keltner_profile_registered_and_verified():
    p = get_profile("KeltnerRSI")
    assert p.name == "KeltnerRSI"
    assert p.side_bias == "both"
    assert set(p.key_conditions) == {"mr_band_reclaim", "rsi_50_momentum"}
    assert has_verified_profile("KeltnerRSI") is True


def test_keltner_emitted_priority():
    ev = extract_condition_evidence(
        "KeltnerRSI", None, _sig({"mr_band_reclaim": 1.0, "rsi_50_momentum": 0.75})
    )
    assert ev == {"mr_band_reclaim": 1.0, "rsi_50_momentum": 0.75}
    assert abs(weighted_condition_strength("KeltnerRSI", ev) - (1.75 / 2)) < 1e-3


def test_keltner_no_emit_neutral():
    ev = extract_condition_evidence("KeltnerRSI", None, _sig(None))
    assert ev == {}
    assert weighted_condition_strength("KeltnerRSI", ev) == 0.5
