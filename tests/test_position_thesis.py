"""#3a Position Thesis(Layer B) 무효화 감지 검증 (engine/observe/analysis/position_thesis.py).

핀: 구조 무효화만(4H MSS flip against side)·noise 금지·fail-soft(산출불가=무효화아님)·순수.
detect_structure_shift 는 trend_reversal 자체 테스트가 검증 → 여기선 side×mss 매핑 로직만 격리(mock).
"""
from types import SimpleNamespace

import trade.observe.analysis.trend_reversal as tr
from trade.observe.analysis.position_thesis import (
    check_position_thesis,
    invalidated_by_mss,
    invalidated_by_scenario,
    mss_4h_from_snapshot,
)


def _snap():
    return SimpleNamespace(candles_4h=(SimpleNamespace(high=1, low=1, close=1),))


# ── long: 4H bearish_flip → 보유논리 무효 ──
def test_long_invalidated_by_bearish_flip(monkeypatch):
    monkeypatch.setattr(tr, "detect_structure_shift", lambda c: "bearish_flip")
    st = check_position_thesis("long", _snap())
    assert st.invalidated and "4h_mss_bearish_flip" in st.reasons and st.mss_4h == "bearish_flip"


# ── short: 4H bullish_flip → 보유논리 무효 ──
def test_short_invalidated_by_bullish_flip(monkeypatch):
    monkeypatch.setattr(tr, "detect_structure_shift", lambda c: "bullish_flip")
    st = check_position_thesis("short", _snap())
    assert st.invalidated and "4h_mss_bullish_flip" in st.reasons


# ── long + bullish_flip(우호적 flip) → 무효화 아님 ──
def test_long_not_invalidated_by_bullish_flip(monkeypatch):
    monkeypatch.setattr(tr, "detect_structure_shift", lambda c: "bullish_flip")
    st = check_position_thesis("long", _snap())
    assert not st.invalidated and st.reasons == ()


# ── MSS 없음(None) → 무효화 아님(보수) ──
def test_no_flip_not_invalidated(monkeypatch):
    monkeypatch.setattr(tr, "detect_structure_shift", lambda c: None)
    assert not check_position_thesis("long", _snap()).invalidated
    assert not check_position_thesis("short", _snap()).invalidated


# ── 산출 예외 → fail-soft(무효화 아님, crash 안 함) ──
def test_failsoft_on_exception(monkeypatch):
    def _boom(c):
        raise RuntimeError("mss blew up")
    monkeypatch.setattr(tr, "detect_structure_shift", _boom)
    st = check_position_thesis("long", _snap())
    assert not st.invalidated and st.mss_4h is None


# ── noise 는 절대 사유 아님: bearish_flip 만이 long 무효화, 그 외 신호 무관 ──
def test_only_structural_no_noise(monkeypatch):
    # detect_structure_shift 가 None 이면(=구조 flip 없음) 다른 어떤 것도 무효화 못 시킴
    monkeypatch.setattr(tr, "detect_structure_shift", lambda c: None)
    st = check_position_thesis("long", SimpleNamespace(candles_4h=(), rsi=10, macd=-5))
    assert not st.invalidated   # RSI/MACD 류는 사유 아님


# ── #3b: 순수 side×MSS SSOT (position_monitor 가 스냅샷 없이 사이드카로 쓰는 핵심 로직) ──
def test_invalidated_by_mss_pure():
    assert invalidated_by_mss("long", "bearish_flip") == (True, ("4h_mss_bearish_flip",))
    assert invalidated_by_mss("short", "bullish_flip") == (True, ("4h_mss_bullish_flip",))
    assert invalidated_by_mss("long", "bullish_flip") == (False, ())   # 우호적 flip
    assert invalidated_by_mss("short", "bearish_flip") == (False, ())  # 우호적 flip
    assert invalidated_by_mss("long", None) == (False, ())             # flip 없음
    assert invalidated_by_mss("", "bearish_flip") == (False, ())       # side 미상


def test_mss_4h_from_snapshot_passthrough(monkeypatch):
    monkeypatch.setattr(tr, "detect_structure_shift", lambda c: "bearish_flip")
    assert mss_4h_from_snapshot(_snap()) == "bearish_flip"


def test_position_monitor_observe_wired_no_close():
    """#3b: position_monitor check_and_act 가 would_thesis_exit 를 observe(기록)하되 *청산은 안 함*."""
    import inspect
    from trade.manage import position_monitor as _pm
    src = inspect.getsource(_pm.PositionMonitor.check_and_act)
    assert "mss_4h_by_symbol" in src                 # 사이드카 수신
    assert "invalidated_by_scenario" in src          # ⑤-S1 SSOT(scenario별 무효화) 사용
    assert "would_thesis_exit" in src or "_journal_would_thesis_exit" in src
    # observe 블록이 _close_full 을 호출하지 않음(실청산 0) — 블록을 격리 추출해 확인
    i = src.index("Position Thesis(Layer B) 무효화 observe")
    j = src.index("_wte_exc", i)                     # observe 블록 끝 = except 핸들러(고정문자수 대신 경계로 격리)
    block = src[i:j + 50]
    assert "_close_full" not in block               # observe = 청산 없음
    assert "_wte_seen" in block                      # dedup(episode당 1회, Codex S2/S3)
    assert "scenario_type" in block                  # ⑤-S1: scenario_type 소비(첫 소비자)


# ── ⑤-S1: scenario_type별 구조 무효화(observe SSOT) — Position.scenario_type 첫 소비자 ──
def test_invalidated_by_scenario_mss_path():
    ok, reasons = invalidated_by_scenario("long", "breakout_retest_long", 100.0, None, "bearish_flip")
    assert ok and "4h_mss_bearish_flip" in reasons and "scenario:breakout_retest_long" in reasons


def test_invalidated_by_scenario_structural_boundary_long():
    # long: mark < structural_invalidation = 구조 boundary 이탈(setup별)
    ok, reasons = invalidated_by_scenario("long", "sweep_reclaim_long", 95.0, 98.0, None)
    assert ok and "reclaim_failed" in reasons and "scenario:sweep_reclaim_long" in reasons  # P1 archetype reason


def test_invalidated_by_scenario_structural_boundary_short():
    ok, reasons = invalidated_by_scenario("short", "support_breakdown_short", 103.0, 100.0, None)
    assert ok and "retest_failed" in reasons  # P1: breakdown=retest_failed archetype reason


def test_p1_archetype_invalidation_reasons():
    # P1(2026-06-21): 무효화 reason 이 archetype별로 갈림(predicate 동일=발화율 byte-identical, cohort 귀속만).
    ok, r = invalidated_by_scenario("long", "breakout_retest_long", 95.0, 98.0, None)
    assert ok and "retest_failed" in r and "reclaim_failed" not in r
    ok, r = invalidated_by_scenario("short", "sweep_reclaim_short", 103.0, 100.0, None)
    assert ok and "reclaim_failed" in r
    ok, r = invalidated_by_scenario("long", "", 95.0, 98.0, None)        # MR long → band 상실
    assert ok and "support_lost" in r
    ok, r = invalidated_by_scenario("short", "", 103.0, 100.0, None)     # MR short → band 상실
    assert ok and "resistance_lost" in r
    # 발화율 byte-identical: crossing 조건은 S1 과 동일 → 미crossing 은 무효화 아님
    assert invalidated_by_scenario("long", "breakout_retest_long", 99.0, 98.0, None) == (False, ())
    # 옛 generic 라벨 폐기 확인
    ok, r = invalidated_by_scenario("long", "sweep_reclaim_long", 95.0, 98.0, None)
    assert "structural_boundary_lost" not in r


def test_invalidated_by_scenario_not_invalidated():
    # long: mark above inv + 우호적/무 flip → 무효화 아님(보수, 조기컷 방지)
    assert invalidated_by_scenario("long", "breakout_retest_long", 105.0, 98.0, None) == (False, ())
    assert invalidated_by_scenario("long", "x", 105.0, 98.0, "bullish_flip") == (False, ())


def test_invalidated_by_scenario_label_only_when_set():
    # scenario_type 빈값 → 라벨 미부착(레거시 MR 거동), MSS만으로 무효화
    ok, reasons = invalidated_by_scenario("long", "", 100.0, None, "bearish_flip")
    assert ok and reasons == ("4h_mss_bearish_flip",)


def test_invalidated_by_scenario_none_and_nonpositive_inv():
    assert invalidated_by_scenario("long", "x", None, 98.0, None) == (False, ())   # mark None
    assert invalidated_by_scenario("long", "x", 95.0, None, None) == (False, ())   # inv None
    assert invalidated_by_scenario("long", "x", 95.0, 0.0, None) == (False, ())    # inv<=0 무시
    assert invalidated_by_scenario("", "x", 95.0, 98.0, None) == (False, ())       # side 미상


def test_p2_closed_close_priority_over_mark():
    # P2(2026-06-21): closed_close 가 제공되면 침범 판정은 종가 기준(mark 무시).
    # long: 마감봉 종가(94)가 inv(98) 아래 → 무효화 발화(archetype 라벨 유지).
    ok, r = invalidated_by_scenario("long", "breakout_retest_long", 99.0, 98.0, None, closed_close=94.0)
    assert ok and "retest_failed" in r
    # short: 마감봉 종가(103)가 inv(100) 위 → 발화.
    ok, r = invalidated_by_scenario("short", "sweep_reclaim_short", 99.0, 100.0, None, closed_close=103.0)
    assert ok and "reclaim_failed" in r


def test_p2_wick_only_does_not_fire():
    # P2 핵심: mark(intrabar wick)는 inv 침범했으나 마감봉 종가는 회복 → 발화 안 함(wick 과발화 제거).
    # long: mark 95 < inv 98 (wick 침범) 인데 closed_close 99 > inv → 무효화 아님.
    assert invalidated_by_scenario("long", "breakout_retest_long", 95.0, 98.0, None, closed_close=99.0) == (False, ())
    # short: mark 103 > inv 100 (wick) 인데 closed_close 99 < inv → 무효화 아님.
    assert invalidated_by_scenario("short", "sweep_reclaim_short", 103.0, 100.0, None, closed_close=99.0) == (False, ())
    # 단 MSS flip 은 종가확인과 무관하게 여전히 무효화(구조 전환).
    ok, r = invalidated_by_scenario("long", "x", 95.0, 98.0, "bearish_flip", closed_close=99.0)
    assert ok and "4h_mss_bearish_flip" in r


def test_p2_closed_close_none_falls_back_to_mark():
    # closed_close None → 기존 mark(intrabar) 폴백 = S1/P1 거동 byte-identical(하위호환).
    ok, r = invalidated_by_scenario("long", "breakout_retest_long", 95.0, 98.0, None, closed_close=None)
    assert ok and "retest_failed" in r
    assert invalidated_by_scenario("long", "breakout_retest_long", 99.0, 98.0, None, closed_close=None) == (False, ())


# ── §8 결정5 (2026-07-14): is_mss_only_invalidation (conviction-defer 자격 분류) ──
from trade.observe.analysis.position_thesis import is_mss_only_invalidation


def test_mss_only_true_when_only_mss_flip():
    """4H MSS flip 만(가격이 구조선 안쪽=미침범) → defer 후보 True. 실제 invalidated_by_scenario 출력으로 grounding."""
    _, reasons = invalidated_by_scenario("long", "breakout_retest_long", 99.0, 98.0, "bearish_flip", closed_close=99.0)
    assert reasons == ("4h_mss_bearish_flip", "scenario:breakout_retest_long")
    assert is_mss_only_invalidation(reasons) is True


def test_mss_only_false_on_structural_breach():
    """가격이 구조 boundary 실침범(retest_failed) → 가격이 이미 구조 너머 → defer 금지(False)."""
    _, reasons = invalidated_by_scenario("long", "breakout_retest_long", 94.0, 98.0, None, closed_close=94.0)
    assert "retest_failed" in reasons
    assert is_mss_only_invalidation(reasons) is False


def test_mss_only_false_when_both_mss_and_breach():
    """MSS flip + 구조 실침범 동시 → 가격이 구조 너머라 defer 금지(struct_breach 우선)."""
    _, reasons = invalidated_by_scenario("long", "breakout_retest_long", 94.0, 98.0, "bearish_flip", closed_close=94.0)
    assert "4h_mss_bearish_flip" in reasons and "retest_failed" in reasons
    assert is_mss_only_invalidation(reasons) is False


def test_mss_only_false_on_empty():
    """무효화 사유 없음 → defer 후보 아님(False)."""
    assert is_mss_only_invalidation(()) is False


def test_mss_only_various_breach_labels():
    """모든 구조 실침범 라벨(support_lost/resistance_lost/reclaim_failed)에서 defer 금지."""
    for breach in ("support_lost", "resistance_lost", "reclaim_failed"):
        assert is_mss_only_invalidation(("4h_mss_bearish_flip", breach)) is False
    # 순수 MSS flip(short) 만 → True
    assert is_mss_only_invalidation(("4h_mss_bullish_flip", "scenario:x")) is True
