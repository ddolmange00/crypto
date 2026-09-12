"""Shared deterministic min-combine sizing core for risk-increasing legs.

Both the entry evaluator (:mod:`auto_trade.risk.engine`) and the management/add evaluator
(:mod:`auto_trade.risk.management`) size a risk-increasing leg the same way: an edge-tiered
per-trade risk target min-combined against every *remaining* budget (group risk / portfolio
heat / cluster heat / same-symbol notional / venue bracket / execution depth / edge capacity)
and finally the isolated-margin liquidation buffer folded into a margin capacity. This module
owns that resolution so the two evaluators cannot drift on the subtle float-exact
leverage/margin arithmetic (the entry test suite is the byte-for-byte regression witness).

Pure — no I/O, no order/broker surface. The caller assembles the geometry, resolves the
identity/eligibility denials, computes the ``HeatBudget`` once, and then hands the shared
context here; the caller owns building the reservation/approval from the result.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from typing import Dict, Mapping, Optional, Tuple, Union

from auto_trade.risk.edge_policy import edge_sizing
from auto_trade.risk.heat import HeatBudget
from auto_trade.risk.joint_allocation import campaign_remaining_risk_cash
from auto_trade.risk.models import (
    CampaignRiskCapacity,
    PortfolioRiskSnapshot,
    ReservationState,
    RiskLimits,
    VenueBracket,
)
from auto_trade.risk.liquidation import isolated_stop_leverage_cap
from auto_trade.risk.units import (
    RiskGeometry,
    quantity_from_risk,
    risk_from_quantity,
)
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility

# Reservation states that still consume live risk/margin budget (a released or consumed
# reservation frees its capacity). Single source shared by both evaluators' deny phase.
ACTIVE_RESERVATION_STATES = frozenset(
    {
        ReservationState.RESERVED,
        ReservationState.PARTIALLY_CONSUMED,
        ReservationState.RELEASE_PENDING,
        ReservationState.UNKNOWN_RECONCILE,
    }
)


@dataclass
class SizingTrace:
    """Write-only capture of ONE min-combine evaluation — evidence, never an input.

    The min-combine computes a candidate notional per budget, takes the minimum, and (on a refusal)
    returns only a reason string — so the answer to "WHICH cap was empty?" was computed and then
    discarded on every denial. That is why the 2026-07-26 ``no_addable_quantity`` ADD refusals could
    not be attributed to a cap. Handing an instance of this in makes the same numbers durable
    (``learn/risk_decisions.py``); it is filled by assignment only, is read by nothing inside the
    sizing, and every field is a value the resolution already produced. Passing ``None`` (the default)
    leaves the resolution byte-identical.

    ``candidates`` is the cap map at the moment of the outcome (``margin_capacity`` is absent when the
    resolution refused BEFORE the margin candidate was added — that absence is itself the fact that
    the leg died on a pre-margin budget). ``bindings`` are the winner(s): the candidates equal to the
    binding value under the same tolerance the approval's ``constraint_bindings`` uses.

    **One outcome owns the WHOLE trace.** Every write path sets all three fields together, so a reused
    instance can never mix a new outcome with a previous evaluation's candidate map (codex S3 — a
    refusal that never reached the min-combine must show an EMPTY map, not the last run's).
    """

    candidates: Dict[str, float] = field(default_factory=dict)
    bindings: Tuple[str, ...] = ()
    outcome: Optional[str] = None


def _binding_names(candidates: Mapping[str, float], value: float) -> Tuple[str, ...]:
    """Candidate names equal to ``value`` — the min-combine's winner set (one tolerance, one place)."""
    return tuple(
        name
        for name, item in candidates.items()
        if math.isclose(item, value, rel_tol=1e-9, abs_tol=1e-12)
    )


def _traced(
    trace: Optional[SizingTrace],
    outcome: str,
    candidates: Optional[Mapping[str, float]] = None,
) -> str:
    """Record ``outcome`` (+ the candidate map, when one exists yet) and hand the reason back.

    Returns its argument unchanged so a refusal site stays a one-line ``return`` — the trace cannot
    alter what the resolution returns or which branch it takes. A refusal with no candidate map yet
    CLEARS the map/bindings, so this outcome always describes this evaluation alone.
    """
    if trace is not None:
        trace.outcome = outcome
        trace.candidates = dict(candidates) if candidates else {}
        trace.bindings = (
            _binding_names(candidates, min(candidates.values())) if candidates else ()
        )
    return outcome


@dataclass(frozen=True)
class ResolvedSizing:
    """The float-exact output of the shared min-combine, ready to build a reservation."""

    quantity: float
    notional: float
    risk_cash: float
    leverage: float
    initial_margin: float
    bindings: Tuple[str, ...]
    arming_state: str
    group_risk_cap_cash: float
    portfolio_risk_cap_cash: float
    cluster_risk_cap_cash: float
    portfolio_margin_cap_cash: float


def open_symbol_notional(portfolio: PortfolioRiskSnapshot, *, symbol: str) -> float:
    """이 심볼로 **지금 열려 있는** 포지션의 명목 합(quote, mark 기준).

    venue 리스크 브래킷의 명목 상한은 포지션 하나가 아니라 **심볼 단위**의 거래소 사실이고, 06 도
    같은 범위로 예산을 짠다(아래 ``resolve_leg_sizing`` 의 ``venue_bracket`` 후보 =
    ``bracket.max_notional − 같은 심볼 전체 노출``). 그래서 체결 시 재검(ENTRY·ADD 레인)도 이 축만은
    같은 범위로 세야 한다 — 자기 포지션 정체만 세면 심볼 상한이 **포지션별 상한으로 축소**된다
    (교정 4차 S1 반례: 기존 별도 LEG ``5@100`` + 신규 ``5@101`` · 상한 1000 → 실제 노출 1005 인데
    505 만 보고 통과했다). 증거금·청산 블렌드의 범위는 포지션 정체(``scenario:leg:symbol:side``)로
    남는다(교정 3차 B) — 두 축은 다른 질문이다: "이 돈이 누구 주머니인가"(정체)와 "거래소가 이
    심볼에 허용한 명목이 얼마인가"(심볼).

    기준가는 06 과 같은 ``mark_price`` 다(예약은 여기서 세지 않는다 — 호출자가 자기 범위에 맞게
    더한다).
    """
    key = str(symbol).strip().upper()
    return sum(
        position.quantity * position.mark_price
        for position in portfolio.positions
        if position.symbol == key
    )


def active_symbol_exposure(
    portfolio: PortfolioRiskSnapshot,
    *,
    symbol: str,
    exclude_intent_id: Optional[str] = None,
) -> float:
    """venue bracket 축이 세는 **같은 심볼의 살아 있는 명목** — 06 과 체결 재검의 단일 SSOT.

    ``bracket.max_notional`` 은 심볼 단위의 거래소 사실이고, 06 의 ``venue_bracket`` 예산은
    ``max_notional − (열린 같은 심볼 포지션 + 활성 같은 심볼 예약)`` 이다(아래 ``resolve_leg_sizing``).
    체결 시 재검(ENTRY·ADD 레인)이 예약 항을 빠뜨리면 06 이 이미 예산에서 뺀 노출이 재검에서
    사라져 상한을 넘는 체결이 통과한다(교정 5차 (2) 반례: 타 활성 예약 500 + 06 승인 4.95@102 =
    1004.9 > 상한 1000 인데 예약을 세지 않아 통과했다). 그래서 두 소비자가 **같은 함수**를 쓴다.

    ``exclude_intent_id`` 는 **이 체결로 종결되는 자기 예약**만 뺀다(그 예약의 명목은 지금 세는
    체결 명목으로 실현되므로 두 번 세면 자기 자신과 충돌한다). 06 은 아직 자기 예약을 만들기 전에
    평가하므로 이 인자를 쓰지 않는다(``None``).

    기준가는 열린 포지션 = ``mark_price``(``open_symbol_notional``), 예약 = 승인 명목이다 — 06 과
    같은 좌표다. **원가(진입가) 기준 블렌드는 이 축에 섞지 않는다**(교정 5차 (1) 반례: 부모
    ``5@102`` · mark 100 · ADD ``5@100`` · 상한 1000 → 06 은 mark 노출 1000 으로 수량 5 를 승인하는데
    원가 바닥 1010 을 쓰던 재검은 그 승인을 거부했다). 원가/포지션 정체 블렌드는 증거금·청산 축의
    좌표로 남는다.
    """
    total = open_symbol_notional(portfolio, symbol=symbol)
    key = str(symbol).strip().upper()
    own = None if exclude_intent_id is None else str(exclude_intent_id).strip()
    for reservation in portfolio.reservations:
        if reservation.state not in ACTIVE_RESERVATION_STATES:
            continue
        if reservation.symbol != key:
            continue
        if own is not None and reservation.intent_id == own:
            continue
        total += reservation.notional
    return total


def available_margin_at_fill(
    portfolio: PortfolioRiskSnapshot,
    *,
    position_id: str,
    own_intent_id: Optional[str],
    own_retained_fraction: float,
) -> float:
    """실현 좌표에서 이 체결을 받칠 수 있는 **가용 증거금**(quote) — 이중 계상 없이.

    ``PortfolioRiskSnapshot.available_balance`` 는 ``equity − 열린 포지션 증거금`` 이고
    (``risk/portfolio_reducer``), **예약은 빼지 않는다**. 그래서 체결 시 자본 검사는 그 값을 그대로
    쓸 수도, 예약 중복을 이유로 생략할 수도 없다(교정 2차 4 — 생략했더니 가용 100 · 필요 100.5 인
    체결이 통과했다). 세 항을 명시적으로 조정한다:

    * **자기 예약** → 이 체결 뒤에도 **실제로 살아 있을 잔량**만 뺀다. 그 유지분을 정하는
      ``own_retained_fraction`` 은 **조회된 예약 증거금 대비** 비율이다(교정 4차 (2)) — 조회값
      ``RiskReservation.initial_margin`` 자체가 승인 원금이 아니라 **지금 남은 잔량**이기 때문이다
      (``infra/effect_store._transition_reservation_for_projection``: working passive row 가 남은
      partial 은 ``PARTIALLY_CONSUMED`` + ``residual_* = 전액 × (1 − 누적체결/요청)`` 을 **매 전이마다
      다시 쓰고**, 조회는 그 잔여를 ``initial_margin`` 자리에 실어 보낸다 — ``_reservation_from_row``;
      전량 체결과 X6 단발 partial 은 ``CONSUMED`` = 잔량 0). 그래서 원장 공식(전액 기준 미체결 비율)을
      그대로 이 인자에 넘기면 이미 줄어든 잔량에 다시 곱해 유지분을
      **과소계상**한다: 승인 100 · 누적 체결 5/10 → 7/10 이면 원장 잔량은 50 → 30 인데, 조회된 50 에
      원승인 기준 0.3 을 곱하면 유지분 15(가용 500 → 485)이고 정답은 30(가용 470)이다. 계약대로의
      값은 **현재 잔량 대비** = ``(요청 − 체결후 누적) / (요청 − 체결전 누적)`` = 이 예에서 0.6 이다.
      교정 3차 A: 체결 **금액**을 예약에서 빼던 첫 판은 수명주기와 어긋나 전량 체결(승인
      10@100·L10·예약 100 → 10@99)에서 잔량 1 을, X6 단발(5@100)에서 잔량 50 을 남겨 통과해야 할
      체결을 거부했다.
    * **타 예약** → 아직 체결되지 않은 약속이므로 전액 차감.
    * **같은 포지션의 증거금** → ``available_balance`` 가 이미 뺐지만 호출자의 필요 증거금은 그
      포지션까지 덮는 **블렌드** 증거금이므로 되더한다(같은 돈을 두 번 세지 않는다). 되더하는
      범위는 필요 증거금의 범위와 **같은 식별자**여야 한다 — 원장의 포지션 정체는
      ``scenario:leg:symbol:side``(``infra/effect_store.position_identity``)이고, 심볼·방향만 같은
      형제 포지션은 **다른 증거금 주머니**다. 교정 3차 B: 심볼·방향으로 되더하던 첫 판은 형제
      포지션의 증거금을 이 체결의 재원으로 세어(부모·형제 각 1@100·L10 · W30 · ADD 2@100 →
      필요 30 · 가용 30) 통과시켰다.

    ENTRY 와 ADD 가 같은 함수를 부른다 — 두 레인이 다른 산술로 같은 잔고를 세면 그것이 곧
    이원화다. 오늘 그 세 호출 레인(ENTRY X6 단발 · passive 잔여 taker fallback · ADD)은 모두
    ``own_retained_fraction=0.0`` 을 넘긴다 — 비영 유지분을 만드는 반복 maker 체결(X7)은
    ``app/entry_execution._record_passive_delta`` 가 원장에 직접 기록하고 이 helper 를 부르지
    않는다. 즉 비영 경로는 **단위 테스트로만 잠긴 계약**이고 라이브 생산자는 아직 없다.
    """
    if (
        isinstance(own_retained_fraction, bool)
        or not math.isfinite(own_retained_fraction)
        or not 0.0 <= own_retained_fraction <= 1.0
    ):
        raise ValueError("own_retained_fraction must be finite and in [0, 1]")
    key = str(position_id).strip()
    if not key:
        raise ValueError("position_id must be non-empty")
    own_reserved = 0.0
    other_reserved = 0.0
    for reservation in portfolio.reservations:
        if reservation.state not in ACTIVE_RESERVATION_STATES:
            continue
        if own_intent_id is not None and reservation.intent_id == own_intent_id:
            own_reserved += reservation.initial_margin
        else:
            other_reserved += reservation.initial_margin
    own_retained = own_reserved * own_retained_fraction
    same_position_margin = sum(
        position.initial_margin
        for position in portfolio.positions
        if position.position_id == key
    )
    return max(
        0.0,
        portfolio.available_balance - other_reserved - own_retained + same_position_margin,
    )


def resolve_leg_sizing(
    *,
    geometry: RiskGeometry,
    symbol: str,
    allocation_frac: float,
    reservation_group_id: str,
    candidate_cluster: str,
    edge: EdgeEstimate,
    feasibility: ExecutionFeasibility,
    portfolio: PortfolioRiskSnapshot,
    bracket: VenueBracket,
    limits: RiskLimits,
    heat: HeatBudget,
    capacity_exhausted_reason: str,
    zero_capacity_reason: Optional[str] = None,
    existing_leg_risk_cash: float = 0.0,
    forced_leverage: Optional[float] = None,
    max_quantity: Optional[float] = None,
    max_risk_cash: Optional[float] = None,
    size_multiplier: float = 1.0,
    execution_cost_tail_r: Optional[float] = None,
    trace: Optional[SizingTrace] = None,
    campaign_capacity: Optional[CampaignRiskCapacity] = None,
    increment_unpaid_cost_quote: Optional[float] = None,
    decision_at: Optional[datetime] = None,
    campaign_thesis_root_id: Optional[str] = None,
) -> Union[ResolvedSizing, str]:
    """Min-combine an edge target against every remaining budget + liquidation buffer.

    Returns a :class:`ResolvedSizing` on success or a denial-reason ``str``. ``allocation_frac``
    is the leg's share of the per-trade risk (1.0 for an ADD, which carries no leg split).
    ``zero_capacity_reason`` — when provided — short-circuits to that reason if the pre-margin
    remaining capacity is already zero (a follow-on add whose blended exposure fills a cap),
    leaving the entry caller (``None``) byte-identical.

    ``campaign_capacity`` adds root lifetime B/L and unpaid cash to this same
    min-combine. It requires an independently bound ``campaign_thesis_root_id``,
    aware ``decision_at``, and known per-unit ``increment_unpaid_cost_quote``.
    Capacity shares the portfolio version and is visible by decision_at; its
    cutoff need not equal portfolio.as_of. None preserves isolated legacy calls.
    Existing campaign amounts exclude this increment. The cash cap uses gross
    current group B and deducts L/active/pending/tail exactly once.

    ``existing_leg_risk_cash`` (F4) nets the position's already-open risk out of the per-trade
    *and* group R budget so the *blended* position owns one per-trade R (Goal.md §4.3 "blended
    전체 재승인"); as a trail/BE shrinks the open risk, add budget frees again (Turtle sequencing).
    ``forced_leverage`` (F1) pins the leg to the position's inherited isolated leverage instead of
    freely choosing one: a ``forced_leverage`` above the leg's safe leverage denies
    ``position_leverage_exceeds_safe`` (conservative), and the add margin becomes
    ``notional / forced_leverage`` (a smaller margin than a freely-chosen low leverage — the
    false-allow the blended buffer re-check then catches). Entry passes neither (0.0 / None) and
    stays byte-identical.

    ``max_quantity`` (PYR-1) is a caller-supplied QUANTITY ceiling that enters as ONE MORE
    min-combine candidate (``proof_cushion``, converted to notional at the leg's entry price). It can
    only ever REDUCE the resolved size — no existing budget, hard cap, or liquidation check is
    relaxed or reordered by it. Today's producer is the 08 pyramid cushion bound
    (``adds.proof_preserving_add_quantity_cap``): an add big enough to un-prove a proven runner would
    freeze its trail, so the unit is capped by the profit cushion that pays for it. ``None`` (entry
    and every non-pyramid path) leaves the candidate set byte-identical.

    ``max_risk_cash`` (S07, R4 §2-c) is the RISK-CASH ceiling the correlation-aware joint
    allocation solved for this leg, entering as ONE MORE min-combine candidate
    (``allocation_cap``, converted to notional through the leg's own geometry exactly as the group
    / heat / cluster budgets are). It is what makes the allocation an ALLOCATION rather than a
    report: before S07 검수 the solved weights had no consumer at all, so changing a candidate's
    weight from ``1`` to ``1e-9`` left the approved quantity identical (Codex ① / quant #5 /
    safety F4). Like every other candidate here it can only REDUCE — no budget, hard cap or
    liquidation check is relaxed or reordered by it, and ``None`` (an approval made outside an
    allocation context: a management path, a unit scope, a leg whose gate published no binding)
    leaves the candidate set byte-identical. An UNRECORDED ceiling is not a ceiling of zero.

    ``size_multiplier`` (HF-3) is the shrink-only hazard factor in ``(0, 1]``
    (``risk/hazard_sizing_policy.hazard_size_multiplier``) applied to the FINAL ``allowed_notional``,
    i.e. AFTER the whole min-combine and BEFORE the quantity is derived. Because quantity and
    risk_cash are both linear in the notional at a fixed geometry (``quantity = notional /
    entry_price``, ``risk_cash = quantity * stop_distance``) and ``initial_margin = notional /
    leverage`` on the pinned-leverage (ADD) path, all four outputs come out ``m`` times the unscaled
    resolution — whichever cap was binding — up to the venue step grid the quantity is finally
    quantized onto (ADD-1: ``quantize(m*q)``, which can only truncate DOWNWARD by less than one step,
    never up). That is the property the ADD lane needs and the reason the multiplier is applied here
    rather than folded into ``limits``:

      * scaling ``limits`` only moves the ``trade_risk`` / ``group_budget`` candidates, so a leg bound
        by ``execution_capacity`` / ``margin_capacity`` / ``proof_cushion`` / heat / cluster /
        ``symbol_notional`` / ``venue_bracket`` got NO shrink at all (a silent no-op), and
      * the group-budget candidate subtracts already-reserved risk (``ΣR``, in UNSCALED cash) from a
        SCALED cap, so ``m*cap - ΣR - m*X`` could go NEGATIVE and REFUSE an add that calm conditions
        allowed (``ΣR > m*(cap - X)``) — a hazard artifact, not a risk judgment.

    ``bindings`` (and the trace's candidate map) stay the UNSCALED winner set on purpose: "which cap
    was tightest" is a fact about the book, not about the hazard, and reporting a hazard-scaled winner
    would make the diagnosis lie about what constrained the leg. The multiplier can only reduce, so it
    never moves the leg past a cap the unscaled winner already satisfied. When the shrink lands below
    representable size the leg is refused with ``hazard_shrunk_to_dust`` (a POSITIVE binding value —
    the cause is the hazard factor, not an empty budget; see ``learn/risk_decisions``'s causal
    boundary). ``1.0`` (entry and every non-hazard caller) is byte-identical.

    ``trace`` (P2-D0-b) is an optional :class:`SizingTrace` the caller hands in to CAPTURE the
    candidate map + winner + outcome of this resolution for the durable 06 verdict plane. It is
    write-only — nothing here reads it — so ``None`` (every existing caller) is byte-identical.

    VENUE QUANTITY FILTER (ADD-1 M3) — the resolved quantity is finally quantized DOWN onto the
    bracket's ``step_size`` grid and checked against ``min_quantity`` / ``min_notional``; a size the
    venue would reject denies ``below_venue_minimum`` instead of minting an unsubmittable reservation.
    The size is never raised to reach a minimum. It applies to BOTH risk-increasing lanes (this is
    their shared min-combine) and to NO risk-reducing lane (an exit does not size here at all).
    """
    # Explicit campaign context is separate from absent legacy context. It never
    # obtains a wall clock or guesses a zero unpaid cost. Portfolio.as_of can lag
    # the actual evaluation cutoff (e.g. after an approval-time book receipt).
    if campaign_capacity is not None:
        if type(campaign_capacity) is not CampaignRiskCapacity:
            raise ValueError("campaign_capacity must be CampaignRiskCapacity")
        if campaign_thesis_root_id is None:
            return _traced(trace, "campaign_root_unavailable")
        if not isinstance(campaign_thesis_root_id, str) or not campaign_thesis_root_id.strip():
            raise ValueError("campaign_thesis_root_id must be nonempty text")
        if campaign_capacity.thesis_root_id != campaign_thesis_root_id:
            return _traced(trace, "campaign_root_mismatch")
        if decision_at is None:
            return _traced(trace, "campaign_evaluation_time_unavailable")
        if (not isinstance(decision_at, datetime) or decision_at.tzinfo is None
                or decision_at.utcoffset() is None):
            raise ValueError("decision_at must be timezone-aware")
        if campaign_capacity.portfolio_version != portfolio.version:
            return _traced(trace, "campaign_portfolio_version_mismatch")
        if campaign_capacity.as_of > decision_at or portfolio.as_of > decision_at:
            return _traced(trace, "campaign_capacity_from_future")
        if increment_unpaid_cost_quote is not None and (
            type(increment_unpaid_cost_quote) not in (int, float)
            or not math.isfinite(increment_unpaid_cost_quote) or increment_unpaid_cost_quote < 0
        ):
            raise ValueError("increment_unpaid_cost_quote must be finite and non-negative")
    if (
        isinstance(size_multiplier, bool)
        or not isinstance(size_multiplier, (int, float))
        or not math.isfinite(size_multiplier)
        or not 0.0 < size_multiplier <= 1.0
    ):
        # Shrink-only by contract: above 1 would RELAX a budget (no hazard axis may) and a non-finite
        # one would silently distort every output. Fail loud rather than size on garbage.
        raise ValueError("size_multiplier must be finite and within (0, 1]")
    # S03 (b): tail 은 **생산 분모**로 정규화된 무차원 수다. 이 거래의 R(= 무장 스톱 거리)로
    # 환산해서 먹여야 엣지 LCB 가 같은 자를 쓴다. 호출자가 이미 환산했으면 그 값을 쓴다 —
    # 06 진입 레인은 판정에 쓴 것과 **같은** 수를 넘기므로 ``edge_sizing`` 이 두 번 불려도
    # 위험 비율이 갈라질 수 없다(one formula, no forked risk fraction).
    if execution_cost_tail_r is None:
        execution_cost_tail_r = feasibility.cost_tail_r_for(geometry.stop_distance_quote)
    sizing = edge_sizing(edge, limits, execution_cost_tail_r=execution_cost_tail_r)
    risk_fraction = sizing.risk_fraction
    if risk_fraction <= 0:
        return _traced(trace, "edge_not_selectable")

    group_risk_cap_cash = portfolio.equity * risk_fraction
    if existing_leg_risk_cash > 0:
        # ADD path (F4): the blended position owns one per-trade R; net the open risk out.
        trade_risk_budget_cash = (
            portfolio.equity * risk_fraction * allocation_frac - existing_leg_risk_cash
        )
        if trade_risk_budget_cash > 0:
            _, target_notional = quantity_from_risk(
                equity=portfolio.equity,
                risk_fraction=trade_risk_budget_cash / portfolio.equity,
                geometry=geometry,
            )
        else:
            target_notional = 0.0
    else:
        _, target_notional = quantity_from_risk(
            equity=portfolio.equity,
            risk_fraction=risk_fraction * allocation_frac,
            geometry=geometry,
        )
    existing_group_risk_cash = (
        sum(
            reservation.risk_cash
            for reservation in portfolio.reservations
            if reservation.group_id == reservation_group_id
            and reservation.state in ACTIVE_RESERVATION_STATES
        )
        + existing_leg_risk_cash
    )
    remaining_group_risk_cash = max(0.0, group_risk_cap_cash - existing_group_risk_cash)
    position_risk_cash = sum(position.risk_cash or 0.0 for position in portfolio.positions)
    position_margin_cash = sum(position.initial_margin for position in portfolio.positions)
    position_cluster_risk_cash = sum(
        position.risk_cash or 0.0
        for position in portfolio.positions
        if position.correlation_cluster == candidate_cluster
    )
    portfolio_reservation_cap_cash = max(
        0.0,
        portfolio.equity * limits.max_portfolio_heat_fraction - position_risk_cash,
    )
    cluster_reservation_cap_cash = max(
        0.0,
        portfolio.equity * limits.max_cluster_heat_fraction - position_cluster_risk_cash,
    )
    portfolio_margin_reservation_cap_cash = max(
        0.0,
        min(
            portfolio.available_balance,
            portfolio.equity * limits.max_total_margin_fraction - position_margin_cash,
        ),
    )
    remaining_heat_cash = heat.portfolio_remaining_cash
    remaining_margin_cash = max(
        0.0,
        min(
            portfolio.available_balance,
            portfolio.equity * limits.max_total_margin_fraction
            - heat.initial_margin_cash,
        ),
    )
    remaining_cluster_cash = heat.cluster_remaining_cash[candidate_cluster]
    # PER-LEG MARGIN FOOTPRINT (2026-09-03 live post-mortem). The leverage solver below picks the
    # LOWEST leverage that fits the leg into its margin basis (``ceil``), so a basis equal to the WHOLE
    # remaining budget made every entry swallow 50~100% of it (``initial_margin ∈ (basis/2, basis]``):
    # live the budget went $5,000 → $2,334 → $44 → 0 in three entries and the next 52 evaluations were
    # refused, i.e. ``max_leverage`` was a no-op and the bot was a one-position bot. The basis is now
    # the per-LEG footprint (``RiskLimits.per_leg_margin_fraction``): every risk-increasing leg —
    # LEG1, a ladder LEG2, an ADD unit — may carry at most one footprint of margin, so a position grows
    # in footprint-sized units and the remaining budget (``remaining_margin_cash``, which already nets
    # every open position's margin) still bounds the portfolio. Same-symbol margin is deliberately NOT
    # netted here: a per-POSITION cap would have let LEG1 consume the whole footprint and left every
    # follow-on leg a zero basis (quant REFUTE S3-3). This changes only which leverage carries the SAME
    # notional: every notional cap, the liquidation-buffer solver and ``max_leverage`` still bound the
    # leg as before. ``None`` dial → basis == remaining budget → byte-identical.
    margin_basis = min(
        remaining_margin_cash,
        portfolio.equity * limits.effective_per_leg_margin_fraction,
    )
    if remaining_group_risk_cash > 0:
        _, remaining_group_notional = quantity_from_risk(
            equity=portfolio.equity,
            risk_fraction=remaining_group_risk_cash / portfolio.equity,
            geometry=geometry,
        )
    else:
        remaining_group_notional = 0.0
    if remaining_heat_cash > 0:
        _, remaining_heat_notional = quantity_from_risk(
            equity=portfolio.equity,
            risk_fraction=remaining_heat_cash / portfolio.equity,
            geometry=geometry,
        )
    else:
        remaining_heat_notional = 0.0
    if remaining_cluster_cash > 0:
        _, remaining_cluster_notional = quantity_from_risk(
            equity=portfolio.equity,
            risk_fraction=remaining_cluster_cash / portfolio.equity,
            geometry=geometry,
        )
    else:
        remaining_cluster_notional = 0.0
    active_same_symbol_notional = active_symbol_exposure(portfolio, symbol=symbol)
    remaining_symbol_notional = max(
        0.0,
        portfolio.equity * limits.max_symbol_notional_fraction
        - active_same_symbol_notional,
    )
    candidates = {
        "trade_risk": target_notional,
        "group_budget": remaining_group_notional,
        "execution_capacity": feasibility.capacity_notional,
        "portfolio_heat": remaining_heat_notional,
        "cluster_heat": remaining_cluster_notional,
        "symbol_notional": remaining_symbol_notional,
        "venue_bracket": max(0.0, bracket.max_notional - active_same_symbol_notional),
    }
    campaign_remaining = None
    if campaign_capacity is not None:
        campaign_remaining = campaign_remaining_risk_cash(
            campaign_capacity, current_group_budget_cash=group_risk_cap_cash,
        )
        if campaign_remaining is None or increment_unpaid_cost_quote is None:
            return _traced(trace, "campaign_risk_unavailable", candidates)
        unit_cash = geometry.stop_distance_quote + increment_unpaid_cost_quote
        if not math.isfinite(unit_cash):
            return _traced(trace, "campaign_risk_unavailable", candidates)
        candidates["campaign_budget"] = (campaign_remaining / unit_cash) * geometry.entry_price
        if campaign_remaining <= 0:
            return _traced(trace, "campaign_budget_exhausted", candidates)
    if edge.graduated:
        candidates["edge_capacity"] = edge.capacity_notional
    if max_risk_cash is not None:
        if not math.isfinite(max_risk_cash) or max_risk_cash < 0:
            raise ValueError("max_risk_cash must be finite and non-negative when provided")
        # Notional at the SAME derivation ``quantity_from_risk`` uses (risk cash -> quantity ->
        # notional), written out here because an allocation ceiling can legitimately exceed equity
        # (a solve made against a far larger capital line is simply NON-BINDING) while
        # ``quantity_from_risk`` guards its fraction to ``(0, 1)``. A ceiling above every other
        # candidate is a no-op, never an error — and never a size increase.
        candidates["allocation_cap"] = (
            max_risk_cash / geometry.stop_distance_quote
        ) * geometry.entry_price
    if max_quantity is not None:
        if not math.isfinite(max_quantity) or max_quantity < 0:
            raise ValueError("max_quantity must be finite and non-negative when provided")
        # Quantity ceiling -> notional at the SAME entry price ``quantity_from_risk`` divides by, so
        # the resolved quantity lands at/below the ceiling on the round trip (the producer already
        # subtracts a float margin).
        candidates["proof_cushion"] = max_quantity * geometry.entry_price
    non_margin_notional_cap = min(candidates.values())
    if zero_capacity_reason is not None and non_margin_notional_cap <= 0:
        return _traced(trace, zero_capacity_reason, candidates)
    if margin_basis <= 0:
        # An exhausted margin budget is NOT a liquidation-buffer problem: the solver would return 0
        # for a zero basis and the old code reported that as ``liquidation_buffer_unavailable``
        # (live: 52 such denies while the buffer still admitted 41x). Name the real cause, and record
        # the margin candidate as the EMPTY cap so the trace keeps its documented semantic ("absent
        # margin_capacity" = died on a pre-margin budget; here the margin budget itself is the 0 cap).
        candidates["margin_capacity"] = 0.0
        return _traced(trace, "margin_capacity_exhausted", candidates)
    safe_leverage = isolated_stop_leverage_cap(
        geometry=geometry,
        bracket=bracket,
        max_leverage=limits.max_leverage,
        notional_cap=non_margin_notional_cap,
        available_margin_cash=margin_basis,
        liquidation_buffer_fraction=limits.liquidation_buffer_fraction,
    )
    if safe_leverage < 1:
        return _traced(trace, "liquidation_buffer_unavailable", candidates)
    if forced_leverage is not None:
        # ADD path (F1): the leg inherits the position's single isolated leverage. A pinned
        # leverage above the leg's safe leverage cannot keep the buffer -> deny (conservative).
        if forced_leverage > safe_leverage and not math.isclose(
            forced_leverage, safe_leverage, rel_tol=1e-12, abs_tol=1e-12
        ):
            return _traced(trace, "position_leverage_exceeds_safe", candidates)
        candidates["margin_capacity"] = margin_basis * forced_leverage
    else:
        candidates["margin_capacity"] = margin_basis * safe_leverage
    allowed_notional = min(candidates.values())
    if not math.isfinite(allowed_notional) or allowed_notional <= 0:
        return _traced(trace, capacity_exhausted_reason, candidates)
    bindings = _binding_names(candidates, allowed_notional)
    if size_multiplier != 1.0:
        # HF-3: ONE application point for the hazard, on the min-combine's WINNER. Every cap above was
        # evaluated at full strength (so no safety line is scaled) and the result is exactly ``m`` times
        # the unscaled leg, whichever cap bound it. ``bindings`` deliberately keeps the unscaled winner.
        allowed_notional *= size_multiplier
        if allowed_notional * geometry.stop_fraction / portfolio.equity <= 0:
            # Shrunk below a representable risk fraction (``quantity_from_risk`` requires > 0).
            return _traced(trace, "hazard_shrunk_to_dust", candidates)
    allowed_risk_fraction = (
        allowed_notional * geometry.stop_fraction / portfolio.equity
    )
    quantity, allowed_notional = quantity_from_risk(
        equity=portfolio.equity,
        risk_fraction=allowed_risk_fraction,
        geometry=geometry,
    )
    # ---- venue quantity filter (ADD-1 M3) — the LAST step before the leg becomes an approval ----
    # The exchange grid (LOT_SIZE stepSize / minQty, MIN_NOTIONAL) is a HARD venue fact, so a size
    # that cannot be submitted must never become a reservation: quantize DOWN onto the step grid and
    # DENY when the result is under a minimum. Raising the size to reach ``min_notional`` is
    # forbidden (06 Goal.md M3) — that would silently buy MORE risk than every budget above allowed.
    # Placed here, in the ONE min-combine both risk-increasing lanes share, so ENTRY and ADD are
    # filtered identically and the approval/reservation/order all carry the SAME venue-legal quantity
    # (``ApprovedOrder.payload_digest`` folds the quantity, so quantizing after the approval would
    # either break that digest's re-derivation or over-reserve against a smaller submitted size).
    # A risk-REDUCING exit never routes through here — an exit must be able to leave a position whose
    # residual is below minQty, and a real venue applies different rules to reduce-only orders.
    quantized_quantity = bracket.quantize_quantity(quantity)
    if campaign_remaining is not None and quantized_quantity * unit_cash > campaign_remaining:
        # The venue's IEEE grid snapping must not raise a campaign ceiling.
        # Refuse before approval; never change an approved quantity downstream.
        return _traced(trace, "campaign_budget_exceeded", candidates)
    if not bracket.meets_venue_minimums(quantized_quantity, geometry.entry_price):
        return _traced(trace, "below_venue_minimum", candidates)
    if forced_leverage is None and limits.min_size_fraction_of_intent > 0:
        # ECONOMIC SIZE FLOOR (2026-09-03 live post-mortem): a leg the caps have shrunk to a crumb of
        # its intended risk is dust — full fees, a full-R ledger outcome and a symbol lock for no
        # position decision. Measured on the quantized quantity (what would actually be submitted)
        # against the ``trade_risk`` target. This is a DENY reason like any other from 06's point of
        # view; whether it is retryable is the ENTRY LANE's contract (``app/entry_execution`` holds the
        # intent on this reason instead of consuming it — a 06 ``RISK_DENIED`` would otherwise retire
        # the leg, quant REFUTE S2-1). ADD legs on the pinned-leverage path have their own unit floor
        # (``min_add_fraction_of_open``).
        intended_risk_cash = target_notional * geometry.stop_fraction
        if (
            intended_risk_cash > 0
            and risk_from_quantity(quantized_quantity, geometry)
            < limits.min_size_fraction_of_intent * intended_risk_cash
        ):
            return _traced(trace, "size_below_economic_floor", candidates)
    if quantized_quantity != quantity:
        # Re-derive the dependent exposure from the quantized quantity on the SAME product the
        # approval's own consistency check uses (``notional == quantity * entry_price``), so the
        # truncation cannot leave notional/risk_cash/margin describing a size that is not submitted.
        quantity = quantized_quantity
        allowed_notional = quantity * geometry.entry_price
    risk_cash = risk_from_quantity(quantity, geometry)
    if forced_leverage is not None:
        # Leverage is fixed to the position's; margin_capacity already capped allowed_notional at
        # remaining_margin * forced_leverage, so initial_margin <= remaining_margin_cash holds.
        leverage: float = forced_leverage
        initial_margin = allowed_notional / forced_leverage
    else:
        raw_leverage = allowed_notional / margin_basis
        if math.isclose(raw_leverage, round(raw_leverage), rel_tol=1e-12, abs_tol=1e-12):
            raw_leverage = float(round(raw_leverage))
        if raw_leverage > safe_leverage and not math.isclose(
            raw_leverage, safe_leverage, rel_tol=1e-12, abs_tol=1e-12
        ):
            return _traced(trace, "liquidation_buffer_unavailable", candidates)
        leverage = max(1, min(safe_leverage, math.ceil(raw_leverage)))
        if leverage > safe_leverage:
            return _traced(trace, "liquidation_buffer_unavailable", candidates)
        initial_margin = allowed_notional / leverage
    if trace is not None:
        # The approval's own ``constraint_bindings`` are the winner set here (same tuple), so the
        # trace of an approved leg and the approval agree by construction.
        trace.outcome = "resolved"
        trace.candidates = dict(candidates)
        trace.bindings = bindings
    return ResolvedSizing(
        quantity=quantity,
        notional=allowed_notional,
        risk_cash=risk_cash,
        leverage=leverage,
        initial_margin=initial_margin,
        bindings=bindings,
        arming_state=sizing.arming_state,
        group_risk_cap_cash=group_risk_cap_cash,
        portfolio_risk_cap_cash=portfolio_reservation_cap_cash,
        cluster_risk_cap_cash=cluster_reservation_cap_cash,
        portfolio_margin_cap_cash=portfolio_margin_reservation_cap_cash,
    )


__all__ = [
    "ACTIVE_RESERVATION_STATES",
    "ResolvedSizing",
    "SizingTrace",
    "active_symbol_exposure",
    "available_margin_at_fill",
    "open_symbol_notional",
    "resolve_leg_sizing",
]
