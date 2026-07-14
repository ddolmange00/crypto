"""GEXReversal — Deribit 딜러 감마 노출(GEX) 만기 반전 fade 엔진 (옵션 딜러 헤지 소진).

연구(FRL 2026, peer-reviewed): BTC 옵션 만기 근처에 통계·경제적으로 유의한 **수익률 반전**.
효과는 **ATM OI 높은 일자**에 집중, **누적 GEX 가 음수**(딜러 net short gamma)일 때 최강 —
딜러가 short gamma 헤지(pro-cyclical)로 만기까지 가격을 극단으로 밀고, 만기 옵션 소멸 시 그
헤지 압력이 해소되며 되돌림. 즉 "만기창 변위를 fade" 하는 반전.

⭐ **부호는 하드코딩 아님** — deribit_skew_client.get_gex 가 최근 옵션 taker-flow 로 딜러방향을
실측 추정(표준 prior 와 shrinkage 혼합, Glassnode 방식). 크립토는 딜러 부호가정(long call/short
put)이 자주 뒤집혀(연구 R2) 하드코딩 시 알파가 정반대 리스크 → flow 로 유동 추정.

⚠️ **알파 강도 미확정(양론)**: FRL(유의) ↔ Lachowicz SSRN 2026(BTC 무의미) 상충 + fee 후 순-EV
두 논문 다 미제시. → **scout 사이즈로 발화하며 forward 실측이 유일 판정**(전략 R_gex_reversal 이
scout_only 로 캡). rollback=CRYPTO_GEX_REVERSAL_ENABLED=0.

진입(다중 게이트):
  1. net GEX < 0 (딜러 net short gamma) — FRL: 반전 최강 국면.
  2. 만기 근접(≤ EXPIRY_MAX_DAYS) + ATM OI ≥ 최소(FRL: high ATM OI 집중).
  3. sign_source ≠ 'prior' — flow-informed 부호만(순수 prior=하드코딩 회귀라 skip, 크립토 리스크).
  4. 만기창 가격 변위(≥ MIN_DISP_PCT): 위로 밀렸으면 SHORT fade, 아래면 LONG fade.
  5. 방향성 반전캔들(변위 되돌림 turn 확인 — R4 timing: momentum 지속 아닌 반전만) + non-panic + analyze 비차단.
스코프: BTC/ETH 만(옵션 데이터). 감마 반전 테제만 — max-pain(핀)·skew(방향) 직교.
"""
from __future__ import annotations

import math
import os
from typing import Any, List, Optional

from trade.observe.analysis.confluence import analyze_snapshot
from trade.observe.analysis.reversal_candle import detect_reversal_candles
from trade.observe.analysis.technical import wilder_atr
from trade.observe.analysis.volatility import apply_sltp_multiplier
from trade.observe.scanner.deribit_skew_client import get_default_client
from trade.observe.scanner.market_data import MarketSnapshot
from trade.strategy.engines.setup_primitives import fade_sl_tp, gex_reversal_conditions
from trade.strategy.engines.trend_pullback import TradeSignal

_ATR_PERIOD = 14
_MIN_CANDLES = 30
_AMBIGUOUS_PATTERNS = ("도지 캔들", "인사이드바")
_CCY = {"BTCUSDT": "BTC", "ETHUSDT": "ETH"}


def _env_float(key: str, default: float) -> float:
    try:
        return float(os.environ.get(key, str(default)))
    except (TypeError, ValueError):
        return default


def _env_int(key: str, default: int) -> int:
    try:
        return int(float(os.environ.get(key, str(default))))
    except (TypeError, ValueError):
        return default


def _expiry_max_days() -> float:
    # 만기 근접창(일). FRL 효과는 만기일 집중 → 좁게. ⚠️R4 timing 미확정(만기 전 momentum vs
    # 해소 후 반전) → 반전캔들 게이트가 momentum 오진입 방어. forward 실측 튜닝 대상.
    return _env_float("CRYPTO_GEX_EXPIRY_MAX_DAYS", 1.0)


def _min_atm_oi() -> float:
    return _env_float("CRYPTO_GEX_MIN_ATM_OI", 50.0)


def _disp_lookback() -> int:
    # 만기창 변위 측정 봉수(15m). 기본 96 = 24h.
    return _env_int("CRYPTO_GEX_DISP_LOOKBACK", 96)


def _min_disp_pct() -> float:
    return _env_float("CRYPTO_GEX_MIN_DISP_PCT", 0.5)


def _disp_ref_pct() -> float:
    return _env_float("CRYPTO_GEX_DISP_REF_PCT", 3.0)


def is_enabled() -> bool:
    return os.environ.get("CRYPTO_GEX_REVERSAL_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def _directional_reversal(candles: List[Any], side: str) -> bool:
    pats = [p for p in detect_reversal_candles(candles, side) if p not in _AMBIGUOUS_PATTERNS]
    return bool(pats)


class GEXReversalEngine:
    """딜러 net short gamma(GEX<0) + 만기근접·고ATM OI + 만기창 변위 + 반전캔들 → 변위 fade (BTC/ETH)."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        ccy = _CCY.get(snapshot.symbol)
        if ccy is None:  # BTC/ETH 외 옵션 데이터 없음
            return None

        candles = snapshot.candles_15m
        if len(candles) < _MIN_CANDLES:
            return None

        # 5a. non-panic (폭력 cascade 중 fade = 칼날)
        vol_state = getattr(snapshot, "vol_state", "unknown")
        if vol_state == "panic":
            return None

        # 1+2+3. GEX 국면 게이트
        gex = get_default_client().get_gex(ccy)
        if gex is None:
            return None
        if gex.gex_sign != "negative":          # 1. net GEX < 0 만(FRL 반전 최강)
            return None
        if gex.expiry_days > _expiry_max_days():  # 2. 만기 근접
            return None
        if not math.isfinite(gex.atm_oi) or gex.atm_oi < _min_atm_oi():  # 2. high ATM OI
            return None
        if gex.sign_source == "prior":           # 3. flow-informed 부호만(하드코딩 회귀 skip)
            return None

        # 4. 만기창 가격 변위 → fade 방향
        lookback = min(_disp_lookback(), len(candles) - 1)
        if lookback < 1:
            return None
        ref_close = float(candles[-1 - lookback].close)
        cur_close = float(candles[-1].close)
        if ref_close <= 0:
            return None
        disp_pct = (cur_close - ref_close) / ref_close * 100.0
        if not math.isfinite(disp_pct) or abs(disp_pct) < _min_disp_pct():
            return None
        side = "short" if disp_pct > 0 else "long"   # 위로 밀렸으면 fade down

        analysis = analyze_snapshot(snapshot)
        if side == "long" and analysis.block_long:
            return None
        if side == "short" and analysis.block_short:
            return None

        # 5. 방향성 반전캔들(변위 되돌림 turn — R4: momentum 지속 아닌 반전 확인)
        if not _directional_reversal(candles, side):
            return None

        atr_value = wilder_atr(candles, _ATR_PERIOD)
        if atr_value is None or not math.isfinite(atr_value) or atr_value <= 0:
            return None

        entry = cur_close
        _geom = fade_sl_tp(snapshot, candles, atr_value, side)
        if _geom is None:
            return None
        stop_loss, take_profit_1, take_profit_2 = _geom

        adjusted = apply_sltp_multiplier(
            entry_price=entry, stop_loss=stop_loss,
            take_profit_1=take_profit_1, take_profit_2=take_profit_2,
            multiplier=analysis.volatility.sltp_multiplier, side=side,
        )

        flip_s = f"{gex.gamma_flip_strike:.0f}" if gex.gamma_flip_strike else "none"
        reason = (
            f"GEX 만기반전 {side}: net_gex={gex.net_gex:.2e}(<0 short-γ) flip={flip_s} "
            f"spot={gex.spot_price:.0f} days={gex.expiry_days:.2f} atm_oi={gex.atm_oi:.0f} "
            f"disp={disp_pct:+.2f}% src={gex.sign_source}(n={gex.n_flow_trades}) + 반전캔들; "
            f"vol_state={vol_state}, analysis={analysis.verdict}"
        )

        _setup_cond = gex_reversal_conditions(
            expiry_days=gex.expiry_days, expiry_max=_expiry_max_days(),
            atm_oi=gex.atm_oi, total_oi=gex.total_oi,
            disp_pct=disp_pct, disp_ref=_disp_ref_pct(),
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
            engine_name="GEXReversal",
            setup_conditions=_setup_cond,
            entry_factors=(
                f"net GEX<0 (딜러 short-γ, {gex.net_gex:.2e})",
                f"만기 {gex.expiry_days:.2f}d + ATM OI {gex.atm_oi:.0f}",
                f"만기창 변위 {disp_pct:+.2f}% → {side} fade",
                f"방향성 반전캔들 + flow부호({gex.sign_source})",
            ),
        )
