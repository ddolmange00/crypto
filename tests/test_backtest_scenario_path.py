"""P4 Slice-2: 백테 scenario 좌표 경유 진입 경로("one path, two clocks") 검증.

- (i)   use_scenario_path OFF(기본) = 직진입(구 Slice-1) 유지 + scenario 카운터 0
- (ii)  ON: enqueue→APPROACH_CONFIRM→ENTER_1 전이가 캔들 클록으로 정확 + enter1 체결
- (iii) abort 우선(같은 봉에 invalidated+touch 공존 → INVALIDATED abort, 진입 금지)
- (iv)  penetration 미달 봉은 미진입(APPROACH_CONFIRM 보류) / 관통 봉은 ENTER
- (v)   fire 봉에서 EV 게이트(-EV → 미진입 + ev_blocked) · risk 게이트(레버리지 cap → risk_blocked)
- (vi)  포지션 보유 중 신규 enqueue 금지(단일-시나리오 불변) + TTL 만료·runaway abort

adapter(_scenario_bar_transition)는 단위로, 큐/진입은 시뮬레이터 통합으로 검증.
build_zone_scenario 는 통합 테스트에서 controlled ZoneScenario 로 monkeypatch(sr_levels 의존 분리).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import List

import pytest

from engine.infra.backtest import simulator as sim_mod
from engine.infra.backtest.simulator import (
    BacktestConfig,
    BacktestSimulator,
    _scenario_bar_transition,
)
from engine.observe.scanner.market_data import Candle
from trade.strategy.engines.trend_pullback import TradeSignal
from trade.strategy.scenario.types import (
    ABORT,
    APPROACH_CONFIRM,
    ENTER_1,
    EXPIRED,
    INVALIDATED,
    RUNAWAY,
    WATCH,
    ZoneScenario,
)


_START = datetime(2026, 1, 1, tzinfo=timezone.utc)
_PEN = 0.0001   # 1bp (백테 conservative fill default)


@pytest.fixture(autouse=True)
def _pin_ev_priors(monkeypatch):
    """EV 게이트 결정론화 — ambient `.env` 누출이 EV 부호 기대를 뒤집지 않도록 코드 default pin."""
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.505")
    monkeypatch.setenv("CRYPTO_EV_PRIOR_REVERT", "0.55")
    monkeypatch.delenv("CRYPTO_EV_TREND_EXTRA_ENGINES", raising=False)
    # scenario TTL/approach/runaway 도 default 로 pin(캔들 클록 기대 고정).
    monkeypatch.delenv("CRYPTO_SCENARIO_TTL_MIN", raising=False)
    monkeypatch.delenv("CRYPTO_SCENARIO_APPROACH_K", raising=False)
    monkeypatch.delenv("CRYPTO_SCENARIO_RUNAWAY_K", raising=False)


# ─────────────────────────── 단위: _scenario_bar_transition ───────────────────────────
def _rec(side="long", state=APPROACH_CONFIRM, enter1=99.0, sl=97.0, tp=105.0,
         target_lo=98.5, target_hi=99.0, atr=1.0, ttl_min=60.0, trade_style="scalp"):
    return {
        "side": side, "state": state, "enter1": enter1, "structural_sl": sl, "tp": tp,
        "enter2": None, "target_lo": target_lo, "target_hi": target_hi, "atr": atr,
        "ttl_min": ttl_min, "trade_style": trade_style,
    }


def _bar(o, h, l, c):
    return Candle(timestamp=_START, open=o, high=h, low=l, close=c, volume=1.0)


def test_watch_to_approach_on_zone_proximity():
    """WATCH: favorable extreme(low)이 target zone 근접(dist≤0.5×atr) → APPROACH_CONFIRM."""
    rec = _rec(state=WATCH)
    ns, ar = _scenario_bar_transition(rec, _bar(100.2, 100.5, 98.7, 99.0), 5.0, 5.0, _PEN)
    assert ns == APPROACH_CONFIRM and ar is None


def test_approach_to_enter_with_penetration():
    """APPROACH: low 가 enter1×(1−pen) 관통 → ENTER_1."""
    rec = _rec(state=APPROACH_CONFIRM)
    ns, ar = _scenario_bar_transition(rec, _bar(99.2, 99.4, 98.9, 99.1), 5.0, 2.0, _PEN)
    assert ns == ENTER_1 and ar is None


def test_penetration_unmet_holds_approach():
    """(iv) low 가 enter1 은 터치하나 penetration(99×0.9999=98.9901) 미달 → APPROACH 보류(미진입)."""
    rec = _rec(state=APPROACH_CONFIRM)
    ns, ar = _scenario_bar_transition(rec, _bar(99.2, 99.4, 98.995, 99.1), 5.0, 2.0, _PEN)
    assert ns == APPROACH_CONFIRM and ar is None


def test_abort_first_invalidated_over_touch():
    """(iii) 같은 봉에 invalidated(low≤sl) + touch(low≤enter1) 공존 → INVALIDATED abort(진입 금지)."""
    rec = _rec(state=APPROACH_CONFIRM, enter1=99.0, sl=97.0)
    # low=96.5 ≤ sl(97) 이면서 ≤ enter1(99) — abort 우선.
    ns, ar = _scenario_bar_transition(rec, _bar(99.0, 99.5, 96.5, 98.0), 5.0, 2.0, _PEN)
    assert ns == ABORT and ar == INVALIDATED


def test_abort_runaway_over_approach():
    """(vi) runaway(high≥enter1+1.5×R): thesis 반대 이탈 → RUNAWAY abort(전이보다 우선)."""
    # R=|99-97|=2 → runaway_lvl = 99+1.5×2 = 102. high=103 ≥ 102.
    rec = _rec(state=WATCH, enter1=99.0, sl=97.0)
    ns, ar = _scenario_bar_transition(rec, _bar(100.5, 103.0, 100.0, 101.0), 5.0, 5.0, _PEN)
    assert ns == ABORT and ar == RUNAWAY


def test_abort_expiry_on_ttl():
    """(vi) elapsed_min≥ttl_min → EXPIRED abort(mark 무관)."""
    rec = _rec(state=WATCH, ttl_min=60.0)
    ns, ar = _scenario_bar_transition(rec, _bar(100.2, 100.5, 100.0, 100.3), 60.0, 60.0, _PEN)
    assert ns == ABORT and ar == EXPIRED


def test_short_mirror_enter_with_penetration():
    """short 미러: high 가 enter1×(1+pen) 관통 → ENTER_1(favorable extreme=high)."""
    rec = _rec(side="short", state=APPROACH_CONFIRM, enter1=99.0, sl=101.0, tp=93.0,
               target_lo=99.0, target_hi=99.5)
    ns, ar = _scenario_bar_transition(rec, _bar(98.8, 99.02, 98.6, 98.9), 5.0, 2.0, _PEN)
    assert ns == ENTER_1 and ar is None


# ─────────────────────────── 통합: 시뮬레이터 scenario 경로 ───────────────────────────
class _AlwaysLongEngine:
    """매 봉 long 신호 발화(enqueue 트리거용). 좌표는 monkeypatch build_zone_scenario 가 소유."""

    def evaluate(self, snapshot):
        entry = snapshot.mark_price
        return TradeSignal(
            symbol=snapshot.symbol, side="long", entry_price=entry,
            stop_loss=entry * 0.98, take_profit_1=entry * 1.03, take_profit_2=entry * 1.06,
            reason="scenario-path test", analysis_score=90, analysis_verdict="test",
            engine_name="TrendPullbackSignalEngine", trade_style="scalp",
        )


def _mk_scenario(enter1=99.0, sl=97.0, tp=105.0, target_lo=98.5, target_hi=99.0,
                 side="long", engine="TrendPullbackSignalEngine", trade_style="scalp"):
    return ZoneScenario(
        symbol="BTCUSDT", side=side, engine=engine, enqueue_ts="",
        target_lo=target_lo, target_hi=target_hi, atr=1.0,
        enter1=enter1, structural_sl=sl, tp=tp,
        trade_style=trade_style, analysis_score=90, scenario_id="test-sid",
    )


def _assert_funnel_invariant(sim: BacktestSimulator) -> dict:
    """funnel 자기검증(lead probe S2): 모든 enqueued 는 정확히 1항에 종결 — silent 경로 0.

    불변식: enqueued == fired + Σaborted + ev_blocked + fee_edge_blocked + risk_blocked
            + grade_blocked + alt_blocked + fire_signal_none + fire_size_none + fire_guard_skip
            + leftover
    """
    s = sim.get_last_scenario_stats()
    total = (s["fired"] + sum(s["aborted"].values()) + s["ev_blocked"] + s["fee_edge_blocked"]
             + s["risk_blocked"] + s["grade_blocked"] + s["alt_blocked"] + s["fire_signal_none"]
             + s["fire_size_none"] + s["fire_guard_skip"] + s["leftover"])
    assert s["enqueued"] == total, s
    return s


def _make_sim(monkeypatch, engine, candles: List[Candle]) -> BacktestSimulator:
    monkeypatch.setattr(sim_mod, "load_candles", lambda *a, **k: list(candles))
    sim = BacktestSimulator()
    sim._engines = [engine]
    return sim


def _flat(o, h, l, c, n0, n1):
    return [Candle(timestamp=_START + timedelta(minutes=15 * i), open=o, high=h, low=l, close=c,
                   volume=10_000.0 + i) for i in range(n0, n1)]


def _enter_candles() -> List[Candle]:
    """enqueue(bar100, WATCH) → approach(bar101) → enter(bar102, enter1=99 관통) → 이후 hold."""
    out: List[Candle] = []
    for i in range(140):
        ts = _START + timedelta(minutes=15 * i)
        if i < 101:            # flat ~100, zone(98.5-99) 밖(dist>0.5) → WATCH 유지
            o, h, l, c = 100.2, 100.5, 100.0, 100.3
        elif i == 101:         # WATCH→APPROACH (low 98.8, zone 근접)
            o, h, l, c = 99.5, 99.6, 98.8, 99.0
        elif i == 102:         # APPROACH→ENTER (low 98.9 ≤ 99×0.9999)
            o, h, l, c = 99.2, 99.4, 98.9, 99.1
        else:                  # hold(진입 후 SL 97 / TP 105 미발화) → end_of_data
            o, h, l, c = 99.5, 100.0, 99.2, 99.8
        out.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=10_000.0 + i))
    return out


# ── (i) OFF byte-identical ────────────────────────────────────────────────────
def test_off_uses_direct_entry_and_zero_scenario_counters(monkeypatch):
    """(i) use_scenario_path=False(기본): 직진입 유지 + scenario 큐/카운터 미사용."""
    class _OneShot:
        def __init__(self):
            self._used = False

        def evaluate(self, snapshot):
            if self._used:
                return None
            self._used = True
            e = snapshot.mark_price
            return TradeSignal(symbol=snapshot.symbol, side="long", entry_price=e,
                               stop_loss=e * 0.98, take_profit_1=e * 1.03, take_profit_2=e * 1.06,
                               reason="off", analysis_score=95, engine_name="OneShotEngine",
                               trade_style="scalp")

    candles = _flat(100.0, 100.2, 99.9, 100.1, 0, 130)
    sim = _make_sim(monkeypatch, _OneShot(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False))
    assert len(trades) == 1                       # 직진입 성사
    assert sim.get_last_scenario_stats() == {
        "enqueued": 0, "fired": 0, "aborted": {}, "ev_blocked": 0, "fee_edge_blocked": 0,
        "risk_blocked": 0, "grade_blocked": 0, "alt_blocked": 0, "fire_signal_none": 0,
        "fire_size_none": 0, "fire_guard_skip": 0, "leftover": 0,
    }


# ── (ii) ON: enqueue→APPROACH→ENTER, enter1 체결 ──────────────────────────────
def test_scenario_path_enqueue_approach_enter_fills_at_enter1(monkeypatch):
    """(ii) ON: 캔들 클록으로 WATCH→APPROACH→ENTER 후 enter1(=99) 체결(next-open 아님)."""
    monkeypatch.setattr(sim_mod, "build_zone_scenario", lambda *a, **k: _mk_scenario())
    candles = _enter_candles()
    sim = _make_sim(monkeypatch, _AlwaysLongEngine(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m",
                                    apply_alt_gate=False, use_scenario_path=True))
    assert len(trades) == 1
    assert trades[0].entry_price == pytest.approx(99.0)      # enter1 좌표 체결(fire 봉 = bar102)
    assert trades[0].side == "long"
    assert trades[0].entry_time == candles[102].timestamp    # 결정봉 아니라 fire(도달) 봉
    assert sim.last_scenario_enqueued == 1                   # 단일-시나리오(재적재 없음)
    assert sim.last_scenario_fired == 1
    _assert_funnel_invariant(sim)                            # 1 enqueued == 1 fired


def test_enqueue_injects_deterministic_p_win(monkeypatch):
    """(S1, lead REFUTE 2026-07-07) _scenario_maybe_enqueue 가 build_zone_scenario 에
    p_win=setup_win_prior(engine_name)(결정론 — engine_health 디스크 미read)을 주입."""
    from trade.entry.win_prior import setup_win_prior

    captured: dict = {}

    def _capture_bzs(*a, **k):
        captured.update(k)
        return _mk_scenario()

    monkeypatch.setattr(sim_mod, "build_zone_scenario", _capture_bzs)
    candles = _enter_candles()
    sim = _make_sim(monkeypatch, _AlwaysLongEngine(), candles)
    sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m",
                           apply_alt_gate=False, use_scenario_path=True))
    assert "p_win" in captured
    assert captured["p_win"] == pytest.approx(setup_win_prior("TrendPullbackSignalEngine"))


# ── (v) fire 봉 EV/risk 게이트 ────────────────────────────────────────────────
def test_scenario_fire_ev_gate_blocks_negative_ev(monkeypatch):
    """(v) fire 봉 -EV(RR=0.15) → 미진입 + ev_blocked 집계(build_thesis 미호출, EV 1회)."""
    monkeypatch.setattr(sim_mod, "build_zone_scenario",
                        lambda *a, **k: _mk_scenario(enter1=99.0, sl=97.0, tp=99.3))
    candles = _enter_candles()
    sim = _make_sim(monkeypatch, _AlwaysLongEngine(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m",
                                    apply_alt_gate=False, use_scenario_path=True))
    assert trades == []
    assert sim.last_scenario_fired == 0
    assert sim.get_last_ev_blocked() >= 1
    s = _assert_funnel_invariant(sim)
    assert s["ev_blocked"] >= 1                              # scenario 전용 미러도 집계


def test_scenario_fire_risk_gate_blocks_on_leverage_cap(monkeypatch):
    """(v) fire 봉 risk 게이트: resolve_leverage=50 → cap(10) 초과 deny → 미진입 + risk_blocked."""
    monkeypatch.setattr(sim_mod, "build_zone_scenario", lambda *a, **k: _mk_scenario())

    class _Lev:
        leverage = 50

    monkeypatch.setattr(sim_mod, "resolve_leverage", lambda *a, **k: _Lev())
    candles = _enter_candles()
    sim = _make_sim(monkeypatch, _AlwaysLongEngine(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m",
                                    apply_alt_gate=False, use_scenario_path=True))
    assert trades == []
    assert sim.last_scenario_fired == 0
    assert sim.get_last_ev_blocked() == 0             # EV 통과(RR=3)
    assert sim.get_last_risk_blocked() >= 1
    assert "Leverage exceeds configured cap" in sim.last_risk_block_reasons
    s = _assert_funnel_invariant(sim)
    assert s["risk_blocked"] >= 1                            # scenario 전용 미러도 집계


def test_scenario_fire_grade_gate_blocks_disallowed_entry(monkeypatch):
    """(v-보강, lead 승인 2026-07-07) fire 봉 grade 관문: allow_entry=False → 미진입 + grade_blocked.

    현행 classify_grade 는 P1a 이후 전 등급 allow_entry=True 라 실코드로 False 를 만들 수 없어
    (grade.py:83-91 실확인 — scout 도 True), 정책 재도입 시나리오를 monkeypatch 로 강제해
    관문 배선 자체를 검증한다(기존 _Lev 패턴 동형)."""
    monkeypatch.setattr(sim_mod, "build_zone_scenario", lambda *a, **k: _mk_scenario())

    class _NoEntryGrade:
        grade = "C"
        allow_entry = False
        reason = "scout entry disallowed (test)"

    monkeypatch.setattr(sim_mod, "classify_grade", lambda *a, **k: _NoEntryGrade())
    candles = _enter_candles()
    sim = _make_sim(monkeypatch, _AlwaysLongEngine(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m",
                                    apply_alt_gate=False, use_scenario_path=True))
    assert trades == []
    assert sim.last_scenario_fired == 0
    assert sim.get_last_ev_blocked() == 0                    # EV 통과(RR=3) — grade 관문에서 차단
    assert sim.last_scenario_grade_blocked >= 1
    assert sim.get_last_scenario_stats()["grade_blocked"] >= 1
    _assert_funnel_invariant(sim)


def test_scenario_fire_alt_gate_blocks(monkeypatch):
    """(S2, lead REFUTE 2026-07-07) fire 봉 alt_gate: 차단 심볼(passed=False) → 미진입 +
    alt_blocked 집계 + 기존 gate-rejection 기록(직진입과 동일 SSOT evaluate_alt_gate)."""
    monkeypatch.setattr(sim_mod, "build_zone_scenario", lambda *a, **k: _mk_scenario())

    class _BlockedGate:
        passed = False
        tier = "small_alt"
        block_reason = "btc_stronger"

    monkeypatch.setattr(sim_mod, "evaluate_alt_gate", lambda *a, **k: _BlockedGate())
    candles = _enter_candles()
    sim = _make_sim(monkeypatch, _AlwaysLongEngine(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m",
                                    apply_alt_gate=True, use_scenario_path=True))
    assert trades == []
    assert sim.last_scenario_fired == 0
    assert sim.get_last_ev_blocked() == 0                    # EV 통과(RR=3) — alt 관문에서 차단
    assert sim.get_last_scenario_stats()["alt_blocked"] >= 1
    assert sim.last_gate_rejections.get("btc_stronger", 0) >= 1
    _assert_funnel_invariant(sim)


# ── funnel 자기검증: silent 종결 경로 4종 (lead probe S2, 2026-07-07) ──────────
def test_scenario_fire_signal_none_counted(monkeypatch):
    """build_scenario_signal None(좌표무결성/min-SL 거부) → fire_signal_none 귀속(미진입)."""
    monkeypatch.setattr(sim_mod, "build_zone_scenario", lambda *a, **k: _mk_scenario())
    monkeypatch.setattr(sim_mod, "build_scenario_signal", lambda rec, leg, mark: None)
    candles = _enter_candles()
    sim = _make_sim(monkeypatch, _AlwaysLongEngine(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m",
                                    apply_alt_gate=False, use_scenario_path=True))
    assert trades == []
    s = _assert_funnel_invariant(sim)
    assert s["fire_signal_none"] >= 1


def test_scenario_fire_size_none_counted(monkeypatch):
    """사이징 불가(max_risk_per_trade_pct=0 → quantity=0) → fire_size_none 귀속(risk deny 와 구분)."""
    monkeypatch.setattr(sim_mod, "build_zone_scenario", lambda *a, **k: _mk_scenario())
    candles = _enter_candles()
    sim = _make_sim(monkeypatch, _AlwaysLongEngine(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m", apply_alt_gate=False,
                                    use_scenario_path=True, max_risk_per_trade_pct=0.0))
    assert trades == []
    s = _assert_funnel_invariant(sim)
    assert s["fire_size_none"] >= 1
    assert s["risk_blocked"] == 0                            # sizing 실패 ≠ risk deny(귀속 분리)


def test_scenario_fire_guard_skip_on_invalid_style(monkeypatch):
    """fire 전제 guard(style 미상 → resolve_trade_style ValueError) → fire_guard_skip 귀속."""
    monkeypatch.setattr(sim_mod, "build_zone_scenario",
                        lambda *a, **k: _mk_scenario(trade_style="weird"))
    candles = _enter_candles()
    sim = _make_sim(monkeypatch, _AlwaysLongEngine(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m",
                                    apply_alt_gate=False, use_scenario_path=True))
    assert trades == []
    s = _assert_funnel_invariant(sim)
    assert s["fire_guard_skip"] >= 1


def test_scenario_leftover_counted_at_end_of_data(monkeypatch):
    """데이터 종료 시 미종결(WATCH, TTL 미만) 큐 잔여 → leftover 귀속(불변식 합 보존).

    swing TTL(1440분 ≫ 30봉×15m=450분)로 만료 없이 WATCH 고착 채 데이터 종료를 유발
    (scalp TTL 60분은 최소 캔들수 110 제약상 종료 전에 expired abort 로 소진돼 leftover 불가)."""
    monkeypatch.setattr(sim_mod, "build_zone_scenario",
                        lambda *a, **k: _mk_scenario(trade_style="swing"))
    # bar100 enqueue 후 zone 밖 flat(WATCH 고착) 채 bar129 데이터 종료.
    candles = _flat(100.2, 100.5, 100.0, 100.3, 0, 130)
    sim = _make_sim(monkeypatch, _AlwaysLongEngine(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m",
                                    apply_alt_gate=False, use_scenario_path=True))
    assert trades == []
    s = _assert_funnel_invariant(sim)
    assert s["leftover"] == 1 and s["enqueued"] == 1


# ── (vi) TTL 만료 · runaway abort · 포지션-보유 중 enqueue 금지 ────────────────
def test_scenario_ttl_expiry_aborts_without_entry(monkeypatch):
    """(vi) 가격이 zone 에 도달하지 못하면 ttl(scalp 60분=4봉) 만료 → EXPIRED abort, 미진입."""
    monkeypatch.setattr(sim_mod, "build_zone_scenario", lambda *a, **k: _mk_scenario())
    # 가격을 zone(98.5-99) 훨씬 위(~101)로 유지 → dist>0.5, WATCH 고착 → TTL 만료.
    candles = _flat(101.0, 101.5, 100.8, 101.1, 0, 130)
    sim = _make_sim(monkeypatch, _AlwaysLongEngine(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m",
                                    apply_alt_gate=False, use_scenario_path=True))
    assert trades == []
    assert sim.last_scenario_fired == 0
    assert sim.last_scenario_aborted.get("expired", 0) >= 1
    _assert_funnel_invariant(sim)                            # 재적재 반복분도 전부 귀속(abort/leftover)


def test_scenario_runaway_aborts_without_entry(monkeypatch):
    """(vi) enqueue 후 thesis 반대(runaway_lvl=102 이상)로 이탈 → RUNAWAY abort, 미진입."""
    monkeypatch.setattr(sim_mod, "build_zone_scenario", lambda *a, **k: _mk_scenario())
    out: List[Candle] = []
    for i in range(120):
        ts = _START + timedelta(minutes=15 * i)
        if i <= 100:            # enqueue(bar100)까지 flat ~100
            o, h, l, c = 100.2, 100.5, 100.0, 100.3
        elif i == 101:          # runaway: high=103 ≥ 102
            o, h, l, c = 100.5, 103.0, 100.0, 101.0
        else:
            o, h, l, c = 103.0, 103.5, 102.5, 103.2
        out.append(Candle(timestamp=ts, open=o, high=h, low=l, close=c, volume=10_000.0 + i))
    sim = _make_sim(monkeypatch, _AlwaysLongEngine(), out)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m",
                                    apply_alt_gate=False, use_scenario_path=True))
    assert trades == []
    assert sim.last_scenario_fired == 0
    assert sim.last_scenario_aborted.get("runaway", 0) >= 1
    _assert_funnel_invariant(sim)


def test_no_enqueue_while_position_held(monkeypatch):
    """(vi) 진입(fire) 후 포지션 보유 중에는 매 봉 신호가 나도 신규 enqueue 안 함(단일-시나리오 불변).

    _enter_candles 는 bar100 enqueue→bar102 fire 후 end_of_data 까지 포지션 보유 → 그 사이 엔진은
    매 봉 발화하지만 enqueue 는 최초 1회뿐이어야 한다."""
    monkeypatch.setattr(sim_mod, "build_zone_scenario", lambda *a, **k: _mk_scenario())
    candles = _enter_candles()
    sim = _make_sim(monkeypatch, _AlwaysLongEngine(), candles)
    trades = sim.run(BacktestConfig(symbol="BTCUSDT", primary_tf="15m",
                                    apply_alt_gate=False, use_scenario_path=True))
    assert len(trades) == 1
    assert sim.last_scenario_enqueued == 1   # 보유 중 재적재 없음
    assert sim.last_scenario_fired == 1
    _assert_funnel_invariant(sim)
