from datetime import timedelta

from auto_trade.storage.decision_journal import SqliteDecisionJournal
from auto_trade.research.replay.decision_audit import audit_decision_journal

from tests.auto_trade.research.learn.test_semantic_replay import _v3_bundle


def test_read_only_audit_replays_only_parent_and_context_visible_at_cut(tmp_path) -> None:
    path = tmp_path / "learning.sqlite3"
    record, context = _v3_bundle()
    SqliteDecisionJournal(path).record_bundle(record, context)

    before = audit_decision_journal(path, as_of=record.available_at - timedelta(microseconds=1))
    visible = audit_decision_journal(path, as_of=context.available_at)

    assert before.as_document()["decision_count"] == 0
    assert visible.replay.is_consistent
    assert visible.replay.semantic_complete
    assert visible.as_document()["decisions"] == [
        {
            "decision_id": record.decision_id,
            "status": "parity",
            "scope": "full_pipeline",
            "reason": None,
            "divergences": [],
        }
    ]


def test_read_only_journal_open_does_not_create_a_missing_database(tmp_path) -> None:
    missing = tmp_path / "missing.sqlite3"

    try:
        SqliteDecisionJournal(missing, read_only=True)
    except FileNotFoundError:
        pass
    else:
        raise AssertionError("read-only audit must refuse a missing journal")

    assert not missing.exists()
