"""HTF Swing Failure 시그널 엔진.

전략:
- 4h 캔들에서 최근 N봉(20봉) 스윙 고점을 직전 봉이 돌파(high > swing_high)했으나
  현재 봉 close가 swing_high 아래로 재진입 → SHORT (돌파 실패)
- 4h 캔들에서 최근 N봉(20봉) 스윙 저점을 직전 봉이 하향 돌파했으나
  현재 봉 close가 swing_low 위로 재진입 → LONG (하향 돌파 실패)

추가 조건:
- 15m RSI 방향 확인 (롱: RSI > 35, 숏: RSI < 65) — 극단값은 차단
- ATR 기반 SL/TP (스윙 고/저점 기준 SL, TP1 = 1.5R, TP2 = 2.5R)
- Confluence 블록 통과

타임프레임 의존: candles_4h (최소 25봉), candles_15m (최소 50봉)
trade_style = "swing" (4h 기반 = 큰 폭 기대)
engine_name = "HTFSwingFailure"

Al Brooks(Failed Breakout), SMC(Inducement + Sweep) 문헌 기반.
R5-A: memory/feedback_signal_diversity.md 정책 부합 — 독립 시그널 엔진.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Dict, List, Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.technical import rsi as calc_rsi, wilder_atr
from engine.observe.scanner.market_data import Candle, MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal

logger = logging.getLogger(__name__)


_LOOKBACK_4H = 20       # 20봉 = 약 80시간(3.3일) — 의미있는 단기 구조
_MIN_BARS_4H = 25       # 최소 4h 봉 수 (lookback + 여유)
_MIN_BARS_15M = 50      # RSI 계산용 최소 15m 봉 수

_RSI_LONG_MIN = 35.0    # 롱: RSI가 이 이상이어야 진입 (과매도 탈출 중인 경우 차단)
_RSI_SHORT_MAX = 65.0   # 숏: RSI가 이 이하여야 진입 (과매수 탈출 중인 경우 차단)

_ATR_SL_BUFFER = 0.3    # SL = 스윙 고/저점 ± (버퍼 × ATR4h)
_TP1_R = 1.5            # TP1 = 1.5R
_TP2_R = 2.5            # TP2 = 2.5R


def _swing_high(candles_4h: List[Candle], lookback: int) -> float:
    """직전 봉(-2) 제외, 그 이전 lookback개 구간의 최고 high.

    직전 봉(-2)이 돌파 후보이므로 해당 봉도 제외하고,
    [-lookback-2 ~ -2) 범위(총 lookback개)에서 max(high)를 반환.
    현재 봉(-1)과 직전 봉(-2) 모두 제외한 뒤 lookback개를 기준으로 삼음.
    """
    window = candles_4h[-(lookback + 2):-2]
    return max(c.high for c in window)


def _swing_low(candles_4h: List[Candle], lookback: int) -> float:
    """직전 봉(-2) 제외, 그 이전 lookback개 구간의 최저 low."""
    window = candles_4h[-(lookback + 2):-2]
    return min(c.low for c in window)


class HTFSwingFailureEngine:
    """4h 스윙 고/저점 돌파 실패 패턴 → 반전 진입.

    4h 캔들 단위 쿨다운: 같은 4h 직전봉 타임스탬프에서 이미 시그널을 냈으면 재발동 금지.
    1h 백테스트에서 4h 조건이 4봉 연속 재평가되어 체인이 쌓이는 현상을 방지.
    """

    def __init__(self) -> None:
        # symbol → 마지막 신호를 발동한 4h 직전봉(prev_4h) 타임스탬프
        self._last_4h_ts: Dict[str, datetime] = {}

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        # 심볼 제한

        # 봉 수 최소 조건
        if len(snapshot.candles_4h) < _MIN_BARS_4H:
            return None
        if len(snapshot.candles_15m) < _MIN_BARS_15M:
            return None

        # Confluence 분석 (킬 스위치 등)
        analysis = analyze_snapshot(snapshot)
        if analysis.block_long and analysis.block_short:
            return None

        # 4h ATR (SL 계산에 사용)
        atr_4h = wilder_atr(snapshot.candles_4h, 14)
        if atr_4h is None or atr_4h <= 0:
            return None

        # 4h 스윙 고/저점
        swing_h = _swing_high(snapshot.candles_4h, _LOOKBACK_4H)
        swing_l = _swing_low(snapshot.candles_4h, _LOOKBACK_4H)

        # 4h 직전 봉(-2), 현재 봉(-1)
        prev_4h = snapshot.candles_4h[-2]
        last_4h = snapshot.candles_4h[-1]

        # ── 4h 캔들 단위 쿨다운 ──
        # 같은 4h 직전봉(prev_4h)에서 이미 시그널을 발동했으면 재발동 금지.
        # 1h 백테스트에서 4h 조건이 4봉 연속 재평가되어 AlBrooks 체인이 쌓이는 문제 방지.
        last_ts = self._last_4h_ts.get(snapshot.symbol)
        if last_ts is not None and last_ts == prev_4h.timestamp:
            return None

        # 돌파 실패 감지
        short_failure = prev_4h.high > swing_h and last_4h.close < swing_h
        long_failure = prev_4h.low < swing_l and last_4h.close > swing_l

        if not short_failure and not long_failure:
            return None

        # 15m RSI (약한 방향 필터)
        closes_15m = [c.close for c in snapshot.candles_15m]
        rsi15 = calc_rsi(closes_15m, 14)

        # 진입 가격 = 현재 4h봉 close (또는 mark_price)
        entry = last_4h.close

        # ── SHORT: 스윙 고점 돌파 실패 ──
        if short_failure and not analysis.block_short:
            # RSI 필터: 이미 65 이상 과매수라면 숏 진입 불리
            if rsi15 is not None and rsi15 >= _RSI_SHORT_MAX:
                return None

            sl = swing_h + _ATR_SL_BUFFER * atr_4h
            risk = sl - entry
            if risk <= 0:
                return None

            tp1 = entry - _TP1_R * risk
            tp2 = entry - _TP2_R * risk

            rsi_note = f"15m RSI={rsi15:.0f}" if rsi15 is not None else "RSI 미산출"
            # 심화 배치5 (IMP-265): swing-failure graded 조건 emit (측정봉 4h[-2]침범/[-1]회복 일치).
            from trade.strategy.engines.setup_primitives import swing_failure_conditions
            _setup_cond = swing_failure_conditions(
                penetration=prev_4h.high - swing_h,
                reversal_close=swing_h - last_4h.close,
                atr=atr_4h,
                rsi=rsi15 if rsi15 is not None else 50.0,
                side="short",
            )
            logger.debug(
                "HTFSwingFailure SHORT: symbol=%s swing_h=%.1f prev_high=%.1f close=%.1f",
                snapshot.symbol, swing_h, prev_4h.high, last_4h.close,
            )
            self._last_4h_ts[snapshot.symbol] = prev_4h.timestamp
            return TradeSignal(
                symbol=snapshot.symbol,
                side="short",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"HTF swing failure short; swing_high={swing_h:.1f},"
                    f" prev_high={prev_4h.high:.1f}"
                ),
                analysis_score=min(100, analysis.score + 5),  # IMP-256: clamp ≤100
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="swing",
                engine_name="HTFSwingFailure",
                entry_factors=(
                    f"4h 스윙 고점({swing_h:.1f}) 돌파 실패",
                    f"직전 4h봉 high={prev_4h.high:.1f} 돌파 후 close={last_4h.close:.1f} 복귀",
                    f"4h ATR={atr_4h:.1f}",
                    rsi_note,
                ),
                setup_conditions=_setup_cond,
            )

        # ── LONG: 스윙 저점 하향 돌파 실패 ──
        if long_failure and not analysis.block_long:
            # RSI 필터: 이미 35 이하 과매도라면 롱 진입 불리
            if rsi15 is not None and rsi15 <= _RSI_LONG_MIN:
                return None

            sl = swing_l - _ATR_SL_BUFFER * atr_4h
            risk = entry - sl
            if risk <= 0:
                return None

            tp1 = entry + _TP1_R * risk
            tp2 = entry + _TP2_R * risk

            rsi_note = f"15m RSI={rsi15:.0f}" if rsi15 is not None else "RSI 미산출"
            # 심화 배치5 (IMP-265): swing-failure graded 조건 emit (측정봉 4h[-2]침범/[-1]회복 일치).
            from trade.strategy.engines.setup_primitives import swing_failure_conditions
            _setup_cond = swing_failure_conditions(
                penetration=swing_l - prev_4h.low,
                reversal_close=last_4h.close - swing_l,
                atr=atr_4h,
                rsi=rsi15 if rsi15 is not None else 50.0,
                side="long",
            )
            logger.debug(
                "HTFSwingFailure LONG: symbol=%s swing_l=%.1f prev_low=%.1f close=%.1f",
                snapshot.symbol, swing_l, prev_4h.low, last_4h.close,
            )
            self._last_4h_ts[snapshot.symbol] = prev_4h.timestamp
            return TradeSignal(
                symbol=snapshot.symbol,
                side="long",
                entry_price=entry,
                stop_loss=sl,
                take_profit_1=tp1,
                take_profit_2=tp2,
                reason=(
                    f"HTF swing failure long; swing_low={swing_l:.1f},"
                    f" prev_low={prev_4h.low:.1f}"
                ),
                analysis_score=min(100, analysis.score + 5),  # IMP-256: clamp ≤100
                analysis_verdict=analysis.verdict,
                analysis_reasons=analysis.reasons,
                trade_style="swing",
                engine_name="HTFSwingFailure",
                entry_factors=(
                    f"4h 스윙 저점({swing_l:.1f}) 하향 돌파 실패",
                    f"직전 4h봉 low={prev_4h.low:.1f} 이탈 후 close={last_4h.close:.1f} 복귀",
                    f"4h ATR={atr_4h:.1f}",
                    rsi_note,
                ),
                setup_conditions=_setup_cond,
            )

        return None
