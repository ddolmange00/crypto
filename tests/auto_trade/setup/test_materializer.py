from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.structure.models import (
    Level,
    LevelBook,
    LevelBookQuality,
    LevelEvidence,
    LevelKind,
    LevelProvenance,
    LevelRole,
)
from auto_trade.market_data.health import DataHealth, DataHealthState
from auto_trade.market_data.models import (
    MarketConditionSet,
    MarketOverlay,
    MarketRegime,
    OBSERVE_ONLY_OVERLAYS,
    SymbolSnapshot,
)
from auto_trade.market_data.quality import FieldMeta, FieldQuality, Observed
from auto_trade.strategies.trend_resume.A_pullback_swing.blueprint import PullbackSwingBlueprint
from auto_trade.strategies.breakout.B_breakout_day.blueprint import BreakoutDayBlueprint
from auto_trade.strategies.failed_auction.S_sweep_reversal_swing.blueprint import SweepReversalSwingBlueprint
from auto_trade.setup.structure_location import StructureLocationPolicy
from auto_trade.setup.materializer import (
    PASSIVE_OBSERVE_CODE,
    MaterializationAction,
    materialize_scenario,
)
from auto_trade.setup.geometry_primitives.structural_stop import StructuralStopPolicy
from auto_trade.setup.geometry_primitives.structural_target import StructuralTargetPolicy
from auto_trade.setup.registry import BlueprintRegistry
from auto_trade.strategies.models import (
    EvidenceGroup,
    OpinionDisposition,
    Side,
    SignalDetection,
    StrategyOpinion,
)
from auto_trade.strategies.spec import StrategyState
from tests.auto_trade.weapon_fixtures import repartition_by_mark


#: 이 파일의 픽스처 스냅샷은 **캔들을 싣지 않는다**(``candles={}``) — U13 구조-스탑 관문은
#: 트리거 TF ATR 이라는 자가 없으면 ``structural_stop:no_atr`` 로 DEFER 한다. 이 파일이 검증
#: 하는 것은 물질화 경계의 *다른* 계약들(오버레이·정체성·목표 정책·로스터 상태)이므로 그
#: 관문을 **명시적으로** 끈 채 읽는다(U12 게이트를 끄는 ``_NO_STRUCTURE_GATE`` 와 같은
#: 규율 — 기본값이 조용히 꺼지는 것이 아니라 호출부가 사유와 함께 선택한다).
#: 관문 자체의 계약은 ``tests/auto_trade/setup/test_structural_stop_gate.py`` 가 잠근다.
_NO_STOP_GATE = StructuralStopPolicy(enforced=False)
_materialize_scenario = materialize_scenario


def materialize_scenario(*args, **kwargs):  # noqa: F811 - 위 주석의 명시적 비활성 래퍼
    kwargs.setdefault("stop_policy", _NO_STOP_GATE)
    return _materialize_scenario(*args, **kwargs)
# U12b: 이 파일의 두 테스트는 **앵커/목표 선택**이 주제이지 진입 위치 게이트가 아니다.
# 픽스처 레벨 밴드는 가격의 2% 폭이라(``test_pilot_detectors._level`` docstring 이 인정하는
# 미산출 기하) 상대 runway 하한(m x 스톱 거리)이 늘 물린다. 게이트 거동은
# ``test_structure_location_gate.py`` 가 실좌표로 검증한다 — 여기서는 상대 항만 끄고
# (비용 하한은 그대로) 선택 로직을 본다.
_SELECTION_ONLY_GATE = StructureLocationPolicy(room_floor_multiple=0.0)


NOW = datetime(2026, 7, 16, 12, tzinfo=timezone.utc)


def _level(level_id, role, lo, mid, hi, *, touches=3):
    """SWING level in PRODUCER shape (F9, 2026-07-26): ``uncertainty=(hi-lo)/2`` and
    ``base_strength=n/(n+1)``. The old fixture invented ``uncertainty=0.25`` on a 2.0-wide band (4x
    off), and the invalidation boundary is derived from exactly that field. Band width vs the
    round-trip-fee cap is a known residual — see the note in
    ``tests/auto_trade/strategies/test_pilot_detectors.py::_level``.
    """
    return Level(
        id=level_id,
        symbol="BTCUSDT",
        role=role,
        kind=LevelKind.SWING,
        lo=lo,
        mid=mid,
        hi=hi,
        base_strength=touches / (touches + 1),
        uncertainty=(hi - lo) / 2,
        evidence=LevelEvidence(
            touch_count=touches, age_bars=4, source_families=frozenset({"swing"})
        ),
        provenance=(
            LevelProvenance("swing_pivot_cluster", "1h", NOW, NOW, "frame-1"),
        ),
    )


def _book(quality=LevelBookQuality.VALID):
    return LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-1",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="levels-v1",
        supports=(
            _level("support-deep", LevelRole.SUPPORT, 95.0, 96.0, 97.0),
            _level("support-entry", LevelRole.SUPPORT, 99.0, 100.0, 101.0),
        ),
        resistances=(
            _level("resistance-target", LevelRole.RESISTANCE, 109.0, 110.0, 111.0),
        ),
        nodes=(),
        quality=quality,
    )


def _book_at_mark(mark, quality=LevelBookQuality.VALID):
    """``_book()`` with the partition ``build_level_book`` would emit at ``mark``.

    ``_book()``'s pinned roles are only truthful for a mark in ``(100, 110]``; used with any other
    mark it describes a state the producer cannot reach. The rule and why it matters live in
    ``weapon_fixtures.repartition_by_mark``.
    """
    return repartition_by_mark(_book(quality), mark)


def _snapshot(
    *,
    frame_id="frame-1",
    health=DataHealthState.HEALTHY,
    overlays=(),
    regime=MarketRegime.TREND,
    mark_value=103.0,
):
    mark = Observed(
        mark_value,
        FieldMeta(
            source="binance_futures_public",
            event_time=NOW,
            received_time=NOW,
            received_monotonic=1.0,
            sequence=None,
            quality=FieldQuality.VALID,
        ),
    )
    return SymbolSnapshot(
        frame_id=frame_id,
        symbol="BTCUSDT",
        captured_at=NOW,
        coherent_watermark=NOW,
        fields={"mark": mark},
        candles={},
        data_health=DataHealth(health),
        market_conditions=MarketConditionSet(
            regime,
            frozenset(overlays),
            ("trend_structure",),
            NOW,
            1,
        ),
    )


def _opinion(
    *,
    disposition=OpinionDisposition.CANDIDATE,
    blueprint_id="A_PULLBACK_SWING_V1",
    strategy_id="A_pullback_swing",
    side=Side.LONG,
    situation_hint="trend_pullback",
    anchor_hints=None,
):
    if anchor_hints is None:
        anchor_hints = {
            ("A_pullback_swing", Side.LONG): ("support-entry",),
            ("A_pullback_swing", Side.SHORT): ("resistance-entry",),
            ("B_breakout_day", Side.LONG): ("broken-resistance",),
            ("B_breakout_day", Side.SHORT): ("support-entry",),
            ("S_sweep_reversal_swing", Side.LONG): ("support-entry",),
            ("S_sweep_reversal_swing", Side.SHORT): ("resistance-entry",),
        }.get((strategy_id, side), ("support-entry",))
    detection = SignalDetection(
        detector_id=f"{strategy_id}-structure",
        strategy_id=strategy_id,
        symbol="BTCUSDT",
        side=side,
        evidence_group=EvidenceGroup.STRUCTURE,
        strength=0.85,
        reliability=0.8,
        observed_at=NOW,
        expires_at=NOW + timedelta(minutes=5),
        frame_id="frame-1",
        facts={"higher_low": True},
        reason="trend pullback reached structural support",
        anchor_hints=anchor_hints,
        invalidation_hint="close below deeper support",
    )
    return StrategyOpinion(
        opinion_id="opinion-1",
        strategy_id=strategy_id,
        blueprint_id=blueprint_id,
        frame_id="frame-1",
        symbol="BTCUSDT",
        side=side,
        style="swing",
        situation_hint=situation_hint,
        detections=(detection,) if disposition is OpinionDisposition.CANDIDATE else (),
        group_scores={EvidenceGroup.STRUCTURE: 0.85},
        anchor_hints=anchor_hints,
        invalidation_intent="close below deeper support",
        reason="candidate" if disposition is OpinionDisposition.CANDIDATE else "no edge",
        disqualifiers=(),
        disposition=disposition,
    )


def _registry():
    return BlueprintRegistry(
        (
            PullbackSwingBlueprint(),
            BreakoutDayBlueprint(),
            SweepReversalSwingBlueprint(),
        )
    )


def test_exact_pullback_blueprint_materializes_level_owned_geometry():
    result = materialize_scenario(_opinion(), _book(), _snapshot(), _registry())

    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate is not None
    assert candidate.blueprint_id == "A_PULLBACK_SWING_V1"
    assert candidate.legs[0].anchor_id == "support-entry"
    assert candidate.invalidation.anchor_id == "support-deep"
    assert candidate.payoff.targets[0].anchor_id == "resistance-target"
    assert candidate.invalidation.boundary < candidate.legs[0].band.low
    assert "qty" not in candidate.__dataclass_fields__


@pytest.mark.parametrize("side", [Side.LONG, Side.SHORT])
@pytest.mark.parametrize("gap,keeps_add", [(0.3, True), (0.25, False)])
def test_runtime_ladder_policy_deepens_or_honestly_downgrades(side, gap, keeps_add):
    from auto_trade.setup.geometry_primitives.ladder import (
        LadderConfig, LadderPolicy, add_rung_band,
    )
    from auto_trade.setup.models import AllocationPlan, LegRole, PriceBand

    class _NarrowPullback(PullbackSwingBlueprint):
        def materialize(self, opinion, level_book, snapshot, *, target_policy=None):
            candidate = super().materialize(
                opinion, level_book, snapshot, target_policy=target_policy,
            )
            entry = PriceBand(100.0, 100.1, 100.05) if side is Side.LONG else PriceBand(99.9, 100.0, 99.95)
            boundary = 100.0 - gap if side is Side.LONG else 100.0 + gap
            rung = PriceBand(*add_rung_band(side, entry, boundary, LadderConfig()))
            return replace(
                candidate,
                legs=tuple(replace(leg, band=rung if leg.role is LegRole.ADD else entry)
                           for leg in candidate.legs),
                invalidation=replace(candidate.invalidation, boundary=boundary, noise_buffer=gap),
            )

    book = replace(
        _book(),
        supports=(
            _level("support-deep", LevelRole.SUPPORT, 99.65, 99.7, 99.75),
            _level("support-entry", LevelRole.SUPPORT, 100.0, 100.05, 100.1),
        ),
    ) if side is Side.LONG else replace(
        _book(),
        supports=(_level("support-target", LevelRole.SUPPORT, 89.0, 90.0, 91.0),),
        resistances=(
            _level("resistance-entry", LevelRole.RESISTANCE, 99.9, 99.95, 100.0),
            _level("resistance-high", LevelRole.RESISTANCE, 100.15, 100.2, 100.25),
        ),
    )
    registry = BlueprintRegistry((_NarrowPullback(),))
    args = (_opinion(side=side), book, _snapshot(mark_value=103.0 if side is Side.LONG else 99.5), registry)
    baseline = materialize_scenario(*args, structure_policy=_SELECTION_ONLY_GATE).candidate
    cost = 0.0012
    policy = LadderPolicy(cost * 1.5)
    result = materialize_scenario(
        *args, structure_policy=_SELECTION_ONLY_GATE, ladder_policy=policy,
    )
    assert result.action is MaterializationAction.MATERIALIZED, result.code
    candidate = result.candidate
    assert baseline is not None and len(baseline.legs) == 2
    leg1 = candidate.legs[0]
    reference = min(leg1.band.low, leg1.band.reference) if side is Side.LONG else max(leg1.band.high, leg1.band.reference)
    old_adverse = baseline.legs[1].band.high if side is Side.LONG else baseline.legs[1].band.low
    assert abs(reference - old_adverse) < cost * old_adverse
    assert candidate.input_digest != baseline.input_digest
    assert candidate.scenario_id != baseline.scenario_id
    assert leg1 == baseline.legs[0]
    if keeps_add:
        assert len(candidate.legs) == 2
        rung = candidate.legs[1].band
        adverse = rung.high if side is Side.LONG else rung.low
        assert abs(reference - adverse) >= policy.min_rung_improvement_fraction * reference
        # The unchanged 06 gate prices the full round trip at the adverse ADD price.
        assert abs(reference - adverse) > cost * adverse
        margin = LadderConfig().boundary_margin_frac * gap
        if side is Side.LONG:
            assert candidate.invalidation.boundary + margin < rung.low < rung.high < reference
        else:
            assert reference < rung.low < rung.high < candidate.invalidation.boundary - margin
        assert rung.high - rung.low == pytest.approx(baseline.legs[1].band.high - baseline.legs[1].band.low)
        assert candidate.allocation == baseline.allocation
    else:
        assert candidate.legs == (baseline.legs[0],)
        assert candidate.allocation == AllocationPlan(
            {LegRole.LEG1: leg1.allocation_frac}, 1.0 - leg1.allocation_frac,
            "ladder_geometry_unavailable:ladder_economics_under_fee_floor",
        )


def test_zero_ladder_policy_is_byte_identical_and_none_is_untouched(monkeypatch):
    from auto_trade.storage.scenario_store import serialize_candidate
    from auto_trade.setup import materializer
    from auto_trade.setup.geometry_primitives.ladder import LadderPolicy, apply_ladder_economics

    args = (_opinion(), _book(), _snapshot(), _registry())
    default = materialize_scenario(*args).candidate
    zero = materialize_scenario(*args, ladder_policy=LadderPolicy(0.0)).candidate
    assert default is not None and zero is not None
    with monkeypatch.context() as patch:
        patch.setattr(materializer, "apply_ladder_economics", lambda candidate, policy: candidate)
        legacy = materialize_scenario(*args).candidate
    assert serialize_candidate(default) == serialize_candidate(zero) == serialize_candidate(legacy)
    assert apply_ladder_economics(default, LadderPolicy(0.0)) is default
    forbidden = replace(default, second_entry="NONE")
    assert apply_ladder_economics(forbidden, LadderPolicy(0.5)) is forbidden


def test_birth_charter_policy_survives_durable_marker_round_trip(tmp_path):
    import json
    import sqlite3

    from auto_trade.storage.effect_store import PositionMarker, SqliteEffectStore
    from auto_trade.position.charter import (
        CharterBook,
        charter_digest,
        effective_be_earn_r,
        load_charter,
        resolve_management_charter,
        serialize_charter,
    )
    from auto_trade.setup.models import ManagementCharterSpec

    candidate = materialize_scenario(_opinion(), _book(), _snapshot(), _registry()).candidate
    assert candidate is not None and candidate.payoff.exit_policy is not None
    # Explicit birth declaration: this fixture has no candles for materializer ATR.
    spec = ManagementCharterSpec(
        thesis_kind=candidate.payoff.exit_policy.thesis_kind,
        exit_style=candidate.payoff.exit_policy.style,
        kind_giveback_mult=1.0, add_units=1, add_size_ratios=(1.0,),
        thesis_timeframe="1h", thesis_atr=2.0, atr_period=14,
        birth_regime=MarketRegime.TREND.value, max_holding_seconds=3600,
        breakeven_min_r=1.25, tp1_target=candidate.payoff.targets[0],
        runner_policy="structure_trail",
    )
    book = CharterBook(
        proof_r=0.5, giveback_cap_r=0.5, be_earn_r=1.5,
        min_bars_before_breakeven=3, noise_floor_atr_mult=0.5,
        noise_floor_fee_mult=1.0, round_trip_cost_fraction=0.0012,
        manage_timeframe_seconds=180,
    )
    charter = resolve_management_charter(
        spec, book, entry_price=100.0, stop_distance=2.0, invalidation_boundary=98.0,
    )
    assert charter is not None
    document, digest = serialize_charter(charter), charter_digest(charter)
    payload = json.loads(document)
    assert payload["be_earn_r"] == spec.breakeven_min_r
    assert payload["tp1_target"] is not None
    assert payload["runner_policy"] == spec.runner_policy
    path = tmp_path / "charter.sqlite3"
    connection = sqlite3.connect(path)
    try:
        # Isolate the real marker writer; no execution events or runtime store.
        with connection:
            connection.execute(
                "CREATE TABLE shadow_account_positions "
                "(position_id TEXT PRIMARY KEY, charter_json TEXT, charter_digest TEXT)"
            )
            connection.execute(
                "INSERT INTO shadow_account_positions (position_id) VALUES ('s2b')"
            )
            for kind, text in (("charter", document), ("charter_digest", digest)):
                marker = PositionMarker("s2b", kind, NOW, text=text)
                SqliteEffectStore._apply_position_marker(connection, marker)
                SqliteEffectStore._apply_position_marker(connection, marker)
                SqliteEffectStore._apply_position_marker(
                    connection, replace(marker, text="must_not_replace_birth_value")
                )
    finally:
        connection.close()
    connection = sqlite3.connect(path)
    try:
        restored_document, restored_digest = connection.execute(
            "SELECT charter_json, charter_digest FROM shadow_account_positions WHERE position_id='s2b'"
        ).fetchone()
    finally:
        connection.close()
    restored, reason = load_charter(
        restored_document, noise_floor_atr_mult=book.noise_floor_atr_mult,
    )
    assert reason is None and restored is not None
    assert restored.breakeven_min_r == spec.breakeven_min_r != book.be_earn_r
    assert effective_be_earn_r(restored, book.be_earn_r) == spec.breakeven_min_r
    assert restored.tp1_target == spec.tp1_target
    assert restored.runner_policy == spec.runner_policy
    assert serialize_charter(restored) == restored_document == document
    assert charter_digest(restored) == restored_digest == digest
    assert load_charter(None, noise_floor_atr_mult=book.noise_floor_atr_mult) == (None, None)
    assert effective_be_earn_r(None, book.be_earn_r) == book.be_earn_r


def test_runtime_target_policy_pushes_selection_to_the_next_structure():
    near = _level("near-runtime-fee", LevelRole.RESISTANCE, 103.30, 103.35, 103.40)
    far = _level("far-clearing-fee", LevelRole.RESISTANCE, 104.00, 104.05, 104.10)
    base = _book()
    book = LevelBook(
        symbol=base.symbol,
        frame_id=base.frame_id,
        as_of=base.as_of,
        watermark=base.watermark,
        config_fingerprint=base.config_fingerprint,
        supports=base.supports,
        resistances=(far, near),
        nodes=base.nodes,
        quality=base.quality,
    )
    # 손익분기 하한이 near(mark 대비 +0.291%)는 죽이고 far(+0.971%)는 살리는 요율. 왕복 수수료
    # 0.0048 + 다리당 지연 1bp -> LONG 하한 약 0.500% (교정 2차 1: 하한은 임의 배수가 아니라
    # 손익분기 그 자체이므로, 요율을 바꾸면 하한이 그 산술로 따라 움직인다).
    policy = StructuralTargetPolicy(round_trip_fee_fraction=0.0048)

    result = materialize_scenario(
        _opinion(),
        book,
        _snapshot(mark_value=103.0),
        _registry(),
        target_policy=policy,
        structure_policy=_SELECTION_ONLY_GATE,
    )

    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate.payoff.targets[0].anchor_id == "far-clearing-fee"


def test_runtime_target_policy_is_bound_into_authoritative_candidate_identity():
    """A fee-policy change cannot collide with a differently shaped persisted ladder."""
    low_fee = materialize_scenario(
        _opinion(),
        _book(),
        _snapshot(),
        _registry(),
        target_policy=StructuralTargetPolicy(
            round_trip_fee_fraction=0.0001,
            max_cost_to_reward=0.33,
        ),
    ).candidate
    high_fee = materialize_scenario(
        _opinion(),
        _book(),
        _snapshot(),
        _registry(),
        target_policy=StructuralTargetPolicy(
            round_trip_fee_fraction=0.010,
            max_cost_to_reward=0.33,
        ),
    ).candidate

    assert low_fee is not None and high_fee is not None
    assert low_fee.payoff.targets[0].anchor_id == high_fee.payoff.targets[0].anchor_id
    # S03 교정 3차 C: 요율은 rung 의 **존재**를 더 이상 결정하지 않는다 — 사다리는 구조만
    # 선언하고 실익은 06 ADD 레인이 판정한다. 100 배 요율 차이에도 두 도면의 다리 수는 같다.
    assert len(low_fee.legs) == 2
    assert len(high_fee.legs) == 2
    assert low_fee.legs[1].band == high_fee.legs[1].band
    # 그래도 정체는 갈라져야 한다 — 요율은 후속 판정(목표 선택·06 비용)에 들어가므로 저장된
    # 도면이 다른 요율의 도면으로 오인되면 안 된다.
    assert low_fee.input_digest != high_fee.input_digest
    assert low_fee.scenario_id != high_fee.scenario_id


def test_invalid_blueprint_geometry_becomes_a_typed_reject_not_an_exception():
    class _InvalidStopPullback(PullbackSwingBlueprint):
        def materialize(self, opinion, level_book, snapshot, *, target_policy=None):
            candidate = super().materialize(
                opinion,
                level_book,
                snapshot,
                target_policy=target_policy,
            )
            return replace(
                candidate,
                invalidation=replace(candidate.invalidation, boundary=102.0),
            )

    result = materialize_scenario(
        _opinion(),
        _book(),
        _snapshot(),
        BlueprintRegistry((_InvalidStopPullback(),)),
    )

    assert result.action is MaterializationAction.REJECT
    assert result.code == "long_invalidation_geometry_invalid"


def test_pullback_short_uses_resistance_entry_and_support_target() -> None:
    book = LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-1",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="levels-v1",
        supports=(_level("support-target", LevelRole.SUPPORT, 89.0, 90.0, 91.0),),
        resistances=(
            _level("resistance-entry", LevelRole.RESISTANCE, 104.0, 105.0, 106.0),
            _level("resistance-high", LevelRole.RESISTANCE, 109.0, 110.0, 111.0),
        ),
        nodes=(),
        quality=LevelBookQuality.VALID,
    )
    result = materialize_scenario(
        _opinion(side=Side.SHORT), book, _snapshot(mark_value=103.0), _registry()
    )
    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate.legs[0].anchor_id == "resistance-entry"
    assert result.candidate.invalidation.anchor_id == "resistance-high"
    assert result.candidate.payoff.targets[0].anchor_id == "support-target"


def test_breakout_blueprint_retests_broken_resistance_not_pullback_support() -> None:
    book = LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-1",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="levels-v1",
        # ROLE FOLLOWS THE MARK (levels/book.py). At mark=115 a level at 110 is BELOW the mark, so a
        # real LevelBook files it under ``supports`` — it is a FORMER resistance that the accepted
        # break flipped. The previous fixture put it in ``resistances``, a state the production book
        # cannot produce, and that impossible state is what let the weapon's role requirement look
        # satisfiable while it materialised nothing live (2026-08-10).
        # ``old-support`` stays in the same partition on purpose: the assertion below now proves the
        # blueprint picks the level the OPINION anchored, not merely "some support".
        supports=(
            _level("old-support", LevelRole.SUPPORT, 99.0, 100.0, 101.0),
            _level("broken-resistance", LevelRole.SUPPORT, 109.0, 110.0, 111.0),
        ),
        resistances=(
            _level("breakout-target", LevelRole.RESISTANCE, 119.0, 120.0, 121.0),
        ),
        nodes=(),
        quality=LevelBookQuality.VALID,
    )
    result = materialize_scenario(
        _opinion(
            strategy_id="B_breakout_day",
            blueprint_id="B_BREAKOUT_DAY_V1",
            situation_hint="breakout_retest",
        ),
        book,
        _snapshot(regime=MarketRegime.TRANSITION, mark_value=115.0),
        _registry(),
    )
    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate.legs[0].anchor_id == "broken-resistance"
    assert result.candidate.payoff.targets[0].anchor_id == "breakout-target"
    assert result.candidate.blueprint_id == "B_BREAKOUT_DAY_V1"


def test_sweep_reversal_blueprint_uses_swept_range_edge_and_reclaim_trigger() -> None:
    result = materialize_scenario(
        _opinion(
            strategy_id="S_sweep_reversal_swing",
            blueprint_id="S_SWEEP_REVERSAL_SWING_V1",
            situation_hint="liquidity_sweep_reclaim",
        ),
        _book(),
        _snapshot(regime=MarketRegime.RANGE),
        _registry(),
    )
    assert result.action is MaterializationAction.MATERIALIZED
    candidate = result.candidate
    assert candidate.legs[0].anchor_id == "support-entry"
    assert candidate.legs[0].trigger.event == "liquidity_sweep_reclaim"
    assert candidate.invalidation.anchor_id == "support-entry"
    assert candidate.blueprint_id == "S_SWEEP_REVERSAL_SWING_V1"


def test_sweep_reversal_blueprint_also_materializes_in_transition() -> None:
    """S 의 레짐 계약은 SPEC 과 같아야 한다 — {RANGE, TRANSITION} (2026-09-05 감사 accepted).

    종전 도면은 ``primary_regime is not RANGE`` 로 TRANSITION 프레임의 후보를 전량 DEFER 했는데,
    같은 무기의 SPEC(``allowed_regimes``)과 detector(``usable(regimes=...)``)는 둘 다 TRANSITION 을
    허용한다 — 즉 detector 가 낸 의견을 도면이 되받아 버리는 자기모순이었다.
    """
    from auto_trade.strategies.failed_auction.S_sweep_reversal_swing.manifest import SPEC as SWEEP_SPEC

    assert SWEEP_SPEC.allowed_regimes == frozenset(
        {MarketRegime.RANGE, MarketRegime.TRANSITION}
    )
    for regime in sorted(SWEEP_SPEC.allowed_regimes, key=lambda item: item.value):
        result = materialize_scenario(
            _opinion(
                strategy_id="S_sweep_reversal_swing",
                blueprint_id="S_SWEEP_REVERSAL_SWING_V1",
                situation_hint="liquidity_sweep_reclaim",
            ),
            _book(),
            _snapshot(regime=regime),
            _registry(),
        )
        assert result.action is MaterializationAction.MATERIALIZED, regime

    # 계약 밖 레짐은 여전히 fail-closed 다(넓힌 것이 아니라 SPEC 에 맞춘 것이다).
    blocked = materialize_scenario(
        _opinion(
            strategy_id="S_sweep_reversal_swing",
            blueprint_id="S_SWEEP_REVERSAL_SWING_V1",
            situation_hint="liquidity_sweep_reclaim",
        ),
        _book(),
        _snapshot(regime=MarketRegime.TREND),
        _registry(),
    )
    assert blocked.action is MaterializationAction.DEFER
    assert blocked.code == "sweep_reversal_regime_unsupported"


# ── 관측 전용(PASSIVE_OBSERVE) 정지선 ─────────────────────────────────────────────


@pytest.mark.parametrize(
    ("state", "materializes"),
    (
        (StrategyState.ACTIVE, True),
        (StrategyState.PASSIVE_OBSERVE, False),
        (StrategyState.DISABLED_MAINTENANCE, False),
    ),
)
def test_only_an_active_weapon_may_materialize(state, materializes) -> None:
    result = materialize_scenario(
        _opinion(), _book(), _snapshot(), _registry(), strategy_state=state
    )
    if materializes:
        assert result.action is MaterializationAction.MATERIALIZED
        assert result.candidate is not None
        return
    assert result.action is MaterializationAction.REJECT
    assert result.code == PASSIVE_OBSERVE_CODE
    assert result.candidate is None


def test_passive_stop_precedes_the_data_and_geometry_gates() -> None:
    """관측 전용 셀의 사유 코드는 시장 상태에 흔들리지 않는다 — 원장에 한 가지 뜻만 남는다.

    데이터 품질/오버레이/기하 게이트보다 앞에 서므로, 같은 무기의 PASSIVE 셀은 프레임이
    나쁘든 좋든 ``reject:passive_observe`` 하나로 기록된다(런 압축·집계가 갈라지지 않는다).
    """
    for snapshot in (
        _snapshot(),
        _snapshot(health=DataHealthState.UNUSABLE),
        _snapshot(overlays=(MarketOverlay.DERIVATIVE_DISLOCATION,)),
    ):
        result = materialize_scenario(
            _opinion(),
            _book(LevelBookQuality.DEGRADED),
            snapshot,
            _registry(),
            strategy_state=StrategyState.PASSIVE_OBSERVE,
        )
        assert result.action is MaterializationAction.REJECT
        assert result.code == PASSIVE_OBSERVE_CODE

    # 다만 **의견 자체가 기권**이면 그 사실이 먼저다 — 관측 전용이 기권 사유를 덮지 않는다.
    abstained = materialize_scenario(
        _opinion(disposition=OpinionDisposition.ABSTAIN),
        _book(),
        _snapshot(),
        _registry(),
        strategy_state=StrategyState.PASSIVE_OBSERVE,
    )
    assert abstained.code == "opinion_abstained"


def test_materializer_refuses_an_untyped_strategy_state() -> None:
    with pytest.raises(TypeError, match="StrategyState"):
        materialize_scenario(
            _opinion(), _book(), _snapshot(), _registry(), strategy_state="active"
        )


@pytest.mark.parametrize(
    ("opinion", "book", "snapshot", "action", "code"),
    (
        (_opinion(disposition=OpinionDisposition.ABSTAIN), _book(), _snapshot(), MaterializationAction.REJECT, "opinion_abstained"),
        (_opinion(), _book(), _snapshot(frame_id="other"), MaterializationAction.REJECT, "frame_mismatch"),
        (_opinion(), _book(LevelBookQuality.DEGRADED), _snapshot(), MaterializationAction.DEFER, "level_book_degraded"),
        (_opinion(), _book(), _snapshot(health=DataHealthState.UNUSABLE), MaterializationAction.DEFER, "data_unusable"),
        (_opinion(), _book(), _snapshot(overlays=(MarketOverlay.DERIVATIVE_DISLOCATION,)), MaterializationAction.DEFER, "market_state_unsupported"),
    ),
)
def test_materializer_fails_closed_with_typed_disposition(
    opinion, book, snapshot, action, code
):
    result = materialize_scenario(opinion, book, snapshot, _registry())
    assert result.action is action
    assert result.code == code
    assert result.candidate is None


def test_strategy_blueprint_mismatch_is_rejected_without_generic_fallback():
    result = materialize_scenario(
        _opinion(blueprint_id="GENERIC_FALLBACK"), _book(), _snapshot(), _registry()
    )
    assert result.action is MaterializationAction.REJECT
    assert result.code == "strategy_blueprint_mismatch"
    assert result.candidate is None


def test_pullback_blueprint_consumes_exact_opinion_anchor_not_nearest_mark_level():
    result = materialize_scenario(
        _opinion(anchor_hints=("support-deep",)), _book(), _snapshot(), _registry(),
        structure_policy=_SELECTION_ONLY_GATE,
    )
    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate.legs[0].anchor_id == "support-deep"


def test_blueprint_rejects_unknown_opinion_anchor_without_nearest_level_fallback():
    result = materialize_scenario(
        _opinion(anchor_hints=("unknown-level",)), _book(), _snapshot(), _registry()
    )
    assert result.action is MaterializationAction.REJECT
    assert result.code == "opinion_anchor_missing"


def test_breakout_blueprint_rejects_exact_anchor_that_price_has_not_broken():
    book = LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-1",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="levels-v1",
        # "아직 돌파되지 않음" 을 실제 LevelBook 이 만들 수 있는 상태로 표현한다: 밴드가 마크를
        # 걸친 레벨. mark=115 에서 hi=116 이면 종가가 그 위로 수용된 적이 없다는 뜻이므로 blueprint 의
        # ``entry.hi >= mark`` 가드가 정확히 이것을 거부해야 한다. (구 픽스처는 마크 위 레벨을
        # 앵커로 줬는데, 그건 진짜 LevelBook 에서는 애초에 SUPPORT 파티션에 없어 이 가드가 아니라
        # 앵커 조회에서 걸린다 — 가드를 검증하지 못하는 배치였다.)
        supports=(
            _level("old-support", LevelRole.SUPPORT, 99.0, 100.0, 101.0),
            _level("straddling-level", LevelRole.SUPPORT, 112.0, 114.0, 116.0),
        ),
        resistances=(
            _level("future-resistance", LevelRole.RESISTANCE, 119.0, 120.0, 121.0),
        ),
        nodes=(),
        quality=LevelBookQuality.VALID,
    )
    result = materialize_scenario(
        _opinion(
            strategy_id="B_breakout_day",
            blueprint_id="B_BREAKOUT_DAY_V1",
            situation_hint="breakout_retest",
            anchor_hints=("straddling-level",),
        ),
        book,
        _snapshot(regime=MarketRegime.TRANSITION, mark_value=115.0),
        _registry(),
    )

    assert result.action is MaterializationAction.REJECT
    assert result.code == "opinion_anchor_not_broken"


def test_breakout_materializes_only_on_a_book_the_producer_could_have_emitted():
    """재발 감사 (2026-08-10) — B_breakout_day 를 라이브에서 0건으로 만든 **픽스처 모양**을 잠근다.

    ``LevelBook`` 은 role 을 마크로 배정한다. 그러므로 수용된 돌파는 자기 레벨을 마크 **아래**로
    보내고 책은 그것을 ``supports`` 에 넣는다. 그 레벨을 ``resistances`` 에 고정한 픽스처는 생산자가
    도달할 수 없는 상태이고, 구 무기는 **오직 그 상태에서만** 재료화됐다 — 스위트는 초록인데 라이브
    시나리오는 0건이었다.

    두 방향을 모두 못박는다:
      * 마크 정합 책(프로덕션이 넘길 수 있는 유일한 모양) -> MATERIALIZED
      * 마크 불일치 책(구 픽스처 모양)                    -> 앵커 조회 실패

    두 번째가 **재발 신호**다. 누군가 role 을 마크와 무관하게 다시 고정하면, 초록이 증거이기를
    멈춘 그 순간 이 테스트가 그렇다고 말한다.
    """
    mark = 115.0
    base = replace(
        _book(),
        supports=(
            _level("old-support", LevelRole.SUPPORT, 99.0, 100.0, 101.0),
            _level("broken-resistance", LevelRole.SUPPORT, 109.0, 110.0, 111.0),
            _level("breakout-target", LevelRole.SUPPORT, 119.0, 120.0, 121.0),
        ),
        resistances=(),
    )
    producible = repartition_by_mark(base, mark)
    # 전제 실증: 규칙이 실제로 돌파된 레벨만 마크 아래로 내린다.
    assert {level.id for level in producible.supports} == {
        "old-support",
        "broken-resistance",
    }
    assert {level.id for level in producible.resistances} == {"breakout-target"}

    broken = next(
        level for level in producible.supports if level.id == "broken-resistance"
    )
    impossible = replace(
        producible,
        supports=tuple(
            level for level in producible.supports if level.id != "broken-resistance"
        ),
        resistances=tuple(
            sorted(
                producible.resistances
                + (replace(broken, role=LevelRole.RESISTANCE),),
                key=lambda level: level.mid,
            )
        ),
    )

    opinion = _opinion(
        strategy_id="B_breakout_day",
        blueprint_id="B_BREAKOUT_DAY_V1",
        situation_hint="breakout_retest",
    )
    snapshot = _snapshot(regime=MarketRegime.TRANSITION, mark_value=mark)

    live = materialize_scenario(opinion, producible, snapshot, _registry())
    assert live.action is MaterializationAction.MATERIALIZED
    assert live.candidate.legs[0].anchor_id == "broken-resistance"

    masked = materialize_scenario(opinion, impossible, snapshot, _registry())
    assert masked.action is MaterializationAction.REJECT
    assert masked.code == "opinion_anchor_missing"


def test_breakdown_blueprint_rejects_exact_anchor_that_price_has_not_broken():
    book = LevelBook(
        symbol="BTCUSDT",
        frame_id="frame-1",
        as_of=NOW,
        watermark=NOW,
        config_fingerprint="levels-v1",
        # SHORT 대칭: 붕괴된 레벨은 마크 위로 올라가 RESISTANCE 파티션에 들어간다. "아직 붕괴되지
        # 않음" = 밴드가 마크를 걸친 상태(lo=104 <= mark=105)이고, blueprint 의 ``entry.lo <= mark``
        # 가드가 그것을 거부해야 한다.
        supports=(
            _level("lower-support", LevelRole.SUPPORT, 89.0, 90.0, 91.0),
        ),
        resistances=(
            _level("straddling-level", LevelRole.RESISTANCE, 104.0, 106.0, 108.0),
            _level("old-resistance", LevelRole.RESISTANCE, 109.0, 110.0, 111.0),
        ),
        nodes=(),
        quality=LevelBookQuality.VALID,
    )
    result = materialize_scenario(
        _opinion(
            strategy_id="B_breakout_day",
            blueprint_id="B_BREAKOUT_DAY_V1",
            situation_hint="breakout_retest",
            side=Side.SHORT,
            anchor_hints=("straddling-level",),
        ),
        book,
        _snapshot(regime=MarketRegime.TRANSITION, mark_value=105.0),
        _registry(),
    )

    assert result.action is MaterializationAction.REJECT
    assert result.code == "opinion_anchor_not_broken"


# ── Data-quality / entry-safety split + per-strategy overlay declaration (대표님 2026-07-21) ──


@pytest.mark.parametrize("health", (DataHealthState.PARTIAL, DataHealthState.DEGRADED))
def test_partially_degraded_data_still_materializes_for_the_learning_ledger(health):
    """Capture is not entry. Only UNUSABLE blocks scenario capture now.

    PARTIAL means an OPTIONAL field was missing/stale (observe/health.py: only a REQUIRED failure
    yields UNUSABLE), and every temporal-integrity violation is forced to UNUSABLE by
    observe/builder.py — so admitting PARTIAL cannot admit a lookahead. Entry safety is enforced
    separately and later against the live snapshot: entry/watcher.py applies the same UNUSABLE
    boundary and additionally gates the one field the entry decision reads (VALID 'mark',
    re-graded against the decision clock).
    """
    result = materialize_scenario(_opinion(), _book(), _snapshot(health=health), _registry())
    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate is not None


def test_unusable_data_stays_fail_closed():
    result = materialize_scenario(
        _opinion(), _book(), _snapshot(health=DataHealthState.UNUSABLE), _registry()
    )
    assert result.action is MaterializationAction.DEFER
    assert result.code == "data_unusable"
    assert result.candidate is None


def test_level_book_degraded_still_defers_even_on_healthy_data():
    """SL/TP coordinates come from the level book — a degraded book would poison the ledger."""
    result = materialize_scenario(
        _opinion(), _book(LevelBookQuality.DEGRADED), _snapshot(), _registry()
    )
    assert result.action is MaterializationAction.DEFER
    assert result.code == "level_book_degraded"


@pytest.mark.parametrize(
    "overlay",
    (MarketOverlay.DERIVATIVE_DISLOCATION, MarketOverlay.LIQUIDITY_DROUGHT),
)
def test_undeclared_overlay_still_defers_backward_compatible_default(overlay):
    """A blueprint that declares nothing keeps the conservative behaviour for GATING overlays.

    VOL_SHOCK is deliberately absent from this parametrization: it is demoted to observe-only
    (observe/models.OBSERVE_ONLY_OVERLAYS) and is covered by its own test below.
    """
    assert not hasattr(PullbackSwingBlueprint(), "allowed_overlays")
    result = materialize_scenario(
        _opinion(), _book(), _snapshot(overlays=(overlay,)), _registry()
    )
    assert result.action is MaterializationAction.DEFER
    assert result.code == "market_state_unsupported"


def test_declared_overlay_materializes_instead_of_blanket_defer():
    """A strategy whose thesis IS the overlay regime trades through it once it declares so."""

    class _DislocationTolerantPullback(PullbackSwingBlueprint):
        allowed_overlays = frozenset({MarketOverlay.DERIVATIVE_DISLOCATION})

    registry = BlueprintRegistry((_DislocationTolerantPullback(),))
    result = materialize_scenario(
        _opinion(),
        _book(),
        _snapshot(overlays=(MarketOverlay.DERIVATIVE_DISLOCATION,)),
        registry,
    )
    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate is not None


def test_overlay_declaration_is_per_overlay_not_a_blanket_opt_out():
    """Declaring one overlay must not admit a different, undeclared one."""

    class _DislocationTolerantPullback(PullbackSwingBlueprint):
        allowed_overlays = frozenset({MarketOverlay.DERIVATIVE_DISLOCATION})

    registry = BlueprintRegistry((_DislocationTolerantPullback(),))
    result = materialize_scenario(
        _opinion(),
        _book(),
        _snapshot(
            overlays=(
                MarketOverlay.DERIVATIVE_DISLOCATION,
                MarketOverlay.LIQUIDITY_DROUGHT,
            )
        ),
        registry,
    )
    assert result.action is MaterializationAction.DEFER
    assert result.code == "market_state_unsupported"


def test_malformed_overlay_declaration_fails_closed():
    """A bad declaration must narrow to the conservative default, never widen the gate."""

    class _BadDeclaration(PullbackSwingBlueprint):
        allowed_overlays = "derivative_dislocation"  # not a set — must not be honored

    registry = BlueprintRegistry((_BadDeclaration(),))
    result = materialize_scenario(
        _opinion(),
        _book(),
        _snapshot(overlays=(MarketOverlay.DERIVATIVE_DISLOCATION,)),
        registry,
    )
    assert result.action is MaterializationAction.DEFER
    assert result.code == "market_state_unsupported"


# ── VOL_SHOCK demoted from gate to record (대표님 2026-07-21) ──


def test_observe_only_overlay_materializes_without_any_declaration():
    """The whole point of the demotion: a rolling-percentile flag no longer blackouts scenarios.

    ``PullbackSwingBlueprint`` declares NO ``allowed_overlays`` — pre-2026-07-21 this deferred with
    ``market_state_unsupported``, which was the single reason scenario accumulation had stalled.
    """
    assert MarketOverlay.VOL_SHOCK in OBSERVE_ONLY_OVERLAYS
    assert not hasattr(PullbackSwingBlueprint(), "allowed_overlays")
    result = materialize_scenario(
        _opinion(), _book(), _snapshot(overlays=(MarketOverlay.VOL_SHOCK,)), _registry()
    )
    assert result.action is MaterializationAction.MATERIALIZED
    assert result.code == "scenario_materialized"


def test_observe_only_overlay_is_recorded_on_the_candidate_not_discarded():
    """Demoted != dropped. The stamp is what lets the ledger condition net-R on VOL_SHOCK later."""
    result = materialize_scenario(
        _opinion(), _book(), _snapshot(overlays=(MarketOverlay.VOL_SHOCK,)), _registry()
    )
    assert result.candidate.market_overlays == ("vol_shock",)


def test_overlay_stamp_records_every_active_overlay_sorted():
    """Gating overlays are recorded too — the stamp is the frame's overlay state, not the leftovers."""

    class _WideTolerance(PullbackSwingBlueprint):
        allowed_overlays = frozenset(
            {MarketOverlay.DERIVATIVE_DISLOCATION, MarketOverlay.LIQUIDITY_DROUGHT}
        )

    result = materialize_scenario(
        _opinion(),
        _book(),
        _snapshot(
            overlays=(
                MarketOverlay.VOL_SHOCK,
                MarketOverlay.LIQUIDITY_DROUGHT,
                MarketOverlay.DERIVATIVE_DISLOCATION,
            )
        ),
        BlueprintRegistry((_WideTolerance(),)),
    )
    assert result.action is MaterializationAction.MATERIALIZED
    assert result.candidate.market_overlays == (
        "derivative_dislocation",
        "liquidity_drought",
        "vol_shock",
    )


def test_overlay_stamp_is_empty_tuple_when_no_overlay_is_active():
    """Every materialized candidate is stamped — empty means 'none active', never 'unknown'."""
    result = materialize_scenario(_opinion(), _book(), _snapshot(), _registry())
    assert result.candidate.market_overlays == ()


def test_overlay_stamp_does_not_perturb_scenario_identity():
    """The stamp is applied after the blueprint computed identity, so idempotency keys are stable.

    ``entry/idempotency.py:104`` folds ``input_digest`` into the entry idempotency key; if an
    overlay flipping on changed the digest, the SAME setup would mint a second intent.
    """
    without = materialize_scenario(_opinion(), _book(), _snapshot(), _registry()).candidate
    with_overlay = materialize_scenario(
        _opinion(), _book(), _snapshot(overlays=(MarketOverlay.VOL_SHOCK,)), _registry()
    ).candidate
    assert without.input_digest == with_overlay.input_digest
    assert without.scenario_id == with_overlay.scenario_id


def test_bound_geometry_perturbs_scenario_identity():
    """codex T3 S1(2026-08-04): 같은 앵커 ID(=같은 blueprint digest)라도 앵커가 resolve 된
    좌표(밴드 폭→무효화 boundary)가 다르면 다른 트레이드다 — scenario_id 가 갈라져야 store 의
    INSERT OR IGNORE 가 새 기하를 조용히 버리는 충돌이 불가능해진다. (VPVR 재비닝으로 mid 는
    같고 폭만 변한 레벨이 라이브 재현 케이스.)"""
    base = materialize_scenario(_opinion(), _book(), _snapshot(), _registry()).candidate

    def _wider_deep_book():
        return LevelBook(
            symbol="BTCUSDT",
            frame_id="frame-1",
            as_of=NOW,
            watermark=NOW,
            config_fingerprint="levels-v1",
            supports=(
                _level("support-deep", LevelRole.SUPPORT, 93.0, 96.0, 99.0),  # 같은 mid, 3배 폭
                _level("support-entry", LevelRole.SUPPORT, 99.0, 100.0, 101.0),
            ),
            resistances=(
                _level("resistance-target", LevelRole.RESISTANCE, 109.0, 110.0, 111.0),
            ),
            nodes=(),
            quality=LevelBookQuality.VALID,
        )

    wider = materialize_scenario(_opinion(), _wider_deep_book(), _snapshot(), _registry()).candidate
    assert base is not None and wider is not None
    assert base.invalidation.boundary != wider.invalidation.boundary  # 전제: 기하가 실제로 달라짐
    assert base.scenario_id != wider.scenario_id
    assert base.input_digest != wider.input_digest
