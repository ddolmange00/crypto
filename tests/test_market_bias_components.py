from engine.analysis.confluence import MAX_ORDERBOOK_SCORE_IMPACT
from engine.analysis.events import score_crypto_event_risk
from engine.analysis.market_bias import evaluate_market_bias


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

    assert active.score < 0
    assert active.components["social_risk_off"] < 0
    assert stale.score == 0
    assert "social_risk_off" not in stale.components


def test_event_severity_hierarchy_blocks_fomc_flag():
    report = score_crypto_event_risk({"event_flags": ("FOMC",)})

    assert report.gate == "BLOCK"
    assert report.block_entry
    assert report.breakdown["fomc"] >= 40


def test_orderbook_policy_keeps_book_as_auxiliary_signal():
    assert MAX_ORDERBOOK_SCORE_IMPACT <= 12
