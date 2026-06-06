"""engine/review/a5_positioning_observe.py — A5 포지셔닝 괴리 observe 로거 + baseline 생산자.

매 스캔 호출되어 (1) 괴리 baseline 을 누적(record→z-score history 생산) (2) would-action 관측
로깅(나중 net-R cohort 검증용). **순수 관측** — 주문/리스크/진입 무접촉. CrowdFade 엔진이
이 baseline 을 읽어 동적 z 임계를 쓴다(엔진 자신은 record 안 함 → lookahead 차단은 호출 순서로:
관측 record 는 신호생성 **후** 호출).

배선(bot.py 스캔 루프): 신호 생성 **후** 심볼별 `observe_positioning(snapshot)` 1회.
gate: `CRYPTO_A5_OBSERVE`(default ON — 검증된 비간섭 관측, [[feedback_verified_features_default_on]]).
"""
from __future__ import annotations

import logging
import math
import os
from typing import Any, Optional

from engine.analysis.divergence_baseline import get_default_provider
from engine.analysis.positioning import classify_taker_flow, compute_divergence

logger = logging.getLogger(__name__)

_Z_FADE = 2.0  # CrowdFade 엔진 default 와 동일(통계 컷) — would-action parity.


def _observe_enabled() -> bool:
    return os.environ.get("CRYPTO_A5_OBSERVE", "1").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _price_change(candles: Any) -> Optional[float]:
    """마지막 closed 15m 종가 변화율(%) — taker flow 4분면 price 축."""
    try:
        if not candles or len(candles) < 2:
            return None
        prev = float(candles[-2].close)
        cur = float(candles[-1].close)
        if prev <= 0:
            return None
        return (cur - prev) / prev * 100.0
    except (AttributeError, TypeError, ValueError):
        return None


def observe_positioning(snapshot: Any) -> None:
    """괴리 baseline 누적 + would-action 관측 로깅. 실패는 절대 스캔으로 전파 안 함."""
    if not _observe_enabled():
        return
    try:
        sym = getattr(snapshot, "symbol", "?")
        crowd = _num(getattr(snapshot, "long_short_ratio", None))
        top = _num(getattr(snapshot, "top_long_short_ratio", None))
        taker = _num(getattr(snapshot, "taker_buy_sell_ratio", None))
        div = compute_divergence(crowd, top)
        if div is None:
            return

        provider = get_default_provider()
        # z 는 record **전** 읽음(과거 history 만 → 현재 div 미포함, lookahead 0).
        z = provider.zscore(sym, div)
        provider.record(sym, div)  # 누적(autoflush 영속). 다음 스캔부터 history 반영.

        # taker flow 4분면(부호) — oi=open_interest_change_pct, price=15m 종가변화.
        oi = _num(getattr(snapshot, "open_interest_change_pct", None))
        pchg = _price_change(getattr(snapshot, "candles_15m", None))
        flow = classify_taker_flow(
            taker, oi, pchg,
            oi_significant=oi is not None and abs(oi) > 0.0,
            price_significant=pchg is not None and abs(pchg) > 0.0,
        )

        # would-action(엔진 parity): |z|≥thr + taker fade측 → would_fade.
        would = "none"
        if z is not None and abs(z) >= _Z_FADE and taker is not None and taker > 0:
            if z > 0 and taker < 1.0:
                would = "fade_short"   # 군중 과매수 + 능동매도 → 숏 fade 후보
            elif z < 0 and taker > 1.0:
                would = "fade_long"

        logger.info(
            "a5_positioning_observe symbol=%s div=%.4f z=%s crowd=%s top=%s taker=%s "
            "flow=%s/%s would=%s n=%d",
            sym, div, (f"{z:+.2f}" if z is not None else "na"),
            (f"{crowd:.2f}" if crowd is not None else "na"),
            (f"{top:.2f}" if top is not None else "na"),
            (f"{taker:.2f}" if taker is not None else "na"),
            flow.quadrant.value, ("conf" if flow.taker_confirms else "unconf"),
            would, provider.sample_count(sym),
        )
    except Exception as exc:  # noqa: BLE001 — 관측이 스캔/매매를 절대 깨지 않게
        logger.debug("a5_positioning_observe failed %s: %s", getattr(snapshot, "symbol", "?"), exc)


__all__ = ["observe_positioning"]
