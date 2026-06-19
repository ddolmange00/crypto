"""Phase 6 (재설계) — build_scenario_signal 순수 어댑터 테스트.

rec → MARKET TradeSignal(구조 SL/TP) 변환 + 좌표 무결성 가드 검증.
"""
from engine.execute.execution.scenario_fire import build_scenario_signal


def _rec(side="long", sl=100.0, tp=110.0, engine="Breakdown", did="d1"):
    return {"symbol": "ETHUSDT", "side": side, "structural_sl": sl, "tp": tp,
            "engine": engine, "trade_style": "swing", "decision_id": did}


def test_long_signal_built():
    sig = build_scenario_signal(_rec("long", 100.0, 110.0), "leg1", mark=104.0)
    assert sig is not None
    assert sig.side == "long" and sig.entry_price == 104.0
    assert sig.stop_loss == 100.0 and sig.take_profit_1 == 110.0
    assert sig.take_profit_2 == 110.0 + 0.5 * (110.0 - 104.0)   # 113.0
    assert sig.engine_name == "ZoneScenario"       # source 분리(원 엔진은 reason/entry_factors)
    assert "Breakdown" in sig.reason               # 원 엔진 추적 가능
    assert any("Breakdown" in f for f in sig.entry_factors)
    assert sig.source_engine == "Breakdown"        # Phase 1-2: regime 게이트가 원엔진 polarity 판정
    assert sig.decision_id == "d1" and sig.sl_basis == "zone_scenario"
    assert sig.entry_plan is not None
    assert sig.entry_plan.signal.symbol == sig.symbol
    assert sig.entry_plan.entry_price == sig.entry_price
    # 좌표 정합(long: sl<entry<tp1<... )
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1


def test_short_signal_built():
    sig = build_scenario_signal(_rec("short", sl=110.0, tp=100.0), "leg2", mark=106.0)
    assert sig is not None and sig.side == "short"
    assert sig.take_profit_1 < sig.entry_price < sig.stop_loss
    assert sig.take_profit_2 == 100.0 - 0.5 * (106.0 - 100.0)   # 97.0


def test_long_invalid_coords_none():
    # mark 가 sl 아래(long 인데 가격이 SL 밑) → None
    assert build_scenario_signal(_rec("long", 100.0, 110.0), "leg1", mark=99.0) is None
    # mark 가 tp 위 → None
    assert build_scenario_signal(_rec("long", 100.0, 110.0), "leg1", mark=111.0) is None


def test_short_invalid_coords_none():
    assert build_scenario_signal(_rec("short", 110.0, 100.0), "leg1", mark=111.0) is None
    assert build_scenario_signal(_rec("short", 110.0, 100.0), "leg1", mark=99.0) is None


def test_fire_time_sub_floor_sl_rejected(monkeypatch):
    """Phase S2: fire mark 가 structural_sl 에 sub-floor(0.35% 미만)로 붙으면 발주 금지(None)."""
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_PCT", raising=False)   # 0.0035 = 0.35%
    # long: sl=100, mark=100.2 → |mark-sl|=0.2 (0.2%) < 0.35% → 좌표는 유효지만 sub-floor reject
    assert build_scenario_signal(_rec("long", sl=100.0, tp=110.0), "leg1", mark=100.2) is None
    # short 대칭: sl=100, mark=99.8 → 0.2% < 0.35%
    assert build_scenario_signal(_rec("short", sl=100.0, tp=90.0), "leg1", mark=99.8) is None


def test_fire_time_adequate_sl_distance_fires(monkeypatch):
    """대칭 회귀: mark↔sl 거리 충분(>0.35%)하면 정상 발주."""
    monkeypatch.delenv("CRYPTO_STOP_FLOOR_PCT", raising=False)
    sig = build_scenario_signal(_rec("long", sl=100.0, tp=110.0), "leg1", mark=104.0)  # 4%
    assert sig is not None and sig.entry_price == 104.0


def test_fire_time_stop_floor_error_fail_closed(monkeypatch):
    def _boom():
        raise RuntimeError("stop floor unavailable")

    monkeypatch.setattr("engine.execute.execution.scenario_fire.scenario_min_sl_pct", _boom)

    assert build_scenario_signal(_rec("long", sl=100.0, tp=110.0), "leg1", mark=104.0) is None


def test_bad_side_or_missing_none():
    assert build_scenario_signal(_rec(side="flat"), "leg1", 104.0) is None
    assert build_scenario_signal({"side": "long"}, "leg1", 104.0) is None   # sl/tp 없음
    assert build_scenario_signal(_rec(), "leg1", mark=0.0) is None          # mark 0


# ── B3b: analysis_score carry (55 하드코딩 폐기) ──────────────────────────────
def test_analysis_score_carried():
    """carry 된 실 score 사용(grade-gate 변별 복원, SEG3-F4/SEG5-F8)."""
    rec = _rec("long", 100.0, 110.0)
    rec["analysis_score"] = 82
    assert build_scenario_signal(rec, "leg1", mark=104.0).analysis_score == 82


def test_analysis_score_missing_defaults_55():
    """carry 누락/0/비정상 → 55(=B, grade-gate 0점 자동탈락 방지)."""
    rec = _rec("long", 100.0, 110.0)  # analysis_score 키 없음
    assert build_scenario_signal(rec, "leg1", mark=104.0).analysis_score == 55
    rec["analysis_score"] = 0
    assert build_scenario_signal(rec, "leg1", mark=104.0).analysis_score == 55


def test_analysis_score_corrupt_defaults_55():
    """음수/비숫자(corrupt rec) → 55(예외 전파·grade 0점 방지, B3b Codex S2)."""
    rec = _rec("long", 100.0, 110.0)
    rec["analysis_score"] = -1
    assert build_scenario_signal(rec, "leg1", mark=104.0).analysis_score == 55
    rec["analysis_score"] = "abc"
    assert build_scenario_signal(rec, "leg1", mark=104.0).analysis_score == 55
