"""trade/strategy/engines/trendline_bounce_signal.py — 빗각(사선/추세선) 터치 반등 전략 엔진(W2-S4 이주).

trade-rebuild Wave 1 S7 (D10-ⓐ 2층위 배선). 대표님 판정: "빗각매매도 하나의 전략 — 산출
알고리즘(trendline.py)을 짠 다음 전략으로 배선, 결과 안 좋으면 전략만 잠시 꺼둔다."

산출기(SSOT) = ``trade.levels.sources.trendline.detect_trendlines`` (S3 라이브, 커밋 97dc056):
log(price) 공간에서 비관통(선 ≤ 모든 low / ≥ 모든 high) 최강 지지·저항 빗각을 각 최대 1개 산출.
본 엔진은 그 산출을 소비해 **터치 후 반등(리테스트 진입, anti-FOMO)** 만 TradeSignal 로 반환한다 —
발주/enqueue/risk 판정은 하지 않는다(단일경로 불변식: scan-loop → 전략 태깅 → zone_scenario → 큐
→ fire → executor). 무소속 신규 엔진이므로 전략R(catchall)이 scout 0.25× 사이징으로 자동 흡수.

발화 조건 (long; short 는 resistance 미러):
  1. support 빗각 유효(터치 ≥ 산출기 _MIN_TOUCHES).
  2. 트리거(마지막 확정) 봉 low 가 빗각의 1봉 연장값 터치: ``low ≤ value_at(n_bars) + tol``.
     line=과거 확정봉만으로 fit(자기참조 제거), value_at(n_bars)=그 선을 트리거 봉으로 1봉 연장한 값.
     tol = ``_TOUCH_TOL_K × ATR`` = 0.1×ATR 근접 밴드(price-space).
  3. 반등 확인: ``close > value_at(n_bars) + _RECLAIM_MARGIN_K×ATR`` (0.25×ATR 마진 reclaim — 비관통
     fit 상 close>line 은 자명하므로 마진 필수) ∧ ``close > open`` (양봉).
     ⚠️ 구조 제약 _TOUCH_TOL_K(0.1) < _RECLAIM_MARGIN_K(0.25): 터치=선 근접, 반등=선에서 이탈.
     → 선을 전혀 안 건드린 봉(low 가 선+0.1~0.25×ATR 구간)은 터치 실패로 발화 불가.
  4. 거래량 ≥ ``_VOL_MULT`` × 직전 20봉 평균.
  5. 빗각 기울기 방향 정합: support long 은 slope ≥ 0(상승/수평)만 — 급락 채널 하단 매수 배제.

좌표(seed — fire 권위는 zone_scenario 표준 경로):
  entry = 마지막 종가 / SL = 빗각 현재값 ∓ 0.25×ATR(빗각 무효화 지점) / TP1 = 1.5R / TP2 = 2.5R.

trade_style="day" (15m 기반, 30m~2h hold). engine_name="TrendlineBounce".

⚠️ 증거 등급 = T3 folklore (trendline.py 참조): 검출 알고리즘은 practitioner 성숙이나 '3터치'·
예측력은 peer-reviewed 부재. 아래 임계(_TOUCH_TOL_K/_VOL_MULT/_SL_ATR_BUFFER/score)는 전부
미검증 prior — 페이퍼 섀도우 성적표(engine_health·by_strategy)로 자체 확정 대상(0-A, load-bearing 금지).

env: CRYPTO_TRENDLINE_BOUNCE_ENABLED (taxonomy plugin 게이트, default ON, =0 시 OFF 가역).
"""
from __future__ import annotations

from typing import Optional

from engine.observe.analysis.technical import wilder_atr
from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.multi_tf._common import average_volume
from trade.strategy.engines.trend_pullback import TradeSignal
from trade.levels.sources.trendline import detect_trendlines

_ATR_PERIOD = 14
# 15m 최소 봉 수: detect_trendlines(_MIN_BARS=20) + 직전 20봉 거래량 평균(21) 여유 → 30.
_MIN_BARS_15M = 30
# 터치 band(price-space ATR 배수) = _TOUCH_TOL_K × ATR. 미검증 prior.
# ⚠️ 구조 제약: _TOUCH_TOL_K < _RECLAIM_MARGIN_K 필수 — 터치는 "선 근접", 반등은 "선에서 이탈".
# deep-review(Wave1) tlb-no-touch-fire: 구 0.5 는 반등 마진 0.25 보다 넓어, 선을 전혀 안 건드린 봉
# (low·close 둘 다 line+0.25~0.5×ATR)이 "터치 후 반등"으로 오발화(런타임 재현 확정) → 0.1 로 축소.
# 산출기 trendline._TOL_K=0.5(fit 시 log-space 관통 허용치)와는 별개 축(엔진 소비 시점 터치 판정).
_TOUCH_TOL_K = 0.1
_VOL_LOOKBACK = 20
_VOL_MULT = 1.2          # 거래량 확인 배수(직전 20봉 평균 대비). 미검증 prior.
_SL_ATR_BUFFER = 0.25    # 빗각 무효화 버퍼(current_value ∓ 0.25×ATR). 미검증 prior.
_RECLAIM_MARGIN_K = 0.25  # 반등 마진(빗각에서 ≥0.25×ATR 떠서 마감해야 반등 인정). 미검증 prior.
                          # 근거: 비관통 fit 특성상 close>line 은 자명(전 저가가 선 위) → 마진 없이는
                          # 유효 게이트가 양봉 하나로 퇴화(S7 2-lens 사전 보강, lead 판정 2026-07-11).
_RR_TP1 = 1.5
_RR_TP2 = 2.5
_SCORE_BASE = 55
_SCORE_TOUCH_BONUS = 2
_SCORE_CAP = 65


class TrendlineBounceSignalEngine:
    """빗각 터치 후 반등(리테스트 진입) — support 반등 long / resistance 거부 short."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        candles_15m = list(getattr(snapshot, "candles_15m", None) or [])
        if len(candles_15m) < _MIN_BARS_15M:
            return None

        atr = wilder_atr(candles_15m, _ATR_PERIOD)
        if atr is None or atr <= 0:
            return None

        # 자기참조 제거(quant REFUTE S2): 트리거 봉을 fit 에서 제외 — 선은 과거 확정봉만으로 긋고,
        # 트리거 봉은 그 선의 1봉 연장값(value_at(n_bars))에 대해 검사한다. 트리거 봉이 신저가로
        # 선을 자기 low 까지 끌어내려 touched 를 항진시키는 경로를 원천 차단.
        lines = detect_trendlines(candles_15m[:-1], "15m", atr)
        if not lines:
            return None

        last = candles_15m[-1]
        entry = float(last.close)
        open_ = float(last.open)
        low = float(last.low)
        high = float(last.high)
        if entry <= 0:
            return None

        volumes = [float(getattr(c, "volume", 0.0) or 0.0) for c in candles_15m]
        avg_vol = average_volume(volumes, _VOL_LOOKBACK)
        if avg_vol is None or avg_vol <= 0:
            return None
        if volumes[-1] < _VOL_MULT * avg_vol:
            return None

        tol = _TOUCH_TOL_K * atr

        support = next((ln for ln in lines if ln.kind == "support"), None)
        resistance = next((ln for ln in lines if ln.kind == "resistance"), None)

        # ── long: 상승/수평 support 빗각 터치 후 reclaim 양봉 ──
        if support is not None and support.slope >= 0:
            line_val = float(support.value_at(support.n_bars))  # 과거 fit → 트리거 봉 1봉 연장
            touched = low <= line_val + tol
            reclaim = entry > line_val + _RECLAIM_MARGIN_K * atr and entry > open_
            if touched and reclaim:
                stop_loss = line_val - _SL_ATR_BUFFER * atr
                risk = entry - stop_loss
                if risk > 0:
                    tp1 = entry + _RR_TP1 * risk
                    tp2 = entry + _RR_TP2 * risk
                    if stop_loss < entry < tp1 < tp2:
                        return self._build(
                            snapshot, "long", entry, stop_loss, tp1, tp2, support, "지지", line_val)

        # ── short: 하락/수평 resistance 빗각 터치 후 거부 음봉 (long 미러) ──
        if resistance is not None and resistance.slope <= 0:
            line_val = float(resistance.value_at(resistance.n_bars))  # 과거 fit → 트리거 봉 1봉 연장
            touched = high >= line_val - tol
            reject = entry < line_val - _RECLAIM_MARGIN_K * atr and entry < open_
            if touched and reject:
                stop_loss = line_val + _SL_ATR_BUFFER * atr
                risk = stop_loss - entry
                if risk > 0:
                    tp1 = entry - _RR_TP1 * risk
                    tp2 = entry - _RR_TP2 * risk
                    if stop_loss > entry > tp1 > tp2:
                        return self._build(
                            snapshot, "short", entry, stop_loss, tp1, tp2, resistance, "저항", line_val)

        return None

    def _build(self, snapshot: MarketSnapshot, side: str, entry: float, stop_loss: float,
               tp1: float, tp2: float, line, band: str, line_val: float) -> TradeSignal:
        score = min(_SCORE_CAP, _SCORE_BASE + _SCORE_TOUCH_BONUS * int(line.touches))
        reason = (
            f"TrendlineBounce {side}: 15m {band} 빗각(slope={line.slope:+.5f}, "
            f"터치{line.touches}) 터치 후 반등 — line={line_val:.4f}, entry={entry:.4f}; "
            f"R:R 1:{_RR_TP1:.1f}/{_RR_TP2:.1f}"
        )
        return TradeSignal(
            symbol=snapshot.symbol,
            side=side,
            entry_price=entry,
            stop_loss=stop_loss,
            take_profit_1=tp1,
            take_profit_2=tp2,
            reason=reason,
            analysis_score=score,
            trade_style="day",
            engine_name="TrendlineBounce",
            entry_factors=(
                f"15m {band} 빗각 터치{line.touches}",
                f"기울기 정합(slope={line.slope:+.5f})",
                "터치 후 반등 리테스트(anti-FOMO)",
                f"R:R 1:{_RR_TP1:.1f} / TP2 1:{_RR_TP2:.1f}",
            ),
        )
