"""JSONL journal for paper scans, signals, risk decisions, and orders."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any, Dict, List

from trade.infra.common.time_utils import iso_now_kst


class TradeJournal:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = threading.Lock()

    def append_event(self, event_type: str, payload: Dict[str, Any]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "timestamp": iso_now_kst(),
            "event_type": event_type,
            "payload": payload,
        }
        with self._lock:
            with self._path.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, sort_keys=True) + "\n")

    def read_events(self) -> List[Dict[str, Any]]:
        if not self._path.exists():
            return []
        events: List[Dict[str, Any]] = []
        with self._path.open("r", encoding="utf-8") as handle:
            for line in handle:
                if line.strip():
                    events.append(json.loads(line))
        return events
