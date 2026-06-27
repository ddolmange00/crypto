"""engine/execute/execution/pullback_queue.py — R3-② SEQ QUEUE_PULLBACK in-process 풀백 대기큐 (observe).

문제(메모리 project_seq_rr_gate_lock + 2026-06-11 Understand): SEQ 의 QUEUE_PULLBACK 모드는
사유 문자열만 "풀백 대기" 일 뿐 실제 대기 큐가 없다 — 그 사이클에 즉시 종결(data_gen 0.5 진입
또는 shadow 차단). 설계 의도 = 시그널 발화 후 일정 시간 풀백 레벨 도달 시 진입.

본 모듈 = **paper-safe in-process 큐**(거래소 resting-limit 아님 — paper 는 LIMIT=IOC 라 불가).
QUEUE_PULLBACK 분류된 신호를 기록하고, 매 스캔 watcher 가 현재 mark 로 ①풀백 target 도달
②TTL 만료 ③반대로 달아남(missed) 을 판정. **observe = journal-only, 진입 무변경**(default ON).
도달율·달아남율 코호트로 "풀백 대기가 +EV 인가" 를 데이터로 판정한 뒤에만 enforce(별 트랙·Codex).

target = **신호 자체 geometry 기반**(직관 하드코딩 금지, 0-A): entry 에서 stop 방향으로 k×R 되돌림.
  long  target = entry − k·|entry−stop|  (price 가 내려와야 더 좋은 롱 진입)
  short target = entry + k·|entry−stop|
k(CRYPTO_PULLBACK_QUEUE_K, default 0.5)·TTL(CRYPTO_PULLBACK_QUEUE_TTL_MIN, default 30)·달아남
배수(CRYPTO_PULLBACK_QUEUE_RUNAWAY_K, default 1.0) 는 **관측 전 placeholder** — 코호트 보정 전 enforce 금지.

Rollback: CRYPTO_PULLBACK_QUEUE_ENABLED=0 → enqueue/watcher no-op, byte-identical.
"""
from __future__ import annotations

import json
import os
import threading
from contextlib import contextmanager
from dataclasses import dataclass, asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, List, Optional
from config.settings import PROJECT_ROOT  # 경로 SSOT (DATA_LAYER_AUDIT §5-B): parents[3] → canonical

try:
    import fcntl  # POSIX cross-process file lock (maker_order_registry 와 동일 패턴)
    _HAS_FCNTL = True
except ImportError:  # pragma: no cover - non-POSIX
    _HAS_FCNTL = False

_ROOT = PROJECT_ROOT
_STATE_PATH = _ROOT / "data" / "state" / "pullback_queue.json"
_LOCK = threading.RLock()                       # 프로세스 내 스레드(스캔/모니터) 직렬화
_LOCKFILE = _ROOT / "data" / "state" / "pullback_queue.lock"


@contextmanager
def _cross_process_lock():
    """fcntl.flock 기반 cross-process 락 — main.py(enqueue)와 bot.py(watcher)가 동시
    실행돼도 같은 JSON 의 read-modify-write lost-update 를 차단(maker_order_registry SSOT 정합).
    fcntl 미가용(non-POSIX)이면 스레드락만(프로세스 내 안전).
    """
    with _LOCK:
        if not _HAS_FCNTL:
            yield
            return
        fh = None
        try:
            _LOCKFILE.parent.mkdir(parents=True, exist_ok=True)
            fh = open(_LOCKFILE, "w")
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            yield
        finally:
            if fh is not None:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
                fh.close()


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
    return _env_flag("CRYPTO_PULLBACK_QUEUE_ENABLED", True)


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
    decision_id: str = ""   # 경험체인 join 키 — 즉시진입(data_gen) 트레이드 net-R 와 forward-join 용

    def as_dict(self) -> dict:
        return asdict(self)


def compute_levels(side: str, entry: float, stop: float, k: float, runaway_k: float):
    """풀백 target + 달아남 level 산출 (신호 geometry 기반). 반환 (target, runaway) 또는 None.

    side-aware SL 방향 검증(deep-review 2026-06-11): long 은 stop<entry, short 은 stop>entry
    여야 한다. 방향이 틀린 malformed 신호(enqueue 는 risk_engine SL 검증 *이전*이라 도달 가능)는
    None 반환해 큐 오염을 차단(abs() 가 무효 신호를 정상화하던 것 교정).
    """
    try:
        entry = float(entry)
        stop = float(stop)
    except (TypeError, ValueError):
        return None
    if not (entry > 0 and stop > 0):
        return None
    is_short = str(side).lower() == "short"
    # SL 방향 검증: long→stop 아래, short→stop 위.
    if is_short and not stop > entry:
        return None
    if not is_short and not stop < entry:
        return None
    r = abs(entry - stop)
    if r <= 0:
        return None
    if is_short:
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


def _save(records: List[dict]) -> bool:
    """records 를 atomic(tmp→replace) 저장. 성공 True / 실패 False.

    실패를 반환값으로 노출 — caller(evaluate_pass)가 save 실패 시 outcome 을 커밋하지
    않아 '디스크 잔존 record 재방출=observe 이중카운트'(deep-review S2)를 차단한다.
    """
    try:
        from engine.infra.common.atomic_io import atomic_write_json  # R1-4 SSOT (byte-identical)
        atomic_write_json(_STATE_PATH, records, indent=None)
        return True
    except OSError:
        return False


def enqueue(symbol: str, side: str, engine: str, fire_price: float,
            stop_loss: float, now: Optional[datetime] = None,
            decision_id: str = "") -> Optional[PullbackRecord]:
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
        symbol=str(symbol).upper().strip(), side=str(side).lower(), engine=engine,
        enqueue_ts=(now or datetime.now(timezone.utc)).isoformat(),
        fire_price=float(fire_price), stop_loss=float(stop_loss),
        target_level=target, runaway_level=runaway, ttl_min=_ttl_min(),
        decision_id=str(decision_id or ""),
    )
    with _cross_process_lock():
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

    outcome 4종(deep-review 2026-06-11 교정):
      - reached     : 풀백 target 도달 (stop 미돌파) = 더 좋은 진입 기회였음(would_enter)
      - invalidated : stop 을 보호반대로 돌파(롱이 stop 아래 폭락 등) = 신호 무효, 진입 안 하길 잘함
                      (이전엔 stop 아래 폭락도 'reached' 로 오라벨 → 코호트가 폭락을 호기로 집계하던 결함)
      - runaway     : 신호 방향으로 달아남 = 기다렸으면 놓침(missed)
      - expired     : TTL 초과, 풀백도 추세도 없음
    해소 record 는 큐에서 제거. **TTL 은 mark 부재여도 검사**(mark 영구부재 record 무한증식 차단).
    save 실패 시 outcome 미커밋(디스크 잔존 record 재방출=이중카운트 차단). 진입/주문 절대 안 함(observe).
    """
    if not is_pullback_queue_enabled():
        return []
    now = now or datetime.now(timezone.utc)
    outcomes: List[dict] = []
    with _cross_process_lock():
        records = _load()
        survivors: List[dict] = []
        for r in records:
            enq = _parse_ts(r.get("enqueue_ts", ""))
            # ts 파싱 실패(손상) → corrupt record 는 즉시 expired 로 evict(immortal 차단).
            ttl = float(r.get("ttl_min", _ttl_min()))
            elapsed_min = ((now - enq).total_seconds() / 60.0) if enq else (ttl + 1.0)
            mark = None
            try:
                mark = mark_price_fn(r.get("symbol", ""))
            except Exception:  # noqa: BLE001 — mark 조회 실패는 None 취급
                mark = None
            mark_ok = mark is not None and mark == mark and mark > 0
            side = r.get("side", "long")
            target = float(r.get("target_level", 0.0))
            runaway = float(r.get("runaway_level", 0.0))
            stop = float(r.get("stop_loss", 0.0))
            outcome = None
            if mark_ok:
                is_short = side == "short"
                # stop 돌파(보호반대) = invalidated. 최우선(폭락/급등을 reached 와 분리).
                invalidated = (mark <= stop) if not is_short else (mark >= stop)
                ran = (mark >= runaway) if not is_short else (mark <= runaway)
                # reached = target 도달하되 stop 미돌파(건강한 풀백 zone).
                reached = ((stop < mark <= target) if not is_short
                           else (target <= mark < stop))
                if invalidated:
                    outcome = "invalidated"
                elif ran:
                    outcome = "runaway"
                elif reached:
                    outcome = "reached"
                elif elapsed_min >= ttl:
                    outcome = "expired"
            elif elapsed_min >= ttl:
                # mark 부재라도 TTL 경과 시 expired 로 해소(무한증식 차단).
                outcome = "expired"
            if outcome is None:
                survivors.append(r)
                continue
            outcomes.append({
                "symbol": r.get("symbol"), "side": side, "engine": r.get("engine"),
                "outcome": outcome, "elapsed_min": round(elapsed_min, 2),
                "fire_price": r.get("fire_price"), "target_level": target,
                "runaway_level": runaway, "stop_loss": stop,
                "mark": mark if mark_ok else None,
                "decision_id": r.get("decision_id", ""),
            })
        if outcomes:
            # save 실패 시 outcome 을 버림(커밋 안 함) → 다음 pass 재방출=이중카운트 차단.
            if not _save(survivors):
                return []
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
