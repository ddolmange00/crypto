"""Immutable read-only management frame assembled from already-read tick values.

08_manage re-evaluates every open position on each coherent tick. The classifier and
lifecycle reducer must see ONE internally-coherent, immutable view so that concurrent
consumers never dualize a mark or a boundary (Goal.md §8 I/O, 124 "state는 한번만 분류").

Two frozen records:

* :class:`PositionSnapshot` — the position identity + geometry that persists across ticks:
  entry, side, quantities, the protective stop, and the *original scenario* boundaries
  (structural invalidation, TP1, liquidation guard) plus the fixed deadlines. Owned upstream
  (04 Scenario / 06 Risk); 08 only reads these (§3-J), never re-derives or moves them.
* :class:`ManageFrame` — the coherent per-tick observation: mark, observed instant, the kill
  exit flag, and the currently protected quantity, wrapping the position snapshot.

The *assembly is pure* (Goal 158-170): the app-layer manage tick (a later slice) reads the
:class:`~auto_trade.storage.effect_store.OpenProtectedPosition`, the portfolio protection-debt
quantity, and the coherent :class:`~auto_trade.market_data.models.SymbolSnapshot`, then hands the
already-read scalar values to these validating constructors. No I/O happens here.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from auto_trade.position.charter import PositionManagementCharter
from auto_trade.market_data.source_fields import QUOTE_MID_BASIS, SNAPSHOT_MARK_BASIS
from auto_trade.setup.models import ExitPolicy
from auto_trade.strategies.models import Side

#: The two price definitions a frame's ``mark_price`` may be on (``observe/live_frame`` labels).
MARK_BASES = frozenset({SNAPSHOT_MARK_BASIS, QUOTE_MID_BASIS})


def _require_aware(value: datetime, name: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{name} must be timezone-aware")


def _require_positive(value: float, name: str) -> None:
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be finite and positive")


def _require_non_negative(value: float, name: str) -> None:
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{name} must be finite and non-negative")


@dataclass(frozen=True)
class PositionSnapshot:
    """Immutable position + original-scenario geometry read once per manage tick.

    Optional geometry (``current_stop``, ``liquidation_guard_price``, ``take_profit_1``,
    ``invalidation_price``, ``scenario_expiry``, ``time_budget_deadline``) is left ``None``
    when the upstream input is unavailable; the classifier then abstains on the dependent
    situation (conservative — a missing boundary never fabricates a hard exit).

    ``exit_policy`` is the birth scenario's signal-driven exit declaration
    (``candidate.payoff.exit_policy``), carried alongside the other original-scenario geometry so
    the single manage path can parameterize its scale-out by ``thesis_kind``/``style`` rather than a
    fixed TP price (대표님 2026-07-22). ``None`` = the scenario declared no signal-exit policy (the
    case for every scenario until the weapons declare one), so the signal-exit lane abstains and
    behaviour is byte-identical to the pre-S2 contract.
    """

    position_id: str
    position_version: int
    symbol: str
    side: Side
    entry_price: float
    open_quantity: float
    scenario_id: str
    leg_id: str
    current_stop: Optional[float] = None
    liquidation_guard_price: Optional[float] = None
    take_profit_1: Optional[float] = None
    invalidation_price: Optional[float] = None
    # Strategy-declared invalidation judgment coordinate: hard boundary shifted toward entry by
    # the scenario's noise buffer (LONG boundary+buffer / SHORT boundary-buffer). Reaching it opens
    # P4 judgment; it does NOT replace or weaken the hard invalidation/resting-SL boundary.
    invalidation_judgment_price: Optional[float] = None
    # STRUCTURAL_INVALIDATION 닫힌봉 확인 (2026-07-23 premature-stop 근본수정, 실측: false-break wick 에
    # −0.445R 손절 후 +0.63R 회복 4건). 무효화선 관통을 intra-bar mark(wick)가 아니라 무효화 TF의 마지막
    # 닫힌봉 종가로 확인한다: True=닫힌봉이 경계를 넘음(확정 이탈→청산), False=봉이 경계 안쪽으로 마감
    # (wick 회복→청산 안 함, 이게 수정의 핵심), None=닫힌봉 미가용 → classifier 가 mark 로 폴백(기존 거동,
    # fail-safe). LIQUIDATION_IMMINENT(P0)·resting SL 은 intra-bar mark 유지 = wick 동안 안전 백스톱.
    invalidation_closed_confirmed: Optional[bool] = None
    # S1 chop-shakeout 결정성 게이트 (2026-07-24). ``invalidation_closed_confirmed`` 가 True(닫힌봉이
    # 무효화 경계를 넘음)일 때, 그 이탈이 노이즈 밴드(atr_mult × ATR) 를 넘는 *결정적* 이탈인지: True=결정적
    # (STRUCTURAL_INVALIDATION 발화), False=경계는 넘었으나 marginal(chop false-break → 홀드, 기존 SL 백스톱),
    # None=판정 불가/미가용 → classifier 가 기존 거동(닫힌봉 이탈=발화)으로 fail-safe. 실측: 최근 premature-stop
    # 3/3 이 structural_invalidation→full_exit 후 ~+0.6R 회복(원웨이 끝물 TRANSITION 노이즈). resting SL·
    # LIQUIDATION_IMMINENT(P0) 는 이 게이트와 무관(intra-bar mark 백스톱 유지).
    invalidation_decisive: Optional[bool] = None
    # Reclaim-tolerance hold confirmation (2026-07-25 premature-stop 근본수정). Only meaningful when
    # ``invalidation_closed_confirmed`` is True. True = the PRIOR closed invalidation bar also closed
    # beyond the boundary (2 consecutive breaks → the break HELD → STRUCTURAL_INVALIDATION fires),
    # False = a FRESH single-bar break (prior bar inside → provisional, HOLD one bar; a next-bar reclaim
    # then closes back inside so ``invalidation_closed_confirmed`` is False and nothing fires — the
    # shakeout is survived), None = < 2 closed bars → classifier keeps the pre-fix single-bar fire
    # (fail-safe). resting SL / LIQUIDATION_IMMINENT (intra-bar mark) still back-stop the one-bar hold.
    invalidation_held: Optional[bool] = None
    # The quantity the position opened with. When ``open_quantity`` exceeds it a 2nd entry (ADD) has
    # filled, which the stop lane must know: the position's R/MFE anchor stays pinned to the ORIGINAL
    # entry order (effect_store: "the R/MFE anchor"), so leg 1's high-water mark would otherwise
    # certify the ENLARGED position as already "proven" and let the stop leap up to the fresh add
    # price. ``None`` = unknown, treated as "no add" (기존 거동).
    initial_quantity: Optional[float] = None
    scenario_expiry: Optional[datetime] = None
    time_budget_deadline: Optional[datetime] = None
    exit_policy: Optional[ExitPolicy] = None
    # True when this position has ever filled an 08 ADD (durable ``filled_add_rung_ids`` non-empty).
    # Consumers: the scaling-cap phase-2 signal (S5 ⑧-2 — closes the partial-then-add hole) and the
    # signal-exit ratchet's re-base trigger. ``False`` = no ADD (기존 거동).
    has_filled_add: bool = False
    # S5-b: the total quantity durably filled by 08 ADD orders (``EffectStore.filled_add_quantity``).
    # The signal-exit ratchet's base is ``initial_quantity + this`` — a PLANNED unit's fill is an
    # expected event, so instead of the pre-S5-b permanent abstain (one ADD → SIGNAL_DECAY dead for
    # the position's whole life, the §1.7-b cliff) the ratchet re-bases to the enlarged position and
    # keeps banking as the signal decays. 0.0 = no adds (byte-identical). The old abstain survives
    # only as the fail-safe for quantity BEYOND the recorded fills (open > initial + this).
    # UNIT HONESTY (safety S3-1): ``initial_quantity`` is the ENTRY order's REQUESTED quantity while
    # this is FILLED quantity — a partially-filled entry overstates the base (direction: conservative
    # under-shed; the initial term behaved identically before S5-b).
    add_filled_quantity: float = 0.0
    # S3b (2026-07-25) self-latch for the level-triggered PROFIT_BARRIER_REJECTION producer: True once
    # a partial-exit episode has opened (the durable ``tp1_residual_floor`` is set — first-write-wins
    # across the TP1/regime/barrier partial lane; SIGNAL_DECAY deliberately BYPASSES the floor
    # (manage_execution: ``partial_floor=None`` — its ratchet self-latches), so a signal partial
    # does NOT open this episode — quant S3-1 정직화). A stateless barrier producer would otherwise re-fire and
    # re-win the P3 election every tick price hovers at the level, exhausting to HOLD and SUPPRESSING
    # the protective trail (the c527 frozen-SL class — quant REFUTE S1). Gating the barrier fact on
    # ``not partial_episode_consumed`` makes it bank ONCE (opening the episode), then abstain so a
    # co-firing EXHAUSTION_GIVEBACK / trail ratchets the runner SL. ``False`` = no episode (기존 거동).
    partial_episode_consumed: bool = False
    # The stronger sibling of the flag above: the episode is not merely OPEN, its capped budget is
    # SPENT (``open_quantity - tp1_residual_floor <= tolerance``). The two differ whenever a first
    # partial under-filled its approval — the floor is pinned but real reduction budget remains, and
    # the situation must keep re-firing to finish the reduction
    # (``test_partial_refire_never_over_closes_past_the_target``). Only the SPENT state may release
    # the P3 election to the protective trail (``priority._PARTIAL_BUDGET_CAPPED_SITUATIONS``);
    # releasing on merely-open would cancel the legitimate re-fire. ``False`` = 기존 거동.
    partial_budget_exhausted: bool = False
    # Exact durable runner floor behind the two booleans above. The pure service uses it to cap a
    # repeated partial after an intervening ADD before the plan is journalled/digested; ``None`` is
    # legacy/no episode. Keeping the scalar in the replay frame makes live and semantic replay use
    # the same quantity rather than letting the app mutate a plan after its pure replay boundary.
    partial_residual_floor: Optional[float] = None
    # S1 (2026-07-27) per-position management charter: the book's thresholds re-expressed in the units
    # of the geometry THIS position was born with (``manage/charter.py``), frozen at the entry fill and
    # carried here like every other birth fact — 08 reads it, never re-derives or revises it (§3-J, the
    # same contract as the scenario geometry above).
    #
    # S2 (2026-07-27) THE PAYOFF-CORE THRESHOLDS NOW COME FROM HERE. ``proof_r`` (trail arming, runner
    # slack, signal-exit ratchet, pyramid gate, add cushion, lifecycle core, giveback fact),
    # ``giveback_cap_r`` (+ its profit-milestone ladder), ``be_earn_r`` and the break-even bar delay are
    # read off this document — the runtime-wide ``ManageConfigs`` values are the BOOK FALLBACK, resolved
    # through ``manage/charter.effective_*``. ``None`` = a legacy position, an un-migrated weapon, or an
    # uncomputable birth ATR: every consumer then uses the book constant, which is the pre-S2 behaviour
    # and the same code path the degenerate (kappa == 2) charter takes.
    #
    # The birth census (kappa/rho/phi/floor_r + digest) rides along and is journalled every tick, so a
    # decision can always be re-derived from the exact thresholds it was taken under.
    charter: Optional[PositionManagementCharter] = None

    def __post_init__(self) -> None:
        position_id = self.position_id.strip()
        if not position_id:
            raise ValueError("position_id must be non-empty")
        scenario_id = self.scenario_id.strip()
        if not scenario_id:
            raise ValueError("scenario_id must be non-empty")
        leg_id = self.leg_id.strip()
        if not leg_id:
            raise ValueError("leg_id must be non-empty")
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("symbol must be non-empty")
        if not isinstance(self.side, Side):
            raise ValueError("side must be a Side")
        if self.position_version < 0:
            raise ValueError("position_version must be non-negative")
        _require_positive(self.entry_price, "entry_price")
        _require_non_negative(self.open_quantity, "open_quantity")
        _require_non_negative(self.add_filled_quantity, "add_filled_quantity")
        if self.partial_residual_floor is not None:
            _require_non_negative(
                self.partial_residual_floor, "partial_residual_floor"
            )
        for name in (
            "current_stop",
            "liquidation_guard_price",
            "take_profit_1",
            "invalidation_price",
            "invalidation_judgment_price",
        ):
            value = getattr(self, name)
            if value is not None:
                _require_positive(value, name)
        # Side-correct geometry: TP1 sits beyond entry in the trade direction and the liquidation
        # guard sits on the loss side of entry. A malformed level (e.g. a long TP1 below entry)
        # would silently invert the classifier's downside/upside comparison, so reject it here.
        if self.take_profit_1 is not None:
            long_bad = self.side is Side.LONG and self.take_profit_1 <= self.entry_price
            short_bad = self.side is Side.SHORT and self.take_profit_1 >= self.entry_price
            if long_bad or short_bad:
                raise ValueError("take_profit_1 must sit beyond entry in the trade direction")
        if self.liquidation_guard_price is not None:
            long_bad = self.side is Side.LONG and self.liquidation_guard_price >= self.entry_price
            short_bad = self.side is Side.SHORT and self.liquidation_guard_price <= self.entry_price
            if long_bad or short_bad:
                raise ValueError("liquidation_guard_price must sit on the loss side of entry")
        if self.invalidation_judgment_price is not None:
            if self.invalidation_price is None:
                raise ValueError(
                    "invalidation_judgment_price requires invalidation_price"
                )
            judgment = self.invalidation_judgment_price
            boundary = self.invalidation_price
            valid = (
                boundary <= judgment < self.entry_price
                if self.side is Side.LONG
                else self.entry_price < judgment <= boundary
            )
            if not valid:
                raise ValueError(
                    "invalidation_judgment_price must sit between entry and hard invalidation"
                )
        for name in ("scenario_expiry", "time_budget_deadline"):
            value = getattr(self, name)
            if value is not None:
                _require_aware(value, name)
        if self.exit_policy is not None and not isinstance(self.exit_policy, ExitPolicy):
            raise ValueError("exit_policy must be an ExitPolicy or None")
        if self.charter is not None and not isinstance(
            self.charter, PositionManagementCharter
        ):
            raise ValueError("charter must be a PositionManagementCharter or None")
        object.__setattr__(self, "position_id", position_id)
        object.__setattr__(self, "scenario_id", scenario_id)
        object.__setattr__(self, "leg_id", leg_id)
        object.__setattr__(self, "symbol", symbol)


@dataclass(frozen=True)
class ManageFrame:
    """Coherent per-tick observation wrapping the position snapshot (read-only)."""

    frame_id: str
    observed_at: datetime
    mark_price: float
    kill_exit_required: bool
    protected_quantity: float
    position: PositionSnapshot
    # Slice-9 (S2): True only when ``kill_exit_required`` AND the flattening reason is on the operator
    # MANUAL axis. It is the ONLY origin whose flatten out-ranks EXCHANGE_DEGRADED (the priority
    # ``manual_kill_overrides_degraded`` carve-out); a metric-origin flatten yields to degraded's
    # conservative protect-or-exit. Defaults False (no manual flatten), so a frame that never sets it
    # is byte-identical to the pre-Slice-9 contract.
    kill_exit_manual_origin: bool = False
    # Live decision frame (2026-09-05, ``observe/live_frame``): WHICH price definition
    # ``mark_price`` is on. ``snapshot_mark`` = the coherent scan snapshot's premiumIndex mark (the
    # only value before this slice — the default, so every existing construction is byte-identical);
    # ``quote_mid`` = the stream plane's <=1s top-of-book mid the manage tick re-anchored the frame
    # on. A consumer that records the price records this beside it (decision journal) — a mid is not
    # a mark and the two must never be conflated silently.
    mark_basis: str = SNAPSHOT_MARK_BASIS

    def __post_init__(self) -> None:
        frame_id = self.frame_id.strip()
        if not frame_id:
            raise ValueError("frame_id must be non-empty")
        _require_aware(self.observed_at, "observed_at")
        _require_positive(self.mark_price, "mark_price")
        if not isinstance(self.kill_exit_required, bool):
            raise ValueError("kill_exit_required must be boolean")
        if not isinstance(self.kill_exit_manual_origin, bool):
            raise ValueError("kill_exit_manual_origin must be boolean")
        if self.kill_exit_manual_origin and not self.kill_exit_required:
            raise ValueError(
                "kill_exit_manual_origin requires kill_exit_required"
            )
        _require_non_negative(self.protected_quantity, "protected_quantity")
        if not isinstance(self.position, PositionSnapshot):
            raise ValueError("position must be a PositionSnapshot")
        if self.mark_basis not in MARK_BASES:
            raise ValueError(f"mark_basis must be one of {sorted(MARK_BASES)}")
        object.__setattr__(self, "frame_id", frame_id)


__all__ = ["MARK_BASES", "ManageFrame", "PositionSnapshot"]
