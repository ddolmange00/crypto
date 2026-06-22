"""Regime persistence to avoid flip-flopping bias changes."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from engine.infra.common.atomic_io import atomic_write_json


@dataclass(frozen=True)
class RegimeRecord:
    name: str
    reason: str
    started_at: str
    updated_at: str


class RegimeStateStore:
    def __init__(self, path: Path, min_duration_minutes: int = 15) -> None:
        self._path = path
        self._min_duration = timedelta(minutes=min_duration_minutes)

    def load(self) -> Optional[RegimeRecord]:
        if not self._path.exists():
            return None
        payload = json.loads(self._path.read_text(encoding="utf-8") or "{}")
        record = payload.get("regime")
        if not isinstance(record, dict):
            return None
        return RegimeRecord(**record)

    def save(self, record: RegimeRecord) -> None:
        payload = {"regime": asdict(record)}
        # #17: atomic write(pid-unique tmp + os.replace) — torn-write 차단(atomic_io SSOT).
        # byte-identical: 구 json.dumps(payload, sort_keys=True)+"\n" 와 동일 출력.
        atomic_write_json(
            self._path, payload, indent=None, ensure_ascii=True, sort_keys=True, trailing_newline=True,
        )

    def propose(
        self,
        name: str,
        reason: str,
        now: Optional[datetime] = None,
    ) -> RegimeRecord:
        current = _ensure_utc(now or datetime.now(timezone.utc))
        existing = self.load()
        if existing is not None and existing.name != name:
            started = _parse_iso(existing.started_at)
            if started is not None and current - started < self._min_duration:
                return existing
        started_at = (
            existing.started_at
            if existing and existing.name == name
            else current.isoformat()
        )
        record = RegimeRecord(
            name=name,
            reason=reason,
            started_at=started_at,
            updated_at=current.isoformat(),
        )
        self.save(record)
        return record


def _ensure_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _parse_iso(value: str) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return _ensure_utc(parsed)
