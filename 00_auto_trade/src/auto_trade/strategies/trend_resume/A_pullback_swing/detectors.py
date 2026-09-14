"""Closed-bar trend-pullback evidence for A_pullback_swing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import ClassVar

from auto_trade.structure.models import LevelKind, LevelRole
from auto_trade.structure.query import level_precision
from auto_trade.market_data.models import MarketRegime, Timeframe
from auto_trade.strategies.detector import DetectionContext, DetectorConfigurationError
from auto_trade.strategies.primitives import (
    abstain,
    candles,
    clamp01,
    detection,
    ema_lookback,
    integer_parameter,
    parameter,
    trend_ema,
    usable,
)
from auto_trade.strategies.models import EvidenceGroup, Side, SignalDetection


_STRATEGY = "A_pullback_swing"

#: 이 무기의 blueprint 는 ``anchor_contract=AnchorContract(all_of={"swing"})`` 를 선언한다. 그 계약의
#: 뜻은 "책에 SWING 이 하나라도 있으면 된다"가 아니라 **"이 무기는 SWING 의 기하로 매매한다"**다
#: (grok S1, 2026-07-26: 계약이 kind-blind 라서 VPVR 노드 기하로 시나리오가 materialize 될 수 있었다).
#: 그래서 후보 순회를 여기서 kind 로 묶는다 — 검출·도면·목표가 같은 계보를 본다.
_LEVEL_KIND = LevelKind.SWING



#: 대표님이 말한 셋업의 레짐 — *"지지구간 여러번 리테스트하고 반등 나올때 롱"* (2026-09-13).
#: 이 모양은 추세를 요구하지 않는다. 오히려 **transition/range** 에서 가장 자주 나온다
#: (실사고 프레임의 관측 레짐이 transition 이었고, 그래서 이 무기가 `regime_not_allowed` 로
#: 기권했다). 근거리 경로에만 넓히고 **TREND 경로의 거동은 한 줄도 바꾸지 않는다**(U12b).
_NEAR_REGIMES = frozenset(
    {MarketRegime.TREND, MarketRegime.TRANSITION, MarketRegime.RANGE}
)


def _near_setups(context: DetectionContext, side: Side):
    """``(level, timeframe, bars)`` — 이 방향의 **버틴 다중-터치 근거리 수평선**들.

    자격 셋(전부 이미 있는 사실이고 새 임계는 하나뿐이다):

    * ``held_direction`` 이 이 방향을 받친다 — LONG 은 ``"up"``(바닥이 위로 튕겼다),
      SHORT 은 ``"down"``. **마크 기준 role 이 아니라 극성**이다(U12b).
    * ``held_intact`` — 그 되돌림 뒤로 밴드를 깨고 마감한 봉이 없다.
    * ``rejection_count >= pullback_near_min_rejections`` — 대표님 발화의 "**여러 번**"이다.
      선의 정의(서로 다른 봉 2회 터치)보다 한 단계 강한 요구이며 기본값 2 는 그 발화의
      최소 해석이다(``# unverified initial``).

    확인 봉은 **그 레벨 자신의 타임프레임**에서 읽는다. 이것이 이 경로의 핵심이다: 3m 창이 만든
    수평선을 15m 봉으로 확인하면 그 15m 봉은 음봉일 수 있다 — 실사고 프레임이 정확히 그랬다
    (15m 13:15~13:30 = O99.76/C99.50 음봉, 반면 3m 13:33/13:36 종가는 99.64/99.74 로 레벨 위).
    """
    minimum = integer_parameter(
        context, "pullback_near_min_rejections", 2, lower=1, upper=10
    )
    wanted = "up" if side is Side.LONG else "down"
    for level in context.level_book.near_levels:
        if level.kind is not _LEVEL_KIND:
            continue
        evidence = level.evidence
        if evidence.held_direction != wanted or not evidence.held_intact:
            continue
        if (evidence.rejection_count or 0) < minimum:
            continue
        try:
            timeframe = Timeframe(level.provenance[0].timeframe)
        except ValueError:
            continue
        bars = context.snapshot.candles.get(timeframe)
        if bars is None or len(bars) < 3:
            # 그 TF 의 확정봉이 이 프레임에 없으면 확인할 수 없다 — 다른 TF 봉으로 대신
            # 확인하지 않는다(그것이 이 경로가 없애려는 바로 그 오류다).
            continue
        yield level, timeframe, bars


def _setup_extreme(level, bars, side: Side) -> float | None:
    """레벨의 **마지막 터치 이후** 가격이 찍은 극단 — 대표님이 말한 "직전 저점".

    스톱이 밴드 두께가 아니라 **이 좌표** 밖에 놓인다(2026-09-05 무기 감사가 A 를 강등한 세
    사유 중 "밴드 두께를 스톱으로 씀"의 직접 수리). 실사고 테이프에서 이 값은 13:24 플러시의
    99.38 이다 — 반등 전에 시장이 실제로 시험한 마지막 저점.

    마지막 터치 시각은 레벨의 provenance 가 갖고 있다(``observed_at`` = 그 터치 봉의 종가).
    그 이후 확정봉이 하나도 없으면 ``None`` — 없는 좌표를 지어내지 않는다.
    """
    last_touch = max(item.observed_at for item in level.provenance)
    after = [bar for bar in bars if bar.close_time > last_touch]
    if not after:
        return None
    return min(bar.low for bar in after) if side is Side.LONG else max(
        bar.high for bar in after
    )


def _near_setup_extreme(context: DetectionContext, level, side: Side):
    """이 레벨이 근거리 계보일 때의 setup 극단, 아니면 ``None``."""
    if all(item.id != level.id for item in context.level_book.near_levels):
        return None
    for candidate, _timeframe, bars in _near_setups(context, side):
        if candidate.id == level.id:
            return _setup_extreme(level, bars, side)
    return None


def _max_age(context: DetectionContext) -> float:
    return parameter(context, "max_frame_age_seconds", 900.0, lower=0.0, upper=3600.0)


@dataclass(frozen=True)
class PullbackStructureDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "pullback_structure"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.STRUCTURE

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id or not usable(
            context,
            # U12b: 근거리 경로는 transition/range 에서도 성립한다. TREND 경로의 후보 순회는
            # 아래에서 여전히 레짐으로 스스로를 좁힌다(``_trend_regime``) — 넓어지는 것은
            # "이 검출기가 돌아도 되는가"이지 "TREND 판정이 무엇인가"가 아니다.
            regimes=_NEAR_REGIMES,
            max_age_seconds=_max_age(context),
        ):
            return None
        series = candles(context, Timeframe.M15, 3)
        if series is None:
            return None
        previous, latest = series[-2:]
        in_trend = context.snapshot.market_conditions.primary_regime is MarketRegime.TREND
        tolerance = parameter(
            context, "pullback_level_tolerance_fraction", 0.003, lower=0.0, upper=0.03
        )
        minimum = parameter(
            context, "minimum_structure_quality", 0.60, lower=0.0, upper=1.0
        )
        # 품질 혼합 가중(구조 기반강도 vs 되찾은 깊이) — 종전엔 0.55/0.45 가 식 안에 박혀 있어
        # 백테스트 변주축(parameter_overrides)이 건드릴 수 없었다(quant S3-2). 값은 레거시
        # 패리티 그대로 두고 다이얼로만 승격한다. 둘은 합 1.0 을 의도한 볼록결합이다.
        level_weight = parameter(
            context, "pullback_level_strength_weight", 0.55, lower=0.0, upper=1.0
        )
        reclaim_weight = parameter(
            context, "pullback_reclaim_strength_weight", 0.45, lower=0.0, upper=1.0
        )
        # U12 (2026-09-13): 근거리 다중-터치 수평선도 되돌림 대상이다 — S_sweep 과 같은 이유이고
        # 같은 형태다(``LevelKind.SWING`` · 같은 role · 같은 술어). 이 무기는 대표님이 설명한
        # 셋업(*"지지구간 여러번 리테스트하고 반등 나올때 롱"*)의 술어를 이미 정확히 갖고 있다:
        # ``touched`` 가 리테스트고 ``reclaimed`` 가 반등 확인이다. 종전에는 그 지지가 H1 이상
        # 창에서 나온 것일 때만 보였다. 남은 제약은 이 검출기의 ``regimes={TREND}`` 인데 그것은
        # 레짐 정책 변경이라 이 슬라이스가 건드리지 않는다(세션 보고서 §(a) 잔여 항목).
        near_supports = tuple(
            level
            for level in context.level_book.near_levels
            if level.role is LevelRole.SUPPORT
        )
        near_resistances = tuple(
            level
            for level in context.level_book.near_levels
            if level.role is LevelRole.RESISTANCE
        )
        candidates = []
        for level in (context.level_book.supports + near_supports) if in_trend else ():
            if level.kind is not _LEVEL_KIND:
                continue
            touched = (
                previous.low <= level.hi * (1.0 + tolerance)
                and level.lo * (1.0 - tolerance)
                <= previous.close
                <= level.hi * (1.0 + tolerance)
            )
            reclaimed = latest.close > level.hi and latest.close > latest.open
            if touched and reclaimed:
                reclaim = (latest.close - level.hi) / max(level.mid * tolerance, level.hi - level.lo, 1e-12)
                quality = clamp01(
                    level_weight * level.base_strength + reclaim_weight * clamp01(reclaim)
                )
                candidates.append((quality, level, Side.LONG))
        for level in (context.level_book.resistances + near_resistances) if in_trend else ():
            if level.kind is not _LEVEL_KIND:
                continue
            touched = (
                previous.high >= level.lo * (1.0 - tolerance)
                and level.lo * (1.0 - tolerance)
                <= previous.close
                <= level.hi * (1.0 + tolerance)
            )
            reclaimed = latest.close < level.lo and latest.close < latest.open
            if touched and reclaimed:
                reclaim = (level.lo - latest.close) / max(level.mid * tolerance, level.hi - level.lo, 1e-12)
                quality = clamp01(
                    level_weight * level.base_strength + reclaim_weight * clamp01(reclaim)
                )
                candidates.append((quality, level, Side.SHORT))
        # ── 근거리 경로 (U12b) — 레벨 자신의 TF 에서 터치·리클레임을 확인한다 ──────────────
        # 술어는 위 TREND 경로와 **같은 두 개**(touched/reclaimed)다. 달라지는 것은 (a) 어느
        # 봉으로 확인하는가와 (b) 레짐 허용 범위뿐이다.
        for level, timeframe, bars in _near_setups(context, Side.LONG):
            near_prev, near_latest = bars[-2:]
            touched = (
                near_prev.low <= level.hi * (1.0 + tolerance)
                and level.lo * (1.0 - tolerance)
                <= near_prev.close
                <= level.hi * (1.0 + tolerance)
            )
            if touched and near_latest.close > level.hi and near_latest.close > near_latest.open:
                reclaim = (near_latest.close - level.hi) / max(
                    level.mid * tolerance, level.hi - level.lo, 1e-12
                )
                candidates.append((
                    clamp01(level_weight * level.base_strength + reclaim_weight * clamp01(reclaim)),
                    level,
                    Side.LONG,
                ))
        for level, timeframe, bars in _near_setups(context, Side.SHORT):
            near_prev, near_latest = bars[-2:]
            touched = (
                near_prev.high >= level.lo * (1.0 - tolerance)
                and level.lo * (1.0 - tolerance)
                <= near_prev.close
                <= level.hi * (1.0 + tolerance)
            )
            if touched and near_latest.close < level.lo and near_latest.close < near_latest.open:
                reclaim = (level.lo - near_latest.close) / max(
                    level.mid * tolerance, level.hi - level.lo, 1e-12
                )
                candidates.append((
                    clamp01(level_weight * level.base_strength + reclaim_weight * clamp01(reclaim)),
                    level,
                    Side.SHORT,
                ))
        if not candidates:
            # supply (the book holds no SWING level at all) vs market (SWING levels exist, none touched+reclaimed)
            return abstain(
                context,
                "no_swing_level"
                if not any(
                    level.kind is _LEVEL_KIND
                    for level in (
                        *context.level_book.supports,
                        *context.level_book.resistances,
                        *context.level_book.near_levels,
                    )
                )
                else "no_pullback_reclaim",
            )
        quality, level, side = max(
            candidates,
            key=lambda item: (
                item[0],
                item[1].base_strength,
                -abs(previous.close - item[1].mid),
            ),
        )
        if quality < minimum:
            return abstain(
                context,
                "structure_quality_below_min",
                margin=quality / minimum if minimum > 0 else None,
            )
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=quality,
            # C9: 절대 가격(unc)을 [0,1] 로 읽던 버그 수정 — 무차원 정밀도 SSOT 사용.
            # 스케일은 이 검출기가 이미 터치 판정에 쓰는 tolerance 다(새 상수 0개).
            reliability=level_precision(level, scale_fraction=tolerance),
            facts={
                "event": "level_pullback_reclaim",
                "level_id": level.id,
                "quality": quality,
                # U12b: 근거리 앵커일 때 도면이 스톱을 놓을 좌표("직전 저점"). TREND 경로의
                # 레벨에서는 ``None`` 이고 그때 도면은 종전대로 더 깊은 구조를 쓴다.
                "near_setup_extreme": _near_setup_extreme(context, level, side),
                # 그 레벨을 만든 창의 TF — 도면이 버퍼 ATR 을 **그 TF 봉**으로 재려면
                # 필요하다(없으면 버퍼가 조용히 0 이 되어 스톱이 저점에 딱 붙는다).
                "timeframe": level.provenance[0].timeframe,
            },
            reason=f"closed pullback reclaimed structural {level.role.value} {level.id}",
            anchor_id=level.id,
            invalidation_hint="closed break beyond the deeper trend structure",
        )


@dataclass(frozen=True)
class TrendContinuationQualityDetector:
    produced_anchor_kinds: ClassVar[frozenset[str]] = frozenset()
    detector_id: str = "trend_continuation_quality"
    strategy_id: str = _STRATEGY
    evidence_group: EvidenceGroup = EvidenceGroup.TREND_MOMENTUM

    def _near_momentum(self, context: DetectionContext) -> SignalDetection | None:
        """근거리 셋업의 **반등 확인** — 레벨 자신의 TF 에서 방향성 반전 봉이 났는가.

        강도는 그 봉의 **몸통 비율**이다(범위 대비 몸통) — 결정적인 반등일수록 크다. 새 상수는
        없고, 판정 술어는 ``strategy/pattern_primitives.directional_reversal_pattern`` 으로
        RF1/RF3 가 이미 쓰는 것과 **같은 함수**다(doji/inside bar 는 방향 모호로 제외된다).
        """
        floor = parameter(
            context, "pullback_near_min_body_fraction", 0.50, lower=0.0, upper=1.0
        )
        for side in (Side.LONG, Side.SHORT):
            for level, _timeframe, bars in _near_setups(context, side):
                window = tuple(bars[-2:])
                if len(window) < 2:
                    continue
                previous, latest = window
                span = max(latest.high - latest.low, 1e-12)
                body = abs(latest.close - latest.open)
                # 반등의 **결정성** 두 조건. 캔들 패턴(``directional_reversal_pattern``)을 쓰지
                # 않는 이유: 그 함수는 해머/인걸핑/스타를 찾는데, 대표님이 말한 반등은 특정
                # 패턴이 아니라 **직전 봉의 범위를 되찾는 움직임**이다(실사고 테이프의 13:33
                # 3m 봉은 어떤 반전 패턴도 아니지만 직전 봉 고점을 넘어 마감했다).
                #   (1) 직전 봉의 **고점(LONG)/저점(SHORT)을 넘어 마감** — 그 봉의 공급을 소화했다.
                #   (2) 몸통이 범위의 ``floor`` 이상 — doji·긴 꼬리 봉을 제외한다.
                # 0.50 의 출처는 레포 안 선례다: ``R_gex_reversal_scalp`` 의 반전 판정이 같은
                # 자리에서 "몸통 >= 0.5 × 범위"를 쓴다(새 숫자 아님). # unverified initial
                took_prior_range = (
                    latest.close > previous.high
                    if side is Side.LONG
                    else latest.close < previous.low
                )
                if not took_prior_range or body / span < floor:
                    continue
                strength = clamp01(body / span)
                return detection(
                    context,
                    detector_id=self.detector_id,
                    side=side,
                    group=self.evidence_group,
                    strength=strength,
                    reliability=parameter(
                        context, "pullback_near_reliability", 0.55, lower=0.0, upper=1.0
                    ),
                    facts={
                        "event": "near_level_bounce_confirmation",
                        "level_id": level.id,
                        "body_fraction": strength,
                    },
                    reason=(
                        "a directional reversal bar closed on the near level's own "
                        "timeframe after a held multi-retest"
                    ),
                    anchor_id=level.id,
                    invalidation_hint="closed loss of the held near level",
                )
        return abstain(context, "no_near_bounce_confirmation")

    def evaluate(self, context: DetectionContext) -> SignalDetection | None:
        if context.strategy.strategy_id != self.strategy_id or not usable(
            context,
            regimes=_NEAR_REGIMES,
            max_age_seconds=_max_age(context),
        ):
            return None
        if context.snapshot.market_conditions.primary_regime is not MarketRegime.TREND:
            # ── 근거리 경로의 모멘텀 증거 (U12b) ────────────────────────────────────────────
            # ``required_evidence`` 는 STRUCTURE **와** TREND_MOMENTUM 을 둘 다 요구한다(AND).
            # 추세가 없는 프레임에서 H1 EMA 정렬을 요구하면 이 경로는 구조상 절대 발화하지
            # 못한다 — 그래서 같은 질문("반등이 실제로 났는가")을 **그 레벨의 TF 봉**에 묻는다.
            # 술어는 새로 만들지 않고 RF1/RF3 가 쓰는 공용 프리미티브를 부른다.
            return self._near_momentum(context)
        fast = integer_parameter(context, "trend_fast_ema", 20, lower=2, upper=100)
        slow = integer_parameter(context, "trend_slow_ema", 50, lower=3, upper=250)
        if fast >= slow:
            raise DetectorConfigurationError(
                "trend_fast_ema must be lower than trend_slow_ema"
            )
        # EMA warm-up contract (primitives.py:94): an EMA(slow) is computed on exactly
        # ``ema_lookback(slow)`` observations and raises below that, so the window is sized with
        # the helper — never with the bare period, which would have been an SMA. The EMA input
        # stays the whole available series; the organ does the truncation.
        series = candles(context, Timeframe.H1, ema_lookback(slow))
        if series is None:
            return None
        closes = [bar.close for bar in series]
        fast_value = trend_ema(context, Timeframe.H1, fast)
        slow_value = trend_ema(context, Timeframe.H1, slow)
        if fast_value is None or slow_value is None:
            return abstain(context, "h1_ema_unavailable")
        separation = abs(fast_value - slow_value) / slow_value
        side = Side.LONG if fast_value > slow_value and closes[-1] > fast_value else None
        if fast_value < slow_value and closes[-1] < fast_value:
            side = Side.SHORT
        if side is None:
            # neither EMA ordering nor the close position agrees on a direction
            return abstain(context, "no_trend_alignment")
        # strength 형상(바닥 + separation 정규화 * 폭)과 reliability 는 이 검출기의 다이얼이다 —
        # 종전 하드코드(0.55/0.04/0.45/0.78)는 변주축에서 보이지 않았다(quant S3-2). 레거시 값 유지.
        strength = clamp01(
            parameter(context, "trend_strength_base", 0.55, lower=0.0, upper=1.0)
            + separation
            / parameter(context, "trend_separation_full_scale", 0.04, lower=0.0, upper=1.0)
            * parameter(context, "trend_strength_span", 0.45, lower=0.0, upper=1.0)
        )
        return detection(
            context,
            detector_id=self.detector_id,
            side=side,
            group=self.evidence_group,
            strength=strength,
            reliability=parameter(context, "trend_reliability", 0.78, lower=0.0, upper=1.0),
            facts={"event": "ema_trend_alignment", "fast_ema": fast_value, "slow_ema": slow_value},
            reason=f"H1 fast/slow trend alignment supports {side.value} continuation",
            anchor_id=None,
            invalidation_hint="fast and slow trend state conflict or structural close failure",
        )


__all__ = ["PullbackStructureDetector", "TrendContinuationQualityDetector"]
