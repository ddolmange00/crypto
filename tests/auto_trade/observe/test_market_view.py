"""V-2 cross-symbol market view: bias state, relative strength, universe rule, R budget.

The behaviours locked here are the ones a later change could silently break while every other
test still passes:

  * a bias that is a STRUCTURAL STATE (H1 = H4, regime not RANGE, flow not contradicting) rather
    than a majority vote — so one agreeing timeframe cannot manufacture a direction;
  * relative strength normalized by the symbol's OWN volatility — so the loudest symbol does not
    win the ranking by amplitude alone (this is the whole point of dividing by ``gk_vol``);
  * bar-close ALIGNMENT as a precondition for comparison — the fix for the per-symbol capture
    clock drift that made "BTC vs ETH" physically meaningless before this slice;
  * NO-SELECTION as a first-class, reasoned outcome that admits everything — the supply-to-zero
    regression 대표님 forbade;
  * the directional R budget as a membership verdict with the candidate's own R included.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.observe.health import DataHealth, DataHealthState
from auto_trade.observe.market_view import (
    ANCHOR_SYMBOL,
    BIAS_DOWN,
    BIAS_NEUTRAL,
    BIAS_UP,
    SIDE_LONG,
    SIDE_SHORT,
    STRUCTURE_EMA_FAST,
    STRUCTURE_EMA_SLOW,
    MarketView,
    MarketViewHolder,
    MarketViewInput,
    SideExposure,
    build_market_view,
    build_market_view_input,
    exposure_budget_breach,
    relative_strength,
    resolve_bias,
    side_exposure,
    structure_direction,
)
from auto_trade.observe.models import (
    BarFlowFacts,
    CandleBar,
    MarketConditionSet,
    MarketRegime,
    RangeVolFacts,
    SymbolSnapshot,
    Timeframe,
    TrendFacts,
)


NOW = datetime(2026, 9, 5, 12, 0, tzinfo=timezone.utc)
BAR_CLOSE = datetime(2026, 9, 5, 11, 0, tzinfo=timezone.utc)


# ── fixtures ────────────────────────────────────────────────────────────────────────────


def _trend(fast: float, slow: float, slope: float | None) -> TrendFacts:
    return TrendFacts(
        ema_periods=(STRUCTURE_EMA_FAST, STRUCTURE_EMA_SLOW),
        ema_values=(fast, slow),
        slope_lookback=20,
        slope_atr_per_bar=slope,
    )


def _input(
    symbol: str,
    *,
    returns=None,
    gk_vol: float | None = 0.01,
    h1: str | None = BIAS_UP,
    h4: str | None = BIAS_UP,
    regime: MarketRegime = MarketRegime.TREND,
    delta_z: float | None = None,
    delta_ratio: float | None = None,
    close_time: datetime = BAR_CLOSE,
) -> MarketViewInput:
    return MarketViewInput(
        symbol=symbol,
        observed_at=NOW,
        regime=regime,
        h1_close_time=close_time,
        h1_returns=dict(returns or {1: 0.0, 4: 0.0}),
        gk_vol=gk_vol,
        h1_structure=h1,
        h4_structure=h4,
        h1_delta_z=delta_z,
        h1_delta_ratio=delta_ratio,
    )


# ── structure_direction ─────────────────────────────────────────────────────────────────


def test_structure_direction_needs_ema_order_and_slope_to_agree():
    assert structure_direction(_trend(110.0, 100.0, 0.4)) == BIAS_UP
    assert structure_direction(_trend(90.0, 100.0, -0.4)) == BIAS_DOWN
    # EMA stack says up, slope says down -> genuinely ambiguous, NOT resolved to either side.
    assert structure_direction(_trend(110.0, 100.0, -0.4)) is None
    # An ABSTAINING slope cannot contradict — the EMA order speaks alone.
    assert structure_direction(_trend(110.0, 100.0, None)) == BIAS_UP


def test_structure_direction_abstains_without_the_declared_ema_pair():
    assert structure_direction(None) is None
    # A window too short for the slow EMA leaves its value absent.
    assert structure_direction(_trend(110.0, None, 0.4)) is None
    # A fact that never declared the structural pair must not be forced to answer.
    other = TrendFacts(
        ema_periods=(9, 21),
        ema_values=(110.0, 100.0),
        slope_lookback=20,
        slope_atr_per_bar=0.4,
    )
    assert structure_direction(other) is None


# ── resolve_bias (3 states) ─────────────────────────────────────────────────────────────


def test_bias_up_when_both_horizons_agree_outside_a_range_regime():
    bias, reasons = resolve_bias(_input(ANCHOR_SYMBOL, h1=BIAS_UP, h4=BIAS_UP))
    assert bias == BIAS_UP
    assert reasons == ("anchor_structure_up",)


def test_bias_down_mirrors_up():
    bias, _ = resolve_bias(
        _input(ANCHOR_SYMBOL, h1=BIAS_DOWN, h4=BIAS_DOWN, delta_ratio=-0.2)
    )
    assert bias == BIAS_DOWN


@pytest.mark.parametrize(
    "kwargs,expected_reason",
    [
        ({"h1": BIAS_UP, "h4": BIAS_DOWN}, "anchor_structure_disagrees"),
        ({"h4": None}, "anchor_h4_structure_absent"),
        ({"regime": MarketRegime.RANGE}, "anchor_regime_range"),
        ({"delta_ratio": -0.3}, "anchor_flow_contradicts_structure"),
    ],
)
def test_bias_falls_back_to_neutral_with_a_named_reason(kwargs, expected_reason):
    bias, reasons = resolve_bias(_input(ANCHOR_SYMBOL, **kwargs))
    assert bias == BIAS_NEUTRAL
    assert expected_reason in reasons


def test_flow_check_reads_the_absolute_taker_sign_not_the_relative_z():
    """P6 (2026-09-05): 흐름 검사는 **부호가 방향인** 조직(delta/volume)만 읽는다.

    ``h1_delta_z`` 는 그 심볼 자신의 최근 델타 분포 대비 로버스트 z 다 — 상승 추세라 baseline
    median 델타가 양수인 구간에서는 **실제 순매수 봉이 z<0** 으로 읽힌다(중앙값보다 덜 샀을 뿐).
    그 z 를 방향 부호로 쓰면 구조와 일치하는 흐름이 ``anchor_flow_contradicts_structure`` 로
    기각돼 앵커 바이어스가 이유 없이 NEUTRAL 로 붕괴한다.
    """
    # 순매수(ratio > 0) + UP 구조: z 가 음수여도 바이어스는 UP 이다(교정 전에는 NEUTRAL).
    bias, reasons = resolve_bias(
        _input(ANCHOR_SYMBOL, h1=BIAS_UP, h4=BIAS_UP, delta_ratio=0.2, delta_z=-3.0)
    )
    assert bias == BIAS_UP
    assert reasons == ("anchor_structure_up",)

    # 진짜 모순(순매도 + UP 구조)은 여전히 NEUTRAL — z 가 양수여도 부호가 이긴다.
    contradicted, contradicted_reasons = resolve_bias(
        _input(ANCHOR_SYMBOL, h1=BIAS_UP, h4=BIAS_UP, delta_ratio=-0.2, delta_z=3.0)
    )
    assert contradicted == BIAS_NEUTRAL
    assert "anchor_flow_contradicts_structure" in contradicted_reasons

    # 균형봉(0.0)·기권(None)은 아무 방향도 말하지 않으므로 구조를 막지 못한다.
    assert resolve_bias(_input(ANCHOR_SYMBOL, delta_ratio=0.0))[0] == BIAS_UP
    assert resolve_bias(_input(ANCHOR_SYMBOL, delta_ratio=None))[0] == BIAS_UP


def test_bias_without_an_anchor_frame_is_neutral_not_a_raise():
    assert resolve_bias(None) == (BIAS_NEUTRAL, ("anchor_frame_missing",))


# ── relative strength ───────────────────────────────────────────────────────────────────


def test_rank_is_volatility_normalized_not_raw_return():
    """The louder symbol has the bigger raw excess return and STILL ranks second.

    ETH: +2% over BTC's 0%, but its own bar volatility is 4% -> 0.5 sigma of its own noise.
    SOL: +1% over BTC's 0%, own bar volatility 0.5% -> 2.0 sigma. SOL is the stronger signal.
    Without the ``/ gk_vol`` division this assertion inverts, which is exactly the failure the
    normalization exists to prevent.
    """
    inputs = {
        ANCHOR_SYMBOL: _input(ANCHOR_SYMBOL, returns={1: 0.0, 4: 0.0}, gk_vol=0.01),
        "ETHUSDT": _input("ETHUSDT", returns={1: 0.02, 4: 0.02}, gk_vol=0.04),
        "SOLUSDT": _input("SOLUSDT", returns={1: 0.01, 4: 0.01}, gk_vol=0.005),
    }
    ranks, _ = relative_strength(inputs)
    assert ranks["SOLUSDT"] == 1
    assert ranks["ETHUSDT"] == 2
    assert ANCHOR_SYMBOL not in ranks  # the benchmark is not ranked against itself


def test_rank_sign_follows_excess_return_over_the_anchor():
    inputs = {
        ANCHOR_SYMBOL: _input(ANCHOR_SYMBOL, returns={1: 0.01, 4: 0.01}),
        "ETHUSDT": _input("ETHUSDT", returns={1: 0.03, 4: 0.03}),
        "XRPUSDT": _input("XRPUSDT", returns={1: -0.02, 4: -0.02}),
    }
    ranks, _ = relative_strength(inputs)
    assert ranks["ETHUSDT"] == 1
    assert ranks["XRPUSDT"] == 2


def test_a_symbol_whose_bar_does_not_align_with_the_anchor_is_excluded_with_a_reason():
    inputs = {
        ANCHOR_SYMBOL: _input(ANCHOR_SYMBOL, returns={1: 0.0, 4: 0.0}),
        "ETHUSDT": _input(
            "ETHUSDT",
            returns={1: 0.05, 4: 0.05},
            close_time=BAR_CLOSE - timedelta(hours=1),
        ),
        "SOLUSDT": _input("SOLUSDT", returns={1: 0.01, 4: 0.01}),
    }
    ranks, reasons = relative_strength(inputs)
    assert "ETHUSDT" not in ranks
    assert "bar_misaligned:ETHUSDT" in reasons
    assert ranks["SOLUSDT"] == 1


def test_a_symbol_rankable_on_only_some_horizons_is_dropped_from_the_final_order():
    """A one-horizon average is not comparable to a two-horizon one (quant REFUTE S2-7).

    ETH is the loudest on 1h but has no 4h return; averaging its single position against SOL's
    two would let a missing bar hand it the top slot. It is excluded with a reason instead.
    """
    inputs = {
        ANCHOR_SYMBOL: _input(ANCHOR_SYMBOL, returns={1: 0.0, 4: 0.0}),
        "ETHUSDT": _input("ETHUSDT", returns={1: 0.05}),
        "SOLUSDT": _input("SOLUSDT", returns={1: 0.01, 4: 0.01}),
        "XRPUSDT": _input("XRPUSDT", returns={1: -0.01, 4: -0.01}),
    }
    ranks, reasons = relative_strength(inputs)
    assert "ETHUSDT" not in ranks
    assert "rank_partial_horizons:ETHUSDT" in reasons
    assert ranks == {"SOLUSDT": 1, "XRPUSDT": 2}


def test_a_symbol_without_a_usable_volatility_is_excluded_not_divided_by_zero():
    inputs = {
        ANCHOR_SYMBOL: _input(ANCHOR_SYMBOL, returns={1: 0.0, 4: 0.0}),
        "ETHUSDT": _input("ETHUSDT", returns={1: 0.01, 4: 0.01}, gk_vol=None),
    }
    ranks, reasons = relative_strength(inputs)
    assert ranks == {}
    assert any(reason.startswith("reading_absent:ETHUSDT") for reason in reasons)


# ── the selection table ─────────────────────────────────────────────────────────────────


def _three_symbol_book(**anchor_kwargs) -> dict:
    return {
        ANCHOR_SYMBOL: _input(ANCHOR_SYMBOL, returns={1: 0.0, 4: 0.0}, **anchor_kwargs),
        "ETHUSDT": _input("ETHUSDT", returns={1: 0.03, 4: 0.03}),
        "XRPUSDT": _input("XRPUSDT", returns={1: -0.03, 4: -0.03}),
    }


def test_neutral_bias_opens_both_directions_anchor_plus_extreme():
    view = build_market_view(
        _three_symbol_book(regime=MarketRegime.RANGE), tick_as_of=NOW, revision=1
    )
    assert view.btc_bias == BIAS_NEUTRAL
    assert view.long_symbols == tuple(sorted((ANCHOR_SYMBOL, "ETHUSDT")))
    assert view.short_symbols == tuple(sorted((ANCHOR_SYMBOL, "XRPUSDT")))
    # Three symbols, both directions — 대표님 "위아래로 전부 발라먹기".
    assert set(view.long_symbols) | set(view.short_symbols) == {
        ANCHOR_SYMBOL,
        "ETHUSDT",
        "XRPUSDT",
    }


def test_up_bias_admits_longs_only():
    view = build_market_view(_three_symbol_book(), tick_as_of=NOW, revision=2)
    assert view.btc_bias == BIAS_UP
    assert view.long_symbols == tuple(sorted((ANCHOR_SYMBOL, "ETHUSDT")))
    assert view.short_symbols == ()
    assert view.allows("ETHUSDT", SIDE_LONG) is True
    assert view.allows("ETHUSDT", SIDE_SHORT) is False
    assert view.allows("XRPUSDT", SIDE_LONG) is False


def test_down_bias_admits_shorts_only_and_picks_the_weakest():
    view = build_market_view(
        _three_symbol_book(h1=BIAS_DOWN, h4=BIAS_DOWN), tick_as_of=NOW, revision=3
    )
    assert view.btc_bias == BIAS_DOWN
    assert view.long_symbols == ()
    assert view.short_symbols == tuple(sorted((ANCHOR_SYMBOL, "XRPUSDT")))
    assert view.allows("XRPUSDT", SIDE_SHORT) is True
    assert view.allows("ETHUSDT", SIDE_SHORT) is False


def test_a_view_that_could_not_select_admits_everything_and_says_why():
    """No supply regression: a blind observation lane must not close the entry lane."""
    view = build_market_view({}, tick_as_of=NOW, revision=4)
    assert view.selection_active is False
    assert "anchor_frame_missing" in view.reasons
    assert "selection_inactive" in view.reasons
    for symbol in ("BTCUSDT", "ETHUSDT", "XRPUSDT"):
        assert view.allows(symbol, SIDE_LONG) is True
        assert view.allows(symbol, SIDE_SHORT) is True


def test_selection_is_inactive_when_no_peer_could_be_ranked():
    view = build_market_view(
        {ANCHOR_SYMBOL: _input(ANCHOR_SYMBOL)}, tick_as_of=NOW, revision=5
    )
    assert view.selection_active is False
    assert view.allows("ETHUSDT", SIDE_LONG) is True


def test_allows_rejects_an_unknown_side_rather_than_silently_permitting():
    view = build_market_view(_three_symbol_book(), tick_as_of=NOW, revision=6)
    with pytest.raises(ValueError):
        view.allows("ETHUSDT", "flat")


def test_digest_tracks_content_and_payload_round_trips():
    first = build_market_view(_three_symbol_book(), tick_as_of=NOW, revision=7)
    same = build_market_view(_three_symbol_book(), tick_as_of=NOW, revision=7)
    other = build_market_view(
        _three_symbol_book(h1=BIAS_DOWN, h4=BIAS_DOWN), tick_as_of=NOW, revision=7
    )
    assert first.digest == same.digest
    assert first.digest != other.digest
    payload = first.payload()
    assert payload["btc_bias"] == BIAS_UP
    assert payload["selection_active"] is True
    assert payload["revision"] == 7


def test_holder_publishes_monotonic_revisions():
    holder = MarketViewHolder()
    assert holder.latest() is None
    first, second = holder.next_revision(), holder.next_revision()
    assert (first, second) == (1, 2)
    view = build_market_view(_three_symbol_book(), tick_as_of=NOW, revision=second)
    holder.publish(view)
    assert holder.latest() is view
    with pytest.raises(TypeError):
        holder.publish("not a view")


# ── snapshot extraction ─────────────────────────────────────────────────────────────────


def _snapshot(symbol: str, closes) -> SymbolSnapshot:
    bars = []
    for index, close in enumerate(closes):
        open_time = BAR_CLOSE - timedelta(hours=len(closes) - index)
        bars.append(
            CandleBar(
                open_time=open_time,
                close_time=open_time + timedelta(hours=1),
                open=close,
                high=close * 1.01,
                low=close * 0.99,
                close=close,
                volume=100.0,
            )
        )
    return SymbolSnapshot(
        frame_id=f"frame-{symbol}",
        symbol=symbol,
        captured_at=NOW,
        coherent_watermark=BAR_CLOSE,
        fields={},
        candles={Timeframe.H1: tuple(bars)},
        data_health=DataHealth(state=DataHealthState.HEALTHY),
        market_conditions=MarketConditionSet(
            primary_regime=MarketRegime.TREND,
            overlays=frozenset(),
            evidence=("adx=30",),
            entered_at=BAR_CLOSE,
            revision=1,
        ),
        trend_facts={Timeframe.H1: _trend(110.0, 100.0, 0.5)},
        bar_flow_facts={
            Timeframe.H1: BarFlowFacts(
                lookback=20,
                delta_ratio=0.1,
                delta_z=1.5,
                delta_z_baseline_bars=19,
                cvd_slope=0.2,
                divergence=0.0,
            )
        },
        range_vol_facts={
            Timeframe.H1: RangeVolFacts(
                gk_vol=0.02, rs_vol=0.02, gk_pct=50.0, samples=20, baseline_bars=100
            )
        },
    )


def test_extract_reads_closed_bar_returns_and_the_snapshot_own_organs():
    snapshot = _snapshot("ETHUSDT", [100.0, 101.0, 102.0, 103.0, 104.0, 110.0])
    extracted = build_market_view_input(snapshot)
    assert extracted.symbol == "ETHUSDT"
    # 1h = the newest closed bar; 4h = the newest four. Both from CLOSED bars only.
    assert extracted.h1_returns[1] == pytest.approx((110.0 - 104.0) / 104.0)
    assert extracted.h1_returns[4] == pytest.approx((110.0 - 101.0) / 101.0)
    assert extracted.h1_close_time == BAR_CLOSE
    assert extracted.gk_vol == pytest.approx(0.02)
    assert extracted.h1_structure == BIAS_UP
    assert extracted.h4_structure is None  # no H4 window on this frame — absent, not guessed
    assert extracted.h1_delta_z == pytest.approx(1.5)
    # P6: both flow readings are carried — the z for the census, the ratio for the bias sign.
    assert extracted.h1_delta_ratio == pytest.approx(0.1)
    assert extracted.regime is MarketRegime.TREND


def test_extract_abstains_on_a_window_too_short_for_a_horizon():
    snapshot = _snapshot("SOLUSDT", [100.0, 105.0])
    extracted = build_market_view_input(snapshot)
    assert 1 in extracted.h1_returns
    assert 4 not in extracted.h1_returns


# ── directional exposure budget (V-4) ───────────────────────────────────────────────────


def test_side_exposure_counts_unit_trades_not_equity_fractions():
    """R = risk cash / (equity x unit fraction): 10,000 equity at a 1% unit makes 100 USDT one R.

    The first cut divided by bare equity (0.15 here) against a 2.0 ceiling — a reading the 6%
    heat cap bounds at 0.06, so the approved budget could never fire (safety + quant REFUTE S1).
    """
    exposure = side_exposure(
        [(SIDE_LONG, 100.0), (SIDE_LONG, 50.0), (SIDE_SHORT, 30.0)],
        equity=10_000.0,
        unit_risk_fraction=0.01,
    )
    assert exposure.long_r == pytest.approx(1.5)
    assert exposure.short_r == pytest.approx(0.3)
    assert exposure.gross_r == pytest.approx(1.8)


def test_three_unit_trades_on_one_side_breach_the_two_r_ceiling():
    """The regression the inert first cut could not fail: 3 x 1R long against a 2R side cap."""
    exposure = side_exposure(
        [(SIDE_LONG, 100.0)] * 3, equity=10_000.0, unit_risk_fraction=0.01
    )
    assert exposure.long_r == pytest.approx(3.0)
    breach = exposure_budget_breach(exposure, SIDE_LONG, 0.0)
    assert breach is not None and breach.startswith("long_r:")


def test_side_exposure_rejects_a_non_positive_equity_rather_than_dividing():
    with pytest.raises(ValueError):
        side_exposure([(SIDE_LONG, 10.0)], equity=0.0, unit_risk_fraction=0.01)


def test_side_exposure_rejects_a_non_positive_unit_rather_than_going_inert():
    for unit in (0.0, -0.01, float("nan")):
        with pytest.raises(ValueError):
            side_exposure([(SIDE_LONG, 10.0)], equity=1_000.0, unit_risk_fraction=unit)


def test_budget_admits_a_candidate_that_fits_and_blocks_the_one_that_overflows():
    exposure = SideExposure(long_r=1.5, short_r=0.0)
    assert (
        exposure_budget_breach(
            exposure, SIDE_LONG, 0.4, max_side_r=2.0, max_gross_r=3.0
        )
        is None
    )
    breach = exposure_budget_breach(
        exposure, SIDE_LONG, 0.9, max_side_r=2.0, max_gross_r=3.0
    )
    assert breach is not None and breach.startswith("long_r:")


def test_budget_blocks_a_gross_overflow_even_when_each_side_fits():
    # Long 1.5R + short 1.4R: both sides are inside the 2R side ceiling, but the book already
    # carries 2.9R of legs that can all lose on one whipsaw; 0.2R more long = 3.1R > the 3R
    # gross ceiling. (The first cut's ``|long - short| <= 2R`` could never fire under two 2R side
    # caps — quant REFUTE S2-2.)
    exposure = SideExposure(long_r=1.5, short_r=1.4)
    breach = exposure_budget_breach(
        exposure, SIDE_LONG, 0.2, max_side_r=2.0, max_gross_r=3.0
    )
    assert breach is not None and breach.startswith("gross_r:")


def test_budget_treats_an_unreadable_candidate_r_as_a_breach():
    exposure = SideExposure(long_r=0.0, short_r=0.0)
    assert (
        exposure_budget_breach(exposure, SIDE_LONG, float("nan"))
        == "candidate_r_unreadable"
    )
    assert exposure_budget_breach(exposure, SIDE_LONG, -1.0) == "candidate_r_unreadable"


def test_a_short_candidate_offsets_a_long_book_instead_of_being_blocked():
    """A short against a lopsided long book fits while the whole book stays under the gross cap."""
    exposure = SideExposure(long_r=1.9, short_r=0.0)
    assert (
        exposure_budget_breach(
            exposure, SIDE_SHORT, 0.5, max_side_r=2.0, max_gross_r=3.0
        )
        is None
    )


def test_market_view_rejects_a_naive_timestamp():
    with pytest.raises(ValueError):
        MarketView(
            tick_as_of=datetime(2026, 9, 5, 12, 0),
            anchor_symbol=ANCHOR_SYMBOL,
            btc_bias=BIAS_NEUTRAL,
            rs_rank={},
            long_symbols=(),
            short_symbols=(),
            selection_active=False,
            reasons=(),
            revision=0,
        )


# ── held structure direction (2026-09-05): the P1 disqualifiers' persistence-confirmed reading ─


def _held(fast, slow, slope, prior):
    return TrendFacts(
        ema_periods=(STRUCTURE_EMA_FAST, STRUCTURE_EMA_SLOW),
        ema_values=(fast, slow),
        prior_ema_values=prior,
        slope_lookback=20,
        slope_atr_per_bar=slope,
    )


def test_held_structure_direction_requires_the_prior_bar_to_agree():
    from auto_trade.observe.market_view import held_structure_direction

    # flipped DOWN on the newest bar AND already DOWN on the prior bar -> a held reading
    assert held_structure_direction(_held(99.0, 101.0, -0.3, (99.5, 100.5))) == BIAS_DOWN
    # a FRESH flip (prior bar still UP) is provisional -> None (single-bar reading, never a P1)
    assert held_structure_direction(_held(99.0, 101.0, -0.3, (101.0, 99.0))) is None
    # an ambiguous newest bar (order DOWN, slope UP) is None regardless of the prior bar
    assert held_structure_direction(_held(99.0, 101.0, +0.3, (99.5, 100.5))) is None
    # no prior stack (older producer / short window) cannot confirm -> None
    assert held_structure_direction(_held(99.0, 101.0, -0.3, ())) is None
    assert held_structure_direction(_held(99.0, 101.0, -0.3, (None, 100.5))) is None
    # the unconfirmed reading is still available where a single bar suffices (the bias organ)
    assert structure_direction(_held(99.0, 101.0, -0.3, (101.0, 99.0))) == BIAS_DOWN
    assert held_structure_direction(None) is None


# ── rs_inputs: the readings behind the ranking are recorded (quant S2-1 measurement-first) ──


def test_the_payload_records_the_readings_the_ranking_was_computed_from():
    """The stored ``market_view_json`` must let an offline study recompute the ordering under a
    different denominator: every symbol's per-horizon return, its gk_vol, and its H1 close coordinate
    — extracted from the inputs, never re-derived, excluded symbols included."""
    import json as _json

    book = _three_symbol_book()
    view = build_market_view(book, tick_as_of=NOW, revision=9)
    payload = view.payload()
    inputs = payload["rs_inputs"]
    assert inputs["anchor"]["returns"] == {"1": 0.0, "4": 0.0}
    assert set(inputs["symbols"]) == {"ETHUSDT", "XRPUSDT"}
    for symbol, item in book.items():
        if symbol == ANCHOR_SYMBOL:
            continue
        recorded = inputs["symbols"][symbol]
        assert recorded["returns"] == {str(k): v for k, v in item.h1_returns.items()}
        assert recorded["gk_vol"] == item.gk_vol
        assert recorded["h1_close_time"] == item.h1_close_time.isoformat()
    # JSON round trip is byte-stable (the durable row is exactly this)
    assert _json.loads(_json.dumps(payload))["rs_inputs"] == inputs
    # and the digest tracks the inputs, not only the ordering: a changed reading with the SAME
    # rank ordering is a different view.
    louder = dict(book)
    louder["ETHUSDT"] = _input("ETHUSDT", returns={1: 0.05, 4: 0.05})
    assert build_market_view(louder, tick_as_of=NOW, revision=9).rs_rank == view.rs_rank
    assert build_market_view(louder, tick_as_of=NOW, revision=9).digest != view.digest


def test_excluded_and_absent_readings_are_recorded_as_such_not_dropped():
    book = _three_symbol_book()
    book["SOLUSDT"] = _input("SOLUSDT", returns={1: 0.01, 4: 0.01}, gk_vol=None)  # excluded
    book["BNBUSDT"] = _input(
        "BNBUSDT", returns={1: 0.02, 4: 0.02}, close_time=BAR_CLOSE - timedelta(hours=1)
    )  # misaligned -> excluded
    view = build_market_view(book, tick_as_of=NOW, revision=10)
    assert "SOLUSDT" not in view.rs_rank and "BNBUSDT" not in view.rs_rank
    inputs = view.payload()["rs_inputs"]["symbols"]
    assert inputs["SOLUSDT"]["gk_vol"] is None
    assert inputs["BNBUSDT"]["h1_close_time"] == (BAR_CLOSE - timedelta(hours=1)).isoformat()
    assert build_market_view({}, tick_as_of=NOW, revision=11).payload()["rs_inputs"] == {}
