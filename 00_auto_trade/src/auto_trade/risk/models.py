"""Immutable risk context, reservation, and approval models."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_FLOOR, Decimal
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Optional, Tuple

from auto_trade.strategy.models import Side


def _text(value: str, name: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError(f"{name} must be non-empty")
    return normalized


def _aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _finite(value: float, name: str) -> None:
    if not math.isfinite(value):
        raise ValueError(f"{name} must be finite")


def _positive(value: float, name: str) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")


@dataclass(frozen=True)
class RiskLimits:
    max_trade_risk_fraction: float = 0.02
    max_portfolio_heat_fraction: float = 0.06
    max_cluster_heat_fraction: float = 0.04
    max_total_margin_fraction: float = 0.50
    # PER-LEG MARGIN FOOTPRINT (2026-09-03 live post-mortem). The leverage solver picks the
    # LOWEST leverage that fits the leg into its margin basis, so when that basis was the WHOLE
    # remaining margin budget every entry consumed 50~100% of it (``initial_margin`` lands in
    # ``(basis/2, basis]``): live the 1st leg took $2,666 of a $5,000 budget, the 2nd $3,035, the
    # 3rd was $44 of dust and the next 52 evaluations were denied — the bot was structurally a
    # one-position bot while ``max_leverage`` was a no-op. This dial caps ONE risk-increasing LEG's
    # initial margin as a fraction of equity (LEG1, ladder LEG2 and ADD units alike — a position
    # grows in footprint-sized units; a per-POSITION cap would have starved every follow-on leg,
    # quant REFUTE S3-3). ``None`` = ``max_total_margin_fraction`` = the old whole-budget basis
    # (byte-identical). It only changes WHICH leverage is chosen for the SAME notional — every
    # notional cap, the liquidation-buffer solver and ``max_leverage`` still bound the leg exactly
    # as before, and ``remaining_margin_cash`` still bounds the portfolio.
    per_leg_margin_fraction: Optional[float] = None
    max_symbol_notional_fraction: float = 2.0
    max_leverage: int = 10
    liquidation_buffer_fraction: float = 0.01
    # Research-grounded Stage-2 measurement dials, not performance claims:
    # fixed-fractional lower bands set style base R; shrunk-EV bands change
    # allocation monotonically without multiplying the already-conservative LCB.
    style_base_r: Mapping[str, float] = field(
        default_factory=lambda: {"scalp": 0.005, "day": 0.01, "swing": 0.01}
    )
    tier_mult: Mapping[str, Mapping[str, float]] = field(
        default_factory=lambda: {
            "scalp": {"C": 0.6, "B": 1.0, "A": 1.3},
            "day": {"C": 0.7, "B": 1.0, "A": 1.4},
            "swing": {"C": 0.7, "B": 1.0, "A": 1.4},
        }
    )
    max_daily_loss_fraction: float = 0.05
    # ``max_drawdown_fraction`` 는 2026-08-04 은퇴 — 전기간 고점 대비 낙폭 게이트는 해제 불가능한
    # 영구 잠금이었다(infra/kill.py 은퇴 주석 참조). 일 단위 제동 = max_daily_loss_fraction 이 소유.
    # STRUCTURAL FEE FLOOR (2026-07-21 live post-mortem). Sizing is
    # ``quantity = risk_cash / stop_distance``, so a tight stop buys a LARGE notional — and fees
    # scale with notional while the risk budget does not. The round-trip cost expressed in R is
    # therefore ``round_trip_fee_fraction / stop_fraction`` and depends ONLY on the fee rate and the
    # stop width (never on risk_cash). Live day: median stop 0.194% against a ~0.08-0.10% round trip
    # meant the FEE alone was ~0.4R, and 10 of 30 positions paid MORE in fees than their entire risk
    # budget (worst: a 0.025% stop = 4R of fee). That is arithmetically unwinnable, and it produced a
    # 6% win rate with an average loss of -1.894R (the stop cannot cap a loss the fee already
    # exceeded). The calibration/EV gate does NOT catch it: ``edge_sizing`` skips
    # ``economically_selectable`` for UNGRADUATED cells (and every cell is ungraduated while the
    # graduation proof is record-only), so bootstrap trades had no economic gate at all.
    # This floor is calibration-INDEPENDENT (pure geometry) so it works during bootstrap, which is
    # exactly when the account is most vulnerable — the whole point is to still allow data
    # collection, but only on trades whose geometry can pay for itself.
    # 0.33 = the round trip may not exceed 1/3 of the risk taken (equivalently: stop >= 3x the
    # round-trip fee). Chosen from the live day's counterfactual: it removes 82% of the loss
    # (-$441 of -$541) while still admitting 14 of 32 trades, and it is deliberately the looser of
    # the two best cells (0.25 scored marginally better on that single day) to avoid overfitting one
    # session and to keep the bootstrap sample flowing.
    max_entry_cost_r: float = 0.33
    # MINIMUM REWARD-TO-RISK (2026-09-05 게이트 감사 — 2 렌즈 독립 감사가 동일 지목, S1). The two
    # economic gates that existed are each ONE-SIDED: ``max_entry_cost_r`` prices the FEE against the
    # STOP, and ``StructuralTargetPolicy.min_target_reward_fraction`` prices the FEE against the
    # TARGET. Neither compares the two legs to EACH OTHER, so a trade whose target is worth 0.303% of
    # price while the stop this engine actually arms is 1.00% wide (the shipped scalp/day policy stop)
    # clears BOTH and is still a structural loser at RR 0.30. Nothing downstream caught it either:
    # ``economically_selectable`` (``risk/edge_policy``) is SKIPPED for UNGRADUATED cells, i.e. for
    # the entire bootstrap phase, and the only reward-vs-risk invariant in the codebase lived inside
    # ONE weapon — ``weapons/BM1_momentum_burst_scalp/blueprint.py:82-85`` raises
    # ``bm1_gross_geometry_below_one_to_one`` when ``reward < risk``. This field promotes that
    # per-weapon invariant to the universal 06 gate and measures it against the stop 06 ARMS rather
    # than the blueprint's own invalidation.
    # 1.2 IS A PRIOR, NOT A MEASUREMENT (정직 표기): 1.0 is BM1's inherited floor (a trade must at
    # least pay 1:1 gross), and the extra 0.2 is the round-trip execution cost this system already
    # prices elsewhere — the fee in R is ``round_trip_fee_fraction / stop_fraction`` (0.10R at the
    # shipped 1.00% stop) and ``max_entry_cost_r`` admits it up to 0.33R, so a 1:1 GROSS trade is a
    # net loser by exactly that cost. 1.2 keeps a thin positive margin without claiming a measured
    # optimum. Forward-reweight target = the realized RR distribution in the 09 ledger (planned
    # reward vs realized risk per closed trade); until that exists this stays an unmeasured prior.
    min_reward_to_risk: float = 1.2
    # SIZING DIRECTION (대표님 2026-07-21): position size is the POLICY variable and the stop width
    # FOLLOWS it — not the other way round. The old direction (stop width -> size, i.e.
    # ``quantity = risk_cash / stop_distance`` fed by the thesis invalidation) let a tight
    # invalidation buy an enormous notional, which is what destroyed the account: the notional cap
    # then pinned size at 2x equity while the realized risk collapsed to 15% of intent (worst: 1%),
    # so a FULL-SIZE fee was paid for a 1%-size bet, and the entry died to ordinary noise (stops sat
    # at 0.35x ATR; the one strategy that survived sat at 1.4x ATR).
    # Inverting it makes the stop a pure policy ratio and a razor-thin stop structurally impossible:
    #     stop_fraction = risk_fraction / target_notional_fraction
    # and the EXISTING ``quantity = risk_cash / stop_distance`` then reproduces the target notional
    # exactly (risk_f*eq / (px * risk_f/notional_f) = notional_f*eq/px), so the whole sizing pipeline
    # and every cap below stay untouched — the caps become a safety net again instead of the binding
    # constraint. At 1.0x equity notional a 1% day risk yields a 1.00% stop (~3.2x the measured 15m
    # ATR of the core symbols, 0.22-0.36%) — "널널하되 과하지 않게" — while scalp's 0.5% base risk
    # yields a 0.50% stop (~1.6x ATR). Fee/risk falls to ~0.08R (from >1.0R).
    # The thesis invalidation is NOT the mechanical stop any more: it stays recorded on the intent and
    # governs THESIS death (08 manage exits on a confirmed structural break), while this stop is the
    # maximum loss allowed for the attempt. Manage tightens it later (``enforce_no_retreat`` already
    # permits only tightening), which is the "일단 널널하게 주고 상황 보며 조인다" design.
    target_notional_fraction: float = 1.0
    # Round-trip taker FEE as a fraction of notional. Default mirrors ``app.fees``
    # (DEFAULT_TAKER_FEE_RATE 0.0005 x 2 sides); composition overrides it from that same resolved
    # SSOT so the gate always prices the fee the shadow ledger actually charges (no dual source).
    # Fees only — latency slippage is priced separately (``app.fees.resolve_round_trip_cost_
    # fraction``) and is NOT added here: this gate's job is the fee/stop ratio, while execution
    # tail cost is owned by 04 feasibility. Adding it in both places would double-count.
    round_trip_fee_fraction: float = 0.0010
    max_portfolio_age_seconds: float = 10.0
    # MINIMUM MEANINGFUL ADD (ADD-1 2026-07-27 live post-mortem). The venue minimum alone does not
    # stop a pointless scale-in: with a $5-50 ``min_notional`` the runtime filled 15 ADDs into ONE
    # DOGE position and 10 into ONE ETH position, whose notionals ran $0.003 / $0.11 / $0.13 / $0.16 /
    # $0.37 / $0.64 ... against a ~$9,180 account — each one paying a full round-trip fee to move the
    # blended average by nothing. An add that small is not a position decision, it is a rounding
    # artifact of whatever budget crumb the mark drift freed that tick.
    # The floor is expressed as a fraction of the CURRENT open quantity, which makes it scale-free
    # (no price basis to dualize) and derives from the Turtle unit lineage the pyramid already cites:
    # Turtle runs at most 4 units per market, so the LAST unit that goes on is exactly 1/4 of the
    # finished position — 0.25 of the open size is therefore the smallest increment this system is
    # entitled to call a UNIT. It never blocks a genuine Turtle unit (at 1 unit open a full unit is
    # 1.00 of the open; at 3 units it is 0.33) and it does block the crumb class outright.
    # Consequence, deliberate: the proof-cushion cap (``adds.proof_preserving_add_quantity_cap``)
    # affords 0.25Q only from ~0.625R of favourable excursion, so a pyramid at the bare 0.5R proof
    # line now WAITS instead of buying a sliver — "먼지 추매" is not a smaller add, it is no add.
    # Applies to the ADD lane only (``risk/management.py``): an ENTRY has no existing position to be
    # a fraction of, and a risk-REDUCING exit is never filtered (an exit must always be able to leave).
    min_add_fraction_of_open: float = 0.25
    # ECONOMIC SIZE FLOOR FOR A NEW LEG (2026-09-03 live post-mortem). The venue minimum lets a leg
    # go out at ANY crumb of budget: live, 7 of 15 entries filled at 0.04%~4.4% of their intended
    # risk (worst: an $8.77-notional XRP leg carrying $0.044 of risk, paying 18% of that risk in
    # fees, then holding the symbol for 7 minutes so the full-size setup behind it was denied
    # ``symbol_position_exists``). Such a leg is not a position decision — it is whatever budget
    # crumb a cap left over that tick — and it pollutes the learning ledger with full-R outcomes
    # on dust. The floor is a fraction of the leg's INTENDED risk (``trade_risk`` target); below it
    # the leg denies ``size_below_economic_floor``. Retry semantics are NOT 06's to promise: a 06
    # ``RISK_DENIED`` retires the leg in the entry lane, so ``app/entry_execution`` treats THIS reason
    # as a non-consuming hold (bounded by the same streak cap as ``BAND_DRIFTED``) — that contract is
    # what makes the floor a delay rather than a setup loss (quant REFUTE S2-1). 0.25 is a borrowed
    # prior from the Turtle unit lineage ``min_add_fraction_of_open`` already cites (a quarter of the
    # intended unit is the smallest increment this system calls a position); its forward-reweight
    # target is the 09 dust census (fee share of R per size bucket). 0.0 switches the floor off.
    min_size_fraction_of_intent: float = 0.25
    # FILL-TIME RISK DRIFT CEILING (2026-07-28 원장 분해, quant S1-1). 06 sizes the order against the
    # APPROVED geometry (``quantity = risk_cash / |approved_entry - approved_stop|``) and the entry
    # lane arms the protective stop at that same approved stop — but the FILL lands wherever the
    # confirming bar took it, and a ``close_reclaims_anchor`` / confirmation trigger is adverse BY
    # CONSTRUCTION (the bar has to travel before it confirms). The quantity is never recomputed, so
    # the real loss at the stop is ``|fill - stop| / |approved_entry - stop|`` times the budgeted R.
    # 실측 (28 losing stop-outs, 2026-07-28 ledger decomposition): 18% of them booked worse than
    # -1.3R (worst -1.85R) with 0.00R of stop 관통 — the stop fired at its armed price and the ENTIRE
    # excess was this entry-side drift. The five decomposed cases measured 1.26x-1.80x, while the
    # budget-coherent cohort sat at or under ~1.1x.
    # WHAT 1.8 IS, STATED HONESTLY (배포 전 전수 백필이 1차 라벨을 반증한 기록 포함): the first
    # candidate default (1.15) came from that loss cohort's empty interval (1.1, 1.26) — but the
    # loss cohort is SURVIVORSHIP-BIASED (an entry only appears in it if it also stopped out). The
    # pre-deploy backfill over EVERY historical risk-increasing fill (n=193, 2026-07-29, joined on
    # the same durable approval facts this gate reads) measured the real population: median 1.074,
    # p75 1.237, p90 1.533, p95 1.721, max 2.41 — a 1.15 ceiling would have refused 36.3% of all
    # entries (swing 54%, A_pullback 71%), which is frequency destruction, not tail trimming
    # (zone-gate 과차단 금지 도리). High drift is mostly the SYSTEMATIC band-geometry component
    # (fill at the confirming close vs the MID reference 06 sizes on), not a marker of a bad entry.
    # 1.8 sits at the p95-adjacent tail: it refuses only the extreme chases (~3-5% historically)
    # while the honest root fix — sizing 06 against its own ``adverse_entry`` coordinate so the
    # systematic component disappears from the ratio — is a ledgered follow-up slice. After that
    # root fix the residual distribution should be re-measured and this ceiling tightened to a pure
    # slippage allowance. Until then over-blocking stays a MEASURED cost: count
    # ``entry_risk_drift_exceeded_at_fill`` / ``add_risk_drift_exceeded_at_fill`` in
    # ``effect_outbox.reason`` plus the ``fill_risk_drift`` distribution in ``shadow_account_fills``.
    # The response is REFUSAL, not a resize: re-deriving the quantity at fill time would forge a size
    # 06 never approved, and every cap in the min-combine (heat / cluster / margin / liquidation
    # buffer / venue bracket) was evaluated against the approved one.
    # Consumed by the two risk-INCREASING fill lanes only (``app/entry_execution._fill_entry`` and
    # ``app/manage_execution._fill_add``); a risk-reducing exit is never gated.
    # 2026-09-03 NOTE (quant REFUTE S2-4): the root fix named above LANDED today — 06 now sizes on the
    # adverse band edge / approval-time adverse top-of-book (``risk/engine.evaluate_entry_intent``),
    # so the gated ratio is adverse-anchored while the numbers above describe the reference-anchored
    # distribution (n=193). 1.8 is therefore an UNMEASURED carry-over until the live residual (book
    # walk + latency only) is re-measured; the cash bound it enforces (loss ≤ 1.8R) is unchanged.
    max_fill_risk_drift: float = 1.8

    def __post_init__(self) -> None:
        unit_fields = (
            "max_trade_risk_fraction",
            "max_portfolio_heat_fraction",
            "max_cluster_heat_fraction",
            "max_total_margin_fraction",
            "liquidation_buffer_fraction",
            "max_daily_loss_fraction",
        )
        for name in unit_fields:
            value = getattr(self, name)
            if not math.isfinite(value) or not 0 < value <= 1:
                raise ValueError(f"{name} must be finite and in (0, 1]")
        if self.max_trade_risk_fraction >= 1:
            raise ValueError("max_trade_risk_fraction must be in (0, 1)")
        if self.max_portfolio_heat_fraction >= 1:
            raise ValueError("max_portfolio_heat_fraction must be in (0, 1)")
        if self.max_cluster_heat_fraction >= 1:
            raise ValueError("max_cluster_heat_fraction must be in (0, 1)")
        _positive(self.max_symbol_notional_fraction, "max_symbol_notional_fraction")
        if (
            isinstance(self.min_size_fraction_of_intent, bool)
            or not math.isfinite(self.min_size_fraction_of_intent)
            or not 0 <= self.min_size_fraction_of_intent <= 1
        ):
            raise ValueError("min_size_fraction_of_intent must be finite and within [0, 1]")
        if (
            not math.isfinite(self.min_add_fraction_of_open)
            or not 0 < self.min_add_fraction_of_open <= 1
        ):
            # Above 1 would demand an add LARGER than the position it grows (structurally
            # unreachable under the per-trade R budget = a permanently closed ADD lane), and a
            # non-positive value would disable the dust floor silently.
            raise ValueError("min_add_fraction_of_open must be finite and in (0, 1]")
        if (
            not math.isfinite(self.max_fill_risk_drift)
            or not 1 < self.max_fill_risk_drift <= 2
        ):
            # At or below 1.0 every adverse tick of taker slippage would refuse the fill (a
            # permanently closed entry lane); a non-finite value would disable the ceiling
            # silently; above 2.0 the ceiling admits a position carrying twice its budgeted R,
            # i.e. the gate is off (the worst measured drift was 1.80x). The upper bound is
            # DOUBLED with the config registry's own ``(1.0, 2.0]`` on purpose — the registry
            # only guards the dial FILE, while a direct construction (tests, future callers)
            # reaches this dataclass instead.
            raise ValueError("max_fill_risk_drift must be finite and within (1, 2]")
        if (
            isinstance(self.min_reward_to_risk, bool)
            or not math.isfinite(self.min_reward_to_risk)
            or self.min_reward_to_risk <= 0
        ):
            # Non-positive would disable the floor silently (every ratio clears 0), and a non-finite
            # value would refuse EVERY targeted entry. The dial FILE is bounded more tightly in
            # ``infra/config.NUMERIC_TUNING_BOUNDS``; this guards every direct construction.
            raise ValueError("min_reward_to_risk must be finite and positive")
        if self.max_leverage < 1:
            raise ValueError("max_leverage must be positive")
        if self.per_leg_margin_fraction is not None:
            if (
                isinstance(self.per_leg_margin_fraction, bool)
                or not math.isfinite(self.per_leg_margin_fraction)
                or not 0 < self.per_leg_margin_fraction <= self.max_total_margin_fraction
            ):
                # Above the total budget it would be a silent no-op (``min`` with the remaining
                # budget always wins) — reject the misconfiguration at load instead.
                raise ValueError(
                    "per_leg_margin_fraction must be finite and within "
                    "(0, max_total_margin_fraction]"
                )
        _positive(self.max_portfolio_age_seconds, "max_portfolio_age_seconds")
        if self.max_trade_risk_fraction > self.max_portfolio_heat_fraction:
            raise ValueError("per-trade risk cannot exceed portfolio heat cap")
        if self.max_trade_risk_fraction > self.max_cluster_heat_fraction:
            raise ValueError("per-trade risk cannot exceed cluster heat cap")
        style_base_r = {}
        for raw_style, value in self.style_base_r.items():
            style = _text(raw_style, "risk style")
            if style in style_base_r:
                raise ValueError("duplicate normalized risk style")
            if not math.isfinite(value) or not 0 < value < 1:
                raise ValueError("style base R must be finite and in (0, 1)")
            if value > self.max_trade_risk_fraction:
                # A base above the hard ceiling would be silently clamped at
                # sizing time — reject the misconfiguration at load instead.
                raise ValueError("style base R cannot exceed max_trade_risk_fraction")
            style_base_r[style] = value
        if not style_base_r:
            raise ValueError("style_base_r must be non-empty")
        if {str(key).strip() for key in self.tier_mult} != set(style_base_r):
            raise ValueError("tier_mult styles must exactly match style_base_r")
        tier_mult = {}
        for raw_style, raw_bands in self.tier_mult.items():
            style = _text(raw_style, "risk style")
            bands = dict(raw_bands)
            if set(bands) != {"A", "B", "C"}:
                raise ValueError("each style requires exactly A, B, and C tiers")
            if any(not math.isfinite(value) or value <= 0 for value in bands.values()):
                raise ValueError("tier multipliers must be finite and positive")
            if not bands["A"] >= bands["B"] >= bands["C"]:
                raise ValueError("tier multipliers must satisfy A >= B >= C")
            tier_mult[style] = MappingProxyType(bands)
        object.__setattr__(self, "style_base_r", MappingProxyType(style_base_r))
        object.__setattr__(self, "tier_mult", MappingProxyType(tier_mult))

    @property
    def effective_per_leg_margin_fraction(self) -> float:
        """The margin basis one leg may be sized against, as a fraction of equity.

        ``None`` resolves to ``max_total_margin_fraction`` — the whole remaining budget — which is
        the pre-dial behaviour (``resolve_leg_sizing`` then reproduces its old leverage choice
        exactly).
        """
        if self.per_leg_margin_fraction is None:
            return self.max_total_margin_fraction
        return self.per_leg_margin_fraction


@dataclass(frozen=True)
class PositionRisk:
    position_id: str
    symbol: str
    side: Side
    quantity: float
    entry_price: float
    mark_price: float
    stop_price: Optional[float]
    leverage: int
    correlation_cluster: str

    def __post_init__(self) -> None:
        object.__setattr__(self, "position_id", _text(self.position_id, "position_id"))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        object.__setattr__(
            self,
            "correlation_cluster",
            _text(self.correlation_cluster, "correlation_cluster"),
        )
        for name in ("quantity", "entry_price", "mark_price"):
            _positive(getattr(self, name), name)
        # 유한성까지 강제 (codex T4 S3): ``+inf`` 는 ``< 1`` 을 통과해 initial_margin=0 으로
        # 기존 포지션 증거금을 과소계상했다(현 조립 경로는 int(inf) 예외로 미유입 — 모델
        # 계층 불변식 누락만 봉합).
        if not math.isfinite(self.leverage) or self.leverage < 1:
            raise ValueError("position leverage must be finite and positive")
        if self.stop_price is not None:
            _positive(self.stop_price, "stop_price")
            if self.side is Side.LONG and self.stop_price >= self.mark_price:
                raise ValueError("long stop must be below mark")
            if self.side is Side.SHORT and self.stop_price <= self.mark_price:
                raise ValueError("short stop must be above mark")

    @property
    def risk_cash(self) -> Optional[float]:
        """MARK 기준 잔여 리스크 = ``quantity × |mark − stop|`` (MTM 관점).

        같은 이름의 다른 정의와 혼동 금지 (grok T4 S2, 2026-08-04): ADD 블렌드 예산의
        ``existing_leg_risk_cash``(risk/management.py)는 **엔트리 기준** ``qty × max(entry−stop, 0)``
        이다 — winner(마크≫스톱)에서 heat 는 이 마크 기준으로 크게(보수), ADD 예산은 엔트리
        기준으로 작게 잡히는 것이 각 축의 의도다(heat=현재 노출 MTM, ADD=초기 1R 예산 소모).
        어느 쪽 수식을 바꾸면 반드시 두 자리를 함께 판정한다."""
        if self.stop_price is None:
            return None
        return self.quantity * abs(self.mark_price - self.stop_price)

    @property
    def initial_margin(self) -> float:
        return self.quantity * self.mark_price / self.leverage


@dataclass(frozen=True)
class OpenPositionContext:
    """Risk-owned facts of the live position a management ADD would grow (42g input).

    A deliberately distinct type from 08's ``manage.ports.PositionSnapshot``: 06 keeps its
    add-evaluation contract explicit and imports no manage tick-frame model (08 carries
    liquidation-guard / TP1 / scenario-deadline geometry 06 never reads, and lacks the
    ``consumed_leg_ids`` / ``unknown_order_count`` 06 needs). risk already depends one-way on
    ``manage.intent`` for the ``ManageIntent`` contract type; owning this record keeps that the
    *only* manage import and rules out a manage->risk import cycle. Frozen and validated so a
    malformed position fails at the risk boundary, never deep in sizing.

    ``current_stop`` is ``None`` when the position carries no live protective stop; the
    evaluator then denies the risk increase (a risk increase on an unprotected position is
    forbidden, Goal.md §4.2). ``consumed_leg_ids`` are the SCENARIO planned add-leg ids already
    filled for this position (idempotency keys on the planned rung id, NOT the shared parent leg —
    42i-f judgment 2), and ``unknown_order_count`` is the number of unreconciled orders
    (any > 0 blocks a risk increase, Goal.md §4.3-4). ``leverage`` is the position's single
    isolated leverage — an ADD *inherits* it (isolated margin has one leverage per symbol), so
    it caps the blended margin the buffer re-check sees (F1); false-allow from summing an add's
    own free leverage onto the position is why this must be carried, not chosen.
    """

    position_id: str
    position_version: int
    symbol: str
    side: Side
    open_quantity: float
    entry_price: float
    current_stop: Optional[float]
    leverage: float
    consumed_leg_ids: Tuple[str, ...] = ()
    unknown_order_count: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "position_id", _text(self.position_id, "position_id"))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        if not isinstance(self.side, Side):
            raise ValueError("side must be a Side")
        if self.position_version < 0:
            raise ValueError("position_version must be non-negative")
        _positive(self.open_quantity, "open_quantity")
        _positive(self.entry_price, "entry_price")
        if isinstance(self.leverage, bool) or not isinstance(self.leverage, (int, float)):
            raise ValueError("leverage must be numeric")
        if not math.isfinite(self.leverage) or self.leverage < 1:
            raise ValueError("leverage must be finite and at least 1")
        if self.current_stop is not None:
            # A profit-side stop is VALID, not degenerate: a winner whose no-retreat trail advanced
            # the stop to breakeven-or-better (LONG stop >= entry / SHORT stop <= entry) has locked
            # in profit, so the existing leg carries ZERO downside risk (management.py nets it out as
            # ``max(loss_distance, 0) == 0``). Rejecting it here would ValueError-crash the ADD
            # evaluation of exactly the winners "winner 크게" / Turtle pyramiding targets. The only
            # genuinely invalid stop is a non-positive / non-finite price (``_positive`` still guards
            # it); the profit-side geometry is admitted and its risk contribution is floored at 0.
            _positive(self.current_stop, "current_stop")
        legs = tuple(_text(value, "consumed_leg_id") for value in self.consumed_leg_ids)
        if len(set(legs)) != len(legs):
            raise ValueError("consumed_leg_ids must be unique")
        object.__setattr__(self, "consumed_leg_ids", legs)
        if isinstance(self.unknown_order_count, bool) or not isinstance(
            self.unknown_order_count, int
        ):
            raise ValueError("unknown_order_count must be an int")
        if self.unknown_order_count < 0:
            raise ValueError("unknown_order_count must be non-negative")


class ReservationState(str, Enum):
    RESERVED = "reserved"
    PARTIALLY_CONSUMED = "partially_consumed"
    CONSUMED = "consumed"
    RELEASE_PENDING = "release_pending"
    RELEASED = "released"
    UNKNOWN_RECONCILE = "unknown_reconcile"


@dataclass(frozen=True)
class RiskReservation:
    reservation_id: str
    group_id: str
    intent_id: str
    intent_payload_digest: str
    portfolio_version: int
    version: int
    symbol: str
    side: Side
    correlation_cluster: str
    risk_cash: float
    notional: float
    initial_margin: float
    state: ReservationState
    created_at: datetime
    expires_at: datetime
    allocation_frac: float = 1.0
    group_risk_cap_cash: Optional[float] = None
    portfolio_risk_cap_cash: Optional[float] = None
    cluster_risk_cap_cash: Optional[float] = None
    portfolio_margin_cap_cash: Optional[float] = None

    def __post_init__(self) -> None:
        for name in (
            "reservation_id",
            "group_id",
            "intent_id",
            "intent_payload_digest",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        object.__setattr__(
            self,
            "correlation_cluster",
            _text(self.correlation_cluster, "correlation_cluster"),
        )
        if self.portfolio_version < 0:
            raise ValueError("portfolio_version must be non-negative")
        if self.version < 1:
            raise ValueError("reservation version must be positive")
        for name in ("risk_cash", "notional", "initial_margin"):
            _positive(getattr(self, name), name)
        if not math.isfinite(self.allocation_frac) or not 0 < self.allocation_frac <= 1:
            raise ValueError("allocation_frac must be finite and in (0, 1]")
        group_cap = (
            self.risk_cash
            if self.group_risk_cap_cash is None
            else self.group_risk_cap_cash
        )
        _positive(group_cap, "group_risk_cap_cash")
        if self.risk_cash > group_cap + 1e-12:
            raise ValueError("reservation risk cannot exceed group risk cap")
        object.__setattr__(self, "group_risk_cap_cash", group_cap)
        portfolio_cap = (
            self.risk_cash
            if self.portfolio_risk_cap_cash is None
            else self.portfolio_risk_cap_cash
        )
        cluster_cap = (
            self.risk_cash
            if self.cluster_risk_cap_cash is None
            else self.cluster_risk_cap_cash
        )
        margin_cap = (
            self.initial_margin
            if self.portfolio_margin_cap_cash is None
            else self.portfolio_margin_cap_cash
        )
        for value, name in (
            (portfolio_cap, "portfolio_risk_cap_cash"),
            (cluster_cap, "cluster_risk_cap_cash"),
            (margin_cap, "portfolio_margin_cap_cash"),
        ):
            _positive(value, name)
        if self.risk_cash > portfolio_cap + 1e-12:
            raise ValueError("reservation risk cannot exceed portfolio risk cap")
        if self.risk_cash > cluster_cap + 1e-12:
            raise ValueError("reservation risk cannot exceed cluster risk cap")
        if self.initial_margin > margin_cap + 1e-12:
            raise ValueError("reservation margin cannot exceed portfolio margin cap")
        object.__setattr__(self, "portfolio_risk_cap_cash", portfolio_cap)
        object.__setattr__(self, "cluster_risk_cap_cash", cluster_cap)
        object.__setattr__(self, "portfolio_margin_cap_cash", margin_cap)
        _aware(self.created_at, "created_at")
        _aware(self.expires_at, "expires_at")
        if self.expires_at <= self.created_at:
            raise ValueError("reservation expiry must follow creation")


@dataclass(frozen=True)
class PortfolioRiskSnapshot:
    version: int
    as_of: datetime
    equity: float
    available_balance: float
    daily_pnl: float
    drawdown_fraction: float
    positions: Tuple[PositionRisk, ...]
    reservations: Tuple[RiskReservation, ...]
    kill_entries: bool
    kill_epoch: int
    allowed_symbols: frozenset[str]
    bracket_version: str
    health_version: str
    correlation_clusters: Mapping[str, str]
    protection_debt_quantity: float = 0.0

    def __post_init__(self) -> None:
        if self.version < 0:
            raise ValueError("portfolio version must be non-negative")
        if self.kill_epoch < 0:
            raise ValueError("kill_epoch must be non-negative")
        _aware(self.as_of, "as_of")
        _positive(self.equity, "equity")
        _finite(self.available_balance, "available_balance")
        _finite(self.daily_pnl, "daily_pnl")
        if self.available_balance < 0 or self.available_balance > self.equity:
            raise ValueError("available_balance must be in [0, equity]")
        if not math.isfinite(self.drawdown_fraction) or not 0 <= self.drawdown_fraction <= 1:
            raise ValueError("drawdown_fraction must be in [0, 1]")
        if (
            not math.isfinite(self.protection_debt_quantity)
            or self.protection_debt_quantity < 0
        ):
            raise ValueError("protection debt must be finite and non-negative")
        positions = tuple(self.positions)
        reservations = tuple(self.reservations)
        if len({item.position_id for item in positions}) != len(positions):
            raise ValueError("duplicate position id")
        if len({item.reservation_id for item in reservations}) != len(reservations):
            raise ValueError("duplicate reservation id")
        if any(item.portfolio_version != self.version for item in reservations):
            raise ValueError("reservation portfolio version mismatch")
        symbols = frozenset(_text(value, "allowed symbol").upper() for value in self.allowed_symbols)
        if not symbols:
            raise ValueError("allowed_symbols must be non-empty")
        object.__setattr__(self, "positions", positions)
        object.__setattr__(self, "reservations", reservations)
        object.__setattr__(self, "allowed_symbols", symbols)
        clusters = {
            _text(symbol, "cluster symbol").upper(): _text(cluster, "correlation cluster")
            for symbol, cluster in self.correlation_clusters.items()
        }
        for reservation in reservations:
            expected_cluster = clusters.get(reservation.symbol)
            if expected_cluster is not None and expected_cluster != reservation.correlation_cluster:
                raise ValueError("reservation correlation cluster mismatch")
        object.__setattr__(self, "correlation_clusters", MappingProxyType(clusters))
        object.__setattr__(self, "bracket_version", _text(self.bracket_version, "bracket_version"))
        object.__setattr__(self, "health_version", _text(self.health_version, "health_version"))


#: Fractional-step window treated as IEEE noise rather than a genuine shortfall when flooring a
#: quantity onto the venue step grid (:meth:`VenueBracket.quantize_quantity`). A sized quantity
#: arrives from a chain of float divisions, so an exact step multiple can present as
#: ``2.9999999999999996`` — flooring that literally would silently shave a whole step off the order.
#: The repair is bounded at 1e-9 OF ONE STEP and is NOT a policy round-up: a quantity genuinely below
#: a venue minimum is DENIED, never raised to meet it (06 Goal.md M3).
_STEP_SNAP_FRACTION = Decimal("1e-9")
#: Relative slack on the venue minimum comparisons so a quantity sitting EXACTLY on ``min_quantity``
#: / ``min_notional`` (the common boundary after quantization) is admitted instead of being rejected
#: by a last-ulp representation difference.
_VENUE_MINIMUM_TOLERANCE = 1e-9


@dataclass(frozen=True)
class VenueBracket:
    """Per-symbol venue facts: the leverage/maintenance bracket AND the order quantity filters.

    ``step_size`` / ``min_quantity`` / ``min_notional`` are the exchange's LOT_SIZE +
    MARKET_LOT_SIZE + MIN_NOTIONAL filters (Binance USD-M ``/fapi/v1/exchangeInfo``). They are
    REQUIRED, never defaulted: a permissive default would be a silent fail-open on exactly the gate
    that stops dust orders, and the runtime has ONE bracket producer
    (``app/venue_bracket.ConfigVenueBracketPort``), so no construction path legitimately "does not
    know" the filters.
    """

    symbol: str
    version: str
    max_notional: float
    max_leverage: int
    maintenance_margin_rate: float
    maintenance_amount: float
    margin_mode: str
    as_of: datetime
    expires_at: datetime
    step_size: float
    min_quantity: float
    min_notional: float

    def __post_init__(self) -> None:
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        object.__setattr__(self, "version", _text(self.version, "version"))
        object.__setattr__(self, "margin_mode", _text(self.margin_mode, "margin_mode"))
        _positive(self.max_notional, "max_notional")
        if self.max_leverage < 1:
            raise ValueError("venue max leverage must be positive")
        if (
            not math.isfinite(self.maintenance_margin_rate)
            or not 0 <= self.maintenance_margin_rate < 1
        ):
            raise ValueError("maintenance_margin_rate must be in [0, 1)")
        if not math.isfinite(self.maintenance_amount) or self.maintenance_amount < 0:
            raise ValueError("maintenance_amount must be finite and non-negative")
        for name in ("step_size", "min_quantity", "min_notional"):
            _positive(getattr(self, name), name)
            object.__setattr__(self, name, float(getattr(self, name)))
        _aware(self.as_of, "as_of")
        _aware(self.expires_at, "expires_at")
        if self.expires_at <= self.as_of:
            raise ValueError("bracket expiry must follow as_of")

    def usable(self, now: datetime, *, version: str, symbol: str) -> bool:
        _aware(now, "now")
        return (
            self.margin_mode == "isolated"
            and self.version == version
            and self.symbol == symbol.upper()
            and self.as_of <= now <= self.expires_at
        )

    def quantize_quantity(self, quantity: float) -> float:
        """``floor(quantity / step_size) * step_size`` — NEVER rounded up (06 Goal.md M3).

        Exact decimal arithmetic (``Decimal`` over the step's decimal repr) so a 0.001 step does not
        accumulate binary error across the divide/multiply round trip. The only upward adjustment is
        the bounded :data:`_STEP_SNAP_FRACTION` noise repair documented there; a larger shortfall is
        truncated, and a quantity below one whole step returns ``0.0`` — the caller must then DENY
        (raising a size to reach a venue minimum is forbidden).
        """
        if isinstance(quantity, bool) or not isinstance(quantity, (int, float)):
            raise TypeError("quantity must be numeric")
        if not math.isfinite(quantity) or quantity <= 0:
            return 0.0
        step = Decimal(repr(self.step_size))
        units = Decimal(repr(float(quantity))) / step
        floor_units = units.to_integral_value(rounding=ROUND_FLOOR)
        if units - floor_units >= Decimal(1) - _STEP_SNAP_FRACTION:
            floor_units += 1  # a hair below the next multiple = float noise, not a real shortfall
        if floor_units <= 0:
            return 0.0
        return float(floor_units * step)

    def meets_venue_minimums(self, quantity: float, reference_price: float) -> bool:
        """Whether an ALREADY-QUANTIZED quantity clears ``min_quantity`` and ``min_notional``.

        ``reference_price`` is the price the order's notional is measured at (the risk gate's
        approved / worst-fill price). Both comparisons carry :data:`_VENUE_MINIMUM_TOLERANCE`
        relative slack so an exact-boundary size is admitted. A non-positive quantity (a fully
        truncated sub-step size) returns False, which is how dust reaches its denial.
        """
        if not math.isfinite(quantity) or quantity <= 0:
            return False
        if not math.isfinite(reference_price) or reference_price <= 0:
            return False
        if quantity < self.min_quantity * (1.0 - _VENUE_MINIMUM_TOLERANCE):
            return False
        notional = quantity * reference_price
        return notional >= self.min_notional * (1.0 - _VENUE_MINIMUM_TOLERANCE)


@dataclass(frozen=True)
class RiskApproval:
    approval_id: str
    intent_id: str
    intent_payload_digest: str
    portfolio_version: int
    kill_epoch: int
    bracket_version: str
    health_version: str
    reservation_id: str
    reservation_version: int
    edge_digest: str
    feasibility_digest: str
    symbol: str
    side: Side
    leg_id: str
    approved_entry_price: float
    stop_price: float
    quantity: float
    notional: float
    risk_cash: float
    leverage: int
    initial_margin: float
    arming_state: str
    constraint_bindings: Tuple[str, ...]
    issued_at: datetime
    expires_at: datetime
    policy_version: str

    def __post_init__(self) -> None:
        for name in (
            "approval_id",
            "intent_id",
            "intent_payload_digest",
            "bracket_version",
            "health_version",
            "reservation_id",
            "edge_digest",
            "feasibility_digest",
            "leg_id",
            "arming_state",
            "policy_version",
        ):
            object.__setattr__(self, name, _text(getattr(self, name), name))
        object.__setattr__(self, "symbol", _text(self.symbol, "symbol").upper())
        if (
            self.portfolio_version < 0
            or self.kill_epoch < 0
            or self.reservation_version < 1
            or self.leverage < 1
        ):
            raise ValueError("approval versions and leverage must be valid")
        for name in (
            "approved_entry_price",
            "stop_price",
            "quantity",
            "notional",
            "risk_cash",
            "initial_margin",
        ):
            _positive(getattr(self, name), name)
        if self.side is Side.LONG and self.stop_price >= self.approved_entry_price:
            raise ValueError("long approval stop must be below entry")
        if self.side is Side.SHORT and self.stop_price <= self.approved_entry_price:
            raise ValueError("short approval stop must be above entry")
        if not math.isclose(
            self.notional, self.quantity * self.approved_entry_price, rel_tol=1e-9
        ):
            raise ValueError("approval notional is inconsistent")
        if not math.isclose(
            self.risk_cash,
            self.quantity * abs(self.approved_entry_price - self.stop_price),
            rel_tol=1e-9,
        ):
            raise ValueError("approval risk cash is inconsistent")
        if not math.isclose(
            self.initial_margin, self.notional / self.leverage, rel_tol=1e-9
        ):
            raise ValueError("approval margin is inconsistent")
        # armed_gated is a valid EdgeSizing state but yields zero risk, so the
        # engine denies before any approval exists — approvals only ever carry
        # the two states below (see edge_policy.edge_sizing).
        if self.arming_state not in {"bootstrap", "armed_tiered"}:
            raise ValueError("approval arming_state is invalid")
        bindings = tuple(_text(value, "constraint binding") for value in self.constraint_bindings)
        if not bindings:
            raise ValueError("approval requires at least one binding constraint")
        object.__setattr__(self, "constraint_bindings", bindings)
        _aware(self.issued_at, "issued_at")
        _aware(self.expires_at, "expires_at")
        if self.expires_at <= self.issued_at:
            raise ValueError("approval expiry must follow issuance")


@dataclass(frozen=True)
class RiskDecision:
    allowed: bool
    reasons: Tuple[str, ...]
    approval: Optional[RiskApproval] = None
    reservation: Optional[RiskReservation] = None

    def __post_init__(self) -> None:
        reasons = tuple(_text(value, "risk reason") for value in self.reasons)
        object.__setattr__(self, "reasons", reasons)
        if self.allowed:
            if self.approval is None or self.reservation is None:
                raise ValueError("allowed decision requires approval and reservation")
            if reasons:
                raise ValueError("allowed decision cannot carry denial reasons")
        elif self.approval is not None or self.reservation is not None or not reasons:
            raise ValueError("denied decision requires reasons and no approval")


__all__ = [
    "OpenPositionContext",
    "PortfolioRiskSnapshot",
    "PositionRisk",
    "ReservationState",
    "RiskApproval",
    "RiskDecision",
    "RiskLimits",
    "RiskReservation",
    "VenueBracket",
]
