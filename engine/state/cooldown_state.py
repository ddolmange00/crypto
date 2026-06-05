"""Cooldown state for rejection/loss/revenge-entry guards."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional


@dataclass(frozen=True)
class CooldownRecord:
    key: str
    reason: str
    until: str
    created_at: str


class CooldownStateStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> Dict[str, CooldownRecord]:
        if not self._path.exists():
            return {}
        payload = json.loads(self._path.read_text(encoding="utf-8") or "{}")
        records = payload.get("cooldowns", {})
        return {
            key: CooldownRecord(**record)
            for key, record in records.items()
            if isinstance(record, dict)
        }

    def save(self, cooldowns: Dict[str, CooldownRecord]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "cooldowns": {
                key: asdict(record) for key, record in sorted(cooldowns.items())
            }
        }
        self._path.write_text(json.dumps(payload, sort_keys=True) + "\n", encoding="utf-8")

    def activate(
        self,
        key: str,
        reason: str,
        minutes: int,
        now: Optional[datetime] = None,
    ) -> CooldownRecord:
        current = _ensure_utc(now or datetime.now(timezone.utc))
        record = CooldownRecord(
            key=key,
            reason=reason,
            until=(current + timedelta(minutes=minutes)).isoformat(),
            created_at=current.isoformat(),
        )
        cooldowns = self.load()
        cooldowns[key] = record
        self.save(cooldowns)
        return record

    def is_active(self, key: str, now: Optional[datetime] = None) -> bool:
        cooldown = self.load().get(key)
        if cooldown is None:
            return False
        current = _ensure_utc(now or datetime.now(timezone.utc))
        until = _parse_iso(cooldown.until)
        return until is not None and current < until

    def prune_expired(self, now: Optional[datetime] = None) -> None:
        current = _ensure_utc(now or datetime.now(timezone.utc))
        kept = {}
        for key, record in self.load().items():
            until = _parse_iso(record.until)
            if until is not None and current < until:
                kept[key] = record
        self.save(kept)


def _ensure_utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _parse_iso(value: str) -> Optional[datetime]:
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return _ensure_utc(parsed)
