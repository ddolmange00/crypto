from pathlib import Path

from scripts.diagnostics.safety_invariant_check import (
    DEFAULT_TARGETS,
    KILL_SWITCH_GATE_ANCHORS,
    run_self_test,
    scan_kill_switch_wiring,
    scan_orphan_env_keys,
    scan_paths,
    scan_text_line,
)

# V3 execution-sensitive path (2026-07-20): V2 trade/**/engine/** trees were purged
# (commit 5dbc104); live code is 00_auto_trade/src/auto_trade/** only.
_V3_EXECUTE = "00_auto_trade/src/auto_trade/execution/adapter.py"
_V3_MANAGE_LLM = "00_auto_trade/src/auto_trade/position/llm.py"


def test_scan_text_line_detects_forbidden_execution_endpoint_and_live_flag():
    issues = []
    issues.extend(
        scan_text_line(
            Path(_V3_EXECUTE),
            1,
            'BASE = "https://fapi.binance.com"',
        )
    )
    issues.extend(
        scan_text_line(
            Path(_V3_EXECUTE),
            2,
            'parser.add_argument("--live")',
        )
    )
    issues.extend(
        scan_text_line(
            Path(_V3_EXECUTE),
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
        Path(_V3_MANAGE_LLM),
        10,
        "action = response.action",
    )

    assert issues == []


def test_public_market_data_constant_is_the_only_mainnet_host_allowance():
    allowed = scan_text_line(
        Path("00_auto_trade/src/auto_trade/storage/endpoints.py"),
        8,
        'BINANCE_PUBLIC_USDM_REST_URL = "https://fapi.binance.com"',
    )
    renamed = scan_text_line(
        Path("00_auto_trade/src/auto_trade/storage/endpoints.py"),
        9,
        'EFFECT_URL = "https://fapi.binance.com"',
    )
    execution = scan_text_line(
        Path("00_auto_trade/src/auto_trade/execution/adapter.py"),
        9,
        'BINANCE_PUBLIC_USDM_REST_URL = "https://fapi.binance.com"',
    )

    assert allowed == []
    assert {issue.rule_id for issue in renamed} == {"forbidden_execution_endpoint"}
    assert {issue.rule_id for issue in execution} == {"forbidden_execution_endpoint"}


def test_default_safety_targets_are_clean():
    # The whole V3 live tree (+ still-imported config/settings.py) must carry no mainnet
    # order endpoint / live-flag error and no round-order warning.
    assert scan_paths(DEFAULT_TARGETS) == []


def test_kill_switch_gate_anchors_are_present_in_v3_tree():
    # 정책3 재배선(2026-07-20): every kill-gate anchor must resolve to a live V3 module/symbol,
    # so a structural un-wiring of the durable kill authority is caught at exit time.
    for rel, _anchor in KILL_SWITCH_GATE_ANCHORS:
        assert rel.startswith("00_auto_trade/src/auto_trade/"), rel
    assert scan_kill_switch_wiring() == []


def test_self_test_passes():
    assert run_self_test() == 0


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_orphan_env_key_lint_flags_only_unconsumed_keys(tmp_path):
    # Consumer code: one literal read, one dynamic-prefix read.
    _write(
        tmp_path / "engine" / "mod.py",
        'import os\n'
        'os.getenv("CRYPTO_REAL_LITERAL")\n'
        'os.environ.get(f"CRYPTO_DYN_FACTOR_{name}")\n',
    )
    # tests/ dir must NOT count as a consumer (excluded).
    _write(tmp_path / "tests" / "t.py", 'x = "CRYPTO_ORPHAN_VIA_TEST_ONLY"\n')
    env = tmp_path / ".env"
    _write(
        env,
        "CRYPTO_REAL_LITERAL=1\n"
        "CRYPTO_DYN_FACTOR_BTC=0.8\n"
        "CRYPTO_ORPHAN_VIA_TEST_ONLY=1\n"
        "CRYPTO_TRUE_ORPHAN=1\n",
    )
    issues = scan_orphan_env_keys(str(env), root=tmp_path)
    flagged = {i.excerpt.split("=")[0] for i in issues}

    assert all(i.rule_id == "orphan_env_key" and i.severity == "warning" for i in issues)
    assert flagged == {"CRYPTO_TRUE_ORPHAN", "CRYPTO_ORPHAN_VIA_TEST_ONLY"}
    assert "CRYPTO_REAL_LITERAL=1" not in {i.excerpt for i in issues}
    assert not any("CRYPTO_DYN_FACTOR" in i.excerpt for i in issues)


def test_orphan_env_key_lint_missing_env_is_not_an_error(tmp_path):
    assert scan_orphan_env_keys(str(tmp_path / "nonexistent.env"), root=tmp_path) == []


def test_live_env_has_no_orphan_keys():
    # Guards against the "기록=완료 / 코드=부재" failure mode in the live .env.
    # Skips cleanly on checkouts without a local .env (CI).
    issues = scan_orphan_env_keys()
    assert issues == [], "\n".join(f"{i.excerpt}" for i in issues)
