"""IMP-375 / AB-0020 — 추세전환 단/장기 분류기 (G-REVERSAL).

주인님 /goal: "단기 추세전환인지 장기 추세전환 신호인지 파악하고 단기추세전환이면
진입한 단타 포지션 주의."

순수 결정론 모듈 — 부작용 없음, risk-path 미접촉. 단독 빌드·테스트·Codex quant 대상.
멀티 TF 캔들 → 단기(5m/15m) vs 장기(1h/4h/1d) 추세전환을 분류한다.

증거(결정론, 봇 표준 지표 재사용):
    1. EMA(fast/slow) cross  — technical.ema_series (tail-align 비교)
    2. swing 구조 파괴       — fractal pivot (HH/HL chain 깨짐)
    3. RSI 모멘텀 전환        — technical.rsi (50선 cross + 단순 divergence)
    4. 반전 캔들              — reversal_candle.detect_reversal_candles

lookahead 금지: 입력 캔들은 "종가 확정 봉"만(caller 책임). 내부에서 마지막 봉을 최신
확정봉으로 간주하고 그 이후를 참조하지 않는다(미래 봉 인덱싱 없음).
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import List, Optional, Sequence, Tuple

from engine.observe.analysis.indicators import find_swing_highs, find_swing_lows
from engine.observe.analysis.reversal_candle import detect_reversal_candles
from engine.observe.analysis.technical import ema_series, rsi

logger = logging.getLogger("crypto.engine.observe.analysis.trend_reversal")

# reversal_candle 가 long/short 양쪽에서 반환하는 비방향 패턴 — evidence 에서 제외(Codex S2-2).
_AMBIGUOUS_PATTERNS: Tuple[str, ...] = ("도지 캔들", "인사이드바")

# ── 증거 가중치 (합 = 1.0) ────────────────────────────────────────────────────
_W_EMA_CROSS = 0.40
_W_SWING_BREAK = 0.35
_W_RSI_SHIFT = 0.15
_W_REVERSAL_CANDLE = 0.10

# 한 TF 가 "전환"으로 인정되는 최소 강도 (증거 가중치 합).
_MIN_TF_STRENGTH = 0.30
# cross/구조파괴를 "최근"으로 보는 캔들 lookback.
_RECENT_BARS = 3
# fractal pivot 半窗 (좌우 N봉) — key_levels._detect_swings(5-bar)와 동일 철학.
_PIVOT_HALF = 2

BULLISH = "bullish_flip"
BEARISH = "bearish_flip"
NONE = "none"

KIND_NONE = "none"
KIND_EARLY = "early_warning"
KIND_CONFIRMED = "confirmed"

HORIZON_NONE = "none"
HORIZON_SHORT = "short_term"
HORIZON_LONG = "long_term"
HORIZON_BOTH = "both"

# TF → (fast, slow) EMA 기간. 단기=9/21, 장기=20/50 (봇 표준).
_SHORT_TFS: Tuple[str, ...] = ("5m", "15m")
_LONG_TFS: Tuple[str, ...] = ("1h", "4h", "1d")
_TF_EMA = {
    "5m": (9, 21),
    "15m": (9, 21),
    "1h": (20, 50),
    "4h": (20, 50),
    "1d": (20, 50),
}


@dataclass(frozen=True)
class TFReversalSignal:
    timeframe: str
    direction: str            # bullish_flip | bearish_flip | none
    strength: float           # 0..1 (지지 증거 가중치 합)
    evidence: Tuple[str, ...] = field(default_factory=tuple)


@dataclass(frozen=True)
class TrendReversalReport:
    kind: str                 # none | early_warning | confirmed
    horizon: str              # none | short_term | long_term | both
    direction: str            # none | bullish_flip | bearish_flip
    confidence: float         # 0..1
    short_direction: str = NONE
    short_strength: float = 0.0
    long_direction: str = NONE
    long_strength: float = 0.0
    per_tf: Tuple[TFReversalSignal, ...] = field(default_factory=tuple)
    evidence: Tuple[str, ...] = field(default_factory=tuple)

    @property
    def is_active(self) -> bool:
        return self.kind != KIND_NONE and self.direction != NONE

    @property
    def is_short_term(self) -> bool:
        return self.horizon in (HORIZON_SHORT, HORIZON_BOTH)

    @property
    def is_long_term(self) -> bool:
        return self.horizon in (HORIZON_LONG, HORIZON_BOTH)


# ── 내부: OHLC 원자정렬 ───────────────────────────────────────────────────────


def _to_float(value: object) -> Optional[float]:
    """float 강제 + NaN 거부. 실패 시 None."""
    try:
        f = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    if f != f:  # NaN
        return None
    return f


def _aligned_ohlc(
    candles: Sequence[object],
) -> Tuple[List[float], List[float], List[float]]:
    """close/high/low 를 캔들 단위로 원자 추출(Codex S2-4).

    한 캔들의 어느 필드라도 결측/NaN 이면 그 캔들을 통째로 제외 → close/high/low
    시계열 인덱스가 항상 동일 캔들을 가리키도록 정렬 보존(attr별 개별 필터 금지).
    """
    closes: List[float] = []
    highs: List[float] = []
    lows: List[float] = []
    for cd in candles:
        c = _to_float(getattr(cd, "close", None))
        h = _to_float(getattr(cd, "high", None))
        l = _to_float(getattr(cd, "low", None))
        if c is None or h is None or l is None:
            continue
        closes.append(c)
        highs.append(h)
        lows.append(l)
    return closes, highs, lows


# ── 내부: 증거 산출 ───────────────────────────────────────────────────────────


def _ema_cross_flip(closes: Sequence[float], fast: int, slow: int) -> Optional[str]:
    """최근 _RECENT_BARS 안에서 EMA(fast)가 EMA(slow)를 교차했으면 flip 방향 반환.

    tail-align: ema_series 는 길이가 입력과 다르고 fast/slow 가 서로 다르므로,
    두 시리즈를 꼬리(최신봉)에서 정렬해 동일 시점끼리 diff 를 본다.
    """
    if len(closes) < slow + _RECENT_BARS + 1:
        return None
    ef = ema_series(closes, fast)
    es = ema_series(closes, slow)
    n = min(len(ef), len(es))
    if n < _RECENT_BARS + 1:
        return None
    # diff[j] : 꼬리에서 j 번째(0=최신) 봉의 (fast - slow)
    diffs = [ef[len(ef) - 1 - j] - es[len(es) - 1 - j] for j in range(_RECENT_BARS + 1)]
    now = diffs[0]
    prior = diffs[_RECENT_BARS]  # lookback 시작점
    if now > 0 and prior < 0:
        return BULLISH
    if now < 0 and prior > 0:
        return BEARISH
    return None


def _find_pivots(
    highs: Sequence[float], lows: Sequence[float], half: int = _PIVOT_HALF
) -> Tuple[List[Tuple[int, float]], List[Tuple[int, float]]]:
    """fractal pivot high/low — 좌우 half 봉보다 극값인 중심봉. (index, price) 리스트.

    계산 SSOT = indicators.find_swing(strict=False — ==max(window) 관대 tie 거동과 동치, 레벨 SSOT 1-b).
    마지막 half 봉은 우측 확정이 안 돼 제외 — indicators range(left, n-right) 가드와 동일(lookahead 안전·확정만).
    """
    n = min(len(highs), len(lows))
    h = list(highs)[:n]
    lo = list(lows)[:n]
    pivot_highs = [(i, h[i]) for i in find_swing_highs(h, half, half, strict=False)]
    pivot_lows = [(i, lo[i]) for i in find_swing_lows(lo, half, half, strict=False)]
    return pivot_highs, pivot_lows


def _swing_structure_flip(
    highs: Sequence[float], lows: Sequence[float], closes: Sequence[float]
) -> Optional[str]:
    """확립된 추세 구조가 깨졌으면 flip 방향 반환 (Codex S2-3: 전체 HH/HL·LH/LL 확인).

    range noise 오판 방지를 위해 high·low **양쪽** 구조가 같은 방향을 확인할 때만 인정:
    - 상승추세(HH AND HL 확립) 에서 종가가 직전 확정 swing low 아래로 마감 → bearish_flip
    - 하락추세(LH AND LL 확립) 에서 종가가 직전 확정 swing high 위로 마감 → bullish_flip
    """
    if not closes:
        return None
    pivot_highs, pivot_lows = _find_pivots(highs, lows)
    if len(pivot_highs) < 2 or len(pivot_lows) < 2:
        return None
    last_close = closes[-1]
    last_high, prev_high = pivot_highs[-1][1], pivot_highs[-2][1]
    last_low, prev_low = pivot_lows[-1][1], pivot_lows[-2][1]

    highs_rising = last_high > prev_high   # HH
    lows_rising = last_low > prev_low      # HL
    highs_falling = last_high < prev_high  # LH
    lows_falling = last_low < prev_low     # LL

    # 상승추세(HH+HL) 확립 후 직전 swing low 하향 이탈
    if highs_rising and lows_rising and last_close < last_low:
        return BEARISH
    # 하락추세(LH+LL) 확립 후 직전 swing high 상향 돌파
    if highs_falling and lows_falling and last_close > last_high:
        return BULLISH
    return None


def detect_structure_shift(candles: Optional[Sequence[object]]) -> Optional[str]:
    """공개 MSS(Market Structure Shift) 래퍼 — 확립된 추세구조가 깨진 flip 방향. (Phase B2, blueprint §0).

    "bullish_flip"(하락구조 LH+LL → 직전 swing high 상향 돌파) / "bearish_flip"(상승구조 HH+HL →
    직전 swing low 하향 이탈) / None. blueprint §0 Structure Layer(추세와 독립 계층 — 추세보다 추세
    *전환 순간*이 돈). _swing_structure_flip 재사용(lookahead-safe: _find_pivots 우측 _PIVOT_HALF
    봉 제외). 데이터 부족/캔들 속성 추출 실패 시 None.
    """
    if not candles:
        return None
    try:
        highs = [float(getattr(c, "high")) for c in candles]
        lows = [float(getattr(c, "low")) for c in candles]
        closes = [float(getattr(c, "close")) for c in candles]
    except (TypeError, ValueError, AttributeError):
        return None
    return _swing_structure_flip(highs, lows, closes)


def _rsi_momentum_flip(closes: Sequence[float]) -> Optional[str]:
    """최근 _RECENT_BARS 안에서 RSI 가 50선을 교차했으면 모멘텀 전환 방향 반환.

    tail lookback: rsi(now) vs rsi(_RECENT_BARS 전) 의 50 기준 부호 변화.
    1봉만 보면 점진 추세전환을 놓치므로 EMA cross 와 동일한 lookback 폭을 쓴다.
    """
    if len(closes) < 15 + _RECENT_BARS:  # rsi(14)=최소 15개 + lookback
        return None
    rsi_now = rsi(closes, 14)
    rsi_back = rsi(closes[:-_RECENT_BARS], 14)
    if rsi_now is None or rsi_back is None:
        return None
    if rsi_back < 50.0 <= rsi_now:
        return BULLISH
    if rsi_back > 50.0 >= rsi_now:
        return BEARISH
    return None


def _reversal_candle_flip(candles: Sequence[object]) -> Optional[str]:
    """반전 캔들 패턴 → flip 방향 (corroboration).

    Codex S2-2: doji/inside bar 는 long/short 양쪽에서 반환되어 방향성이 없으므로
    제외. 방향성 패턴이 한쪽에서만 나올 때만 인정(양쪽 동시 = 모호 → None).
    """
    seq = list(candles)
    if len(seq) < 3:
        return None
    longp = [p for p in detect_reversal_candles(seq, "long") if p not in _AMBIGUOUS_PATTERNS]
    shortp = [p for p in detect_reversal_candles(seq, "short") if p not in _AMBIGUOUS_PATTERNS]
    if longp and not shortp:
        return BULLISH
    if shortp and not longp:
        return BEARISH
    return None


# ── 내부: TF 단위 분류 ────────────────────────────────────────────────────────


def _classify_tf(timeframe: str, candles: Sequence[object]) -> Optional[TFReversalSignal]:
    """한 TF 의 캔들 → TFReversalSignal. 데이터 부족이면 None."""
    fast, slow = _TF_EMA.get(timeframe, (20, 50))
    closes, highs, lows = _aligned_ohlc(candles)
    if len(closes) < slow + 1:
        return None

    # (가중치, 방향) 증거 수집
    weighted: List[Tuple[float, str, str]] = []  # (weight, direction, label)
    ema_dir = _ema_cross_flip(closes, fast, slow)
    if ema_dir:
        weighted.append((_W_EMA_CROSS, ema_dir, f"ema{fast}/{slow}_cross"))
    swing_dir = _swing_structure_flip(highs, lows, closes)
    if swing_dir:
        weighted.append((_W_SWING_BREAK, swing_dir, "swing_break"))
    rsi_dir = _rsi_momentum_flip(closes)
    if rsi_dir:
        weighted.append((_W_RSI_SHIFT, rsi_dir, "rsi50_cross"))
    candle_dir = _reversal_candle_flip(candles)
    if candle_dir:
        weighted.append((_W_REVERSAL_CANDLE, candle_dir, "reversal_candle"))

    if not weighted:
        return TFReversalSignal(timeframe, NONE, 0.0, tuple())

    bull = sum(w for w, d, _ in weighted if d == BULLISH)
    bear = sum(w for w, d, _ in weighted if d == BEARISH)
    if bull == bear:
        return TFReversalSignal(timeframe, NONE, 0.0, tuple())
    direction = BULLISH if bull > bear else BEARISH
    strength = bull if direction == BULLISH else bear
    evidence = tuple(label for _, d, label in weighted if d == direction)
    if strength < _MIN_TF_STRENGTH:
        return TFReversalSignal(timeframe, NONE, round(strength, 3), evidence)
    return TFReversalSignal(timeframe, direction, round(strength, 3), evidence)


def _aggregate_group(
    signals: Sequence[TFReversalSignal],
) -> Tuple[str, float, int]:
    """그룹(short/long) 내 동일방향 합의 → (direction, mean_strength, agree_count)."""
    active = [s for s in signals if s.direction != NONE]
    if not active:
        return NONE, 0.0, 0
    bull = [s for s in active if s.direction == BULLISH]
    bear = [s for s in active if s.direction == BEARISH]
    if len(bull) == len(bear):
        # 동률 충돌 → 강도 합으로 결정
        bull_s = sum(s.strength for s in bull)
        bear_s = sum(s.strength for s in bear)
        if bull_s == bear_s:
            return NONE, 0.0, 0
        winners = bull if bull_s > bear_s else bear
    else:
        winners = bull if len(bull) > len(bear) else bear
    direction = winners[0].direction
    mean_strength = sum(s.strength for s in winners) / len(winners)
    return direction, round(mean_strength, 3), len(winners)


def classify_trend_reversal(
    *,
    candles_5m: Optional[Sequence[object]] = None,
    candles_15m: Optional[Sequence[object]] = None,
    candles_1h: Optional[Sequence[object]] = None,
    candles_4h: Optional[Sequence[object]] = None,
    candles_1d: Optional[Sequence[object]] = None,
) -> TrendReversalReport:
    """멀티 TF 캔들 → 추세전환 단/장기 분류.

    데이터 부족 TF 는 자동 skip. 어떤 TF 도 전환 신호 없으면 kind=none.

    Returns:
        TrendReversalReport (frozen). 부작용 없음.
    """
    tf_candles = {
        "5m": candles_5m, "15m": candles_15m,
        "1h": candles_1h, "4h": candles_4h, "1d": candles_1d,
    }
    per_tf: List[TFReversalSignal] = []
    for tf, candles in tf_candles.items():
        if not candles:
            continue
        sig = _classify_tf(tf, candles)
        if sig is not None:
            per_tf.append(sig)

    short_sigs = [s for s in per_tf if s.timeframe in _SHORT_TFS]
    long_sigs = [s for s in per_tf if s.timeframe in _LONG_TFS]

    short_dir, short_strength, short_n = _aggregate_group(short_sigs)
    long_dir, long_strength, long_n = _aggregate_group(long_sigs)

    short_active = short_dir != NONE
    long_active = long_dir != NONE

    # horizon
    if short_active and long_active:
        horizon = HORIZON_BOTH
    elif short_active:
        horizon = HORIZON_SHORT
    elif long_active:
        horizon = HORIZON_LONG
    else:
        horizon = HORIZON_NONE

    # kind: 장기 합의 ≥2 또는 단기 양 TF(2개) 합의 = confirmed, 그 외 active = early_warning
    short_confirmed = short_active and short_n >= 2
    long_confirmed = long_active and long_n >= 2
    if not (short_active or long_active):
        kind = KIND_NONE
    elif short_confirmed or long_confirmed:
        kind = KIND_CONFIRMED
    else:
        kind = KIND_EARLY

    # overall direction & confidence: 활성 horizon 중 강도·합의수 높은 쪽 우선
    if horizon == HORIZON_NONE:
        direction = NONE
        confidence = 0.0
    elif horizon == HORIZON_SHORT:
        direction, confidence = short_dir, short_strength
    elif horizon == HORIZON_LONG:
        direction, confidence = long_dir, long_strength
    else:  # both
        # 장기 구조전환이 더 의미 크므로 합의수 우선, 동률이면 강도
        if long_n > short_n or (long_n == short_n and long_strength >= short_strength):
            direction, confidence = long_dir, long_strength
        else:
            direction, confidence = short_dir, short_strength
        # Codex S2-1: short·long 이 같은 방향일 때만 합의 폭만큼 가산(상한 1.0).
        # 충돌(반대 방향)이면 우세 horizon 강도만 사용 — 반대 합의를 confidence 로 더하지 않음.
        if short_dir == long_dir:
            confidence = min(1.0, round(confidence + 0.1 * min(short_n, long_n), 3))

    evidence: List[str] = []
    for s in per_tf:
        if s.direction != NONE:
            evidence.append(f"{s.timeframe}:{s.direction}({','.join(s.evidence)})")

    return TrendReversalReport(
        kind=kind,
        horizon=horizon,
        direction=direction,
        confidence=round(float(confidence), 3),
        short_direction=short_dir,
        short_strength=short_strength,
        long_direction=long_dir,
        long_strength=long_strength,
        per_tf=tuple(per_tf),
        evidence=tuple(evidence),
    )
