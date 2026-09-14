"""Fail-closed StrategyOpinion to ScenarioCandidate materialization boundary."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime
from enum import Enum
from typing import Optional

from auto_trade.levels.models import LevelBook, LevelBookQuality
from auto_trade.observe.health import DataHealthState
from auto_trade.observe.indicators import warmed_wilder_atr
from auto_trade.observe.models import (
    MarketOverlay,
    MarketRegime,
    MarketEvidenceState,
    SymbolSnapshot,
    Timeframe,
    gating_overlays,
)
from auto_trade.scenario.blueprint import (
    BlueprintCannotMaterialize,
    BlueprintDeclarationError,
    LocationRule,
)
from auto_trade.scenario.geometry import validate_scenario_geometry
from auto_trade.scenario.geometry_primitives.ladder import (
    DEFAULT_LADDER_POLICY,
    LadderPolicy,
    apply_ladder_economics,
)
from auto_trade.scenario.structure_location import (
    DEFAULT_STRUCTURE_LOCATION_POLICY,
    StructureLocationPolicy,
    assess_structure_location,
)
from auto_trade.scenario.geometry_primitives.structural_stop import (
    DEFAULT_STRUCTURAL_STOP_POLICY,
    StructuralStopPolicy,
    apply_structural_stop,
    resolve_structural_stop,
)
from auto_trade.scenario.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
    StructuralTargetPolicy,
)
from auto_trade.scenario.models import (
    TERMINAL_HYPOTHESIS_STATUS,
    ExitPolicy,
    LegRole,
    ManagementCharterSpec,
    ScenarioCandidate,
    ScenarioHypothesis,
    ThesisKind,
    determine_exit_style,
)
from auto_trade.scenario.registry import BlueprintRegistry
from auto_trade.scenario.weights import closed_setup_window_digest
from auto_trade.strategy.models import OpinionDisposition, StrategyOpinion, Side
from auto_trade.strategy.spec import StrategyState


# The charter's birth ATR uses the SAME period the manage lane measures with (``PayoffConfig``
# ``atr_period`` / the invalidation decisiveness gate) — one ATR definition across the layers. It is
# a MIRROR (04 may not import an 08 config) locked by
# ``tests/auto_trade/scenario/test_management_charter_spec.py``, and the resolved charter records the
# period durably so any future divergence is visible in the census rather than silent.
_CHARTER_ATR_PERIOD = 14

#: 관측 전용(``StrategyState.PASSIVE_OBSERVE``) 무기의 후보 의견이 04 에서 멈춘 사유 코드.
#: 문자열 SSOT 는 **생산자인 이 모듈**이다 — 스캔 원장(``learn/scan_disposition``)이 이 값을
#: 그대로 저장하고 로스터 계약 테스트가 같은 상수를 읽는다(세 곳이 각자 리터럴을 들면 하나만
#: 고쳐도 조용히 어긋난다 — ``strategy/evaluator.DETECTOR_CONFIGURATION_ERROR_PREFIX`` 와 동일 규율).
PASSIVE_OBSERVE_CODE = "passive_observe"


#: U6 belief state — OWNED by ``scenario/weights.update_hypothesis_weights``, never by membership.
#: ``build_hypothesis_set`` re-derives an episode's MEMBERSHIP fields from the current tick every
#: scan; these fields are the durable memory that must survive that rebuild, so they are copied
#: forward from the prior revision verbatim and only the updater ever changes them.
_CARRIED_BELIEF_FIELDS = (
    "log_score", "last_update_at", "evidence_ledger", "evidence_gate", "dwell_cycles", "status",
    "evidence_share", "top_hypothesis_id", "last_change_reason", "weight_policy_version",
    "closed_at",
)


def _carry_belief(current: ScenarioHypothesis, prior: ScenarioHypothesis) -> ScenarioHypothesis:
    """Keep the prior revision's durable belief on a rebuilt episode (astra review item 11).

    Without this the real scan path — ``build_hypothesis_set`` then ``update_hypothesis_weights``,
    every 45 s — handed the updater a FRESH object for an existing id, so the evidence ledger, the
    dwell counter, the status and the closed stamp reset on every tick: the same evidence
    "confirmed" again instead of decaying (0.454554 where one continuous run gives 0.444549), dwell
    never left 1, and the top could never reach its confirming cycle.
    """
    return replace(current, **{name: getattr(prior, name) for name in _CARRIED_BELIEF_FIELDS})


def closed_setup_source_digest(state: MarketEvidenceState, *, decision_at: datetime) -> str | None:
    """A closed setup source event; a later receipt or changing score is not one."""
    if decision_at.tzinfo is None or decision_at.utcoffset() is None or state.as_of > decision_at:
        raise ValueError("closed setup requires a causal market state")
    refs = tuple(sorted(item.ref_id for item in state.items
        if item.role == "setup" and item.group == "price_structure"
        and item.available_at <= decision_at < item.expires_at and item.strength is not None))
    return hashlib.sha256(json.dumps(refs).encode()).hexdigest() if refs else None


def build_hypothesis_set(
    state: MarketEvidenceState, opinions: tuple[StrategyOpinion, ...], *,
    previous: tuple[ScenarioHypothesis, ...], decision_at: datetime,
) -> tuple[ScenarioHypothesis, ...]:
    """Concurrent, overlapping setup interpretations on the existing opinion path.

    Membership comes from structure, side and the original setup declaration,
    never a threshold on display strength. Expiry belongs to this explanatory
    hypothesis, independently of the physical leg's execution lifetime.
    """
    if decision_at.tzinfo is None or decision_at.utcoffset() is None or state.as_of > decision_at:
        raise ValueError("hypothesis decision requires an aware causal market state")
    if any(item.symbol != state.symbol or item.created_at > decision_at for item in previous):
        raise ValueError("hypothesis history is cross-symbol or future")
    priors = {item.episode_key: item for item in previous}
    result: dict[str, ScenarioHypothesis] = {}
    supports: dict[str, dict[str, float]] = {}
    terminal = {"completed", "invalid", "expired"}
    for item in previous:
        if item.state in terminal:
            result[item.episode_key] = item
        elif decision_at >= item.expires_at:
            result[item.episode_key] = replace(item, state="expired", weight=None,
                                                transition_reason="scenario_expired")
        else:
            result[item.episode_key] = replace(item, state="watching", weight=None,
                                                transition_reason="support_unavailable")
    fresh_items = tuple(item for item in state.items
                        if item.available_at <= decision_at < item.expires_at and item.strength is not None)
    structure = next((item for item in fresh_items if item.role == "structure"), None)
    context = next((item.structural_direction for item in fresh_items if item.role == "context"), None)
    # A new closed setup window is a new source event. Receipt clocks, frame IDs,
    # display scores and changing micro-ticks cannot renew a declaration's TTL.
    #
    # U6: keyed on the TERMINAL CLOSED BAR of the setup window, not on the fetched window's content
    # hash. ``observe/market_view`` hashes every bar it fetched into the evidence ``ref_id``, so
    # widening the history later would change that hash with the market unchanged and forge a "new
    # source event" that revives expired episodes. The candidate lane keeps
    # ``closed_setup_source_digest`` (its ``closed_setup_at`` contract); the hypothesis lane uses the
    # width-invariant revision.
    setup_digest = closed_setup_window_digest(state, decision_at=decision_at)
    for opinion in sorted(opinions, key=lambda item: item.opinion_id):
        if opinion.symbol != state.symbol:
            raise ValueError("opinion symbol differs from evidence")
        if opinion.disposition is not OpinionDisposition.CANDIDATE or opinion.disqualifiers:
            continue
        detections = tuple(item for item in opinion.detections
                           if item.observed_at <= decision_at < item.expires_at and not item.disqualifiers)
        if not detections:
            continue
        sign = 1 if opinion.side is Side.LONG else -1
        structural_direction = structure.structural_direction if structure is not None else None
        trend = (1 if structural_direction == "up" else -1 if structural_direction == "down" else None)
        usable = structure is not None and state.trend_strength is not None and (
            trend is not None or state.regime == MarketRegime.RANGE.value)
        if state.regime == MarketRegime.RANGE.value:
            kinds = ("range",)
        elif trend is None or trend == 0:
            # Direction is unknown; preserve the opinion as an unweighted watch.
            kinds = ("continuation",)
        elif sign * trend > 0:
            kinds = ("continuation",)
        else:
            confirmed = context == ("up" if opinion.side is Side.LONG else "down")
            kinds = ("countertrend", "reversal") if confirmed else ("countertrend",)
        for kind in kinds:
            root = {"symbol": state.symbol, "strategy": opinion.strategy_id, "side": opinion.side.value,
                    "kind": kind, "anchors": sorted(opinion.anchor_hints),
                    "premise": opinion.invalidation_intent, "blueprint": opinion.blueprint_id}
            declaration = hashlib.sha256(json.dumps(root, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
            family = sorted((item for item in previous
                if (item.declaration_key or item.episode_key) == declaration),
                key=lambda item: (item.created_at, item.hypothesis_id))
            prior = family[-1] if family else None
            # ``status`` is subordinate to ``state`` and both axes are checked: a prior that the
            # updater already CLOSED is terminal even if a legacy/hand-built row still carries a
            # live ``state``, and a closed episode is never rebuilt into a live one (the mismatch
            # astra review item 17 found on the outage path, refused at its other end too).
            if prior is not None and (result[prior.episode_key].state in terminal
                                      or prior.status in TERMINAL_HYPOTHESIS_STATUS):
                if setup_digest is None or prior.setup_source_digest is None or setup_digest == prior.setup_source_digest:
                    continue
                # The former episode stays terminal in its durable revision;
                # current membership keeps only the new episode for this declaration.
                for old in family:
                    result.pop(old.episode_key, None)
                prior = None
            key = prior.episode_key if prior is not None else hashlib.sha256(
                (declaration + ":" + (setup_digest or "unknown_setup")).encode()).hexdigest()
            created = min(item.observed_at for item in detections) if prior is None else prior.created_at
            expires = min(item.expires_at for item in detections) if prior is None else prior.expires_at
            groups = supports.setdefault(key, {})
            for detection in detections:
                group = detection.evidence_group.value
                # One independent group contributes at most once. An overlapping
                # interpretation shares its support instead of duplicating it.
                contribution = min(opinion.group_scores.get(detection.evidence_group, 0),
                                   detection.strength * detection.reliability) / len(kinds)
                groups[group] = max(groups.get(group, 0), contribution)
            refs = tuple(sorted(set(state.evidence_refs + state.counter_evidence_refs)))
            hypothesis_id = prior.hypothesis_id if prior is not None else "hypothesis-" + hashlib.sha256(
                (key + ":" + created.isoformat()).encode()).hexdigest()[:24]
            current = ScenarioHypothesis(
                hypothesis_id, key, state.symbol, kind, opinion.side, opinion.style, None,
                "active" if usable and refs else "watching", created, expires,
                (opinion.invalidation_intent,), refs, state.digest, state.policy_version + "/hypothesis-v2",
                opinion.strategy_id, (opinion.opinion_id,),
                "initial_hypothesis" if prior is None else "source_revised",
                declaration, setup_digest if prior is None else prior.setup_source_digest,
            )
            # A re-birth (``prior is None``) starts with an EMPTY ledger by contract; a continuing
            # episode keeps the belief the updater built.
            result[key] = current if prior is None else _carry_belief(current, prior)
    total = sum(sum(groups.values()) for key, groups in supports.items() if result[key].state == "active")
    for key, item in tuple(result.items()):
        if item.state == "active" and total > 0:
            result[key] = replace(item, weight=sum(supports.get(key, {}).values()) / total)
        prior = priors.get(key)
        if prior is not None and prior.digest == result[key].digest:
            result[key] = replace(result[key], transition_reason=prior.transition_reason)
    return tuple(sorted(result.values(), key=lambda item: item.hypothesis_id))


class MaterializationAction(str, Enum):
    MATERIALIZED = "materialized"
    DEFER = "defer"
    REJECT = "reject"


@dataclass(frozen=True)
class MaterializationResult:
    action: MaterializationAction
    code: str
    candidate: Optional[ScenarioCandidate] = None

    def __post_init__(self) -> None:
        if not self.code.strip():
            raise ValueError("materialization result code must be non-empty")
        has_candidate = self.candidate is not None
        if has_candidate != (self.action is MaterializationAction.MATERIALIZED):
            raise ValueError("only MATERIALIZED results may carry a candidate")


def _result(action: MaterializationAction, code: str) -> MaterializationResult:
    return MaterializationResult(action=action, code=code)


def _bind_structural_policy_identity(
    candidate: ScenarioCandidate,
    policy: StructuralTargetPolicy,
) -> ScenarioCandidate:
    """Bind policy-dependent geometry to the persisted candidate/idempotency identity.

    Blueprints hash their market/opinion inputs before emitting legs. The injected structural
    policy can still change the selected target or whether an ADD rung exists, so that blueprint
    digest alone is not an authoritative persistence key. Re-hash it with the exact two runtime
    policy scalars at the shared materialization boundary; every weapon then receives the same
    collision-proof rule without relying on 18 hand-maintained payload dictionaries.
    """
    payload = {
        "blueprint_input_digest": candidate.input_digest,
        "structural_target_policy": {
            "round_trip_fee_fraction": policy.round_trip_fee_fraction,
            "max_cost_to_reward": policy.max_cost_to_reward,
            # S03: 거부 하한(``min_cost_recovery_reward_fraction``)이 읽는 스칼라. 이 값이 바뀌면
            # 어떤 후보가 물질화되는지가 바뀌므로 정책 지문에 함께 묶는다(정책 변경 간 충돌 금지).
            "round_trip_cost_fraction": policy.round_trip_cost_fraction,
        },
        # BOUND GEOMETRY (codex T3 S1, 2026-08-04): the blueprint digest hashes anchor IDs, not
        # the coordinates the anchors resolved to — a level whose band WIDTH changed while its mid
        # held (VPVR re-bin) yields different entry/SL/TP under the SAME digest, and the store's
        # INSERT OR IGNORE would then silently discard the fresh geometry while intents keep
        # executing the stale row's coordinates. Identity must mean "same trade": hash the exact
        # legs / invalidation / targets the candidate actually bound.
        "bound_geometry": {
            "side": candidate.side.value,
            "legs": [
                {
                    "role": leg.role.value,
                    "band": [leg.band.low, leg.band.high, leg.band.reference],
                    "allocation_frac": leg.allocation_frac,
                }
                for leg in candidate.legs
            ],
            "invalidation_boundary": candidate.invalidation.boundary,
            "targets": [
                {
                    "band": [t.band.low, t.band.high, t.band.reference],
                    "exit_frac": t.exit_frac,
                }
                for t in candidate.payoff.targets
            ],
        },
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    return replace(
        candidate,
        scenario_id=f"scenario-{digest[:20]}",
        input_digest=digest,
        thesis_plan=replace(candidate.thesis_plan, thesis_id=f"thesis-{digest[:16]}"),
    )


def _unsupported_overlays(blueprint, snapshot: SymbolSnapshot) -> frozenset:
    """The active market overlays this blueprint has NOT declared it can trade through.

    Overlay handling is a STRATEGY declaration, not a global veto (대표님 2026-07-21). The previous
    blanket rule — any active overlay DEFERs every strategy — was self-contradictory for the
    weapons whose entire thesis IS that regime: a funding-dislocation fade stands down exactly when
    DERIVATIVE_DISLOCATION fires, a volatility-burst scalp stands down exactly when VOL_SHOCK
    fires. With the two implemented overlays (VOL_SHOCK, DERIVATIVE_DISLOCATION) that made a single
    hysteretic flag silence the entire 18-weapon arsenal.

    A blueprint opts in per-overlay by declaring the ``allowed_overlays`` ClassVar (the same
    declaration style as ``declared_trigger_keys`` / ``declared_invalidation_rules``). The default
    is an EMPTY set, so every blueprint that declares nothing keeps the current conservative
    behaviour verbatim — this widens nothing on its own and is strictly backward compatible.
    Read defensively via ``getattr`` so a blueprint written before the ClassVar existed is a plain
    no-declaration case rather than an AttributeError.

    Overlays demoted to observe-only (``observe.models.OBSERVE_ONLY_OVERLAYS``) are never
    "unsupported" here regardless of what the blueprint declared — they are recorded onto the
    resulting candidate instead of deferring it (대표님 2026-07-21).
    """
    declared = getattr(blueprint, "allowed_overlays", frozenset())
    if not isinstance(declared, (frozenset, set)):
        # A malformed declaration must never silently widen the gate: treat it as "declared
        # nothing" (fail-closed), which reproduces the pre-declaration blanket behaviour.
        declared = frozenset()
    # ``gating_overlays`` applies the observe-only demotion (observe/models.OBSERVE_ONLY_OVERLAYS)
    # on top of the per-blueprint declaration. "Undeclared" is expressed as the complement of the
    # declared set so the SAME funnel the 03 detectors use also governs this layer — one demotion
    # decision, honoured identically at both, instead of two places that can drift.
    return gating_overlays(
        snapshot.market_conditions.overlays,
        frozenset(MarketOverlay) - frozenset(declared),
    )


def _build_exit_policy(
    blueprint,
    candidate,
    snapshot: SymbolSnapshot,
    *,
    external_deadline: Optional[datetime] = None,
):
    """The signal-driven ExitPolicy for a materialized candidate (S6), or ``None``.

    The weapon DECLARES ``thesis_kind`` + ``runner_fraction`` (blueprint class attrs — colocated,
    구조확정 1). This boundary derives the remaining two fields from the birth-frame CONTEXT:

    * ``style`` (S5) — SWING for a swing/day weapon in calm volatility, else SCALP. The weapon's
      manifest style (``candidate.style``) is the HTF-alignment signal: swing/day weapons fire only
      when a higher-TF trend backs the entry, so they warrant patient banking; scalp weapons ride a
      burst/fade and bank fast. A VOL_SHOCK forces SCALP regardless. (Superseded the earlier
      regime-based gate, which — the regime being directionless and "transition" most of the time —
      mislabeled every swing weapon SCALP and over-scaled patient trades, 2026-07-22 라이브.) This
      DERIVES the enum from candidate.style; it does not bind candidate.style as an ExitStyle (contract
      3 — the ratchet reads exit_policy.style). Style shapes only WINNER scale-out aggressiveness; the
      hard safety lines are style-independent.
    * ``structural_ceiling`` — the weapon's first structural target: the fair-value coordinate a
      MEAN_REVERSION fade rotates toward (signal_health's distance metric), inert context for the rest.

    ``None`` when the weapon has not declared a ``thesis_kind`` (an un-migrated blueprint keeps its
    price-target exit path — graceful rollout, never a hard break).
    """
    thesis_kind = getattr(blueprint, "thesis_kind", None)
    if not isinstance(thesis_kind, ThesisKind):
        return None
    runner_fraction = getattr(blueprint, "runner_fraction", None)
    if isinstance(runner_fraction, bool) or not isinstance(runner_fraction, (int, float)):
        return None
    conditions = snapshot.market_conditions
    # A weapon's OWN entry conditions encode its HTF-alignment: swing/day weapons fire only when a
    # higher-TF trend backs the entry (their 1h-EMA alignment gate), scalp weapons ride a burst/fade.
    # The manifest style (candidate.style ∈ {swing, day, scalp}) captures that disposition FAR better
    # than the directionless regime, which is "transition" most of the time and so mislabeled every
    # swing weapon SCALP → over-scaling patient trades (2026-07-22 라이브: A6_swing shed 3분만에).
    # This DERIVES the ExitStyle enum from candidate.style; it does NOT bind candidate.style AS an
    # ExitStyle (contract 3 holds — the ratchet still reads exit_policy.style). VOL_SHOCK forces SCALP.
    htf_trend_aligned = str(candidate.style).strip().lower() in ("swing", "day")
    volatility_shock = MarketOverlay.VOL_SHOCK in conditions.overlays
    style = determine_exit_style(
        htf_trend_aligned=htf_trend_aligned, volatility_shock=volatility_shock
    )
    structural_ceiling = (
        candidate.payoff.targets[0].band if candidate.payoff.targets else None
    )
    return ExitPolicy(
        thesis_kind=thesis_kind,
        style=style,
        runner_fraction=float(runner_fraction),
        structural_ceiling=structural_ceiling,
        # A weapon-declared EXTERNAL event clock (``resolve_external_deadline``). ``None`` for
        # every weapon that has none, which is what keeps the churn suppression byte-identical.
        external_deadline_at=external_deadline,
    )


# ── charter DECLARATION tables (S1 · 설계 §4.2 F2·F5) ────────────────────────────────────────────
# Keyed by what the thesis IS, which is the only axis 04 can declare — never by symbol (a per-symbol
# coefficient set would be a 5^6 = 15,625-trial search surface; Bailey·Borwein·López de Prado·Zhu
# 2014 counts N as the product of values searched per parameter, and at N=128 a random strategy's
# in-sample Sharpe already exceeds 2.6).
#
# Giveback tolerance ordering: a fade that hands profit back has FAILED its thesis; a continuation is
# supposed to sit through pullbacks. See ``ManagementCharterSpec.kind_giveback_mult`` for why these
# are NOT copied from the signal-health bands (opposite signs) and how the shrinkage keeps them inert
# until measured.
_KIND_GIVEBACK_MULT = {
    ThesisKind.MEAN_REVERSION: 0.6,
    ThesisKind.MOMENTUM: 1.0,
    ThesisKind.CONTINUATION: 1.4,
}
# Shared unit budget per thesis (pyramid + secondary TOGETHER). A mean-reversion position gets ONE
# unit — its planned ladder rung — and never pyramids, which is what the code already does for the
# pyramid family (MOMENTUM/CONTINUATION only); S5 promoted the same discipline to the secondary
# family (an MR position refuses secondary adds too — manage/secondary.py) and both draw the
# UNIFIED per-position unit budget below.
_KIND_ADD_UNITS = {
    ThesisKind.MEAN_REVERSION: 1,
    ThesisKind.MOMENTUM: 2,
    ThesisKind.CONTINUATION: 3,
}
# A range regime spends one unit of the budget: there is no trend to pyramid into.
_RANGE_ADD_UNIT_PENALTY = 1
# Anti-martingale: each unit is smaller than the one before. Kelly with serially correlated bets
# (Hsieh·Barmish·Gubner 2020, IEEE L-CSS) makes the optimal fraction largest immediately after
# confirmation and decay as 1/n toward the i.i.d. value, so a decreasing ladder is the discrete
# approximation of that decay — the Turtle's flat 1/2N ladder plus a hard cap is the cruder form.
_ADD_SIZE_RATIOS = (1.0, 0.5, 0.25)


def _build_management_charter(
    candidate: ScenarioCandidate,
    snapshot: SymbolSnapshot,
    exit_policy: Optional[ExitPolicy],
) -> Optional[ManagementCharterSpec]:
    """The 04 charter DECLARATION for a materialized candidate (S1), or ``None``.

    Two inputs, both already in hand at this boundary and nowhere downstream:

    * the weapon's thesis (via ``exit_policy`` — ``thesis_kind`` + the birth-context ``style``),
      which fixes the ratios/orderings;
    * the coherent snapshot, which supplies the ONE birth observation a later layer cannot recover:
      the ATR of the scenario's own judgment timeframe. ``entry/`` carries no candles at trigger time
      and the fill lane is deliberately driven from durable state only (no market reads), so an ATR
      not captured here does not exist later — and without it ``kappa`` (the whole normalization) is
      undefined.

    Fail-closed and silent: ``None`` whenever the thesis is undeclared, the entry legs disagree on
    their timeframe (the scenario then has no single judgment horizon), the timeframe is unsupported,
    or the ATR is not computable from the watermark-truncated window. A ``None`` charter is the same
    state as every legacy position — no behaviour depends on it in this slice.
    """
    if exit_policy is None:
        return None
    entry_timeframes = {
        leg.trigger.timeframe for leg in candidate.legs if leg.role is not LegRole.ADD
    }
    if len(entry_timeframes) != 1:
        return None
    timeframe_label = next(iter(entry_timeframes))
    try:
        timeframe = Timeframe(timeframe_label)
    except ValueError:
        return None
    # ``SymbolSnapshot.candles`` is validated closed-and-watermark-truncated at construction
    # (observe/models: ``validate_closed_candles``), so this window carries no unclosed bar and the
    # ATR cannot see the future. Same ATR organ (and default period) the payoff trail and the
    # invalidation decisiveness gate use — one ATR definition, not a second dialect.
    atr = warmed_wilder_atr(snapshot.candles.get(timeframe, ()), _CHARTER_ATR_PERIOD)
    if atr is None:
        return None
    regime = snapshot.market_conditions.primary_regime
    units = _KIND_ADD_UNITS[exit_policy.thesis_kind]
    if regime is MarketRegime.RANGE:
        units = max(0, units - _RANGE_ADD_UNIT_PENALTY)
    return ManagementCharterSpec(
        thesis_kind=exit_policy.thesis_kind,
        exit_style=exit_policy.style,
        kind_giveback_mult=_KIND_GIVEBACK_MULT[exit_policy.thesis_kind],
        add_units=units,
        add_size_ratios=_ADD_SIZE_RATIOS[:units],
        thesis_timeframe=timeframe.value,
        thesis_atr=atr,
        atr_period=_CHARTER_ATR_PERIOD,
        birth_regime=regime.value,
        max_holding_seconds=candidate.payoff.max_holding_seconds,
    )


def materialize_scenario(
    opinion: StrategyOpinion,
    level_book: LevelBook,
    snapshot: SymbolSnapshot,
    registry: BlueprintRegistry,
    *,
    target_policy: StructuralTargetPolicy = DEFAULT_STRUCTURAL_TARGET_POLICY,
    structure_policy: StructureLocationPolicy = DEFAULT_STRUCTURE_LOCATION_POLICY,
    stop_policy: StructuralStopPolicy = DEFAULT_STRUCTURAL_STOP_POLICY,
    ladder_policy: LadderPolicy = DEFAULT_LADDER_POLICY,
    strategy_state: StrategyState = StrategyState.ACTIVE,
) -> MaterializationResult:
    """의견 하나를 시나리오 후보로 실체화하거나, 왜 못 하는지 typed 코드로 답한다.

    ``strategy_state`` 는 이 의견을 낸 무기의 로스터 상태다(호출부가 자기 ``spec.state`` 를
    그대로 넘긴다). ``PASSIVE_OBSERVE`` 무기는 의견까지는 ACTIVE 와 똑같이 내되 여기서 멈춘다 —
    관측(원장 셀·group scores·opinion_id)은 남고 진입 후보만 생기지 않는다. 기본값이 ACTIVE 인
    것은 기존 호출부/픽스처를 그대로 두기 위함이고, 라이브 스캔 레인은 **반드시** 실제 상태를
    넘겨야 한다(안 넘기면 강등이 무력화된다).
    """
    if not isinstance(target_policy, StructuralTargetPolicy):
        raise TypeError("target_policy must be a StructuralTargetPolicy")
    if not isinstance(structure_policy, StructureLocationPolicy):
        raise TypeError("structure_policy must be a StructureLocationPolicy")
    if not isinstance(stop_policy, StructuralStopPolicy):
        raise TypeError("stop_policy must be a StructuralStopPolicy")
    if not isinstance(ladder_policy, LadderPolicy):
        raise TypeError("ladder_policy must be a LadderPolicy")
    if not isinstance(strategy_state, StrategyState):
        raise TypeError("strategy_state must be a StrategyState")
    if opinion.disposition is not OpinionDisposition.CANDIDATE:
        return _result(MaterializationAction.REJECT, "opinion_abstained")
    if len({opinion.symbol, level_book.symbol, snapshot.symbol}) != 1:
        return _result(MaterializationAction.REJECT, "symbol_mismatch")
    if len({opinion.frame_id, level_book.frame_id, snapshot.frame_id}) != 1:
        return _result(MaterializationAction.REJECT, "frame_mismatch")
    # 관측 전용 무기의 정지선. REJECT 인 이유: 이 축은 "데이터가 아직 안 좋다"(DEFER, 다음
    # 프레임에 재시도 가능)가 아니라 "이 무기는 배포가 바뀌기 전까지 이 셀을 후보로 만들 수
    # 없다"이며, 그것이 ``ScanDisposition.REJECT`` 의 정의다(structurally impossible for this
    # cell). 식별 검사 **뒤**, 데이터/기하 게이트 **앞**에 두어 PASSIVE 셀의 사유 코드가 시장
    # 상태에 따라 흔들리지 않게 한다 — 원장에는 "후보 의견이 났고(opinion_fired) 로스터 때문에
    # 멈췄다"가 한 가지 코드로 남는다.
    if not strategy_state.may_materialize:
        return _result(MaterializationAction.REJECT, PASSIVE_OBSERVE_CODE)
    # DATA-QUALITY / ENTRY-SAFETY SPLIT (대표님 2026-07-21). This gate used to DEFER on anything
    # that was not HEALTHY, which also caught PARTIAL — and PARTIAL means only that an OPTIONAL,
    # non-required field was missing or stale (observe/health.py assess_fields: ``required_failure``
    # is what produces UNUSABLE, everything else lands in PARTIAL). Blocking scenario CAPTURE on an
    # optional field starves the learning ledger for no safety gain.
    #
    # UNUSABLE stays fail-closed, and it is the correct boundary because it is strictly stronger
    # than "a required field failed": observe/builder.py:88-99 FORCES UNUSABLE on any temporal
    # integrity violation (a field whose event_time is in the future beyond the skew tolerance, or
    # an uncontracted field with unknown event_time). So no-lookahead is preserved by this gate,
    # not merely by convention.
    #
    # The remaining PIT defenses are per-field and per-strategy, i.e. FINER than this blanket
    # snapshot flag: observe/quality.py:103 grades a future-dated field non-VALID, and
    # strategy/requirements.py rejects a weapon whose own declared field is missing / non-VALID /
    # stale / event_time-less — such a weapon abstains and never reaches materialization at all.
    # Candles are watermark-truncated unconditionally. Entry safety is enforced independently and
    # LATER, against the live snapshot at trigger time: entry/watcher.py applies THIS SAME
    # UNUSABLE boundary plus per-input gates the entry decision actually depends on (the ``mark``
    # must be VALID and is re-graded against the decision clock), so a scenario captured on a
    # PARTIAL frame is recorded for learning and can only arm once its own inputs are sound.
    #
    # UPSTREAM CONSTRAINT (not this gate's to fix): strategy/primitives.py:65 ``usable()`` still
    # requires HEALTHY, and every active weapon's detector calls it — so on a PARTIAL frame no
    # opinion is produced and this relaxation is not yet reachable in production.
    if snapshot.data_health.state is DataHealthState.UNUSABLE:
        return _result(MaterializationAction.DEFER, "data_unusable")
    if level_book.quality is not LevelBookQuality.VALID:
        return _result(MaterializationAction.DEFER, "level_book_degraded")

    try:
        blueprint = registry.require_exact(opinion.strategy_id, opinion.blueprint_id)
    except (KeyError, ValueError):
        return _result(MaterializationAction.REJECT, "strategy_blueprint_mismatch")
    if opinion.side not in blueprint.supported_sides:
        return _result(MaterializationAction.REJECT, "side_unsupported")
    if _unsupported_overlays(blueprint, snapshot):
        return _result(MaterializationAction.DEFER, "market_state_unsupported")

    # ⚠️ 이 검사는 **존재(presence)** 만 본다 — "책에 그 kind 가 하나라도 있는가". "blueprint 가
    # 실제로 그 kind 의 기하를 썼는가"는 검사하지 않는다(F3, 2026-07-26 퀀트/grok 렌즈). 즉
    # ``all_of={"swing"}`` 를 선언한 무기가 책의 SWING 존재만으로 통과한 뒤 VPVR 노드 좌표로
    # 시나리오를 만들 수 있었다. 현재는 **각 무기가 자기 후보 순회를 선언한 kind 로 묶어** 그 구멍을
    # 막는다(``weapons/{A_pullback_swing,B_breakout_day,S_sweep_reversal_swing}`` 의 ``_LEVEL_KIND``);
    # 해결된 앵커의 kind 를 이 층에서 강제하는 전면 개정(계약을 '사용된 기하'로 재정의)은 별도
    # 슬라이스로 이월한다 — 그것은 18 개 무기 전부의 계약 의미를 바꾸는 변경이다.
    # ``near_levels`` 포함 (U12, quant REFUTE F2 accepted): 이 검사는 "책에 그 kind 가 하나라도
    # 있는가"인데, 근거리 파티션을 빼면 **책의 유일한 SWING 이 근거리 레벨일 때** A/B/S 의
    # ``AnchorContract(all_of={"swing"})`` 가 ``required_anchor_missing`` 으로 닫힌다 —
    # 검출기는 그 레벨로 의견을 냈는데 경계가 그 계보의 존재 자체를 부정하는 상태다
    # (생산자만 만들고 소비자를 안 고친 형태, §3-O①).
    available_kinds = {
        level.kind.value
        for level in level_book.supports
        + level_book.resistances
        + level_book.nodes
        + level_book.near_levels
    }
    available_kinds.update(anchor.kind.value for anchor in opinion.micro_anchors)
    if not blueprint.anchor_contract.is_satisfied_by(frozenset(available_kinds)):
        return _result(MaterializationAction.DEFER, "required_anchor_missing")

    try:
        candidate = blueprint.materialize(
            opinion,
            level_book,
            snapshot,
            target_policy=target_policy,
        )
        blueprint.assert_declared_emissions(candidate)
        validate_scenario_geometry(candidate, target_policy=target_policy)
        # ── 구조 스탑 + 추격 금지 (U13, 2026-09-14) ─────────────────────────────────────
        # 무기는 스탑을 **제안**하고 이 관문이 **집행**한다: 받치는 구조 너머로 넓히고,
        # 노이즈 바닥을 깔고, 그 구조가 손 닿는 거리(K_style × ATR)를 넘으면 거절한다.
        # 자세한 유도는 ``geometry_primitives/structural_stop`` 모듈 docstring.
        #
        # **U12 앞에 있어야 하는 이유**(astra A8 §E): U12 의 ``degenerate_stop`` ·
        # ``held_counter`` 근접거리 · ``backing_ratio`` 는 전부 **스탑 거리를 자로** 쓰는데
        # 이 관문이 그 자를 바꾼다. 순서가 뒤집히면 U12 는 **버려진 좌표**를 판정하게 된다.
        stop_verdict = resolve_structural_stop(
            candidate, level_book, snapshot, policy=stop_policy
        )
        if stop_verdict.reason is not None:
            raise BlueprintCannotMaterialize(stop_verdict.reason, defer=True)
        if stop_verdict.widened:
            candidate = apply_structural_stop(candidate, stop_verdict)
            # 넓힌 좌표를 **다시** 순서·비용 검사에 태운다. 넓히기는 순서 불변식을 깰 수
            # 없지만(스탑은 진입에서 멀어지기만 한다), 이 경계의 계약은 "여기를 떠나는 모든
            # 후보는 **최종** 좌표로 기하 검증을 통과했다"이다 — 검증된 좌표와 실린 좌표가
            # 다르면 그 검증은 아무것도 보증하지 않는다(§3-O①).
            validate_scenario_geometry(candidate, target_policy=target_policy)
        economical = apply_ladder_economics(candidate, ladder_policy)
        if economical is not candidate:
            candidate = economical
            blueprint.assert_declared_emissions(candidate)
            validate_scenario_geometry(candidate, target_policy=target_policy)
        # ── 진입 위치 × 구조 정합 (U12, 2026-09-13) ──────────────────────────────────────
        # 바로 위 순서·비용 검사와 **같은 자리**에 두는 이유가 그 함수의 주석 그대로다: 목표를
        # 만드는 경로가 무기마다 다르므로 무기 쪽에 얹으면 다음 무기가 또 우회한다. 이 검사는
        # 거기서 한 걸음 더 간다 — ``validate_scenario_geometry`` 는 후보 **안**의 좌표 순서만
        # 보고 레벨북을 아예 받지 않는데, "이 진입이 근처 구조와 충돌하는가"는 책이 있어야만
        # 답할 수 있는 질문이라 이 경계가 그 질문을 물을 수 있는 유일한 지점이다.
        #
        # DEFER 인 것도 같은 이유다: 구조 충돌은 무기가 잘못 만든 프로그래밍 오류가 아니라
        # **시장 상태**이고 다음 틱이면 달라진다(``target_inside_cost_floor`` 와 동형).
        # 사유 코드가 갈라져 있으므로 원장에서 어느 검사가 물렸는지 구분된다.
        location_rule = getattr(blueprint, "location_rule", LocationRule.OWN_STRUCTURE)
        if not isinstance(location_rule, LocationRule):
            # 오선언을 조용히 넓히지 않는다 — ``_unsupported_overlays`` 의 malformed 처리와
            # 같은 규율로 **보수적인 쪽**(레벨북 밖 구조로 간주)으로 닫는다. runway 와
            # held-counter 검사는 그대로 걸린다.
            location_rule = LocationRule.OWN_STRUCTURE
        verdict = assess_structure_location(
            candidate,
            level_book,
            location_rule=location_rule,
            target_policy=target_policy,
            policy=structure_policy,
        )
        if verdict.reason is not None:
            raise BlueprintCannotMaterialize(verdict.reason, defer=True)
        # The weapon's own declaration of an OUTSIDE clock that ends its premise (default None).
        # Resolved INSIDE this guard so a refusal from an override is an ordinary DEFER/REJECT code
        # rather than an escaped exception, and BEFORE the identity digest so nothing downstream can
        # observe a candidate whose deadline is still unknown.
        external_deadline = blueprint.resolve_external_deadline(opinion)
        candidate = _bind_structural_policy_identity(candidate, target_policy)
    except BlueprintCannotMaterialize as exc:
        action = MaterializationAction.DEFER if exc.defer else MaterializationAction.REJECT
        return _result(action, exc.code)
    except BlueprintDeclarationError as exc:
        return _result(
            MaterializationAction.REJECT,
            f"blueprint_declaration_error:{exc}",
        )

    # Stamp the point-in-time overlay state onto the accepted candidate. Applied AFTER the
    # blueprint's own emission/geometry assertions so a blueprint can neither set nor be blamed for
    # this field, and after authoritative ``input_digest`` / ``scenario_id`` have been bound to
    # both blueprint inputs and the runtime structural-target policy — so idempotency keys
    # (entry/idempotency.py uses input_digest) are byte-identical whether or not an overlay was
    # active, but NEVER collide across a policy change that alters target/ladder geometry.
    # S6: stamp the signal-driven ExitPolicy (thesis_kind/runner declared by the weapon; style +
    # structural_ceiling derived from the birth-frame context here). Applied AFTER the blueprint's
    # geometry/emission assertions and policy-bound digest — like market_overlays — so the weapon can neither
    # set nor be blamed for it and idempotency keys stay byte-identical. targets are KEPT (they remain
    # the sizing/edge geometry + the structural_ceiling source); the signal path OWNS exits (the entry
    # TP order is skipped in entry_execution and the manage TP1 partial is suppressed). ``None`` for an
    # un-migrated weapon -> the price-target path is unchanged (byte-identical rollout).
    exit_policy = _build_exit_policy(
        blueprint, candidate, snapshot, external_deadline=external_deadline
    )
    if snapshot.market_evidence is not None:
        state = snapshot.market_evidence
        setup_items = tuple(item for item in state.items if item.role == "setup"
            and item.group == "price_structure" and item.strength is not None
            and item.available_at <= state.as_of < item.expires_at)
        setup_closes = tuple(snapshot.candles.get(Timeframe(item.timeframe), ())[-1].close_time
            for item in setup_items if snapshot.candles.get(Timeframe(item.timeframe)))
        setup_at = (min(setup_closes) if setup_items and len(setup_closes) == len(setup_items)
                    and max(setup_closes) <= candidate.created_at else None)
        candidate = replace(candidate,
            closed_setup_source_digest=closed_setup_source_digest(state, decision_at=state.as_of),
            closed_setup_at=setup_at,
            thesis_plan=replace(
            candidate.thesis_plan,
            evidence_refs=tuple(dict.fromkeys(candidate.thesis_plan.evidence_refs +
                ("market_state:" + state.digest,) + state.evidence_refs + state.counter_evidence_refs)),
        ))
    if exit_policy is not None:
        candidate = replace(
            candidate, payoff=replace(candidate.payoff, exit_policy=exit_policy)
        )
    # S1: stamp the management charter DECLARATION on the same principle and at the same place as the
    # two stamps above (after geometry/emission assertions and after the identity digest is bound, so
    # idempotency keys are untouched). ``None`` for an un-migrated weapon or an uncomputable birth
    # ATR — the position then simply has no charter, which no behaviour depends on in this slice.
    return MaterializationResult(
        action=MaterializationAction.MATERIALIZED,
        code="scenario_materialized",
        candidate=replace(
            candidate,
            market_overlays=tuple(
                sorted(overlay.value for overlay in snapshot.market_conditions.overlays)
            ),
            charter_spec=_build_management_charter(candidate, snapshot, exit_policy),
        ),
    )


__all__ = [
    "PASSIVE_OBSERVE_CODE",
    "MaterializationAction",
    "MaterializationResult",
    "materialize_scenario",
]
