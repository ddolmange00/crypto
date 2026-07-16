"""R6 lookahead 봉인 — builder/health/models field-gate 회귀 방지 (라운드 2).

미완성/미래/미평가 field가 HEALTHY로 통과하는 lookahead 구멍을 봉인한다.
- 미래 field 경계 = captured_at + future-skew(quality 계약 상수 공유, 이중기준 금지).
- uncontracted present field = staleness 강등 없음, `unassessed_fields`로 가시화.
- event_time=None field는 HEALTHY 스냅샷에 실릴 수 없다(직접 생성 포함).
근거: pipeline/tasks/2026-07-16_R6_observe_lookahead.md + 2렌즈(grok+codex) 검수 라운드 2.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.observe.builder import build_symbol_snapshot
from auto_trade.observe.health import (
    FUTURE_SKEW_TOLERANCE_SECONDS,
    DataHealth,
    DataHealthState,
    FieldRequirement,
    assess_fields,
)
from auto_trade.observe.models import (
    MarketConditionSet,
    MarketRegime,
    SymbolSnapshot,
    Timeframe,
)
from auto_trade.observe.quality import FieldMeta, FieldQuality, FreshnessPolicy, Observed


NOW = datetime(2026, 7, 16, 12, tzinfo=timezone.utc)


def _observed(value, event_at, *, quality=FieldQuality.VALID, received_monotonic=11.0):
    return Observed(
        value,
        FieldMeta(
            source="binance_futures_public",
            event_time=event_at,
            received_time=NOW,
            received_monotonic=received_monotonic,
            sequence=1,
            quality=quality,
        ),
    )


def _conditions():
    return MarketConditionSet(MarketRegime.TREND, frozenset(), ("trend",), NOW, 1)


def _build(fields, requirements=(), **overrides):
    values = dict(
        symbol="BTCUSDT",
        fields=fields,
        candles={},
        requirements=requirements,
        market_conditions=_conditions(),
        captured_at=NOW,
        monotonic_now=11.0,
    )
    values.update(overrides)
    return build_symbol_snapshot(**values)


def test_skew_constant_is_shared_with_quality_contract() -> None:
    """builder/models의 미래 경계 상수 = quality FreshnessPolicy 기본 skew (이중기준 금지)."""
    assert FUTURE_SKEW_TOLERANCE_SECONDS == FreshnessPolicy.max_future_skew_seconds


def test_future_field_beyond_skew_rejected() -> None:
    """event_time > captured_at + skew 인 미래 field 는 fail-closed(UNUSABLE)."""
    for future in (timedelta(seconds=2), timedelta(hours=1)):
        snapshot = _build({"mark": _observed(101.0, NOW + future)})
        assert snapshot.data_health.state is DataHealthState.UNUSABLE
        assert "mark" in snapshot.data_health.invalid_fields


def test_future_field_within_skew_is_healthy() -> None:
    """정상 시계 skew(+0.5s <= 1.0s)는 오폭하지 않는다 (quality 계약과 단일 기준)."""
    snapshot = _build(
        {"mark": _observed(101.0, NOW + timedelta(seconds=0.5))},
        requirements=(FieldRequirement("mark", 5, 5),),
    )
    assert snapshot.data_health.state is DataHealthState.HEALTHY


def test_uncontracted_stale_field_is_healthy_and_visible_as_unassessed() -> None:
    """requirement 없는 present field 는 staleness 로 강등하지 않되 unassessed 로 가시화."""
    snapshot = _build(
        {
            "mark": _observed(101.0, NOW - timedelta(seconds=1)),
            "extra": _observed(5.0, NOW - timedelta(hours=3)),
        },
        requirements=(FieldRequirement("mark", 5, 5),),
    )
    assert snapshot.data_health.state is DataHealthState.HEALTHY
    assert snapshot.data_health.unassessed_fields == ("extra",)
    assert "extra" not in snapshot.data_health.stale_fields


def test_uncontracted_future_field_still_rejected() -> None:
    """uncontracted 라도 미래 field 는 unassessed 침묵 통과가 아니라 UNUSABLE."""
    snapshot = _build(
        {
            "mark": _observed(101.0, NOW - timedelta(seconds=1)),
            "extra": _observed(5.0, NOW + timedelta(hours=1)),
        },
        requirements=(FieldRequirement("mark", 5, 5),),
    )
    assert snapshot.data_health.state is DataHealthState.UNUSABLE
    assert "extra" in snapshot.data_health.invalid_fields
    assert "extra" not in snapshot.data_health.unassessed_fields


def test_none_event_time_field_cannot_reach_healthy() -> None:
    """event_time=None field 는 builder 경유든 직접 생성이든 HEALTHY 에 실릴 수 없다."""
    none_time = Observed(
        101.0,
        FieldMeta(
            source="binance_futures_public",
            event_time=None,
            received_time=NOW,
            received_monotonic=11.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    # builder 경유: uncontracted None-time → fail-closed(UNUSABLE)
    snapshot = _build({"mark": none_time})
    assert snapshot.data_health.state is DataHealthState.UNUSABLE
    assert "mark" in snapshot.data_health.invalid_fields

    # 직접 생성 우회: HEALTHY + None-time → models 불변식이 차단
    with pytest.raises(ValueError, match="no-lookahead"):
        SymbolSnapshot(
            frame_id="frame-none-time",
            symbol="BTCUSDT",
            captured_at=NOW,
            coherent_watermark=NOW,
            fields={"mark": none_time},
            candles={},
            data_health=DataHealth(DataHealthState.HEALTHY),
            market_conditions=_conditions(),
        )


def test_duplicate_requirement_path_raises() -> None:
    """같은 path 중복 requirement = fail-closed config error (마지막 계약 덮어쓰기 금지)."""
    duplicated = (
        FieldRequirement("mark", 5, 5, required=True),
        FieldRequirement("mark", 300, 300, required=False),
    )
    with pytest.raises(ValueError, match="duplicate"):
        assess_fields(
            {"mark": _observed(101.0, NOW - timedelta(seconds=20))},
            duplicated,
            now=NOW,
            monotonic_now=11.0,
        )
    with pytest.raises(ValueError, match="duplicate"):
        _build(
            {"mark": _observed(101.0, NOW - timedelta(seconds=20))},
            requirements=duplicated,
        )


def test_unknown_field_fails_closed_when_allowlist_provided() -> None:
    """allowed_fields(O7 registry 훅) 제공 시 미선언 field present → fail-closed."""
    snapshot = _build(
        {
            "mark": _observed(101.0, NOW - timedelta(seconds=1)),
            "bogus": _observed(5.0, NOW),
        },
        requirements=(FieldRequirement("mark", 5, 5),),
        allowed_fields=frozenset({"mark"}),
    )
    assert snapshot.data_health.state is DataHealthState.UNUSABLE
    assert "bogus" in snapshot.data_health.invalid_fields


def test_unknown_field_tolerated_until_registry_wired() -> None:
    """allowed_fields 미제공(O7 field registry 배선 전) = unknown 검증 스킵 — 임시 허용.

    단 침묵 통과는 아니다: uncontracted 라서 unassessed_fields 로 가시화된다.
    O7 Task 7.5.1 registry 배선 시 allowed_fields 가 상시 공급되어 fail-closed 로 전환.
    """
    snapshot = _build(
        {
            "mark": _observed(101.0, NOW - timedelta(seconds=1)),
            "bogus": _observed(5.0, NOW),
        },
        requirements=(FieldRequirement("mark", 5, 5),),
    )
    assert snapshot.data_health.state is DataHealthState.HEALTHY
    assert snapshot.data_health.unassessed_fields == ("bogus",)


def test_healthy_implies_all_fields_within_skew_boundary() -> None:
    """§0 불변식: HEALTHY ⇒ 모든 field event_time 이 알려져 있고 captured_at+skew 이내."""
    boundary = NOW + timedelta(seconds=FUTURE_SKEW_TOLERANCE_SECONDS)
    snapshot = _build(
        {
            "mark": _observed(101.0, NOW - timedelta(seconds=1)),
            "funding": _observed(0.0001, NOW - timedelta(seconds=2)),
        },
        requirements=(
            FieldRequirement("mark", 5, 5),
            FieldRequirement("funding", 5, 5),
        ),
    )
    assert snapshot.data_health.state is DataHealthState.HEALTHY
    assert all(
        observed.meta.event_time is not None and observed.meta.event_time <= boundary
        for observed in snapshot.fields.values()
    )

    # 직접 구성: HEALTHY 인데 skew 초과 미래 field 가 섞이면 models 불변식이 차단.
    with pytest.raises(ValueError, match="captured_at"):
        SymbolSnapshot(
            frame_id="frame-lookahead",
            symbol="BTCUSDT",
            captured_at=NOW,
            coherent_watermark=NOW,
            fields={"mark": _observed(101.0, NOW + timedelta(hours=1))},
            candles={},
            data_health=DataHealth(DataHealthState.HEALTHY),
            market_conditions=_conditions(),
        )


def test_invariant_error_message_states_boundary() -> None:
    """grok S3: 에러 문구가 실제 검사 경계(captured_at + skew)를 정확히 말한다."""
    with pytest.raises(ValueError, match=r"captured_at.*future.skew"):
        SymbolSnapshot(
            frame_id="frame-msg",
            symbol="BTCUSDT",
            captured_at=NOW,
            coherent_watermark=NOW,
            fields={"mark": _observed(101.0, NOW + timedelta(hours=1))},
            candles={},
            data_health=DataHealth(DataHealthState.HEALTHY),
            market_conditions=_conditions(),
        )
