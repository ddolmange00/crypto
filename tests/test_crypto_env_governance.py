from pathlib import Path

from engine.infra.ops.crypto_env_governance import (
    DEFAULT_SYSTEM_ENV_VALUES,
    build_env_surface_report,
    classify_crypto_env_key,
    collect_crypto_env_usages,
    collect_crypto_env_usages_from_text,
    crypto_env_flag,
    find_disallowed_crypto_env_keys,
    load_crypto_env,
    load_env_key_values,
)


def test_env_governance_classifies_allowed_key_families():
    assert classify_crypto_env_key("CRYPTO_KELTNER_RSI_ENABLED", "1").category == "entry_plugin"
    assert classify_crypto_env_key("CRYPTO_EVENT_GATE_ENABLED", "1").category == "gate"
    assert classify_crypto_env_key("CRYPTO_AINC_MODEL_REALTIME_A", "gpt").category == "app"
    assert classify_crypto_env_key("CRYPTO_MAX_PORTFOLIO_HEAT", "0.2").category == "fixed"


def test_env_governance_does_not_hide_enabled_flags_as_fixed_parameters():
    assert classify_crypto_env_key("CRYPTO_BREAKEVEN_R_ENABLED", "1").category == "gate"
    assert classify_crypto_env_key("CRYPTO_RSI_TIER_FILTER_ENABLED", "1").category == "gate"
    assert classify_crypto_env_key("CRYPTO_NEWS_FEED_ENABLED", "1").category == "app"
    assert classify_crypto_env_key("CRYPTO_AINC_NEWS_CONTEXT_ENABLED", "1").category == "app"


def test_env_governance_owns_env_parser_and_flag_semantics(tmp_path, monkeypatch):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "\n".join(
            [
                "CRYPTO_EVENT_GATE_ENABLED=1",
                "CRYPTO_DISABLED_GATE=off",
                "CRYPTO_EMPTY_VALUE=",
                "# ignored",
            ]
        ),
        encoding="utf-8",
    )

    env = load_crypto_env(env_path)

    assert env == {
        "CRYPTO_EVENT_GATE_ENABLED": "1",
        "CRYPTO_DISABLED_GATE": "off",
        "CRYPTO_EMPTY_VALUE": "",
    }
    assert crypto_env_flag(env, "CRYPTO_EVENT_GATE_ENABLED", default=False) is True
    assert crypto_env_flag(env, "CRYPTO_DISABLED_GATE", default=True) is False
    assert crypto_env_flag(env, "CRYPTO_MISSING_ENABLED", default=True) is True

    monkeypatch.setenv("CRYPTO_EVENT_GATE_ENABLED", "0")
    assert crypto_env_flag(env, "CRYPTO_EVENT_GATE_ENABLED", default=True) is False


def test_env_governance_scans_crypto_env_usage_defaults():
    text = """
import os

os.getenv("CRYPTO_ENTRY_SANITY_ENABLED", "1")
os.environ.get("CRYPTO_EXIT_SANITY_ENABLED", "0")
_env_flag("CRYPTO_EVENT_GATE_ENABLED", default=True)
_truthy_env("CRYPTO_ORPHAN_AUTO_CLOSE")
"""

    usages = collect_crypto_env_usages_from_text(text, "sample.py")

    by_key = {usage.key: usage for usage in usages}
    assert by_key["CRYPTO_ENTRY_SANITY_ENABLED"].default == "1"
    assert by_key["CRYPTO_EXIT_SANITY_ENABLED"].default == "0"
    assert by_key["CRYPTO_EVENT_GATE_ENABLED"].default == "True"
    assert by_key["CRYPTO_ORPHAN_AUTO_CLOSE"].reader == "_truthy_env"
    assert by_key["CRYPTO_ENTRY_SANITY_ENABLED"].path == "sample.py"


def test_env_surface_report_classifies_operator_system_and_review_candidates():
    usages = collect_crypto_env_usages_from_text(
        """
import os
os.getenv("CRYPTO_LLM_ENTRY_PC_ENABLED", "1")
os.getenv("CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED", "1")
os.getenv("CRYPTO_UNKNOWN_REMOVE_ENABLED", "0")
os.getenv("CRYPTO_EVENT_GATE_ENABLED", "1")
""",
        "sample.py",
    )
    env = {
        "CRYPTO_LLM_ENTRY_PC_ENABLED": "0",
        "CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED": "0",
        "CRYPTO_UNKNOWN_REMOVE_ENABLED": "0",
        "CRYPTO_EVENT_GATE_ENABLED": "1",
    }

    report = build_env_surface_report(env, usages)
    by_key = {entry.key: entry for entry in report}

    assert by_key["CRYPTO_LLM_ENTRY_PC_ENABLED"].bucket == "system_default"
    assert by_key["CRYPTO_LLM_ENTRY_PC_ENABLED"].action == "remove_false_env_to_use_code_default_on"
    assert by_key["CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED"].bucket == "review_required"
    assert by_key["CRYPTO_UNKNOWN_REMOVE_ENABLED"].bucket == "removal_candidate"
    assert by_key["CRYPTO_EVENT_GATE_ENABLED"].bucket == "operator_knob"
    assert by_key["CRYPTO_EVENT_GATE_ENABLED"].usage_count == 1


def test_env_surface_report_maps_keys_to_entry_stage_and_surface_kind():
    usages = collect_crypto_env_usages_from_text(
        """
import os
os.getenv("CRYPTO_KELTNER_RSI_ENABLED", "1")
os.getenv("CRYPTO_LLM_ENTRY_PC_ENABLED", "1")
os.getenv("CRYPTO_BROKER", "paper")
os.getenv("CRYPTO_UNKNOWN_REMOVE_ENABLED", "0")
""",
        "sample.py",
    )
    env = {
        "CRYPTO_KELTNER_RSI_ENABLED": "0",
        "CRYPTO_LLM_ENTRY_PC_ENABLED": "0",
        "CRYPTO_BROKER": "paper",
        "CRYPTO_UNKNOWN_REMOVE_ENABLED": "0",
    }

    report = build_env_surface_report(env, usages)
    by_key = {entry.key: entry for entry in report}

    assert by_key["CRYPTO_KELTNER_RSI_ENABLED"].stage == "signal_functions"
    assert by_key["CRYPTO_KELTNER_RSI_ENABLED"].surface_kind == "operator_knob"
    assert by_key["CRYPTO_LLM_ENTRY_PC_ENABLED"].stage == "entry_plan_builder"
    assert by_key["CRYPTO_LLM_ENTRY_PC_ENABLED"].surface_kind == "system_default"
    assert by_key["CRYPTO_BROKER"].stage == "order_executor"
    assert by_key["CRYPTO_BROKER"].surface_kind == "operator_knob"
    assert by_key["CRYPTO_UNKNOWN_REMOVE_ENABLED"].surface_kind == "removal_candidate"


def test_env_governance_rejects_system_default_observe_toggles():
    assert classify_crypto_env_key("CRYPTO_MFE_PATH_OBSERVER_ENABLED", "1").category == "disallowed"
    assert classify_crypto_env_key("CRYPTO_PULLBACK_QUEUE_ENABLED", "1").category == "disallowed"
    assert classify_crypto_env_key("CRYPTO_SCENARIO_COORD_OBSERVE", "1").category == "disallowed"
    assert classify_crypto_env_key("CRYPTO_SCENARIO_PROB_OBSERVE_ENABLED", "1").category == "disallowed"


def test_active_env_has_no_disallowed_crypto_toggles():
    env = load_env_key_values(Path(".env"))
    disallowed = find_disallowed_crypto_env_keys(env)

    assert disallowed == []


def test_default_system_values_are_code_defaults_not_env_overrides():
    env = load_env_key_values(Path(".env"))
    # P8: bot.py 의 env-사용 코드가 bot_scan.py 등 bot_*.py 모듈로 분리됨 → 전체 glob 스캔.
    # W2-S4(2026-07-11): 엔진 is_enabled() env 기본값이 trade/strategy/engines/ 로 물리 이주 → 스캔 대상에 trade/ 추가.
    usages = collect_crypto_env_usages(
        [*sorted(Path(".").glob("bot*.py")), *sorted(Path("bot_app").glob("*.py")), Path("engine"), Path("config"), Path("scripts"), Path("trade")]
    )
    usage_by_key = {}
    for usage in usages:
        usage_by_key.setdefault(usage.key, []).append(usage)

    assert sorted(set(DEFAULT_SYSTEM_ENV_VALUES) & set(env)) == []
    for key, expected_default in DEFAULT_SYSTEM_ENV_VALUES.items():
        defaults = {
            str(usage.default).strip().lower()
            for usage in usage_by_key.get(key, [])
            if usage.default is not None
        }
        assert defaults
        assert defaults <= {expected_default, expected_default.lower(), "true" if expected_default == "1" else expected_default}
