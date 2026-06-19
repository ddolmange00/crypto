"""IMP-377 A5 — 군중↔스마트머니 포지셔닝 괴리 fade 엔진 (동적 z-score 파라미터화).

연구: 소액 군중(globalLongShortAccountRatio)이 한쪽으로 쏠렸는데 상위 트레이더
(topLongShortPositionRatio=스마트머니)는 추종 안 하면 = 군중 과포지션이 잡힐 위험.
괴리 = ln(crowd/top). 거기에 능동 taker 흐름이 군중 반대편으로 돌고(공격자 전환) 방향성
반전캔들이 뜨면 = 군중이 잡히기 시작 → fade.

⭐ 동적 파라미터화(핵심): 괴리 "극단"을 **고정 마법수가 아니라 심볼별 자기 rolling 분포 대비
robust z-score**(divergence_baseline provider)로 판정. 한산대/활황대 무관하게 그 심볼의 정상
범위 대비 몇 σ 벗어났나로 — 과적합·시장상황 변화에 강건.

진입(4중 게이트):
  1. 괴리 z-extreme — |z| ≥ _z_threshold. z>0(군중 과매수)→숏 fade / z<0(군중 과매도)→롱 fade.
     (baseline 표본 부족 시 z=None→skip: 검증 안 된 임계로 진입 금지.)
  2. taker 공격자 전환 — fade 측 우세(숏 fade=taker<1 매도우세 / 롱 fade=taker>1). None→skip.
  3. non-panic vol_state(폭력 cascade 중 fade=칼날) + analyze_snapshot 비차단.
  4. 방향성 반전캔들(군중이 잡히는 turn 확인).

Risk: ATR geometry(vol_state 동적 threshold_resolver), R-multiple TP(SL 확장돼도 R:R 보존),
trade_style="scalp"(역추세 타이트). default ON·가동중(`CRYPTO_CROWD_FADE_ENABLED`) → paper 관측.
A5 snapshot 배선(top_long_short_ratio/taker_buy_sell_ratio) + baseline 누적 선행 필요.

스코프: "포지셔닝 괴리 fade" 테제만 — basis 가격괴리(E7 BasisExtremeFade)·청산 capitulation
(E6/E8)·OHLCV CVD div(cvd_divergence)와 데이터원 직교(중복 0). regime suppression=AB-0031 별도.
"""
from __future__ import annotations

import math
import os
from typing import Any, List, Optional

from engine.observe.analysis.confluence import analyze_snapshot
from engine.observe.analysis.divergence_baseline import get_default_provider
from engine.observe.analysis.positioning import compute_divergence
from engine.observe.analysis.reversal_candle import detect_reversal_candles
from engine.observe.analysis.technical import wilder_atr
from engine.observe.analysis.volatility import apply_sltp_multiplier
from engine.observe.scanner.market_data import MarketSnapshot
from engine.decide.signal.setup_primitives import crowd_fade_conditions
from engine.decide.signal.threshold_resolver import resolve as _resolve_th
from engine.decide.signal.trend_pullback import TradeSignal

_ATR_PERIOD = 14
_MIN_CANDLES = 30
_AMBIGUOUS_PATTERNS = ("도지 캔들", "인사이드바")


def _z_threshold() -> float:
    """괴리 z-extreme 임계(σ). 2.0 = 심볼 자기분포 95th 근방 — 가격 마법수 아닌 통계 컷오프.

    z-공간 컷이라 실제 트리거되는 괴리값은 심볼별 분포에 자동 적응(동적 파라미터화의 핵심).
    """
    try:
        return abs(float(os.environ.get("CRYPTO_CROWD_FADE_Z", "2.0")))
    except (TypeError, ValueError):
        return 2.0


def is_enabled() -> bool:
    return os.environ.get("CRYPTO_CROWD_FADE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _directional_reversal(candles: List[Any], side: str) -> bool:
    pats = [p for p in detect_reversal_candles(candles, side) if p not in _AMBIGUOUS_PATTERNS]
    return bool(pats)


class CrowdFadeEngine:
    """군중↔스마트머니 괴리(동적 z) + taker 전환 + 반전캔들 → crowded positioning fade."""

    def evaluate(self, snapshot: MarketSnapshot) -> Optional[TradeSignal]:
        candles = snapshot.candles_15m
        if len(candles) < _MIN_CANDLES:
            return None

        # 1. 괴리 z-extreme (동적) — crowd/top LSR 필요. None=데이터없음→skip.
        crowd = _num(getattr(snapshot, "long_short_ratio", None))
        top = _num(getattr(snapshot, "top_long_short_ratio", None))
        if crowd is None or top is None or crowd <= 0 or top <= 0:
            return None
        div = compute_divergence(crowd, top)
        if div is None:
            return None
        # baseline 대비 robust z (record 전 read → 과거만, lookahead 0). 표본부족=None→skip.
        z = get_default_provider().zscore(snapshot.symbol, div)
        if z is None:
            return None
        thr = _z_threshold()
        if abs(z) < thr:
            return None

        # 방향 = **div(경제신호) 부호**, z 는 극단성 게이트 + div·z 동부호 요구.
        # Codex S1: z=(div−median)/MAD 라 baseline median≠0 이면 z 부호≠div 부호 가능 →
        # z 부호로 방향 잡으면 군중추종 재앙. 동부호 불일치(모호)는 skip.
        #   div>0: 군중이 스마트머니보다 과매수 → 숏 fade
        #   div<0: 군중 과매도 → 롱 fade
        if div > 0 and z > 0:
            side = "short"
        elif div < 0 and z < 0:
            side = "long"
        else:
            return None

        # 4a. non-panic
        vol_state = getattr(snapshot, "vol_state", "unknown")
        if vol_state == "panic":
            return None

        # 2. taker 공격자 전환 — fade 측 우세 확인. None=확인불가→skip.
        taker = _num(getattr(snapshot, "taker_buy_sell_ratio", None))
        if taker is None or taker <= 0:
            return None
        if side == "short" and taker >= 1.0:    # 숏 fade 인데 매수우세 → 군중 안 잡힘, skip
            return None
        if side == "long" and taker <= 1.0:     # 롱 fade 인데 매도우세 → skip
            return None

        analysis = analyze_snapshot(snapshot)
        if side == "long" and analysis.block_long:
            return None
        if side == "short" and analysis.block_short:
            return None

        # 3. 방향성 반전캔들 (군중이 잡히는 turn)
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

        crowd_desc = "군중 과매수(z>0)" if side == "short" else "군중 과매도(z<0)"
        reason = (
            f"Crowd fade {side}: 괴리 z={z:+.2f}(|z|≥{thr:.1f}, {crowd_desc}; "
            f"crowd LSR {crowd:.2f} vs top {top:.2f}) + taker {taker:.2f} 전환 + "
            f"방향성 반전캔들; vol_state={vol_state}, analysis={analysis.verdict}"
        )

        # 결정-증거 품질(measurement): 트리거봉 정확 conditions emit → conviction/attribution 이
        # generic DEFAULT 아닌 real edge(괴리 z·크기·taker)로 strength 측정 (engine_profile 측정프로필).
        _setup_cond = crowd_fade_conditions(z=z, thr=thr, div=div, taker=taker, side=side)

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
            engine_name="CrowdFade",
            setup_conditions=_setup_cond,
            entry_factors=(
                f"괴리 z={z:+.2f} 극단(|z|≥{thr:.1f}, {crowd_desc})",
                f"crowd LSR {crowd:.2f} vs 스마트머니 {top:.2f}",
                f"taker {taker:.2f} fade측 전환",
                f"방향성 반전캔들({side}) + non-panic({vol_state})",
            ),
        )
