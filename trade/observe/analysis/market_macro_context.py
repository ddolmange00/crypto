"""연속 매크로/뉴스 컨텍스트 SSOT (관측 foundation, 비행동).

주인님 지시(2026-06-08): NASDAQ·트럼프·전환뉴스 같은 매크로/뉴스를 진입+포지션관리에 *연속*
활용. 현재 매크로는 daily_bias 에서 하루 1회만 쓰이고 position_monitor 엔 전무 + 매크로 시계열
로그가 없어 "매크로가 crypto 결과를 예측하나"를 검증조차 못 함(설계 워크플로 wy9mvysu7).

본 모듈 = **단일 불변 컨텍스트 객체 + 빌더**. 방향/강도는 기존 검증 스코어러
``engine.macro_bias.compute_macro_bias`` 를 **재사용**(SSOT — 4번째 발산 매크로 스코어러 금지,
conviction-오염 교훈). 순수함수·fail-soft·부작용 0. **관측용**(로깅) — 진입/청산 *행동*은 본
컨텍스트로 데이터 검증 후 별도 enforce(프로세스 [[feedback_trading_algo_vetting]]).

guardrails(설계): crypto-NASDAQ 디커플링(US세션 의존)·index staleness(US장 마감 시 stale)·
뉴스 lag — 따라서 ``session_us_open`` 을 실어 enforce 경로가 US장 마감 중 index 신호를 무시할
수 있게 한다. macro_strength 는 *관측-grade*(정규화 move 크기) — 실제 임계는 observe 데이터로.
"""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, List, Optional

logger = logging.getLogger("crypto.engine.observe.analysis.market_macro_context")


@dataclass(frozen=True)
class MarketMacroContext:
    macro_direction: str = "neutral"   # bullish | bearish | neutral (risk_regime ON/OFF/NEUTRAL 매핑)
    macro_strength: float = 0.0        # 0..1 관측-grade(정규화 move 크기; 실임계는 데이터로)
    risk_regime: str = "NEUTRAL"       # compute_macro_bias 원값(ON/OFF/NEUTRAL)
    nasdaq_pct: Optional[float] = None
    sp500_pct: Optional[float] = None
    vix_level: Optional[float] = None
    dxy_pct: Optional[float] = None
    news_sentiment: Optional[float] = None
    top_news: tuple = field(default_factory=tuple)
    session_us_open: bool = False
    source: str = "none"               # live | degraded | none
    built_at: float = 0.0

    def conflicts_with(self, side: str) -> bool:
        """포지션/신호 방향이 매크로 방향과 반대인가(관측용 충돌 판정).
        롱인데 bearish, 숏인데 bullish = 충돌. neutral 은 충돌 아님."""
        s = str(side or "").lower()
        if self.macro_direction == "bullish" and s == "short":
            return True
        if self.macro_direction == "bearish" and s == "long":
            return True
        return False


_EMPTY = MarketMacroContext()


def _session_us_open(now: Optional[datetime] = None) -> bool:
    """US 정규장(대략 13:30~20:00 UTC, 월~금) 여부. index 신호 staleness 판정용(근사)."""
    dt = now or datetime.now(timezone.utc)
    if dt.weekday() >= 5:   # 토/일
        return False
    minutes = dt.hour * 60 + dt.minute
    return 13 * 60 + 30 <= minutes <= 20 * 60


def _f(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    if f != f or f in (float("inf"), float("-inf")):
        return None
    return f


def build_macro_context(snapshot: Any, *, now: Optional[datetime] = None) -> MarketMacroContext:
    """snapshot(us_indices/social_events/news_sentiment) → MarketMacroContext. fail-soft: 어떤
    실패도 _EMPTY(neutral) 로 graceful. 방향/강도는 compute_macro_bias 재사용(SSOT)."""
    try:
        us = getattr(snapshot, "us_indices", None) or {}
        # 방향/regime: 기존 스코어러 재사용(재유도 금지). indices_override 로 yfinance 재fetch 회피.
        direction = "neutral"
        risk_regime = "NEUTRAL"
        source = "none"
        try:
            from trade.observe.macro_bias import compute_macro_bias
            bias = compute_macro_bias(indices_override=us if us else None)
            risk_regime = str(bias.get("risk_regime") or "NEUTRAL")
            source = str(bias.get("source") or "none")
            direction = {"ON": "bullish", "OFF": "bearish"}.get(risk_regime, "neutral")
        except Exception as exc:  # noqa: BLE001 — 매크로 스코어러 실패는 neutral 로 degrade(비행동)
            logger.debug("[macro_context] compute_macro_bias failed (neutral): %s", exc)

        nasdaq_pct = _f(us.get("nasdaq_change_pct"))
        sp500_pct = _f(us.get("sp500_change_pct"))
        vix_level = _f(us.get("vix_level"))
        dxy_pct = _f(us.get("dollar_index_change_pct"))
        news_sentiment = _f(getattr(snapshot, "news_sentiment", None))

        # macro_strength: 관측-grade 정규화 move 크기(2% spx / 2.5% ndx ≈ 1.0). neutral 이면 0.
        # 새 가중 스코어러 아님 — 단순 magnitude 노출(실임계는 observe 데이터로).
        if direction == "neutral":
            strength = 0.0
        else:
            mags = [abs(sp500_pct or 0.0) / 2.0, abs(nasdaq_pct or 0.0) / 2.5]
            strength = max(0.0, min(1.0, max(mags)))

        # top_news: social_events 헤드라인 일부(관측).
        top_news: List[str] = []
        for ev in (getattr(snapshot, "social_events", None) or ())[:3]:
            if isinstance(ev, dict):
                h = ev.get("headline") or ev.get("topic") or ev.get("speaker") or ""
                if h:
                    top_news.append(str(h)[:80])

        return MarketMacroContext(
            macro_direction=direction,
            macro_strength=round(strength, 3),
            risk_regime=risk_regime,
            nasdaq_pct=nasdaq_pct,
            sp500_pct=sp500_pct,
            vix_level=vix_level,
            dxy_pct=dxy_pct,
            news_sentiment=news_sentiment,
            top_news=tuple(top_news),
            session_us_open=_session_us_open(now),
            source=source,
            built_at=time.time(),
        )
    except Exception as exc:  # noqa: BLE001 — 빌더 전체 fail-soft: 어떤 실패도 비행동 neutral
        logger.debug("[macro_context] build failed (neutral): %s", exc)
        return _EMPTY


__all__ = ["MarketMacroContext", "build_macro_context"]
