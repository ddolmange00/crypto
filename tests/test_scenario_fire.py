"""Phase 6 (재설계) — build_scenario_signal 순수 어댑터 테스트.

rec → MARKET TradeSignal(구조 SL/TP) 변환 + 좌표 무결성 가드 검증.
"""
import math

from engine.execute.execution.scenario_fire import build_scenario_signal
from trade.strategy.scenario.zone_scenario import compute_tp2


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


# ── W2-S9 S2: tp2 carry 검증 가드(finite ∧ >0 ∧ 방향정합, 위반 시 compute_tp2 폴백 / None) ──────
def test_tp2_carry_nan_falls_back():
    """NaN carry → compute_tp2(fire-mark) 폴백(무검증 통과 차단). long: 110+0.5×(110−104)=113."""
    sig = build_scenario_signal(_rec("long", 100.0, 110.0, tp2=float("nan")), "leg1", mark=104.0)
    assert sig is not None and sig.take_profit_2 == 113.0


def test_tp2_carry_inf_falls_back():
    """inf carry → 폴백 113.0(float('inf') 는 ValueError 안 나므로 finite 가드 필수)."""
    sig = build_scenario_signal(_rec("long", 100.0, 110.0, tp2=float("inf")), "leg1", mark=104.0)
    assert sig is not None and sig.take_profit_2 == 113.0


def test_tp2_carry_wrong_direction_falls_back():
    """long 인데 tp2(90)<tp1(110) 부호역전 → 폴백 113.0(방향정합 위반 차단). short 미러(105>tp1)도 폴백."""
    sig = build_scenario_signal(_rec("long", 100.0, 110.0, tp2=90.0), "leg1", mark=104.0)
    assert sig is not None and sig.take_profit_2 == 113.0
    sig_s = build_scenario_signal(_rec("short", sl=110.0, tp=100.0, tp2=105.0), "leg1", mark=106.0)
    assert sig_s is not None and sig_s.take_profit_2 == 97.0   # 폴백 compute_tp2(100,106,short)


def test_tp2_carry_valid_preserved():
    """정상 carry(방향정합·양수·유한)는 그대로 소비(폴백 안 함)."""
    sig = build_scenario_signal(_rec("long", 100.0, 110.0, tp2=120.0), "leg1", mark=104.0)
    assert sig is not None and sig.take_profit_2 == 120.0


def test_tp2_short_extreme_geometry_none():
    """short 극단기하(fallback compute_tp2 ≤0)에선 tp2=None(보조 좌표 생략, 발주는 정상)."""
    # short: sl=40, tp=10, mark=31 → 좌표(tp<mark<sl)·min_sl 통과. tp2 carry None →
    #   fallback compute_tp2(10,31,short)=10−0.5×21=−0.5 ≤0 → None.
    sig = build_scenario_signal(_rec("short", sl=40.0, tp=10.0), "leg1", mark=31.0)
    assert sig is not None                     # 발주 신호는 성립(차단 아님)
    assert sig.take_profit_2 is None           # tp2 만 생략(보조 좌표)


def test_compute_tp2_short_negative_returns_none():
    """zone_scenario SSOT: short 확장이 ≤0 산출 시 None(tp2-negative-short 봉합)."""
    assert compute_tp2(30.0, 100.0, "short") is None      # 30−0.5×70 = −5 ≤0
    assert compute_tp2(110.0, 102.0, "long") == 114.0     # long 정상(항상 >tp>0)
    _v = compute_tp2(100.0, 103.0, "short")               # 100−0.5×3 = 98.5 (정상 short)
    assert _v == 98.5 and math.isfinite(_v)
