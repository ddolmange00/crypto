"""Session state persistence for run metadata."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional
from uuid import uuid4


@dataclass(frozen=True)
class SessionRecord:
    run_id: str
    mode: str
    started_at: str
    last_heartbeat_at: str


class SessionStateStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def start(self, mode: str, now: Optional[datetime] = None) -> SessionRecord:
        current = _ensure_utc(now or datetime.now(timezone.utc))
        record = SessionRecord(
            run_id=f"run-{uuid4().hex[:12]}",
            mode=mode,
            started_at=current.isoformat(),
            last_heartbeat_at=current.isoformat(),
        )
        self.save(record)
        return record

    def heartbeat(self, now: Optional[datetime] = None) -> Optional[SessionRecord]:
        existing = self.load()
        if existing is None:
            return None
        current = _ensure_utc(now or datetime.now(timezone.utc))
        updated = SessionRecord(
            run_id=existing.run_id,
            mode=existing.mode,
            started_at=existing.started_at,
            last_heartbeat_at=current.isoformat(),
        )
        self.save(updated)
        return updated

    def load(self) -> Optional[SessionRecord]:
        if not self._path.exists():
            return None
        payload = json.loads(self._path.read_text(encoding="utf-8") or "{}")
        record = payload.get("session")
        if not isinstance(record, dict):
            return None
        return SessionRecord(**record)

    def save(self, record: SessionRecord) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        self._path.write_text(
            json.dumps({"session": asdict(record)}, sort_keys=True) + "\n",
            encoding="utf-8",
        )


def _ensure_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
