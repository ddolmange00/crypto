"""Step 2 심화 배치5 완결 — FVG gap + OBI 중앙 프리미티브 (FVG / LiquidityGap) tests."""
from __future__ import annotations

from trade.strategy.engines.setup_primitives import fvg_conditions, orderbook_gap_conditions
from engine.decide.signal.engine_profile import (
    extract_condition_evidence,
    get_profile,
    weighted_condition_strength,
)
from engine.execute.execution.setup_quality_gate import has_verified_profile
from trade.strategy.engines.trend_pullback import TradeSignal


# ── FVG 프리미티브 ────────────────────────────────────────────────────────────
def test_fvg_strong_and_anchor():
    s = fvg_conditions(gap_pct=0.6, gap_ref_pct=0.30, mid_distance=0.0, atr=10)
    assert s["fvg_gap_size"] == 1.0          # 2×기준
    assert s["fvg_mid_proximity"] == 1.0     # mid 정타
    a = fvg_conditions(gap_pct=0.3, gap_ref_pct=0.30, mid_distance=10, atr=10)
    assert a["fvg_gap_size"] == 0.5          # 기준 앵커
    assert a["fvg_mid_proximity"] == 0.0     # 1×ATR 이탈


def test_fvg_edge_safe():
    e = fvg_conditions(gap_pct=0.3, gap_ref_pct=0, mid_distance=5, atr=0)
    assert e["fvg_gap_size"] == 0.5 and e["fvg_mid_proximity"] == 0.5
    assert all(0.0 <= v <= 1.0 for v in e.values())


# ── OBI 중앙 프리미티브 ───────────────────────────────────────────────────────
def test_obi_strong_and_anchor():
    s = orderbook_gap_conditions(obi=0.30, obi_threshold=0.15, gap_bps=10, gap_ref_bps=5, side="long")
    assert s["obi_magnitude"] == 1.0 and s["gap_size"] == 1.0
    a = orderbook_gap_conditions(obi=-0.15, obi_threshold=0.15, gap_bps=5, gap_ref_bps=5, side="short")
    assert a["obi_magnitude"] == 0.5         # short signed=+0.15 → 임계 앵커


def test_obi_side_sign_and_edge():
    # short 인데 obi 양수(역행) → signed 음수 → 0
    w = orderbook_gap_conditions(obi=0.30, obi_threshold=0.15, gap_bps=5, gap_ref_bps=5, side="short")
    assert w["obi_magnitude"] == 0.0
    e = orderbook_gap_conditions(obi=0.3, obi_threshold=0, gap_bps=5, gap_ref_bps=0, side="long")
    assert e["obi_magnitude"] == 0.5 and e["gap_size"] == 0.5


# ── 프로필 등록 (런타임 이름 정합) ────────────────────────────────────────────
def test_fvg_profile_runtime_name():
    # ⚠️ 런타임 engine_name="FVGSignal"(fvg_signal.py:347 실측) — 프로필 키도 FVGSignal.
    assert get_profile("FVGSignal").name == "FVGSignal"
    assert has_verified_profile("FVGSignal") is True
    assert has_verified_profile("FVG") is False  # 코드에 없는 이름(잘못된 키 방지)


def test_liquidity_gap_profile_registered():
    assert get_profile("LiquidityGap").name == "LiquidityGap"
    assert set(get_profile("LiquidityGap").key_conditions) == {"obi_magnitude", "gap_size"}
    assert has_verified_profile("LiquidityGap") is True


# ── emitted 우선 소비 ─────────────────────────────────────────────────────────
def test_fvg_emitted_priority():
    sig = TradeSignal(
        symbol="BTCUSDT", side="long", entry_price=100.0, stop_loss=99.0,
        take_profit_1=102.0, take_profit_2=104.0, reason="x", engine_name="FVGSignal",
        setup_conditions={"fvg_gap_size": 0.8, "fvg_mid_proximity": 0.6},
    )
    ev = extract_condition_evidence("FVGSignal", None, sig)
    assert ev == {"fvg_gap_size": 0.8, "fvg_mid_proximity": 0.6}
    assert abs(weighted_condition_strength("FVGSignal", ev) - 0.7) < 1e-9


def test_liquidity_gap_emitted_and_neutral():
    sig = TradeSignal(
        symbol="BTCUSDT", side="short", entry_price=100.0, stop_loss=101.0,
        take_profit_1=98.0, take_profit_2=96.0, reason="x", engine_name="LiquidityGap",
        setup_conditions={"obi_magnitude": 0.9, "gap_size": 0.5},
    )
    assert extract_condition_evidence("LiquidityGap", None, sig) == {"obi_magnitude": 0.9, "gap_size": 0.5}
    sig2 = TradeSignal(
        symbol="BTCUSDT", side="short", entry_price=100.0, stop_loss=101.0,
        take_profit_1=98.0, take_profit_2=96.0, reason="x", engine_name="LiquidityGap",
    )
    assert extract_condition_evidence("LiquidityGap", None, sig2) == {}
    assert weighted_condition_strength("LiquidityGap", {}) == 0.5
