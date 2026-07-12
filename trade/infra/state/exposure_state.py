"""Exposure state persistence for portfolio-level risk controls."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict

from trade.infra.common.time_utils import iso_now_kst


@dataclass(frozen=True)
class ExposureRecord:
    symbol: str
    side: str
    notional_usdt: float
    risk_usdt: float
    leverage: int
    updated_at: str = ""


class ExposureStateStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> Dict[str, ExposureRecord]:
        if not self._path.exists():
            return {}
        payload = json.loads(self._path.read_text(encoding="utf-8") or "{}")
        exposures = payload.get("exposures", {})
        return {
            symbol: ExposureRecord(**record)
            for symbol, record in exposures.items()
            if isinstance(record, dict)
        }

    def save(self, exposures: Dict[str, ExposureRecord]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "exposures": {
                symbol: asdict(record) for symbol, record in sorted(exposures.items())
            }
        }
        self._path.write_text(
            json.dumps(payload, sort_keys=True) + "\n",
            encoding="utf-8",
        )

    def upsert(self, record: ExposureRecord) -> None:
        exposures = self.load()
        updated = ExposureRecord(
            **{
                **asdict(record),
                "updated_at": record.updated_at or _now_iso(),
            }
        )
        exposures[record.symbol] = updated
        self.save(exposures)

    def remove(self, symbol: str) -> None:
        exposures = self.load()
        exposures.pop(symbol, None)
        self.save(exposures)

    def total_notional(self) -> float:
        return sum(record.notional_usdt for record in self.load().values())

    def total_risk(self) -> float:
        return sum(record.risk_usdt for record in self.load().values())


def _now_iso() -> str:
    return iso_now_kst()
