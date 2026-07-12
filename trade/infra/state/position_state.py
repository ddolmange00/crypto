"""JSON-backed position state persistence."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Dict, Optional

from trade.infra.common.atomic_io import atomic_write_json
from trade.infra.common.time_utils import iso_now_kst


@dataclass(frozen=True)
class PositionRecord:
    symbol: str
    side: str
    quantity: float
    avg_entry: float
    stop_loss: Optional[float] = None
    take_profit_1: Optional[float] = None
    take_profit_2: Optional[float] = None
    realized_pnl: float = 0.0
    stop_moved: bool = False
    trail_atr_mult: Optional[float] = None
    updated_at: str = ""


class PositionStateStore:
    def __init__(self, path: Path) -> None:
        self._path = path

    def load(self) -> Dict[str, PositionRecord]:
        if not self._path.exists():
            return {}
        payload = json.loads(self._path.read_text(encoding="utf-8") or "{}")
        positions = payload.get("positions", {})
        return {
            symbol: PositionRecord(**record)
            for symbol, record in positions.items()
            if isinstance(record, dict)
        }

    def save(self, positions: Dict[str, PositionRecord]) -> None:
        payload = {
            "positions": {
                symbol: asdict(record) for symbol, record in sorted(positions.items())
            }
        }
        # #17: atomic write(pid-unique tmp + os.replace) — SIGKILL/동시기록 torn-write 차단(atomic_io SSOT).
        # byte-identical: indent=None·ensure_ascii=True·sort_keys=True·trailing_newline = 구 json.dumps(...)+"\n".
        atomic_write_json(
            self._path, payload, indent=None, ensure_ascii=True, sort_keys=True, trailing_newline=True,
        )

    def upsert(self, record: PositionRecord) -> None:
        positions = self.load()
        updated = PositionRecord(
            **{
                **asdict(record),
                "updated_at": record.updated_at or _now_iso(),
            }
        )
        positions[record.symbol] = updated
        self.save(positions)

    def remove(self, symbol: str) -> None:
        positions = self.load()
        positions.pop(symbol, None)
        self.save(positions)

    # ⭐ 2026-05-24 신설 — broker.positions 와 동기화 (근본 원인 수정).
    # 봇 부팅 후 IMP-100 reconcile 로 broker 가 거래소 SSOT 와 동기화됨.
    # PositionStateStore 도 같은 SSOT 와 일치하도록 sync — broker 에 없는 종목 제거,
    # 있는 종목은 quantity/entry_price 업데이트 (PositionStateStore false positive
    # orphan/size_mismatch 영구 차단).
    def sync_from_broker(self, broker_positions: Dict[str, object]) -> Dict[str, str]:
        """broker.positions dict 로 state 전체 갱신.

        Args:
            broker_positions: {symbol: Position} broker 의 _positions

        Returns:
            {action: symbols_csv} — "added"/"updated"/"removed" 로그용.
        """
        current = self.load()
        broker_syms = set()
        added: list[str] = []
        updated: list[str] = []
        for symbol, pos in broker_positions.items():
            broker_syms.add(symbol)
            qty = float(getattr(pos, "quantity", 0.0) or 0.0)
            entry = float(getattr(pos, "entry_price", 0.0) or 0.0)
            side_obj = getattr(pos, "side", None)
            side = side_obj.value if hasattr(side_obj, "value") else str(side_obj).lower()
            sl = getattr(pos, "stop_loss", None)
            tp1 = getattr(pos, "take_profit_1", None)
            tp2 = getattr(pos, "take_profit_2", None)
            trail_atr_mult = getattr(pos, "trail_atr_mult", None)
            record = PositionRecord(
                symbol=symbol, side=side, quantity=qty, avg_entry=entry,
                stop_loss=sl, take_profit_1=tp1, take_profit_2=tp2,
                trail_atr_mult=trail_atr_mult,
                updated_at=_now_iso(),
            )
            existing = current.get(symbol)
            if existing is None:
                added.append(symbol)
            elif (existing.quantity != qty or existing.avg_entry != entry
                  or existing.side != side):
                updated.append(symbol)
            current[symbol] = record

        removed = [s for s in list(current.keys()) if s not in broker_syms]
        for s in removed:
            current.pop(s, None)

        self.save(current)
        return {
            "added": ",".join(added),
            "updated": ",".join(updated),
            "removed": ",".join(removed),
        }


def _now_iso() -> str:
    return iso_now_kst()
