from engine.observe.analysis.confluence import MAX_ORDERBOOK_SCORE_IMPACT
from engine.observe.analysis.events import score_crypto_event_risk
from engine.observe.analysis.market_bias import evaluate_market_bias


def test_market_bias_exposes_component_reports_and_scores():
    report = evaluate_market_bias(
        us_indices={
            "nasdaq_change_pct": 1.3,
            "sp500_change_pct": 0.9,
            "vix_change_pct": -6.0,
        },
        earnings_events=(
            {"ticker": "NVDA", "tier": "mega_tech", "direction": "risk_on"},
        ),
        liquidity_context={"funding_rate": -0.004},
        volatility_context={"zone": "quiet"},
    )

    component_names = {component.name for component in report.component_reports}

    assert report.preferred_side == "long"
    assert "us_indices" in component_names
    assert "earnings" in component_names
    assert "liquidity" in component_names
    assert report.components["us_indices_risk_on"] == 24
    assert report.components["earnings_risk_on"] == 16
    assert report.components["crowded_shorts"] == 8


def test_market_bias_ignores_stale_social_event_by_ttl():
    active = evaluate_market_bias(
        social_events=(
            {
                "author": "Elon Musk",
                "topic": "crypto",
                "direction": "risk_off",
                "impact": 5,
            },
        )
    )
    stale = evaluate_market_bias(
        social_events=(
            {
                "author": "Elon Musk",
                "topic": "crypto",
                "direction": "risk_off",
                "impact": 5,
                "timestamp": "2000-01-01T00:00:00+00:00",
                "ttl_minutes": 30,
            },
        )
    )

    # [S2b 2026-06-15] social(뉴스) weight=0 → 진입 score 미반영(뉴스=추세+관리지 진입 아님).
    # TTL 동작은 component 브레이크다운(social_risk_off 존재/부재)으로 검증(weight 무관 기록).
    assert active.score == 0                              # 뉴스 단독은 진입 score 0
    assert active.components["social_risk_off"] < 0       # 활성 이벤트는 브레이크다운에 기록
    assert stale.score == 0
    assert "social_risk_off" not in stale.components      # 만료 이벤트는 미기록(TTL 작동)


def test_event_severity_hierarchy_blocks_fomc_flag():
    report = score_crypto_event_risk({"event_flags": ("FOMC",)})

    assert report.gate == "BLOCK"
    assert report.block_entry
    assert report.breakdown["fomc"] >= 40


def test_orderbook_policy_keeps_book_as_auxiliary_signal():
    assert MAX_ORDERBOOK_SCORE_IMPACT <= 12
