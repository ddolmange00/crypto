"""IMP-377 A2 / E1 — Spot-Perp CVD 괴리 엔진 (동적 z-score 파라미터화).

연구(Hyblock류): perp 레버리지 군중이 한쪽으로 추격/청산(perp taker 불균형)하는데 spot 은
반대로 흡수(spot taker 불균형 반대)하면 = 스마트머니가 레버리지 반대편을 잡는 중 → 반전.
divergence = spot_imbalance − perp_imbalance(둘 다 [-1,1] 정규화 → 스케일차 무관).

⭐ 동적 파라미터화: 괴리 "극단"을 고정 마법수가 아니라 **심볼별 rolling 분포 대비 robust
z-score**(cvd_provider)로 판정. 실측상 평상시 div 는 ±0.01~0.08 수준 → 절대임계 무의미,
그 심볼의 정상범위 대비 몇 σ 인지가 신호.

진입(4중 게이트):
  1. CVD 괴리 z-extreme — |z|≥_z. z>0(spot 흡수=매수우세)→롱 fade / z<0(spot 분산)→숏 fade.
     (baseline 표본 부족 시 z=None→skip.)
  2. perp 추격 확인 — fade 가 perp 군중 반대인지(롱 fade=perp 매도우세, 숏 fade=perp 매수우세).
  3. non-panic + analyze_snapshot 비차단.
  4. 방향성 반전캔들.

데이터: taker_flow_client(선물+현물 klines takerBuyBaseVolume, 공개 무키, 캐시). spot pair=동일 심볼.
Risk: ATR geometry(vol_state 동적), R-multiple TP. trade_style="scalp". **default ON**(검증완료
— Codex S0/S1=0, rollback=`CRYPTO_SPOT_PERP_CVD_ENABLED=0`). baseline 누적 후 발화(safe-dormant).
스코프: spot-vs-perp taker 괴리만 — 가격-vs-CVD(cvd_divergence)·LSR(CrowdFade)·basis(E7) 직교.
"""
from __future__ import annotations

import math
import os
from typing import Any, List, Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.cvd_imbalance import net_taker_imbalance, spot_perp_divergence
from engine.observe.analysis.divergence_baseline import get_cvd_provider
from engine.observe.analysis.reversal_candle import detect_reversal_candles
from engine.observe.analysis.technical import wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.market_data import MarketSnapshot
from engine.observe.scanner.taker_flow_client import get_default_taker_client
from engine.decide.signal.setup_primitives import spot_perp_cvd_conditions
from engine.decide.signal.threshold_resolver import resolve as _resolve_th
from engine.decide.signal.trend_pullback import TradeSignal

_ATR_PERIOD = 14
_MIN_CANDLES = 30
_AMBIGUOUS_PATTERNS = ("도지 캔들", "인사이드바")


def _lookback() -> int:
    try:
        return max(5, int(os.environ.get("CRYPTO_SPOT_PERP_CVD_LOOKBACK", "20")))
    except (TypeError, ValueError):
        return 20


def _z_threshold() -> float:
    try:
        return abs(float(os.environ.get("CRYPTO_SPOT_PERP_CVD_Z", "2.0")))
    except (TypeError, ValueError):
        return 2.0


def is_enabled() -> bool:
    # 검증완료(Codex xhigh S0/S1=0 — A축 방향 S1 수정·재확인 + 24 tests) → 정책상 default ON
    # ([[feedback_verified_features_default_on]]). 독립 엔진(자체 attribution) 비간섭. baseline
    # 누적 후 발화(safe-dormant). rollback=CRYPTO_SPOT_PERP_CVD_ENABLED=0.
    return os.environ.get("CRYPTO_SPOT_PERP_CVD_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def _directional_reversal(candles: List[Any], side: str) -> bool:
    pats = [p for p in detect_reversal_candles(candles, side) if p not in _AMBIGUOUS_PATTERNS]
    return bool(pats)


class SpotPerpCVDEngine:
    """spot-perp taker CVD 괴리(동적 z) + perp 추격확인 + 반전캔들 → 흡수 fade."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        candles = snapshot.candles_15m
        if len(candles) < _MIN_CANDLES:
            return None

        vol_state = getattr(snapshot, "vol_state", "unknown")
        if vol_state == "panic":   # 4a. non-panic 먼저(저비용)
            return None

        # 1. CVD 괴리 — 선물+현물 taker 봉 fetch(캐시). spot pair = 동일 심볼.
        lb = _lookback()
        client = get_default_taker_client()
        perp_bars = client.get_perp_taker_bars(snapshot.symbol, "15m", max(60, lb * 2))
        spot_bars = client.get_spot_taker_bars(snapshot.symbol, "15m", max(60, lb * 2))
        if not perp_bars or not spot_bars:
            return None
        perp_imb = net_taker_imbalance(perp_bars, lb)
        spot_imb = net_taker_imbalance(spot_bars, lb)
        div = spot_perp_divergence(spot_imb, perp_imb)
        if div is None:
            return None
        z = get_cvd_provider().zscore(snapshot.symbol, div)  # record 전 read(lookahead 0)
        if z is None:
            return None
        thr = _z_threshold()
        if abs(z) < thr:
            return None

        # 방향 = **div(경제신호) 부호**, z 는 극단성 게이트(|z|≥thr) + div·z 동부호 요구.
        # Codex S1: z=(div−median)/MAD 라 baseline median≠0 이면 z 부호≠div 부호 가능 →
        # z 부호로 방향 잡으면 뒤집힘(군중추종 재앙). 동부호 불일치(모호)는 skip.
        #   div>0: spot 흡수(매수우세, perp 상대 매도) → 롱 fade
        #   div<0: spot 분산 → 숏 fade
        if div > 0 and z > 0:
            side = "long"
        elif div < 0 and z < 0:
            side = "short"
        else:
            return None

        # 2. perp 추격 확인 — fade 가 perp 군중 반대편인가.
        if perp_imb is None:
            return None
        if side == "long" and perp_imb >= 0:    # 롱 fade 인데 perp 도 매수 → 군중추종, skip
            return None
        if side == "short" and perp_imb <= 0:   # 숏 fade 인데 perp 도 매도 → skip
            return None

        analysis = analyze_snapshot(snapshot)
        if side == "long" and analysis.block_long:
            return None
        if side == "short" and analysis.block_short:
            return None

        # 4. 방향성 반전캔들
        if not _directional_reversal(candles, side):
            return None

        atr_value = wilder_atr(candles, _ATR_PERIOD)
        if atr_value is None or not math.isfinite(atr_value) or atr_value <= 0:
            return None

        try:
            _th = _resolve_th(
                snapshot.symbol, "scalp",
                getattr(snapshot, "regime", "neutral"),
                vol_state=getattr(snapshot, "vol_state", None),
            )
            sl_mult = float(_th.get("atr_sl_mult", 1.30))
            tp1_mult = float(_th.get("atr_tp1_mult", 1.80))
            tp2_mult = float(_th.get("atr_tp2_mult", 3.00))
        except Exception:  # noqa: BLE001
            sl_mult, tp1_mult, tp2_mult = 1.30, 1.80, 3.00
        tp1_r = max(0.5, tp1_mult / sl_mult) if sl_mult > 0 else 1.38
        tp2_r = max(tp1_r, tp2_mult / sl_mult) if sl_mult > 0 else 2.31

        entry = float(candles[-1].close)
        last = candles[-1]
        last_high = float(getattr(last, "high", entry) or entry)
        last_low = float(getattr(last, "low", entry) or entry)

        if side == "short":
            stop_loss = max(entry + sl_mult * atr_value, last_high + 0.10 * atr_value)
            risk = stop_loss - entry
            if risk <= 0:
                return None
            take_profit_1 = entry - tp1_r * risk
            take_profit_2 = entry - tp2_r * risk
            if not (take_profit_2 <= take_profit_1 < entry < stop_loss):
                return None
        else:
            stop_loss = min(entry - sl_mult * atr_value, last_low - 0.10 * atr_value)
            risk = entry - stop_loss
            if risk <= 0:
                return None
            take_profit_1 = entry + tp1_r * risk
            take_profit_2 = entry + tp2_r * risk
            if not (stop_loss < entry < take_profit_1 <= take_profit_2):
                return None

        adjusted = apply_sltp_multiplier(
            entry_price=entry, stop_loss=stop_loss,
            take_profit_1=take_profit_1, take_profit_2=take_profit_2,
            multiplier=analysis.volatility.sltp_multiplier, side=side,
        )

        absorb = "spot 흡수(매수우세)" if side == "long" else "spot 분산(매도우세)"
        reason = (
            f"Spot-Perp CVD fade {side}: 괴리 z={z:+.2f}(|z|≥{thr:.1f}, {absorb}; "
            f"spot_imb={spot_imb:+.3f} vs perp_imb={perp_imb:+.3f}) + perp 반대추격 + "
            f"방향성 반전캔들; vol_state={vol_state}, analysis={analysis.verdict}"
        )

        # 결정-증거 품질(measurement): 트리거봉 정확 conditions emit → conviction/attribution 이
        # generic DEFAULT 아닌 real edge(CVD z·괴리크기·perp 추격)로 strength 측정.
        _setup_cond = spot_perp_cvd_conditions(z=z, thr=thr, div=div, perp_imb=perp_imb, side=side)

        return TradeSignal(
            symbol=snapshot.symbol,
            side=side,
            entry_price=entry,
            stop_loss=adjusted["stop_loss"] or stop_loss,
            take_profit_1=adjusted["take_profit_1"] or take_profit_1,
            take_profit_2=adjusted["take_profit_2"] or take_profit_2,
            reason=reason,
            analysis_score=analysis.score,
            analysis_verdict=analysis.verdict,
            analysis_reasons=analysis.reasons,
            trade_style="scalp",
            engine_name="SpotPerpCVD",
            setup_conditions=_setup_cond,
            entry_factors=(
                f"CVD 괴리 z={z:+.2f} 극단(|z|≥{thr:.1f}, {absorb})",
                f"spot_imb {spot_imb:+.3f} vs perp_imb {perp_imb:+.3f}",
                f"perp 반대추격 확인(perp_imb {perp_imb:+.3f})",
                f"방향성 반전캔들({side}) + non-panic({vol_state})",
            ),
        )
