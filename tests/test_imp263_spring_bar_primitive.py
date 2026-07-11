"""Step 2 심화 배치5 — spring-bar engine-emitted setup_conditions tests.

Wyckoff Spring/UTAD 가 자기 측정봉(spring/upthrust 봉) 기준 graded 조건을 emit 하고,
engine_profile 이 그것을 generic 추출기보다 우선 소비하는지 검증.
"""
from __future__ import annotations

from trade.strategy.engines.setup_primitives import spring_bar_conditions
from engine.decide.signal.engine_profile import (
    extract_condition_evidence,
    get_profile,
    weighted_condition_strength,
)
from engine.execute.execution.setup_quality_gate import has_verified_profile
from trade.strategy.engines.trend_pullback import TradeSignal


def _sig(engine: str, side: str, conds=None):
    return TradeSignal(
        symbol="BTCUSDT", side=side, entry_price=100.0, stop_loss=99.0,
        take_profit_1=102.0, take_profit_2=104.0, reason="x",
        engine_name=engine, setup_conditions=conds,
    )


# ── 프리미티브 정규화 ─────────────────────────────────────────────────────────
def test_spring_primitive_strong_setup():
    out = spring_bar_conditions(
        spring_volume=300, avg_volume=100, reclaim_volume=120,
        same_bar=False, sweep_depth=10, atr=10, vol_mult=1.5,
    )
    # vol 3x vs 임계 1.5x → 3/(2*1.5)=1.0; reclaim drop (300-120)/300=0.6; sweep 10/10=1.0
    assert out["spring_volume_surge"] == 1.0
    assert abs(out["reclaim_volume_drop"] - 0.6) < 1e-9
    assert out["sweep_penetration"] == 1.0


def test_spring_primitive_threshold_anchors_to_half():
    # 발화 임계(vol_mult)에서 정확히 0.5 (over-block 없음)
    out = spring_bar_conditions(
        spring_volume=150, avg_volume=100, reclaim_volume=0,
        same_bar=True, sweep_depth=5, atr=10, vol_mult=1.5,
    )
    assert out["spring_volume_surge"] == 0.5      # 1.5x / (2*1.5) = 0.5
    assert out["reclaim_volume_drop"] == 0.5      # same_bar → 측정불가 중립
    assert out["sweep_penetration"] == 0.5        # 5/10 = 0.5


def test_spring_primitive_edge_safe():
    out = spring_bar_conditions(
        spring_volume=0, avg_volume=0, reclaim_volume=0,
        same_bar=False, sweep_depth=0, atr=0, vol_mult=1.5,
    )
    assert out["spring_volume_surge"] == 0.5      # avg_volume 0 → 중립
    assert out["sweep_penetration"] == 0.0        # sweep/atr 0 → 0
    assert all(0.0 <= v <= 1.0 for v in out.values())


# ── 프로필 등록 + side_bias ───────────────────────────────────────────────────
def test_wyckoff_profiles_registered():
    assert get_profile("WyckoffSpring").name == "WyckoffSpring"
    assert get_profile("WyckoffUTAD").name == "WyckoffUTAD"
    assert get_profile("WyckoffSpring").side_bias == "long"
    assert get_profile("WyckoffUTAD").side_bias == "short"
    assert has_verified_profile("WyckoffSpring")
    assert has_verified_profile("WyckoffUTAD")


# ── emitted 우선 소비 ─────────────────────────────────────────────────────────
def test_emitted_conditions_take_priority():
    conds = {"spring_volume_surge": 1.0, "reclaim_volume_drop": 0.6, "sweep_penetration": 0.8}
    ev = extract_condition_evidence("WyckoffSpring", None, _sig("WyckoffSpring", "long", conds))
    assert ev == {"spring_volume_surge": 1.0, "reclaim_volume_drop": 0.6, "sweep_penetration": 0.8}
    # 가중평균 = (1.0+0.6+0.8)/3
    assert abs(weighted_condition_strength("WyckoffSpring", ev) - (2.4 / 3)) < 1e-3


def test_no_emit_falls_back_to_neutral_empty():
    # emit 안 함 + spring_* 는 generic 추출기 미등록 → 빈 evidence → 중립 0.5
    ev = extract_condition_evidence("WyckoffSpring", None, _sig("WyckoffSpring", "long", None))
    assert ev == {}
    assert weighted_condition_strength("WyckoffSpring", ev) == 0.5


def test_partial_emit_uses_emitted_for_present_keys():
    # 일부만 emit → emit 된 키만 사용 (나머지는 generic 미등록이라 제외)
    ev = extract_condition_evidence(
        "WyckoffSpring", None, _sig("WyckoffSpring", "long", {"spring_volume_surge": 0.9})
    )
    assert ev == {"spring_volume_surge": 0.9}
