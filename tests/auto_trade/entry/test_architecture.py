from pathlib import Path


ROOT = Path("00_auto_trade/src/auto_trade/entry")


def test_entry_layer_has_no_direct_risk_execution_broker_or_env_dependency():
    text = "\n".join(path.read_text(encoding="utf-8") for path in ROOT.glob("*.py"))
    forbidden = (
        "auto_trade.risk",
        "auto_trade.execution",
        "trade.risk",
        "trade.execute",
        "submit_order",
        "os.getenv",
    )
    assert not [token for token in forbidden if token in text]
