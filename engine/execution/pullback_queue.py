"""engine/execution/pullback_queue.py — R3-② SEQ QUEUE_PULLBACK in-process 풀백 대기큐 (observe).

문제(메모리 project_seq_rr_gate_lock + 2026-06-11 Understand): SEQ 의 QUEUE_PULLBACK 모드는
사유 문자열만 "풀백 대기" 일 뿐 실제 대기 큐가 없다 — 그 사이클에 즉시 종결(data_gen 0.5 진입
또는 shadow 차단). 설계 의도 = 시그널 발화 후 일정 시간 풀백 레벨 도달 시 진입.

본 모듈 = **paper-safe in-process 큐**(거래소 resting-limit 아님 — paper 는 LIMIT=IOC 라 불가).
QUEUE_PULLBACK 분류된 신호를 기록하고, 매 스캔 watcher 가 현재 mark 로 ①풀백 target 도달
②TTL 만료 ③반대로 달아남(missed) 을 판정. **observe = journal-only, 진입 무변경**(default OFF).
도달율·달아남율 코호트로 "풀백 대기가 +EV 인가" 를 데이터로 판정한 뒤에만 enforce(별 트랙·Codex).

target = **신호 자체 geometry 기반**(직관 하드코딩 금지, 0-A): entry 에서 stop 방향으로 k×R 되돌림.
  long  target = entry − k·|entry−stop|  (price 가 내려와야 더 좋은 롱 진입)
  short target = entry + k·|entry−stop|
k(CRYPTO_PULLBACK_QUEUE_K, default 0.5)·TTL(CRYPTO_PULLBACK_QUEUE_TTL_MIN, default 30)·달아남
배수(CRYPTO_PULLBACK_QUEUE_RUNAWAY_K, default 1.0) 는 **관측 전 placeholder** — 코호트 보정 전 enforce 금지.

Rollback: CRYPTO_PULLBACK_QUEUE_ENABLED=0 (default) → enqueue/watcher no-op, byte-identical.
"""
from __future__ import annotations

import json
import os
import threading
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

_ROOT = Path(__file__).resolve().parents[2]
_STATE_PATH = _ROOT / "data" / "state" / "pullback_queue.json"
_LOCK = threading.RLock()


def _env_flag(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off")


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw == "":
        return default
    try:
        v = float(raw)
        return v if v == v and v > 0 else default
    except (TypeError, ValueError):
        return default


def is_pullback_queue_enabled() -> bool:
    return _env_flag("CRYPTO_PULLBACK_QUEUE_ENABLED", False)


def _k() -> float:
    return _env_float("CRYPTO_PULLBACK_QUEUE_K", 0.5)


def _ttl_min() -> float:
    return _env_float("CRYPTO_PULLBACK_QUEUE_TTL_MIN", 30.0)


def _runaway_k() -> float:
    return _env_float("CRYPTO_PULLBACK_QUEUE_RUNAWAY_K", 1.0)


@dataclass
class PullbackRecord:
    symbol: str
    side: str               # "long" | "short"
    engine: str
    enqueue_ts: str         # ISO8601 UTC
    fire_price: float
    stop_loss: float
    target_level: float     # 풀백 진입 목표가 (R-relative)
    runaway_level: float    # 이 너머로 가면 '달아남'(missed)
    ttl_min: float

    def as_dict(self) -> dict:
        return asdict(self)


def compute_levels(side: str, entry: float, stop: float, k: float, runaway_k: float):
    """풀백 target + 달아남 level 산출 (신호 geometry 기반). 반환 (target, runaway) 또는 None."""
    try:
        entry = float(entry)
        stop = float(stop)
    except (TypeError, ValueError):
        return None
    r = abs(entry - stop)
    if not (entry > 0 and r > 0):
        return None
    if str(side).lower() == "short":
        # 숏: 가격이 위로 와야 더 좋은 진입(풀백), 아래로 달아나면 missed.
        return (entry + k * r, entry - runaway_k * r)
    return (entry - k * r, entry + runaway_k * r)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_ts(ts: str) -> Optional[datetime]:
    try:
        dt = datetime.fromisoformat(ts)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return None


def _load() -> List[dict]:
    if not _STATE_PATH.exists():
        return []
    try:
        data = json.loads(_STATE_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError):
        return []


def _save(records: List[dict]) -> None:
    try:
        _STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = _STATE_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(records, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, _STATE_PATH)
    except OSError:
        pass


def enqueue(symbol: str, side: str, engine: str, fire_price: float,
            stop_loss: float, now: Optional[datetime] = None) -> Optional[PullbackRecord]:
    """QUEUE_PULLBACK 신호를 큐에 기록(observe). 비활성/geometry 불가/중복 시 None.

    같은 (symbol, side, engine) 의 미해소 record 가 있으면 재기록 안 함(중복 방지 = 첫 발화 ts 보존).
    """
    if not is_pullback_queue_enabled():
        return None
    levels = compute_levels(side, fire_price, stop_loss, _k(), _runaway_k())
    if levels is None:
        return None
    target, runaway = levels
    rec = PullbackRecord(
        symbol=symbol, side=str(side).lower(), engine=engine,
        enqueue_ts=(now or datetime.now(timezone.utc)).isoformat(),
        fire_price=float(fire_price), stop_loss=float(stop_loss),
        target_level=target, runaway_level=runaway, ttl_min=_ttl_min(),
    )
    with _LOCK:
        records = _load()
        for r in records:
            if (r.get("symbol") == rec.symbol and r.get("side") == rec.side
                    and r.get("engine") == rec.engine):
                return None  # 이미 대기 중 — 첫 ts 보존
        records.append(rec.as_dict())
        _save(records)
    return rec


def evaluate_pass(mark_price_fn: Callable[[str], Optional[float]],
                  now: Optional[datetime] = None) -> List[dict]:
    """큐의 각 record 를 현재 mark 로 평가 → 해소된 것의 outcome 리스트 반환(caller 가 journal).

    outcome: reached(풀백 도달=would_enter) / runaway(반대로 달아남=missed) / expired(TTL 만료).
    해소된 record 는 큐에서 제거. mark 부재면 보류(다음 pass). 진입/주문은 절대 안 함(observe).
    """
    if not is_pullback_queue_enabled():
        return []
    now = now or datetime.now(timezone.utc)
    outcomes: List[dict] = []
    with _LOCK:
        records = _load()
        survivors: List[dict] = []
        for r in records:
            mark = None
            try:
                mark = mark_price_fn(r.get("symbol", ""))
            except Exception:  # noqa: BLE001 — mark 조회 실패는 보류
                mark = None
            if mark is None or mark != mark or mark <= 0:
                survivors.append(r)
                continue
            enq = _parse_ts(r.get("enqueue_ts", ""))
            elapsed_min = ((now - enq).total_seconds() / 60.0) if enq else 0.0
            side = r.get("side", "long")
            target = float(r.get("target_level", 0.0))
            runaway = float(r.get("runaway_level", 0.0))
            ttl = float(r.get("ttl_min", _ttl_min()))
            reached = (mark <= target) if side != "short" else (mark >= target)
            ran = (mark >= runaway) if side != "short" else (mark <= runaway)
            outcome = None
            if reached:
                outcome = "reached"        # 풀백 도달 — 더 좋은 진입 기회였음
            elif ran:
                outcome = "runaway"        # 반대로 달아남 — 기다렸으면 놓침
            elif elapsed_min >= ttl:
                outcome = "expired"        # 시간 초과 — 풀백도 추세도 없음
            if outcome is None:
                survivors.append(r)
                continue
            outcomes.append({
                "symbol": r.get("symbol"), "side": side, "engine": r.get("engine"),
                "outcome": outcome, "elapsed_min": round(elapsed_min, 2),
                "fire_price": r.get("fire_price"), "target_level": target,
                "runaway_level": runaway, "mark": mark,
            })
        if outcomes:
            _save(survivors)
    return outcomes


def reset_state() -> None:
    """테스트/모니터링용 — 큐 파일 제거."""
    with _LOCK:
        try:
            if _STATE_PATH.exists():
                _STATE_PATH.unlink()
        except OSError:
            pass


__all__ = [
    "PullbackRecord", "is_pullback_queue_enabled", "compute_levels",
    "enqueue", "evaluate_pass", "reset_state",
]
