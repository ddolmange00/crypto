"""IMP-097 디딤돌 — Ollama 기반 게이트 임계 조정 제안.

주인님 결정 (2026-05-24): 데드락 풀이 위해 임시 완화 + 운영 데이터 누적 →
Ollama 가 문제점 발견 시 임계 수정 아이디어 제시.

설계:
- 입력: 최근 N건 청산 trade(trade_logger.json) + 게이트 차단 통계(/tmp/cryptobot.log grep)
- LLM: qwen2.5:7b (self-consistency N=3) — 데이터 근거 강제 prompt
- 출력 JSON: [{gate_name, current_value, suggested_value, reasoning, confidence, evidence}, ...]
- 자동 적용 X — `/threshold_advice` 텔레그램 명령어로 수동 조회

§0-A 준수: 프롬프트에서 "데이터 근거 필수, 임의 숫자 박지 X" 명시. LLM 응답도
evidence 필드를 강제하여 근거 없는 제안 식별 가능.
"""
from __future__ import annotations

import json
import logging
import os
import re
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)

logger = logging.getLogger("crypto.engine.learn.ai_native.threshold_advisor")


def _llm_call(role, prompt, **kwargs):
    """LLM 호출 wrapper — 테스트에서 monkeypatch 가능."""
    from engine.learn.ai_native.llm_client import generate_json
    return generate_json(role, prompt, **kwargs)


_TRADE_LOG = Settings.trade_log_path  # 경로 SSOT (byte-id)
_BOT_LOG_DEFAULT = "/tmp/cryptobot.log"


def collect_trade_summary(n_recent: int = 50) -> dict[str, Any]:
    """최근 N건 청산 trade 통계 요약. trade_logger 의존 X (jsonl 직접 read)."""
    if not _TRADE_LOG.exists():
        return {"n_total": 0, "n_closed": 0}
    try:
        data = json.loads(_TRADE_LOG.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("[threshold_advisor] trade_log read fail: %s", exc)
        return {"n_total": 0, "n_closed": 0, "error": str(exc)}

    # IMP-305: reconstructor 병합 — partial+full 을 1포지션으로(이중집계 차단). pnl=net_pnl(fee반영).
    # 구버그: close(partial 포함)마다 pair → partial+full 2건 + final-leg-only pnl 로 통계 오도.
    from engine.learn.review.position_reconstructor import reconstruct_positions
    from engine.learn.review.ledger_venue import resolve_learning_venue, PROJECT_ENV_PATH
    positions = sorted(
        reconstruct_positions(data, venue=resolve_learning_venue(PROJECT_ENV_PATH)).positions,
        key=lambda p: p.close_ts or "",
    )[-n_recent:]
    pairs = [
        {"symbol": p.symbol, "direction": p.direction, "pnl": p.net_pnl,
         "signal": p.signal}
        for p in positions
    ]

    if not pairs:
        return {"n_total": len(data), "n_closed": len(positions), "n_paired": 0}

    wins = [p for p in pairs if p["pnl"] > 0]
    losses = [p for p in pairs if p["pnl"] <= 0]
    by_symbol: Counter = Counter()
    for p in pairs:
        by_symbol[p["symbol"]] += 1

    return {
        "n_total": len(data),
        "n_closed": len(positions),
        "n_paired": len(pairs),
        "win_rate": round(len(wins) / len(pairs) * 100, 1),
        "avg_win": round(sum(p["pnl"] for p in wins) / len(wins), 2) if wins else 0,
        "avg_loss": round(sum(p["pnl"] for p in losses) / len(losses), 2) if losses else 0,
        "total_pnl": round(sum(p["pnl"] for p in pairs), 2),
        "by_symbol": dict(by_symbol.most_common(10)),
    }


def collect_gate_stats(n_lines: int = 20000, log_path: Optional[str] = None) -> dict[str, int]:
    """봇 로그에서 게이트 차단 사유별 카운트."""
    path = log_path or os.environ.get("CRYPTO_LOG_FILE", _BOT_LOG_DEFAULT)
    if not os.path.exists(path):
        return {}
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            lines = fh.readlines()[-n_lines:]
    except OSError:
        return {}
    skip_re = re.compile(r"(?:SKIP|BLOCK)\s+[A-Z]+\s+(?:long|short)?\s*[—-]\s*([a-z_]+)[\s:=]")
    skip_re2 = re.compile(r"SKIP\s+[—-]\s+([a-z_]+)[\s:=]")
    counts: Counter = Counter()
    for line in lines:
        m = skip_re.search(line) or skip_re2.search(line)
        if m:
            counts[m.group(1)] += 1
    return dict(counts.most_common(10))


_PROMPT_TEMPLATE = """You are reviewing a crypto futures bot's gate thresholds.

CONTEXT — current gates & thresholds (env vars):
- CRYPTO_SMALL_ALT_VOL_MIN_RVOL = {rvol_min} (small-alt entry blocked if 20-bar RVOL below this)
- alt_gate major_alt score threshold = 70 (ETH/SOL/XRP entry blocked below this score)
- tier RSI/ADX ranges (BTC long: 45-68, BTC short: 32-55, Major long: 48-72, ...)

RECENT TRADE STATS (closed pairs from trade_log.json):
{trade_summary}

GATE BLOCK COUNTS (last {n_lines} log lines):
{gate_stats}

TASK:
Identify which thresholds (if any) appear too strict or too loose given the data.
Suggest adjustments ONLY when the data supports them. Cite the specific numbers from
the context above as evidence.

CRITICAL RULES:
- Do NOT suggest arbitrary numbers. Every suggested value must be justified by
  evidence (e.g., "small_alt_vol_gate blocks 87% of signals; current RVOL≥3.0x
  rejects samples down to 0.4x — propose 1.5x based on observed median 1.2x").
- If data is insufficient (e.g., n_paired < 10), say so and recommend "collect more data".
- Output strict JSON array. No markdown.

OUTPUT — strict JSON array of objects (empty array if no change recommended):
[
  {{
    "gate_name": "string (e.g., 'small_alt_vol_gate')",
    "env_var": "string (e.g., 'CRYPTO_SMALL_ALT_VOL_MIN_RVOL')",
    "current_value": "current value as string or number",
    "suggested_value": "proposed value with evidence-based justification",
    "reasoning": "1-2 sentence rationale tied to data above",
    "evidence": "specific numbers from context (block %, observed range, win_rate, etc.)",
    "confidence": "float 0.0~1.0"
  }}
]"""


def build_prompt(trade_summary: dict, gate_stats: dict, n_lines: int = 20000) -> str:
    """LLM 입력 prompt 구성."""
    rvol_min = os.environ.get("CRYPTO_SMALL_ALT_VOL_MIN_RVOL", "3.0")
    return _PROMPT_TEMPLATE.format(
        rvol_min=rvol_min,
        trade_summary=json.dumps(trade_summary, indent=2, ensure_ascii=False),
        gate_stats=json.dumps(gate_stats, indent=2, ensure_ascii=False),
        n_lines=n_lines,
    )


def generate_advice(
    n_recent_trades: int = 50,
    n_log_lines: int = 20000,
    *,
    log_path: Optional[str] = None,
) -> dict[str, Any]:
    """전체 파이프라인 — 데이터 수집 → LLM 호출 → 파싱.

    Returns:
        {"ok": bool, "suggestions": list, "trade_summary": dict, "gate_stats": dict,
         "model": str, "latency_ms": float, "error": str?}
    """
    from engine.learn.ai_native.llm_client import ModelRole

    trade_summary = collect_trade_summary(n_recent_trades)
    gate_stats = collect_gate_stats(n_log_lines, log_path)
    prompt = build_prompt(trade_summary, gate_stats, n_log_lines)

    parsed, meta = _llm_call(
        ModelRole.SCENARIO,           # SCENARIO 모델(qwen2.5:7b) 재사용
        prompt,
        timeout_s=60.0,
        num_predict=2048,
        temperature=0.3,
    )
    if parsed is None:
        return {
            "ok": False,
            "error": meta.get("fallback_reason", "llm_call_fail"),
            "model": meta.get("model"),
            "latency_ms": meta.get("latency_ms"),
            "trade_summary": trade_summary,
            "gate_stats": gate_stats,
        }
    # JSON 모드는 dict 반환 — Ollama format=json 은 array 도 dict로 감쌀 수 있음
    suggestions: list = []
    if isinstance(parsed, dict):
        for k in ("suggestions", "result", "advice", "items"):
            if isinstance(parsed.get(k), list):
                suggestions = parsed[k]
                break
        else:
            # dict 자체가 단일 제안 가능성
            if "gate_name" in parsed:
                suggestions = [parsed]
    elif isinstance(parsed, list):
        suggestions = parsed

    # IMP-095 (2026-05-24): suggestions 자동 backtest_queue enqueue.
    # env CRYPTO_AUTO_ENQUEUE_SUGGESTIONS=1 일 때만 (default OFF — 사람 검토 보장).
    enqueued_ids: list[str] = []
    if os.environ.get("CRYPTO_AUTO_ENQUEUE_SUGGESTIONS", "0") in ("1", "true", "yes"):
        try:
            from engine.learn.review.backtest_queue import enqueue_batch
            enqueued_ids = enqueue_batch(suggestions, source="threshold_advisor")
        except Exception as exc:  # noqa: BLE001
            logger.warning("[threshold_advisor] auto-enqueue fail: %s", exc)

    return {
        "ok": True,
        "suggestions": suggestions,
        "trade_summary": trade_summary,
        "gate_stats": gate_stats,
        "model": meta.get("model"),
        "latency_ms": meta.get("latency_ms"),
        "enqueued_ids": enqueued_ids,
    }


def format_for_telegram(result: dict[str, Any]) -> str:
    """LLM 결과 → 텔레그램 메시지."""
    if not result.get("ok"):
        return f"⚠️ threshold_advisor 실패: {result.get('error')}"

    lines = ["🧠 <b>Threshold Advisor (Ollama)</b>"]
    ts = result.get("trade_summary", {})
    gs = result.get("gate_stats", {})
    lines.append(
        f"• 데이터: trades closed={ts.get('n_closed', 0)} "
        f"paired={ts.get('n_paired', 0)} WR={ts.get('win_rate', '-')}%"
    )
    lines.append(
        f"• 게이트 차단 top: {list(gs.keys())[:3]}"
    )
    lines.append(
        f"• LLM: {result.get('model')} ({result.get('latency_ms', 0):.0f}ms)"
    )

    suggestions = result.get("suggestions") or []
    if not suggestions:
        lines.append("\n📝 변경 제안 없음 — 현재 임계 합리적이거나 데이터 부족")
        return "\n".join(lines)

    lines.append(f"\n<b>📋 변경 제안 ({len(suggestions)}건)</b>")
    for i, s in enumerate(suggestions, 1):
        if not isinstance(s, dict):
            continue
        gate = s.get("gate_name", "?")
        env_var = s.get("env_var", "?")
        cur = s.get("current_value", "?")
        sug = s.get("suggested_value", "?")
        conf = s.get("confidence", "?")
        reason = (s.get("reasoning") or "")[:200]
        evidence = (s.get("evidence") or "")[:200]
        lines.append(f"\n{i}. <b>{gate}</b>")
        lines.append(f"   env: <code>{env_var}</code>")
        lines.append(f"   {cur} → <b>{sug}</b>  (conf={conf})")
        if reason:
            lines.append(f"   💬 {reason}")
        if evidence:
            lines.append(f"   📊 {evidence}")

    lines.append(
        "\n<i>💡 자동 적용 X — 주인님 검토 후 .env 직접 수정 (§0-A)</i>"
    )
    return "\n".join(lines)
