"""Phase 6 (재설계) — build_scenario_signal 순수 어댑터 테스트.

rec → MARKET TradeSignal(구조 SL/TP) 변환 + 좌표 무결성 가드 검증.
"""
from engine.execute.execution.scenario_fire import build_scenario_signal


def _rec(side="long", sl=100.0, tp=110.0, engine="Breakdown", did="d1", enter1=None, tp2=None):
    r = {"symbol": "ETHUSDT", "side": side, "structural_sl": sl, "tp": tp,
         "engine": engine, "trade_style": "swing", "decision_id": did}
    if enter1 is not None:
        r["enter1"] = enter1
    if tp2 is not None:
        r["tp2"] = tp2
    return r


def test_long_signal_built():
    # W2-S7(H-7): TP2 = 좌표 SSOT(rec.tp2, enqueue enter1 앵커) 직접 소비 — fire-mark 재계산 폐기.
    #   tp2 = tp + 0.5×(tp − enter1) = 110 + 0.5×(110 − 102) = 114.0 (zone_scenario.compute_tp2 손계산).
    sig = build_scenario_signal(_rec("long", 100.0, 110.0, enter1=102.0, tp2=114.0), "leg1", mark=104.0)
    assert sig is not None
    assert sig.side == "long" and sig.entry_price == 104.0
    assert sig.stop_loss == 100.0 and sig.take_profit_1 == 110.0
    assert sig.take_profit_2 == 114.0                          # enter1(102) 앵커 — carry 직접 소비
    assert sig.stop_loss < sig.entry_price < sig.take_profit_1 <= sig.take_profit_2   # 좌표 불변식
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
    # W2-S7(H-7) 미러: tp2 = tp − 0.5×(enter1 − tp) = 100 − 0.5×(103 − 100) = 98.5 (enter1 앵커 carry).
    sig = build_scenario_signal(_rec("short", sl=110.0, tp=100.0, enter1=103.0, tp2=98.5), "leg2", mark=106.0)
    assert sig is not None and sig.side == "short"
    assert sig.take_profit_1 < sig.entry_price < sig.stop_loss
    assert sig.take_profit_2 == 98.5                            # enter1(103) 앵커 — carry 직접 소비
    assert sig.take_profit_2 < sig.take_profit_1               # 좌표 불변식(short: tp2 가 tp1 아래)


def test_tp2_fallback_legacy_record_no_tp2():
    """구 큐 레코드(tp2 키 부재 — 재시작 하위호환) → fire-mark 앵커 폴백(구 거동 보존).

    W2-S7(H-7) 전 디스크에 남은 rec 은 tp2 가 없다 → compute_tp2(tp, mark, side) 폴백(구 scenario_fire 공식과 동치).
    """
    # long: tp2 = 110 + 0.5×(110 − 104) = 113.0 (fire-mark 104 앵커 폴백)
    sig = build_scenario_signal(_rec("long", 100.0, 110.0), "leg1", mark=104.0)
    assert sig.take_profit_2 == 110.0 + 0.5 * (110.0 - 104.0)   # 113.0
    # short: tp2 = 100 − 0.5×(106 − 100) = 97.0 (fire-mark 106 앵커 폴백)
    sig_s = build_scenario_signal(_rec("short", sl=110.0, tp=100.0), "leg2", mark=106.0)
    assert sig_s.take_profit_2 == 100.0 - 0.5 * (106.0 - 100.0)  # 97.0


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
