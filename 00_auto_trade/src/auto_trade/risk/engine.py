"""Deterministic min-combine evaluation for risk-increasing entry intents."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict
from datetime import datetime, timedelta
from typing import Optional

from auto_trade.entry.execution_policy import EntryExecutionPlan, EntryExecutionRoute
from auto_trade.entry.idempotency import expected_entry_intent_payload_digest
from auto_trade.entry.models import EntryIntent
from auto_trade.risk.edge_policy import edge_sizing
from auto_trade.risk.heat import project_heat
from auto_trade.risk.models import (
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
from auto_trade.risk.units import fill_risk_drift, risk_geometry
from auto_trade.scenario.edge import EdgeEstimate
from auto_trade.scenario.feasibility import ExecutionFeasibility
from auto_trade.scenario.geometry_primitives.structural_target import (
    StructuralTargetPolicy,
    target_reward_fraction,
)
from auto_trade.scenario.models import LegRole
from auto_trade.strategy.models import Side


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
) -> RiskDecision:
    """Approve or deny one 05 entry intent (deterministic min-combine).

    ``sizing_trace`` (P2-D0-b) is an optional write-only capture the caller hands in so the
    min-combine's candidate map / winner / outcome survive the return for the durable 06 verdict plane
    (``learn/risk_decisions.py``). It is never read here and never reaches a branch, so the judgment
    is byte-identical with or without it. Reasons themselves need no trace: they are already the
    returned :class:`RiskDecision`'s own content.

    ``execution_plan`` (maker E) — 05 resolver 의 resolved 집행 계획. ``None``/TAKER 는 기존
    거동과 byte-identical. PASSIVE_THEN_TAKER 만 reservation/approval TTL 을 resting 예산에
    묶는다(아래 expiry 주석) — 판정(min-combine·게이트)은 경로와 무관하게 동일하다.

    ``sizing_reference`` (E-4) — 승인 시점의 **adverse top-of-book**(LONG=best ask,
    SHORT=best bid). 호출자(entry tick)만이 그 book 을 손에 쥐고 있으므로 주입식이며,
    ``None`` 이면 E-1 밴드 far-edge 좌표로 폴백해 종전과 byte-identical 이다. 주어지면
    두 좌표 중 **손실측으로 더 먼 쪽**만 채택한다(아래 사이징 절) — 단조 fail-closed.
    """
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError("now must be timezone-aware")
    reasons = []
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
    current_net_r_lcb = edge.net_lcb_after_execution_cost(
        feasibility.conservative_cost_tail_r
    )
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
        return _deny(*reasons)

    # PROTECTIVE STOP FROM THE SIZE POLICY (대표님 2026-07-21 — sizing direction inverted).
    # The thesis invalidation stays on the intent (it governs THESIS death in 08 manage) but it is no
    # longer the mechanical stop: driving the stop from it let a tight invalidation buy an enormous
    # notional and then die to ordinary noise. Position size is now the policy variable and the stop
    # width follows: ``stop_fraction = risk_fraction / target_notional_fraction``. Feeding THAT into
    # the unchanged ``quantity = risk_cash / stop_distance`` reproduces the target notional exactly,
    # so every cap below still applies on top (as a safety net, not the binding constraint).
    # ``edge_sizing`` is pure, so calling it here and again inside ``resolve_leg_sizing`` is
    # consistent by construction (one formula, no forked risk fraction).
    policy_risk_fraction = edge_sizing(
        edge, limits, execution_cost_tail_r=feasibility.conservative_cost_tail_r
    ).risk_fraction
    if policy_risk_fraction <= 0:
        return _deny("edge_not_selectable")
    if limits.target_notional_fraction <= 0:
        return _deny("notional_policy_unusable")
    policy_stop_fraction = policy_risk_fraction / limits.target_notional_fraction
    if not math.isfinite(policy_stop_fraction) or not 0 < policy_stop_fraction < 1:
        return _deny("notional_policy_unusable")
    entry_reference = intent.entry_band.reference
    # WIDER OF THE TWO. The policy stop is a FLOOR, not a replacement: a razor-thin thesis
    # invalidation must not buy a huge position (the 2026-07-21 disaster), but a thesis whose
    # invalidation sits FARTHER away must not be stopped out while it is still valid either — that
    # is the very "좋은 자리인데 스탑이 가까워 바로 털린다" failure, just from the other side. Taking
    # the max honours both: the floor caps the position (notional = risk/stop <= the policy target,
    # so the policy notional becomes a CEILING), and a wide invalidation simply sizes smaller.
    invalidation_fraction = (
        abs(entry_reference - intent.invalidation.boundary) / entry_reference
    )
    stop_fraction = max(policy_stop_fraction, invalidation_fraction)
    if not math.isfinite(stop_fraction) or not 0 < stop_fraction < 1:
        return _deny("notional_policy_unusable")
    protective_stop = (
        entry_reference * (1.0 - stop_fraction)
        if intent.side is Side.LONG
        else entry_reference * (1.0 + stop_fraction)
    )

    # FINAL TARGET FEE FLOOR (defence in depth). Materialization protects newly-created
    # candidates, but durable scenarios/intents may predate that policy and are intentionally
    # deserialized without rewriting their evidence. 06 is the last universal risk-increase gate,
    # and already owns the resolved runtime fee through ``limits``. Re-check here so a restart can
    # never revive an old sub-fee target.
    #
    # The entry estimate is adverse in two independent ways: the worst edge of the declared band,
    # and the current feasibility tail converted back from R into quote-price distance. Taking the
    # worse of those two covers a fresh book that has moved past the birth-frame band without
    # pretending the eventual fill is known. Targetless signal-exit policies have no price target
    # to test and continue through the existing hard-stop/edge gates.
    #
    # ONE R FOR THE WHOLE GATE (2026-09-05 quant REFUTE S1-2). The tail's R->price conversion uses
    # the stop this engine ARMS (``|reference - protective_stop|`` = ``stop_fraction x reference``),
    # not the blueprint's thesis invalidation. Whenever the policy floor is the binding stop (the
    # common thin-invalidation case) the invalidation distance UNDERSTATES R, which shrank the
    # tail in price and let a too-close target look far enough. The ADD lane
    # (``risk/management.py``) already converts against the armed ``position.current_stop``; the
    # two 06 lanes now measure R the same way. Because ``stop_fraction >= invalidation_fraction``
    # this only ever moves ``adverse_entry`` further from the target — the gates below tighten or
    # stay, never loosen.
    if intent.payoff.targets:
        risk_per_unit = abs(entry_reference - protective_stop)
        execution_tail_price = feasibility.conservative_cost_tail_r * risk_per_unit
        if intent.side is Side.LONG:
            adverse_entry = max(
                intent.entry_band.high,
                entry_reference + execution_tail_price,
            )
            target_near_edge = intent.payoff.targets[0].band.low
        else:
            adverse_entry = min(
                intent.entry_band.low,
                entry_reference - execution_tail_price,
            )
            target_near_edge = intent.payoff.targets[0].band.high
        target_policy = StructuralTargetPolicy(
            round_trip_fee_fraction=limits.round_trip_fee_fraction,
            max_cost_to_reward=limits.max_entry_cost_r,
        )
        target_reward = target_reward_fraction(
            entry_price=adverse_entry,
            target_near_edge=target_near_edge,
            side=intent.side,
        )
        if target_reward < target_policy.min_target_reward_fraction:
            return _deny("target_reward_under_fee_floor")
        # REWARD-TO-RISK FLOOR (2026-09-05, 2 렌즈 독립 감사 동일 지목 S1). Both fee floors in this
        # engine are ONE-SIDED — each prices the fee against a single leg of the geometry — so until
        # now nothing compared the two legs to EACH OTHER. A target worth the bare 0.303% cost floor
        # against the 1.00% stop this engine arms cleared both and was still a structural loser
        # (RR 0.30), and the calibration gate that would normally price it
        # (``economically_selectable``) is skipped for ungraduated cells, i.e. for the whole
        # bootstrap phase. See ``RiskLimits.min_reward_to_risk`` for the prior's derivation.
        #
        # BOTH LEGS ON THE SAME ANCHOR (quant REFUTE S1-1, same day). The first cut divided a reward
        # measured from the ADVERSE entry by a stop measured from the REFERENCE; with
        # ``d = (adverse - reference) / adverse`` that ratio overstates the true RR by
        # ``d / stop_fraction - d`` — ~30% at a 30 bps execution tail against a 1% stop, so the
        # declared 1.2 floor was really ~0.93. Reward and risk are now both distances from the
        # adverse entry: ``(target - adverse) / (adverse - protective_stop)``. An adverse entry that
        # has already reached (or crossed) the stop has no risk leg to divide by and is denied under
        # the same reason — a trade whose expected worst fill is at its own stop is not a trade.
        # Mirrored for SHORT via the signed distances below.
        # A targetless signal-exit intent has no reward to divide and passes untouched, exactly as it
        # does at the target fee floor.
        if intent.side is Side.LONG:
            reward_distance = target_near_edge - adverse_entry
            risk_distance = adverse_entry - protective_stop
        else:
            reward_distance = adverse_entry - target_near_edge
            risk_distance = protective_stop - adverse_entry
        if (
            not math.isfinite(risk_distance)
            or risk_distance <= 0.0
            or reward_distance / risk_distance < limits.min_reward_to_risk
        ):
            return _deny("reward_to_risk_below_floor")
    # WORST-FILL SIZING COORDINATE (E-1, 2026-09-03 라이브 부검). 06 은 승인 뒤 수량을 다시
    # 계산하지 않고, 보호주문은 위에서 정한 ``protective_stop`` 그 가격에 무장된다 — 그러니
    # 밴드 한가운데(reference)로 사이징하면 "가장 운 좋은 체결"의 리스크를 예산으로 삼는 셈이다.
    # 실측(2026-09-03 ETH 숏): reference 2383.295 로 승인돼 2374.4325 에 체결됐고 stop 2407.128
    # 이 고정이라 계획 100.24 USDT 예산에 실제 137.52 USDT 를 실었다(``fill_risk_drift`` 1.372).
    # ADD 레인은 처음부터 손실측 밴드 극단으로 사이징해 왔다(``risk/management._worst_fill_price``
    # F2) — 진입 레인에만 없던 반쪽을 여기서 맞춘다. 스톱에서 **가장 먼** 밴드 가장자리
    # (LONG=상단·SHORT=하단; ``PriceBand`` 가 ``low <= reference <= high`` 를 보장하므로
    # max/min 은 방어적 표현이다)로 사이징하면 "밴드 안 어디서 체결돼도 리스크 <= 예산"이
    # 불변식이 되고, ``max_fill_risk_drift`` 는 사후 청소부가 아니라 밴드 **밖** 체결만 잡는
    # 상한으로 돌아간다.
    #
    # 이것이 드리프트의 **전부는 아니다**(범위 정직화 — 위 ETH 건의 시나리오 행은 이미 reap 되어
    # 그 체결이 자기 밴드 안이었는지는 미확인이다). 시나리오가 남아 있던 3건(2026-09-03
    # 08:46~09:00 BTC/ETH 숏 · BNB 롱)은 셋 다 자기 밴드 **밖**에서 체결됐고, 밴드 폭 자체가
    # 6.8~13.2 bps 로 관측 드리프트(5~37 bps)보다 작다. 게다가 그 숏 2건은 ``reference ==
    # band.low`` (이미 손실측 끝)라 이 좌표가 아무것도 바꾸지 않는다 — 레벨 모양이 정하는
    # 것이지 규칙이 아니다. 밴드 밖 체결을 허용하는 쪽은 closed-reclaim 트리거의 확장 영역
    # (``stop -/+ max_fill_risk_drift x 예산``)이고, 그 성분은 이 좌표가 아니라 그 영역 정의가
    # 소유한다(후속 판정 대상).
    # 이 좌표는 사이징 전용이다 — ``protective_stop`` 은 논지/정책 기하가 소유하므로 움직이지
    # 않고, 따라서 이 변경은 수량을 **줄이는** 방향으로만 작동한다. 퇴화 밴드
    # (low == high == reference)에서는 좌표가 reference 와 같아 종전과 byte-identical 이다.
    band_sizing_edge = (
        max(entry_reference, intent.entry_band.high)
        if intent.side is Side.LONG
        else min(entry_reference, intent.entry_band.low)
    )
    # E-4 — 승인 시점 ADVERSE TOP-OF-BOOK 을 사이징 좌표로 (2026-09-03 실측 후속 판정).
    # E-1 이 남긴 결론: 드리프트의 지배 성분은 "밴드 안 어디서 체결됐나"가 아니라 **승인->체결
    # 사이의 시장 변위**였다(시나리오가 보존돼 있던 진입 3건은 셋 다 자기 밴드 밖에서 체결).
    # 밴드는 "가격이 여기로 와야 유효하다"는 04 의 논지 좌표이지 체결가의 추정치가 아니다 —
    # 시장가 테이커의 기대 체결가는 **지금 이 순간 우리가 지불할 호가**(LONG=best ask,
    # SHORT=best bid)다. 그것으로 예산을 잡으면 남는 drift 는 호가 walk + 지연(수 bps)뿐이라
    # 체계 성분이 사라지고, ``max_fill_risk_drift`` 는 그 잔차만 재는 상한으로 돌아간다.
    #
    # 대안이었던 "허용 영역 far edge(``stop -/+ cap x 예산``)로 사이징"은 기각했다 —
    # 그 좌표는 실제로 체결될 자리가 아니라 **거부선**이라, 채택하면 전 reclaim 로스터가
    # 최대 1.8배 과소 사이징된다(리스크를 줄이는 게 아니라 알파를 버리는 것).
    #
    # 단조 fail-closed: 두 좌표 중 손실측으로 **더 먼 쪽**만 쓴다. top-of-book 이 밴드 안쪽에
    # 있어도 E-1 좌표보다 완화되지 않는다 — 호가는 승인 다음 순간 밴드 끝까지 되돌아갈 수
    # 있고 그 체결도 여전히 허용 영역 안이기 때문이다.
    # 지연 보정(``latency_adverse_move_bps``)은 **일부러 빼둔다**: 그 몫까지 예산에 미리 넣으면
    # ``fill_risk_drift`` 가 구조적으로 1.0 에 붙어 잔차 관측력이 죽는다.
    sizing_entry = band_sizing_edge
    if sizing_reference is not None:
        if not math.isfinite(sizing_reference) or sizing_reference <= 0:
            # 병든 호가로 사이징하느니 거부한다(조용한 폴백 = 거짓 정상 금지). 주의: 06 의 deny 는
            # entry 레인에서 RISK_DENIED 로 소비돼 레그가 은퇴한다(``app/entry_execution``) — 이 분기가
            # "재시도" 가 되는 것은 호출자가 그렇게 다룰 때만이다. 현 호출자(entry 레인)는 퇴화 호가를
            # 사전 검사해 None 을 넘기므로 여기는 도달 불가이며, 새 호출자가 raw 호가를 넘기려면 이
            # 사유를 BUDGET_HELD 류 비소비 보류로 매핑해야 한다(safety/quant REFUTE S3-1, nemotron S2).
            return _deny("sizing_reference_unusable")
        sizing_entry = (
            max(band_sizing_edge, sizing_reference)
            if intent.side is Side.LONG
            else min(band_sizing_edge, sizing_reference)
        )
    geometry = risk_geometry(
        entry_price=sizing_entry,
        stop_price=protective_stop,
        side=intent.side,
    )
    # A passive limit is known before 06 approves quantity, unlike a later taker fill.
    # Apply the same unit-risk multiple used by the fill-time gate now: accepting a
    # resting price that already exceeds the cap would knowingly reserve too much risk,
    # and the tape consumer cannot reject that fill after it becomes durable fact.
    if (
        execution_plan is not None
        and execution_plan.route is EntryExecutionRoute.PASSIVE_THEN_TAKER
        and execution_plan.limit_price is not None
        and fill_risk_drift(
            fill_price=execution_plan.limit_price,
            stop_price=protective_stop,
            budgeted_risk_per_unit=geometry.stop_distance_quote,
        )
        > limits.max_fill_risk_drift
    ):
        return _deny("passive_limit_risk_drift_exceeded")
    # STRUCTURAL FEE FLOOR — deny a trade whose round trip costs more than
    # ``limits.max_entry_cost_r`` of the risk it takes. Sizing is risk_cash / stop_distance, so the
    # cost in R is fee_fraction / stop_fraction and is independent of risk_cash: a stop tighter than
    # ``round_trip_fee_fraction / max_entry_cost_r`` cannot pay for its own execution no matter how
    # the position is sized. This is pure geometry, so unlike ``economically_selectable`` (skipped for
    # ungraduated cells) it protects the BOOTSTRAP phase — the window where the account is funding the
    # very data the calibration needs. See RiskLimits.max_entry_cost_r for the live post-mortem.
    #
    # E-1 NOTE: this gate keeps the REFERENCE-anchored ``stop_fraction`` (not ``geometry``'s
    # adverse-anchored one) — byte-identical to the pre-E-1 lane. The two are not
    # interchangeable: the realized cost multiple is ``fee / (|fill - stop| / fill)``, which is
    # LARGEST at the band edge NEAREST the stop, so the adverse coordinate is the optimistic end
    # of that range. Reading the gate off ``geometry`` would silently LOOSEN a fee floor that
    # exists to keep the bootstrap phase solvent, so the sizing coordinate deliberately does not
    # propagate here.
    if limits.round_trip_fee_fraction > 0 and limits.max_entry_cost_r > 0:
        entry_cost_r = limits.round_trip_fee_fraction / stop_fraction
        if entry_cost_r > limits.max_entry_cost_r:
            return _deny("entry_cost_over_fee_floor")
    resolved = resolve_leg_sizing(
        geometry=geometry,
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
        trace=sizing_trace,
    )
    if isinstance(resolved, str):
        return _deny(resolved)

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
        approved_entry_price=geometry.entry_price,
        stop_price=geometry.stop_price,
        quantity=resolved.quantity,
        notional=resolved.notional,
        risk_cash=resolved.risk_cash,
        leverage=resolved.leverage,
        initial_margin=resolved.initial_margin,
        arming_state=resolved.arming_state,
        constraint_bindings=resolved.bindings,
        issued_at=now,
        expires_at=expiry,
        policy_version="style-band-edge-gated-heat-budget-v4",
    )
    return RiskDecision(True, (), approval, reservation)


__all__ = ["evaluate_entry_intent"]
