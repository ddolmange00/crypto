"""Structure-aware profit-barrier rejection (S3b, 2026-07-25 대표님 goal).

대표님: "4시간봉 하락추세라고 숏 홀딩하다가 추세 바뀌어도 파악 못하고 계속 홀딩하다가 손절날 수 있으니까,
근처 매물대/지지·저항을 잘 보고 뚫을지 못뚫을지 판단하면서 홀딩해야 한다. 익절도 제대로." — the exit must
read the STRUCTURE the move is heading INTO, not ride blindly to the invalidation.

The **opposing profit barrier** is the nearest MAJOR VPVR level in the thesis's PROFIT direction — the
structure the move must break to keep running:
  * a SHORT (profit = down): the nearest strong SUPPORT below the mark (where the down-move stalls),
  * a LONG (profit = up): the nearest strong RESISTANCE above the mark.

While price heads toward and *through* that barrier the thesis is progressing → hold (S1/S2/S3 own the
hold). But when the last CLOSED bar TESTS the barrier and is REJECTED — pierces it intrabar yet closes
back on the thesis-ADVERSE side (a short's support holds → close back ABOVE it; a long's resistance
holds → close back BELOW it) — the move has STALLED at structure. That is exactly the 4h-trend-reversal-
in-the-making: continuing to hold rides the position all the way back to the stop. This fact banks the
profit AT the barrier instead (``PROFIT_BARRIER_REJECTION`` → P3 PARTIAL_EXIT), symmetric long/short.

A decisive BREAK (the bar closes THROUGH the barrier in the profit direction) does NOT fire — the level
is cleared and the runner keeps going. Only a *winner* (``favorable_r >= min_favorable_r``) is banked:
a barrier touch on a non-winner is not a take-profit (the invalidation / stop still governs that).
Structure-only (no ATR): the closed-bar wick-through-but-close-back IS the rejection evidence.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Mapping, Optional, Sequence

from auto_trade.levels.models import Level, LevelBook, LevelBookQuality, LevelKind
from auto_trade.levels.query import nearest_resistance, nearest_support
from auto_trade.manage.models import Situation, SituationFact
from auto_trade.manage.ports import ManageFrame
from auto_trade.observe.indicators import wilder_atr
from auto_trade.observe.models import CandleBar
from auto_trade.strategy.models import Side

# Major VPVR structure only (strong volume acceptance) — the SAME kinds runner_trail_stop anchors to
# (payoff._MAJOR_ANCHOR_KINDS), so the trail and the barrier read one structure SSOT.
_MAJOR_BARRIER_KINDS = frozenset({LevelKind.VPVR_HVN, LevelKind.VPVR_POC})

# Registered operator dials (C6). Keys + sanity bounds live in ``infra.config``; the DEFAULT VALUES
# stay here at the consumer. ``manage`` never imports ``infra`` (layer inversion), so the key strings
# are declared here and a contract test locks them against the registry.
PROFIT_BARRIER_MIN_FAVORABLE_R_KEY = "manage.profit_barrier_min_favorable_r"
PYRAMID_MIN_ROOM_ATR_KEY = "manage.pyramid_min_room_atr"


@dataclass(frozen=True)
class ProfitBarrierConfig:
    """Validated profit-barrier rejection thresholds (paper-tunable).

    Owns BOTH faces of the structure engine: the S3b rejection gate (:func:`classify_profit_barrier_
    situation`) AND the B1 pyramid continuation/room reads (:func:`pyramid_structure_reads`) — the two
    read the SAME major-VPVR SSOT so an exit-on-rejection and a pyramid-on-break can never disagree
    about what "the structure" is.
    """

    # Only bank a position ALREADY in profit — a barrier touch on a non-winner is not a take-profit,
    # and the invalidation/stop still governs a loser. 0.3R = a modest proven gain (below the
    # min_proven_r 0.5 runner bar, since a stall at structure is worth banking earlier than a full
    # runner proof).
    min_favorable_r: float = 0.3
    # B1 pyramid barrier-room floor (대표님 실패① "배리어 코앞에서 불타면 바로 stall"): a pyramid may fire
    # only when the nearest OPPOSING major barrier ahead of the mark is at least this many ATR away (or
    # there is none = clear runway). 1.0 ATR = at least twice the trail's 0.5-ATR noise buffer of runway,
    # so the enlarged position has a real move to make before it stalls at structure. A forward-reweight
    # (09 IC) target tuned on paper, not an intuited constant.
    continuation_min_room_atr: float = 1.0
    # ATR period for the barrier-room measure — the SAME wilder_atr SSOT + default the payoff trail uses
    # (PayoffConfig.atr_period), so the room yardstick and the trail buffer share one ATR definition.
    atr_period: int = 14

    def __post_init__(self) -> None:
        if (
            isinstance(self.min_favorable_r, bool)
            or not isinstance(self.min_favorable_r, (int, float))
            or not math.isfinite(self.min_favorable_r)
            or self.min_favorable_r < 0.0
        ):
            raise ValueError("min_favorable_r must be finite and non-negative")
        if (
            isinstance(self.continuation_min_room_atr, bool)
            or not isinstance(self.continuation_min_room_atr, (int, float))
            or not math.isfinite(self.continuation_min_room_atr)
            or self.continuation_min_room_atr < 0.0
        ):
            raise ValueError("continuation_min_room_atr must be finite and non-negative")
        if (
            isinstance(self.atr_period, bool)
            or not isinstance(self.atr_period, int)
            or self.atr_period < 2
        ):
            raise ValueError("atr_period must be an integer of at least two")

    @classmethod
    def from_tuning(cls, tuning: Optional[Mapping[str, float]]) -> "ProfitBarrierConfig":
        """Build from the runtime ``numeric_tuning`` dials; an unset dial keeps its default.

        Both faces of the structure engine are dialled: the rejection gate's winner floor and the
        pyramid's barrier-room requirement. ``atr_period`` stays fixed — it is the shared wilder_atr
        organ period (parity with ``PayoffConfig.atr_period``), not a live knob (§7-6).
        """
        if not tuning:
            return cls()
        base = cls()
        d = dict(tuning)
        return cls(
            min_favorable_r=float(
                d.get(PROFIT_BARRIER_MIN_FAVORABLE_R_KEY, base.min_favorable_r)
            ),
            continuation_min_room_atr=float(
                d.get(PYRAMID_MIN_ROOM_ATR_KEY, base.continuation_min_room_atr)
            ),
            atr_period=base.atr_period,
        )


def classify_profit_barrier_situation(
    frame: ManageFrame,
    level_book: LevelBook,
    candles: Sequence[CandleBar],
    *,
    favorable_r: Optional[float],
    config: ProfitBarrierConfig,
) -> tuple[SituationFact, ...]:
    """Emit 0-or-1 ``PROFIT_BARRIER_REJECTION`` when a winning move is REJECTED at its opposing barrier.

    ``candles`` MUST be closed bars sliced to the coherent watermark (same contract as
    ``runner_trail_stop`` — the last bar is read and an unclosed bar would repaint / lookahead).
    Abstains (``()``) on a flat/unevaluable/non-winner position, an unusable book, no candle, no major
    barrier on the profit side, a decisive break-through, or a bar that never reached the barrier.
    """
    position = frame.position
    if position.open_quantity <= 0:
        return ()
    # SELF-LATCH (quant REFUTE S1 fix): once a partial-exit episode is open, abstain. A stateless
    # barrier fact would otherwise re-fire and re-win the P3 election every tick price hovers at the
    # level — banking once (cap-exhausted) then HOLDing while it SUPPRESSES the protective trail
    # (EXHAUSTION_GIVEBACK), freezing the runner SL (the c527 class). Banking ONCE to OPEN the episode,
    # then yielding, lets the trail ratchet the SL as the runner gives back.
    if position.partial_episode_consumed:
        return ()
    fav = favorable_r
    if fav is None or not math.isfinite(fav) or fav < config.min_favorable_r:
        return ()  # bank a real winner only — a barrier touch on a loser is not a take-profit
    if level_book.quality is LevelBookQuality.UNUSABLE:
        return ()
    if not candles:
        return ()
    bar = candles[-1]  # last CLOSED bar (caller slices to the coherent watermark)
    mark = frame.mark_price
    side = position.side

    if side is Side.SHORT:
        barrier = nearest_support(level_book, mark, kinds=_MAJOR_BARRIER_KINDS)
        if barrier is None:
            return ()
        level = barrier.mid
        # REJECTION: the bar pierced the support intrabar (low <= level) yet CLOSED back above it —
        # the breakdown failed, the support held, the down-move stalled → bank. A close AT/below the
        # level is a break (or breaking) → do not fire, let the runner / invalidation govern.
        if bar.low <= level < bar.close:
            return (_barrier_fact(frame, barrier.id, level, mark),)
        return ()

    # LONG (mirror): rejected at the nearest major resistance above.
    barrier = nearest_resistance(level_book, mark, kinds=_MAJOR_BARRIER_KINDS)
    if barrier is None:
        return ()
    level = barrier.mid
    if bar.high >= level > bar.close:
        return (_barrier_fact(frame, barrier.id, level, mark),)
    return ()


def _barrier_fact(
    frame: ManageFrame, barrier_id: str, level: float, mark: float
) -> SituationFact:
    return SituationFact(
        situation=Situation.PROFIT_BARRIER_REJECTION,
        observed_at=frame.observed_at,
        evidence_refs=(
            f"frame:{frame.frame_id}",
            f"barrier:{barrier_id}",
            f"barrier_level:{level}",
            f"mark:{mark}",
        ),
    )


@dataclass(frozen=True)
class PyramidStructureReads:
    """The B1 pyramid's structure-engine reads = the OPPOSITE FACE of the S3b rejection fact.

    S3b (:func:`classify_profit_barrier_situation`) exits when a winner is REJECTED at its opposing
    major barrier (a wick through, close back on the adverse side). B1 pyramids when the SAME kind of
    structure is instead BROKEN in the thesis direction (a decisive close through it = continuation
    confirmed) AND there is runway to the NEXT opposing barrier (so the enlarged position does not
    stall immediately). Both are pure reads of the same major-VPVR SSOT.

    * ``continuation_break`` — the last CLOSED bar closed decisively through a thesis-direction major
      level it opened on the wrong side of (LONG: opened below a major resistance, closed above it;
      SHORT mirror). Fresh-break only: a bar whose open is already past the level does not re-fire (its
      nearest overhead obstacle is the NEXT level, which it did not break), so this never re-confirms a
      stale break tick after tick.
    * ``barrier_room_ok`` — the nearest OPPOSING major barrier ahead of the LIVE mark is at least
      ``continuation_min_room_atr`` ATR away, OR there is none AND the book could actually see that
      far (clear runway). FAIL-CLOSED: an unusable book / no candle / uncomputable ATR / an UNJUDGED
      structure yields ``False`` (a risk increase needs a positive read). Using the live mark also
      self-checks a break that failed to hold — if price fell back below the broken level, that level
      is the nearest barrier again and its ~0 room denies the add.
    * ``barrier_room_unjudged`` — the read-contract field that splits the ``barrier_room_ok=False``
      bucket: True means "no barrier was FOUND but a profiled window abstained (sub-fee range), so the
      runway was never judged", as opposed to a measured barrier sitting too close. Before LV-1 the
      unjudged state silently read as a CLEAR runway (fail-open). It currently has NO runtime branch
      of its own — wiring it into a durable census is a follow-up slice.
    * ``continuation_caution`` — the PROTECTIVE lane's read, deliberately NOT ``not barrier_room_ok``
      (quant REFUTE S2, 2026-07-26). The two lanes fail safe in OPPOSITE directions: for a risk
      INCREASE (pyramid) an unjudged runway must deny, but for the runner TRAIL a False
      ``continuation_intact`` HALVES the buffer (mid 1.5 vs strong 3.0) — i.e. tightening on an
      absence of information would cut winners, the exact opposite of the capture-rate goal. So the
      trail's caution is MEASURED PROXIMITY ONLY: a barrier was FOUND ahead and the runway to it is
      short (or unmeasurable). One abstained M3 window can no longer tighten the trail of a runner
      whose H1 structure is perfectly readable.
    * ``forward_barrier`` — there IS a nearest opposing major barrier ahead of the mark (a DEFINED next
      objective, not blue sky). The continuation-break pyramid REQUIRES this (2-lens review): breaking
      the TOP-MOST major level into unexplored territory is indistinguishable from a climax / blow-off
      at the moment of the break, so a continuation add fires only as a MEASURED move toward a real next
      node. The pullback-resume mode does NOT require it (an established trend resuming toward blue sky
      is a normal continuation, not a fresh breakout into a vacuum).
    """

    continuation_break: bool
    barrier_room_ok: bool
    forward_barrier: bool
    forward_barrier_near_edge: Optional[float]
    barrier_room_unjudged: bool = False
    #: Defaults to the trail-conservative value so an omitted read never grants the wide tier.
    continuation_caution: bool = True


_NO_STRUCTURE = PyramidStructureReads(
    continuation_break=False,
    barrier_room_ok=False,
    forward_barrier=False,
    forward_barrier_near_edge=None,
)


def _room_ok(
    barrier: Optional[Level],
    mark: float,
    atr: Optional[float],
    side: Side,
    config: ProfitBarrierConfig,
    *,
    structure_unjudged: bool,
) -> bool:
    """Runway to the nearest opposing barrier is >= the ATR floor (or a JUDGED clear runway).

    ``structure_unjudged`` (LV-1) is the honesty term. "No barrier ahead" is only informative when
    the book could have seen one: a window narrower than one round trip publishes no node at all
    (``levels/profile.structure_abstained``), so an absent barrier there says nothing about the
    runway. Reading it as CLEAR was a fail-OPEN — the one place in this file where a missing read
    granted permission — and it fed a risk INCREASE (pyramid) plus the runner trail's wide tier.
    """
    if barrier is None:
        # no opposing major barrier ahead -> clear runway, but only if some window actually judged
        # this horizon; an abstained structure is 판단 불가, and 판단 불가는 허가가 아니다.
        return not structure_unjudged
    if atr is None or not math.isfinite(atr) or atr <= 0.0:
        return False  # cannot measure room -> fail-closed for a risk increase
    room = (barrier.mid - mark) if side is Side.LONG else (mark - barrier.mid)
    return room >= config.continuation_min_room_atr * atr


def pyramid_structure_reads(
    frame: ManageFrame,
    level_book: LevelBook,
    candles: Sequence[CandleBar],
    *,
    config: ProfitBarrierConfig,
) -> PyramidStructureReads:
    """Structure-engine reads for a B1 pyramid (the opposite face of the rejection fact).

    ``candles`` MUST be closed bars sliced to the coherent watermark (same contract as
    :func:`classify_profit_barrier_situation` / ``runner_trail_stop`` — the last bar is read as closed).
    FAIL-CLOSED to :data:`_NO_STRUCTURE` (no break, no room) on a flat position, an unusable book, or no
    candle — a pyramid is a risk increase, so an unevaluable structure never permits it.
    """
    position = frame.position
    if position.open_quantity <= 0:
        return _NO_STRUCTURE
    if level_book.quality is LevelBookQuality.UNUSABLE or not candles:
        return _NO_STRUCTURE
    bar = candles[-1]  # last CLOSED bar (caller slices to the coherent watermark)
    mark = frame.mark_price
    side = position.side
    atr = wilder_atr(candles, config.atr_period)

    if side is Side.LONG:
        # continuation break: the bar opened BELOW a major resistance and CLOSED decisively above it.
        # Anchoring the obstacle on the bar OPEN (not the live mark) makes this a fresh-break read: once
        # the open is above the level, its nearest overhead obstacle is the next level up, so a held
        # break stops re-firing.
        obstacle = nearest_resistance(level_book, bar.open, kinds=_MAJOR_BARRIER_KINDS)
        continuation_break = obstacle is not None and bar.close > obstacle.mid
        next_barrier = nearest_resistance(level_book, mark, kinds=_MAJOR_BARRIER_KINDS)
    else:  # SHORT (mirror)
        obstacle = nearest_support(level_book, bar.open, kinds=_MAJOR_BARRIER_KINDS)
        continuation_break = obstacle is not None and bar.close < obstacle.mid
        next_barrier = nearest_support(level_book, mark, kinds=_MAJOR_BARRIER_KINDS)

    # 구조 TF 필터를 여기에 걸지 않는 이유 (2026-07-26, 2렌즈 수렴 결론 — 침묵하면 다음 세션이 다시 건다):
    # 이 파일의 판정은 전부 **M3 봉이 레벨을 심판하는** 형태다(``bar.close > obstacle.mid`` 돌파,
    # S3b 의 관통-후-되마감, ``_room_ok`` 의 M3 wilder_atr 자). 레벨만 H1+ 로 올리면 심판자(M3 봉·M3 ATR)
    # 와 피심판자(H1 레벨)의 스케일이 어긋나 ① room 게이트 여유가 ~20배로 벌어져 사실상 무력화되고
    # ② "3분봉 하나로 1시간 레벨 돌파를 확정"하는 터치≠확정 안티패턴이 된다.
    # 지평 정합(심판 봉/ATR 도 배리어 지평으로 승급)은 별도 슬라이스다. 그때까지 여기는 M3 레벨 ↔ M3 봉
    # 으로 자기정합을 유지한다. 위치 앵커로만 쓰이는 소비자(트레일 앵커·구조 근거)는 심판 봉이 없어
    # 이 문제가 없으므로 거기만 필터를 건다.
    # LV-1: "판정 못 한 지평"과 "전방이 실제로 비었음"의 분리. 이 판정은 TF 필터 없이 책 전체를 읽으므로
    # (바로 위 주석 참조), 어느 윈도든 abstain 했다면 그 지평의 배리어 유무는 미판정이다 — 전방 배리어를
    # 실제로 찾은 tick 은 영향이 없고(측정된 room 이 그대로 지배), 못 찾은 tick 만 fail-closed 로 간다.
    structure_unjudged = bool(level_book.structure_abstained_timeframes)
    room_ok = _room_ok(
        next_barrier, mark, atr, side, config, structure_unjudged=structure_unjudged
    )
    return PyramidStructureReads(
        continuation_break=continuation_break,
        barrier_room_ok=room_ok,
        forward_barrier=next_barrier is not None,
        forward_barrier_near_edge=(
            None
            if next_barrier is None
            else next_barrier.lo
            if side is Side.LONG
            else next_barrier.hi
        ),
        barrier_room_unjudged=next_barrier is None and structure_unjudged,
        # 보호 레인: 측정된 근접만 caution (미판정은 트레일을 조이지 않는다 — 위 필드 주석).
        continuation_caution=next_barrier is not None and not room_ok,
    )


__all__ = [
    "PROFIT_BARRIER_MIN_FAVORABLE_R_KEY",
    "PYRAMID_MIN_ROOM_ATR_KEY",
    "ProfitBarrierConfig",
    "PyramidStructureReads",
    "classify_profit_barrier_situation",
    "pyramid_structure_reads",
]
