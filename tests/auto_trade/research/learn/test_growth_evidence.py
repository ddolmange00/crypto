"""S18 synthetic accounting fixtures only; no replay or production stores."""

import json
import math
import random
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone

import pytest

from auto_trade.research.learn.acceptance import (
    AcceptanceDisposition as D, GrowthEvaluationSpec, GrowthEvidence,
    binomial_hit_rate_lower_bound, evaluate_growth_evidence, evaluate_growth_holdout,
)
from auto_trade.research.learn.trials import Campaign, SqliteTrialLedger, TrialRecord
from auto_trade.research.replay.report import DailyEquityCurve, DailyEquityPoint, growth_evidence_from_daily_equity

KST = timezone(timedelta(hours=9))
AT = datetime(2025, 1, 1, tzinfo=KST)


def spec(**changes):
    values = dict(candidate_id="candidate", policy_digest="policy-content", code_digest="source-content",
                  data_identity="dataset-content", campaign_id="campaign", trial_id="trial",
                  window_start=date(2024, 1, 1), window_end=date(2024, 5, 1),
                  look_index=1, seed=21, resamples=400)
    return GrowthEvaluationSpec(**(values | changes))


def evidence(s, values=None):
    n = (s.window_end - s.window_start).days
    rng = random.Random(17)
    if values is None:
        values = [0.13 + rng.uniform(-0.02, 0.02) for _ in range(n)]
    return GrowthEvidence(s.candidate_id, s.policy_digest, s.code_digest, s.data_identity,
                          tuple((s.window_start + timedelta(days=i), v) for i, v in enumerate(values)))


def stage(result, name):
    return next(row for row in result.stages if row.stage == name)


def bindings(s):
    c = Campaign(s.campaign_id, s.digest, "holdout-" + s.campaign_id, AT - timedelta(days=2))
    t = TrialRecord(s.trial_id, s.campaign_id, "s18:" + s.digest, s.code_digest,
                    s.data_identity, s.policy_digest, AT - timedelta(days=1), "final_holdout")
    return c, t


def run_bound(s, ledger, loader, at=AT):
    c, t = bindings(s)
    return evaluate_growth_holdout(s, campaign=c, trial=t, ledger=ledger, load_evidence=loader, requested_at=at)


def test_spending_and_frozen_digest():
    s = spec()
    assert s.alpha == 0.00625
    assert replace(s, look_index=2).alpha == pytest.approx(0.0125 / 6)
    assert sum(replace(s, look_index=k).alpha for k in range(1, 100)) < 0.0125
    for field, value in (("look_index", 2), ("seed", 2), ("resamples", 500),
                         ("daily_block_length", 2), ("policy_digest", "changed"),
                         ("candidate_id", "changed"), ("data_identity", "changed"),
                         ("window_end", date(2024, 6, 1))):
        assert replace(s, **{field: value}).digest != s.digest


@pytest.mark.parametrize("field,value", [("look_index", True), ("look_index", 0), ("look_index", 1.1),
    ("seed", False), ("resamples", True), ("daily_block_length", 0), ("monthly_block_length", False),
    ("candidate_id", " "), ("window_start", datetime(2024, 1, 1))])
def test_spec_refuses_bad_coordinates(field, value):
    with pytest.raises(ValueError):
        spec(**{field: value})


def test_m3_uses_absolute_daily_log_mean_deterministically():
    s = spec()
    result = evaluate_growth_evidence(s, evidence(s))
    m3 = stage(result, "M3")
    assert m3.disposition == D.ACCEPT
    assert m3.log_threshold == math.log(1.10)
    assert math.expm1(m3.log_interval.lower) >= 0.10
    assert stage(result, "M2").disposition == D.INCONCLUSIVE  # only four months
    doc = result.as_document()
    assert doc["final_disposition"] == "inconclusive"
    assert "holdout_not_bound" in doc["unresolved"]
    assert json.dumps(doc, sort_keys=True, allow_nan=False) == json.dumps(
        evaluate_growth_evidence(s, evidence(s)).as_document(), sort_keys=True, allow_nan=False)


def test_m2_means_actual_nonoverlapping_calendar_month_sums():
    s = spec(window_start=date(2021, 1, 1), window_end=date(2024, 1, 1))
    n = (s.window_end - s.window_start).days
    rng = random.Random(44)
    e = evidence(s, [0.025 + rng.uniform(-0.015, 0.015) for _ in range(n)])
    result = evaluate_growth_evidence(s, e)
    m2 = stage(result, "M2")
    assert m2.disposition == D.ACCEPT
    assert m2.log_interval.n == 36
    assert m2.log_interval.point == pytest.approx(math.fsum(v for _, v in e.days) / 36)
    assert m2.log_interval.lower >= math.log(1.5)
    assert stage(result, "M3").disposition == D.REJECT


def test_partial_month_is_not_silently_dropped_or_scaled_to_30_days():
    s = spec(window_end=date(2024, 5, 2))
    result = evaluate_growth_evidence(s, evidence(s))
    assert "partial_calendar_month" in stage(result, "M2").reasons
    assert stage(result, "M3").log_interval.n == 122  # includes leap day and all no-trade days


def test_m4_requires_both_growth_and_hit_rate_bounds():
    s = spec(window_end=date(2024, 7, 19))  # 200 days
    values = [0.23 + (i % 7) * 0.002 for i in range(200)]
    values[80] = 0.0
    result = evaluate_growth_evidence(s, evidence(s, values))
    m4 = stage(result, "M4")
    assert m4.disposition == D.ACCEPT
    assert m4.hits == 199
    assert m4.iid_hit_rate_lower_bound >= 0.95
    assert m4.hit_rate_interval.lower >= 0.95
    assert m4.log_interval.lower >= math.log1p(0.20)
    # Mean remains high but 90% hits cannot buy a 95% probability certificate.
    result = evaluate_growth_evidence(s, evidence(s, [0.0 if i % 10 == 0 else 0.35 for i in range(200)]))
    assert stage(result, "M4").disposition == D.REJECT
    assert "hit_rate_lower_bound_below_95_percent" in stage(result, "M4").reasons


def test_all_hits_binomial_reference_does_not_invent_independent_support():
    assert binomial_hit_rate_lower_bound(86, 86, alpha=0.0125) >= 0.95
    assert binomial_hit_rate_lower_bound(86, 86, alpha=spec().alpha) < 0.95
    assert binomial_hit_rate_lower_bound(100, 100, alpha=spec().alpha) == pytest.approx(spec().alpha ** 0.01)
    assert binomial_hit_rate_lower_bound(0, 100, alpha=0.0125) == 0
    assert binomial_hit_rate_lower_bound(0, 0, alpha=0.0125) is None
    # For one hit P(X >= 1)=1-(1-p)^n has a closed-form inverse.
    assert binomial_hit_rate_lower_bound(1, 10, alpha=0.0125) == pytest.approx(-math.expm1(math.log1p(-0.0125) / 10))
    s = spec()
    result = evaluate_growth_evidence(s, evidence(s, [0.25 + i % 7 * 0.01 for i in range(121)]))
    assert stage(result, "M4").disposition == D.INCONCLUSIVE
    assert "hit_rate:insufficient_effective_support" in stage(result, "M4").reasons


def test_exact_twenty_percent_is_a_hit_without_an_epsilon_allowance():
    s = spec()
    exact = math.log(1.20)  # same arithmetic as DailyEquityPoint's producer
    values = [exact] * 121
    values[5] = math.nextafter(exact, -math.inf)
    result = evaluate_growth_evidence(s, evidence(s, values))
    assert stage(result, "M4").hits == 120


@pytest.mark.parametrize("bad", [None, math.nan, math.inf, True, "0.25"])
def test_missing_invalid_returns_never_become_zero_or_disappear(bad):
    s = spec()
    e = evidence(s)
    e = replace(e, days=e.days[:7] + ((e.days[7][0], bad),) + e.days[8:])
    result = evaluate_growth_evidence(s, e)
    assert all(r.disposition == D.INCONCLUSIVE for r in result.stages)
    json.dumps(result.as_document(), allow_nan=False)


@pytest.mark.parametrize("mutation", ["missing", "duplicate", "reversed", "future"])
def test_full_calendar_population_enforced(mutation):
    s = spec()
    e = evidence(s)
    rows = {"missing": e.days[1:], "duplicate": e.days + (e.days[-1],),
            "reversed": tuple(reversed(e.days)), "future": e.days + ((s.window_end, 0.2),)}[mutation]
    result = evaluate_growth_evidence(s, replace(e, days=rows))
    assert all(r.disposition == D.INCONCLUSIVE for r in result.stages)
    assert "incomplete_or_unordered_calendar_window" in result.stages[0].reasons


def test_bankruptcy_is_terminal_not_a_finite_return_penalty():
    s = spec()
    e = evidence(s)
    result = evaluate_growth_evidence(s, replace(e, days=e.days[:5] + ((e.days[5][0], -math.inf),) + e.days[6:]))
    assert all(r.disposition == D.REJECT and r.reasons == ("bankruptcy_terminal",) for r in result.stages)
    assert all(r.log_interval is None for r in result.stages)
    json.dumps(result.as_document(), allow_nan=False)


def test_tiny_samples_constant_data_and_late_looks_are_inconclusive():
    small = spec(window_end=date(2024, 1, 8))
    assert stage(evaluate_growth_evidence(small, evidence(small)), "M3").disposition == D.INCONCLUSIVE
    s = spec()
    assert stage(evaluate_growth_evidence(s, evidence(s, [0.5] * 121)), "M3").disposition == D.INCONCLUSIVE
    late = replace(s, look_index=100)
    assert "insufficient_bootstrap_tail_resolution" in stage(evaluate_growth_evidence(late, evidence(late)), "M3").reasons


@pytest.mark.parametrize("field", ["candidate_id", "policy_digest", "code_digest", "data_identity"])
def test_actual_evidence_lineage_cannot_be_relabelled(field):
    s = spec()
    result = evaluate_growth_evidence(s, replace(evidence(s), **{field: "different"}))
    assert all(r.disposition == D.INCONCLUSIVE for r in result.stages)
    assert f"lineage_mismatch:{field}" in result.stages[0].reasons


def test_seal_precedes_load_reopen_exact_retry_and_renames_refused(tmp_path):
    path = tmp_path / "trials.sqlite3"
    s = spec()
    ledger = SqliteTrialLedger(path)
    calls = []

    def loader():
        # Another identity cannot access this content, even from a fresh connection.
        renamed = replace(s, campaign_id="alias", trial_id="alias")
        with pytest.raises(RuntimeError, match="DATA was already accessed"):
            run_bound(renamed, SqliteTrialLedger(path), lambda: pytest.fail("read after refusal"))
        calls.append(1)
        return evidence(s)

    first = run_bound(s, ledger, loader)
    second = run_bound(s, SqliteTrialLedger(path), lambda: evidence(s), at=AT + timedelta(hours=1))
    assert calls == [1]
    assert first.holdout_access == second.holdout_access
    assert first.as_document() == second.as_document()
    assert "holdout_not_bound" not in first.unresolved
    for changed in (replace(s, look_index=2), replace(s, seed=8), replace(s, policy_digest="new")):
        with pytest.raises(RuntimeError, match="conflict"):
            run_bound(changed, SqliteTrialLedger(path), lambda: pytest.fail("changed retry was read"))


def test_failed_loader_leaves_seal_and_exact_retry_can_resume(tmp_path):
    path = tmp_path / "trials.sqlite3"
    s = spec()

    def crash():
        raise OSError("fixture crash")

    with pytest.raises(OSError, match="fixture crash"):
        run_bound(s, SqliteTrialLedger(path), crash)
    result = run_bound(s, SqliteTrialLedger(path), lambda: evidence(s))
    assert result.holdout_access.trial_id == s.trial_id


def test_research_window_is_not_a_fresh_final_holdout(tmp_path):
    s = spec()
    ledger = SqliteTrialLedger(tmp_path / "trials.sqlite3")
    c, t = bindings(s)
    ledger.register_campaign(c)
    ledger.append_trial(replace(t, trial_id="research", mode="research_replay"))
    with pytest.raises(RuntimeError, match="research"):
        run_bound(s, ledger, lambda: pytest.fail("research window was read as final"))


def test_binding_or_future_clock_failure_never_invokes_loader(tmp_path):
    s = spec()
    c, t = bindings(s)
    ledger = SqliteTrialLedger(tmp_path / "trials.sqlite3")
    for trial in (replace(t, code_digest="new"), replace(t, mode="research_replay"), replace(t, hypothesis="other")):
        with pytest.raises(ValueError, match="lineage"):
            evaluate_growth_holdout(s, campaign=c, trial=trial, ledger=ledger,
                                    load_evidence=lambda: pytest.fail("lineage mismatch read"), requested_at=AT)
    for at in (datetime(2025, 1, 1), datetime(2024, 2, 1, tzinfo=KST)):
        with pytest.raises(ValueError, match="clocks"):
            run_bound(s, ledger, lambda: pytest.fail("future read"), at=at)


def test_persisted_registration_and_access_clocks_are_checked_before_load(tmp_path):
    s = spec()
    c, t = bindings(s)
    future = SqliteTrialLedger(tmp_path / "future.sqlite3")
    future.register_campaign(replace(c, registered_at=AT + timedelta(days=10)))
    with pytest.raises(ValueError, match="stored registration"):
        run_bound(s, future, lambda: pytest.fail("future stored registration read"))

    premature = SqliteTrialLedger(tmp_path / "premature.sqlite3")
    premature.register_campaign(c)
    premature.open_final_holdout(t, requested_at=datetime(2024, 2, 1, tzinfo=KST),
                                 reason="legacy API", data_identity=s.data_identity)
    with pytest.raises(ValueError, match="stored holdout"):
        run_bound(s, premature, lambda: pytest.fail("premature legacy access resumed"))


def test_retry_access_clock_must_not_regress_below_first_seal(tmp_path):
    s = spec()
    ledger = SqliteTrialLedger(tmp_path / "clock.sqlite3")
    run_bound(s, ledger, lambda: evidence(s))
    with pytest.raises(ValueError, match="stored holdout"):
        run_bound(s, ledger, lambda: pytest.fail("clock regression loaded"), at=AT - timedelta(hours=1))


def curve_from(e):
    prior = 100.0
    rows = []
    for day, value in e.days:
        equity = prior * math.exp(value)
        rows.append(DailyEquityPoint(day.isoformat(), datetime.combine(day + timedelta(days=1), time(), tzinfo=KST),
                                     equity, equity, 0.0, 0.0, value, False))
        prior = equity
    return DailyEquityCurve(True, days=tuple(rows), baseline_equity=100.0)


def adapt(curve, s):
    return growth_evidence_from_daily_equity(curve, candidate_id=s.candidate_id, policy_digest=s.policy_digest,
                                            code_digest=s.code_digest, data_identity=s.data_identity)


def test_read_only_adapter_keeps_precision_no_trade_days_and_missing_values():
    s = spec()
    original = evidence(s)
    curve = curve_from(original)
    assert adapt(curve, s) == original
    bad = replace(curve.days[9], equity=None, log_return=None)
    adapted = adapt(replace(curve, days=curve.days[:9] + (bad,) + curve.days[10:]), s)
    assert adapted.days[9][1] is None
    assert all(r.disposition == D.INCONCLUSIVE for r in evaluate_growth_evidence(s, adapted).stages)
    for bad in (replace(curve.days[0], log_return=0.9),
                replace(curve.days[0], at=curve.days[0].at + timedelta(microseconds=1))):
        assert adapt(replace(curve, days=(bad,) + curve.days[1:]), s).problems


def test_adapter_preserves_ruin_even_if_later_rows_look_profitable():
    s = spec()
    curve = curve_from(evidence(s))
    ruin = replace(curve.days[5], equity=0.0, log_return=None, terminal="bankrupt")
    result = evaluate_growth_evidence(s, adapt(replace(curve, days=curve.days[:5] + (ruin,) + curve.days[6:]), s))
    assert all(r.disposition == D.REJECT for r in result.stages)


def test_daily_equity_serialization_preserves_tiny_positive_equity_and_logs():
    s = spec()
    curve = curve_from(evidence(s))
    curve = replace(curve, baseline_equity=curve.baseline_equity * 1e-20,
                    days=tuple(replace(p, equity=p.equity * 1e-20) for p in curve.days))
    doc = json.loads(json.dumps(curve.as_document(), allow_nan=False))
    reopened = DailyEquityCurve(doc["available"], days=tuple(
        DailyEquityPoint(**(p | {"at": datetime.fromisoformat(p["at"])})) for p in doc["days"]),
        baseline_equity=doc["baseline_equity"])
    assert doc["baseline_equity"] > 0
    assert adapt(curve, s) == adapt(reopened, s)
    assert not adapt(reopened, s).problems
    assert evaluate_growth_evidence(s, adapt(curve, s)).as_document() == evaluate_growth_evidence(s, adapt(reopened, s)).as_document()
