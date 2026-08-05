"""maker E — entry tick resolver 정책 분기표 잠금 (설계 SSOT §④ RED→GREEN '정책' 목록).

케이스 원천 = MAKER_WIRING_DESIGN.md RED 테스트 목록:
* fade/retest + 충분한 TTL → passive
* breakout/urgent(AGGRESSIVE_REQUIRED) → taker
* crossed post-only → passive 금지
* short TTL → taker
* strategy ID 가 달라도 동일 trigger semantics 면 동일 결과 — resolver 입력에 전략
  식별자 자체가 없음을 API 로 잠근다.
"""

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.entry.execution_policy import (
    DEFAULT_PASSIVE_MAX_WAIT_SECONDS,
    EntryExecutionPlan,
    EntryExecutionRoute,
    resolve_entry_execution,
)
from auto_trade.scenario.models import EntryExecutionPreference, PriceBand
from auto_trade.strategy.models import Side

NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)
FAR_EXPIRY = NOW + timedelta(minutes=15)
BAND = PriceBand(low=99.0, high=101.0, reference=100.0)


def _resolve(**overrides):
    values = dict(
        preference=EntryExecutionPreference.PASSIVE_PREFERRED,
        side=Side.LONG,
        entry_band=BAND,
        bid_price=99.9,
        ask_price=100.1,
        now=NOW,
        intent_expires_at=FAR_EXPIRY,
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
