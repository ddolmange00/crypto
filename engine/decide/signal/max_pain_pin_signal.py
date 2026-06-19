"""IMP-377 A1-ext — Deribit max-pain 핀 fade 엔진 (옵션 딜러 자석).

연구: 만기 임박 시 가격은 max-pain(미결제 옵션 총 내재가치 최소 행사가 = 딜러 최대이익)으로
끌린다(pin). spot 이 max-pain 보다 크게 위면 하방 핀압력, 아래면 상방. 옵션 딜러 헤지 흐름 =
가격/지표와 직교한 정보원(리테일 봇에 희귀). 핀 방향 반전캔들이 뜨면 = 자석으로 회귀 시작 → fade.

⭐ 옵션 데이터(BTC/ETH 한정, Deribit 공개 무키). pin_pressure 가 만기근접(≤3d)+거리(≥2%)를
구조적으로 인코딩 — 둘 다 충족한 "_strong" 핀만 진입(약한 핀은 노이즈).

진입(4중 게이트):
  1. 강한 핀 — pin_pressure ∈ {down_strong, up_strong}. down=spot>maxpain→숏 fade, up→롱 fade.
  2. 방향성 반전캔들(자석 회귀 turn 확인).
  3. non-panic vol_state(폭력 cascade 중 fade=칼날) + analyze_snapshot 비차단.
  4. 데이터 신뢰 — max-pain None(만기데이터 없음)·총OI 빈약 시 skip.

Risk: ATR geometry(vol_state 동적 threshold_resolver), R-multiple TP(SL 확장 시 R:R 보존),
trade_style="scalp"(만기근접 단기). **default ON**(검증완료 — Codex S0/S1=0, paper 관측으로 엣지검증.
rollback=`CRYPTO_MAX_PAIN_PIN_ENABLED=0`). BTC/ETH 만(map). 다른 심볼 skip.
스코프: 핀 회귀 테제만 — basis(E7)·positioning(A5) 직교.
"""
from __future__ import annotations

import math
import os
from typing import Any, List, Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.reversal_candle import detect_reversal_candles
from engine.observe.analysis.technical import wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.deribit_skew_client import get_default_client
from engine.observe.scanner.market_data import MarketSnapshot
from engine.decide.signal.setup_primitives import max_pain_pin_conditions
from engine.decide.signal.threshold_resolver import resolve as _resolve_th
from engine.decide.signal.trend_pullback import TradeSignal

_ATR_PERIOD = 14
_MIN_CANDLES = 30
_AMBIGUOUS_PATTERNS = ("도지 캔들", "인사이드바")
# Deribit 옵션 통화 매핑 — BTC/ETH 만 max-pain 가용.
_CCY = {"BTCUSDT": "BTC", "ETHUSDT": "ETH"}


def _min_total_oi() -> float:
    """핀 신뢰 최소 총 OI(만기 그룹). 빈약한 OI 의 max-pain 은 자석력 약함 → 노이즈 차단."""
    try:
        return float(os.environ.get("CRYPTO_MAX_PAIN_MIN_OI", "100.0"))
    except (TypeError, ValueError):
        return 100.0


def is_enabled() -> bool:
    # 검증 완료(Codex xhigh S0/S1=0 + 10 tests + crowd_fade 동일 geometry) → 정책상 default ON
    # ([[feedback_verified_features_default_on]]). 독립 엔진(자체 attribution)이라 비간섭. 좁은 발화
    # (BTC/ETH·만기근접·강한핀)라 testnet 관측으로 엣지 검증. rollback=CRYPTO_MAX_PAIN_PIN_ENABLED=0.
    return os.environ.get("CRYPTO_MAX_PAIN_PIN_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def _directional_reversal(candles: List[Any], side: str) -> bool:
    pats = [p for p in detect_reversal_candles(candles, side) if p not in _AMBIGUOUS_PATTERNS]
    return bool(pats)


class MaxPainPinEngine:
    """Deribit max-pain 강한 핀 + 방향성 반전캔들 + non-panic → 자석 회귀 fade (BTC/ETH)."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        ccy = _CCY.get(snapshot.symbol)
        if ccy is None:  # BTC/ETH 외 옵션 데이터 없음
            return None

        candles = snapshot.candles_15m
        if len(candles) < _MIN_CANDLES:
            return None

        # 4a. non-panic
        vol_state = getattr(snapshot, "vol_state", "unknown")
        if vol_state == "panic":
            return None

        # 1+4b. max-pain 강한 핀 + OI 신뢰
        mp = get_default_client().get_max_pain(ccy)
        if mp is None:
            return None
        if not math.isfinite(mp.total_oi) or mp.total_oi < _min_total_oi():
            return None
        pin = mp.pin_pressure
        if pin == "down_strong":
            side = "short"     # spot > max_pain → 하방 자석
        elif pin == "up_strong":
            side = "long"      # spot < max_pain → 상방 자석
        else:
            return None        # weak/약한 핀 → 노이즈

        analysis = analyze_snapshot(snapshot)
        if side == "long" and analysis.block_long:
            return None
        if side == "short" and analysis.block_short:
            return None

        # 2. 방향성 반전캔들 (자석 회귀 turn)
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

        reason = (
            f"Max-pain pin fade {side}: max_pain={mp.max_pain_strike:.0f} spot={mp.spot_price:.0f} "
            f"dist={mp.distance_pct:+.2f}% days={mp.expiry_days:.1f} pin={pin} oi={mp.total_oi:.0f} + "
            f"방향성 반전캔들; vol_state={vol_state}, analysis={analysis.verdict}"
        )

        # 결정-증거 품질(measurement): 트리거봉 정확 conditions emit → conviction/attribution 이
        # generic DEFAULT 아닌 real edge(핀거리·만기근접·OI신뢰)로 strength 측정. min_oi 는 게이트와 동일값.
        _setup_cond = max_pain_pin_conditions(
            distance_pct=mp.distance_pct, expiry_days=mp.expiry_days,
            total_oi=mp.total_oi, min_oi=_min_total_oi(),
        )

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
            engine_name="MaxPainPin",
            setup_conditions=_setup_cond,
            entry_factors=(
                f"max-pain 강한 핀({pin}, dist={mp.distance_pct:+.2f}%)",
                f"만기 {mp.expiry_days:.1f}d 임박 + 총OI {mp.total_oi:.0f}",
                f"방향성 반전캔들({side}) 자석회귀 turn",
                f"non-panic(vol_state={vol_state})",
            ),
        )
