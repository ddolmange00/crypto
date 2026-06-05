from pathlib import Path

from scripts.safety_invariant_check import run_self_test, scan_paths, scan_text_line


def test_scan_text_line_detects_forbidden_execution_endpoint_and_live_flag():
    issues = []
    issues.extend(
        scan_text_line(
            Path("engine/execution/binance_virtual.py"),
            1,
            'BASE = "https://fapi.binance.com"',
        )
    )
    issues.extend(
        scan_text_line(
            Path("engine/execution/binance_virtual.py"),
            2,
            'parser.add_argument("--live")',
        )
    )
    issues.extend(
        scan_text_line(
            Path("engine/execution/binance_virtual.py"),
            3,
            "quantity = round(quantity, 3)",
        )
    )
    rule_ids = {issue.rule_id for issue in issues}

    assert "forbidden_execution_endpoint" in rule_ids
    assert "live_execution_flag" in rule_ids
    assert "generic_round_order_value" in rule_ids


def test_scan_text_line_allows_typed_llm_response_attribute():
    issues = scan_text_line(
        Path("engine/ai_native/action_executor.py"),
        10,
        "action = response.action",
    )

    assert issues == []


def test_default_safety_targets_are_clean():
    assert scan_paths(["config/settings.py", "engine/execution/binance_virtual.py", "engine/ai_native"]) == []


def test_self_test_passes():
    assert run_self_test() == 0
