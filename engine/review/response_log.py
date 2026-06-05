"""IMP-280 3c — 관리 액션(대응) 타임라인 journal.

맥락→결정→대응→결과 중 **대응(response)**: BE-R/트레일/TIME_STOP/TP1·TP2/스타일승격/
pyramid/reverse-exit/LLM 액션이 지금까지 stdout·텔레그램에만 가고 어디에도 기록 안 됐다.
이를 pair_id/decision_id 키로 append-only 기록해 "이 진입에 어떤 대응을 언제·왜 했고
결과는?"(trade_log closer 와 join)을 학습 가능케 한다.

설계(서브에이전트 검증):
- 신규 `data/response_log.jsonl` (trade_journal=집계+prune 부적합 / ai_native_actions=consumer 오염).
  → critical_backup 대상, **prune 제외**(trade_log 와 동일 — 영구 보존).
- **record-only·행동무관·fail-soft·단일 플래그**. OFF 면 no-op.
- join key 는 Position 필드 추가 없이 호출부가 opener 조회로 채워 전달(안전).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

from engine.time_utils import iso_now_kst

logger = logging.getLogger("crypto.response_log")

_PATH = Path("data") / "response_log.jsonl"

_PROD_RESPONSE_LOG = Path("/Users/ljm/CRYPTO_PROJECT/data/response_log.jsonl")


def _guard_pytest_prod_write(p: Path) -> None:
    """IMP-373 — pytest 가 프로덕션 response_log 에 쓰면 loud fail.

    conftest 의 격리 fixture(`response_log._PATH`→tmp)를 빠뜨린 (미래) 테스트가 프로덕션
    파일을 오염(MagicMock join 키 누출 사례)시키는 것을 backstop 으로 차단. 프로덕션 런타임
    (PYTEST_CURRENT_TEST 미설정)에서는 no-op.
    """
    if not os.environ.get("PYTEST_CURRENT_TEST"):
        return
    try:
        same = p.expanduser().resolve(strict=False) == _PROD_RESPONSE_LOG.resolve(strict=False)
    except OSError:
        same = False
    if same:
        raise RuntimeError(
            "pytest attempted to write the PRODUCTION response_log.jsonl; isolate it "
            "(conftest._isolate_ai_native_persistent_logs patches response_log._PATH)."
        )


def response_log_enabled() -> bool:
    return os.getenv("CRYPTO_RESPONSE_LOG_ENABLED", "1").strip().lower() not in ("0", "false", "no", "off")


def record_response(
    *,
    source: str,                      # "static" | "llm"
    symbol: str,
    action: str,
    side: str = "",
    signal_engine: str = "",
    trigger: str = "",
    pair_id: Optional[str] = None,
    decision_id: Optional[str] = None,
    old_sl: Optional[float] = None,
    new_sl: Optional[float] = None,
    old_tp1: Optional[float] = None,
    new_tp1: Optional[float] = None,
    old_tp2: Optional[float] = None,
    new_tp2: Optional[float] = None,
    price: Optional[float] = None,
    entry_price: Optional[float] = None,
    upnl_pct: Optional[float] = None,
    hold_min: Optional[float] = None,
    executed: bool = True,
    confidence: Optional[float] = None,
    details: Any = None,
    path: Optional[Path] = None,
) -> None:
    """대응 1건 append (fail-soft — 관리/주문 흐름 절대 무영향)."""
    if not response_log_enabled():
        return
    rec = {
        "ts": iso_now_kst(),
        "source": source,
        "symbol": str(symbol or "").upper(),
        "side": side,
        "signal_engine": signal_engine,
        "action": action,
        "trigger": trigger,
        "pair_id": pair_id,
        "decision_id": decision_id,
        "old_sl": old_sl,
        "new_sl": new_sl,
        "old_tp1": old_tp1,
        "new_tp1": new_tp1,
        "old_tp2": old_tp2,
        "new_tp2": new_tp2,
        "price": price,
        "entry_price": entry_price,
        "upnl_pct": upnl_pct,
        "hold_min": hold_min,
        "executed": executed,
        "confidence": confidence,
        "details": details,
    }
    p = path or _PATH
    _guard_pytest_prod_write(p)  # IMP-373: test 오염 backstop (try 밖 = loud)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with p.open("a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        logger.warning("[response_log] write fail %s: %s", action, exc)


__all__ = ("response_log_enabled", "record_response")
