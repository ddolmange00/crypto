"""IMP-280 3c — 관리 액션(대응) 타임라인 journal.

맥락→결정→대응→결과 중 **대응(response)**: BE-R/트레일/TIME_STOP/TP1·TP2/스타일승격/
pyramid/reverse-exit/LLM 액션이 지금까지 stdout·텔레그램에만 가고 어디에도 기록 안 됐다.
이를 pair_id/decision_id 키로 append-only 기록해 "이 진입에 어떤 대응을 언제·왜 했고
결과는?"(trade_log closer 와 join)을 학습 가능케 한다.

설계(서브에이전트 검증):
- 신규 `data/response_log.jsonl` (trade_journal=집계 부적합 / ai_native_actions=consumer 오염).
  과거 raw row는 data_rollup이 gzip archive로 넘기고, full-history review 소비자는 archive-aware reader를 사용한다.
  → active 파일은 bounded, `data/archive/`와 함께 critical_backup 대상.
- **record-only·행동무관·fail-soft·단일 플래그**. OFF 면 no-op.
- join key 는 Position 필드 추가 없이 호출부가 opener 조회로 채워 전달(안전).
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)
from trade.infra.common.time_utils import iso_now_kst

logger = logging.getLogger("crypto.response_log")

_PATH = Settings.response_log_path  # 경로 SSOT (구 Path("data")/"...": cwd-상대 버그 제거)

_PROD_RESPONSE_LOG = Settings.response_log_path  # 가드 기준(byte-id)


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
    reasoning: str = "",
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
        # reasoning(LLM 액션의 근거 1줄, S2-3) — 빈 문자열은 None 으로 저장해 history projection
        # 의 None-drop 에 걸리게(정적 액션 레코드엔 reasoning 노이즈 안 남김).
        "reasoning": reasoning or None,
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


def load_recent_responses(
    symbol: str,
    *,
    side: str = "",
    limit: int = 5,
    path: Optional[Path] = None,
) -> list[dict]:
    """직전 N개 대응(response) 레코드를 **최근순**으로 반환 — 결정-피드백 작업기억 read-side.

    brain-design(작업기억/전전두): LLMReviewRequest.history 슬롯에 "방금 이 심볼에 어떤 대응을
    했고 그때 upnl/확신은?" 을 주입해 LLM 이 직전 결정을 참조(dlPFC reward-guided working memory)
    하게 한다. record_response 의 역(read) 헬퍼. **fail-soft**(파일없음/파싱오류 → [], 관리흐름 무영향).

    Args:
        symbol: 대상 심볼(대소문자 무관).
        side: "" → 양방향, "long"/"short" → 그 측만.
        limit: 최근 N개(>0; ≤0 이면 []).
        path: 테스트용 override(기본 _PATH).
    Returns: newest-first dict 리스트(record_response 스키마), 최대 limit 개.
    """
    if limit <= 0:
        return []
    p = path or _PATH
    sym = str(symbol or "").upper()
    side_l = str(side or "").strip().lower()
    try:
        if not p.exists():
            return []
        with p.open("r", encoding="utf-8") as f:
            lines = f.readlines()
    except (OSError, UnicodeDecodeError) as exc:  # noqa: BLE001
        # UnicodeDecodeError 는 OSError 가 아닌 ValueError 계열 — 외부 손상된 jsonl(비-UTF8)이
        # readlines 에서 raise 되면 헬퍼 fail-soft 계약(관리흐름 무영향)이 깨지므로 함께 흡수.
        logger.warning("[response_log] load_recent_responses read fail %s: %s", sym, exc)
        return []
    out: list[dict] = []
    # 끝에서부터(최근부터) 매칭 N개. response_log 는 관리액션만이라 보통 작다 — 매우 커지면
    # 향후 역방향 청크 read 로 최적화(현재는 단순/안전 우선).
    for line in reversed(lines):
        line = line.strip()
        if not line:
            continue
        try:
            rec = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        if not isinstance(rec, dict):
            continue
        if str(rec.get("symbol", "")).upper() != sym:
            continue
        if side_l and str(rec.get("side", "")).strip().lower() != side_l:
            continue
        # Codex S1: observe(would-have) 행은 *실제 한 결정*이 아니므로 LLM 작업기억(history)에서 제외.
        # *_OBSERVE 게이트행(executed=False)이 'RECENT DECISION HISTORY'로 새면 zero-behavior-change
        # 위반 + 의미오염(counterfactual 을 실결정으로 오인). 본 read 는 orchestrator history 전용(유일
        # 소비처)이라 안전. executed 누락행은 기존대로 포함(default executed=True 의미).
        if rec.get("executed") is False:
            continue
        out.append(rec)
        if len(out) >= limit:
            break
    return out


__all__ = ("response_log_enabled", "record_response", "load_recent_responses")
