"""PIPELINE_SKELETON B1 — scenario trade_style: no silent scalp fallback."""
from __future__ import annotations

from types import SimpleNamespace

from trade.strategy.scenario.policy import resolve_scenario_trade_style
from trade.strategy.scenario.fire import build_scenario_signal


def test_resolve_prefers_explicit_style():
    assert resolve_scenario_trade_style(trade_style="swing") == "swing"
    assert resolve_scenario_trade_style(trade_style="DAY") == "day"


def test_resolve_from_signal():
    sig = SimpleNamespace(trade_style="swing")
    assert resolve_scenario_trade_style(signal=sig) == "swing"


def test_resolve_from_strategy_id_when_signal_empty():
    # A_pullback_swing 은 registry 에 trade_style=swing
    assert (
        resolve_scenario_trade_style(trade_style="", strategy_id="A_pullback_swing")
        == "swing"
    )


def test_resolve_none_without_silent_scalp():
    assert resolve_scenario_trade_style(trade_style="") is None
    assert resolve_scenario_trade_style(trade_style="nope") is None
    assert resolve_scenario_trade_style(signal=SimpleNamespace(trade_style="")) is None


def test_fire_blocks_when_style_unresolvable():
    rec = {
        "symbol": "BTCUSDT",
        "side": "long",
        "engine": "TrendPullback",
        "structural_sl": 90.0,
        "tp": 120.0,
        "trade_style": "",  # missing
        "strategy_id": "",  # no strategy fallback
        "decision_id": "d1",
        "analysis_score": 70,
    }
    # mark between sl and tp
    assert build_scenario_signal(rec, "leg1", 100.0) is None


def test_fire_uses_strategy_style_when_rec_empty():
    rec = {
        "symbol": "BTCUSDT",
        "side": "long",
        "engine": "TrendPullback",
        "structural_sl": 90.0,
        "tp": 120.0,
        "trade_style": "",
        "strategy_id": "A_pullback_swing",
        "decision_id": "d1",
        "analysis_score": 70,
    }
    sig = build_scenario_signal(rec, "leg1", 100.0)
    assert sig is not None
    assert sig.trade_style == "swing"


def test_build_zone_scenario_no_default_scalp(monkeypatch):
    """trade_style 생략/빈값 → style_unknown (scalp 강등 없음)."""
    import trade.strategy.scenario.zone_scenario as zs

    reasons: list = []
    out = zs.build_zone_scenario(
        SimpleNamespace(symbol="X", mark_price=100.0),
        "long",
        "TrendPullback",
        trade_style="",
        block_reason=reasons,
    )
    assert out is None
    assert "style_unknown" in reasons


def test_scenario_sl_noise_buffer_style_independent():
    """프로 모델: SL 오프셋·min 거리는 style 배수 없이 동일(노이즈만)."""
    from trade.strategy.scenario.policy import (
        scenario_sl_offset_atr, scenario_min_sl_distance,
        scenario_risk_distance_too_wide, scenario_max_risk_pct,
    )

    assert abs(scenario_sl_offset_atr("scalp") - 0.25) < 1e-9
    assert abs(scenario_sl_offset_atr("day") - 0.25) < 1e-9
    assert abs(scenario_sl_offset_atr("swing") - 0.25) < 1e-9
    # B-SW: min_sl 하한은 style scale(swing↑) — ATR 노이즈 버퍼(offset)는 style 무관 유지
    assert abs(scenario_min_sl_distance(100.0, "scalp") - 0.35) < 1e-9
    assert scenario_min_sl_distance(100.0, "swing") > scenario_min_sl_distance(100.0, "scalp")
    # max risk: swing 한도가 더 넓음 → 같은 3% 가 scalp 에선 too wide, swing 에선 OK
    assert scenario_max_risk_pct("scalp") < scenario_max_risk_pct("swing")
    assert scenario_risk_distance_too_wide(100.0, 97.0, "scalp") is True   # 3% > ~2%
    assert scenario_risk_distance_too_wide(100.0, 97.0, "swing") is False  # 3% < ~15%


def test_b3_sl_mode_level_vs_mr():
    """B3: 레벨 무효화 타입=tight, MR=deep. swing 이어도 스윕은 tight(기본)."""
    from trade.strategy.scenario.policy import scenario_sl_mode

    assert scenario_sl_mode("sweep_reclaim_long", "swing") == "tight"
    assert scenario_sl_mode("breakout_retest_long", "day") == "tight"
    assert scenario_sl_mode("support_breakdown_short", "scalp") == "tight"
    assert scenario_sl_mode("", "swing") == "deep"
    assert scenario_sl_mode("mean_reversion", "day") == "deep"


def test_b3_swing_force_deep_rollback(monkeypatch):
    """롤백 플래그 ON 시에만 swing+level → deep."""
    from trade.strategy.scenario import policy as pol

    pol.clear_scenario_calibration_cache()
    monkeypatch.setenv("CRYPTO_SWING_MR_ROUTING_ENABLED", "0")
    assert pol.scenario_sl_mode("sweep_reclaim_long", "swing") == "tight"
    monkeypatch.setenv("CRYPTO_SWING_MR_ROUTING_ENABLED", "1")
    assert pol.scenario_sl_mode("sweep_reclaim_long", "swing") == "deep"
    monkeypatch.setenv("CRYPTO_SWING_MR_ROUTING_ENABLED", "0")
    pol.clear_scenario_calibration_cache()


def test_b3_calibration_file_overrides_max_risk(tmp_path, monkeypatch):
    """후방 한계: calibration JSON 이 max_risk 를 덮어씀."""
    from trade.strategy.scenario import policy as pol

    cal = tmp_path / "scenario_calibration.json"
    cal.write_text(
        '{"max_risk_pct": {"scalp": 0.50, "day": 0.50, "swing": 0.50}}',
        encoding="utf-8",
    )
    monkeypatch.setenv("CRYPTO_SCENARIO_CALIBRATION_PATH", str(cal))
    pol.clear_scenario_calibration_cache()
    assert abs(pol.scenario_max_risk_pct("scalp") - 0.50) < 1e-9
    # 3% 거리도 scalp 허용
    assert pol.scenario_risk_distance_too_wide(100.0, 97.0, "scalp") is False
    pol.clear_scenario_calibration_cache()


def test_b4_leg_policy_resolve():
    """single 폐기(2026-07-15): tight/deep·enter2 유무와 무관 scale_in. explicit single 도 scale_in 정규화."""
    from trade.strategy.scenario.policy import (
        scenario_resolve_leg_policy, scenario_allows_leg2, scenario_leg2_window_min,
        scenario_synthesize_enter2,
    )
    assert scenario_resolve_leg_policy(sl_mode="tight", enter2=95.0) == "scale_in"
    assert scenario_resolve_leg_policy(sl_mode="deep", enter2=95.0) == "scale_in"
    assert scenario_resolve_leg_policy(sl_mode="deep", enter2=None) == "scale_in"
    assert scenario_resolve_leg_policy(sl_mode="tight", enter2=None, explicit="single") == "scale_in"
    assert scenario_allows_leg2(leg_policy="single", enter2=95.0) is False  # 잔존 레코드 호환
    assert scenario_allows_leg2(leg_policy="scale_in", enter2=95.0) is True
    assert scenario_allows_leg2(leg_policy="scale_in", enter2=None) is False
    assert scenario_leg2_window_min("swing") == 720.0
    assert scenario_leg2_window_min("scalp") == 30.0
    # 합성: long enter1=100 sl=97 → enter2 사이
    e2 = scenario_synthesize_enter2(100.0, 97.0, "long")
    assert e2 is not None and 97.0 < e2 < 100.0
    e2s = scenario_synthesize_enter2(100.0, 103.0, "short")
    assert e2s is not None and 100.0 < e2s < 103.0


def test_b5_observe_family_helpers():
    from trade.strategy.scenario.types import (
        is_sweep_scenario_type, observe_family_for_scenario_type,
        OBS_FAMILY_SWEEP, OBS_FAMILY_MR, OBS_FAMILY_LEVEL_RETEST,
        ARCH_SWEEP_RECLAIM, archetype_for_scenario_type,
    )
    assert is_sweep_scenario_type("sweep_reclaim_long") is True
    assert is_sweep_scenario_type("") is False
    assert observe_family_for_scenario_type("sweep_reclaim_short") == OBS_FAMILY_SWEEP
    assert observe_family_for_scenario_type("") == OBS_FAMILY_MR
    assert observe_family_for_scenario_type("breakout_retest_long") == OBS_FAMILY_LEVEL_RETEST
    assert archetype_for_scenario_type("sweep_reclaim_long") == ARCH_SWEEP_RECLAIM
