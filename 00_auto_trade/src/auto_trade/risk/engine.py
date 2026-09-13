"""Deterministic min-combine evaluation for risk-increasing entry intents."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Optional

from auto_trade.entry.execution_policy import (
    EntryExecutionPlan,
    EntryExecutionRoute,
    entry_region_verdict,
)
from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
from auto_trade.entry.models import EntryIntent, target_near_edge
from auto_trade.risk.economic_geometry import (
    DEFAULT_ENTRY_GEOMETRY_POLICY,
    BaselineInputs,
    BaselineLane,
    BaselinePolicy,
    EntryGeometryPolicy,
    GeometryVerdict,
    sizing_risk_per_unit,
    solve_economic_geometry,
)
from auto_trade.risk.edge_policy import edge_sizing
from auto_trade.risk.joint_allocation import AllocationBinding, campaign_unpaid_cost_per_unit
from auto_trade.risk.heat import project_heat
from auto_trade.risk.liquidation import projected_liquidation_price
from auto_trade.risk.models import (
    CampaignRiskCapacity,
    PortfolioRiskSnapshot,
    ReservationState,
    RiskApproval,
    RiskDecision,
    RiskLimits,
    RiskReservation,
    VenueBracket,
)
from auto_trade.risk.sizing import (
    ACTIVE_RESERVATION_STATES,
    SizingTrace,
    resolve_leg_sizing,
)
from auto_trade.risk.units import risk_geometry
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility
from auto_trade.scenario.models import LegRole


#: Passive reservation 의 deadline 뒤 여유(초) — maker deadline(=claim 시 accepted_at +
#: max_wait)이 승인 시계(now) 기준 max_wait 보다 근소하게 늦게 시작하고, 만료 후 fallback
#: 재검증·잔여 처리도 reservation 이 살아 있어야 하므로(§③ 부분체결과 reservation) entry
#: tick(5s)·collector poll(10s 기본) 수 회를 덮는 고정 여유를 더한다. 이 값은 cap 점유
#: 시간의 상한을 늘릴 뿐 판정 입력이 아니다 — 실제 종결은 deadline/terminal 처리가 앞선다.
_PASSIVE_RESERVATION_GRACE = timedelta(seconds=30)


def _deny(*reasons: str) -> RiskDecision:
    return RiskDecision(False, tuple(reasons))



def _identity(prefix: str, *parts: object) -> str:
    raw = "|".join(str(part) for part in parts)
    return f"{prefix}-{hashlib.sha256(raw.encode()).hexdigest()[:24]}"


def _source_digest(value: object) -> str:
    payload = json.dumps(
        asdict(value), sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(payload.encode()).hexdigest()


def evaluate_entry_intent(
    intent: EntryIntent,
    edge: EdgeEstimate,
    feasibility: ExecutionFeasibility,
    portfolio: PortfolioRiskSnapshot,
    bracket: VenueBracket,
    limits: RiskLimits,
    now: datetime,
    *,
    sizing_trace: Optional[SizingTrace] = None,
    execution_plan: Optional[EntryExecutionPlan] = None,
    sizing_reference: Optional[float] = None,
    geometry_policy: EntryGeometryPolicy = DEFAULT_ENTRY_GEOMETRY_POLICY,
    allocation_binding: Optional["AllocationBinding"] = None,
    campaign_capacity: Optional[CampaignRiskCapacity] = None,
) -> RiskDecision:
    """Approve or deny one 05 entry intent (deterministic min-combine).

    Explicit ``campaign_capacity`` must match intent.thesis_id and the portfolio
    version, with evidence visible by now. Existing geometry supplies the unpaid
    entry book move; the shared cash helper adds the future leg costs once.

    ``sizing_trace`` (P2-D0-b) is an optional write-only capture the caller hands in so the
    min-combine's candidate map / winner / outcome survive the return for the durable 06 verdict plane
    (``learn/risk_decisions.py``). It is never read here and never reaches a branch, so the judgment
    is byte-identical with or without it. Reasons themselves need no trace: they are already the
    returned :class:`RiskDecision`'s own content.

    ``execution_plan`` (maker E) — 05 resolver 의 resolved 집행 계획. ``None``/TAKER 는 기존
    거동과 byte-identical. PASSIVE_THEN_TAKER 만 reservation/approval TTL 을 resting 예산에
    묶는다(아래 expiry 주석) — 판정(min-combine·게이트)은 경로와 무관하게 동일하다.

    ``allocation_binding`` (S07, R4 §2-c) — 이 후보가 **어느 공동 배분에서 얼마의 R 을 받았는지**
    (allocation version + distribution digest + ``allocated_r``). 04 게이트가 후보를 입장시킬 때
    intent 에 durable 로 찍고(``infra/scenario_store``), 진입 tick 이 그 스탬프를 읽어 여기로
    넘긴다 — 프로세스 전역 "최신 배분"이 아니라 **이 후보를 입장시킨 그 배분**이다(S07 검수,
    Codex ②).

    ``allocated_r`` 은 사이징의 **상한**으로 들어간다(min-combine 후보 ``allocation_cap``,
    ``risk.sizing.resolve_leg_sizing``): 승인 수량 = min(기존 사이징, 배분이 준 R 환산 수량).
    상한이므로 수량을 **줄이기만** 한다 — 어떤 예산·하드캡·청산 검사도 이 값으로 완화되지 않는다.
    정체 두 문자열은 판정에 닿지 않고 승인에 찍히기만 하며, 읽는 곳은 체결 시 재검이다.
    ``None`` = 배분 맥락 밖 승인(관리 경로·단위 스코프)이며 그때 approval 의 두 필드는 ``""`` 로
    남아 "비교할 것이 없음"을 뜻한다(= "검증됨"이 아니다). 기록되지 않은 상한은 0 상한이 아니다.

    ``sizing_reference`` (E-4) — 승인 시점의 **adverse top-of-book**(LONG=best ask,
    SHORT=best bid). 호출자(entry tick)만이 그 book 을 손에 쥐고 있으므로 주입식이며,
    ``None`` 이면 E-1 밴드 far-edge 좌표로 폴백해 종전과 byte-identical 이다. 주어지면
    두 좌표 중 **손실측으로 더 먼 쪽**만 채택한다(아래 사이징 절) — 단조 fail-closed.

    ``geometry_policy`` (S03) — reclaim 진입 허용영역의 원단 스팬. 강등된
    ``max_fill_risk_drift`` 가 겸하던 그 기하 역할만 **별도 이름으로** 분리한 것이며(등록 다이얼
    ``entry.reclaim_region_span_mult``), 강등된 다이얼들(``max_entry_cost_r`` 포함)은
    ``risk.economic_geometry.BaselinePolicy`` 비교 계산으로만 남는다(DESIGN_V2_REBUILD §15.2).

    판정의 좌표·비용·사유는 전부 :func:`~auto_trade.risk.economic_geometry.
    solve_economic_geometry` 한 곳에서 나온다 — 04 계획·05 대기·06 승인·07 체결·ADD 레인이
    같은 계약을 읽게 만드는 지점이다.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    if sizing_reference is not None and (
        not math.isfinite(sizing_reference) or sizing_reference <= 0
    ):
        # 병든 호가로 사이징하느니 거부한다(조용한 폴백 = 거짓 정상 금지). 주의: 06 의 deny 는
        # entry 레인에서 RISK_DENIED 로 소비돼 레그가 은퇴한다(``app/entry_execution``) — 이 분기가
        # "재시도" 가 되는 것은 호출자가 그렇게 다룰 때만이다. 현 호출자(entry 레인)는 퇴화 호가를
        # 사전 검사해 None 을 넘기므로 여기는 도달 불가이며, 새 호출자가 raw 호가를 넘기려면 이
        # 사유를 BUDGET_HELD 류 비소비 보류로 매핑해야 한다(safety/quant REFUTE S3-1, nemotron S2).
        return _deny("sizing_reference_unusable")
    # ── 공통 경제기하 (S03) — 좌표·비용·사유의 단일 산출점 ─────────────────────────────
    # 옛 레인은 (1) 보상/리스크를 밴드 앵커로 판정하고 **그 뒤** 사이징 좌표를 호가로 옮겼고
    # (2) 집행 tail 을 생산 분모(논지 R)가 아니라 자기 R(무장 스톱)로 역정규화했다. 둘 다
    # "같은 거래를 두 자로 재는" 이원화라, 좌표·비용·판정을 한 계산이 산출하게 바꾼다.
    # ``baseline_inputs`` 는 **옛 정책 재현 전용** 입력이다(구 레인과 같은 tail·같은 스톱 역산으로
    # 옛 판정을 그대로 다시 계산) — 판정에는 어떤 경로로도 들어가지 않는다.
    baseline_risk_fraction = None
    if intent.style in limits.style_base_r:
        baseline_risk_fraction = edge_sizing(
            edge, limits, execution_cost_tail_r=feasibility.conservative_cost_tail_r
        ).risk_fraction
    passive_limit_price = (
        execution_plan.limit_price
        if execution_plan is not None
        and execution_plan.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
        else None
    )
    campaign_sizing_reference = sizing_reference
    if campaign_capacity is not None and passive_limit_price is not None:
        # A confirmed reclaim can rest outside the original band. The declared
        # executable limit must be covered by the same approval geometry/cash
        # bound as the taker fallback; do not size first and repair qty later.
        reference = intent.entry_band.reference if sizing_reference is None else sizing_reference
        campaign_sizing_reference = (max(reference, passive_limit_price)
            if intent.side.value == "long" else min(reference, passive_limit_price))
    geometry = solve_economic_geometry(
        side=intent.side,
        entry_reference=intent.entry_band.reference,
        band_low=intent.entry_band.low,
        band_high=intent.entry_band.high,
        invalidation_price=intent.invalidation.boundary,
        target_near_edge=target_near_edge(intent),
        execution_cost_tail_r=feasibility.conservative_cost_tail_r,
        # 사이징 좌표가 승인 시점 adverse 터치일 때 그 위에 더 낼 비용(스프레드 제외 — 이미
        # 그 좌표에 들어 있다). 시장 이동분은 ``reference ± 전체 tail`` 항이 따로 잰다.
        touch_to_fill_cost_tail_r=feasibility.touch_to_fill_cost_r,
        cost_r_denominator_quote=feasibility.r_denominator_quote,
        # 손익분기는 수수료가 아니라 **왕복 집행 비용**(다리별 수수료 x 지연)으로 잰다 —
        # 04 목표 하한이 부르는 것과 같은 값 계약(``auto_trade.execution_costs``).
        cost_rates=limits.cost_rates,
        sizing_reference=campaign_sizing_reference,
        baseline=BaselinePolicy(
            min_reward_to_risk=limits.min_reward_to_risk,
            max_entry_cost_r=limits.max_entry_cost_r,
            max_fill_risk_drift=limits.max_fill_risk_drift,
            target_notional_fraction=limits.target_notional_fraction,
            round_trip_fee_fraction=limits.round_trip_fee_fraction,
        ),
        baseline_inputs=BaselineInputs(
            lane=BaselineLane.ENTRY,
            risk_fraction=baseline_risk_fraction,
            passive_limit_price=passive_limit_price,
            # 옛 레인의 사이징 좌표는 이 호가를 반영했고 passive drift 예산이 그 좌표에서
            # 나왔다 — 재현에서 빼면 옛 구현이 통과시킨 drift 가 거부로 기록된다(교정 2차 6).
            approval_quote=sizing_reference,
            planned_add_reference=(None if intent.planned_add is None
                                   else intent.planned_add.band.reference),
            # Normalize the two declared allocations, excluding uncommitted cash reserve.
            planned_add_frac=(None if intent.planned_add is None else
                              intent.planned_add.allocation_frac /
                              (intent.allocation_frac + intent.planned_add.allocation_frac)),
        ),
    )
    # 평가자산 W 는 사이징 결과가 아니라 **판정 입력**이다 — 여기서 결속해야 아래 사전 거부
    # (``kill_entries`` 등)로 나가는 행도 명목/W · 위험/W 의 분모를 갖는다(교정 3차 D).
    geometry = geometry.with_equity(portfolio.equity)
    # 엣지 LCB 는 **R 단위**를 먹으므로 생산 분모에서 **이 거래의 단일 R**(= 수량이 나누는 거리)로
    # 환산해 넘긴다((b) + Codex S1). 판정 앵커 기준 R(더 큰 쪽)로 환산하면 같은 비용이 더 작은
    # R 배수로 보여, 수량이 실제로 감수하는 위험 대비 비용을 과소평가한다.
    execution_cost_tail_r = (
        feasibility.cost_tail_r_for(geometry.risk_per_unit_quote)
        if geometry.risk_per_unit_quote > 0
        else feasibility.conservative_cost_tail_r
    )
    reasons = []
    if geometry.verdict is GeometryVerdict.INVALID:
        reasons.extend(geometry.reasons)
    if intent.payload_digest != expected_entry_intent_payload_digest(intent):
        reasons.append("intent_payload_digest_mismatch")
    active_reservation_states = ACTIVE_RESERVATION_STATES
    if now < intent.created_at or now > intent.expires_at:
        reasons.append("intent_stale")
    if (
        edge.scenario_id != intent.scenario_id
        or edge.strategy_id != intent.strategy_id
        or edge.side is not intent.side
    ):
        reasons.append("edge_not_selectable")
    if edge.style != intent.style:
        reasons.append("edge_style_mismatch")
    if edge.cell_key != intent.cell_key:
        reasons.append("edge_cell_key_mismatch")
    if not edge.fresh_and_matched(
        now,
        strategy_id=intent.strategy_id,
        scenario_id=intent.scenario_id,
        side=intent.side,
        style=intent.style,
    ):
        reasons.append("edge_not_selectable")
    if intent.style not in limits.style_base_r:
        reasons.append("risk_style_unconfigured")
    if feasibility.scenario_id != intent.scenario_id or not feasibility.usable(now):
        reasons.append("execution_not_feasible")
    current_net_r_lcb = edge.net_lcb_after_execution_cost(execution_cost_tail_r)
    if edge.graduated:
        if current_net_r_lcb <= 0:
            reasons.append("edge_not_selectable_after_current_cost")
        if edge.capacity_notional <= 0:
            reasons.append("edge_capacity_unavailable")
    if portfolio.as_of > now:
        reasons.append("portfolio_snapshot_from_future")
    elif (now - portfolio.as_of).total_seconds() > limits.max_portfolio_age_seconds:
        reasons.append("portfolio_snapshot_stale")
    if portfolio.protection_debt_quantity > 0:
        reasons.append("protection_debt")
    if any(
        reservation.intent_id == intent.intent_id
        and reservation.intent_payload_digest == intent.payload_digest
        and reservation.state in active_reservation_states
        for reservation in portfolio.reservations
    ):
        reasons.append("intent_already_reserved")
    # Setup dedup — port of V2 duplicate_position_guard
    # (trade/risk/duplicate_position_guard.py:84-109 side-agnostic same-symbol blocker +
    # :158-199 scale-in carve-out, which only exempts a *same-side parent*). A LEG1 is the
    # primary, independent entry of a setup: if the symbol already carries an open position
    # (any side) or a foreign-scenario active reservation, this is a second *independent*
    # setup stacking on one symbol (portfolio heat alone would otherwise permit ~6 stacks)
    # — deny. A same-group reservation is this setup's own other leg, so it is exempt (the
    # group carve-out). LEG2/ADD are planned follow-on legs, but the follow-on role alone
    # is not a licence to stack: they are exempt only with own-setup attribution — a
    # same-group active reservation, or a *same-direction* open position (V2 :187-198
    # same-side parent). A LEG2/ADD with no parent, or one facing an opposite-direction
    # position, is an independent stack wearing a follow-on role, so it is denied exactly
    # like a LEG1 (V2 no_parent_position / opposite_side_open). The deny reason is
    # auto-recorded as BindingTelemetry by the entry service (app/entry_service.py:143-150).
    same_symbol_position = any(
        position.symbol == intent.symbol for position in portfolio.positions
    )
    foreign_group_reservation = any(
        reservation.symbol == intent.symbol
        and reservation.group_id != intent.reservation_group_id
        and reservation.state in active_reservation_states
        for reservation in portfolio.reservations
    )
    if intent.leg_role is LegRole.LEG1:
        if same_symbol_position or foreign_group_reservation:
            reasons.append("symbol_position_exists")
    else:
        own_group_reservation = any(
            reservation.symbol == intent.symbol
            and reservation.group_id == intent.reservation_group_id
            and reservation.state in active_reservation_states
            for reservation in portfolio.reservations
        )
        same_side_parent_position = any(
            position.symbol == intent.symbol and position.side is intent.side
            for position in portfolio.positions
        )
        if not (own_group_reservation or same_side_parent_position):
            reasons.append("symbol_position_exists")
    if portfolio.kill_entries:
        reasons.append("kill_entries")
    if intent.symbol not in portfolio.allowed_symbols:
        reasons.append("symbol_not_allowed")
    candidate_cluster = portfolio.correlation_clusters.get(intent.symbol)
    if candidate_cluster is None:
        reasons.append("correlation_cluster_unknown")
    if portfolio.daily_pnl <= -(portfolio.equity * limits.max_daily_loss_fraction):
        reasons.append("daily_loss_limit")
    if not bracket.usable(
        now, version=portfolio.bracket_version, symbol=intent.symbol
    ):
        reasons.append("venue_bracket_unusable")
    heat = project_heat(portfolio, limits)
    if heat.unknown_reason:
        reasons.append(heat.unknown_reason.split(":", 1)[0])
    if reasons:
        # 거부에도 기하를 싣는다 — "왜 거부됐나"를 좌표로 설명할 수 있어야 09 원장·데스크가
        # ``geometry.baseline`` 으로 "옛 정책 대비" 비교를 셀 수 있다.
        return RiskDecision(False, tuple(reasons), geometry=geometry)

    # ── 스톱 후보 -> 사이징 좌표 (S03) ────────────────────────────────────────────────
    # 위 ``solve_economic_geometry`` 가 이미 다음을 확정했다:
    #   * ``armed_stop``  = 도면의 구조 무효화(∧ 노이즈 완충) 경계 **그 자체**
    #   * ``sizing_entry``= 밴드 손실측 끝 ∨ 승인 시점 adverse 호가 (단조 fail-closed)
    #   * ``adverse_entry``= 보상 판정 앵커 — 정의상 ``sizing_entry`` 보다 관대할 수 없다
    # 위험 비율은 더 이상 스톱을 정하지 않는다(§15.4 R4). **비용도 스톱을 넓히지 않는다** —
    # 스톱은 논지 기하 소유이고, 감당 못 할 비용은 더 먼 스톱이 아니라 하지 말아야 할 거래다.
    # 스톱이 먼저 서고 그 위에서 수량·명목·레버리지·증거금·heat 를 min-combine 이 **동시에**
    # 푼다 — 캡이 물리면 그것이 곧 공동 해다. 얇은 무효화는 스톱이 그대로인 채 명목가만 커지고,
    # 그것을 잡는 것은 min-combine 의 캡들과 먼지 바닥(``size_below_economic_floor``)이다.
    risk_geo = risk_geometry(
        entry_price=geometry.sizing_entry,
        stop_price=geometry.armed_stop,
        side=intent.side,
    )
    # maker 대기도 같은 계약을 읽는다 (S03 항목 5). resting 지정가는 06 이 수량을 승인하기 전에
    # 이미 알려진 가격이므로, 그 가격이 05 의 **유효 가격 영역** 밖이면 지금 거부한다 — 옛
    # ``passive_limit_risk_drift_exceeded`` 는 강등된 drift 다이얼을 읽었고, E-4 사이징 좌표
    # 도입 뒤에는 join 가격이 항상 밴드 안쪽이라 구조적으로 도달 불가능한 게이트였다.
    if (
        execution_plan is not None
        and execution_plan.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
        and execution_plan.limit_price is not None
    ):
        resting_region = entry_region_verdict(
            side=intent.side,
            entry_band=intent.entry_band,
            stop_price=geometry.armed_stop,
            # 진입 tick 의 pre-claim 게이트·체결 fence 와 **같은 자**: 선언 기하만으로 정해지는
            # |밴드 손실측 끝 − 무장 스톱| (S03, quant REFUTE S3-3). 승인 시점 호가를 넣으면
            # 쫓아간 만큼 영역이 넓어지는 자기참조가 된다.
            risk_per_unit=sizing_risk_per_unit(
                side=intent.side,
                entry_reference=intent.entry_band.reference,
                band_low=intent.entry_band.low,
                band_high=intent.entry_band.high,
                armed_stop=geometry.armed_stop,
            ),
            region_span_mult=geometry_policy.reclaim_region_span_mult,
            confirmed_beyond_band=intent.trigger_evidence.confirmed_beyond_band,
            mid_price=execution_plan.limit_price,
            crossing_price=execution_plan.limit_price,
        )
        if not resting_region.acceptable:
            return RiskDecision(
                False, ("passive_limit_outside_entry_region",), geometry=geometry
            )

    campaign_root = intent.thesis_id
    if campaign_capacity is not None and campaign_capacity.source_scenario_id is not None:
        if (campaign_capacity.source_scenario_id, campaign_capacity.source_thesis_id) != (
                intent.scenario_id, intent.thesis_id):
            return _deny("campaign_declaration_mismatch")
        campaign_root = campaign_capacity.thesis_root_id
    resolved = resolve_leg_sizing(
        geometry=risk_geo,
        campaign_capacity=campaign_capacity,
        campaign_thesis_root_id=campaign_root,
        decision_at=now,
        increment_unpaid_cost_quote=(None if campaign_capacity is None else campaign_unpaid_cost_per_unit(
            side=intent.side, rates=limits.cost_rates, stop_price=risk_geo.stop_price,
            entry_price=risk_geo.entry_price,
            unpaid_entry_book_quote=max(0.0, (geometry.adverse_entry - risk_geo.entry_price)
                if intent.side.value == "long" else (risk_geo.entry_price - geometry.adverse_entry)),
        )),
        execution_cost_tail_r=execution_cost_tail_r,
        symbol=intent.symbol,
        allocation_frac=intent.allocation_frac,
        reservation_group_id=intent.reservation_group_id,
        candidate_cluster=candidate_cluster,
        edge=edge,
        feasibility=feasibility,
        portfolio=portfolio,
        bracket=bracket,
        limits=limits,
        heat=heat,
        capacity_exhausted_reason="risk_capacity_exhausted",
        # S07 (R4 §2-c): 이 후보가 공동 배분에서 받은 R 을 현금으로 환산한 상한. 단위는 게이트가
        # 배분을 푼 것과 **같은 자** — R = 위험현금 / (자본 x max(style_base_r)) — 이므로
        # 되돌리는 곱셈도 같은 자를 쓴다(``app/opportunity_gate`` exposure_unit_r_fraction).
        max_risk_cash=(
            None
            if allocation_binding is None
            else allocation_binding.allocated_r
            * portfolio.equity
            * max(limits.style_base_r.values())
        ),
        trace=sizing_trace,
    )
    if isinstance(resolved, str):
        return RiskDecision(False, (resolved,), geometry=geometry)
    # 수량까지 같은 계약에 결속한다 — 가격·수량·비용이 한 레코드에서 나온다.
    # 자원 좌표까지 같은 레코드에 싣는다(교정 2차 7) — 레버리지 · 증거금 · 청산가가 있어야
    # census 가 명목/W · 위험/W · 청산 여유를 **이 행 하나로** 재현한다(W 는 위에서 이미 결속).
    # ENTRY 는 자기 정체의 포지션 위에 얹지 않으므로 합산 청산가는 없다 — 레그 단독이 곧 포지션.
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
    )

    reservation_id = _identity(
        "reservation", intent.intent_id, intent.payload_digest, portfolio.version
    )
    if (
        execution_plan is not None
        and execution_plan.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
    ):
        # PASSIVE reservation TTL (maker E — 설계 §③ "승인된 passive max-wait 까지 reservation
        # expiry 를 묶는다"). taker 의 5초 캡은 "승인 입력(edge/feasibility)의 신선도 안에서
        # 즉시 체결"을 강제하는 시계인데, resting maker 는 **설계상** 그 신선도 창 밖까지
        # 기다리는 주문이다 — edge/feasibility/bracket 만료를 min 에 남기면 예산이 항상 그
        # 창(기본 30s)으로 잘려 다이얼이 무의미해진다. 신선도는 승인 시점에 이미 소비된
        # 결정 입력이고, resting 기간의 안전은 fill-time 재검증(밴드·drift·kill·invalidation)
        # 과 deadline terminal 처리가 소유한다. intent TTL 은 상위 시계라 남긴다(resolver 가
        # 잔여 TTL > 예산을 보장하므로 통상 비구속).
        expiry = min(
            intent.expires_at,
            now
            + timedelta(seconds=execution_plan.max_wait_seconds)
            + _PASSIVE_RESERVATION_GRACE,
        )
    else:
        expiry = min(
            intent.expires_at,
            edge.expires_at,
            feasibility.expires_at,
            bracket.expires_at,
            now + timedelta(seconds=5),
        )
    reservation = RiskReservation(
        reservation_id=reservation_id,
        group_id=intent.reservation_group_id,
        intent_id=intent.intent_id,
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
        allocation_frac=intent.allocation_frac,
        allocation_version="" if allocation_binding is None else allocation_binding.allocation_version,
        group_risk_cap_cash=resolved.group_risk_cap_cash,
        portfolio_risk_cap_cash=resolved.portfolio_risk_cap_cash,
        cluster_risk_cap_cash=resolved.cluster_risk_cap_cash,
        portfolio_margin_cap_cash=resolved.portfolio_margin_cap_cash,
    )
    approval = RiskApproval(
        approval_id=_identity("approval", reservation_id, intent.payload_digest),
        intent_id=intent.intent_id,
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
        policy_version="economic-geometry-min-combine-v5",
        geometry_digest=geometry.digest(),
        # S07 (R4 §2-c): the joint allocation this approval was granted under. Stamped, never read
        # here — this function's judgment is byte-identical with or without it. Its consumer is the
        # FILL-time re-check, which compares it against the allocation current at that moment.
        allocation_version="" if allocation_binding is None else allocation_binding.allocation_version,
        distribution_digest="" if allocation_binding is None else allocation_binding.distribution_digest,
    )
    return RiskDecision(True, (), approval, reservation, geometry=geometry)


__all__ = ["evaluate_entry_intent"]
