"""Breakdown short signal engine.

Entry conditions (BTC/ETH/SOL/XRP short):
1. 1h close <= EMA(20)           — downtrend on higher timeframe (완화: 이전 EMA20<EMA50)
2. 15m candle[-2]: close near EMA(20) from below (dead-cat bounce rejected)
3. 15m candle[-1]: close < EMA(20) AND < previous low (breakdown confirmation)
4. Funding rate <= 0.0005         — shorts not already crowded
5. RSI(14) on 15m >= 30           — not oversold (risk of bounce)
6. Volume on breakdown NOT strong_buy
7. Short setup quality: healthy (low-vol bounce) OR bearish candle patterns
8. 4h trend NOT bull (if 4h candles available)

Stop loss: last close + ATR_MULTIPLIER[symbol] × ATR(14)
TP1:       last close - risk_per_unit
TP2:       last close - 2 × risk_per_unit
"""

from __future__ import annotations

import os
from typing import Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.divergence import (
    DIV_BEARISH_HIDDEN,
    DIV_BEARISH_REGULAR,
    find_divergence,
)
from engine.observe.analysis.indicators import rsi_series
from engine.observe.analysis.reversal_candle import eval_short_setup_quality
from engine.observe.analysis.technical import ema_series, rsi as calc_rsi, wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.analysis.volume_analysis import analyze_volume
from engine.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.trend_pullback import TradeSignal


# 최소 SCALP TP 비율: 왕복 수수료(0.04%×2) × 3배 = 0.24% + 여유 → 0.3%
_MIN_SCALP_TP_FACTOR = 0.003

# IMP-075 (2026-05-24): 하드코딩 dict 제거 — threshold_resolver SSOT 사용.
# Fallback (resolver 실패 시) — BTC neutral scalp 값과 동일.
_DEFAULT_EMA_PULLBACK_PCT = 2.50      # 완화: 기존 1.0% → 2.5%
_DEFAULT_ATR_SL_MULT_SCALP = 1.50     # 이전 BTC 1.5×
_DEFAULT_ATR_SL_MULT_SWING = 1.80     # btc.swing.neutral.atr_sl_mult
_DEFAULT_RSI_SHORT_LOW = 30           # 이전 하드코딩 30 (과매도 컷, 숏용)

# IMP-075 (S-5): top-level resolver import (함수 내 중복 import 제거).
from engine.decide.signal.threshold_resolver import resolve as _resolve_th


def _breakdown_funding_gate_mode() -> str:
    """Breakdown 숏엔진 funding 게이트 모드 (백테 A/B + 향후 enforce 스위치).

    - ``current`` (기본): ``funding_rate > +max → 차단`` = **기존 동작(byte-identical)**.
      ⚠️ 검증게이트 재감사(2026-06-08)에서 *전략독트린과 역방향*으로 확인됨 — 양수 funding
      (롱 과열 = 숏에 유리한 하락연료)을 차단하고 음수(숏 이미 crowded = 추격위험)는 미차단.
    - ``doc_intent``: ``funding_rate < -max → 차단`` = 독트린(STRATEGY_EDGE_REPORT:317
      "이미 숏이 crowded면 추격 금지") 정합. 백테로 우월성 입증 전엔 default 아님.
    - ``off``: funding 필터 제거(게이트 영향 격리용).

    검증(백테 PF/Sharpe/MDD/P&L 우월 + Codex quant)이 끝나기 전엔 절대 default 를 바꾸지 않는다
    ([[feedback_trading_algo_vetting]] · [[feedback_short_edge_unproven]])."""
    v = os.environ.get("CRYPTO_BREAKDOWN_FUNDING_MODE", "current").strip().lower()
    return v if v in ("current", "doc_intent", "off") else "current"


def _breakdown_orderly_gate_mode() -> str:
    """Breakdown 숏 'orderly approach' 수술적 게이트 모드 (Phase 4, 2026-06-13 재설계, D2).

    panic 으로 저항에 접근한 숏(=breakout 추격 FOMO)만 차단해 −EV 부분을 제거하되, orderly 숏·
    capitulation 정렬숏은 보존(narrow 수술 — 완전 OFF 아님, win50% 보존). 근거=resistance_reject_study
    (panic 저항접근 → breakout 69%). 판정=approach_character thesis_aligned 실증분류(직관 아님, 0-A).

    - ``off``: 게이트 없음 = rollback.
    - ``enforce``: character=='panic' ∧ thesis_aligned is False(숏 반대 예측) 진입 차단.
    접근성격 자체는 이미 entry_decisions 에 observe 기록(B5) → 본 게이트는 그 실증분류의 enforce.
    기본 시스템은 enforce(대표님 D2 결정). rollback=off."""
    v = os.environ.get("CRYPTO_BREAKDOWN_ORDERLY_GATE_MODE", "enforce").strip().lower()
    return v if v in ("off", "enforce") else "off"


class BreakdownSignalEngine:
    """Short breakdown signal for BTC/ETH/SOL/XRP futures."""

    def __init__(
        self,
        max_funding_rate: float = 0.0005,
        require_bias: bool = False,
        bias_verdict: str = "",
    ) -> None:
        self._max_funding_rate = max_funding_rate
        self._require_bias = require_bias
        self._bias_verdict = bias_verdict

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:

        analysis = analyze_snapshot(snapshot)
        if analysis.block_short:
            return None

        _fmode = _breakdown_funding_gate_mode()
        if _fmode == "current":
            # 기존 동작(byte-identical): 양수 과열 funding 차단.
            if snapshot.funding_rate > self._max_funding_rate:
                return None
        elif _fmode == "doc_intent":
            # 독트린 정합: 숏이 이미 crowded(funding 과도 음수)면 추격 금지.
            if snapshot.funding_rate < -self._max_funding_rate:
                return None
        # _fmode == "off": funding 필터 없음(게이트 영향 격리)

        if self._require_bias and self._bias_verdict != "SHORT_FAVORED":
            return None

        if len(snapshot.candles_1h) < 50 or len(snapshot.candles_15m) < 25:
            return None

        # 1. 1h 하락추세 (완화: EMA20<EMA50 → 1h close < EMA20)
        closes_1h = [c.close for c in snapshot.candles_1h]
        ema20_1h = ema_series(closes_1h, 20)[-1]
        last_1h_close = closes_1h[-1]
        if last_1h_close > ema20_1h:
            return None

        # IMP-075 (7차 검수 반영): entry 임계는 scalp 셀 단일 lookup.
        # min/max 관대치 채택은 항상 한쪽만 적용되는 dead-input 문제 →
        # entry 는 보수적 scalp 기준, trade_style 결정 후 SL/TP 만 재조회.
        try:
            _th_entry = _resolve_th(snapshot.symbol, "scalp", getattr(snapshot, "regime", "neutral"), vol_state=getattr(snapshot, "vol_state", None))
            _rsi_arr = _th_entry.get("rsi_short") or [_DEFAULT_RSI_SHORT_LOW, 55]
            _rsi_low = (
                float(_rsi_arr[0])
                if isinstance(_rsi_arr, (list, tuple)) and len(_rsi_arr) >= 2
                else _DEFAULT_RSI_SHORT_LOW
            )
            _pullback_pct = float(
                _th_entry.get("ema_pullback_pct", _DEFAULT_EMA_PULLBACK_PCT)
            )
        except (ImportError, KeyError, ValueError, TypeError):
            _pullback_pct = _DEFAULT_EMA_PULLBACK_PCT
            _rsi_low = _DEFAULT_RSI_SHORT_LOW

        # 2 & 3. 15m 데드캣 거부 + 이탈 확인
        closes_15m = [c.close for c in snapshot.candles_15m]
        ema20_15m = ema_series(closes_15m, 20)[-1]
        last = snapshot.candles_15m[-1]
        previous = snapshot.candles_15m[-2]

        pullback_tol = _pullback_pct / 100.0
        near_ema_from_below = abs(previous.close - ema20_15m) / ema20_15m <= pullback_tol
        breakdown = last.close < ema20_15m  # 완화: prev.low 이탈 제거 → EMA20 아래 close면 진입
        if not (near_ema_from_below and breakdown):
            return None

        # 4. RSI 과매도 필터 — RSI < _rsi_low 이면 반등 위험, 숏 진입 차단.
        # IMP-006: 22→30 (표준), IMP-075: tier 별 동적 (BTC 30, small_alt 20 등).
        rsi14 = calc_rsi(closes_15m, 14)
        if rsi14 is not None and rsi14 < _rsi_low:
            return None

        # 5. 4h 추세 확인 (강한 4h 상승추세면 숏 차단)
        if snapshot.candles_4h and len(snapshot.candles_4h) >= 20:
            closes_4h = [c.close for c in snapshot.candles_4h]
            ema20_4h = ema_series(closes_4h, 20)[-1]
            ema50_4h = ema_series(closes_4h, 50)[-1] if len(closes_4h) >= 50 else None
            price_above_4h_ema20 = last.close > ema20_4h
            ema_bull_4h = ema50_4h is not None and ema20_4h > ema50_4h
            if price_above_4h_ema20 and ema_bull_4h:
                # 4h 명확한 상승추세 — 숏 진입 차단
                return None

        # 6. 거래량 분석: 이탈 캔들 거래량이 강한 매수세면 차단
        vol_report = analyze_volume(snapshot.candles_15m)
        if vol_report.signal == "strong_buy":
            return None

        # 7. 숏 셋업 품질 확인 (저거래량 데드캣 OR 약세 캔들 패턴)
        short_quality = eval_short_setup_quality(snapshot.candles_15m, last.close)
        if not short_quality["healthy"] and not short_quality["candles"]:
            return None

        # 7-b. Phase 4 (재설계, D2 — Breakdown 수술적 수정): panic 으로 저항에 접근한 숏
        # (=breakout 추격 FOMO)만 차단. orderly 숏·capitulation 정렬숏은 보존(narrow). 근거=
        # resistance_reject_study(panic 저항접근 → breakout 69%). 판정=approach_character 실증분류.
        # off(기본)=parity, .env=enforce(D2 결정). 접근성격은 이미 entry ctx observe(B5).
        if _breakdown_orderly_gate_mode() == "enforce":
            try:
                from engine.observe.analysis.approach_character import classify_approach_character
                _ac = classify_approach_character(snapshot, "short")
                if (_ac is not None and _ac.get("character") == "panic"
                        and _ac.get("thesis_aligned") is False):
                    return None  # panic → 숏 반대(breakout) 예측 = FOMO 차단
            except Exception:  # noqa: BLE001 — 게이트 실패 시 통과(매매 우선)
                pass

        # 8. 1d EMA(20) 방향성 필터 — 진입 차단 없이 점수만 조정
        base_score = analysis.score
        if snapshot.candles_1d and len(snapshot.candles_1d) >= 20:
            closes_1d = [c.close for c in snapshot.candles_1d]
            ema20_1d = ema_series(closes_1d, 20)[-1]
            if last.close > ema20_1d:
                # 일봉 상승 구간 — 숏 불리: 점수 2점 차감
                base_score -= 2

        # 9. RSI 약세 다이버전스 필터 (PDF §2.1, §2.3)
        # Breakdown 숏은 추세 둔화 확인이 필수 — 약세 다이버전스 발견 시 가산점,
        # 발견 안 되면 감점 (전 TF 백테스트에서 WR 34~44% — 진입 품질 부족)
        divergence_note = ""
        if len(snapshot.candles_15m) >= 60:
            closes_15m = [c.close for c in snapshot.candles_15m]
            rsi_vals = rsi_series(closes_15m, 14)
            if rsi_vals:
                div = find_divergence(closes_15m, rsi_vals, lookback=50, swing_left=2, swing_right=2)
                if div and div.kind == DIV_BEARISH_REGULAR:
                    base_score += 20
                    divergence_note = "; div=bear_reg"
                elif div and div.kind == DIV_BEARISH_HIDDEN:
                    base_score += 15
                    divergence_note = "; div=bear_hid"
                else:
                    base_score -= 5  # 다이버전스 없음 → 진입 품질 의심

        atr_value = wilder_atr(snapshot.candles_15m, 14)
        if atr_value is None or atr_value <= 0:
            return None

        # 스타일 결정: SWING 조건 확인 (숏 — 4h 하락 추세 확인)
        trade_style = "scalp"
        if snapshot.candles_4h and len(snapshot.candles_4h) >= 50:
            closes_4h = [c.close for c in snapshot.candles_4h]
            ema20_4h_val = ema_series(closes_4h, 20)[-1]
            ema50_4h_val = ema_series(closes_4h, 50)[-1]
            if ema20_4h_val < ema50_4h_val and analysis.score >= 60:
                trade_style = "swing"

        # IMP-075: SL/TP는 trade_style 결정 후 resolver 재조회.
        try:
            _th_exec = _resolve_th(snapshot.symbol, trade_style, getattr(snapshot, "regime", "neutral"), vol_state=getattr(snapshot, "vol_state", None))
            sl_mult = float(_th_exec.get("atr_sl_mult", _DEFAULT_ATR_SL_MULT_SCALP))
            tp1_mult = float(_th_exec.get("atr_tp1_mult", 1.8))
            tp2_mult = float(_th_exec.get("atr_tp2_mult", 3.0))
        except (ImportError, KeyError, ValueError, TypeError):
            if trade_style == "swing":
                sl_mult, tp1_mult, tp2_mult = _DEFAULT_ATR_SL_MULT_SWING, 3.50, 6.00
            else:
                sl_mult, tp1_mult, tp2_mult = _DEFAULT_ATR_SL_MULT_SCALP, 1.80, 3.00

        if trade_style == "swing":
            stop_loss = last.close + (sl_mult * atr_value)
            risk_per_unit = stop_loss - last.close
            if risk_per_unit <= 0:
                return None
            take_profit_1 = last.close - risk_per_unit * (tp1_mult / max(sl_mult, 0.01))
            take_profit_2 = last.close - risk_per_unit * (tp2_mult / max(sl_mult, 0.01))
        else:
            stop_loss = last.close + (sl_mult * atr_value)
            risk_per_unit = stop_loss - last.close
            if risk_per_unit <= 0:
                return None
            # L2 (진단 2026-07-06): scalp TP 도 resolver tp_mult SSOT 사용(swing·TrendPullback 통일).
            # 기존 하드코딩 1R/2R 은 RR 1:1(breakeven 50%) 저-WR 추세 -EV. config-governed, fee floor 유지.
            rr1 = tp1_mult / max(sl_mult, 0.01)
            rr2 = tp2_mult / max(sl_mult, 0.01)
            min_tp_dist = last.close * _MIN_SCALP_TP_FACTOR
            take_profit_1 = min(last.close - risk_per_unit * rr1, last.close - min_tp_dist)
            take_profit_2 = min(last.close - risk_per_unit * rr2, last.close - min_tp_dist * 2)

        adjusted = apply_sltp_multiplier(
            entry_price=last.close,
            stop_loss=stop_loss,
            take_profit_1=take_profit_1,
            take_profit_2=take_profit_2,
            multiplier=analysis.volatility.sltp_multiplier,
            side="short",
        )

        reversal_note = ""
        if short_quality["candles"]:
            reversal_note = f"; 약세캔들={','.join(short_quality['candles'])}"

        vol_note = f"; vol={vol_report.signal}"
        rsi_note = f"; rsi={rsi14:.0f}" if rsi14 is not None else ""

        _factors = [
            "1h close<EMA20 하락추세",
            "15m 데드캣 거부+이탈",
        ]
        if rsi14 is not None:
            _factors.append(f"RSI {rsi14:.0f}")
        if vol_report.signal:
            _factors.append(f"거래량 {vol_report.signal}")
        if divergence_note:
            _factors.append(divergence_note.lstrip("; "))

        return TradeSignal(
            symbol=snapshot.symbol,
            side="short",
            entry_price=last.close,
            stop_loss=adjusted["stop_loss"] or stop_loss,
            take_profit_1=adjusted["take_profit_1"] or take_profit_1,
            take_profit_2=adjusted["take_profit_2"] or take_profit_2,
            reason=(
                f"1h downtrend + 15m dead-cat rejection + breakdown"
                f"{reversal_note}{vol_note}{rsi_note}{divergence_note}"
                f"; analysis={analysis.verdict}"
            ),
            analysis_score=base_score + 3,  # Breakdown 엔진 신뢰도 보너스
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style=trade_style,
            engine_name="Breakdown",
            entry_factors=tuple(_factors),
        )
