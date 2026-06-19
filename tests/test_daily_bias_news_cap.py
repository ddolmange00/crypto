"""tests/test_daily_bias_news_cap.py — S2a: 뉴스/소셜 추세 기여 ±10 캡.

핀(도리#1): 뉴스/소셜의 daily_bias 기여(components["social"])가 ±_NEWS_TREND_CAP 으로 캡된다 —
다건 risk_on 누적(무캡이면 ±48)이 ±10 으로 묶여 뉴스 단독으로 verdict(→regime/grade)를 못 흔든다.
⚠️ rep.score/verdict 자체는 live fetch(btc_dominance/cross_exchange)에 의존(비결정론) → social *컴포넌트*만 핀.
"""
from engine.observe.analysis.daily_bias_report import generate_daily_bias, _NEWS_TREND_CAP


def _social(direction, n):
    return [
        {"author": "Elon Musk", "topic": "crypto", "direction": direction,
         "sentiment": 0.9 if direction == "risk_on" else -0.9, "impact": 5,
         "headline": f"news {i}"}
        for i in range(n)
    ]


def test_news_risk_on_capped_positive():
    """risk_on 5건(무캡이면 +80) → social 기여 +10 캡."""
    rep = generate_daily_bias(social_events=_social("risk_on", 5))
    assert rep.components.get("social", 0) == _NEWS_TREND_CAP


def test_news_risk_off_capped_negative():
    """risk_off 5건(무캡이면 -80) → social 기여 -10 캡."""
    rep = generate_daily_bias(social_events=_social("risk_off", 5))
    assert rep.components.get("social", 0) == -_NEWS_TREND_CAP


def test_single_news_capped():
    """1건(impact5 = 16 > 10) → +10 캡."""
    rep = generate_daily_bias(social_events=_social("risk_on", 1))
    assert rep.components.get("social", 0) == _NEWS_TREND_CAP


def test_cap_below_favored_threshold():
    """캡(10) < FAVORED 임계(±15) — 뉴스 단독으로 NEUTRAL↔FAVORED 경계 못 넘김(설계 불변)."""
    assert _NEWS_TREND_CAP < 15
