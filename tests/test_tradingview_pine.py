from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PINE = ROOT / "tradingview" / "crypto_project_macro_bias.pine"


def test_tradingview_pine_script_contains_v6_indicator_and_alerts():
    text = PINE.read_text(encoding="utf-8")

    assert "//@version=6" in text
    assert "indicator(\"CRYPTO PROJECT Macro Bias Signals\"" in text
    assert "plotshape(longSignal" in text
    assert "plotshape(shortSignal" in text
    assert "alertcondition(longSignal" in text
    assert "alertcondition(shortSignal" in text


def test_tradingview_pine_script_exposes_manual_market_bias_input():
    text = PINE.read_text(encoding="utf-8")

    assert "Market bias" in text
    assert "Long favored" in text
    assert "Short favored" in text
    assert "Stand down" in text
