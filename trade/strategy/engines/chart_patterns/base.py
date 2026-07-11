"""trade/strategy/engines/chart_patterns/base.py — 차트패턴 엔진 공통 베이스 (Phase 5, 2026-06-13 재설계; W2-S4 이주).

서브클래스는 ``detect(candles, atr)`` 만 구현하면 된다. 베이스가 **anti-FOMO 계약**(블루프린트
non-negotiable)을 강제·신호를 빌드한다:
  1. 닫힌봉 close 가 넥라인을 *돌파*해야 발화 — 스냅샷 candles 는 이미 closed(Phase1 _closed_candles),
     detect 는 candles[-1](마지막 닫힌봉)을 트리거로 본다(forming 봉 없음 = lookahead 0).
  2. close 가 넥라인을 0.5·ATR **초과**로 지나쳤으면(추격) SKIP — 끝물 진입(FOMO) 차단.
  3. per-symbol 쿨다운: 같은 confirm 봉에서 매 스캔 재발화(bot 15s 스캔 × 15m 봉 = 60회) 차단 →
     confirm 봉 1개당 1회만.
  4. lookahead-clean: detect 는 과거 닫힌봉만. 미래봉 미참조.
ADX 게이트는 continuation 패턴(flag/pennant)만(requires_trend=True) — reversal(H&S/double)은 제외
(고ADX 추세서 형성되므로 게이트하면 안 됨, 블루프린트). 엔진 default = EntryPluginSpec.default_enabled
(A/B 패턴=ON, folklore C등급[SymTriangle·Bull/BearFlag·Rising/FallingWedge]=OFF, C-5 weapon-toggle).
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional

from engine.observe.analysis.technical import wilder_atr
from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal

# 측정목표(measured move) TP 비율 — 패턴 높이/깊이/pole_move 대비 TP1=60%, TP2=100% 투영.
# 5개 서브클래스(double/head_shoulders/wedge_cup/triangle/breakout) 공통 SSOT.
_TP1_FRAC = 0.6
_TP2_FRAC = 1.0

# swing 좌우 봉수(15m 견고성) — find_swing_highs/lows 좌우 lookback. 5개 서브클래스 공통(전부 3).
_SWING_LR = 3


@dataclass(frozen=True)
class PatternResult:
    """detect() 산출 — 방향·넥라인·진입/SL/TP 좌표 + confirm 봉 식별."""

    side: str               # "long" | "short"
    entry: float            # 진입가(보통 마지막 닫힌봉 close = 넥라인 돌파)
    neckline: float         # close 가 돌파해야 하는 레벨(overshoot 기준)
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    confirm_key: str        # 쿨다운 dedup 키(보통 confirm 봉 timestamp)
    reason: str
    entry_factors: tuple = ()


class ChartPatternEngine:
    """차트패턴 엔진 공통 베이스 — detect() 만 서브클래스가 구현."""

    engine_name: str = ""
    trade_style: str = "swing"
    requires_trend: bool = False     # continuation 패턴만 True(ADX≥limit 요구)
    _min_bars: int = 40
    _overshoot_atr: float = 0.5      # close 가 넥라인 초과로 지난 허용폭(ATR배수)
    _adx_min: float = 20.0           # continuation 패턴 추세 존재 최소 ADX
    _candles_attr: str = "candles_15m"

    def __init__(self) -> None:
        self._last_confirm: Dict[str, str] = {}  # symbol -> 마지막 발화 confirm_key

    # ── 서브클래스 구현부 ──────────────────────────────────────────
    def detect(self, candles: List[Any], atr: float) -> Optional[PatternResult]:
        raise NotImplementedError

    # ── 공통 evaluate (계약 강제) ──────────────────────────────────
    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        candles = list(getattr(snapshot, self._candles_attr, ()) or ())
        if len(candles) < self._min_bars:
            return None
        atr = wilder_atr(candles, 14)
        if not atr or atr <= 0:
            return None

        # confluence 방향 차단(다른 엔진과 동일 게이트)
        try:
            from engine.observe.analysis.confluence import analyze_snapshot
            analysis = analyze_snapshot(snapshot)
        except Exception:  # noqa: BLE001 — confluence 실패 시 보수적으로 진입 보류
            return None
        if analysis.block_long and analysis.block_short:
            return None

        # continuation 패턴: 추세 존재(ADX) 요구. reversal 은 제외(고ADX서 형성).
        if self.requires_trend:
            try:
                from engine.observe.analysis.indicators import adx
                _a = adx([c.high for c in candles], [c.low for c in candles],
                         [c.close for c in candles], period=14)
                if _a is None or _a.adx < self._adx_min:
                    return None
            except Exception:  # noqa: BLE001
                return None

        res = self.detect(candles, atr)
        if res is None:
            return None

        # 방향 차단
        if res.side == "long" and analysis.block_long:
            return None
        if res.side == "short" and analysis.block_short:
            return None

        # anti-FOMO #2: 넥라인 초과 추격 차단
        if abs(res.entry - res.neckline) > self._overshoot_atr * atr:
            return None

        # 좌표 무결성(long: sl<entry<tp / short: tp<entry<sl)
        if res.side == "long":
            if not (res.stop_loss < res.entry < res.take_profit_1):
                return None
        else:
            if not (res.take_profit_1 < res.entry < res.stop_loss):
                return None

        # anti-FOMO #3: per-symbol 쿨다운 — 같은 confirm 봉 재발화 차단
        sym = snapshot.symbol
        if self._last_confirm.get(sym) == res.confirm_key:
            return None
        self._last_confirm[sym] = res.confirm_key

        return TradeSignal(
            symbol=sym,
            side=res.side,
            entry_price=res.entry,
            stop_loss=res.stop_loss,
            take_profit_1=res.take_profit_1,
            take_profit_2=res.take_profit_2,
            reason=res.reason,
            analysis_score=analysis.score + 3,
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style=self.trade_style,
            engine_name=self.engine_name,
            entry_factors=res.entry_factors,
        )
