"""IMP-093 — Ollama 기반 종료 trade 복기 모듈.

`data/trade_log.json` 의 paired BUY-SELL 데이터를 LLM 에 입력 → 구조화 분석:
  - what_worked (str)
  - what_failed (str)
  - signal_quality_score (0~100)
  - exit_timing_score (0~100)
  - lesson (1 line)
  - next_action (suggestion)

결과는 `data/trade_reviews.jsonl` 에 append (영구). dedup 키 = entry_id.

§0-A 준수: prompt 에 임의 임계/숫자 박지 X. score 는 LLM 이 데이터 기반 산출.
자동 적용 X — 주인님 검토용.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from engine.time_utils import iso_now_kst

logger = logging.getLogger("crypto.engine.review.llm_trade_reviewer")


_TRADE_LOG = Path("/Users/ljm/CRYPTO_PROJECT/data/trade_log.json")
_REVIEWS_PATH = Path("/Users/ljm/CRYPTO_PROJECT/data/trade_reviews.jsonl")

# LLM 출력에 반드시 포함될 키
_REQUIRED_KEYS = (
    "what_worked",
    "what_failed",
    "signal_quality_score",
    "exit_timing_score",
    "lesson",
    "next_action",
)


def _load_trade_log() -> list[dict]:
    """trade_log.json 로드. 실패 시 빈 list."""
    if not _TRADE_LOG.exists():
        return []
    try:
        data = json.loads(_TRADE_LOG.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("[llm_trade_reviewer] trade_log read fail: %s", exc)
        return []


def _load_reviewed_ids() -> set[str]:
    """**최종 청산** 리뷰가 저장된 entry_id set (dedup).

    IMP-319(#4): 과거 row-level 버그로 `trade_reviews.jsonl` 에 남은 `partial_close`/
    `orphan_auto_close` 리뷰는 **최종 outcome 이 아니다** → reviewed 집계에서 제외해 그 entry
    의 merged final pair 가 재리뷰되게 한다(append-only 보존·self-healing). full_close/
    merged_*/필드없음(legacy)은 final 로 보고 dedup 유지(불필요 재리뷰 억제).
    """
    if not _REVIEWS_PATH.exists():
        return set()
    _NON_FINAL = {"partial_close", "orphan_auto_close"}
    ids: set[str] = set()
    try:
        with _REVIEWS_PATH.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                eid = r.get("entry_id")
                if eid and str(r.get("close_type") or "") not in _NON_FINAL:
                    ids.add(eid)
    except OSError:
        pass
    return ids


def build_trade_pairs(limit: int = 50) -> list[dict]:
    """trade_log → **SSOT 포지션 단위** 리뷰 페어 (최근 N건). IMP-319(검수 #4).

    구 방식은 closer **row 마다** 페어를 만들어 (a) partial_close + full_close 가 같은
    entry_id 로 2건 → review_batch 의 entry_id dedup 이 **먼저 본 partial 만 리뷰하고 final
    outcome 을 누락** (b) gross row pnl. → `position_reconstructor`(opener당 1포지션 병합·
    net_pnl·fee반영·최종 close)로 **포지션당 1 페어**만 생성. orphan/under-close 는 reconstruct
    가 격리 → 자동 제외.

    Returns:
        list of {entry_id, symbol, direction, entry_price, exit_price, qty, pnl, fee,
                 holding_minutes, signal, close_type, entry_ts, exit_ts, r_multiple_net}
    """
    data = _load_trade_log()
    if not data:
        return []
    from engine.review.position_reconstructor import reconstruct_positions
    positions = reconstruct_positions(data).positions
    # 최근 N건 (최종 청산 시각 기준)
    positions = sorted(positions, key=lambda p: str(getattr(p, "close_ts", "") or ""))[-limit:]
    pairs: list[dict] = []
    for p in positions:
        try:
            entry = float(p.avg_entry_price)
            qty = float(p.total_qty)
            direction = str(p.direction or "")
            sign = 1 if direction == "LONG" else -1
            # 평균 청산가(정보용): gross = (avg_exit - entry)*qty*sign → 역산.
            exit_p = entry + (float(p.gross_pnl) / (qty * sign)) if (qty and sign) else entry
            entry_ts = str(p.open_ts or "")
            exit_ts = str(p.close_ts or "")
            hold_min = 0
            try:
                e_dt = datetime.fromisoformat(entry_ts.replace("Z", "+00:00"))
                x_dt = datetime.fromisoformat(exit_ts.replace("Z", "+00:00"))
                hold_min = int((x_dt - e_dt).total_seconds() / 60)
            except (TypeError, ValueError):
                hold_min = 0
            pairs.append({
                "entry_id": p.opener_id,
                "symbol": p.symbol,
                "direction": direction,
                "entry_price": entry,
                "exit_price": round(exit_p, 8),
                "qty": qty,
                "pnl": round(float(p.net_pnl), 4),   # net(=gross−fee) — SSOT
                "fee": round(float(p.total_fee), 4),
                "holding_minutes": hold_min,
                "signal": p.signal or "unknown",
                # IMP-319: partial 병합 — 단일 청산은 full_close, 다legs 는 명시.
                "close_type": "full_close" if p.n_legs == 1 else f"merged_{p.n_legs}legs",
                "entry_ts": entry_ts,
                "exit_ts": exit_ts,
                "r_multiple_net": p.r_multiple_net,   # additive — fee반영 net-R 가시화
            })
        except (TypeError, ValueError, KeyError):
            continue
    return pairs


_PROMPT_TEMPLATE = """You are reviewing a single closed crypto futures trade.

TRADE:
{trade_yaml}

TASK:
Analyze why this trade succeeded or failed. Cite specific numbers from the trade data
(entry/exit prices, holding time, PnL, signal name). Do NOT invent context not in data.

CRITICAL RULES:
- Output strict JSON object, no markdown.
- signal_quality_score and exit_timing_score must be derived from the data
  (not arbitrary). For example: a quick winning exit suggests higher exit_timing_score
  than a long hold ending in small profit.
- "lesson" is a single short sentence the trader can apply to the next trade.
- "next_action" is a concrete suggestion (e.g., "tighten SL earlier for SCALP_BURST"),
  not vague advice.

OUTPUT — strict JSON with these keys:
- "what_worked": short string (what the trade did right; "" if nothing)
- "what_failed": short string (what went wrong; "" if nothing)
- "signal_quality_score": integer 0~100 (entry signal quality given outcome)
- "exit_timing_score": integer 0~100 (exit timing given price action)
- "lesson": single sentence
- "next_action": single sentence suggestion"""


def build_prompt(trade: dict) -> str:
    # YAML-style block (간단)
    lines = []
    for k, v in trade.items():
        lines.append(f"  {k}: {v}")
    return _PROMPT_TEMPLATE.format(trade_yaml="\n".join(lines))


def _llm_call(role, prompt, **kwargs):
    """LLM 호출 wrapper — 테스트에서 monkeypatch 가능."""
    from engine.ai_native.llm_client import generate_json
    return generate_json(role, prompt, required_keys=_REQUIRED_KEYS, **kwargs)


def review_one(trade: dict) -> Optional[dict]:
    """한 trade 분석. dict 또는 None (LLM fail)."""
    from engine.ai_native.llm_client import ModelRole

    prompt = build_prompt(trade)
    parsed, meta = _llm_call(
        ModelRole.SCENARIO,
        prompt,
        timeout_s=60.0,
        num_predict=1024,
        temperature=0.3,
    )
    if parsed is None:
        return None
    # score 정수 clamp
    for k in ("signal_quality_score", "exit_timing_score"):
        try:
            v = int(parsed.get(k, 0))
            parsed[k] = max(0, min(100, v))
        except (TypeError, ValueError):
            parsed[k] = 0
    return {
        "entry_id": trade["entry_id"],
        "symbol": trade["symbol"],
        "direction": trade["direction"],
        "pnl": trade["pnl"],
        "signal": trade["signal"],
        "close_type": trade["close_type"],
        "holding_minutes": trade["holding_minutes"],
        "review": parsed,
        "llm_model": meta.get("model"),
        "llm_latency_ms": meta.get("latency_ms"),
        "reviewed_at": iso_now_kst(),
    }


def _append_review(review: dict) -> None:
    """jsonl append. 실패 시 warning."""
    try:
        _REVIEWS_PATH.parent.mkdir(parents=True, exist_ok=True)
        with _REVIEWS_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(review, ensure_ascii=False, default=str) + "\n")
    except OSError as exc:
        logger.warning("[llm_trade_reviewer] reviews append fail: %s", exc)


def review_batch(limit: int = 20, *, skip_existing: bool = True) -> dict[str, Any]:
    """최근 N건 trade 일괄 분석. 이미 리뷰된 entry_id 자동 skip.

    Returns:
        {"ok": bool, "n_total": int, "n_new": int, "n_failed": int, "reviews": list}
    """
    pairs = build_trade_pairs(limit=limit)
    reviewed = _load_reviewed_ids() if skip_existing else set()
    targets = [p for p in pairs if p["entry_id"] not in reviewed]

    n_failed = 0
    new_reviews: list[dict] = []
    for trade in targets:
        result = review_one(trade)
        if result is None:
            n_failed += 1
            continue
        _append_review(result)
        new_reviews.append(result)

    return {
        "ok": True,
        "n_total": len(pairs),
        "n_skipped": len(pairs) - len(targets),
        "n_new": len(new_reviews),
        "n_failed": n_failed,
        "reviews": new_reviews,
    }


def load_recent_reviews(limit: int = 10) -> list[dict]:
    """저장된 reviews 마지막 N건."""
    if not _REVIEWS_PATH.exists():
        return []
    out: list[dict] = []
    try:
        with _REVIEWS_PATH.open(encoding="utf-8") as fh:
            for line in fh:
                try:
                    out.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    except OSError:
        return []
    return out[-limit:]


def format_reviews_for_telegram(reviews: list[dict]) -> str:
    """reviews list → 텔레그램 메시지."""
    if not reviews:
        return "📭 리뷰 없음 — /review 로 분석 실행"
    lines = [f"🧠 <b>최근 매매 복기 ({len(reviews)}건)</b>\n"]
    for r in reviews:
        rv = r.get("review", {})
        pnl = r.get("pnl", 0)
        emoji = "📈" if pnl > 0 else "📉" if pnl < 0 else "➡️"
        lines.append(
            f"{emoji} <b>{r.get('symbol')} {r.get('direction')}</b>  "
            f"PnL={pnl:+.2f}  {r.get('signal')}  ({r.get('holding_minutes')}m)"
        )
        sq = rv.get("signal_quality_score", "?")
        et = rv.get("exit_timing_score", "?")
        lines.append(f"   진입품질 {sq}/100  청산타이밍 {et}/100")
        if rv.get("what_worked"):
            lines.append(f"   ✅ {rv['what_worked'][:120]}")
        if rv.get("what_failed"):
            lines.append(f"   ❌ {rv['what_failed'][:120]}")
        if rv.get("lesson"):
            lines.append(f"   💡 {rv['lesson'][:140]}")
        if rv.get("next_action"):
            lines.append(f"   ➡️ {rv['next_action'][:140]}")
        lines.append("")
    return "\n".join(lines).rstrip()
