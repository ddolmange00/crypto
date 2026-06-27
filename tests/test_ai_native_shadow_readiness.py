import json
from pathlib import Path

from scripts.llm.ai_native_shadow_readiness import build_report, parse_safe_env, truthy


def _regime_meta() -> dict[str, object]:
    return {
        "context_meta": {
            "regime_metadata": {
                "current": "trend_up",
                "previous": "range",
                "changed": True,
                "change_type": "range_to_trend",
                "confidence": 0.75,
            }
        }
    }


def _write_journal(
    path: Path,
    *,
    dry_count: int = 1,
    applied_management_count: int = 0,
    include_regime_metadata: bool = True,
) -> None:
    rows = []
    for idx in range(dry_count):
        row = {
            "ts": f"2026-05-25T00:{idx:02d}:00+00:00",
            "symbol": "BTCUSDT",
            "action": "HOLD",
            "executed": False,
            "dry_run": True,
            "success": False,
            "reason": "dry_run",
            "confidence": 0.7,
            "llm_model": "local",
            "fallback": False,
            "params": {},
            "risk_flags": [],
            "broker_meta": {},
        }
        if include_regime_metadata:
            row.update(_regime_meta())
        rows.append(row)
    for idx in range(applied_management_count):
        row = {
            "ts": f"2026-05-25T01:{idx:02d}:00+00:00",
            "symbol": "BTCUSDT",
            "action": "TIGHTEN_SL",
            "executed": True,
            "dry_run": False,
            "success": True,
            "reason": "ok",
            "confidence": 0.8,
            "llm_model": "local",
            "fallback": False,
            "params": {"new_sl": 101.0},
            "risk_flags": [],
            "broker_meta": {"old_sl": 100.0, "new_sl": 101.0},
        }
        if include_regime_metadata:
            row.update(_regime_meta())
        rows.append(row)
    path.write_text(
        "\n".join(json.dumps(row) for row in rows) + "\n",
        encoding="utf-8",
    )


def _write_positions(path: Path, symbols: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps({"positions": {symbol: {"symbol": symbol} for symbol in symbols}}),
        encoding="utf-8",
    )


def test_parse_safe_env_reads_only_ai_native_controls(tmp_path: Path):
    env_path = tmp_path / ".env"
    env_path.write_text(
        "CRYPTO_AI_NATIVE_ENABLED=1\n"
        "CRYPTO_AINC_POSITION_MGR_HOOK='1'\n"
        "CRYPTO_AINC_DRY_RUN=0\n"
        "BINANCE_TESTNET_API_SECRET=secret-value\n",
        encoding="utf-8",
    )

    values = parse_safe_env(env_path)

    assert values == {
        "CRYPTO_AI_NATIVE_ENABLED": "1",
        "CRYPTO_AINC_POSITION_MGR_HOOK": "1",
        "CRYPTO_AINC_DRY_RUN": "0",
    }


def test_truthy_matches_ai_native_env_semantics():
    assert truthy("1") is True
    assert truthy("true") is True
    assert truthy("off") is False
    assert truthy("0") is False
    assert truthy(None) is False


def test_readiness_treats_dry_run_disabled_as_testnet_applied_mode(tmp_path: Path):
    env_path = tmp_path / ".env"
    journal_path = tmp_path / "actions.jsonl"
    broker_positions = tmp_path / "positions.json"
    local_state = tmp_path / "state.json"
    env_path.write_text(
        "CRYPTO_AI_NATIVE_ENABLED=1\n"
        "CRYPTO_AINC_POSITION_MGR_HOOK=1\n"
        "CRYPTO_AINC_DRY_RUN=0\n",
        encoding="utf-8",
    )
    _write_journal(journal_path, dry_count=30)
    _write_positions(broker_positions, ["BTCUSDT"])
    _write_positions(local_state, [])

    report = build_report(
        env_path=env_path,
        journal_path=journal_path,
        broker_positions_path=broker_positions,
        local_state_path=local_state,
        min_dry_run_records=30,
        max_dry_run_age_hours=None,
    )

    assert report["config_ready"] is False
    assert report["controls_ready"] is True
    assert report["runtime_prerequisites_met"] is True
    assert report["evidence"]["active_mode"] == "binance_virtual_applied"
    assert report["evidence"]["active_evidence_kind"] == (
        "testnet_applied_management_with_regime_metadata"
    )
    assert report["evidence"]["active_evidence_count"] == 0
    assert report["evidence"]["active_evidence_remaining"] == 30
    assert report["evidence"]["testnet_applied_management_with_regime_metadata"] == 0
    assert report["evidence"]["testnet_applied_management_remaining"] == 30
    assert report["evidence"]["testnet_applied_management_with_regime_metadata_remaining"] == 30
    assert report["evidence_floor_met"] is False
    assert "ainc_dry_run_disabled" not in {issue["issue"] for issue in report["issues"]}
    assert report["next_action"] == "continue_monitored_binance_virtual_applied_collection"


def test_readiness_can_require_paper_shadow_mode(tmp_path: Path):
    env_path = tmp_path / ".env"
    journal_path = tmp_path / "actions.jsonl"
    broker_positions = tmp_path / "positions.json"
    local_state = tmp_path / "state.json"
    env_path.write_text(
        "CRYPTO_AI_NATIVE_ENABLED=1\n"
        "CRYPTO_AINC_POSITION_MGR_HOOK=1\n"
        "CRYPTO_AINC_DRY_RUN=0\n",
        encoding="utf-8",
    )
    _write_journal(journal_path, dry_count=30)
    _write_positions(broker_positions, ["BTCUSDT"])
    _write_positions(local_state, [])

    report = build_report(
        env_path=env_path,
        journal_path=journal_path,
        broker_positions_path=broker_positions,
        local_state_path=local_state,
        min_dry_run_records=30,
        max_dry_run_age_hours=None,
        require_paper_shadow=True,
    )

    issues = {issue["issue"] for issue in report["issues"]}
    assert "ainc_dry_run_disabled" in issues
    assert report["next_action"] == "approve_dry_run_config_before_paper_shadow_collection"


def test_readiness_accepts_testnet_applied_management_floor(tmp_path: Path):
    env_path = tmp_path / ".env"
    journal_path = tmp_path / "actions.jsonl"
    broker_positions = tmp_path / "positions.json"
    local_state = tmp_path / "state.json"
    env_path.write_text(
        "CRYPTO_AI_NATIVE_ENABLED=1\n"
        "CRYPTO_AINC_POSITION_MGR_HOOK=1\n"
        "CRYPTO_AINC_DRY_RUN=0\n",
        encoding="utf-8",
    )
    _write_journal(journal_path, dry_count=0, applied_management_count=30)
    _write_positions(broker_positions, ["BTCUSDT"])
    _write_positions(local_state, [])

    report = build_report(
        env_path=env_path,
        journal_path=journal_path,
        broker_positions_path=broker_positions,
        local_state_path=local_state,
        min_dry_run_records=30,
        max_dry_run_age_hours=None,
    )

    assert report["config_ready"] is False
    assert report["controls_ready"] is True
    assert report["runtime_prerequisites_met"] is True
    assert report["evidence"]["active_mode"] == "binance_virtual_applied"
    assert report["evidence"]["testnet_applied_management_records"] == 30
    assert report["evidence"]["testnet_applied_management_with_regime_metadata"] == 30
    assert report["evidence"]["active_evidence_count"] == 30
    assert report["evidence"]["active_evidence_remaining"] == 0
    assert report["evidence_floor_met"] is True
    assert report["next_action"] == "review_binance_virtual_applied_evidence_for_phase_3_promotion"


def test_readiness_rejects_legacy_applied_floor_without_regime_metadata(tmp_path: Path):
    env_path = tmp_path / ".env"
    journal_path = tmp_path / "actions.jsonl"
    broker_positions = tmp_path / "positions.json"
    local_state = tmp_path / "state.json"
    env_path.write_text(
        "CRYPTO_AI_NATIVE_ENABLED=1\n"
        "CRYPTO_AINC_POSITION_MGR_HOOK=1\n"
        "CRYPTO_AINC_DRY_RUN=0\n",
        encoding="utf-8",
    )
    _write_journal(
        journal_path,
        dry_count=0,
        applied_management_count=30,
        include_regime_metadata=False,
    )
    _write_positions(broker_positions, ["BTCUSDT"])
    _write_positions(local_state, [])

    report = build_report(
        env_path=env_path,
        journal_path=journal_path,
        broker_positions_path=broker_positions,
        local_state_path=local_state,
        min_dry_run_records=30,
        max_dry_run_age_hours=None,
    )

    issues = {issue["issue"] for issue in report["issues"]}
    assert report["evidence"]["testnet_applied_raw_floor_met"] is True
    assert report["evidence"]["testnet_applied_regime_metadata_floor_met"] is False
    assert report["evidence"]["testnet_applied_management_missing_regime_metadata"] == 30
    assert report["evidence"]["testnet_applied_management_remaining"] == 0
    assert report["evidence"]["testnet_applied_management_with_regime_metadata_remaining"] == 30
    assert report["evidence"]["active_evidence_count"] == 0
    assert report["evidence"]["active_evidence_remaining"] == 30
    assert report["evidence_floor_met"] is False
    assert "testnet_applied_regime_metadata_floor_not_met" in issues
    assert report["next_action"] == "continue_monitored_binance_virtual_applied_collection"


def test_readiness_can_allow_legacy_records_explicitly(tmp_path: Path):
    env_path = tmp_path / ".env"
    journal_path = tmp_path / "actions.jsonl"
    broker_positions = tmp_path / "positions.json"
    local_state = tmp_path / "state.json"
    env_path.write_text(
        "CRYPTO_AI_NATIVE_ENABLED=1\n"
        "CRYPTO_AINC_POSITION_MGR_HOOK=1\n"
        "CRYPTO_AINC_DRY_RUN=0\n",
        encoding="utf-8",
    )
    _write_journal(
        journal_path,
        dry_count=0,
        applied_management_count=30,
        include_regime_metadata=False,
    )
    _write_positions(broker_positions, ["BTCUSDT"])
    _write_positions(local_state, [])

    report = build_report(
        env_path=env_path,
        journal_path=journal_path,
        broker_positions_path=broker_positions,
        local_state_path=local_state,
        min_dry_run_records=30,
        max_dry_run_age_hours=None,
        require_regime_metadata=False,
    )

    assert report["evidence"]["regime_metadata_required"] is False
    assert report["evidence"]["active_evidence_kind"] == "testnet_applied_management_records"
    assert report["evidence"]["active_evidence_remaining"] == 0
    assert report["evidence_floor_met"] is True
    assert report["issues"] == []


def test_readiness_requires_open_position_even_when_config_ready(tmp_path: Path):
    env_path = tmp_path / ".env"
    journal_path = tmp_path / "actions.jsonl"
    broker_positions = tmp_path / "positions.json"
    local_state = tmp_path / "state.json"
    env_path.write_text(
        "CRYPTO_AI_NATIVE_ENABLED=1\n"
        "CRYPTO_AINC_POSITION_MGR_HOOK=1\n"
        "CRYPTO_AINC_DRY_RUN=1\n",
        encoding="utf-8",
    )
    _write_journal(journal_path, dry_count=30)
    _write_positions(broker_positions, [])
    _write_positions(local_state, [])

    report = build_report(
        env_path=env_path,
        journal_path=journal_path,
        broker_positions_path=broker_positions,
        local_state_path=local_state,
        min_dry_run_records=30,
        max_dry_run_age_hours=None,
    )

    issues = {issue["issue"] for issue in report["issues"]}
    assert report["config_ready"] is True
    assert report["runtime_prerequisites_met"] is False
    assert "no_open_position" in issues
    assert report["next_action"] == "wait_for_or_create_testnet_position_before_collection"


def test_readiness_passes_prereqs_and_evidence_floor(tmp_path: Path):
    env_path = tmp_path / ".env"
    journal_path = tmp_path / "actions.jsonl"
    broker_positions = tmp_path / "positions.json"
    local_state = tmp_path / "state.json"
    env_path.write_text(
        "CRYPTO_AI_NATIVE_ENABLED=1\n"
        "CRYPTO_AINC_POSITION_MGR_HOOK=1\n"
        "CRYPTO_AINC_DRY_RUN=1\n",
        encoding="utf-8",
    )
    _write_journal(journal_path, dry_count=30)
    _write_positions(broker_positions, ["BTCUSDT"])
    _write_positions(local_state, [])

    report = build_report(
        env_path=env_path,
        journal_path=journal_path,
        broker_positions_path=broker_positions,
        local_state_path=local_state,
        min_dry_run_records=30,
        max_dry_run_age_hours=None,
    )

    assert report["config_ready"] is True
    assert report["runtime_prerequisites_met"] is True
    assert report["evidence"]["active_evidence_kind"] == "dry_run_records_with_regime_metadata"
    assert report["evidence"]["active_evidence_count"] == 30
    assert report["evidence"]["active_evidence_remaining"] == 0
    assert report["evidence_floor_met"] is True
    assert report["issues"] == []
    assert report["next_action"] == "review_paper_shadow_evidence_for_phase_3_promotion"
