from dataclasses import dataclass, replace
from datetime import timedelta

import pytest

from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.structure.models import LevelRole
from auto_trade.setup.blueprint import (
    AnchorContract,
    BlueprintCannotMaterialize,
    ScenarioBlueprint,
)
from auto_trade.setup.geometry_primitives.opinion_anchor import require_micro_anchor
from auto_trade.setup.materializer import MaterializationAction, materialize_scenario
from auto_trade.setup.registry import BlueprintRegistry
from auto_trade.strategies.confluence import combine_detections
from auto_trade.strategies.models import (
    AnchorBand,
    AnchorKind,
    EvidenceGroup,
    MicroAnchor,
    Side,
    SignalDetection,
)
from auto_trade.market_data.models import Timeframe
from auto_trade.strategies.trend_resume.L3_trendline_bounce_day.detectors import TrendlineGeometry
from auto_trade.strategies.spec import StrategySpec, StrategyState
from tests.auto_trade.setup.test_materializer import NOW, _book, _snapshot

#: 이 파일의 픽스처는 무기 **기하 산술**을 보는 것이라 구조 질의가 뜻을 갖지 않는다(밴드가
#: 가격의 2% 폭이거나 캔들 창이 ATR warm-up 에 못 미친다). U13 구조-스탑 관문을 **명시적으로**
#: 끈 채 읽는다 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다
#: (U12 ``_NO_STRUCTURE_GATE`` 와 같은 규율). 관문 계약 =
#: ``tests/auto_trade/setup/test_structural_stop_gate.py``.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)


def _anchor(**overrides) -> MicroAnchor:
    values = {
        "anchor_id": "fvg-frame-1-7",
        "kind": AnchorKind.FVG,
        "symbol": "BTCUSDT",
        "role": LevelRole.SUPPORT,
        "band": AnchorBand(99.0, 100.0, 101.0),
        "owner_strategy_id": "L1_fvg_reclaim_day",
        "frame_id": "frame-1",
        "source": "closed_candle_fvg",
        "observed_at": NOW - timedelta(minutes=45),
        "confirmed_at": NOW - timedelta(minutes=15),
        "expires_at": NOW + timedelta(hours=2),
    }
    values.update(overrides)
    return MicroAnchor(**values)


def _spec() -> StrategySpec:
    return StrategySpec(
        strategy_id="L1_fvg_reclaim_day",
        label="FVG reclaim",
        family="level",
        variant="fvg_reclaim",
        mechanism="테스트 픽스처 — 실 무기가 아니다.",
        style="day",
        detector_ids=("fvg_structure",),
        blueprint_id="L1_FVG_RECLAIM_DAY_V1",
        required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
        state=StrategyState.ACTIVE,
    )


def _two_detector_spec() -> StrategySpec:
    return replace(
        _spec(),
        detector_ids=("fvg_structure", "fvg_flow"),
        required_evidence=frozenset({EvidenceGroup.STRUCTURE}),
    )


def _detection(anchor: MicroAnchor) -> SignalDetection:
    return SignalDetection(
        detector_id="fvg_structure",
        strategy_id="L1_fvg_reclaim_day",
        symbol="BTCUSDT",
        side=Side.LONG,
        evidence_group=EvidenceGroup.STRUCTURE,
        strength=0.8,
        reliability=0.8,
        observed_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
        frame_id="frame-1",
        facts={"event": "fvg_reclaim"},
        reason="closed candle reclaimed the FVG band",
        micro_anchors=(anchor,),
        invalidation_hint="close through the FVG band",
    )


def _opinion(anchor: MicroAnchor):
    return combine_detections(
        _spec(),
        (_detection(anchor),),
        side=Side.LONG,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="fvg_reclaim",
    )


def test_micro_anchor_validates_geometry_provenance_and_causal_times() -> None:
    with pytest.raises(ValueError, match="band"):
        AnchorBand(101.0, 100.0, 99.0)
    with pytest.raises(ValueError, match="confirmed_at"):
        _anchor(confirmed_at=NOW - timedelta(hours=1))
    with pytest.raises(ValueError, match="expires_at"):
        _anchor(expires_at=NOW - timedelta(minutes=30))


@dataclass(frozen=True)
class _OpaqueGeometry:
    pattern_type: str
    pivot_price: float


def test_anchor_kind_is_open_and_micro_anchor_accepts_frozen_typed_payload() -> None:
    custom_kind = AnchorKind("pattern_invalidity")
    payload = _OpaqueGeometry("double_top", 110.0)

    anchor = _anchor(
        kind=custom_kind,
        geometry_payload=payload,
    )

    assert custom_kind.value == "pattern_invalidity"
    assert AnchorKind("pattern_invalidity") is custom_kind
    assert anchor.kind == custom_kind
    assert anchor.geometry_payload is payload
    with pytest.raises(ValueError, match="normalized"):
        AnchorKind(" pattern_invalidity ")


def test_opaque_geometry_payload_is_bound_to_opinion_identity() -> None:
    first = _anchor(
        kind=AnchorKind("pattern_neckline"),
        geometry_payload=_OpaqueGeometry("double_top", 100.0),
    )
    second = replace(
        first,
        geometry_payload=_OpaqueGeometry("double_top", 101.0),
    )

    assert _opinion(first).opinion_id != _opinion(second).opinion_id


def test_confluence_propagates_micro_anchor_and_binds_it_to_opinion_identity() -> None:
    first_anchor = _anchor()
    second_anchor = replace(first_anchor, band=AnchorBand(98.0, 99.0, 100.0))

    first = _opinion(first_anchor)
    second = _opinion(second_anchor)

    assert first.micro_anchors == (first_anchor,)
    assert first.opinion_id != second.opinion_id
    assert require_micro_anchor(first, AnchorKind.FVG) == first_anchor
    with pytest.raises(BlueprintCannotMaterialize, match="opinion_micro_anchor_missing"):
        require_micro_anchor(first, AnchorKind.PATTERN_NECKLINE)


def test_identical_micro_anchor_from_multiple_detectors_is_deduplicated() -> None:
    anchor = _anchor()
    second = replace(
        _detection(anchor),
        detector_id="fvg_flow",
        evidence_group=EvidenceGroup.VOLUME_FLOW,
    )

    opinion = combine_detections(
        _two_detector_spec(),
        (_detection(anchor), second),
        side=Side.LONG,
        symbol="BTCUSDT",
        frame_id="frame-1",
        evaluated_at=NOW,
        situation_hint="fvg_reclaim",
    )

    assert opinion.micro_anchors == (anchor,)


def test_expired_micro_anchor_forces_explicit_abstention() -> None:
    anchor = _anchor(expires_at=NOW - timedelta(minutes=1))

    opinion = _opinion(anchor)

    assert "stale_micro_anchor" in opinion.disqualifiers


def test_anchor_contract_distinguishes_mandatory_and_alternative_kinds() -> None:
    contract = AnchorContract(
        all_of=frozenset({"swing"}),
        one_of=frozenset({AnchorKind.FVG.value, AnchorKind.PATTERN_NECKLINE.value}),
    )

    assert contract.is_satisfied_by(frozenset({"swing", AnchorKind.FVG.value}))
    assert not contract.is_satisfied_by(frozenset({"swing"}))
    assert not contract.is_satisfied_by(frozenset({AnchorKind.FVG.value}))
    with pytest.raises(ValueError, match="anchor contract"):
        AnchorContract(all_of=frozenset(), one_of=frozenset())


class _MicroAnchorBlueprint(ScenarioBlueprint):
    def materialize(self, opinion, level_book, snapshot, *, target_policy=None):
        raise BlueprintCannotMaterialize("micro_anchor_reached")


def test_materializer_counts_typed_micro_anchor_for_alternative_contract() -> None:
    blueprint = _MicroAnchorBlueprint(
        blueprint_id="L1_FVG_RECLAIM_DAY_V1",
        version=1,
        owner_strategy_id="L1_fvg_reclaim_day",
        supported_sides=frozenset({Side.LONG}),
        anchor_contract=AnchorContract(
            one_of=frozenset({AnchorKind.FVG.value, AnchorKind.PATTERN_NECKLINE.value})
        ),
    )

    result = materialize_scenario(
        _opinion(_anchor()),
        _book(),
        _snapshot(),
        BlueprintRegistry((blueprint,)),
        stop_policy=_NO_STOP_GATE)

    assert result.action is MaterializationAction.REJECT
    assert result.code == "micro_anchor_reached"


def _trendline_anchor(**geometry_overrides) -> MicroAnchor:
    geometry_values = {
        "timeframe": Timeframe.M15,
        "slope_log_per_bar": 0.001,
        "intercept_log": 4.5,
        "fit_bars": 30,
        "projected_bar_index": 30,
        "touch_count": 3,
        "tolerance_price": 0.25,
        "atr_at_confirmation": 1.0,
        "swing_width": 3,
        "minimum_touches": 3,
        "slope_steps": 41,
        "fit_tolerance_atr": 0.5,
    }
    geometry_values.update(geometry_overrides)
    geometry = TrendlineGeometry(**geometry_values)
    projected = geometry.value_at(geometry.projected_bar_index)
    return MicroAnchor(
        anchor_id="trendline-frame-1-support",
        kind=AnchorKind.TRENDLINE,
        symbol="BTCUSDT",
        role=LevelRole.SUPPORT,
        band=AnchorBand(projected - 0.25, projected, projected + 0.25),
        owner_strategy_id="L3_trendline_bounce_day",
        frame_id="frame-1",
        source="closed_candle_constrained_log_trendline",
        observed_at=NOW - timedelta(hours=8),
        confirmed_at=NOW - timedelta(minutes=15),
        expires_at=NOW + timedelta(hours=2),
        geometry_payload=geometry,
    )


def test_trendline_micro_anchor_requires_replayable_projection_geometry() -> None:
    anchor = _trendline_anchor()

    assert anchor.geometry_payload is not None
    assert anchor.band.mid == pytest.approx(
        anchor.geometry_payload.value_at(anchor.geometry_payload.projected_bar_index)
    )
    with pytest.raises(ValueError, match="frozen typed"):
        replace(anchor, geometry_payload={"slope": 0.001})


def test_trendline_geometry_is_bound_to_opinion_identity_even_if_band_is_unchanged() -> None:
    first = _trendline_anchor()
    changed_geometry = replace(
        first.geometry_payload,
        slope_log_per_bar=0.002,
        intercept_log=(
            first.geometry_payload.intercept_log
            - 0.001 * first.geometry_payload.projected_bar_index
        ),
    )
    second = replace(first, geometry_payload=changed_geometry)
    spec = replace(
        _spec(),
        strategy_id="L3_trendline_bounce_day",
        label="Trendline bounce",
        detector_ids=("trendline_structure",),
        blueprint_id="L3_TRENDLINE_BOUNCE_DAY_V1",
    )

    def opinion(anchor):
        detection = replace(
            _detection(_anchor()),
            detector_id="trendline_structure",
            strategy_id="L3_trendline_bounce_day",
            micro_anchors=(anchor,),
        )
        return combine_detections(
            spec,
            (detection,),
            side=Side.LONG,
            symbol="BTCUSDT",
            frame_id="frame-1",
            evaluated_at=NOW,
            situation_hint="trendline_bounce",
        )

    assert first.band == second.band
    assert opinion(first).opinion_id != opinion(second).opinion_id
