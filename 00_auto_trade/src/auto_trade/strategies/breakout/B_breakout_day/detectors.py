"""Accepted level-break and volume evidence for B_breakout_day."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from auto_trade.structure.models import LevelKind
from auto_trade.structure.query import level_precision
from auto_trade.market_data.horizons import bars_in
from auto_trade.market_data.models import MarketRegime, Timeframe
from auto_trade.strategies.detector import DetectionContext
from auto_trade.strategies.primitives import (
    abstain,
    candles,
    clamp01,
    detection,
    integer_parameter,
    median_volume,
    parameter,
    usable,
)
from auto_trade.strategies.models import EvidenceGroup, Side, SignalDetection


_STRATEGY = "B_breakout_day"

#: ``anchor_contract=AnchorContract(all_of={"swing"})`` 의 뜻 = "이 무기는 SWING 기하로 매매한다"
#: (grok S1, 2026-07-26 — kind-blind 계약이 VPVR 기하 유출을 허용했다). 후보 순회를 kind 로 묶는다.
_LEVEL_KIND = LevelKind.SWING

#: 돌파봉 뒤에서 **최초 수용봉**을 찾는 스캔 폭(확정봉 단위).
#:
#: 종전 구현은 ``before, broken, retest = series[-3:]`` 로 3봉이 고정이라 "돌파 **바로 다음 봉**이
#: 곧 수용봉"인 한 가지 배열에서만 발화했다(2026-09-05 무기 감사 accepted). 실제 수용 리테스트는
#: 돌파 후 2~8봉 뒤에 오는 것이 정상이므로, 고정 3봉은 이 무기의 셋업 대부분을 구조적으로 못 본다.
#: 90분 = 그 구간의 보수적 하단이다. **다이얼로 열지 않는다**: 스캔 폭을 튜닝 축으로
#: 만들면 과최적화 표면만 넓어지고(0-A), 이 값은 시장 사실이지 취향이 아니다.
#:
#: U9-c: 선언은 **시간**이고 봉 수는 이 무기의 판정 TF(M15)로 파생한다 — 주석에만 있던 "M15 기준
#: 90분"이 계약이 됐다(값 불변: 90분/15m = 6봉).
_TIMEFRAME = Timeframe.M15
_RETEST_SCAN_SECONDS = 90 * 60
_RETEST_SCAN_BARS = bars_in(_RETEST_SCAN_SECONDS, _TIMEFRAME)

#: 볼륨 baseline 창(돌파 직전 봉 앞의 5시간). ``median_volume(series[b-21:b-1])`` 로 쓰인다.
#: (값 불변: 5h/15m = 20봉.)
_VOLUME_BASELINE_SECONDS = 5 * 60 * 60
_VOLUME_BASELINE_BARS = bars_in(_VOLUME_BASELINE_SECONDS, _TIMEFRAME)

#: 판정에 필요한 최소 확정봉 = 볼륨 baseline + 판정 3봉(45분) + 돌파봉이 뒤로 밀릴 수 있는 폭.
#: 판정 3봉은 패턴 기하(before/broken/retest)라 봉 수 자체가 계약이지만, 그 봉이 대표하는 시간은
#: 여기서도 시간으로 적어 둔다(값 불변: 20 + 3 + 6 = 29).
_PATTERN_SHAPE_SECONDS = 45 * 60
_MINIMUM_BARS = (
    _VOLUME_BASELINE_BARS
    + bars_in(_PATTERN_SHAPE_SECONDS, _TIMEFRAME)
    + _RETEST_SCAN_BARS
)


def _accepted_break(
    series,
    level,
    side: Side,
    *,
    lowest_before,
    highest_before,
    tolerance: float,
    max_extension: float,
) -> tuple[int, int] | None:
    """``(돌파봉 index, 최초 수용봉 index)`` — 최신 돌파부터 뒤로 훑고, 없으면 ``None``.

    확정봉만 본다(``SymbolSnapshot.candles`` 는 watermark 로 잘린 closed-bar 열이다) — 어떤
    인덱스도 미래를 참조하지 않으므로 룩어헤드 0이다. 돌파봉은 최신 확정봉 기준
    ``_RETEST_SCAN_BARS`` 봉 이내여야 하고, 수용봉은 그 돌파봉 뒤 같은 폭 안에서 **가장 이른**
    것을 택한다(하나의 돌파에 여러 수용봉이 걸려도 판정이 하나로 고정된다).
    """
    last = len(series) - 1
    boundary = level.hi if side is Side.LONG else level.lo
    for break_index in range(last - 1, max(1, last - _RETEST_SCAN_BARS) - 1, -1):
        before = series[break_index - 1]
        broken = series[break_index]
        # ROLE 이 아니라 사실로 "former resistance / former support" 를 세운다(2026-08-10 주석):
        # 돌파봉 이전에 가격이 레벨의 먼 쪽 경계를 지났어야 한다. 돌파봉 자신은 그 이력에서 뺀다.
        if side is Side.LONG:
            crossed = (
                lowest_before[break_index] < level.lo
                and before.close <= boundary
                and broken.close > boundary
            )
        else:
            crossed = (
                highest_before[break_index] > level.hi
                and before.close >= boundary
                and broken.close < boundary
            )
        if not crossed:
            continue
        window_end = min(break_index + _RETEST_SCAN_BARS, last)
        for retest_index in range(break_index + 1, window_end + 1):
            retest = series[retest_index]
            if side is Side.LONG:
                extension = (retest.close - boundary) / boundary
                accepted = (
                    retest.low <= boundary * (1.0 + tolerance)
                    and retest.close > boundary
                    and extension <= max_extension
                )
            else:
                extension = (boundary - retest.close) / boundary
                accepted = (
                    retest.high >= boundary * (1.0 - tolerance)
                    and retest.close < boundary
                    and extension <= max_extension
                )
            if accepted:
                # 최신 확정봉 재판정 (2026-09-05 quant REFUTE S2-5). 수용봉이 과거(최대 6봉 전)에
                # 고정되면 그 뒤 가격이 ``max_extension`` 을 훨씬 넘어 달아나도 같은 셋업이 매
                # 스캔틱마다 발화한다 — "너무 멀리 간 돌파는 안 쫓는다"는 가드가 90분 낡은
                # 가격으로 판정되는 셈이다. 수용은 과거 봉이 증명하되, **지금** 쫓을 만한지는
                # 최신 확정봉이 말한다: 경계 반대편으로 되돌아 마감했으면 수용이 실패한 것이고,
                # 이격이 상한을 넘었으면 추격이다. 수용봉 == 최신봉이면 위 술어와 같아 종전과
                # byte-identical 이다.
                latest = series[last]
                if side is Side.LONG:
                    still_tradable = (
                        latest.close > boundary
                        and (latest.close - boundary) / boundary <= max_extension
                    )
                else:
                    still_tradable = (
                        latest.close < boundary
                        and (boundary - latest.close) / boundary <= max_extension
                    )
                if not still_tradable:
                    return None
                return break_index, retest_index
    return None


def _prefix_extremes(series) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """``index`` 이전(배타) 전 구간의 최저 low / 최고 high 누적표.

    레벨마다 6번씩 135봉을 다시 훑지 않기 위한 O(n) 선계산일 뿐, 판정 의미는 종전
    ``min(bar.low for bar in series[:break_index])`` 과 동일하다.
    """
    lows = []
    highs = []
    lowest = float("inf")
    highest = float("-inf")
    for bar in series:
        lows.append(lowest)
        highs.append(highest)
        lowest = min(lowest, bar.low)
        highest = max(highest, bar.high)
    return tuple(lows), tuple(highs)


def _detection_ttl(context: DetectionContext) -> int:
    return integer_parameter(
        context,
        "breakout_detection_ttl_seconds",
        4500,
        lower=4500,
        upper=21600,
    )


def _setup(context: DetectionContext):
    max_age = parameter(context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0)
    if not usable(
        context,
        regimes=frozenset({MarketRegime.TREND, MarketRegime.TRANSITION}),
        max_age_seconds=max_age,
    ):
        return None
    series = candles(context, Timeframe.M15, _MINIMUM_BARS)
    if series is None:
        return None
    tolerance = parameter(
        context, "breakout_retest_tolerance_fraction", 0.003, lower=0.0, upper=0.03
    )
    max_extension = parameter(
        context, "breakout_max_close_extension_fraction", 0.02, lower=0.0, upper=0.10
    )
    # ROLE FOLLOWS THE MARK, SO AN ACCEPTED BREAK HAS ALREADY FLIPPED THE LEVEL (2026-08-10).
    # ``LevelBook`` partitions by the current mark: at-or-above → ``resistances``, below → ``supports``
    # (levels/book.py). This weapon's thesis is "price ACCEPTED above a former resistance", so by the
    # time acceptance is observable the level sits BELOW the mark and the book files it under
    # ``supports``. Scanning ``resistances`` for a LONG break therefore searched a partition that
    # cannot contain the level being described — the geometric predicate wants the close above the
    # level while the partition wants the level at or above the mark. Live result: zero scenarios.
    # Search the partition the flipped level actually lands in.
    #
    # BUT THE ROLE WAS ALSO CARRYING THE "FORMER" IN "FORMER RESISTANCE", so swapping the partition
    # alone widened the weapon onto a thesis that is not its own (2026-08-10 적대검수, 실측 재현):
    # ``supports`` holds EVERY level under the mark, and the 3-bar crossing test admits a price that
    # merely dipped INTO the band and closed back above it. Reproduced: a 23-bar window whose lowest
    # low never reached ``level.lo`` — the level was never overhead, it was the floor price stood on
    # — materialised as "accepted breakout retests former resistance as support". That is
    # A_pullback_swing's setup wearing B's claim, and since ``CellKey`` carries no thesis axis
    # (learn/calibration.py) the two populations would pool into one edge cell and the census would
    # be measuring a mixture.
    #
    # So the partition is replaced by the FACT it used to stand for, stated directly and
    # symmetrically: before the break bar, price must have traded past the level's FAR edge (below
    # ``lo`` for a LONG, above ``hi`` for a SHORT). The break bar itself is excluded from that
    # lookback — one wick through the band is an event, not a history of the level being overhead.
    #
    # 2026-09-05: 판정 3봉 고정이 ``_accepted_break`` 의 (돌파봉, 최초 수용봉) 스캔으로 바뀌었다.
    # 두 인덱스를 그대로 돌려주므로 볼륨 detector 도 **같은 돌파봉**을 본다(두 detector 가 서로
    # 다른 봉을 근거로 같은 의견에 실리는 이원화 방지).
    lowest_before, highest_before = _prefix_extremes(series)
    candidates = []
    for level, side in [
        *((level, Side.LONG) for level in context.level_book.supports),
        *((level, Side.SHORT) for level in context.level_book.resistances),
    ]:
        if level.kind is not _LEVEL_KIND:
            continue
        found = _accepted_break(
            series,
            level,
            side,
            lowest_before=lowest_before,
            highest_before=highest_before,
            tolerance=tolerance,
            max_extension=max_extension,
        )
        if found is None:
            continue
        break_index, retest_index = found
        boundary = level.hi if side is Side.LONG else level.lo
        candidates.append(
            (
                abs(series[break_index].close - boundary),
                level,
                side,
                break_index,
                retest_index,
            )
        )
    if not candidates:
        # No S/R level of this kind was broken AND retest-accepted inside the scan window (or the
        # latest close has run past ``max_extension``) — the setup premise itself is absent.
        return abstain(context, "no_accepted_break")
    _, level, side, break_index, retest_index = min(candidates, key=lambda item: item[0])
    return series, level, side, break_index, retest_index


@dataclass(frozen=True)
class BreakoutAcceptanceDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "breakout_acceptance"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        setup = _setup(context)
        if setup is None:
            return None
        series, level, side, _break_index, retest_index = setup
        retest = series[retest_index]
        boundary = level.hi if side is Side.LONG else level.lo
        touch_price = retest.low if side is Side.LONG else retest.high
        tolerance = parameter(
            context,
            "breakout_retest_tolerance_fraction",
            0.003,
            lower=0.0,
            upper=0.03,
        )
        touch_distance = abs(touch_price - boundary) / max(
            level.hi - level.lo, boundary * tolerance
        )
        # 품질 혼합 가중(레벨 기반강도 vs 리테스트 근접) — 하드코드 0.60/0.40 승격(N9/N10).
        quality = clamp01(
            parameter(context, "breakout_level_strength_weight", 0.60, lower=0.0, upper=1.0)
            * level.base_strength
            + parameter(
                context, "breakout_retest_proximity_weight", 0.40, lower=0.0, upper=1.0
            )
            * (1.0 - clamp01(touch_distance))
        )
        minimum = parameter(
            context, "minimum_acceptance_quality", 0.65, lower=0.0, upper=1.0
        )
        if quality < minimum:
            # margin = measured / threshold (min-side guard): 1.0 = exactly at the floor.
            return abstain(
                context,
                "acceptance_quality_below_min",
                margin=quality / minimum if minimum > 0 else None,
            )
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=quality,
            # C9: 절대 가격(unc)을 [0,1] 로 읽던 버그 수정 — 무차원 정밀도 SSOT 사용.
            reliability=level_precision(level, scale_fraction=tolerance),
            facts={"event": "closed_break_retest_acceptance", "level_id": level.id},
            reason=f"closed breakout and retest accepted beyond {level.id}",
            anchor_id=level.id,
            invalidation_hint="closed return through the broken level after retest",
            ttl_seconds=_detection_ttl(context),
        )


@dataclass(frozen=True)
class BreakoutFlowQualityDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "breakout_flow_quality"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.VOLUME_FLOW

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id:
            return None
        setup = _setup(context)
        if setup is None:
            return None
        series, level, side, break_index, _retest_index = setup
        # 돌파봉 **직전 봉 앞**의 20봉이 baseline, 분자는 돌파봉 자신의 거래량 — 인덱스가
        # 절대 위치로 바뀌었을 뿐 종전 ``series[-23:-3]`` / ``series[-2]`` 와 같은 관계다.
        baseline_start = break_index - (_VOLUME_BASELINE_BARS + 1)
        if baseline_start < 0:
            return abstain(context, "volume_baseline_window_short")
        baseline = median_volume(series[baseline_start : break_index - 1])
        if baseline <= 0:
            return abstain(context, "volume_baseline_zero")
        ratio = series[break_index].volume / baseline
        minimum_ratio = parameter(
            context, "breakout_volume_ratio", 1.5, lower=1.0, upper=10.0
        )
        if ratio < minimum_ratio:
            # margin = measured / threshold (min-side guard): 1.0 = the break bar's volume sits
            # exactly on ``breakout_volume_ratio``, 0.67 = it needs a 1.5x relaxation.
            return abstain(
                context,
                "volume_ratio_below_min",
                margin=ratio / minimum_ratio if minimum_ratio > 0 else None,
            )
        # strength 형상(바닥 + 초과 볼륨 비율) 다이얼 — 하드코드 0.55/0.45 승격(N9/N10).
        strength = clamp01(
            parameter(context, "breakout_volume_strength_base", 0.55, lower=0.0, upper=1.0)
            + (ratio - minimum_ratio)
            / minimum_ratio
            * parameter(context, "breakout_volume_strength_span", 0.45, lower=0.0, upper=1.0)
        )
        # reliability = manifest 선언 다이얼 (레거시 패리티 0.72 — 하드코드에서 승격, T3 투어)
        reliability = parameter(
            context, "breakout_volume_reliability", 0.72, lower=0.0, upper=1.0
        )
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=strength,
            reliability=reliability,
            facts={"event": "breakout_volume_expansion", "volume_ratio": ratio, "level_id": level.id},
            reason=f"breakout volume expanded {ratio:.2f}x above median baseline",
            anchor_id=level.id,
            invalidation_hint="breakout acceptance fails without sustained flow",
            ttl_seconds=_detection_ttl(context),
        )


__all__ = ["BreakoutAcceptanceDetector", "BreakoutFlowQualityDetector"]
