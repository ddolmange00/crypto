"""U3 — the entry premise bundle and its re-check along the whole order path.

Each axis has a MUTATION-PROVABLE guard: delete the axis from
``auto_trade.entry.premise.premise_refusal`` and exactly one test here fails.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from auto_trade.entry.lifecycle import EntryEventType, LegRuntime, LegState
from auto_trade.entry.models import PREMISE_REFUSAL_PREFIX, PremiseSet
from auto_trade.entry.premise import (
    build_premise_set,
    observable_conditions,
    conditions_premise_digest,
    premise_refusal,
    semantic_revision_of,
)
from auto_trade.entry.watcher import WatchAction, watch_leg
from auto_trade.setup.models import PriceBand
from auto_trade.storage.scenario_store import (
    SqliteScenarioStore,
    deserialize_intent,
    serialize_intent,
)
from auto_trade.market_data.models import (
    MarketConditionSet,
    MarketOverlay,
    MarketRegime,
    OBSERVE_ONLY_OVERLAYS,
)

from tests.auto_trade.entry.test_watcher import (
    NOW,
    _invalidation_registry,
    _production_reclaim_registry,
    _runtime,
    _scenario,
    _snapshot,
)


def _conditions(regime=MarketRegime.TREND, overlays=()):
    return MarketConditionSet(regime, frozenset(overlays), ("trend",), NOW, 1)


def _emit_intent(*, overlays=()):
    """Drive the production watcher to an INTENT and hand back (scenario, leg, intent)."""
    scenario = _scenario()
    leg = scenario.legs[0]
    snapshot = _snapshot(at=NOW + timedelta(hours=1), overlays=overlays)
    result = watch_leg(
        scenario,
        leg,
        _runtime(scenario, LegState.ARMED),
        snapshot,
        _production_reclaim_registry(),
        _invalidation_registry(),
    )
    assert result.action is WatchAction.INTENT
    return scenario, leg, result.intent


def _refuse(premise, *, candidate, conditions, leg, digest=None):
    return premise_refusal(
        premise,
        candidate=candidate,
        conditions=conditions,
        leg=leg,
        validation_contract_digest=digest,
    )


# ── production wiring: the watcher actually stamps the bundle ──────────────────────────


def test_the_watcher_binds_all_three_premises_to_the_emitted_intent() -> None:
    """미배선이면 이 전체 슬라이스가 무의미하다 — 실제 watch_leg 가 싣는지부터 본다."""
    scenario, leg, intent = _emit_intent()

    premise = intent.premise
    assert premise is not None
    assert premise.primary_regime == MarketRegime.TREND.value
    assert premise.semantic_revision == semantic_revision_of(scenario)
    # ``validated_through`` is the DECISION clock, so it can never claim a proof earlier than
    # the evidence the same intent rode.
    assert premise.validated_through == intent.trigger_evidence.observed_at
    # The trigger axis carries the evaluator's own confirmation-location claim, so the axis can
    # be re-derived later from the STORED leg spec alone (no trigger snapshot needed).
    assert (
        premise.confirmed_beyond_band_claim
        is intent.trigger_evidence.confirmed_beyond_band
    )
    # Nothing in the bundle leaks into the order's identity.
    from auto_trade.entry.idempotency import expected_entry_intent_payload_digest

    assert expected_entry_intent_payload_digest(intent) == intent.payload_digest


def test_an_observe_only_overlay_is_not_part_of_the_persistent_premise() -> None:
    """VOL_SHOCK 은 gate 에서 강등된 관측 전용 — 전제 축에 넣으면 강등이 무력화된다."""
    assert MarketOverlay.VOL_SHOCK in OBSERVE_ONLY_OVERLAYS
    _, _, plain = _emit_intent()
    _, _, shocked = _emit_intent(overlays=(MarketOverlay.VOL_SHOCK,))

    assert shocked.premise.gating_overlays == plain.premise.gating_overlays == frozenset()
    assert shocked.premise.persistent_digest == plain.premise.persistent_digest


# ── axis 1: birth ─────────────────────────────────────────────────────────────────────


def test_a_changed_birth_declaration_cancels_with_the_birth_axis() -> None:
    scenario, leg, intent = _emit_intent()
    moved = replace(
        scenario,
        invalidation=replace(scenario.invalidation, boundary=scenario.invalidation.boundary * 0.5),
    )

    assert _refuse(intent.premise, candidate=scenario, conditions=None, leg=None) is None
    reason = _refuse(intent.premise, candidate=moved, conditions=None, leg=None)
    assert reason == f"{PREMISE_REFUSAL_PREFIX}birth:birth_declaration_changed"


def test_a_changed_execution_declaration_cancels_as_a_semantic_revision() -> None:
    """선언(부적격 라벨)만 바뀌어도 같은 기하 위에서 다른 거래다."""
    scenario, leg, intent = _emit_intent()
    redeclared = replace(
        scenario,
        thesis_plan=replace(
            scenario.thesis_plan,
            disqualifiers=scenario.thesis_plan.disqualifiers + ("new_disqualifier",),
        ),
    )

    reason = _refuse(intent.premise, candidate=redeclared, conditions=None, leg=None)
    assert reason == f"{PREMISE_REFUSAL_PREFIX}birth:semantic_revision_changed"


# ── axis 2: persistent ────────────────────────────────────────────────────────────────


def test_a_regime_flip_after_the_trigger_cancels_with_the_persistent_axis() -> None:
    _, _, intent = _emit_intent()

    assert _refuse(intent.premise, candidate=None, conditions=_conditions(), leg=None) is None
    reason = _refuse(
        intent.premise, candidate=None, conditions=_conditions(MarketRegime.RANGE), leg=None
    )
    assert reason == (
        f"{PREMISE_REFUSAL_PREFIX}persistent:regime:"
        f"{MarketRegime.TREND.value}->{MarketRegime.RANGE.value}"
    )


@pytest.mark.parametrize("regime", [MarketRegime.TRANSITION, MarketRegime.UNKNOWN])
def test_a_non_decisive_regime_label_is_unobserved_not_a_breach(regime) -> None:
    """safety/quant REFUTE: TRANSITION·UNKNOWN 은 시장이 아니라 **측정**에 대한 서술이다.

    ``observe/conditions`` 는 TRANSITION 을 "결정적 축이 없음(전부 neutral/abstain)" 또는 "두
    결정적 축의 충돌"로, UNKNOWN 을 "두 축 모두 계산 불가"로 정의한다. 이 둘을 전제 반증으로
    읽으면 축이 의견을 잃은 것만으로 무장된 셋업이 은퇴한다 — ADX 축엔 hysteresis 가 없어
    임계 근처 0.5 포인트 흔들림이 장부 전체의 진입을 죽인다(E-5 공급 정전 클래스).
    """
    _, _, intent = _emit_intent()
    assert _refuse(
        intent.premise, candidate=None, conditions=_conditions(regime), leg=None
    ) is None


def test_a_decisive_flip_is_still_a_breach_from_either_side() -> None:
    """단, 결정적 라벨이 **반대** 결정적 라벨로 바뀐 것은 진짜 반증이다(양방향)."""
    _, _, trending = _emit_intent()
    ranged = replace(
        trending,
        premise=replace(trending.premise, primary_regime=MarketRegime.RANGE.value),
    )
    assert _refuse(
        trending.premise, candidate=None, conditions=_conditions(MarketRegime.RANGE), leg=None
    ) == f"{PREMISE_REFUSAL_PREFIX}persistent:regime:trend->range"
    assert _refuse(
        ranged.premise, candidate=None, conditions=_conditions(MarketRegime.TREND), leg=None
    ) == f"{PREMISE_REFUSAL_PREFIX}persistent:regime:range->trend"


def test_an_overlay_carried_as_an_enum_member_normalises_to_its_value() -> None:
    """quant REFUTE F-7b: ``MarketOverlay`` 는 str Enum 이라 ``str(member)`` 가
    ``"MarketOverlay.VOL_SHOCK"`` 다 — 그대로 실리면 재검이 영원히 불일치를 보고한다."""
    _, _, intent = _emit_intent()
    direct = replace(
        intent.premise,
        gating_overlays=frozenset({MarketOverlay.LIQUIDITY_DROUGHT}),
    )
    assert direct.gating_overlays == frozenset({"liquidity_drought"})
    assert _refuse(
        direct,
        candidate=None,
        conditions=_conditions(overlays=(MarketOverlay.LIQUIDITY_DROUGHT,)),
        leg=None,
    ) is None


def test_a_gating_overlay_that_switched_on_after_the_trigger_cancels() -> None:
    """``entry/watcher`` 가 남겨두었던 잔여(생성 후 켜진 overlay 미재검)의 봉합."""
    _, _, intent = _emit_intent()

    reason = _refuse(
        intent.premise,
        candidate=None,
        conditions=_conditions(overlays=(MarketOverlay.LIQUIDITY_DROUGHT,)),
        leg=None,
    )
    assert reason == f"{PREMISE_REFUSAL_PREFIX}persistent:overlay:liquidity_drought"


def test_an_overlay_that_switched_off_is_not_a_breach() -> None:
    """전제가 더 느슨해진 것은 무효화가 아니다 — 이 비대칭이 blanket veto 와의 차이다."""
    _, _, intent = _emit_intent(overlays=(MarketOverlay.LIQUIDITY_DROUGHT,))
    assert intent.premise.gating_overlays == frozenset({"liquidity_drought"})

    assert _refuse(intent.premise, candidate=None, conditions=_conditions(), leg=None) is None


def test_an_observe_only_overlay_switching_on_is_not_a_breach() -> None:
    _, _, intent = _emit_intent()
    assert (
        _refuse(
            intent.premise,
            candidate=None,
            conditions=_conditions(overlays=(MarketOverlay.VOL_SHOCK,)),
            leg=None,
        )
        is None
    )


# ── axis 3: trigger ───────────────────────────────────────────────────────────────────


def test_a_changed_trigger_declaration_cancels_with_the_trigger_axis() -> None:
    scenario, leg, intent = _emit_intent()
    widened = replace(leg, band=replace(leg.band, high=leg.band.high * 1.05))

    assert _refuse(intent.premise, candidate=None, conditions=None, leg=leg) is None
    reason = _refuse(intent.premise, candidate=None, conditions=None, leg=widened)
    assert reason == f"{PREMISE_REFUSAL_PREFIX}trigger:trigger_declaration_changed"


def test_a_changed_closed_bar_validation_contract_cancels_with_the_trigger_axis() -> None:
    """트리거가 탄 닫힌봉 증명의 계약이 바뀌면 같은 질문에 대한 답이 아니다.

    A7 S2 이후 이 비교는 **선언 digest 와 분리**됐다: 계약은 관측 가능할 때만, 그리고 intent 가
    실제로 계약을 타고 있었을 때만 비교한다(계약 없이 발화한 트리거는 비교 대상이 없다).
    """
    scenario, leg, intent = _emit_intent()
    # This fixture's trigger rode NO closed-bar contract, so an observed digest is not a change.
    assert intent.premise.validation_contract is None
    assert _refuse(
        intent.premise, candidate=None, conditions=None, leg=leg, digest="other-contract"
    ) is None

    rode_a_contract = replace(intent.premise, validation_contract="contract-1")
    assert _refuse(
        rode_a_contract, candidate=None, conditions=None, leg=leg, digest="contract-1"
    ) is None
    assert _refuse(
        rode_a_contract, candidate=None, conditions=None, leg=leg, digest="contract-2"
    ) == f"{PREMISE_REFUSAL_PREFIX}trigger:validation_contract_changed"


# ── astra A7 regressions (the reviewer's own counter-examples) ────────────────────────


def _snapshot_at(*, watermark, captured, regime, entered):
    """A snapshot the real registry would accept, with the two clocks set independently."""
    return SimpleNamespace(
        symbol="BTCUSDT",
        coherent_watermark=watermark,
        captured_at=captured,
        market_conditions=MarketConditionSet(regime, frozenset(), ("fixture",), entered, 1),
    )


def test_a_frame_captured_after_the_decision_cannot_cancel_an_entry() -> None:
    """A7 S0 반례 그대로: watermark=t 인데 captured_at=t+10s 인 RANGE 프레임.

    ``CoherentSnapshotRegistry.current(t)`` 는 **봉 watermark 와 프레임 나이**만 검사하므로 이
    스냅샷을 돌려준다. 그 프레임의 레짐으로 t 시점 TREND intent 를 취소하면 미래 시장 상태가
    과거 진입을 결정한 것 = lookahead 다.
    """
    _, _, intent = _emit_intent()
    future = _snapshot_at(
        watermark=NOW, captured=NOW + timedelta(seconds=10),
        regime=MarketRegime.RANGE, entered=NOW + timedelta(seconds=10),
    )

    conditions, why = observable_conditions(future, decision_at=NOW)
    assert conditions is None and why.startswith("frame_captured_after_decision")
    assert _refuse(intent.premise, candidate=None, conditions=conditions, leg=None) is None


def test_a_regime_that_began_after_the_decision_cannot_cancel_an_entry() -> None:
    """두 번째 시계: 프레임은 제때 잡혔어도 그 레짐이 결정 이후에 시작됐다면 알 수 없었다."""
    _, _, intent = _emit_intent()
    frame = _snapshot_at(
        watermark=NOW, captured=NOW,
        regime=MarketRegime.RANGE, entered=NOW + timedelta(seconds=10),
    )

    conditions, why = observable_conditions(frame, decision_at=NOW)
    assert conditions is None and why.startswith("regime_entered_after_decision")
    assert _refuse(intent.premise, candidate=None, conditions=conditions, leg=None) is None


def test_a_frame_captured_at_or_before_the_decision_still_cancels() -> None:
    """가드가 축 자체를 죽이지 않았는지 — 알 수 있었던 관측은 여전히 취소한다."""
    _, _, intent = _emit_intent()
    knowable = _snapshot_at(
        watermark=NOW - timedelta(seconds=5), captured=NOW - timedelta(seconds=5),
        regime=MarketRegime.RANGE, entered=NOW - timedelta(seconds=5),
    )

    conditions, why = observable_conditions(knowable, decision_at=NOW)
    assert why is None and conditions is not None
    assert _refuse(intent.premise, candidate=None, conditions=conditions, leg=None) == (
        f"{PREMISE_REFUSAL_PREFIX}persistent:regime:trend->range"
    )


def test_an_unreadable_validation_contract_is_unobserved_not_a_trigger_change() -> None:
    """A7 S2: 저장된 validation JSON 을 못 읽는 것은 저장소 사실이지 선언 변경이 아니다."""
    scenario, leg, intent = _emit_intent()
    premised = replace(intent.premise, validation_contract="contract-1")

    # Unreadable contract -> nothing to compare -> the axis abstains.
    assert premise_refusal(
        premised, candidate=None, conditions=None, leg=leg,
        validation_contract_digest=None,
    ) is None
    # Readable and DIFFERENT: that is a real change and must cancel.
    assert premise_refusal(
        premised, candidate=None, conditions=None, leg=leg,
        validation_contract_digest="contract-2",
    ) == f"{PREMISE_REFUSAL_PREFIX}trigger:validation_contract_changed"


def test_the_store_reports_an_unreadable_validation_contract_as_unobserved(tmp_path) -> None:
    """메모리 DB 에 malformed validation JSON 을 넣은 reviewer 의 probe 그대로."""
    import sqlite3

    scenario, leg, intent = _emit_intent()
    store = SqliteScenarioStore(tmp_path / "scenarios.db")
    store.write_candidate(scenario)
    with sqlite3.connect(tmp_path / "scenarios.db") as connection:
        connection.execute(
            "UPDATE scenario_legs SET validation_json = ? WHERE scenario_id = ? AND leg_id = ?",
            ("{not json", scenario.scenario_id, leg.leg_id),
        )

    context = store.read_entry_premise_context(scenario.scenario_id, leg.leg_id)
    assert context.validation_observed is False
    assert context.validation_unobserved_reason
    assert premise_refusal(
        replace(intent.premise, validation_contract="contract-1"),
        candidate=context.candidate, conditions=None, leg=context.leg,
        validation_contract_digest=context.validation_contract_digest,
    ) is None


def test_a_premise_proven_in_the_future_refuses_the_entry() -> None:
    """A7b S1: 미래 ``validated_through`` 는 진행 허가가 아니라 **시계 결함 거절**이다.

    U3b 는 여기서 ``None`` 을 돌려주며 "부패한 시계로는 판정하지 않는다"고 적었다. 그런데
    이 함수의 유일한 소비자에게 ``None`` 은 중립이 아니라 **"진행"** 이라는 단어다 — 검수자는
    이미 관측 가능한 TREND->RANGE 반전 위에서 전체 파이프라인을 돌려 ``filled=1,
    risk_denied=0`` 을 얻었다. 미관측(프레임 없음·행 없음·아직 못 볼 프레임)은 fail-open 이
    맞지만, 미래 증명은 미관측이 아니라 **자기모순 기록**이고 그 위에 노출을 만들 수 없다.
    """
    _, _, intent = _emit_intent()
    future_proof = replace(intent.premise, validated_through=NOW + timedelta(days=1))
    ranged = _conditions(MarketRegime.RANGE)

    assert premise_refusal(
        future_proof, candidate=None, conditions=ranged, leg=None,
        validation_contract_digest=None, decision_at=NOW,
    ) == f"{PREMISE_REFUSAL_PREFIX}clock:validated_through_in_future"
    # 시장 축이 전부 멀쩡해도 시계 결함 하나로 거절된다 — 축 순서에 기대지 않는다.
    assert premise_refusal(
        future_proof, candidate=None, conditions=None, leg=None,
        validation_contract_digest=None, decision_at=NOW,
    ) == f"{PREMISE_REFUSAL_PREFIX}clock:validated_through_in_future"
    # A proof at or before the decision clock judges normally.
    assert premise_refusal(
        replace(intent.premise, validated_through=NOW - timedelta(days=1)),
        candidate=None, conditions=ranged, leg=None,
        validation_contract_digest=None, decision_at=NOW,
    ) == f"{PREMISE_REFUSAL_PREFIX}persistent:regime:trend->range"


# ── the "unobserved is not breached" contract ─────────────────────────────────────────


def test_an_unobservable_premise_never_cancels_an_intent() -> None:
    """관측 부재는 반증이 아니다 — 이 선택이 무너지면 한 번의 관측 지연이 공급 정전이 된다."""
    _, _, intent = _emit_intent()
    assert _refuse(intent.premise, candidate=None, conditions=None, leg=None) is None


def test_a_pre_u3_intent_without_a_premise_keeps_its_old_behaviour() -> None:
    _, _, intent = _emit_intent()
    legacy = replace(intent, premise=None)
    assert legacy.premise is None
    assert _refuse(
        legacy.premise, candidate=None, conditions=_conditions(MarketRegime.RANGE), leg=None
    ) is None
    assert premise_refusal(
        None, candidate=None, conditions=_conditions(MarketRegime.RANGE),
        leg=None, validation_contract_digest=None,
    ) is None


# ── durability: the bundle and its cancellation reason survive the store ───────────────


def test_the_premise_survives_the_durable_intent_round_trip() -> None:
    _, _, intent = _emit_intent(overlays=(MarketOverlay.LIQUIDITY_DROUGHT,))
    encoded = serialize_intent(intent)
    decoded = deserialize_intent(encoded)

    assert decoded == intent
    assert decoded.premise == intent.premise
    assert serialize_intent(decoded) == encoded


def test_a_legacy_intent_row_without_the_premise_key_still_decodes() -> None:
    import json

    _, _, intent = _emit_intent()
    payload = json.loads(serialize_intent(intent))
    payload.pop("premise")
    decoded = deserialize_intent(json.dumps(payload))

    assert decoded.premise is None
    assert decoded.payload_digest == intent.payload_digest


def test_a_premise_cancellation_reason_is_recorded_on_the_permanent_leg_receipt(
    tmp_path,
) -> None:
    """사유가 로그에만 남으면 durable disposition 이 아니다(§3-O②)."""
    from auto_trade.entry.lifecycle import EntryEvent, reduce_leg

    scenario, leg, intent = _emit_intent()
    store = SqliteScenarioStore(tmp_path / "scenarios.db")
    store.write_candidate(scenario)
    stored_leg = store.read_leg(scenario.scenario_id, leg.leg_id)
    runtime = stored_leg.runtime
    for kind in (
        EntryEventType.APPROACHED, EntryEventType.ARMED, EntryEventType.INTENT_EMITTED,
    ):
        event = EntryEvent(
            event_id=f"e-{kind.value}",
            scenario_id=scenario.scenario_id,
            leg_id=leg.leg_id,
            kind=kind,
            revision=runtime.revision + 1,
            occurred_at=intent.created_at,
        )
        advanced = reduce_leg(runtime, event)
        assert store.apply_leg_event(
            scenario.scenario_id, leg.leg_id, advanced,
            expected_revision=runtime.revision,
            intent=intent if kind is EntryEventType.INTENT_EMITTED else None,
        )
        runtime = advanced

    reason = f"{PREMISE_REFUSAL_PREFIX}persistent:regime:trend->range"
    assert store.resolve_intent(
        intent.intent_id,
        event_kind=EntryEventType.RISK_DENIED,
        occurred_at=intent.created_at + timedelta(seconds=5),
        reason=reason,
    )

    recorded = store.read_leg_disposition_reasons(scenario.scenario_id, leg.leg_id)
    assert [row[1] for row in recorded] == [reason]
    assert store.read_leg(scenario.scenario_id, leg.leg_id).runtime.state is LegState.RISK_DENIED


def test_the_store_reads_back_the_declaration_the_premise_is_rechecked_against(
    tmp_path,
) -> None:
    scenario, leg, intent = _emit_intent()
    store = SqliteScenarioStore(tmp_path / "scenarios.db")
    store.write_candidate(scenario)

    context = store.read_entry_premise_context(scenario.scenario_id, leg.leg_id)
    assert context.candidate == scenario
    assert context.leg == leg
    assert _refuse(
        intent.premise,
        candidate=context.candidate,
        conditions=None,
        leg=context.leg,
        digest=context.validation_contract_digest,
    ) is None

    # An absent scenario is UNOBSERVED, never a breach.
    missing = store.read_entry_premise_context("no-such-scenario", leg.leg_id)
    assert (missing.candidate, missing.leg, missing.validation_contract_digest) == (
        None, None, None,
    )


# ── U3e / astra A8 — the live STRUCTURE axis ────────────────────────────────────────────


def _structural_level(*, role, lo, hi, symbol="BTCUSDT"):
    """H1 SWING level with countable rejection evidence — the only kind this axis accepts."""
    from auto_trade.structure.models import (
        Level,
        LevelEvidence,
        LevelKind,
        LevelProvenance,
        LevelRole,
    )

    return Level(
        id=f"{symbol}-{role.value}-{lo}",
        symbol=symbol,
        role=role,
        kind=LevelKind.SWING,
        lo=lo,
        mid=(lo + hi) / 2.0,
        hi=hi,
        base_strength=0.8,
        uncertainty=0.0,
        evidence=LevelEvidence(
            touch_count=3,
            rejection_count=2,
            held_direction="up" if role is LevelRole.SUPPORT else "down",
            held_intact=True,
        ),
        provenance=(
            LevelProvenance(
                source="swing",
                timeframe="1h",
                observed_at=NOW,
                confirmed_at=NOW,
                input_frame_id="frame-1",
            ),
        ),
    )


def _book(*, supports=(), resistances=(), watermark=None, quality=None, symbol="BTCUSDT"):
    from auto_trade.structure.models import LevelBook, LevelBookQuality

    stamp = NOW if watermark is None else watermark
    return LevelBook(
        symbol=symbol,
        frame_id="frame-1",
        as_of=max(NOW, stamp),
        watermark=stamp,
        config_fingerprint="fp",
        supports=tuple(supports),
        resistances=tuple(resistances),
        nodes=(),
        quality=LevelBookQuality.VALID if quality is None else quality,
    )


def _short_candidate(reference=100.0, boundary=104.0):
    """A SHORT whose entry sits exactly where a support later forms (the SOL shape)."""
    from auto_trade.strategies.models import Side

    scenario = _scenario()
    legs = (replace(scenario.legs[0], band=PriceBand(99.5, 100.5, reference)),) + tuple(
        scenario.legs[1:]
    )
    return replace(
        scenario,
        side=Side.SHORT,
        legs=legs,
        invalidation=replace(scenario.invalidation, boundary=boundary),
    )


def test_a_support_that_formed_under_a_resting_short_refutes_its_entry() -> None:
    """A8 S1 (U12 배선 갭): WAITING/RESTING 진입은 **저장된 선언**만 재검사했다.

    materializer 의 U12 구조 게이트는 진입 레인을 통과하지 않으므로, 도면이 그려진 뒤 진입가
    바로 아래에 지지가 생겨도 그 진입은 계속 살아 있었다 — 같은 후보를 지금 물질화하면
    ``held_counter_structure`` 로 DEFER 될 상황인데도. 같은 순수 함수로 **다시 재기만** 한다.
    """
    from auto_trade.entry.premise import structure_breach
    from auto_trade.structure.models import LevelBookQuality, LevelRole

    candidate = _short_candidate()
    support = _structural_level(role=LevelRole.SUPPORT, lo=99.0, hi=101.0)
    assert structure_breach(
        candidate, _book(supports=(support,)), decision_at=NOW
    ) == "held_counter_structure"

    # 같은 책·같은 가격이라도 LONG 은 그 지지를 **받침**으로 타고 있다 — 반대 구조가 아니다.
    long_candidate = replace(candidate, side=_scenario().side)
    assert structure_breach(
        long_candidate, _book(supports=(support,)), decision_at=NOW
    ) is None

    # UNOBSERVED 는 반증이 아니다: 책 없음·UNUSABLE·다른 심볼·미래 watermark.
    assert structure_breach(candidate, None, decision_at=NOW) is None
    assert structure_breach(
        candidate, _book(supports=(support,), quality=LevelBookQuality.UNUSABLE),
        decision_at=NOW,
    ) is None
    other_symbol = _book(
        supports=(
            _structural_level(role=LevelRole.SUPPORT, lo=99.0, hi=101.0, symbol="ETHUSDT"),
        ),
        symbol="ETHUSDT",
    )
    assert structure_breach(candidate, other_symbol, decision_at=NOW) is None
    assert structure_breach(
        candidate, _book(supports=(support,), watermark=NOW + timedelta(seconds=10)),
        decision_at=NOW,
    ) is None, "a book we could not yet have seen cannot cancel an entry"

    # 빈 책은 통과(데이터 부족을 거절로 바꾸지 않는다 — astra 의 명시 경고).
    assert structure_breach(candidate, _book(), decision_at=NOW) is None


def test_only_the_two_observable_structure_codes_can_cancel() -> None:
    """astra 경고: "모든 DEFER 가 취소" 로 넓히면 데이터 부족이 공급 정전이 된다."""
    from auto_trade.entry.premise import CANCELLING_STRUCTURE_CODES
    from auto_trade.setup.structure_location import (
        DEGENERATE_STOP_CODE,
        HELD_COUNTER_CODE,
        NO_BACKING_CODE,
        NO_ROOM_CODE,
    )

    assert set(CANCELLING_STRUCTURE_CODES) == {HELD_COUNTER_CODE, NO_ROOM_CODE}
    assert DEGENERATE_STOP_CODE not in CANCELLING_STRUCTURE_CODES
    assert NO_BACKING_CODE not in CANCELLING_STRUCTURE_CODES
