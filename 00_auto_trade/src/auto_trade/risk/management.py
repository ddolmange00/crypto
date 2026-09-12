"""R4'' — the single risk gate for 08-originated risk-increasing (ADD) intents.

``evaluate_management_intent`` is the entry evaluator's mirror for a management ADD: same
deterministic min-combine and reservation machinery (:mod:`auto_trade.risk.sizing`), but the
add is *never* sized in isolation. The ADD grows an already-open isolated position, so every
control is evaluated on the **blended** (existing + add) exposure — an add that would clear its
own leg budgets is still denied if the combined position breaches a hard line:

* **Single leverage (F1).** Isolated margin has one leverage per symbol; the add *inherits*
  ``position.leverage``. A pin above the leg's safe leverage denies ``position_leverage_exceeds_safe``,
  and the add margin is ``notional / position.leverage`` — the blended buffer re-check sees the
  true (small) inherited margin, not a false-allow from an add's own free low leverage.
* **Worst-fill sizing (F2).** Quantity/risk and the approved price use the loss-side band extreme
  (LONG = band high, SHORT = band low), so any actual fill has risk <= budget.
* **Full-band stop clearance (F3).** The *entire* add band must sit beyond the stop
  (LONG ``stop < band_low``, SHORT ``stop > band_high``).
* **Blended owns one per-trade R (F4).** The position's already-open risk is netted out of the
  per-trade and group R budget (Goal.md §4.3 "blended 전체 재승인"); as a trail/BE shrinks the open
  risk the add budget frees again (Turtle sequencing accounting), and an already-exhausted budget
  denies ``no_addable_quantity``.
* **Context↔portfolio consistency (F5).** The handed ``OpenPositionContext`` must match its exact
  durable parent (id, symbol, side, quantity, leverage and version), else ``position_context_mismatch``
  (fail-closed against a phantom or stale context).
* **Blended isolated liquidation buffer.** The whole position (existing + add) must keep MM+buffer
  at the planned stop on the blended average / combined quantity.
* **A minimum MEANINGFUL unit (ADD-1).** Beyond the venue's own grid/minimums (enforced in the shared
  min-combine as ``below_venue_minimum``), an add must be at least
  ``limits.min_add_fraction_of_open`` of the open quantity or it denies ``add_below_min_unit`` — a
  crumb-sized scale-in only pays fees. Neither filter ever UP-sizes to reach a minimum.

Directional discipline vs 07 (Goal.md §4.2-4.3): an ADD is a *risk increase*, so — unlike a
risk-reducing exit — it is blocked by ``kill_entries``, ``protection_debt``, unknown orders, and
an unprotected (stop-less) position. Layering: this module imports the ``ManageIntent`` contract
and the ``manage_intent_payload_digest`` SSOT from ``manage.intent`` (a one-way risk->manage
dependency; manage never imports risk, so no cycle) and reuses the pure ``_identity``
/ ``_source_digest`` helpers from ``engine`` so the reservation/approval identity scheme is
byte-identical to entry. No I/O, no order/broker surface.

42h wiring contract (consumed by the later app-layer manage tick — not code here):
  1. 42h posts ``resolved.initial_margin`` / ``resolved.leverage`` as the ADD's *actual* isolated
     collateral — it must NOT re-leverage the fill (the inherited-leverage buffer proof above only
     holds if the executed margin equals what 06 sized).
  2. ``OpenPositionContext`` and the ``PortfolioRiskSnapshot`` must be reduced from the *same*
     durable checkpoint (F5 rejects a drift, but same-source assembly is the contract).
  3. ``consumed_leg_ids`` / ``unknown_order_count`` are real reconcile outputs — never a literal 0.
Post-sizing denials return a single reason (entry pattern — a sizing/buffer stop is one fact); the
identity/eligibility phase accumulates all reasons.
"""

from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Optional, Tuple

from auto_trade.manage.intent import ManageIntent, manage_intent_payload_digest
from auto_trade.risk.economic_geometry import (
    BaselineInputs,
    BaselineLane,
    BaselinePolicy,
    GeometryVerdict,
    solve_economic_geometry,
)
from auto_trade.risk.engine import _identity, _source_digest
from auto_trade.risk.heat import project_heat
from auto_trade.risk.liquidation import projected_liquidation_price
from auto_trade.risk.joint_allocation import AllocationBinding, campaign_unpaid_cost_per_unit
from auto_trade.risk.models import (
    CampaignRiskCapacity,
    OpenPositionContext,
    PortfolioRiskSnapshot,
    ReservationState,
    RiskApproval,
    RiskDecision,
    RiskLimits,
    RiskReservation,
    VenueBracket,
)
from auto_trade.risk.sizing import SizingTrace, resolve_leg_sizing
from auto_trade.risk.units import risk_geometry
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility
from auto_trade.scenario.geometry_primitives.structural_target import (
    add_rung_reward_fraction,
)
from auto_trade.strategy.models import Side

# 06's integrity self-check delegates to the manage-side canonical SSOT (F6) so the producer
# (build_add_intent) and this verifier hash byte-identically — no hand-copied payload dict.
expected_manage_intent_payload_digest = manage_intent_payload_digest


def _worst_fill_price(intent: ManageIntent) -> float:
    """Loss-side band extreme (F2): the max-risk fill within the add band.

    LONG pays up to ``band_high`` (largest distance above the stop); SHORT sells down to
    ``band_low`` (largest distance below the stop). Sizing and pricing at this extreme guarantees
    any actual fill inside the band carries risk <= the sized budget. ``ManageIntent.add_band`` is
    a bare ``(low, high)`` pair (no explicit reference), so the extreme is fully determined by side.
    """
    low, high = intent.add_band
    return high if intent.side is Side.LONG else low


def evaluate_management_intent(
    intent: ManageIntent,
    position: OpenPositionContext,
    edge: EdgeEstimate,
    feasibility: ExecutionFeasibility,
    portfolio: PortfolioRiskSnapshot,
    bracket: VenueBracket,
    limits: RiskLimits,
    now: datetime,
    *,
    size_multiplier: float = 1.0,
    attempt_identity: Optional[str] = None,
    sizing_trace: Optional[SizingTrace] = None,
    allocation_binding: Optional[AllocationBinding] = None,
    campaign_capacity: Optional[CampaignRiskCapacity] = None,
    campaign_thesis_root_id: Optional[str] = None,
) -> RiskDecision:
    """Approve or deny an 08 risk-increasing ADD against blended portfolio state.

    With ``campaign_capacity``, ``campaign_thesis_root_id`` must independently
    identify the parent's durable root. Missing provenance cannot be inferred
    from capacity itself. None capacity preserves the isolated legacy interface.

    Accumulates *all* identity/eligibility denial reasons (never first-only, like entry). On
    success returns a :class:`RiskDecision` carrying a position-bound RiskApproval (worst-fill add
    price, existing stop, inherited leverage) and a RiskReservation sharing the scenario's group.

    ``sizing_trace`` (P2-D0-b) is the same optional write-only capture the entry evaluator takes: it
    preserves the blended min-combine's candidate map / winner / outcome so a durable
    ``no_addable_quantity`` row can name the cap that was empty (``learn/risk_decisions.py``). Never
    read here, so the judgment is byte-identical with or without it.

    ``size_multiplier`` (HF-3) is the shrink-only hazard factor in ``(0, 1]`` — the SAME policy output
    the entry lane applies (``risk/hazard_sizing_policy``). It is handed DOWN to the shared min-combine
    (``resolve_leg_sizing``), which evaluates every budget at FULL strength and then scales the winning
    ``allowed_notional`` ONCE. Quantity, risk_cash and initial_margin are all linear in that notional at
    a fixed geometry and pinned leverage, so the approved ADD is ``m`` times the calm ADD (up to the
    venue step grid, which only ever truncates further down — ADD-1) whichever cap was binding.

    WHAT THE AXIS GUARANTEES (stated precisely — FIX-D; the earlier "never refuses one" was FALSE after
    ADD-1): a hazard never denies an ADD for a BUDGET-COORDINATE reason — no cap is mixed across scaled
    and unscaled units, so ``no_addable_quantity`` / ``ReservationCapExceeded`` cannot be manufactured
    by the multiplier. It CAN deny by shrinking the leg under an ABSOLUTE floor (the two exceptions
    below), which is a judgment, not an artifact: below those floors "smaller" no longer exists.

    The two lanes apply the SAME multiplier at DIFFERENT points, and the asymmetry is deliberate (§3-J):

      * ENTRY scales the LIMITS ratio-preservingly (``apply_size_multiplier``), because there the stop
        geometry is DERIVED from the policy ratio ``risk_fraction / target_notional_fraction`` —
        scaling the final size instead would leave the stop of a full-size entry on a half-size leg.
      * ADD scales the final SIZE, because an ADD inherits the position's existing stop (its geometry is
        a given, not a policy output) and its R budget nets out the already-open leg risk. Scaling the
        LIMITS there produced two defects: ``m*cap - existing`` collapsed the increment (HF-2's
        ``no_addable_quantity`` reproduction), and after HF-2 coupled the two R terms the same shrink
        still mis-scaled the group budget against UNSCALED active reservations (``m*cap - ΣR - m*X``)
        while leaving a leg bound by any NON-R cap (margin / execution capacity / proof cushion / heat /
        cluster / symbol notional / venue bracket) completely unshrunk.

    The blended risk stays ``existing + m*(cap - existing) <= cap`` on the R-bound path, i.e. inside the
    UNSCALED per-trade cap, so this is never more permissive than a calm ADD.

    Untouched by the multiplier, deliberately: every hard safety line (liquidation buffer, heat,
    portfolio / cluster / symbol / bracket caps, ``max_leverage``) is evaluated on unscaled limits, and
    the inherited leverage is not rescaled.

    THE TWO ABSOLUTE-FLOOR EXCEPTIONS — both fail CLOSED, i.e. they refuse the risk increase rather
    than mis-size it:

    1. the blended liquidation-buffer re-check below is not monotone in the add size. Its slope is
       ``d/dq = worst_fill/leverage - (worst_fill - stop) - stop*mmr - worst_fill*buffer_fraction``,
       which is POSITIVE at low inherited leverage — there a SMALLER add contributes less margin than
       it adds required buffer, so a hazard-shrunk add can fail a buffer check the full-size add
       passed. That is a real property of blended isolated margin, not an artifact of where the
       multiplier is applied.
    2. ADD-1's two dust floors are ABSOLUTE, so a deep enough shrink lands under them and denies
       (``below_venue_minimum`` in the shared min-combine, ``add_below_min_unit`` here). This is the
       intended reading of a hazard: if the risk-off factor leaves only a crumb, the correct action is
       to add NOTHING and wait, not to pay a full round-trip fee for a sliver. A hazard is a reason to
       be smaller, and below these floors "smaller" stops existing.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if (
        isinstance(size_multiplier, bool)
        or not isinstance(size_multiplier, (int, float))
        or not math.isfinite(size_multiplier)
        or not 0.0 < size_multiplier <= 1.0
    ):
        # Shrink-only by contract: a multiplier above 1 would RELAX a risk budget, which no hazard
        # axis may ever do, and a non-finite one would silently distort sizing. Fail loud.
        raise ValueError("size_multiplier must be finite and within (0, 1]")
    if attempt_identity is not None:
        if not isinstance(attempt_identity, str) or not attempt_identity.strip():
            raise ValueError("attempt_identity must be a non-empty string when provided")
        attempt_identity = attempt_identity.strip()
    reasons = []

    # ---- identity / integrity ------------------------------------------------
    if intent.payload_digest != expected_manage_intent_payload_digest(intent):
        reasons.append("manage_intent_payload_digest_mismatch")
    if now < intent.created_at or now > intent.expires_at:
        reasons.append("intent_stale")
    if position.position_id != intent.position_id:
        reasons.append("position_identity_mismatch")
    if position.symbol != intent.symbol:
        reasons.append("position_symbol_mismatch")
    if position.side is not intent.side:
        reasons.append("position_side_mismatch")
    if edge.cell_key != intent.cell_key:
        reasons.append("edge_cell_key_mismatch")
    if not edge.fresh_and_matched(
        now,
        strategy_id=intent.cell_key.strategy_id,
        scenario_id=intent.scenario_id,
        side=intent.side,
        style=intent.cell_key.style,
    ):
        reasons.append("edge_not_selectable")

    # ---- edge economics (graduated only) + feasibility -----------------------
    current_net_r_lcb = edge.net_lcb_after_execution_cost(
        feasibility.cost_tail_r_for(
            abs(_worst_fill_price(intent) - position.current_stop)
        )
        if position.current_stop is not None
        and abs(_worst_fill_price(intent) - position.current_stop) > 0
        else feasibility.conservative_cost_tail_r
    )
    if edge.graduated:
        if current_net_r_lcb <= 0:
            reasons.append("edge_not_selectable_after_current_cost")
        if edge.capacity_notional <= 0:
            reasons.append("edge_capacity_unavailable")
    if feasibility.scenario_id != intent.scenario_id or not feasibility.usable(now):
        reasons.append("execution_not_feasible")
    if intent.cell_key.style not in limits.style_base_r:
        reasons.append("risk_style_unconfigured")

    # ---- portfolio freshness + risk-increase safety line (Goal.md §4.3-4) ----
    if portfolio.as_of > now:
        reasons.append("portfolio_snapshot_from_future")
    elif (now - portfolio.as_of).total_seconds() > limits.max_portfolio_age_seconds:
        reasons.append("portfolio_snapshot_stale")
    if portfolio.protection_debt_quantity > 0:
        reasons.append("protection_debt")
    if position.unknown_order_count > 0:
        reasons.append("unknown_orders")
    # An ADD is a risk increase, so kill blocks it — the polar opposite of the 07 risk-reduce
    # lane, which stays open under kill (Goal.md §4.4).
    if portfolio.kill_entries:
        reasons.append("kill_entries")
    if intent.symbol not in portfolio.allowed_symbols:
        reasons.append("symbol_not_allowed")
    candidate_cluster = portfolio.correlation_clusters.get(intent.symbol)
    if candidate_cluster is None:
        reasons.append("correlation_cluster_unknown")
    if portfolio.daily_pnl <= -(portfolio.equity * limits.max_daily_loss_fraction):
        reasons.append("daily_loss_limit")
    if not bracket.usable(now, version=portfolio.bracket_version, symbol=intent.symbol):
        reasons.append("venue_bracket_unusable")

    # ---- context <-> portfolio consistency (F5, fail-closed) -----------------
    parent_rows = [
        item
        for item in portfolio.positions
        if item.position_id == position.position_id
    ]
    if (
        len(parent_rows) != 1
        or parent_rows[0].symbol != position.symbol
        or parent_rows[0].side is not position.side
        or parent_rows[0].quantity != position.open_quantity
        or parent_rows[0].leverage != position.leverage
        or parent_rows[0].position_version is None
        or parent_rows[0].position_version != position.position_version
    ):
        reasons.append("position_context_mismatch")

    # ---- position idempotency / version / full-band protection ---------------
    # Idempotency keys on the SCENARIO planned add-leg id (42i-f, lead judgment 2), NOT the physical
    # ``leg_id`` — that is the parent position leg the ADD grows (shared by every add, so it would
    # false-block on the first add). ``consumed_leg_ids`` are the planned add-legs already filled.
    if intent.planned_add_leg_id in position.consumed_leg_ids:
        reasons.append("leg_already_consumed")
    if intent.position_version != position.position_version:
        reasons.append("stale_position_version")
    band_low, band_high = intent.add_band
    if position.current_stop is None:
        # No live protective stop => risk increase is forbidden (Goal.md §4.2).
        reasons.append("unprotected_position_add")
    else:
        # F3: the *entire* band must clear the stop on the profit side (mid-only would let a
        # partial-band fill enter already past invalidation).
        long_bad = intent.side is Side.LONG and not position.current_stop < band_low
        short_bad = intent.side is Side.SHORT and not position.current_stop > band_high
        if long_bad or short_bad:
            reasons.append("add_band_crosses_stop")

    # ── ADD 레인의 공통 경제기하 (S03) ────────────────────────────────────────────────
    # 진입 레인과 **같은 계약**(``solve_economic_geometry``)을 읽되, 스톱만은 재유도하지 않고
    # 포지션이 이미 무장한 ``current_stop`` 을 그대로 쓴다 — no-retreat 권한은 08 이 소유하며
    # 06 이 스톱을 다시 정하면 그 불변식이 깨진다. 그래서 R 분모는 R_pos(= |worst fill −
    # 현 스톱|)이고, 이 레인은 처음부터 자기일관이었다((b) 불일치의 대상이 아니다).
    # 목표가 없는 신호주도 add 는 보상 축이 참여하지 않는다(진입 레인의 targetless 와 동일).
    # 스톱이 밴드를 관통한 좌표(위 ``add_band_crosses_stop``)에서는 기하를 풀지 않는다: 그 좌표는
    # 이미 사유가 확정된 거부이고, 극단적으로 ``current_stop == worst_fill`` 이면 R 이 0 이라
    # 재해가 퇴화 기하만 돌려준다 — 사유를 두 번 세지 않도록 여기서 조기 종료한다(safety REFUTE S2).
    geometry = None
    if position.current_stop is not None and "add_band_crosses_stop" not in reasons:
        worst_fill = _worst_fill_price(intent)
        ladder_reference = (
            None
            if intent.ladder_entry_near_edge is None
            else (
                min(intent.ladder_entry_near_edge, position.entry_price)
                if intent.side is Side.LONG
                else max(intent.ladder_entry_near_edge, position.entry_price)
            )
        )
        geometry = solve_economic_geometry(
            side=intent.side,
            entry_reference=worst_fill,
            band_low=intent.add_band[0],
            band_high=intent.add_band[1],
            invalidation_price=position.current_stop,
            target_near_edge=intent.target_near_edge,
            execution_cost_tail_r=feasibility.conservative_cost_tail_r,
            cost_r_denominator_quote=feasibility.r_denominator_quote,
            # 손익분기는 다리별 수수료 x 지연 정확식으로 잰다 — 진입 레인·04 와 같은 자.
            cost_rates=limits.cost_rates,
            armed_stop_override=position.current_stop,
            baseline=BaselinePolicy(
                min_reward_to_risk=limits.min_reward_to_risk,
                max_entry_cost_r=limits.max_entry_cost_r,
                max_fill_risk_drift=limits.max_fill_risk_drift,
                target_notional_fraction=limits.target_notional_fraction,
                round_trip_fee_fraction=limits.round_trip_fee_fraction,
            ),
            # 옛 ADD 레인 재현 입력: 이 레인은 스톱을 역산하지 않았고(살아 있는 스톱) ENTRY 전용
            # 비용/드리프트 게이트도 없었다. 사다리 rung 게이트는 부모/사다리 기준가를 먹었다.
            baseline_inputs=BaselineInputs(
                lane=BaselineLane.ADD, ladder_reference=ladder_reference
            ),
        )
        # W 는 판정 입력이므로 거부 행에도 실린다(교정 3차 D — ENTRY 레인과 같은 규약).
        geometry = geometry.with_equity(portfolio.equity)
        if geometry.verdict is GeometryVerdict.INVALID:
            reasons.extend(geometry.reasons)

    # A persisted LADDER rung is re-priced against the CURRENT runtime policy, not trusted merely
    # because its birth policy once admitted it. This prevents old active scenario rows from
    # surviving a fee increase with a now-sub-economic add. PYRAMID intents carry no ladder edge.
    if intent.ladder_entry_near_edge is not None and geometry is not None:
        # 좌표를 여기서 다시 유도하지 않는다 — 위 공통 경제기하가 이미 확정한 판정 앵커를 읽는다
        # (S03: 한 거래는 한 좌표계).
        adverse_entry = geometry.adverse_entry
        economic_reference = (
            min(intent.ladder_entry_near_edge, position.entry_price)
            if intent.side is Side.LONG
            else max(intent.ladder_entry_near_edge, position.entry_price)
        )
        # 사다리 rung 은 "LEG1 대비 얼마나 유리하게 사느냐"가 경제 내용이라 목표 축과 다른
        # 비교다. 하한은 그 개선분이 **왕복 집행 비용(수수료 + 양 다리 지연)을 갚는가** —
        # 강등된 0.33 배수가 아니라 비용 자체다(S03: 게이트는 비용 회수 가능성만 남긴다).
        rung_improvement = abs(economic_reference - adverse_entry)
        if add_rung_reward_fraction(
            entry_near_edge=economic_reference,
            add_price=adverse_entry,
            side=intent.side,
        ) <= 0 or rung_improvement <= limits.round_trip_cost_fraction * adverse_entry:
            reasons.append("add_rung_reward_under_fee_floor")

    heat = project_heat(portfolio, limits)
    if heat.unknown_reason:
        reasons.append(heat.unknown_reason.split(":", 1)[0])

    if reasons:
        return RiskDecision(False, tuple(reasons), geometry=geometry)

    # ---- blended min-combine sizing (add is never evaluated alone) -----------
    # The add leg is sized on its worst-fill (F2) -> existing stop geometry, through the shared
    # min-combine whose caps already net out open positions + active reservations. F4 additionally
    # nets the open leg risk out of the per-trade/group R budget (blended owns one R), and F1 pins
    # the add to the position's inherited isolated leverage.
    worst_fill = _worst_fill_price(intent)
    risk_geo = risk_geometry(
        entry_price=worst_fill,
        stop_price=position.current_stop,
        side=intent.side,
    )
    reservation_group_id = f"reserve-{intent.scenario_id}"
    # Side-aware LOSS distance (never the raw magnitude): a breakeven-or-better stop (LONG stop >=
    # entry / SHORT stop <= entry) has locked in profit, so the existing leg's downside risk is 0 —
    # ``abs(entry - stop)`` would instead net a phantom (profit-sized) risk out of the R budget and
    # under-size / wrongly deny the ADD. ``max(loss_distance, 0)`` floors a profit-side stop to 0.
    existing_loss_distance = (
        position.entry_price - position.current_stop
        if intent.side is Side.LONG
        else position.current_stop - position.entry_price
    )
    existing_leg_risk_cash = position.open_quantity * max(existing_loss_distance, 0.0)
    resolved = resolve_leg_sizing(
        geometry=risk_geo,
        campaign_capacity=campaign_capacity,
        campaign_thesis_root_id=campaign_thesis_root_id,
        decision_at=now,
        increment_unpaid_cost_quote=(None if campaign_capacity is None else campaign_unpaid_cost_per_unit(
            side=intent.side, rates=limits.cost_rates, stop_price=risk_geo.stop_price,
            entry_price=risk_geo.entry_price,
            unpaid_entry_book_quote=max(0.0, (geometry.adverse_entry - risk_geo.entry_price)
                if intent.side is Side.LONG else (risk_geo.entry_price - geometry.adverse_entry)),
        )),
        # S03 (b): 이 레인의 R 은 R_pos(= |worst fill − 현 스톱|)이고 feasibility 도 같은 분모로
        # 생산된다. 소비 지점을 명시해 두 자가 갈라질 여지를 없앤다.
        execution_cost_tail_r=feasibility.cost_tail_r_for(risk_geo.stop_distance_quote),
        symbol=intent.symbol,
        allocation_frac=1.0,
        reservation_group_id=reservation_group_id,
        candidate_cluster=candidate_cluster,
        edge=edge,
        feasibility=feasibility,
        portfolio=portfolio,
        bracket=bracket,
        limits=limits,
        heat=heat,
        capacity_exhausted_reason="no_addable_quantity",
        zero_capacity_reason="no_addable_quantity",
        existing_leg_risk_cash=existing_leg_risk_cash,
        forced_leverage=position.leverage,
        # PYR-1 cushion bound (quant REFUTE S1): an add that un-proves a proven runner freezes its
        # trail, so 08 measures the affordable unit from the profit cushion and hands it down as ONE
        # MORE min-combine candidate. It never relaxes a budget — the final quantity stays
        # ``min(every existing cap, max_add_quantity)``. ``None`` (a LADDER / unproven position)
        # leaves the candidate set unchanged.
        max_quantity=intent.max_add_quantity,
        # S07 (R4 §2-c) — ADD 레인도 같은 배분 상한을 문다. ADD 는 배분 벡터의 **자유 열이 아니라**
        # 부모 포지션과 같은 셋업 열(R4 항목 4)이므로 이 레인에는 자기 몫의 해가 없다. 그래서 04
        # 게이트가 발행하는 배치 결속의 ``allocated_r`` = **그 해가 쓰지 않고 남긴 공유 자본**을
        # 상한으로 쓴다: ADD 는 마지막 공동 해가 남겨둔 여유 안에서만 자랄 수 있고, 그 해가 이미
        # 다 배분했으면 0 이다. 상한이라 수량을 줄이기만 하며, 결속이 없으면(관리 단독 기동·구
        # 행) ``None`` 으로 종전과 byte-identical. **아직 아닌 것(침묵하지 않고 기록)**: manage
        # tick 에서 후보 벡터를 다시 조립해 ADD 크기 자체를 공동 해로 푸는 것은 S15 다.
        max_risk_cash=(
            None
            if allocation_binding is None
            else allocation_binding.allocated_r
            * portfolio.equity
            * max(limits.style_base_r.values())
        ),
        # HF-3 — the hazard is applied to the min-combine's WINNER (one place, after every cap has been
        # evaluated at full strength), so the approved ADD is exactly ``m`` times the calm ADD no matter
        # which cap bound it, and the durable caps this leg records stay UNSCALED (a hazard-scaled
        # ``group_risk_cap_cash`` row would become ``MIN(cap)`` for the NEXT, calm leg of the same
        # scenario group and refuse it with ``ReservationCapExceeded``).
        size_multiplier=size_multiplier,
        trace=sizing_trace,
    )
    if isinstance(resolved, str):
        # 사이징 단계 거부도 기하를 싣는다 — census 의 분모는 "평가된 좌표 전부"이고,
        # 여기서 떨어뜨리면 ADD 레인만 그 행이 비어 두 레인 비교가 어긋난다(검수 6).
        return RiskDecision(False, (resolved,), geometry=geometry)

    # ---- minimum MEANINGFUL add (ADD-1) -------------------------------------
    # The venue floor (``below_venue_minimum``, applied inside the shared min-combine) only stops
    # what the exchange itself would reject — $5-50 of notional. That is still dust against this
    # account, and the 2026-07-27 ledger shows exactly what it produces: 15 ADDs into one DOGE
    # position at $0.13 / $0.26 / $0.28 ... each paying a full round trip to move the blended average
    # by nothing. An add must be a UNIT of the position it grows, so it is measured as a fraction of
    # the CURRENT open quantity (``limits.min_add_fraction_of_open``, Turtle 4-unit lineage — see the
    # field's own basis note). DENY, never up-size: whatever cap produced the crumb (the proof
    # cushion, a freed margin sliver, the netted R budget) is a real constraint, and the correct
    # answer to "the budget only affords dust" is to add NOTHING and wait for a real unit.
    min_unit_quantity = position.open_quantity * limits.min_add_fraction_of_open
    if resolved.quantity < min_unit_quantity * (1.0 - 1e-9):
        return RiskDecision(False, ("add_below_min_unit",), geometry=geometry)

    # ---- blended isolated-margin liquidation buffer re-check -----------------
    # Mirror the entry single-bracket buffer inequality (liquidation.isolated_stop_leverage_cap) on
    # the *blended* coordinates: existing (@ inherited leverage, entry-posted margin) + add (@ the
    # same leverage). This is the "add 단독 평가 금지" lock — a leg that cleared its own buffer is
    # still denied when the combined isolated position cannot keep MM+buffer at the planned stop.
    add_quantity = resolved.quantity
    blended_quantity = position.open_quantity + add_quantity
    blended_cost = position.open_quantity * position.entry_price + add_quantity * worst_fill
    blended_avg = blended_cost / blended_quantity
    blended_notional = blended_quantity * blended_avg
    existing_margin = position.open_quantity * position.entry_price / position.leverage
    blended_isolated_margin = existing_margin + resolved.initial_margin
    blended_stop_loss_cash = blended_quantity * abs(blended_avg - position.current_stop)
    stop_notional_ratio = position.current_stop / blended_avg
    blended_maintenance_margin = max(
        0.0,
        blended_notional * stop_notional_ratio * bracket.maintenance_margin_rate
        - bracket.maintenance_amount,
    )
    blended_required_buffer = blended_notional * limits.liquidation_buffer_fraction
    blended_equity_at_stop = blended_isolated_margin - blended_stop_loss_cash
    if (
        blended_equity_at_stop + 1e-12
        < blended_maintenance_margin + blended_required_buffer
    ):
        return RiskDecision(
            False, ("liquidation_buffer_unavailable",), geometry=geometry
        )

    # ---- position-bound approval + scenario-group reservation ----------------
    reservation_id = _identity(
        "reservation",
        attempt_identity or intent.manage_intent_id,
        intent.payload_digest,
        portfolio.version,
    )
    expiry = min(
        intent.expires_at,
        edge.expires_at,
        feasibility.expires_at,
        bracket.expires_at,
        now + timedelta(seconds=5),
    )
    reservation = RiskReservation(
        reservation_id=reservation_id,
        group_id=reservation_group_id,
        intent_id=intent.manage_intent_id,
        intent_payload_digest=intent.payload_digest,
        portfolio_version=portfolio.version,
        version=1,
        symbol=intent.symbol,
        side=intent.side,
        correlation_cluster=candidate_cluster,
        risk_cash=resolved.risk_cash,
        notional=resolved.notional,
        initial_margin=resolved.initial_margin,
        state=ReservationState.RESERVED,
        created_at=now,
        expires_at=expiry,
        allocation_frac=1.0,
        allocation_version="" if allocation_binding is None else allocation_binding.allocation_version,
        group_risk_cap_cash=resolved.group_risk_cap_cash,
        portfolio_risk_cap_cash=resolved.portfolio_risk_cap_cash,
        cluster_risk_cap_cash=resolved.cluster_risk_cap_cash,
        portfolio_margin_cap_cash=resolved.portfolio_margin_cap_cash,
    )
    # 수량까지 같은 계약에 결속한다 — ENTRY 레인과 **같은 시점**(사이징 후)의 digest 라야 한 필드가
    # 두 의미를 갖지 않는다(safety REFUTE S2: ADD 만 사이징 전 digest 였다). 여기까지 왔다는 것은
    # ``reasons`` 가 비었다는 뜻이고, 그러면 ``current_stop`` 이 있고 밴드도 스톱을 관통하지 않았다
    # = 위에서 기하가 반드시 풀렸다(``geometry is None`` 은 도달 불가).
    # 자원 좌표까지 같은 레코드에 싣는다(교정 2차 7) — 평가자산 W · 레버리지 · 증거금 · 청산가가
    # 있어야 census 가 명목/W · 위험/W · 청산 여유를 **이 행 하나로** 재현한다. 계좌 스냅샷을 시각
    # 으로 조인하면 승인 시점 W 가 아니라 "가장 가까운" W 를 쓰게 되어 분모가 흔들린다.
    # 청산가 두 좌표(교정 3차 E). ``liquidation_price`` 는 **이 ADD 레그 단독** 투영이고,
    # ADD 는 부모와 한 isolated 포지션이므로 실제로 터지는 것은 **합산** 좌표다: 블렌드 진입가·
    # 합산 수량·상속 레버리지 기준 증거금. 실측 차이(부모 2@100 + ADD 6@90 · stop 80 · L4)는
    # 단독 여유 12.228916 vs 합산 여유 10.346386 이다 — 이름 없이 하나만 실으면 원장이 레그 값을
    # 포지션 값으로 읽는다.
    blended_quantity = position.open_quantity + resolved.quantity
    blended_notional = (
        position.open_quantity * position.entry_price
        + resolved.quantity * risk_geo.entry_price
    )
    geometry = geometry.with_sizing(
        quantity=resolved.quantity,
        notional_quote=resolved.notional,
        risk_cash_quote=resolved.risk_cash,
        leverage=float(resolved.leverage),
        initial_margin_quote=resolved.initial_margin,
        liquidation_price=projected_liquidation_price(
            side=intent.side,
            entry_price=risk_geo.entry_price,
            quantity=resolved.quantity,
            margin=resolved.initial_margin,
            bracket_mmr=bracket.maintenance_margin_rate,
        ),
        blended_liquidation_price=projected_liquidation_price(
            side=intent.side,
            entry_price=blended_notional / blended_quantity,
            quantity=blended_quantity,
            margin=blended_notional / float(resolved.leverage),
            bracket_mmr=bracket.maintenance_margin_rate,
        ),
    )
    approval = RiskApproval(
        approval_id=_identity("approval", reservation_id, intent.payload_digest),
        intent_id=intent.manage_intent_id,
        intent_payload_digest=intent.payload_digest,
        portfolio_version=portfolio.version,
        kill_epoch=portfolio.kill_epoch,
        bracket_version=portfolio.bracket_version,
        health_version=portfolio.health_version,
        reservation_id=reservation_id,
        reservation_version=reservation.version,
        edge_digest=_source_digest(edge),
        feasibility_digest=_source_digest(feasibility),
        symbol=intent.symbol,
        side=intent.side,
        leg_id=intent.leg_id,
        approved_entry_price=risk_geo.entry_price,
        stop_price=risk_geo.stop_price,
        quantity=resolved.quantity,
        notional=resolved.notional,
        risk_cash=resolved.risk_cash,
        leverage=resolved.leverage,
        initial_margin=resolved.initial_margin,
        arming_state=resolved.arming_state,
        constraint_bindings=resolved.bindings,
        issued_at=now,
        expires_at=expiry,
        policy_version="management-add-blended-buffer-v4",
        geometry_digest=geometry.digest(),
        # S07 (R4 §2-c): the ADD lane binds to the joint allocation exactly as the entry lane does.
        # R4 item 4 puts an ADD in the SAME setup column as the position it grows ("동일 셋업·ADD·
        # 부분체결을 새로운 독립 표본으로 세지 않습니다"), so an ADD must not be able to claim
        # capacity the allocation never granted the setup. Binding it here is what makes that true
        # downstream: the reservation's cap re-application is scoped to this allocation, and a
        # partial ADD fill under a REPLACED allocation is re-checked rather than auto-approved.
        allocation_version="" if allocation_binding is None else allocation_binding.allocation_version,
        distribution_digest="" if allocation_binding is None else allocation_binding.distribution_digest,
    )
    return RiskDecision(True, (), approval, reservation, geometry=geometry)


def build_open_position_context(
    *,
    position_id: str,
    position_version: int,
    symbol: str,
    side: Side,
    open_quantity: float,
    entry_price: float,
    current_stop: Optional[float],
    leverage: float,
    consumed_leg_ids: Tuple[str, ...],
    unknown_order_count: int,
) -> OpenPositionContext:
    """Assemble the 06 ADD-evaluation input from a position's already-read durable scalars (42i-f).

    The producer for :class:`OpenPositionContext` (previously "생산자 0"): the app-layer manage tick
    reads the durable position (``OpenProtectedPosition`` — open quantity, average entry, entry
    leverage, the STOP-leg stop) and hands the scalars here, so :func:`evaluate_management_intent`
    (42i-g's ADD reapproval) receives a validated, blend-ready context. Kept pure (scalar inputs, no
    ``infra`` import) so risk never depends on the effect store.

    Consumed-leg SSOT correction (42i-f, verified against real code): ``consumed_leg_ids`` are the
    SCENARIO planned add-leg ids already FILLED, sourced from the scenario store's per-leg
    ``LegRuntime.state`` — NOT from ``execution_order_facts`` (which carries no ``action`` column and
    no planned-leg id; an ADD's physical fact records the PARENT leg, judgment 2, so it cannot
    distinguish which planned rung was consumed). ``unknown_order_count`` is the durable
    :meth:`SqliteEffectStore.count_unknown_orders_for_position` read (0 today — no reconcile producer
    yet — but a real durable read, never a literal). Both ``consumed_leg_ids`` and
    ``unknown_order_count`` are REQUIRED (no fail-open default, grok S2-3): the caller must supply the
    durable reads explicitly so the "리터럴 0 금지" contract can never be silently satisfied by an
    argument default. The frozen type validates the fields, so a degenerate position (a non-positive
    stop, a sub-1 leverage) raises here rather than deep in sizing. A profit-side (breakeven-or-better)
    stop is NOT degenerate — it is a valid winner whose downside risk nets to 0 (see
    ``evaluate_management_intent``'s ``max(loss_distance, 0)`` existing-leg-risk floor).
    """
    return OpenPositionContext(
        position_id=position_id,
        position_version=position_version,
        symbol=symbol,
        side=side,
        open_quantity=open_quantity,
        entry_price=entry_price,
        current_stop=current_stop,
        leverage=leverage,
        consumed_leg_ids=consumed_leg_ids,
        unknown_order_count=unknown_order_count,
    )


__all__ = [
    "build_open_position_context",
    "evaluate_management_intent",
    "expected_manage_intent_payload_digest",
]
