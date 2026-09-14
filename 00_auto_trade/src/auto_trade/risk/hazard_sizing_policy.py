"""06 hazard sizing policy — the ONE place a hazard observation becomes a NUMBER (size only).

Four shrink-only hazard axes share one lever and therefore one policy module:

  * EVENT WINDOW — scheduled hazard (FOMC/CPI/NFP). Fact = ``observe/event_window.EventWindowFact``.
  * NEWS SEVERITY — unscheduled hazard (an exchange just got drained). Fact = the frame's
    ``news_severity`` (``observe/news_severity``).
  * VOLATILITY REGIME — "how rough is the regime itself", from VIX's OWN-history percentile
    (``observe/level_regime``).
  * RANGE VOL (S1b) — the SYMBOL's own realized Garman-Klass percentile
    (``RangeVolFacts.gk_pct``, threaded per-symbol from the snapshot registry).

They are INDEPENDENT (a tape with two of them is worse than either alone, so the multipliers
compound) and they may only ever SHRINK. This module is the single SSOT for all of it — the composed
multiplier and the ratio-preserving application — because the same policy must reach every
risk-INCREASING consumer (entry AND manage ADD). A second copy in the ADD lane is how "scale-in kept
full size through a FOMC release" happens.

There is deliberately no hard-block counterpart: a size dial and a veto must not share a switch, and
a veto capability with zero declared consumers is how a "trade smaller" dial silently becomes "do not
trade" (the failure this audit called out).

EVENT DOCTRINE (2026-07-15 판정, unchanged by this refactor)
  * RELEASE (D-3h..D+1h) -> ×0.5. Never a BLOCK: "발표 당일에만 발동, 차단이 아니라 CAUTIOUS +
    사이즈 축소" — the setup still trades, just smaller and (mechanically) wider-stopped.
  * POST_VOL (D+1h..D+7h) -> 1.0. ``EventWindow.POST_VOL`` documents ×1.3, deliberately NOT
    activated: raising size is a different risk class from lowering it, and under the inverted
    sizing it would also TIGHTEN the stop (×1/1.3) — the exact whipsaw failure mode fixed on
    2026-07-21 (0.35×ATR stops, 6% win rate). It stays 1.0 until live evidence justifies it.
  * No usable reading (missing / stale / future / error / schedule_exhausted / before_coverage)
    -> 1.0. An absent
    reading is never a measured neutral and never a reason to shrink OR to block; the axis simply
    does not participate.

WHERE IT IS APPLIED — TWO LANES, TWO POINTS (HF-3, 2026-07-26)
==============================================================
The composed multiplier is ONE policy but it enters the two risk-increasing lanes at different points,
because the two lanes own different things:

  * ENTRY scales the LIMITS ratio-preservingly (``apply_size_multiplier`` — derivation below). The
    entry's stop geometry is DERIVED from the policy ratio, so the limits are the correct handle.
  * MANAGE ADD scales the FINAL approved SIZE (``risk/sizing.resolve_leg_sizing``'s ``size_multiplier``,
    applied once to the min-combine's winning notional). An ADD inherits the position's existing stop —
    its geometry is a given, not a policy output — and its R budget nets out the already-open leg risk,
    so scaling the LIMITS there both mis-scaled the group budget against unscaled active reservations
    and left any leg bound by a NON-R cap (margin, execution capacity, proof cushion, heat, cluster,
    symbol notional, venue bracket) entirely unshrunk. See ``risk/management`` for the full asymmetry
    contract.

HOW THE ENTRY LANE APPLIES IT — RATIO-PRESERVING (``apply_size_multiplier``, codex S0 2026-07-26)
=================================================================================================
Under the inverted sizing the stop follows the size policy: ``stop_fraction = risk_fraction /
target_notional_fraction`` and ``quantity = risk_cash / stop_distance``. Scaling
``target_notional_fraction`` ALONE therefore doubles ``stop_fraction`` — and 06 denies
``notional_policy_unusable`` whenever that ratio leaves ``(0, 1)`` (``risk/engine.py``). So on any
configuration with ``risk_fraction / target >= 0.5`` (e.g. risk 0.01 / target 0.02, both legal), the
×0.5 "size dial" would have turned into an ENTRY DENIAL — precisely the blocker this axis is
forbidden to be.

The fix is to scale the RISK SIDE by the same multiplier (``style_base_r`` and the
``max_trade_risk_fraction`` ceiling, which clamps it) so the ratio the gate inspects is INVARIANT:

    stop_fraction = (m·risk_fraction) / (m·target_notional) = risk_fraction / target_notional

Consequences, stated plainly: RATIO-derived admissibility is byte-unchanged (same stop geometry,
same fee floor in R). NOT unchanged (2026-08-04 deep-review 정직화): ABSOLUTE floors still apply to
the shrunken order — venue MIN_NOTIONAL (``below_venue_minimum``) and the dust guard
(``hazard_shrunk_to_dust``) can DENY an entry the unshrunk size would have passed. That is the
deliberate loud-refusal of an order too small to place, recorded with its reason — but it means the
worst-case composed multiplier (4 axes -> 0.0625) doubles the equity band in which a min-notional
deny can occur vs the 3-axis era (0.125). Adding a 5th axis would double it again; weigh that here,
not in the consumer and an entry bound by its per-trade R budget is exactly ``m``
times smaller, because ``risk_cash`` scales by ``m`` at an unchanged stop distance.

Stated exactly (HF-3 §3-N correction — the earlier unconditional "exactly ``m`` times smaller" was
false): scaling the limits moves only the ``trade_risk`` and ``group_budget`` min-combine candidates.
An entry whose binding cap is a NON-R one (execution capacity, margin capacity, symbol notional, venue
bracket, portfolio/cluster heat) therefore shrinks by LESS than ``m`` — possibly not at all. That is
conservative (the hazard can only reduce, never relax a cap) and the ratio-preservation that keeps this
axis from becoming a denial holds regardless, but it is not a uniform ``m``. The manage ADD lane needs
the uniform property (an ADD is re-approved against a book already full of the position it grows), which
is why it applies the same multiplier to the final size instead — see the two-lane section above.

What this form does NOT do is widen the
stop — halving notional at a constant stop distance necessarily halves the risked amount. Widening
the stop inside a release window is a different (and gate-bounded) idea; it would need its own dial
and its own evidence, not a silent side effect of a size multiplier.
"""

from __future__ import annotations

import logging
import math
from dataclasses import replace
from typing import Optional

from auto_trade.market_data.event_window import EventWindowFact
from auto_trade.market_data.macro_calendar import EventWindow
from auto_trade.market_data.news_severity import NewsSeverity
from auto_trade.risk.models import RiskLimits

logger = logging.getLogger(__name__)

# The release-window size multiplier. Value unchanged from the 2026-07-22 wiring (it was declared in
# ``EventWindow.RELEASE``'s docstring long before it was wired); this module is now its SSOT.
EVENT_RELEASE_SIZE_MULTIPLIER = 0.5
# Documented-but-inactive post-release multiplier. Present as a named constant so the deliberate
# 1.0 is visible as a DECISION rather than looking like an omission.
EVENT_POST_VOL_SIZE_MULTIPLIER = 1.0

# 뉴스 hazard 축 (2026-07-22) — 결정론적 분류기(observe/news_severity)의 severity 를 같은 사이징
# 레버로 소비한다. 대표님 요구: 뉴스는 "참고"가 아니라 실제 주문에 영향을 줘야 한다.
# CRITICAL(거래소 해킹·익스플로잇·디페그 등) = 0.5, ELEVATED(규제·구조 이슈) = 0.75.
# 방향은 절대 바꾸지 않고 크기만 줄인다 — 헤드라인에서 방향을 추론하는 것은 자신있는 헛소리를
# 만드는 지름길이고, hazard 는 우리를 작게 만들 뿐 가두지 않는다(청산은 이 레버와 무관).
NEWS_SIZE_MULTIPLIERS = {
    NewsSeverity.CRITICAL: 0.5,
    NewsSeverity.ELEVATED: 0.75,
}

# 변동성 레벨 축 (2026-07-22) — 이벤트(예정된 위험)·뉴스(돌발 위험)에 이어 "지금 변동성이 자기 이력
# 대비 어디쯤인가"를 사이징에 반영한다. VIXY 변동률이 이미 risk_score 에 들어가지만 그것은 '오늘
# 얼마나 움직였나'이고, 이 축은 '레짐 자체가 얼마나 험한가'라 다른 정보다.
#
# 임계가 없다: 분위수를 연속 배수로 매핑한다. 중앙값 이하는 전혀 건드리지 않고, 상위로 갈수록만
# 축소한다(축소 전용 — 사이즈를 키우면 뒤집힌 사이징에서 스톱이 좁아져 2026-07-21 휩쏘 실패모드로
# 회귀하므로, POST_VOL x1.3 을 비활성으로 둔 것과 같은 이유다).
#     분위수 0.5(중앙값) -> x1.00   변화 없음
#     분위수 0.75        -> x0.75
#     분위수 1.0(역대최고) -> x0.50   뉴스 CRITICAL 과 같은 최대 축소
# 최대 축소폭을 뉴스 CRITICAL(0.5)과 맞춘 것은 새 상수를 만들지 않기 위해서다 — 자기 이력 최고치의
# 변동성은 CRITICAL 급 위험으로 취급한다는 뜻이고, 두 축의 최악 케이스가 같은 크기를 갖는다.
VOLATILITY_REGIME_SYMBOL = "^VIX"
VOLATILITY_MAX_REDUCTION = 0.5

# 4번째 축 (S1b, 2026-08-03): 심볼 자신의 실현 레인지 변동성(Garman-Klass) 백분위. 위 ^VIX 축이
# "시장 전체의 공포 수준"이라면 이 축은 "이 심볼의 지금 몸부림" — 관측층이 확정봉 OHLC 로 계산해
# 스냅샷에 실은 ``RangeVolFacts.gk_pct``(0..100, 자기 이력 100봉 prior 대비 midrank)를 소비한다
# (근거: Sun & Kristoufek 2025 — Binance 5분봉에서 GK 가 GARCH 전 스펙 능가 · 축 자체는 관측이
# 생산, 여기는 축소 곡선만 소유). 축소 곡선·최대 축소폭은 ^VIX 축과 동일하게 둔다 — 새 상수를
# 만들지 않기 위해서이며(0-A), "자기 이력 최고치의 변동성 = CRITICAL 급"이라는 해석도 같다.
RANGE_VOL_MAX_REDUCTION = VOLATILITY_MAX_REDUCTION

# Absolute floor for the COMPOSED multiplier (HF-3 S3-1). Every declared axis returns a value in
# ``[0.5, 1.0]``, so the composition of all four cannot reach this floor through policy — it exists
# because this module is the PRODUCER and its consumers have opposite failure modes on an out-of-range
# value: the ADD gate REJECTS a non-positive multiplier by raising (a hazard read must never be able to
# refuse an order), while ``apply_size_multiplier`` returns the limits UNCHANGED (a hazard read must
# never silently produce NO shrink). A degenerate axis input (e.g. a percentile above 1, which the
# linear volatility map turns into a non-positive factor) would otherwise hit one of those. Clamping in
# the producer means neither consumer needs its own clamp, so the two cannot drift.
HAZARD_MULTIPLIER_FLOOR = 1e-6


def event_size_multiplier(fact: Optional[EventWindowFact]) -> float:
    """The notional-size multiplier this event-window reading calls for (1.0 = no effect).

    Pure and total: any absent/unusable fact returns 1.0. It can only ever RETURN A MULTIPLIER —
    there is no code path here that denies an entry, which is the structural guarantee that the
    event axis cannot become a blocker without a deliberate change at a different layer.
    """
    if fact is None or not fact.usable:
        return 1.0
    if fact.window is EventWindow.RELEASE:
        return EVENT_RELEASE_SIZE_MULTIPLIER
    if fact.window is EventWindow.POST_VOL:
        return EVENT_POST_VOL_SIZE_MULTIPLIER
    return 1.0


def news_size_multiplier(macro_context: Optional[object]) -> float:
    """The size multiplier the frame's news hazard calls for (1.0 = quiet tape / no lane).

    Read defensively via ``getattr``: a context assembled before the news lane existed (or any
    news-side fault) is an ABSENT reading = NONE = no effect, never a fabricated hazard.
    """
    if macro_context is None:
        return 1.0
    severity = getattr(macro_context, "news_severity", NewsSeverity.NONE)
    return NEWS_SIZE_MULTIPLIERS.get(severity, 1.0)


def volatility_regime_multiplier(macro_context: Optional[object]) -> float:
    """Size multiplier from the volatility LEVEL's own-history percentile (1.0 = no effect).

    Returns 1.0 whenever there is NO READING — no store, too little history (the percentile is inert
    until ~a month of observations), a dead feed, or a context that predates this axis. An absent
    reading is never treated as a measured neutral, and the axis simply does not participate.

    Only ``^VIX`` drives this. The 10-year yield is collected and ranked too, but the SIGN of a high
    yield for crypto is genuinely contested (growth repricing vs risk-off), and this codebase's rule
    is that a contested direction stays out of the order path until measured — so it is recorded and
    displayed, not sized on.
    """
    if macro_context is None:
        return 1.0
    regime = None
    getter = getattr(macro_context, "level_regime", None)
    if callable(getter):
        regime = getter(VOLATILITY_REGIME_SYMBOL)
    if regime is None:
        return 1.0
    percentile = getattr(regime, "percentile", None)
    if not isinstance(percentile, (int, float)) or not math.isfinite(percentile):
        return 1.0
    above_median = max(0.0, float(percentile) - 0.5)
    return 1.0 - above_median * 2.0 * VOLATILITY_MAX_REDUCTION


def range_vol_size_multiplier(gk_pct: Optional[float]) -> float:
    """Size multiplier from the symbol's OWN realized range-vol percentile (1.0 = no effect).

    Input = ``RangeVolFacts.gk_pct`` — the smoothed Garman-Klass reading's midrank percentile
    (0..100) inside the symbol's own prior distribution, produced by ``observe/indicators.py``
    over closed H1 bars. Same shrink curve as the ^VIX axis above (median → 1.0, own-history
    maximum → ×0.5), just on the 0..100 scale the fact carries. An absent/abstained reading
    (``None`` — short window, degenerate prior, no snapshot) is never a measured neutral: the
    axis simply does not participate, exactly like every other axis in this module.
    """
    if (
        not isinstance(gk_pct, (int, float))
        or isinstance(gk_pct, bool)
        or not math.isfinite(gk_pct)
    ):
        return 1.0
    # 방어 깊이(grok S3): 정상 producer 는 [0,100]을 강제하지만(RangeVolFacts), raw 호출면이
    # 100 초과를 넘기면 곡선이 0.5 밑으로 뚫린다 — 축 단독 최대 축소는 정의상 ×0.5 다.
    bounded = min(100.0, max(0.0, float(gk_pct)))
    above_median = max(0.0, bounded / 100.0 - 0.5)
    return 1.0 - above_median * 2.0 * RANGE_VOL_MAX_REDUCTION


def hazard_size_multiplier(
    *,
    event_window: Optional[EventWindowFact] = None,
    macro_context: Optional[object] = None,
    range_vol_pct: Optional[float] = None,
) -> float:
    """The composed shrink-only multiplier of all four hazard axes (1.0 = nothing participates).

    Each axis is computed in its OWN ``try``: a fault in one must never silently disable another (that
    collateral damage happened for real in the first wiring, and a shared news/volatility block would
    have re-created it between those two). Total — never raises, so no hazard read can deny an order.

    The return value is CLAMPED to ``[HAZARD_MULTIPLIER_FLOOR, 1.0]`` here, in the producer (HF-3
    S3-1), so every consumer receives a usable shrink factor and none has to guess what an
    out-of-range one means. A non-finite composition is not a shrink at all — it is an unusable
    reading, and this module's standing rule is that an unusable reading returns 1.0.
    """
    multiplier = 1.0
    try:
        multiplier *= event_size_multiplier(event_window)
    except Exception:  # noqa: BLE001 — axis independence
        logger.debug("event window sizing axis unavailable", exc_info=True)
    try:
        multiplier *= news_size_multiplier(macro_context)
    except Exception:  # noqa: BLE001 — axis independence
        logger.debug("news sizing axis unavailable", exc_info=True)
    try:
        multiplier *= volatility_regime_multiplier(macro_context)
    except Exception:  # noqa: BLE001 — axis independence
        logger.debug("volatility sizing axis unavailable", exc_info=True)
    try:
        multiplier *= range_vol_size_multiplier(range_vol_pct)
    except Exception:  # noqa: BLE001 — axis independence
        logger.debug("range vol sizing axis unavailable", exc_info=True)
    if not math.isfinite(multiplier):
        logger.debug("hazard multiplier composed to a non-finite value; axis ignored")
        return 1.0
    if multiplier > 1.0 or multiplier < HAZARD_MULTIPLIER_FLOOR:
        logger.debug("hazard multiplier %r clamped into range", multiplier)
    return min(1.0, max(HAZARD_MULTIPLIER_FLOOR, multiplier))


def apply_size_multiplier(limits: RiskLimits, multiplier: float) -> RiskLimits:
    """``limits`` with the position SIZE scaled by ``multiplier``, ratio (and thus gates) preserved.

    The shared application point for every shrink-only hazard axis (event window, news severity,
    volatility regime): they compose into ONE multiplier and it is applied here, once, so no axis can
    invent its own way of touching the limits.

    Total and fail-soft: a non-finite, non-positive or >= 1 multiplier returns ``limits`` unchanged
    (this lever only ever shrinks), and if the scaled limits would violate a ``RiskLimits``
    invariant the original is returned — a hazard reading must never be able to deny an entry, not
    even by raising.
    """
    if not isinstance(limits, RiskLimits):
        raise ValueError("limits must be a RiskLimits")
    if not math.isfinite(multiplier) or multiplier <= 0.0 or multiplier >= 1.0:
        return limits
    scaled_notional = limits.target_notional_fraction * multiplier
    scaled_trade_risk = limits.max_trade_risk_fraction * multiplier
    scaled_style_base_r = {
        style: value * multiplier for style, value in limits.style_base_r.items()
    }
    if scaled_notional <= 0 or scaled_trade_risk <= 0:
        return limits
    if any(value <= 0 for value in scaled_style_base_r.values()):
        return limits
    try:
        return replace(
            limits,
            target_notional_fraction=scaled_notional,
            max_trade_risk_fraction=scaled_trade_risk,
            style_base_r=scaled_style_base_r,
        )
    except ValueError:
        return limits


__all__ = [
    "EVENT_POST_VOL_SIZE_MULTIPLIER",
    "EVENT_RELEASE_SIZE_MULTIPLIER",
    "HAZARD_MULTIPLIER_FLOOR",
    "NEWS_SIZE_MULTIPLIERS",
    "RANGE_VOL_MAX_REDUCTION",
    "VOLATILITY_MAX_REDUCTION",
    "VOLATILITY_REGIME_SYMBOL",
    "apply_size_multiplier",
    "event_size_multiplier",
    "hazard_size_multiplier",
    "news_size_multiplier",
    "range_vol_size_multiplier",
    "volatility_regime_multiplier",
]
