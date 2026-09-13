"""Pure payoff calculators for winner/loser asymmetry (Goal.md §6, plan.md MF3).

Three side-effect-free candidate producers that shape "winner를 크게 / loser를 빨리":

* :func:`runner_trail_stop` — a **structure-anchored** volatility trail. The anchor is
  always a confirmed swing pivot (02 SWING math) or a VPVR *major* level (HVN/POC);
  ATR only sizes a noise buffer around that anchor, scaled continuously by soft
  conviction. The isolated ``k×ATR`` trail path is deliberately **unreachable** — in V2
  a lone ATR trail plus a bar-0 breakeven move stopped winners out on noise (registered
  anti-idea). If no structural anchor exists the function abstains (``None``); there is
  no ATR-only fallback.
* :func:`breakeven_stop` — move the stop to the NET-breakeven line (:func:`net_breakeven_price`
  — entry ± the round-trip fee, the SSOT both this producer and the BREAKEVEN_EARNED soft fact
  read) only after the position has survived ``min_bars_before_breakeven`` bars and is in
  unrealized profit past that line (Goal.md §6 "bar-0 BE 이동을 피하고" — the premature BE that
  gave back MFE in V2).
* :func:`tp1_scaleout_fraction` — the degree-modulated partial-exit fraction (S10: outlook
  conformance for a chartered/composed tick, conviction delta fallback; the runner-trail ATR buffer
  DELIBERATELY stays conviction-scaled — 설계 §6.4 scoped the fraction only, and unifying the trail
  judge is a measured decision for a later slice, not a silent default) (named for the
  TP1 partial it was born serving; since S3 the TP1 fact is a P4 observation and this fraction
  serves every non-SIGNAL_DECAY partial — barrier bank, regime, event window, …); higher
  conviction keeps a bigger runner (smaller scale-out), lower conviction banks more.

Conviction is a *soft* input only (``delta ∈ [-1, +1]``): it modulates distance and
fraction, never overrides a hard fact. No I/O, no env, no order submission — this layer
only computes candidate numbers for the downstream resolver (42f-42h) to consume.

Wiring contract for 42f: every ``candles``/``series`` argument must be sliced to
confirmed (closed) bars only — ATR reads the last bar and swing pivots repaint on an
unclosed bar, so feeding a partial candle is a lookahead-class error. Every stop
candidate these functions return must be applied through
:func:`~auto_trade.manage.stops.apply_stop_update` (version CAS) — the CAS is the single
funnel that enforces no-retreat + stale-write rejection and must not be bypassed.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Mapping, Optional

from auto_trade.levels.models import LevelBook, LevelBookQuality, LevelKind
from auto_trade.levels.query import (
    STRUCTURAL_MIN_TIMEFRAME,
    nearest_resistance,
    nearest_support,
)
from auto_trade.manage.charter import (
    MANAGE_TIMEFRAME,
    effective_min_bars,
    effective_proof_r,
)
from auto_trade.manage.conviction import Conviction
from auto_trade.manage.ports import ManageFrame
from auto_trade.observe.indicators import (
    confirmed_swing_highs,
    confirmed_swing_lows,
    wilder_atr,
)
from auto_trade.observe.horizons import bars_in
from auto_trade.observe.models import CandleBar
from auto_trade.strategy.models import Side

# Only VPVR high-volume nodes are "major" enough to anchor a trail; thinner structural kinds are
# ignored so the trail rests on real acceptance zones. POC is deliberately NOT here (B6 이월 판정,
# 2026-07-28): it lives in ``book.nodes`` (role=NODE, never on the S/R surface this query reads),
# and wiring it in would add nothing — in a peaked window the POC bin snaps into the top HVN
# already on the surface (levels/profile._nodes), and in a flat window (HVN empty, POC still an
# argmax) the POC is noise, not an acceptance zone. Consumer-set ⊆ surface-kinds is locked by
# tests/auto_trade/levels/test_architecture.py; promoting POC to S/R starts there.
_MAJOR_ANCHOR_KINDS = frozenset({LevelKind.VPVR_HVN})

# Registered operator dials (C6). Keys + sanity bounds live in ``infra.config``; the DEFAULT VALUES
# stay here at the consumer (the established 다이얼 규약 — an un-tuned runtime is byte-identical).
# ``manage`` never imports ``infra`` (layer inversion), so the key strings are declared here and a
# contract test locks them against the registry.
TRAIL_ATR_BUFFER_MULT_KEY = "manage.trail_atr_buffer_mult"
TRAIL_RUNNER_SLACK_KEY = "manage.trail_runner_slack"
TRAIL_RUNNER_SLACK_STRONG_KEY = "manage.trail_runner_slack_strong"
#: U9-c: 구 키 ``manage.min_bars_before_breakeven`` 는 **봉 수** 다이얼이었다. 같은 3 이 M3 에서는
#: 9분이고 다른 관리 cadence 에서는 다른 시간인데 같은 뜻인 척했으므로, 등록 계약을 **초**로
#: 옮기고 봉 수는 관리 TF 로 파생한다(값 불변: 540s / M3 = 3봉). 구 키는 ``infra.config`` 가
#: 새 키를 안내하며 거절한다(조용한 무시 없음).
MIN_SECONDS_BEFORE_BREAKEVEN_KEY = "manage.min_seconds_before_breakeven"
TP1_SCALEOUT_BASE_KEY = "manage.tp1_scaleout_base"
TRAIL_PROOF_R_KEY = "manage.trail_proof_r"

# ── Stop-candidate outcome vocabulary (F8, SL-1) ──────────────────────────────
# A stop candidate that comes back ``None`` used to collapse FOUR distinct states into one
# ``no_stop_candidate`` journal reason, which made "왜 스톱이 안 움직였나" unattributable (it is the
# most frequent manage outcome in production). Every producer below therefore reports WHY it
# abstained, using exactly these codes (mirrors ``manage.stops.StopUpdateOutcome``):
#
#   * ``below_proof``     — the advance was not EARNED yet: the peak is MEASURED but below the
#     stage's own proof bar (the TRAIL floor ``trail_proof_r``; for the break-even producer the
#     bar gate ``min_bars_before_breakeven``), or the mark has not crossed the net-BE line.
#     Nothing is wrong; the position is simply too young.
#   * ``peak_unavailable`` — the earned-progress gate could not be EVALUATED at all: the peak R is
#     missing / non-finite (e.g. no risk denominator — ``initial_risk_cash`` absent on the position
#     row). Split from ``below_proof`` deliberately: "too young" is normal and self-resolving,
#     "unmeasurable" is a DATA defect that never resolves on its own, and a census that merges the
#     two would hide a stuck position behind a benign-looking bucket.
#   * ``no_anchor``       — no level could be COMPUTED: unusable level book / ATR, no confirmed
#     structural pivot on the protective side, a degenerate level (wrong side of the mark), an
#     unusable mark, or a flat position.
#   * ``no_improvement``  — a level WAS computed but it does not improve on ``current_stop``
#     (no-retreat); the existing wider stop stands.
#   * ``rung_preserved``  — the level was withheld to keep the stop OUT of a planned 2nd entry's
#     fill zone (``rung_preserving_stop``).
#
# STAGE ATTRIBUTION (RUN-1, 2026-07-27). The tighten candidate passes through THREE stages —
# producer (trail / breakeven) -> noise floor -> rung cap — and the first cut let the later stages
# borrow the producer's vocabulary. A lone ``no_improvement`` therefore meant EITHER "the structure
# anchor never advanced past the recorded stop" (remedy: the trail's anchor / slack) OR "the anchor
# DID advance, and the noise-floor clamp pushed it back inside the recorded stop" (remedy: the floor
# itself) — two different fixes behind one string, and 27% of the live tighten census (6,573 of
# 24,668 decisions since the 07-26 F8 deploy) sat in it. The floor stage and the rung stage own
# their own codes, so every abstain names the stage that produced it:
#
#   * ``floor_no_improvement`` — the candidate cleared the earned-progress gate and was then CLAMPED
#     out of the noise band, and the clamped level no longer improves on ``current_stop``. The
#     BINDING constraint is the fee/ATR floor, not the structure.
#   * ``floor_unusable``       — the floor stage could not measure at all: an unusable mark (no
#     reference to measure a distance from) or a degenerate clamped level. A DATA defect, split from
#     ``no_anchor`` for the same reason ``peak_unavailable`` was split from ``below_proof``: the
#     producer's ``no_anchor`` is a normal, self-resolving market state, this never resolves itself.
#   * ``rung_cap_unavailable`` — a 2nd entry is in play but the cap could not be PROVEN: no usable
#     invalidation price (or a degenerate capped level), so the raise cannot be shown to clear the
#     fill zone and is withheld. Distinct from ``rung_preserved`` (the cap was computed and the stop
#     is already saturated at it — the intended policy hold, which resolves when the rung fills or
#     retires).
STOP_CANDIDATE_ACCEPTED = "accepted"
STOP_ABSTAIN_BELOW_PROOF = "below_proof"
STOP_ABSTAIN_PEAK_UNAVAILABLE = "peak_unavailable"
STOP_ABSTAIN_NO_ANCHOR = "no_anchor"
STOP_ABSTAIN_NO_IMPROVEMENT = "no_improvement"
STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT = "floor_no_improvement"
STOP_ABSTAIN_FLOOR_UNUSABLE = "floor_unusable"
STOP_ABSTAIN_RUNG_PRESERVED = "rung_preserved"
STOP_ABSTAIN_RUNG_CAP_UNAVAILABLE = "rung_cap_unavailable"

# Float-representation equivalence for stop-vs-line comparisons (``stop_at_or_beyond``). The net-BE
# line is RECOMPUTED per tick from ``entry x (1 +- fee)`` and the stop it produced makes a round trip
# through the effect store (float -> text -> float), so the two can differ in the last ulp. An exact
# ``>=`` then reads "not yet at breakeven" for a stop that IS the line, and the lane proposes the
# same level forever (cancel + re-arm churn on every tick). At crypto prices (1e2..1e5) this band is
# 1e-7..1e-4 — orders of magnitude BELOW any venue tick size, so it can never absorb a real one-tick
# gap; it only makes "the same price" compare equal. (A tick-size-aware equivalence would need the
# symbol filter and is a separate concern.)
_STOP_EQUIVALENCE_REL_TOL = 1e-9


@dataclass(frozen=True)
class StopCandidateOutcome:
    """A stop-candidate producer's result plus the reason it resolved that way.

    ``stop is None`` is never silent: ``reason`` is one of the ``STOP_ABSTAIN_*`` codes above. A
    present ``stop`` always carries ``STOP_CANDIDATE_ACCEPTED``. The plain ``Optional[float]``
    functions below are thin ``.stop`` wrappers over these, so the two can never disagree.
    """

    stop: Optional[float]
    reason: str

    def __post_init__(self) -> None:
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("reason must be a non-empty string")
        if self.stop is not None and self.reason != STOP_CANDIDATE_ACCEPTED:
            raise ValueError("a present stop must carry the accepted reason")
        if self.stop is None and self.reason == STOP_CANDIDATE_ACCEPTED:
            raise ValueError("an absent stop must carry an abstain reason")


@dataclass(frozen=True)
class PayoffConfig:
    """Validated, replayable payoff tuning (LevelConfig pattern). All bounds are checked
    at construction so a malformed config fails closed rather than distorting a stop."""

    atr_period: int = 14
    swing_pivot_k: int = 2
    trail_atr_buffer_mult: float = 0.5
    conviction_buffer_min: float = 0.6
    conviction_buffer_max: float = 1.4
    # S2 (2026-07-24) winner-runner slack: multiplies the trail's ATR noise buffer when the caller
    # sees a CONFIRMED live runner (TREND_ALIVE / HEALTHY_PULLBACK on a position past ``min_proven_r``).
    # >1 loosens the ratchet so a live winner is not choked by the micro-swing-tight trail on a normal
    # pullback (live missed_runner left up to +1.27R). 1.0 = pre-S2 (byte-identical). Paper-tunable knob.
    trail_runner_slack: float = 1.5
    # STRONG-trend runner slack (2026-07-25 missed_runner fix): the WIDE tier used only when the caller
    # sees a proven runner in a TREND regime with continuation structure intact (barrier room ahead) —
    # the "School A" trend-following doctrine (wider trail in a strong trend, tighten as it weakens /
    # structure breaks). This is the pullback-survival room the binary 1.0/1.5 lacked: live BNBUSDT short
    # rode +0.59R, the 1.5-slack trail cut it on a 0.26R pullback, then price ran +2.24R (captured ~10%).
    # 3.0 = the chandelier/supertrend literature default (ATRx3); anchored on our nearer micro-swing it
    # yields ~0.9-2.1xATR of buffer (vs 0.5-1.05x at 1.5). A forward-reweight (09 IC) paper-tune target,
    # NOT a turnkey crypto number (0-A). Giveback is BOUNDED-BUT-NOT-HARD-CAPPED (3렌즈 정정, §3-N): once a
    # runner gives back >0.5R the EXHAUSTION_GIVEBACK short-circuit switches the slack tier to 1.0 (starts
    # RE-tightening), so the wide tier only applies while the runner is NOT yet handing back its peak — but
    # the REALIZED peak-to-exit giveback is ~0.5R PLUS the still-standing wide buffer (the re-tighten only
    # ratchets on an improving structure anchor; the no-retreat CAS never yanks the stop in), so the wide
    # tier's realized-giveback distribution MUST be measured on paper, not assumed capped at 0.5R. Must be
    # >= trail_runner_slack (never tighter than the mid tier).
    trail_runner_slack_strong: float = 3.0
    # Grace before the break-even stop may arm, declared as **time** and counted in MANAGE-tick bars
    # (U9-c: 540s = 9분 = 구 3봉 @M3 — 값 불변, 단위만 정직해졌다). S2 role demotion (same contract as
    # ``min_proven_r`` below): a chartered position converts those bars into its own thesis timeframe
    # (``manage/charter.effective_min_bars``); this stays the BOOK FALLBACK and the value the
    # conversion starts from. 봉 수는 :attr:`min_bars_before_breakeven` 가 관리 TF 로 파생한다.
    min_seconds_before_breakeven: int = 9 * 60
    # -- protective noise floor (2026-07-22 실사고) -------------------------------
    # A stop closer to the mark than the market's own noise is not protection: it is a
    # coin-flip exit that pays full fees. Live proof (BTCUSDT 01:09): the entry stop was
    # -1.027%, the trail crushed it to -0.032% within minutes -- INSIDE the 0.08% round-trip
    # fee -- and the position died at -0.04R with gross P&L POSITIVE and net negative.
    # Two independent floors, whichever binds harder:
    #   * cost: stop distance must be >= ``min_stop_fee_mult`` x round-trip COST. The MULTIPLE is the
    #     06 entry gate's invariant (``RiskLimits.max_entry_cost_r`` 0.33 -> ``1/0.33``, not a rounded
    #     3.0; at 3.0 this floor would admit a stop the entry gate itself rejects -- 2-lens review
    #     finding #8). The QUANTITY it multiplies is NOT the same, and deliberately so (FEE-1,
    #     2026-07-26): 06 prices the FEE (0.0010 -> 0.3030% minimum stop), this floor prices the
    #     COST (fees + latency, 0.0012 -> 0.3636%), so the floor lands ~20% wider than the entry
    #     gate's threshold and this is NOT an equivalence. The asymmetry is the point: a stop is the
    #     leg that actually gets hit and pays the full exit, so it must clear what leaving really
    #     costs, whereas 06 owns the fee/stop ratio and leaves the execution tail to 04 feasibility.
    #     A stop that cannot pay for its own exit is not a stop.
    #   * volatility: >= ``min_stop_atr_mult`` x ATR, set to the SAME 0.5x the structure trail
    #     already uses for its own noise buffer (``trail_atr_buffer_mult``). Measuring that buffer
    #     from the MARK rather than from the anchor is the point: survivability is about distance
    #     from current price, not from whatever level justified the stop. Keeping the two multiples
    #     equal means the floor never overrides a legitimately anchored trail -- it only catches a
    #     stop that ended up closer to price than the trail's own buffer would ever place it.
    # The floor doubles as the condition-based grace 대표님 asked for (2026-07-21): a candidate
    # inside the floor is clamped, then fails no-retreat against the wide entry stop and abstains,
    # so the stop stays wide until price genuinely moves in favour. No timer involved.
    min_stop_atr_mult: float = 0.5
    min_stop_fee_mult: float = 1.0 / 0.33
    # Round-trip taker FEE only (= app.fees.DEFAULT_TAKER_FEE_RATE 0.0005 x 2 sides).
    # WHAT ACTUALLY READS THIS (FEE-1 정정 — 이전 서술 "06 게이트와 비교용"은 소비처가 아니었다):
    # no stop/BE producer consumes it. Its two live roles are (a) the VALIDATOR floor for
    # ``round_trip_cost_fraction`` (cost may never be below the fee — latency is non-negative) and
    # (b) the degenerate fallback of :meth:`round_trip_cost` when no latency assumption was injected.
    # The 06 gate reads its OWN ``RiskLimits.round_trip_fee_fraction``; both are fed from the same
    # ``app.fees`` resolve in the composition root, which is what keeps them equal — not this field.
    round_trip_fee_fraction: float = 0.0010
    # Round-trip total execution COST (fees + the deterministic latency slippage the shadow fill
    # charges on BOTH legs — ``app.fees.resolve_round_trip_cost_fraction``). ``None`` = no latency
    # assumption was injected, so cost degenerates to the fee (see :meth:`round_trip_cost`); the
    # composition root ALWAYS injects the real value, and a bootstrap test locks that it exceeds the
    # fee. Consumed by exactly the two places that must clear what leaving actually costs — the
    # net-BE line and the protective-stop noise floor — while the target/ladder/entry-gate
    # economics stay on the FEE (execution tail is 04 feasibility's; no double count).
    round_trip_cost_fraction: Optional[float] = None
    # How much PEAK favourable excursion (in R) a position must have shown before its stop is
    # allowed to advance at all. 0.5R is not a new number: it is the same ``proof_r`` the giveback
    # soft facts already use to mean "a PROVEN runner" (manage/lifecycle), so the trail becomes
    # available exactly when the rest of the system already considers the position proven — and
    # therefore can never block ``EXHAUSTION_GIVEBACK``, whose own firing precondition is
    # ``peak >= proof_r``. See ``noise_floored_stop``.
    #
    # S2 (2026-07-27) ROLE DEMOTION, not removal: a position that carries a management charter reads
    # its OWN ``charter.proof_r`` (this same number re-expressed in the units of the stop it was born
    # with — ``manage/charter.effective_proof_r``). This field is now the BOOK FALLBACK: the value a
    # legacy row / an un-migrated weapon / an uncomputable birth ATR uses, and the number the charter
    # normalizes FROM. It stays the single declared source of the constant.
    min_proven_r: float = 0.5
    # M1-1 (2026-09-03 라이브 실측 수술): the TRAIL's OWN earned-progress bar, split out of
    # ``min_proven_r``. MEASURED DEFECT: of 3,582 live manage decisions the single largest tighten
    # abstain was ``no_stop_candidate:below_proof`` (491), i.e. the runner stop could not advance at
    # all because the position had not yet shown 0.5R of peak — while the SAME 0.5R constant is what
    # authorizes a PYRAMID (``adds.pyramid_proof_r``) and a signal SCALE-OUT
    # (``signal_exit.min_scale_favorable_r``). Those two INCREASE risk or REALIZE it; this one only
    # ratchets a protective stop in the no-retreat direction. Holding a risk-REDUCING move to the
    # same evidence bar as a risk-INCREASING one is the defect: the cost of trailing too early is
    # bounded by the noise floor (the stop can never sit inside ``noise_floor_distance``, so an
    # early ratchet cannot become a coin-flip exit), whereas the cost of NOT trailing is the frozen
    # SL that produced 7 of 8 live losses as stop-outs at the ORIGINAL wide stop.
    #
    # 0.2R is the floor of the band the charter normalizer already treats as coherent
    # (``charter._PROOF_R_MIN`` = 0.25 for the DEFAULT family; the clamp band widens to include a
    # dialled book value, so 0.2 stays this consumer's own number rather than crossing the default
    # family's guard). It is a paper-tunable prior (09 IC forward-reweight), NOT a measured optimum.
    # ``pyramid_proof_r`` / ``min_scale_favorable_r`` deliberately STAY at 0.5.
    trail_proof_r: float = 0.2
    tp1_scaleout_base: float = 0.5
    tp1_scaleout_min: float = 0.3
    tp1_scaleout_max: float = 0.7

    def __post_init__(self) -> None:
        # atr_period must satisfy the wilder_atr organ contract (>= 2) so the config can
        # never accept a value the organ rejects at runtime.
        if isinstance(self.atr_period, bool) or not isinstance(self.atr_period, int) or self.atr_period < 2:
            raise ValueError("atr_period must be an integer of at least two")
        for name in ("swing_pivot_k", "min_seconds_before_breakeven"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be an integer of at least one")
        # 파생 봉 수가 0 이면 "유예 없음"이 조용히 생긴다 — 초 선언이 관리 cadence 보다 짧다는
        # 뜻이므로 크게 거절한다(§3-O② 조용한 폴백 금지).
        if bars_in(self.min_seconds_before_breakeven, MANAGE_TIMEFRAME) < 1:
            raise ValueError(
                "min_seconds_before_breakeven must cover at least one manage-tick bar"
            )
        # bool is an int subclass -> reject it explicitly on every float field so True
        # cannot leak through the isfinite/positivity checks as 1.0.
        for name in (
            "trail_atr_buffer_mult",
            "conviction_buffer_min",
            "conviction_buffer_max",
            "trail_runner_slack",
            "trail_runner_slack_strong",
            "min_stop_atr_mult",
            "min_proven_r",
            "trail_proof_r",
            "min_stop_fee_mult",
            "round_trip_fee_fraction",
        ):
            value = getattr(self, name)
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or value <= 0
            ):
                raise ValueError(f"{name} must be finite and positive")
        if self.conviction_buffer_min >= self.conviction_buffer_max:
            raise ValueError("conviction_buffer_min must be below conviction_buffer_max")
        # A runner slack below 1.0 would TIGHTEN a confirmed winner's trail — the exact opposite of
        # S2's intent — so reject it; 1.0 disables the slack (byte-identical), >1.0 loosens.
        if self.trail_runner_slack < 1.0:
            raise ValueError("trail_runner_slack must be >= 1.0 (below 1 would tighten winners)")
        # The strong tier must never be TIGHTER than the mid tier — the trend dial only ever widens.
        if self.trail_runner_slack_strong < self.trail_runner_slack:
            raise ValueError("trail_runner_slack_strong must be >= trail_runner_slack")
        # M1-1 ordering invariant: the protective trail may arm EARLIER than the shared proof bar,
        # never LATER. A ``trail_proof_r`` above ``min_proven_r`` would let a pyramid ADD fire on a
        # position whose own runner stop is still frozen — the exact inversion ``adds`` documents as
        # the S1 it must not create (a risk INCREASE authorized while risk REDUCTION is still barred).
        if self.trail_proof_r > self.min_proven_r:
            raise ValueError("trail_proof_r must not exceed min_proven_r")

        for name in ("tp1_scaleout_base", "tp1_scaleout_min", "tp1_scaleout_max"):
            value = getattr(self, name)
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError(f"{name} must be finite")
        if not (
            0 < self.tp1_scaleout_min
            <= self.tp1_scaleout_base
            <= self.tp1_scaleout_max
            < 1
        ):
            raise ValueError("tp1 scaleout must satisfy 0 < min <= base <= max < 1")
        if self.round_trip_cost_fraction is not None:
            cost = self.round_trip_cost_fraction
            if (
                isinstance(cost, bool)
                or not isinstance(cost, (int, float))
                or not math.isfinite(cost)
                or not 0 < cost < 1
            ):
                raise ValueError("round_trip_cost_fraction must be finite and in (0, 1)")
            # Cost is fees PLUS a non-negative latency slippage, so a cost BELOW the fee is not a
            # tuning choice — it is a mis-wire that would price the exit cheaper than the fee alone.
            if cost < self.round_trip_fee_fraction:
                raise ValueError(
                    "round_trip_cost_fraction must be >= round_trip_fee_fraction"
                )

    @property
    def min_bars_before_breakeven(self) -> int:
        """BE 유예를 관리 cadence 의 봉 수로 읽은 값 — 선언(초)에서 **파생**된다.

        소비자(``bars_held`` 비교, charter book)는 봉으로 세므로 이 판독을 그대로 쓰고, 그 봉 수가
        어느 시간을 뜻하는지는 선언 하나(:attr:`min_seconds_before_breakeven`)가 소유한다.
        """
        return bars_in(self.min_seconds_before_breakeven, MANAGE_TIMEFRAME)

    @classmethod
    def from_tuning(
        cls,
        tuning: Optional[Mapping[str, float]],
        *,
        round_trip_fee_fraction: Optional[float] = None,
        round_trip_cost_fraction: Optional[float] = None,
        min_stop_fee_mult: Optional[float] = None,
    ) -> "PayoffConfig":
        """Build from the runtime ``numeric_tuning`` dials + the composition root's fee co-injection.

        Two DISTINCT input classes, deliberately separated:

          * the three keyword arguments are the FEE-DERIVED economics the composition root resolves
            from ONE ``app.fees`` source (fee, fee+latency cost, the 06 ``max_entry_cost_r`` inverse).
            They are NOT operator dials — moving them independently of the fee SSOT is exactly the
            dual-pricing bug the co-injection exists to prevent. ``None`` keeps the dataclass default.
          * the tuning mapping supplies the six registered manage dials: the trail's ATR noise
            buffer, its two runner slack tiers, its own earned-progress bar, the bars-before-breakeven
            gate, and the TP1 scale-out base fraction. Every unset dial keeps its default.

        ``atr_period`` / ``swing_pivot_k`` / the conviction buffer span / ``min_proven_r`` stay fixed:
        the first two are indicator-organ periods shared with observe, and ``min_proven_r`` is the
        proof SSOT (``lifecycle._DEFAULT_PROOF_R``) that ``adds`` and ``signal_exit`` also read — a
        dial there would fork one constant into three (§7-6). ``trail_proof_r`` IS dialled precisely
        because it is NOT that shared constant: it is the trail lane's own risk-REDUCING bar (M1-1),
        and the ``__post_init__`` ordering invariant keeps it at or below the shared one.

        The __post_init__ invariants still bind (slack tiers ordered and >= 1.0, TP1
        ``min <= base <= max``, cost >= fee), so an out-of-family dial fails at boot loudly.
        """
        base = cls()
        d = dict(tuning) if tuning else {}
        return cls(
            trail_atr_buffer_mult=float(
                d.get(TRAIL_ATR_BUFFER_MULT_KEY, base.trail_atr_buffer_mult)
            ),
            trail_runner_slack=float(
                d.get(TRAIL_RUNNER_SLACK_KEY, base.trail_runner_slack)
            ),
            trail_runner_slack_strong=float(
                d.get(TRAIL_RUNNER_SLACK_STRONG_KEY, base.trail_runner_slack_strong)
            ),
            # The dial arrives as a float (one numeric registry); the field is an int the
            # dataclass validates as >= 1, so a fractional dial truncates deterministically here
            # rather than raising a type error deep in a bar comparison.
            min_seconds_before_breakeven=int(
                d.get(MIN_SECONDS_BEFORE_BREAKEVEN_KEY, base.min_seconds_before_breakeven)
            ),
            tp1_scaleout_base=float(
                d.get(TP1_SCALEOUT_BASE_KEY, base.tp1_scaleout_base)
            ),
            trail_proof_r=float(d.get(TRAIL_PROOF_R_KEY, base.trail_proof_r)),
            min_stop_fee_mult=(
                base.min_stop_fee_mult if min_stop_fee_mult is None else float(min_stop_fee_mult)
            ),
            round_trip_fee_fraction=(
                base.round_trip_fee_fraction
                if round_trip_fee_fraction is None
                else float(round_trip_fee_fraction)
            ),
            round_trip_cost_fraction=(
                None if round_trip_cost_fraction is None else float(round_trip_cost_fraction)
            ),
        )

    def round_trip_cost(self) -> float:
        """The round-trip cost a position must clear to leave: fees + latency, else fees alone.

        One accessor so the two cost consumers (net-BE line, stop noise floor) can never read the
        fee where they mean the cost. ``None`` means the composition root injected no latency
        assumption (pure unit assembly), and the honest fallback is then the fee — never zero.
        """
        return (
            self.round_trip_fee_fraction
            if self.round_trip_cost_fraction is None
            else self.round_trip_cost_fraction
        )


def _clamp_unit(delta: float) -> float:
    return -1.0 if delta < -1.0 else 1.0 if delta > 1.0 else delta


def _conviction_scale(delta: float, config: PayoffConfig) -> float:
    """Map ``delta ∈ [-1, +1]`` linearly onto ``[buffer_min, buffer_max]``: ``delta=+1``
    (strong support) -> widest buffer so a winner runs; ``delta=-1`` -> tightest."""
    unit = _clamp_unit(delta)
    span = config.conviction_buffer_max - config.conviction_buffer_min
    return config.conviction_buffer_min + (unit + 1.0) / 2.0 * span


def _latest_swing_anchor(
    pivots: Sequence[tuple[int, float]], *, below: Optional[float], above: Optional[float]
) -> Optional[float]:
    """Most recent confirmed pivot on the protective side of ``mark`` (scan newest first)."""
    for _index, price in reversed(pivots):
        if below is not None and price < below:
            return price
        if above is not None and price > above:
            return price
    return None


def _structure_proven_breakeven(
    side: Side,
    candidate: float,
    anchor: float,
    entry_price: float,
    config: PayoffConfig,
) -> float:
    """Raise a trail candidate to the net-BE line when the ANCHOR itself already clears it (U15).

    THE DEFECT (2026-09-14 원장 추적, 섀도우 09-06~13). The trail's noise buffer is denominated in
    ATR while the thing it is supposed to lock is denominated in the position's own risk unit R
    (= its birth stop distance). The two only coincide at the Turtle anchor ``kappa = S/ATR = 2``;
    the LIVE book measures ``kappa`` median **1.33** (p25 0.95), so the buffer — up to
    ``0.5 x 1.4 x 3.0 = 2.1 ATR`` at the strong-runner tier — is routinely WIDER than the entire
    risk the position was sized for. ``anchor - buffer`` then lands BELOW the entry even when the
    structure that justified it sits comfortably in profit, so the ratchet climbed all night and
    never once crossed break-even: of the 18 measured give-back losers (MFE >= 0.5R, closed
    negative) only 2 could reach the net-BE line by arithmetic, and 16 could not (U15 audit §2).

    THE RULE (trader, not a dial): *if the market has built a confirmed structure beyond my
    break-even, my stop is at break-even at worst.* The buffer's job is to keep the stop off the
    ANCHOR by a noise margin; it has no business pushing a stop that structure already certifies as
    risk-free back onto the loss side. So when ``anchor`` is at or beyond
    :func:`net_breakeven_price`, the candidate is floored AT that line — never past it, never past
    the anchor, and only in the protective direction.

    IT CANNOT LOOSEN ANYTHING. For a LONG the result is ``max(candidate, net_BE) >= candidate``
    (higher stop = tighter); SHORT mirrors. The caller's no-retreat compare, the noise floor, the
    rung cap and the ``apply_stop_update`` CAS all still run downstream unchanged — this only
    changes which level is PROPOSED, never which gate accepts it. It also cannot fire early: an
    anchor beyond net-BE requires a confirmed swing pivot / VPVR major already in profit, and the
    earned-progress gate (``noise_floored_stop_outcome``, peak >= ``trail_proof_r``) still applies.

    ZERO NEW CONSTANTS: the line is the existing ``net_breakeven_price`` SSOT that
    ``breakeven_stop_outcome`` and ``soft_facts._already_breakeven`` already share.
    """
    if not (math.isfinite(candidate) and math.isfinite(anchor)):
        return candidate
    net_be = net_breakeven_price(side, entry_price, config)
    if not math.isfinite(net_be):
        return candidate
    if side is Side.LONG:
        # The anchor must itself be at/beyond the line — a structure still below break-even
        # certifies nothing, so the plain buffered candidate stands.
        if anchor < net_be:
            return candidate
        return max(candidate, net_be)
    if side is Side.SHORT:
        if anchor > net_be:
            return candidate
        return min(candidate, net_be)
    return candidate


def runner_trail_stop(
    frame: ManageFrame,
    book: LevelBook,
    candles: Sequence[CandleBar],
    conviction: Conviction,
    config: PayoffConfig,
    *,
    runner_slack_mult: float = 1.0,
) -> Optional[float]:
    """The structure-anchored trail candidate only (see :func:`runner_trail_stop_outcome`)."""
    return runner_trail_stop_outcome(
        frame, book, candles, conviction, config, runner_slack_mult=runner_slack_mult
    ).stop


def runner_trail_stop_outcome(
    frame: ManageFrame,
    book: LevelBook,
    candles: Sequence[CandleBar],
    conviction: Conviction,
    config: PayoffConfig,
    *,
    runner_slack_mult: float = 1.0,
) -> StopCandidateOutcome:
    """Structure-anchored volatility trail candidate, or an attributed abstain.

    ``runner_slack_mult`` (S2, 2026-07-24) widens the ATR noise buffer for a CONFIRMED live
    runner: when the caller sees TREND_ALIVE / HEALTHY_PULLBACK on a proven position it passes
    ``config.trail_runner_slack`` (>1), so each tighten proposes a LOOSER candidate and the
    no-retreat ratchet climbs more gently — a normal pullback in a live trend no longer tags the
    micro-swing-tight stop (live exit_reviews: missed_runner left up to +1.27R on the table). The
    default 1.0 is byte-identical to the pre-S2 trail. It only ever LOOSENS the profit trail, never
    the protective floor: ``noise_floored_stop`` still clamps out of the fee/ATR band, and the
    mechanical resting stop (a separate lane) remains the hard backstop.

    Anchor rule (deliberate, not a heuristic): the anchor is the **tightest protective
    structure** among two evidence sources — the latest confirmed swing pivot on the
    protective side (freshest structure) and the nearest VPVR *major* level (strongest
    volume acceptance, HVN/POC only). For a LONG the anchor is the ``max`` of the two
    (highest support below mark); for a SHORT the ``min`` (lowest resistance above mark).
    ATR then sizes a noise buffer *inside* that anchor, scaled continuously by soft
    conviction. There is no ATR-only path.

    The nearest support/resistance is filtered to major kinds via the ``kinds`` query
    argument, so a nearer *minor* structure never hides a valid major behind it (the
    trail looks past the minor to the nearest major). A deep, stale swing (e.g. a
    lower-low from a broken structure) cannot loosen the stop: the ``max``/``min``
    selection keeps the tighter major, and no-retreat blocks any backward move. Deciding
    that the *thesis* is broken is the classifier's job (STRUCTURAL_INVALIDATION), not
    the trail's.

    Closed-bar contract: ``candles`` must be sliced to confirmed bars (coherent
    watermark) — ATR reads the last bar and swing pivots repaint on unclosed bars.

    Abstains (``no_anchor``) when the position is flat, the level book is unusable, ATR is
    uncomputable, or no structural anchor exists on the protective side. Only proposes a stop that
    improves on ``current_stop`` in the no-retreat direction (else ``no_improvement``).
    """
    position = frame.position
    if position.open_quantity <= 0:
        return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
    if book.quality is LevelBookQuality.UNUSABLE:
        return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
    atr = wilder_atr(candles, config.atr_period)
    if atr is None:
        return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
    # Boundary guard (2-lens review): the slack only ever LOOSENS. A caller-supplied value below 1.0
    # would TIGHTEN a winner's trail — the opposite of intent — so neutralize it to 1.0 (no slack)
    # here too, not only in the config validator. A non-finite slack folds into the isfinite candidate
    # guard below.
    if not (runner_slack_mult >= 1.0):
        runner_slack_mult = 1.0

    mark = frame.mark_price
    side = position.side
    current_stop = position.current_stop
    buffer = (
        atr
        * config.trail_atr_buffer_mult
        * _conviction_scale(conviction.delta, config)
        * runner_slack_mult
    )

    if side is Side.LONG:
        anchors = []
        swing = _latest_swing_anchor(
            confirmed_swing_lows(candles, config.swing_pivot_k), below=mark, above=None
        )
        if swing is not None:
            anchors.append(swing)
        support = nearest_support(
            book, mark, kinds=_MAJOR_ANCHOR_KINDS, min_timeframe=STRUCTURAL_MIN_TIMEFRAME
        )
        if support is not None:
            anchors.append(support.lo)  # band lower bound = conservative anchor
        # S6 (⑧-3 판정 — 설계 전제의 코드 반증): "돌파당한 레벨을 앵커로 선택하는 생산자가 없다"는
        # ⑧-3의 전제는 거짓이다. ``build_level_book``은 role을 빌드시점 mark 대비 위치로 배정하므로
        # (levels/book.py: ``SUPPORT if node.price < mark``), 돌파당한 구저항은 다음 북 빌드에서
        # 이미 SUPPORT로 role-flip되어 바로 위의 ``nearest_support``가 앵커로 공급한다 — 구조
        # 재탈환의 트레일 소비는 추가 생산자 없이 이 positional-role 계약이 담당한다(safety REFUTE
        # F1이 dead-code 1차안을 잡아냄; 리테스트 트리거 쪽만 신규가 필요했고 그것은
        # ``barrier_facts.pyramid_structure_reads``의 2-닫힌봉 형상이 담당한다).
        if not anchors:
            # no ATR-only fallback (anti-idea)
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
        anchor = max(anchors)
        candidate = _structure_proven_breakeven(
            Side.LONG, anchor - buffer, anchor, position.entry_price, config
        )
        if not (math.isfinite(candidate) and 0 < candidate < mark):
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
        if current_stop is not None and candidate <= current_stop:
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_IMPROVEMENT)
        return StopCandidateOutcome(candidate, STOP_CANDIDATE_ACCEPTED)

    if side is Side.SHORT:
        anchors = []
        swing = _latest_swing_anchor(
            confirmed_swing_highs(candles, config.swing_pivot_k), below=None, above=mark
        )
        if swing is not None:
            anchors.append(swing)
        resistance = nearest_resistance(
            book, mark, kinds=_MAJOR_ANCHOR_KINDS, min_timeframe=STRUCTURAL_MIN_TIMEFRAME
        )
        if resistance is not None:
            anchors.append(resistance.hi)  # band upper bound = conservative anchor
        # S6 SHORT mirror: 구지지=신저항 역시 positional role이 이미 resistance로 공급(위 주석).
        if not anchors:
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
        anchor = min(anchors)
        candidate = _structure_proven_breakeven(
            Side.SHORT, anchor + buffer, anchor, position.entry_price, config
        )
        if not (math.isfinite(candidate) and candidate > mark):
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
        if current_stop is not None and candidate >= current_stop:
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_IMPROVEMENT)
        return StopCandidateOutcome(candidate, STOP_CANDIDATE_ACCEPTED)

    return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)


def noise_floor_distance(
    mark: float, candles: Sequence[CandleBar], config: PayoffConfig
) -> Optional[float]:
    """The minimum survivable stop distance from ``mark``, or ``None`` if ATR is uncomputable.

    ``max`` of the cost floor and the volatility floor — a stop must clear BOTH to be protection
    rather than a fee-paying coin flip. See ``PayoffConfig`` for the derivation of each.

    The cost half prices the FULL round trip (``PayoffConfig.round_trip_cost``: fees + the latency
    slippage the shadow fill charges on both legs), not fees alone — a stop that covers the fee but
    not the slippage still exits at a deterministic loss, which is the exact failure this floor
    exists to forbid.

    The COST floor is always computable (it needs only the mark), so it is the load-bearing minimum
    and the incident (a fee violation) is caught even when candles are missing. The ATR floor is an
    ADDITIVE bonus: present when ATR is computable, silently zero otherwise. This is deliberately
    NOT fail-closed on a missing ATR — freezing all stop tightening on a transient candle gap would
    itself be a denial of protection; the fee floor still holds the line. Returns ``None`` only when
    the mark itself is unusable (there is then no reference to measure any distance from).
    """
    halves = _noise_floor_halves(mark, candles, config)
    if halves is None:
        return None
    return max(halves)


def _noise_floor_halves(
    mark: float, candles: Sequence[CandleBar], config: PayoffConfig
) -> Optional[tuple[float, float]]:
    """``(cost_floor, atr_floor)`` — the two halves :func:`noise_floor_distance` maxes over.

    Split out so the ONE consumer that must distinguish them (:func:`noise_floored_stop_outcome`,
    which lifts the COST half above the net-BE line) can, while every other consumer keeps reading
    the combined value through :func:`noise_floor_distance` — byte-identical (``charter.floor_r``,
    ``levels/query``, :func:`scaling_cap_active`). ``atr_floor`` is ``0.0`` when ATR is uncomputable
    (the documented additive-bonus degradation), ``None`` only when the mark itself is unusable.
    """
    if not math.isfinite(mark) or mark <= 0:
        return None
    cost_floor = mark * config.round_trip_cost() * config.min_stop_fee_mult
    atr = wilder_atr(candles, config.atr_period)
    atr_floor = atr * config.min_stop_atr_mult if atr is not None else 0.0
    return cost_floor, atr_floor


def noise_floored_stop(
    frame: ManageFrame,
    candles: Sequence[CandleBar],
    config: PayoffConfig,
    candidate: Optional[float],
    peak_favorable_r: Optional[float],
) -> Optional[float]:
    """The floored stop only (see :func:`noise_floored_stop_outcome`)."""
    return noise_floored_stop_outcome(
        frame, candles, config, candidate, peak_favorable_r
    ).stop


def noise_floored_stop_outcome(
    frame: ManageFrame,
    candles: Sequence[CandleBar],
    config: PayoffConfig,
    candidate: Optional[float],
    peak_favorable_r: Optional[float],
) -> StopCandidateOutcome:
    """Clamp a tighten candidate out of the noise band, or abstain with a reason.

    THE INVARIANT (2026-07-22): no protective stop may sit closer to the mark than
    :func:`noise_floor_distance`. A candidate inside the band is pushed back OUT to the floor —
    never accepted as-is — and then re-checked against no-retreat: if the floored stop no longer
    improves on ``current_stop`` we return ``None`` (abstain, keep the existing wider stop) rather
    than loosening it. Loosening is impossible by construction, so this can only ever make the bot
    hold a stop it already had.

    A missing ATR does NOT block the tighten: ``noise_floor_distance`` degrades to the fee floor
    (always computable), which is the load-bearing half. Only an unusable MARK -- no reference to
    measure any distance from -- abstains.

    U15 (2026-09-14) REFINES HOW FAR THE COST HALF MAY PUSH, not the invariant. A stop at or beyond
    the net-BE line pays for its own exit by construction, so the COST half -- whose whole charter is
    "a stop that cannot pay for its own exit is not a stop" -- may no longer push such a candidate
    back onto the loss side. The relaxation reaches the break-even line and STOPS there, and the
    VOLATILITY half is re-applied on top so the stop can never end up inside the market's own noise;
    below that line the full floor binds exactly as before. See :func:`_self_financing_floored_stop`
    for the measured defect this repairs (the cost half alone is a median 1.04R on the live book,
    which made break-even unreachable for 16 of 18 measured give-back losers).

    Every abstain that originates HERE names this stage (``floor_*`` / ``below_proof`` /
    ``peak_unavailable``), so it can never be read as the producer's own ``no_anchor`` /
    ``no_improvement`` — see the stage-attribution note in the vocabulary block above.
    """
    if candidate is None:
        # Nothing to floor: the producer upstream already abstained (its own reason is the
        # attribution). Reported as ``no_anchor`` so this function is total. Unreachable from the
        # tighten lane (``service._tighten_stop_candidate`` returns the producer's reason before
        # calling this), so it never competes with the producer's own code in the census.
        return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
    position = frame.position
    mark = frame.mark_price
    halves = _noise_floor_halves(mark, candles, config)
    if halves is None:
        return StopCandidateOutcome(None, STOP_ABSTAIN_FLOOR_UNUSABLE)
    cost_floor, atr_floor = halves
    current_stop = position.current_stop

    # THE EARNED-PROGRESS GATE (the condition-based grace, 대표님 2026-07-21). The clamp alone is
    # not enough: it would still let the first tick jump a 1% entry stop straight to the 0.24% floor
    # while the position has barely moved. A stop may only advance once the position has actually
    # earned it. Until then the wide entry stop stands untouched, so a position is never strangled
    # while its thesis is still merely young. In the 01:09 live case BTC peaked at ~0.03R, far short
    # of the requirement, so nothing would have tightened — the wide stop would have stood.
    #
    # KEYED ON THE PEAK (``max_favorable_r``), NOT CURRENT PROGRESS. This is the correction from the
    # 2-lens review of the first cut, which gated on ``mark - entry`` and thereby VOIDED
    # ``EXHAUSTION_GIVEBACK`` — the situation that fires precisely when a proven runner has given
    # back from its peak, i.e. exactly when current progress is low or negative. Gating on current
    # progress would have blocked the one trail designed to lock in a fading winner. The honest
    # question is "has this position EVER proven itself?", and once the answer is yes the trail must
    # be allowed to protect, most of all while price is falling back. Because the peak arrives in R
    # (risk-normalized), the requirement is also style-invariant: the first cut's price-fraction
    # threshold silently meant 0.48R for a day stop but 0.96R for a scalp.
    #
    # An UNEVALUABLE peak (None / non-finite) abstains rather than tightening: the same
    # 결측=발화없음 discipline the giveback soft facts already use for a missing peak.
    if peak_favorable_r is None or not math.isfinite(peak_favorable_r):
        # UNMEASURABLE, not "too young" (S3 census split): the R denominator is missing, so this
        # position's stop can never advance until the data defect is fixed — a state that must not
        # hide inside the benign, self-resolving ``below_proof`` bucket.
        return StopCandidateOutcome(None, STOP_ABSTAIN_PEAK_UNAVAILABLE)
    # S2: the proof bar is the POSITION's (its charter), not the runtime's. "0.5R of proof" means "one
    # ATR of proof" only for a 2-ATR stop; on the measured 71% policy-floor cohort it is 0.15-0.4 ATR,
    # i.e. noise certified as evidence. No charter (legacy row) -> the book constant, unchanged.
    #
    # M1-1 (2026-09-03): the book value this normalizes is the TRAIL's own ``trail_proof_r``, not the
    # shared ``min_proven_r``. Every caller of this function is a risk-REDUCING stop move (the runner
    # trail, the break-even move, and the BE residual armed alongside a partial), so the bar it must
    # clear is "has price moved enough that a floored stop is meaningful", not "has this position
    # earned the right to take MORE risk". The charter still normalizes it (``effective_proof_r``
    # converts the caller's OWN book value, which is exactly the contract that lets each consumer
    # keep its own number).
    if peak_favorable_r < effective_proof_r(position.charter, config.trail_proof_r):
        return StopCandidateOutcome(None, STOP_ABSTAIN_BELOW_PROOF)

    if position.side is Side.LONG:
        floored = _self_financing_floored_stop(
            Side.LONG, candidate, mark, cost_floor, atr_floor, position.entry_price, config
        )
        if not (math.isfinite(floored) and floored > 0):
            return StopCandidateOutcome(None, STOP_ABSTAIN_FLOOR_UNUSABLE)
        if current_stop is not None and floored <= current_stop:
            # The producer's level DID improve (it got this far); the CLAMP is what took it back
            # inside the recorded stop. Attributed to the floor, not to the structure.
            return StopCandidateOutcome(None, STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT)
        return StopCandidateOutcome(floored, STOP_CANDIDATE_ACCEPTED)

    if position.side is Side.SHORT:
        floored = _self_financing_floored_stop(
            Side.SHORT, candidate, mark, cost_floor, atr_floor, position.entry_price, config
        )
        if not math.isfinite(floored):
            return StopCandidateOutcome(None, STOP_ABSTAIN_FLOOR_UNUSABLE)
        if current_stop is not None and floored >= current_stop:
            return StopCandidateOutcome(None, STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT)
        return StopCandidateOutcome(floored, STOP_CANDIDATE_ACCEPTED)

    return StopCandidateOutcome(None, STOP_ABSTAIN_FLOOR_UNUSABLE)


def _self_financing_floored_stop(
    side: Side,
    candidate: float,
    mark: float,
    cost_floor: float,
    atr_floor: float,
    entry_price: float,
    config: PayoffConfig,
) -> float:
    """Clamp ``candidate`` out of the noise band — with the COST half lifted above net-BE (U15).

    WHY THE COST HALF IS MEASURED FROM THE WRONG REFERENCE. Its charter is *"a stop that cannot pay
    for its own exit is not a stop"* (``PayoffConfig``), and the 2026-07-22 incident that produced
    it was a stop crushed to **-0.032% OF ENTRY**, inside the 0.08% round trip — so the exit booked
    a loss with gross P&L positive. That is an ENTRY-relative property: whether the exit pays for
    itself depends on ``stop vs entry``, which is exactly what :func:`net_breakeven_price` solves.
    The floor instead measures ``mark - stop``, i.e. it charges the whole favourable excursion
    against the test, and so keeps binding long after the stop has become self-financing.

    THE COST OF THAT OVER-APPLICATION, MEASURED (U15 audit §2, shadow 09-06~13, n=79 entries): the
    cost half alone is ``round_trip_cost x (1/0.33) = 0.3636%`` of the mark, which on this book is
    a median **1.04 R** (p75 1.37R, max 2.34R) — 41 of 79 entries carry a cost floor WIDER THAN
    THEIR WHOLE RISK UNIT. Break-even was therefore unreachable below ~+1.3R of MFE, and of the 18
    give-back losers only 2 ever got there. ``floor_no_improvement`` was already the #1 live ratchet
    blocker (48%, ``manage/charter`` header), diagnosed there as census-only.

    THE RULE. A stop at or beyond the net-BE line pays for its own exit BY CONSTRUCTION — that is
    the definition of the line — so the cost half may not keep a self-financing stop below it. A
    stop that would still exit at a loss keeps the full floor, so the 07-22 incident stays
    prevented on the branch it actually lives on.

    THE RELAXATION REACHES THE BREAK-EVEN LINE AND STOPS THERE. It is deliberately NOT "drop the
    cost half and clamp on ATR alone": the measured defect is that BREAK-EVEN IS UNREACHABLE, not
    that a stop should be allowed to sit arbitrarily close to price. Dropping the half outright
    would let a thin ATR read glue the stop to the mark — the second half of the 07-22 lesson,
    locked by ``test_the_lower_trail_bar_never_glues_the_stop_to_the_mark``. So the cost half is
    lifted only as far as :func:`net_breakeven_price` and never one tick past it; banking anything
    ABOVE break-even remains the structure trail's job, judged under the full floor as before.

    SAFETY PROPERTIES. (1) Never loosens: the result is ``max(full_clamp, net_BE)`` (LONG) bounded
    by the ATR band, and ``full_clamp <= mark - atr_floor`` always, so the outcome is never farther
    from the mark than the full clamp — and the no-retreat CAS still governs downstream. (2) Never
    glued: the ATR band is applied on top, so the lock can never sit inside the market's own noise.
    (3) Never unprotected: taken only when a REAL ATR floor exists (``atr_floor > 0``); with ATR
    uncomputable the full floor stands (fail-safe). (4) Never a loss: taken only when the CANDIDATE
    itself is at/beyond break-even, so a stop that would still exit at a loss keeps the full floor
    — the 07-22 branch is untouched. (5) Never premature: the earned-progress gate upstream
    (peak >= ``trail_proof_r``) is untouched.
    """
    full = (
        min(candidate, mark - max(cost_floor, atr_floor))
        if side is Side.LONG
        else max(candidate, mark + max(cost_floor, atr_floor))
    )
    if not (atr_floor > 0 and math.isfinite(entry_price) and entry_price > 0):
        return full
    net_be = net_breakeven_price(side, entry_price, config)
    if not math.isfinite(net_be):
        return full
    # Only a candidate that is ITSELF at/beyond break-even may lift the cost half.
    if not stop_at_or_beyond(side, candidate, net_be):
        return full
    if side is Side.LONG:
        # Reach up to break-even, then re-apply the volatility band (never inside noise).
        return min(max(full, net_be), mark - atr_floor)
    return max(min(full, net_be), mark + atr_floor)


def scaling_cap_active(
    frame: ManageFrame,
    candles: Sequence[CandleBar],
    config: PayoffConfig,
    rung_planned: bool,
) -> bool:
    """Whether the stop must stay capped at the invalidation because a 2nd entry is in play.

    TWO phases, and the second is the one 대표님 flagged (2026-07-22: *"2차 체결하고나서 뭐 바로
    0.001퍼만에 손절나가지 않도록 잘해"*):

    1. **Rung still planned** — the pullback has not been bought yet; raising the stop into the
       pullback would stop the position out on the very dip it is waiting for.
    2. **Rung just filled and the enlarged position has not re-proved itself** — the dangerous phase.
       The position's R/MFE anchor stays pinned to the ORIGINAL entry order, so leg 1's high-water
       mark still reads as "proven" for a position that just doubled at a WORSE-for-now price. With
       the rung consumed the phase-1 cap disappears, and nothing else stops the trail from leaping
       from the invalidation up to just under the mark — i.e. to within a noise band of the price the
       2nd entry just filled at. One wiggle then takes out BOTH legs. Live geometry makes this
       concrete: add at 99 with the invalidation at 96, and the stop could jump 96 → ~98.8.

    So while the position is LARGER than it opened, the cap stays until the enlarged position is
    genuinely in profit at its NEW average entry by at least the noise floor — 대표님's own
    "안정적 수익권" test, measured against the average the 2nd entry created rather than against
    leg 1's stale peak. After that the normal breakeven/profit management resumes.

    Unknown ``initial_quantity`` (an older snapshot) is treated as "no add" so behaviour is unchanged.

    ``rung_planned`` MEANS "a rung is planned AND still live" (U15): the caller composes
    ``service._plan_has_ladder_rung`` with ``service._planned_rung_is_live``, so a plan the market has
    left behind stops capping the stop. This function's own contract is unchanged.
    """
    if rung_planned:
        return True
    position = frame.position
    initial = getattr(position, "initial_quantity", None)
    if initial is None or not math.isfinite(initial) or initial <= 0:
        return False
    # S5 (⑧-2, B1 잔여 S2 해소): ``open > initial`` alone missed the partial-then-add sequence — a
    # partial first shrinks open below initial, a later ADD refills it, and the enlarged-at-a-new-
    # average position sailed past this cap with only the noise floor as backstop. The durable
    # ``has_filled_add`` (filled_add_rung_ids non-empty, now filled for every scenario) closes it:
    # EITHER signal engages phase 2, and the SAME blended-average profit test below governs release.
    if position.open_quantity <= initial * (1.0 + 1e-9) and not getattr(
        position, "has_filled_add", False
    ):
        return False  # never added — normal management

    floor = noise_floor_distance(frame.mark_price, candles, config)
    if floor is None:
        return True  # cannot measure "safely in profit" → stay capped (fail-safe)
    average_entry = position.entry_price
    gain = (
        frame.mark_price - average_entry
        if position.side is Side.LONG
        else average_entry - frame.mark_price
    )
    return gain < floor


def rung_preserving_stop(
    side: Side,
    candidate: Optional[float],
    current_stop: Optional[float],
    rung_planned: bool,
    invalidation_price: Optional[float],
) -> Optional[float]:
    """The rung-capped stop only (see :func:`rung_preserving_stop_outcome`)."""
    return rung_preserving_stop_outcome(
        side, candidate, current_stop, rung_planned, invalidation_price
    ).stop


def rung_preserving_stop_outcome(
    side: Side,
    candidate: Optional[float],
    current_stop: Optional[float],
    rung_planned: bool,
    invalidation_price: Optional[float],
) -> StopCandidateOutcome:
    """Hold the stop OUT of the zone where a planned 2nd entry fills (대표님 2026-07-22).

    THE CONTRADICTION THIS RESOLVES. A ladder plans to buy a pullback into its rung, while profit
    protection wants to ratchet the stop up as soon as the position gains. Run together, the stop
    reaches the pullback first and the position is closed by its own stop on the very dip the plan was
    waiting to buy — so the 2nd entry can NEVER fill. The two features silently cancelled each other,
    and nothing in the stop lane referenced the rung at all.

    대표님's formulation: *"바로 본절 나가게 스탑 가격을 바로 올리는 게 아니라 2차 가격 구간 밑으로만
    스탑 올려두고 ..."* — while a 2nd entry is still planned, do not raise the stop into the pullback
    zone; resume full breakeven/profit management once the plan is gone (``rung_planned`` False).

    WHY THE CAP IS THE INVALIDATION, NOT THE RUNG BAND. The rung fill is confirmed by a *closed* bar
    (dip-hold-resume), and that bar's WICK routinely pierces below the rung's own low — a live sample
    dipped to 98.9 to confirm a rung whose band floor was 99.0. So a stop parked at the rung floor
    would be taken out by the exact bar that fills the 2nd entry. The only level a legitimate pullback
    never breaches is the scenario's invalidation boundary — below it the thesis is dead and stopping
    out is CORRECT. So the stop may rise only up to (never past) the invalidation while a rung is
    planned. This still lets the stop climb toward the invalidation from a wider start; it just cannot
    enter the fill zone.

    Fail-safe: when a rung is planned but no invalidation price is available, we cannot prove any
    raised level is clear of the fill zone, so we ABSTAIN (``None`` → the existing protective stop
    stands) rather than guess a cap. Loosening is impossible either way — a capped level that does not
    improve on ``current_stop`` also abstains, never retreats.

    Every abstain here is caused by the rung cap itself (F8): the caller only reaches this stage
    with a candidate that ALREADY cleared the noise floor and no-retreat. RUN-1 splits the two
    states behind that cap, because they demand different answers: ``rung_preserved`` = the cap was
    COMPUTED and the stop already sits at it (the intended hold, self-resolving when the rung fills
    or retires), ``rung_cap_unavailable`` = the cap could not be computed at all (no usable
    invalidation price), which pins the stop indefinitely and is a data defect, not a policy.
    """
    if candidate is None:
        # Nothing to cap (the upstream producer's own reason is the attribution).
        return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
    if not rung_planned:
        return StopCandidateOutcome(candidate, STOP_CANDIDATE_ACCEPTED)
    if invalidation_price is None or not math.isfinite(invalidation_price):
        # cannot prove the raise clears the fill zone → keep the existing stop
        return StopCandidateOutcome(None, STOP_ABSTAIN_RUNG_CAP_UNAVAILABLE)
    # (rung_planned already encodes "a 2nd entry is pending OR one just filled and is unproven" —
    # see ``scaling_cap_active``.)

    if side is Side.LONG:
        capped = min(candidate, invalidation_price)
    elif side is Side.SHORT:
        capped = max(candidate, invalidation_price)
    else:
        return StopCandidateOutcome(candidate, STOP_CANDIDATE_ACCEPTED)
    if not (math.isfinite(capped) and capped > 0):
        # A degenerate cap is the same unmeasurable state as a missing invalidation price.
        return StopCandidateOutcome(None, STOP_ABSTAIN_RUNG_CAP_UNAVAILABLE)
    if current_stop is not None:
        improves = capped > current_stop if side is Side.LONG else capped < current_stop
        if not improves:
            return StopCandidateOutcome(None, STOP_ABSTAIN_RUNG_PRESERVED)
    return StopCandidateOutcome(capped, STOP_CANDIDATE_ACCEPTED)


def net_breakeven_price(side: Side, entry_price: float, config: PayoffConfig) -> float:
    """THE net-breakeven line for a position: exiting here nets ~0 after the round-trip fee.

    Single source of truth (F10, SL-1) for "where is breakeven?". Both the producer that MOVES the
    stop there (:func:`breakeven_stop`) and the soft fact that decides the stop is ALREADY there
    (``manage.soft_facts._already_breakeven``) call this, so the two can never disagree. They used to:
    the fact compared against RAW entry while the stop was placed at entry ± fee, so for a stop inside
    the band ``[entry, net_BE)`` the fact read "already breakeven" and the upgrade to the fee-covering
    line was suppressed. SCOPE OF THAT DEFECT (measured band, not "forever"): it persisted only while
    the stop stayed in that band — any other advance (the structure trail, once it has an anchor and
    clears the noise floor) lifts the stop past ``net_BE`` on its own; the BE fact's own re-fire was
    the only path that was blocked.

    CLOSED FORM, NOT THE FIRST-ORDER APPROXIMATION (FEE-1, 2026-07-26). Costs are charged on the
    price you actually transact at, so with a one-way cost ``f`` the break-even exit solves
    ``X - E - E·f - X·f = 0`` (LONG) -> ``X = E(1+f)/(1-f)``; SHORT mirrors to ``E(1-f)/(1+f)``. The
    old ``E(1 ± 2f)`` dropped the ``X·f`` feedback term, which on the LONG side placed the line
    BELOW true break-even — i.e. it was non-conservative in the one direction that matters (an exit
    "at breakeven" booked a small loss). Both forms coincide at ``f = 0``.

    IT IS NOT AN EXACT MODEL OF OUR FILL, AND THE RESIDUALS ARE STATED RATHER THAN CLAIMED AWAY
    (2렌즈 REFUTE, §3-N). ``f = (taker + latency λ)`` is applied to BOTH legs, so:
      * the ENTRY leg's λ is double-counted — ``entry_price`` is the REALIZED fill, which already
        moved by λ (``simulate_aggressive_fill`` multiplies the book price before recording it), so
        charging λ again on entry overstates the cost by ~1bp of price;
      * the SPREAD is not counted at all — the exit crosses the book the same way the entry did,
        which understates the cost by roughly the same order (~1bp on the core symbols).
    The two residuals partially cancel, and the NET sign of the first one is conservative: the LONG
    line sits slightly HIGH and the SHORT line slightly LOW, i.e. erring away from us, never toward
    a premature "breakeven". The formula is deliberately left as-is for that reason — folding in a
    spread term (and removing the entry λ) is a modelling change that needs measured spread inputs,
    not a comment. Do not read "closed form" as "calibrated to the venue".

    AND IT PRICES COST, NOT FEE. ``f`` is HALF of ``PayoffConfig.round_trip_cost()`` — fees plus the
    deterministic latency slippage the shadow fill charges on both legs. Pricing fees alone made
    "net breakeven" a systematic ~2bp loss (0.10R on a 0.2% stop) in our own fill model; the dial
    that produces it (``execution.latency_adverse_move_bps``) was already flowing through this same
    manage pipeline, it just was not folded into the line.

    ``entry_price`` is a validated positive price (``PositionSnapshot``), so the line is always finite.
    """
    # One-way cost: the round trip is paid half on entry, half on exit.
    one_way = config.round_trip_cost() / 2.0
    if side is Side.LONG:
        return entry_price * (1.0 + one_way) / (1.0 - one_way)
    return entry_price * (1.0 - one_way) / (1.0 + one_way)


def campaign_breakeven_price(
    side: Side,
    *,
    remaining_quantity: float,
    average_entry_price: float,
    settled_net_cash: float,
    config: PayoffConfig,
    projected_funding_cash: float = 0.0,
) -> Optional[float]:
    """Where the CAMPAIGN nets zero — the price that makes cash already settled whole again.

    THE SECOND BREAK-EVEN, NOT A REPLACEMENT FOR THE FIRST (U2-3). :func:`net_breakeven_price`
    answers "where does the REMAINING quantity, priced off its average entry, stop losing the round
    trip?" — it is per-unit geometry and the only line the protective stop lane moves to. This
    answers a different question: "where does everything this campaign has already banked and paid
    add up to zero?" A position that took +10 quote out on a partial and has paid 1 quote of funding
    is whole at 91, not at 101 — the old line, which sees neither the realized slice nor the
    funding, is off by the entire settled balance. Both are correct answers to their own question,
    so BOTH stay and each is named for the quantity it prices.

    THE EQUATION (LONG; SHORT mirrors): ``C + q·(X − E) − q·X·f = 0``, i.e. settled cash plus the
    liquidation P&L of the remaining inventory minus what leaving that inventory costs. Solving,
    ``X = (q·E − C) / (q·(1 − f))``; SHORT gives ``X = (q·E + C) / (q·(1 + f))``. ``f`` is the
    ONE-WAY cost — ``PayoffConfig.round_trip_cost() / 2``, the same primitive
    :func:`net_breakeven_price` prices its line with, no new fee constant. Only ONE leg is charged
    here because the entry leg was already paid and is therefore already inside ``C``.

    ``settled_net_cash`` (``C``) IS THE CAMPAIGN'S CUMULATIVE NET CASH — realized P&L, minus every
    fee actually paid (entry, add and exit), plus signed funding already settled. That is exactly
    ``learn/attribution.TradeCampaignAttribution.net_cash``; feeding it a gross or fee-free number
    silently prices a campaign that does not exist. Coherence check on a virgin position: when the
    only settled cash is the entry leg's cost (``C = −q·E·f``) this returns ``E(1+f)/(1−f)`` — the
    existing net-BE line, exactly.

    ``projected_funding_cash`` is a SCENARIO input and is deliberately a separate parameter: funding
    the position has not paid yet is a forecast, not a settled fact, and mixing it into ``C`` would
    launder a projection into the cash ledger. It defaults to 0.0 = settled facts only.

    ``None`` — never a fabricated price — when there is nothing left to price (``remaining_quantity
    <= 0``), when an input is not a finite number, when the cost model is degenerate (``f >= 1`` on
    a LONG, so the equation has no positive solution), or when the solved price is not a positive
    finite price. THIS FUNCTION MOVES NO STOP: it is deliberately not wired into
    :func:`breakeven_stop_outcome` or the ``manage/stops`` no-retreat lane, because a settled-cash
    line sits BELOW the per-unit line for a campaign that has banked profit, and feeding it to a
    stop producer would retreat a protective stop toward entry.
    """
    for value in (
        remaining_quantity,
        average_entry_price,
        settled_net_cash,
        projected_funding_cash,
    ):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if not math.isfinite(float(value)):
            return None
    quantity = float(remaining_quantity)
    entry = float(average_entry_price)
    if quantity <= 0.0 or entry <= 0.0:
        return None
    cash = float(settled_net_cash) + float(projected_funding_cash)
    one_way = config.round_trip_cost() / 2.0
    if side is Side.LONG:
        denominator = quantity * (1.0 - one_way)
        numerator = quantity * entry - cash
    elif side is Side.SHORT:
        denominator = quantity * (1.0 + one_way)
        numerator = quantity * entry + cash
    else:
        return None
    if denominator <= 0.0:
        return None
    price = numerator / denominator
    if not math.isfinite(price) or price <= 0.0:
        return None
    return price


def stop_at_or_beyond(side: Side, stop: float, line: float) -> bool:
    """Is ``stop`` already AT (within float-representation tolerance) or beyond ``line``?

    THE single predicate for "the stop has already reached this level" (S2 latent-coupling fix). Both
    consumers of the net-BE line — the BREAKEVEN_EARNED fact (``soft_facts._already_breakeven``: is
    there anything to add?) and :func:`breakeven_stop_outcome` (would the move improve?) — ask exactly
    this question, so they share one implementation and one tolerance rather than two hand-written
    float comparisons that could answer differently at the boundary (fact says "not yet" while the
    producer says "no improvement" = a stop lane that proposes and rejects the same level every tick).
    See ``_STOP_EQUIVALENCE_REL_TOL`` for what the tolerance does and does not cover.
    """
    if math.isclose(stop, line, rel_tol=_STOP_EQUIVALENCE_REL_TOL, abs_tol=0.0):
        return True
    return stop > line if side is Side.LONG else stop < line


def breakeven_stop(
    frame: ManageFrame, bars_held: int, config: PayoffConfig
) -> Optional[float]:
    """The net-breakeven stop only (see :func:`breakeven_stop_outcome`)."""
    return breakeven_stop_outcome(frame, bars_held, config).stop


def breakeven_stop_outcome(
    frame: ManageFrame, bars_held: int, config: PayoffConfig
) -> StopCandidateOutcome:
    """NET-breakeven stop (entry + round-trip fee) once the position survived enough bars and is
    in profit past the net-BE line.

    2026-07-23 (#3 자를 때 — codex+grok): moves to entry ± the round-trip fee, NOT raw entry. Raw
    entry is a LOSS after costs (you paid a taker fee in and pay one out), so a raw-entry "breakeven"
    exit still bleeds the round trip. The line is :func:`net_breakeven_price` — the price at which
    exiting nets ~0. (The comment that a fee-buffered BE was "a 09-IC decision" — service.py — is now
    that decision.) FEE-1 (2026-07-26) closed the two gaps that line used to carry: it is now the
    EXACT break-even solution rather than the ``1 ± 2f`` approximation, and it prices the full
    round-trip COST (fees + the latency slippage the shadow fill charges on both legs) instead of
    fees alone.

    Abstains before the position's bar-delay (its charter's ``min_bars``, else the book's
    ``min_bars_before_breakeven``) or while the mark is not yet beyond the
    net-BE line (``below_proof`` — the BE move is not earned yet, and the stop would otherwise sit on
    the wrong side of the mark), and when the stop is already at/beyond net-BE (``no_improvement``).
    Negative ``bars_held`` is invalid.
    """
    if bars_held < 0:
        raise ValueError("bars_held must be non-negative")
    position = frame.position
    # S2: the delay is counted in the position's OWN judgment horizon (charter.min_bars, re-expressed
    # in manage bars) instead of a global 3-manage-bar cadence, so "3 bars of grace" is 3 bars of the
    # timeframe the thesis is judged on for every weapon. No charter -> the book constant, unchanged.
    if bars_held < effective_min_bars(position.charter, config.min_bars_before_breakeven):
        return StopCandidateOutcome(None, STOP_ABSTAIN_BELOW_PROOF)
    if position.open_quantity <= 0:
        # nothing left to protect (parity with runner_trail_stop)
        return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)
    mark = frame.mark_price
    current_stop = position.current_stop
    net_be = net_breakeven_price(position.side, position.entry_price, config)
    # The improvement test is the SHARED ``stop_at_or_beyond`` predicate — the same one the
    # BREAKEVEN_EARNED fact uses to decide there is nothing to add — so the fact and this producer can
    # never disagree at the boundary (S2: an exact float compare made "not yet BE" and "no improvement"
    # both true for a stop that IS the line, i.e. propose-and-reject churn every tick).
    if position.side is Side.LONG:
        if not mark > net_be:
            return StopCandidateOutcome(None, STOP_ABSTAIN_BELOW_PROOF)
        if current_stop is not None and stop_at_or_beyond(Side.LONG, current_stop, net_be):
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_IMPROVEMENT)
        return StopCandidateOutcome(net_be, STOP_CANDIDATE_ACCEPTED)
    if position.side is Side.SHORT:
        if not mark < net_be:
            return StopCandidateOutcome(None, STOP_ABSTAIN_BELOW_PROOF)
        if current_stop is not None and stop_at_or_beyond(Side.SHORT, current_stop, net_be):
            return StopCandidateOutcome(None, STOP_ABSTAIN_NO_IMPROVEMENT)
        return StopCandidateOutcome(net_be, STOP_CANDIDATE_ACCEPTED)
    return StopCandidateOutcome(None, STOP_ABSTAIN_NO_ANCHOR)


def tp1_scaleout_fraction(degree: float, config: PayoffConfig) -> float:
    """The degree-modulated partial-exit fraction (every non-SIGNAL_DECAY partial since S3 —
    the TP1 name is historical). Higher degree -> smaller scale-out (bigger runner); lower degree ->
    larger scale-out (bank more). ``degree=0`` -> ``base``.

    S10 (§6.4): ``degree`` ∈ [-1, 1] is the caller's judgment scalar — the outlook ``conformance``
    for a chartered/composed tick, the conviction ``delta`` fallback otherwise. The formula is the
    unchanged S3 shape; only the judge swapped (같은 벨이 그림에 따라 다른 액션이 된다)."""
    unit = _clamp_unit(degree)
    base = config.tp1_scaleout_base
    if unit >= 0:
        fraction = base + unit * (config.tp1_scaleout_min - base)
    else:
        fraction = base + (-unit) * (config.tp1_scaleout_max - base)
    return max(config.tp1_scaleout_min, min(config.tp1_scaleout_max, fraction))


__all__ = [
    "MIN_SECONDS_BEFORE_BREAKEVEN_KEY",
    "PayoffConfig",
    "TP1_SCALEOUT_BASE_KEY",
    "TRAIL_ATR_BUFFER_MULT_KEY",
    "TRAIL_RUNNER_SLACK_KEY",
    "TRAIL_RUNNER_SLACK_STRONG_KEY",
    "STOP_ABSTAIN_BELOW_PROOF",
    "STOP_ABSTAIN_FLOOR_NO_IMPROVEMENT",
    "STOP_ABSTAIN_FLOOR_UNUSABLE",
    "STOP_ABSTAIN_NO_ANCHOR",
    "STOP_ABSTAIN_NO_IMPROVEMENT",
    "STOP_ABSTAIN_PEAK_UNAVAILABLE",
    "STOP_ABSTAIN_RUNG_CAP_UNAVAILABLE",
    "STOP_ABSTAIN_RUNG_PRESERVED",
    "STOP_CANDIDATE_ACCEPTED",
    "StopCandidateOutcome",
    "breakeven_stop",
    "breakeven_stop_outcome",
    "campaign_breakeven_price",
    "net_breakeven_price",
    "noise_floor_distance",
    "noise_floored_stop",
    "noise_floored_stop_outcome",
    "stop_at_or_beyond",
    "rung_preserving_stop",
    "rung_preserving_stop_outcome",
    "scaling_cap_active",
    "runner_trail_stop",
    "runner_trail_stop_outcome",
    "tp1_scaleout_fraction",
]
