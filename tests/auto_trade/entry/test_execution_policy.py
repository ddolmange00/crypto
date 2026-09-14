"""maker E — entry tick resolver 정책 분기표 잠금 (설계 SSOT §④ RED→GREEN '정책' 목록).

케이스 원천 = MAKER_WIRING_DESIGN.md RED 테스트 목록:
* fade/retest + 충분한 TTL → passive
* breakout/urgent(AGGRESSIVE_REQUIRED) → taker
* crossed post-only → passive 금지
* short TTL → taker
* strategy ID 가 달라도 동일 trigger semantics 면 동일 결과 — resolver 입력에 전략
  식별자 자체가 없음을 API 로 잠근다.

S12(총비용) 추가분: 하드 거절을 통과한 뒤의 판정은 **비용 비교**이므로, 아래 기본 픽스처는
"측정된" maker 항을 주입한다(원장이 그 값을 낼 때의 라이브 상태). 미주입·미측정이 곧 taker
라는 것이 이 슬라이스의 핵심 계약이고 그것도 아래에서 잠근다.
"""

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.entry.execution_policy import (
    DEFAULT_PASSIVE_MAX_WAIT_SECONDS,
    EntryExecutionCostInputs,
    EntryExecutionPlan,
    EntryExecutionRoute,
    resolve_entry_execution,
)
from auto_trade.execution_costs import (
    EntryExecutionCostComparison,
    PassiveFillStatistics,
    RoundTripCostRates,
    compare_entry_execution_cost,
)
from auto_trade.setup.models import EntryExecutionPreference, PriceBand
from auto_trade.strategies.models import Side
from auto_trade.execution.shadow import ShadowBook, ShadowLevel, simulate_aggressive_fill

NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)
FAR_EXPIRY = NOW + timedelta(minutes=15)
BAND = PriceBand(low=99.0, high=101.0, reference=100.0)

# 라이브 기본값과 같은 요율(Binance VIP0): taker 5bps/다리 · maker 2bps · 지연 1bp/다리.
RATES = RoundTripCostRates.from_round_trip(
    round_trip_fee_fraction=0.0010, latency_leg_fraction=0.0001
)
MAKER_FEE = 0.0002


def _statistics(*, fill=0.8, adverse=2.0, wait=5.0, samples=12):
    return PassiveFillStatistics(
        fill_probability=fill,
        adverse_selection_bps=adverse,
        wait_loss_bps=wait,
        sample_count=samples,
    )


def _inputs(*, statistics=None, maker_fee=MAKER_FEE, impact=None):
    return EntryExecutionCostInputs(
        rates=RATES,
        maker_fee_leg_fraction=maker_fee,
        taker_impact_quote=impact,
        # ``False`` = 미측정(원장 표본 하한 미달)을 뜻하는 명시 값 — ``None`` 은 "기본".
        statistics=(
            _statistics()
            if statistics is None
            else (None if statistics is False else statistics)
        ),
    )


def _resolve(**overrides):
    values = dict(
        preference=EntryExecutionPreference.PASSIVE_PREFERRED,
        side=Side.LONG,
        entry_band=BAND,
        bid_price=99.9,
        ask_price=100.1,
        now=NOW,
        intent_expires_at=FAR_EXPIRY,
        cost_inputs=_inputs(),
    )
    values.update(overrides)
    return resolve_entry_execution(**values)


def test_aggressive_required_is_unconditionally_taker():
    # 로스터 전 무기의 기본값 — passive 조건이 완벽해도 첫 분기에서 taker 로 끝난다
    # (기존 거동 byte-identical 의 근거이므로 이 분기의 우선순위 자체를 잠근다).
    plan = _resolve(preference=EntryExecutionPreference.AGGRESSIVE_REQUIRED)
    assert plan.route is EntryExecutionRoute.TAKER
    assert plan.limit_price is None and plan.max_wait_seconds is None
    assert plan.reasons == ("aggressive_required",)


def test_fade_with_ample_ttl_resolves_passive_join_at_bid():
    plan = _resolve()
    assert plan.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
    assert plan.limit_price == 99.9  # LONG join = max(bid, band.low)
    assert plan.max_wait_seconds == DEFAULT_PASSIVE_MAX_WAIT_SECONDS
    assert plan.reasons == ("passive_preferred_resolved",)


def test_short_join_clamps_to_band_high():
    plan = _resolve(side=Side.SHORT, bid_price=100.9, ask_price=101.4)
    # SHORT join = min(ask, band.high) — 밴드 밖(위쪽)으로 밀리지 않는다.
    assert plan.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
    assert plan.limit_price == 101.0


def test_long_join_clamps_up_to_band_low():
    # bid 가 밴드 아래로 흘러 있으면 밴드 하단에 참여한다("이 밴드로 와야 유효"의 밴드 보존).
    plan = _resolve(bid_price=98.5, ask_price=99.4)
    assert plan.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
    assert plan.limit_price == 99.0


def test_short_ttl_routes_taker():
    plan = _resolve(
        intent_expires_at=NOW + timedelta(seconds=DEFAULT_PASSIVE_MAX_WAIT_SECONDS - 1)
    )
    assert plan.route is EntryExecutionRoute.TAKER
    assert plan.reasons == ("ttl_shorter_than_passive_wait",)


def test_spread_floor_routes_taker():
    plan = _resolve(min_spread_bps=50.0)  # 실측 스프레드 ~20bps < 50bps 게이트
    assert plan.route is EntryExecutionRoute.TAKER
    assert plan.reasons == ("spread_below_passive_floor",)


def test_crossed_post_only_routes_taker():
    # LONG 클램프 결과(band.low=101 초과 조정)가 ask 를 교차하면 passive 금지.
    band = PriceBand(low=100.2, high=101.0, reference=100.5)
    plan = _resolve(entry_band=band, bid_price=99.9, ask_price=100.1)
    assert plan.route is EntryExecutionRoute.TAKER
    assert plan.reasons == ("post_only_would_cross",)


def test_degenerate_quote_fails_closed_to_taker():
    plan = _resolve(bid_price=100.2, ask_price=100.1)  # crossed 호가
    assert plan.route is EntryExecutionRoute.TAKER
    assert plan.reasons == ("quote_unusable",)


def test_adaptive_and_passive_preferred_share_the_policy_table():
    # strategy ID 무관성의 API 잠금: resolver 입력에 전략 식별자가 아예 없고, 두 선언은
    # 같은 분기표를 지나 같은 경로/가격에 도달한다(사유 라벨만 다름).
    preferred = _resolve()
    adaptive = _resolve(preference=EntryExecutionPreference.ADAPTIVE)
    assert adaptive.route is preferred.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
    assert adaptive.limit_price == preferred.limit_price
    assert adaptive.reasons == ("adaptive_resolved",)


def test_plan_shape_invariants():
    with pytest.raises(ValueError):
        EntryExecutionPlan(EntryExecutionRoute.TAKER, 100.0, None, ())
    with pytest.raises(ValueError):
        EntryExecutionPlan(EntryExecutionRoute.PASSIVE_THEN_TAKER, None, 60.0, ())
    with pytest.raises(ValueError):
        EntryExecutionPlan(EntryExecutionRoute.PASSIVE_THEN_TAKER, 100.0, 0.0, ())


# ── S12 총비용 비교 (설계 §7 "집행" · A+ 기준 3) ────────────────────────────────────────


def test_cost_inputs_absent_routes_taker():
    # (d) 비교 입력이 아예 없다 = 이 호출자는 비용을 재지 않는다 -> 발명값 대신 현행 taker.
    plan = _resolve(cost_inputs=None)
    assert plan.route is EntryExecutionRoute.TAKER
    assert plan.reasons == ("cost_inputs_unavailable",)
    assert plan.comparison is None


def test_unmeasured_maker_terms_route_taker_and_say_so():
    # (d) 원장 표본이 하한 미만 = maker 항 미측정 -> passive 는 선택되지 않고, 어느 항이
    # 미측정인지 durable 근거에 남는다(조용한 폴백 금지).
    plan = _resolve(cost_inputs=_inputs(statistics=False))
    assert plan.route is EntryExecutionRoute.TAKER
    assert plan.reasons == ("passive_terms_unmeasured",)
    assert plan.comparison is not None
    assert plan.comparison.expected_maker_cost_bps is None
    assert "unmeasured:fill_probability" in plan.comparison.basis
    assert "unmeasured:wait_loss_bps" in plan.comparison.basis
    # 임팩트도 미측정이면 taker 를 싸게 보이게 두는 쪽(= maker 에 불리)으로 간다.
    assert "unmeasured:taker_impact_quote" in plan.comparison.basis


def test_measurement_candidate_is_independent_of_selected_route():
    quote = dict(bid_price=99.5, ask_price=100.5)
    plans = (
        _resolve(**quote, cost_inputs=None),
        _resolve(**quote, cost_inputs=_inputs(statistics=False)),
        _resolve(**quote, cost_inputs=_inputs(statistics=_statistics(fill=0.1, wait=500))),
        _resolve(**quote),
    )
    assert [plan.route for plan in plans] == [
        EntryExecutionRoute.TAKER,
        EntryExecutionRoute.TAKER,
        EntryExecutionRoute.TAKER,
        EntryExecutionRoute.PASSIVE_THEN_TAKER,
    ]
    candidate = plans[-1].passive_candidate
    assert candidate is not None
    assert candidate.limit_price == 99.5
    assert candidate.max_wait_seconds == DEFAULT_PASSIVE_MAX_WAIT_SECONDS
    assert all(plan.passive_candidate == candidate for plan in plans)


def test_wait_loss_above_saving_routes_taker():
    # (a) 기다려 아끼는 것보다 기다리다 잃는 것이 크면 taker.
    plan = _resolve(
        cost_inputs=_inputs(statistics=_statistics(fill=0.2, adverse=2.0, wait=50.0))
    )
    assert plan.route is EntryExecutionRoute.TAKER
    assert plan.reasons == ("taker_cost_cheaper",)
    assert plan.comparison is not None
    assert plan.comparison.expected_maker_cost_bps > plan.comparison.taker_cost_bps


def test_wide_spread_with_favourable_measurements_routes_passive():
    # (b) 스프레드가 넓고 TTL 이 충분하며 측정 항이 우호적이면 passive 가 싸다.
    plan = _resolve(bid_price=99.5, ask_price=100.5)
    assert plan.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
    assert plan.limit_price == 99.5
    assert plan.comparison is not None
    assert plan.comparison.passive_is_cheaper
    assert plan.comparison.expected_maker_cost_bps < plan.comparison.taker_cost_bps


def test_zero_fee_delta_removes_the_passive_choice():
    # (c) 같은 운용점에서 요율 delta 만 0 으로 바꾸면 passive 가 선택되지 않는다 —
    # 수수료 축이 판정에 **실제로** 들어간다는 잠금(스프레드 포획만으로는 못 넘는 지점).
    quote = dict(bid_price=99.99, ask_price=100.01)
    statistics = _statistics(fill=0.6, adverse=3.0, wait=4.0)
    with_delta = _resolve(**quote, cost_inputs=_inputs(statistics=statistics))
    assert with_delta.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
    without_delta = _resolve(
        **quote,
        cost_inputs=_inputs(statistics=statistics, maker_fee=RATES.fee_leg_fraction),
    )
    assert without_delta.route is EntryExecutionRoute.TAKER
    assert without_delta.reasons == ("taker_cost_cheaper",)


def test_measured_impact_makes_the_taker_leg_more_expensive():
    # book-walk 임팩트는 taker 쪽에만 붙는다 — 실측이 들어오면 절감이 그만큼 커진다.
    without = _resolve().comparison
    with_impact = _resolve(cost_inputs=_inputs(impact=0.05)).comparison
    assert with_impact.taker_cost_bps > without.taker_cost_bps
    assert with_impact.saving_bps > without.saving_bps


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
def test_comparison_applies_fee_and_latency_to_full_depth_vwap_like_x6(side):
    book = ShadowBook(
        bids=(ShadowLevel(99, 1), ShadowLevel(97, 1)),
        asks=(ShadowLevel(101, 1), ShadowLevel(103, 1)),
        source_frame_id="two-level-test", as_of=NOW,
    )
    fill = simulate_aggressive_fill(
        side=side, requested_quantity=2, reference_price=100, book=book,
        accepted_at=NOW, taker_fee_rate=0.01, latency_adverse_move_bps=100,
    )
    comparison = compare_entry_execution_cost(
        side=side, bid_price=99, ask_price=101,
        limit_price=99 if side is Side.LONG else 101,
        rates=RoundTripCostRates(0.01, 0.01), maker_fee_leg_fraction=0,
        taker_impact_quote=1, statistics=_statistics(fill=1, adverse=504, wait=0),
    )
    direction = 1 if side is Side.LONG else -1
    actual_cost = direction * (fill.average_fill_price - 100) + fill.fee_quote / 2
    assert comparison.taker_cost_bps == pytest.approx(actual_cost / 100 * 10000)
    assert comparison.passive_is_cheaper == (comparison.expected_maker_cost_bps < actual_cost / 100 * 10000)


def test_declaration_only_breaks_the_exact_tie():
    # 동률에서만 두 선언이 갈린다(설계 §④ tie-break): PASSIVE_PREFERRED 는 ``<=``,
    # ADAPTIVE 는 ``<``. 부동소수 동률을 resolver 입력으로 재현하려 하면 그 자체가 취약한
    # 테스트가 되므로, 판정 술어를 값 계약 위에서 직접 잠근다.
    tie = EntryExecutionCostComparison(
        taker_cost_bps=16.0,
        maker_filled_cost_bps=-8.0,
        saving_bps=24.0,
        expected_maker_cost_bps=16.0,
        passive_is_cheaper=False,
        wait_loss_budget_bps=0.0,
        unmeasured_terms=(),
    )
    assert tie.passive_is_not_worse is True
    assert tie.passive_is_cheaper is False
    unmeasured = EntryExecutionCostComparison(
        taker_cost_bps=16.0,
        maker_filled_cost_bps=-8.0,
        saving_bps=24.0,
        expected_maker_cost_bps=None,
        passive_is_cheaper=False,
        wait_loss_budget_bps=None,
        unmeasured_terms=("fill_probability",),
    )
    # 미측정은 동률조차 아니다 — PASSIVE_PREFERRED 선언도 이 완화를 못 쓴다.
    assert unmeasured.passive_is_not_worse is False


def test_resolver_signature_carries_no_strategy_identity():
    # (e) 같은 트리거·다른 strategy_id 가 같은 결정을 낸다는 것을 API 로 잠근다 —
    # 판정 입력에 전략/무기 식별자가 **존재하지 않는다**.
    import inspect

    names = set(inspect.signature(resolve_entry_execution).parameters)
    assert not names & {"strategy_id", "weapon", "blueprint_id", "cell_key", "intent"}


def test_hard_refusals_precede_the_cost_comparison():
    # 하드 거절은 비용으로 뒤집히지 않는다 — 비교가 아예 수행되지 않았음을 comparison=None
    # 으로 잠근다(측정이 아무리 우호적이어도 마찬가지).
    for overrides, reason in (
        ({"preference": EntryExecutionPreference.AGGRESSIVE_REQUIRED}, "aggressive_required"),
        ({"bid_price": 100.2, "ask_price": 100.1}, "quote_unusable"),
        (
            {"intent_expires_at": NOW + timedelta(seconds=DEFAULT_PASSIVE_MAX_WAIT_SECONDS - 1)},
            "ttl_shorter_than_passive_wait",
        ),
        ({"min_spread_bps": 500.0}, "spread_below_passive_floor"),
        (
            {"entry_band": PriceBand(low=100.2, high=101.0, reference=100.5)},
            "post_only_would_cross",
        ),
    ):
        plan = _resolve(**overrides)
        assert plan.route is EntryExecutionRoute.TAKER, overrides
        assert plan.reasons == (reason,)
        assert plan.comparison is None, overrides
        assert plan.passive_candidate is None, overrides
