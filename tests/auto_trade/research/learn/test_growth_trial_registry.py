"""S18 registry REFUTE fixtures; no replay, runtime DB, or external evidence reads."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date, timedelta
from threading import Barrier

import pytest

from auto_trade.research.learn.acceptance import evaluate_growth_holdout
from auto_trade.research.learn.trials import InMemoryTrialLedger, SqliteTrialLedger, TrialWindow
from auto_trade.research.replay.report import growth_evaluation_document
from tests.auto_trade.research.learn.test_growth_evidence import AT, bindings, evidence, spec


@pytest.fixture(params=["memory", "sqlite"])
def registry(request, tmp_path):
    clock = [AT]
    if request.param == "memory":
        return InMemoryTrialLedger(clock=lambda: clock[0]), clock
    return SqliteTrialLedger(tmp_path / "trials.sqlite3", clock=lambda: clock[0]), clock


def run(s, ledger, loader=None, *, at=AT):
    c, t = bindings(s)
    return evaluate_growth_holdout(s, campaign=c, trial=t, ledger=ledger.for_growth(s),
        load_evidence=(lambda: evidence(s)) if loader is None else loader, requested_at=at)


def next_spec(**changes):
    return spec(**(dict(candidate_id="renamed", policy_digest="changed-policy", code_digest="changed-code",
        data_identity="changed-content", campaign_id="next-campaign", trial_id="next-trial", look_index=2,
        window_start=date(2024, 5, 1), window_end=date(2024, 9, 1)) | changes))


def denied_loader():
    pytest.fail("refused registration invoked the data loader")


def test_global_look_cannot_reset_with_candidate_policy_campaign_or_dataset_names(registry):
    ledger, _ = registry
    run(spec(), ledger)
    assert ledger.next_growth_look_index() == 2
    with pytest.raises(RuntimeError, match="global growth look index"):
        run(next_spec(look_index=1), ledger, denied_loader)
    # Rejected pre-load request did not consume a look. A NEW campaign binds k=2.
    second = next_spec(campaign_id="second", trial_id="second")
    result = run(second, ledger)
    receipt = ledger.read_growth_look(second.trial_id)
    assert receipt.look_index == 2 and ledger.next_growth_look_index() == 3
    assert growth_evaluation_document(result, registration=receipt)["alpha"] == pytest.approx(.0125 / 6)


@pytest.mark.parametrize("start,end", [(date(2024, 4, 30), date(2024, 6, 1)),
    (date(2023, 12, 1), date(2024, 1, 2)), (date(2024, 2, 1), date(2024, 3, 1)),
    (date(2023, 1, 1), date(2024, 12, 1))])
def test_different_bytes_cannot_reuse_any_overlapping_calendar_window(registry, start, end):
    ledger, _ = registry
    run(spec(), ledger)
    with pytest.raises(RuntimeError, match="physical evaluation window"):
        run(next_spec(window_start=start, window_end=end), ledger, denied_loader)
    assert ledger.next_growth_look_index() == 2


def test_research_window_survives_data_revisions_and_adjacent_window_is_available(registry):
    ledger, _ = registry
    s = spec()
    c, t = bindings(s)
    ledger.register_campaign(c)
    research = replace(t, trial_id="research", mode="research_replay", data_digest="older-data-revision")
    window = TrialWindow(date(2023, 12, 1), date(2024, 2, 1))
    ledger.append_trial(research, window=window)
    with pytest.raises(RuntimeError, match="physical evaluation window"):
        run(s, ledger, denied_loader)
    adjacent = next_spec(look_index=1, window_start=window.end)
    assert run(adjacent, ledger).holdout_access is not None


def test_legacy_unknown_windows_cannot_be_attested_after_the_fact(registry):
    ledger, _ = registry
    c, t = bindings(spec())
    ledger.register_campaign(c)
    old = replace(t, trial_id="old-research", mode="research_replay", data_digest="different-bytes")
    ledger.append_trial(old)
    with pytest.raises(RuntimeError, match="no retroactive attestation"):
        ledger.append_trial(old, window=TrialWindow(date(2023, 1, 1), date(2023, 2, 1)))
    with pytest.raises(RuntimeError, match="history is unattested"):
        run(spec(), ledger, denied_loader)
    assert ledger.next_growth_look_index() == 1


def test_legacy_holdout_cannot_gain_a_global_look_receipt_on_resume(registry):
    ledger, _ = registry
    s = spec()
    c, t = bindings(s)
    ledger.register_campaign(c)
    ledger.open_final_holdout(t, requested_at=AT, reason="old evaluator", data_identity=s.data_identity)
    with pytest.raises(RuntimeError, match="no retroactive attestation"):
        run(s, ledger, denied_loader)
    assert ledger.read_growth_look(s.trial_id) is None


def test_registry_actual_clock_regression_and_future_access_never_load(registry):
    ledger, clock = registry
    run(spec(), ledger)
    clock[0] = AT - timedelta(seconds=1)
    with pytest.raises(ValueError, match="actual registry clock"):
        run(next_spec(), ledger, denied_loader)
    with pytest.raises(ValueError, match="clock regressed"):
        run(next_spec(), ledger, denied_loader, at=clock[0])
    clock[0] = AT
    assert ledger.next_growth_look_index() == 2
    assert run(next_spec(), ledger).holdout_access is not None


def test_failed_loader_spends_global_look_and_window_and_retry_preserves_receipt(tmp_path):
    path = tmp_path / "trials.sqlite3"
    s = spec()
    def crash():
        with sqlite3.connect(path) as c:
            assert [c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in
                ("trial_records", "holdout_access", "physical_trial_windows_v1", "growth_look_registrations_v1")] == [1, 1, 1, 1]
        raise OSError("crash after committed registration")
    ledger = SqliteTrialLedger(path, clock=lambda: AT)
    with pytest.raises(OSError, match="committed registration"):
        run(s, ledger, crash)
    before = ledger.read_growth_look(s.trial_id)
    reopened = SqliteTrialLedger(path, clock=lambda: AT + timedelta(hours=1))
    result = run(s, reopened, at=AT + timedelta(hours=1))
    assert before == reopened.read_growth_look(s.trial_id)
    document = growth_evaluation_document(result, registration=before)
    again = growth_evaluation_document(run(s, reopened, at=AT + timedelta(hours=1)), registration=before)
    assert json.dumps(document, sort_keys=True, allow_nan=False) == json.dumps(again, sort_keys=True, allow_nan=False)
    assert document["unresolved"] == []
    assert document["final_disposition"] == "inconclusive"  # tiny monthly/hit support remains insufficient
    with pytest.raises(RuntimeError, match="physical evaluation window"):
        run(next_spec(window_start=s.window_start, window_end=s.window_end), reopened, denied_loader)


def test_atomic_rollback_does_not_leave_a_partial_look_or_spent_window(tmp_path):
    path = tmp_path / "trials.sqlite3"
    ledger = SqliteTrialLedger(path, clock=lambda: AT)
    with sqlite3.connect(path) as c:
        c.execute("CREATE TRIGGER inject_commit_failure BEFORE INSERT ON growth_look_registrations_v1 "
                  "BEGIN SELECT RAISE(ABORT,'fixture insertion failure'); END")
    with pytest.raises(sqlite3.IntegrityError, match="fixture insertion failure"):
        run(spec(), ledger, denied_loader)
    with sqlite3.connect(path) as c:
        assert [c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] for table in
            ("trial_records", "holdout_access", "physical_trial_windows_v1", "growth_look_registrations_v1")] == [0, 0, 0, 0]
        c.execute("DROP TRIGGER inject_commit_failure")
    assert run(spec(), ledger).holdout_access is not None


def test_two_concurrent_trials_cannot_both_spend_the_same_global_look(tmp_path):
    path = tmp_path / "trials.sqlite3"
    first = SqliteTrialLedger(path, clock=lambda: AT, connect_timeout=5)
    second = SqliteTrialLedger(path, clock=lambda: AT, connect_timeout=5)
    barrier = Barrier(2)
    def attempt(ledger, s):
        barrier.wait(timeout=10)
        try:
            run(s, ledger)
            return "loaded"
        except RuntimeError as exc:
            return str(exc)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda args: attempt(*args), [(first, spec()), (second, next_spec(look_index=1))]))
    assert sorted(results) == ["global growth look index conflict", "loaded"]
    with sqlite3.connect(path) as c:
        assert c.execute("SELECT COUNT(*) FROM growth_look_registrations_v1").fetchone()[0] == 1
        assert c.execute("SELECT COUNT(*) FROM trial_records").fetchone()[0] == 1


def test_report_requires_exact_receipt_and_keeps_insufficient_support_inconclusive(registry):
    ledger, _ = registry
    s = spec(window_end=date(2024, 1, 8))
    result = run(s, ledger)
    receipt = ledger.read_growth_look(s.trial_id)
    assert growth_evaluation_document(result)["final_disposition"] == "inconclusive"
    doc = growth_evaluation_document(result, registration=receipt)
    assert doc["unresolved"] == ([] if receipt.durable else ["trial_registry_not_durable"])
    assert doc["final_disposition"] == "inconclusive"
    for changed in (replace(receipt, look_index=2), replace(receipt, candidate_id="another"),
        replace(receipt, window=TrialWindow(date(2024, 1, 1), date(2024, 1, 9))),
        replace(receipt, requested_at=AT + timedelta(seconds=1)), replace(receipt, written_at=AT - timedelta(seconds=1))):
        with pytest.raises(ValueError, match="receipt differs"):
            growth_evaluation_document(result, registration=changed)


@pytest.mark.parametrize("hit_every,expected", [(200, "accept"), (10, "reject")])
@pytest.mark.parametrize("durable", [True, False])
def test_report_aggregates_measured_stage_verdicts_only_with_receipt(tmp_path, hit_every, expected, durable):
    ledger = (SqliteTrialLedger(tmp_path / "trials.sqlite3", clock=lambda: AT) if durable
              else InMemoryTrialLedger(clock=lambda: AT))
    s = spec(window_start=date(2021, 1, 1), window_end=date(2024, 1, 1))
    count = (s.window_end - s.window_start).days
    # Synthetic arithmetic oracle, explicitly NOT replay/economic evidence.
    values = [0.0 if i % hit_every == 0 else .23 + i % 7 * .002 for i in range(count)]
    result = run(s, ledger, lambda: evidence(s, values))
    assert growth_evaluation_document(result)["final_disposition"] == "inconclusive"
    receipt = ledger.read_growth_look(s.trial_id)
    assert growth_evaluation_document(result, registration=receipt)["final_disposition"] == (expected if durable else "inconclusive")
