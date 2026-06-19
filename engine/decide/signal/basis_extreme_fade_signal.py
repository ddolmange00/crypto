"""AB-0029 / IMP-377 E7 — perp-spot 베이시스 극단 fade 엔진 (crowded positioning).

연구: perp mark 가 spot index 와 극단으로 벌어지면(|basis|↑) = 레버리지 군중이 한쪽으로
과포지션. basis 부호가 aggressor 를 가리킨다 — perp 프리미엄(+basis)=공격적 롱 군집,
perp 디스카운트(−basis)=공격적 숏 군집. 거기에 OI 가 동시 상승하면 = 그 방향으로 신규
레버리지가 쌓이는 중(스퀴즈 연료). 반대편 방향성 반전캔들이 뜨면 군중이 잡히기 시작 → fade.

진입(4중 게이트 — 단일 basis 레벨만으로는 발화 X):
  1. basis 극단 — |basis_pct| ≥ _basis_threshold(percent). +면 롱군집→숏 fade / −면 숏군집→롱 fade.
  2. OI 군집 확인 — open_interest_change_pct ≥ _oi_min(신규 레버리지 building). None=확인불가→skip.
  3. 방향성 반전캔들 — fade 방향(숏=bearish / 롱=bullish), 도지/인사이드(양방향) 제외.
  4. non-panic — vol_state ≠ panic(폭력적 cascade 중 fade=칼날) + analyze_snapshot 비차단.

Risk: ATR geometry(vol_state 동적, threshold_resolver). SL=신호캔들 극단 너머 atr_sl_mult×ATR,
TP=R-multiple(atr_tp1/sl·atr_tp2/sl 비율 — SL 확장돼도 R:R 보존). trade_style="scalp"(역추세 타이트).
default ON·가동중(`CRYPTO_BASIS_EXTREME_FADE_ENABLED`) → paper 관측. basis_pct wiring(market_data) 선행 필요.

스코프: 본 엔진은 "군집 포지션 스퀴즈"(rising OI) 테제만 — 롱 청산 capitulation(falling OI)
변종은 E6/E8 영역(중복 회피). regime trend-suppression 은 AB-0031 regime_engine_gate 가 별도 담당.
"""
from __future__ import annotations

import math
import os
from typing import Any, List, Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.reversal_candle import detect_reversal_candles
from engine.observe.analysis.technical import wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.market_data import MarketSnapshot
from engine.decide.signal.threshold_resolver import resolve as _resolve_th
from engine.decide.signal.trend_pullback import TradeSignal

_ATR_PERIOD = 14
_MIN_CANDLES = 30
# Codex S2(SupportDipLong/VWAP) 교훈: 도지/인사이드는 양방향 → 방향성 없음 → evidence 제외.
_AMBIGUOUS_PATTERNS = ("도지 캔들", "인사이드바")


def _basis_threshold() -> float:
    """|basis_pct| 극단 임계 (percent). basis_monitor: warm≥0.3 / overheated≥1.0 참조.

    default 0.30 = notable dislocation(BTC 평상 basis 는 ±0.05% 수준 → 0.3%는 드문 신장).
    fade 는 4중 게이트라 레벨만으론 발화 X. observe 데이터로 보정.
    """
    try:
        return abs(float(os.environ.get("CRYPTO_BASIS_EXTREME_THRESHOLD", "0.30")))
    except (TypeError, ValueError):
        return 0.30


def _oi_min() -> float:
    """OI 군집 확인 최소 % 상승 (events.py: move≥5 / surge≥10 참조, 보수적 building)."""
    try:
        return float(os.environ.get("CRYPTO_BASIS_OI_MIN", "2.0"))
    except (TypeError, ValueError):
        return 2.0


def is_enabled() -> bool:
    return os.environ.get("CRYPTO_BASIS_EXTREME_FADE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def _directional_reversal(candles: List[Any], side: str) -> bool:
    pats = [p for p in detect_reversal_candles(candles, side) if p not in _AMBIGUOUS_PATTERNS]
    return bool(pats)


class BasisExtremeFadeEngine:
    """perp-spot basis 극단 + OI 군집 + 반전캔들 → crowded positioning fade."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        candles = snapshot.candles_15m
        if len(candles) < _MIN_CANDLES:
            return None

        # 1. basis 극단 게이트 (basis_pct wiring 선행 — None=데이터없음→skip)
        basis_pct = getattr(snapshot, "basis_pct", None)
        if basis_pct is None:
            return None
        try:
            basis_pct = float(basis_pct)
        except (TypeError, ValueError):
            return None
        # Codex S2: NaN 은 abs(NaN)<thr 비교를 통과(False) → gate 오염. finite 명시 검증.
        if not math.isfinite(basis_pct):
            return None
        thr = _basis_threshold()
        if abs(basis_pct) < thr:
            return None

        # 4a. non-panic vol_state (폭력적 cascade 중 fade = 칼날)
        vol_state = getattr(snapshot, "vol_state", "unknown")
        if vol_state == "panic":
            return None

        # 2. OI 군집 확인 (None=확인불가→skip; 신규 레버리지 building 만 fade)
        oi_chg = getattr(snapshot, "open_interest_change_pct", None)
        if oi_chg is None:
            return None
        try:
            oi_chg = float(oi_chg)
        except (TypeError, ValueError):
            return None
        if not math.isfinite(oi_chg):   # Codex S2: NaN<oi_min=False → gate 오염
            return None
        if oi_chg < _oi_min():
            return None

        # basis 부호 → aggressor → fade 방향
        #   +basis(perp 프리미엄, 롱 군집) → 숏 fade
        #   −basis(perp 디스카운트, 숏 군집) → 롱 fade
        side = "short" if basis_pct > 0 else "long"

        analysis = analyze_snapshot(snapshot)
        if side == "long" and analysis.block_long:
            return None
        if side == "short" and analysis.block_short:
            return None

        # 3. 방향성 반전캔들 (군중이 잡히는 turn 확인)
        if not _directional_reversal(candles, side):
            return None

        atr_value = wilder_atr(candles, _ATR_PERIOD)
        if atr_value is None or not math.isfinite(atr_value) or atr_value <= 0:
            return None

        # vol_state 동적 ATR geometry (threshold_resolver)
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
        # R-multiple 비율 — SL 이 신호캔들 극단으로 확장돼도 R:R 보존(ATR 고정 TP 의 R:R<1 함정 회피).
        tp1_r = max(0.5, tp1_mult / sl_mult) if sl_mult > 0 else 1.38
        tp2_r = max(tp1_r, tp2_mult / sl_mult) if sl_mult > 0 else 2.31

        entry = float(candles[-1].close)
        last = candles[-1]
        last_high = float(getattr(last, "high", entry) or entry)
        last_low = float(getattr(last, "low", entry) or entry)

        if side == "short":
            # SL = 신호캔들 고점 너머 보장(max) — ATR 스톱이 wick 안쪽이면 노이즈 손절.
            stop_loss = max(entry + sl_mult * atr_value, last_high + 0.10 * atr_value)
            risk = stop_loss - entry
            if risk <= 0:
                return None
            take_profit_1 = entry - tp1_r * risk
            take_profit_2 = entry - tp2_r * risk
            if not (take_profit_2 <= take_profit_1 < entry < stop_loss):
                return None
        else:  # long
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

        crowd = "롱 군집(perp 프리미엄)" if side == "short" else "숏 군집(perp 디스카운트)"
        reason = (
            f"Basis extreme fade {side}: basis={basis_pct:+.3f}% (≥{thr:.2f}%, {crowd}) + "
            f"OI {oi_chg:+.1f}% 군집(≥{_oi_min():.1f}%) + 방향성 반전캔들; "
            f"vol_state={vol_state}, analysis={analysis.verdict}"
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
            engine_name="BasisExtremeFade",
            entry_factors=(
                f"basis {basis_pct:+.3f}% 극단(≥{thr:.2f}%, {crowd})",
                f"OI {oi_chg:+.1f}% 군집 building(≥{_oi_min():.1f}%)",
                f"방향성 반전캔들({side}) 확정",
                f"non-panic(vol_state={vol_state})",
            ),
        )
