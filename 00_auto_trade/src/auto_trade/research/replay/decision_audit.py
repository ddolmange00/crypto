"""Read-only operational audit for durable management semantic replay.

This is the I/O adapter missing from the pure ``learn.attribution`` replay core.  It opens the
decision journal in SQLite read-only mode, applies one explicit PIT cut to parents and contexts,
and emits a stable JSON-friendly report.  It never starts the runtime or writes a replay result
back into the learning database.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from auto_trade.storage.decision_journal import SqliteDecisionJournal
from auto_trade.research.learn.attribution import JournalReplayResult, replay_decision_journal
from auto_trade.research.replay._cli import configure_utf8_console


@dataclass(frozen=True)
class DecisionJournalAuditReport:
    journal_path: str
    as_of: datetime
    replay: JournalReplayResult

    def as_document(self) -> dict[str, object]:
        return {
            "schema_version": 1,
            "journal_path": self.journal_path,
            "as_of": self.as_of.isoformat(),
            "decision_count": len(self.replay.digests),
            "codec_consistent": self.replay.is_consistent,
            "resolver_projection_complete": self.replay.resolver_projection_complete,
            "semantic_complete": self.replay.semantic_complete,
            "divergences": list(self.replay.divergences),
            "decisions": [
                {
                    "decision_id": item.decision_id,
                    "status": item.status.value,
                    "scope": item.scope.value,
                    "reason": item.reason,
                    "divergences": list(item.divergences),
                }
                for item in self.replay.semantic_results
            ],
        }


def audit_decision_journal(
    journal_path: str | Path,
    *,
    as_of: Optional[datetime] = None,
) -> DecisionJournalAuditReport:
    """Replay every parent/context visible at one cut without mutating the source DB."""

    cut = as_of or datetime.now(timezone.utc)
    if cut.tzinfo is None or cut.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    path = Path(journal_path).resolve()
    journal = SqliteDecisionJournal(path, read_only=True)
    records = journal.records(as_of=cut)
    contexts = {
        record.decision_id: journal.read_context(record.decision_id, as_of=cut)
        for record in records
    }
    return DecisionJournalAuditReport(
        journal_path=str(path),
        as_of=cut,
        replay=replay_decision_journal(records, contexts=contexts),
    )


def main() -> None:
    configure_utf8_console()
    parser = argparse.ArgumentParser(
        description="Read-only semantic replay audit of a management decision journal"
    )
    parser.add_argument("--journal", required=True)
    parser.add_argument(
        "--as-of",
        default="",
        help="timezone-aware ISO cut (default: current UTC)",
    )
    parser.add_argument("--output", default="", help="optional JSON output path")
    args = parser.parse_args()
    cut = datetime.fromisoformat(args.as_of) if args.as_of else None
    report = audit_decision_journal(args.journal, as_of=cut)
    payload = json.dumps(
        report.as_document(), ensure_ascii=False, indent=2, sort_keys=True
    )
    if args.output:
        Path(args.output).write_text(payload + "\n", encoding="utf-8")
    else:
        print(payload)


if __name__ == "__main__":
    main()


__all__ = ["DecisionJournalAuditReport", "audit_decision_journal"]
