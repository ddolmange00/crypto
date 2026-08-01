from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from auto_trade.learn.acceptance import (
    AcceptanceDisposition,
    AcceptanceMetrics,
    AcceptanceSpec,
    evaluate_acceptance,
)
from auto_trade.learn.calibration import CalibrationConfig
from auto_trade.learn.point_in_time import FeatureValue, latest_available
from auto_trade.learn.trials import Campaign, InMemoryTrialLedger, SqliteTrialLedger, TrialRecord


NOW = datetime(2026, 7, 16, 12, 0, tzinfo=timezone.utc)


def passing_metrics(**changes: object) -> AcceptanceMetrics:
    values: dict[str, object] = {
        "net_r_lcb": 0.10,
        "profit_factor_lcb": 1.10,
        "dsr_probability": 0.97,
        "pbo": 0.10,
        "bh_q": 0.03,
        "n_eff": 250.0,
        "calendar_days": 365,
        "regime_coverage": 0.90,
        "max_drawdown_fraction": 0.10,
        "expected_shortfall_r": 1.5,
        "max_drawdown_duration_days": 30,
        "worst_core_cell_net_r_lcb": 0.0,
        "base_cost_passed": True,
        "stressed_cost_passed": True,
        "outer_fold_direction_consistent": True,
        "holdout_direction_consistent": True,
        "reported_capacity_notional": 100_000.0,
        "reported_fill_rate": 0.70,
    }
    values.update(changes)
    return AcceptanceMetrics(**values)  # type: ignore[arg-type]


def test_frozen_acceptance_spec_has_stable_digest_and_requires_every_gate() -> None:
    spec = AcceptanceSpec.stage_one_default()
    assert spec.digest == AcceptanceSpec.stage_one_default().digest
    assert evaluate_acceptance(spec, passing_metrics()).disposition is AcceptanceDisposition.ACCEPT

    rejected = evaluate_acceptance(spec, passing_metrics(net_r_lcb=0.0))
    assert rejected.disposition is AcceptanceDisposition.REJECT
    assert "net_r_lcb" in rejected.reasons

    inconclusive = evaluate_acceptance(spec, passing_metrics(n_eff=20.0))
    assert inconclusive.disposition is AcceptanceDisposition.INCONCLUSIVE
    assert "n_eff" in inconclusive.reasons


def test_campaign_and_cell_sample_floors_are_named_apart() -> None:
    """C3 dual-SSOT fix: the two sample floors are different planes, so they carry different names.

    ``AcceptanceSpec.minimum_campaign_n_eff`` (200) gates a ONE-SHOT campaign promotion against an
    untouched holdout; ``CalibrationConfig.minimum_cell_n_eff`` (100) gates the CONTINUOUS per-cell
    graduation arm. They used to share the name ``minimum_n_eff`` with a 10x gap, which read as one
    dial contradicting itself (09_learn/plan.md: 졸업 != AcceptanceSpec 캠페인).
    """
    spec = AcceptanceSpec.stage_one_default()
    assert spec.minimum_campaign_n_eff == 200.0
    assert CalibrationConfig().minimum_cell_n_eff == 100.0
    assert not hasattr(spec, "minimum_n_eff")
    assert not hasattr(CalibrationConfig(), "minimum_n_eff")


def test_cost_stress_and_worst_core_cell_cannot_be_hidden_by_good_aggregate() -> None:
    spec = AcceptanceSpec.stage_one_default()
    result = evaluate_acceptance(
        spec,
        passing_metrics(
            net_r_lcb=1.0,
            stressed_cost_passed=False,
            worst_core_cell_net_r_lcb=-0.5,
        ),
    )

    assert result.disposition is AcceptanceDisposition.REJECT
    assert set(result.reasons) >= {"stressed_cost", "worst_core_cell"}


def test_point_in_time_join_never_returns_future_available_feature() -> None:
    history = (
        FeatureValue("funding", 0.01, NOW - timedelta(minutes=2), NOW - timedelta(minutes=1)),
        FeatureValue("funding", 0.02, NOW - timedelta(seconds=10), NOW + timedelta(seconds=1)),
    )

    selected = latest_available(history, key="funding", decision_at=NOW)
    assert selected.value == 0.01
    with pytest.raises(ValueError, match="no point-in-time feature"):
        latest_available(history[1:], key="funding", decision_at=NOW)


def test_campaign_spec_is_frozen_and_holdout_access_is_one_use() -> None:
    spec = AcceptanceSpec.stage_one_default()
    ledger = InMemoryTrialLedger()
    campaign = Campaign(
        campaign_id="campaign-1",
        acceptance_spec_digest=spec.digest,
        final_holdout_id="holdout-2026-h2",
        registered_at=NOW,
    )
    ledger.register_campaign(campaign)
    ledger.append_trial(
        TrialRecord(
            trial_id="trial-1",
            campaign_id=campaign.campaign_id,
            hypothesis="pullback cost-tail robustness",
            code_digest="code-v1",
            data_digest="data-v1",
            config_digest="config-v1",
            created_at=NOW,
        )
    )

    access = ledger.access_final_holdout(
        campaign.campaign_id,
        requested_at=NOW + timedelta(minutes=1),
        reason="candidate selection complete",
    )
    assert access.holdout_id == "holdout-2026-h2"
    with pytest.raises(RuntimeError, match="already accessed"):
        ledger.access_final_holdout(
            campaign.campaign_id,
            requested_at=NOW + timedelta(minutes=2),
            reason="retune and retry",
        )


def test_insufficient_sample_short_circuits_rejection_to_inconclusive() -> None:
    """2026-07-16 검수 S2 봉합: 표본 미달 캠페인은 지표가 나빠도 REJECT(종국)가 아니라 INCONCLUSIVE다.

    미달 표본 위에서 계산된 지표 verdict는 의미가 없으므로 종국 판정을 만들 수 없다 — 다만 실패
    지표는 context reason으로 함께 남는다.
    """
    spec = AcceptanceSpec.stage_one_default()
    result = evaluate_acceptance(spec, passing_metrics(n_eff=20.0, net_r_lcb=-1.0))
    assert result.disposition is AcceptanceDisposition.INCONCLUSIVE
    assert "n_eff" in result.reasons
    assert "net_r_lcb" in result.reasons
    # reasons ordering: insufficiency leads, failing metrics follow as context.
    assert result.reasons.index("n_eff") < result.reasons.index("net_r_lcb")


def test_negative_expected_shortfall_is_rejected_at_construction() -> None:
    """2026-07-16 검수 S1 봉합: ES는 손실 크기라 음수(-999)가 상한 비교를 그냥 통과하면 안 된다."""
    with pytest.raises(ValueError, match="expected_shortfall_r"):
        passing_metrics(expected_shortfall_r=-999.0)


def test_bool_smuggled_into_numeric_metric_is_rejected() -> None:
    """2026-07-16 검수 S3 봉합: bool/int 무조건 스킵이 열어둔 타입 혼동 구멍을 닫는다."""
    with pytest.raises(ValueError, match="net_r_lcb"):
        passing_metrics(net_r_lcb=True)
    with pytest.raises(ValueError, match="calendar_days"):
        passing_metrics(calendar_days=365.0)
    # NaN smuggled through a float field must still be caught.
    with pytest.raises(ValueError, match="must be finite"):
        passing_metrics(worst_core_cell_net_r_lcb=float("nan"))


def test_sqlite_trial_ledger_holdout_access_survives_restart(tmp_path) -> None:
    """2026-07-16 검수 S2 봉합: holdout 단일접근 가드는 프로세스 재시작을 견뎌야 한다."""
    path = tmp_path / "trials.sqlite3"
    spec = AcceptanceSpec.stage_one_default()
    ledger = SqliteTrialLedger(path)
    campaign = Campaign("campaign-1", spec.digest, "holdout-2026-h2", NOW)
    ledger.register_campaign(campaign)
    ledger.register_campaign(campaign)  # idempotent re-register
    with pytest.raises(RuntimeError, match="campaign id conflict"):
        ledger.register_campaign(Campaign("campaign-1", spec.digest, "holdout-other", NOW))

    trial = TrialRecord("trial-1", "campaign-1", "hypothesis", "code", "data", "config", NOW)
    ledger.append_trial(trial)
    assert ledger.append_trial(trial) == trial
    with pytest.raises(RuntimeError, match="trial id conflict"):
        ledger.append_trial(
            TrialRecord("trial-1", "campaign-1", "changed", "code", "data", "config", NOW)
        )

    access = ledger.access_final_holdout(
        "campaign-1", requested_at=NOW + timedelta(minutes=1), reason="selection complete"
    )
    assert access.holdout_id == "holdout-2026-h2"

    # NEW process handle on the same file: the spent holdout stays spent.
    reopened = SqliteTrialLedger(path)
    with pytest.raises(RuntimeError, match="already accessed"):
        reopened.access_final_holdout(
            "campaign-1", requested_at=NOW + timedelta(minutes=2), reason="retry after restart"
        )


def test_trial_ids_are_append_only_and_every_retry_needs_a_new_id() -> None:
    ledger = InMemoryTrialLedger()
    spec = AcceptanceSpec.stage_one_default()
    ledger.register_campaign(Campaign("campaign-1", spec.digest, "holdout-1", NOW))
    trial = TrialRecord(
        "trial-1",
        "campaign-1",
        "hypothesis",
        "code",
        "data",
        "config",
        NOW,
    )
    ledger.append_trial(trial)
    assert ledger.append_trial(trial) is trial
    with pytest.raises(RuntimeError, match="trial id conflict"):
        ledger.append_trial(
            TrialRecord(
                "trial-1",
                "campaign-1",
                "changed after seeing result",
                "code",
                "data",
                "config",
                NOW,
            )
        )
