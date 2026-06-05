"""engine/suppression.py — Per-Engine Auto Deprecate Suppression (Phase C, 2026-05-23).

## 역할
신호 엔진별 (engine_name 기준) 누적 PnL 을 trade_log 기반으로 추적해, 최근
N일 alpha < 0 + 최소 거래 N회 충족 시 **해당 엔진 신규 진입 차단**.

STOCKBOT 의 dead-strategy auto-deprecate 패턴 mirror — CRYPTO 환경에 맞춰
trade_log 의 `signal` 필드 (engine class name 또는 sig key) 기준으로 그룹핑.

## 차단 조건 (default — env override 가능)
- `CRYPTO_SUPPRESSION_WINDOW_DAYS=30` — 평가 윈도우
- `CRYPTO_SUPPRESSION_MIN_TRADES=10` — 최소 표본 (이하 미만은 통계 불충분 → suppress X)
- 윈도우 내 net PnL ≤ 0 AND trade 수 ≥ min_trades → suppress

## 환경변수
- `CRYPTO_SUPPRESSION_ENABLED` (default 1) — 전체 ON/OFF
- `CRYPTO_SUPPRESSION_WINDOW_DAYS` (default 30)
- `CRYPTO_SUPPRESSION_MIN_TRADES` (default 10)
- `CRYPTO_SUPPRESSION_NEGATIVE_PCT_THRESHOLD` (default 0.0) — 이 PnL% 이하 시 suppress

## 사용
```python
from engine.suppression import should_suppress, EngineSuppressionTracker

# 단순 호출 (default trade_log.json 사용)
suppressed, reason = should_suppress("TrendPullbackSignalEngine")
if suppressed:
    logger.info("Engine suppressed: %s", reason)

# 또는 명시적 tracker
tracker = EngineSuppressionTracker(trade_log_path=Path("data/trade_log.json"))
result = tracker.evaluate("TrendPullbackSignalEngine")
```
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from engine.time_utils import iso_now_kst

logger = logging.getLogger(__name__)


_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_DEFAULT_TRADE_LOG_PATH = _PROJECT_ROOT / "data" / "trade_log.json"


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() in {"1", "true", "yes", "on", "y", "t"}


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _parse_ts(ts: Any) -> Optional[datetime]:
    if not ts:
        return None
    try:
        s = str(ts).strip()
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        d = datetime.fromisoformat(s)
        if d.tzinfo is None:
            d = d.replace(tzinfo=timezone.utc)
        return d
    except (ValueError, TypeError):
        return None


@dataclass
class EngineSuppressionResult:
    engine_name: str
    suppressed: bool
    reason: str = ""
    trade_count: int = 0
    net_pnl_pct: float = 0.0
    window_days: int = 0
    min_trades: int = 0
    evaluated_at: str = field(default_factory=iso_now_kst)


def _compute_pair_pnl_pct(opener: Dict[str, Any], closer: Dict[str, Any]) -> Optional[float]:
    """매칭된 opener↔closer 쌍의 P&L% (방향성 고려, 수수료 미반영)."""
    try:
        op = float(opener.get("price") or 0)
        cp = float(closer.get("price") or 0)
        if op <= 0:
            return None
        direction = str(opener.get("direction", "")).upper()
        if direction == "LONG":
            return (cp - op) / op
        elif direction == "SHORT":
            return (op - cp) / op
        return None
    except (TypeError, ValueError):
        return None


class EngineSuppressionTracker:
    """Per-engine alpha tracking + auto deprecate decision."""

    def __init__(
        self,
        trade_log_path: Path = _DEFAULT_TRADE_LOG_PATH,
        window_days: Optional[int] = None,
        min_trades: Optional[int] = None,
        negative_pct_threshold: Optional[float] = None,
    ):
        self.trade_log_path = Path(trade_log_path)
        self.window_days = (
            window_days
            if window_days is not None
            else _env_int("CRYPTO_SUPPRESSION_WINDOW_DAYS", 30)
        )
        self.min_trades = (
            min_trades
            if min_trades is not None
            else _env_int("CRYPTO_SUPPRESSION_MIN_TRADES", 10)
        )
        self.negative_pct_threshold = (
            negative_pct_threshold
            if negative_pct_threshold is not None
            else _env_float("CRYPTO_SUPPRESSION_NEGATIVE_PCT_THRESHOLD", 0.0)
        )

    def _load_trades(self) -> List[Dict[str, Any]]:
        if not self.trade_log_path.exists():
            return []
        try:
            raw = json.loads(self.trade_log_path.read_text(encoding="utf-8"))
            return raw if isinstance(raw, list) else []
        except (json.JSONDecodeError, OSError):
            return []

    def _closed_pairs_for_engine(
        self,
        trades: List[Dict[str, Any]],
        engine_name: str,
        cutoff: datetime,
    ) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
        """signal == engine_name 인 closer + 매칭 opener 쌍 추출 (closer ts ≥ cutoff)."""
        by_id = {t.get("id"): t for t in trades if t.get("id")}
        pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        for t in trades:
            # opener 만 signal 필드 신뢰 — closer 는 SL/TP/manual 등 다양
            # signal 매칭은 opener 측에서 수행, closer 는 pair_id 로 추적
            side = str(t.get("side", "")).upper()
            direction = str(t.get("direction", "")).upper()
            is_long_open = direction == "LONG" and side == "BUY"
            is_short_open = direction == "SHORT" and side == "SELL"
            if not (is_long_open or is_short_open):
                continue
            if str(t.get("signal", "")) != engine_name:
                continue
            pid = t.get("pair_id")
            if not pid:
                continue
            closer = by_id.get(pid)
            if not closer:
                continue
            closer_ts = _parse_ts(closer.get("ts"))
            if closer_ts is None or closer_ts < cutoff:
                continue
            pairs.append((t, closer))
        return pairs

    def evaluate(self, engine_name: str) -> EngineSuppressionResult:
        """엔진 이름 기준 평가."""
        if not _env_bool("CRYPTO_SUPPRESSION_ENABLED", True):
            return EngineSuppressionResult(
                engine_name=engine_name,
                suppressed=False,
                reason="suppression disabled (env)",
                window_days=self.window_days,
                min_trades=self.min_trades,
            )

        trades = self._load_trades()
        if not trades:
            return EngineSuppressionResult(
                engine_name=engine_name,
                suppressed=False,
                reason="no trade history",
                window_days=self.window_days,
                min_trades=self.min_trades,
            )

        cutoff = datetime.now(timezone.utc) - timedelta(days=self.window_days)
        pairs = self._closed_pairs_for_engine(trades, engine_name, cutoff)

        if len(pairs) < self.min_trades:
            return EngineSuppressionResult(
                engine_name=engine_name,
                suppressed=False,
                reason=(
                    f"insufficient samples: {len(pairs)} < min_trades={self.min_trades}"
                ),
                trade_count=len(pairs),
                net_pnl_pct=0.0,
                window_days=self.window_days,
                min_trades=self.min_trades,
            )

        pnls: List[float] = []
        for opener, closer in pairs:
            p = _compute_pair_pnl_pct(opener, closer)
            if p is not None:
                pnls.append(p)

        if not pnls:
            return EngineSuppressionResult(
                engine_name=engine_name,
                suppressed=False,
                reason="no valid PnL pairs",
                trade_count=len(pairs),
                window_days=self.window_days,
                min_trades=self.min_trades,
            )

        net = sum(pnls)
        suppressed = net <= self.negative_pct_threshold

        return EngineSuppressionResult(
            engine_name=engine_name,
            suppressed=suppressed,
            reason=(
                f"net_pnl_pct={net:.4f} ≤ {self.negative_pct_threshold:.4f} "
                f"over {self.window_days}d, n={len(pnls)}"
                if suppressed
                else (
                    f"net_pnl_pct={net:.4f} > {self.negative_pct_threshold:.4f} "
                    f"(active)"
                )
            ),
            trade_count=len(pnls),
            net_pnl_pct=net,
            window_days=self.window_days,
            min_trades=self.min_trades,
        )


# ── 모듈 레벨 helper (간편 호출 — 매번 tracker 생성) ─────────────────────────


def should_suppress(engine_name: str) -> Tuple[bool, str]:
    """간단 호출 helper.

    Returns
    -------
    (suppressed: bool, reason: str)
    """
    result = EngineSuppressionTracker().evaluate(engine_name)
    return result.suppressed, result.reason
