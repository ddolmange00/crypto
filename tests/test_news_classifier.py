"""tests/test_news_classifier.py — 뉴스 분류 코어 SSOT(S0).

핀: relevance ⊥ severity ⊥ direction 직교 분리 · 호재/악재 방향(social _classify_headline 충실 이식) ·
   severity 재사용(classify_headline) · FP("Starlink" relevance↑·severity0) · batch · graceful.
"""
from engine.observe.scanner.news_classifier import (
    NewsAssessment, assess_headline, assess_batch, _classify_direction,
)
from engine.observe.scanner import social_monitor_client as smc
from engine.risk.risk.news_sentiment_gate import classify_headline


# ── 직교 3축 분리 (FP 근본해소) ────────────────────────────────────────────
def test_general_news_high_relevance_zero_severity():
    """'Starlink' 류 일반뉴스: 외부 relevance 높아도 severity 0 (직교 분리 = FP 근본해소)."""
    a = assess_headline("Starlink connecting schools on remote islands",
                        external_relevance=5, source="newsapi")
    assert a.impact == 0                 # severity(변동성 충격) = 0 (키워드 없음)
    assert a.category == "none"
    assert a.relevance > 0.0             # relevance(외부 5) 는 별도 축에 보존
    assert a.direction == "neutral"      # 호재/악재 아님


def test_hack_high_severity():
    a = assess_headline("Major exchange hacked, funds stolen", source="coindesk")
    assert a.impact >= 70 and a.category == "hack"   # severity = classify_headline 재사용
    assert a.source_tier == 1


# ── 호재/악재 방향 (social _classify_headline 충실 이식) ──────────────────────
def test_direction_bullish():
    a = assess_headline("SEC approve Bitcoin ETF, crypto friendly")
    assert a.direction == "bullish" and a.sentiment > 0


def test_direction_bearish():
    a = assess_headline("SEC lawsuit and crackdown, crypto ban incoming")
    assert a.direction == "bearish" and a.sentiment < 0


def test_direction_port_matches_social_monitor():
    """이식 충실성: _classify_direction 의 direction 이 social_monitor _classify_headline 과 정합
    (risk_on↔bullish / risk_off↔bearish). S2 producer-delegation byte-identical 보장."""
    for hl in ("SEC approve Bitcoin ETF", "crypto ban crackdown sanction",
               "Powell dovish rate cut", "random unrelated text", "Trump tariff sanction"):
        direction, speaker, sent, _ = _classify_direction(hl)
        sp2, dir2, sent2, _ = smc._classify_headline(hl)
        mapped = {"risk_on": "bullish", "risk_off": "bearish", "": "neutral"}[dir2]
        assert direction == mapped, hl
        assert speaker == sp2, hl
        assert abs(sent - sent2) < 1e-9, hl


# ── severity 재사용(SSOT) ──────────────────────────────────────────────────
def test_severity_reuses_classify_headline():
    for hl in ("exchange hack", "delist token", "trading halt", "SEC lawsuit",
               "FOMC minutes", "ETF approval", "nothing here"):
        a = assess_headline(hl)
        sev, cat = classify_headline(hl)
        assert a.impact == sev and a.category == cat, hl


# ── confidence ─────────────────────────────────────────────────────────────
def test_confidence_zero_when_neutral():
    assert assess_headline("totally unrelated headline").confidence == 0.0


def test_confidence_higher_for_tier1():
    a1 = assess_headline("SEC approve Bitcoin ETF crypto", source="reuters")   # tier1
    a3 = assess_headline("SEC approve Bitcoin ETF crypto", source="randomblog")  # tier3
    assert a1.confidence > a3.confidence > 0


# ── relevance: 심볼 직접언급 ─────────────────────────────────────────────────
def test_relevance_symbol_mention():
    a = assess_headline("Bitcoin surges on ETF approval", symbols=("BTCUSDT",))
    assert a.relevance >= 0.8


# ── batch + graceful ───────────────────────────────────────────────────────
def test_assess_batch_and_symbol_extract():
    out = assess_batch([
        {"headline": "BTC exchange hack drains funds", "source": "coindesk", "currencies": [{"code": "BTC"}]},
        {"title": "ETH ETF approval", "impact": 4, "currency": "ETH"},
        {"not_a_headline": 1},          # 빈 헤드라인 → neutral
        "not a dict",                    # graceful skip
    ])
    assert len(out) == 3
    assert out[0].category == "hack" and "BTCUSDT" in out[0].symbols
    assert out[1].direction == "bullish" and "ETHUSDT" in out[1].symbols
    assert out[2].direction == "neutral" and out[2].impact == 0


def test_empty_headline_graceful():
    a = assess_headline("")
    assert a.direction == "neutral" and a.impact == 0 and a.relevance == 0.0
