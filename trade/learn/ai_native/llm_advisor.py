"""
engine/llm_advisor.py — Ollama LLM Advisor SSOT for CRYPTO_PROJECT (2026-05-23)
================================================================================

목적:
- 코인 단타/스캘핑 + 알트 framework 의 "마지막 sanity check" 어드바이저.
- 로컬 Ollama HTTP API (localhost:11434) — model default ``qwen2.5:3b``
  (단타 latency 부담 ↓ vs qwen2.5:7b 사용 stockbot ssot).
- broker 발주 직접 차단 X — pure advisory + jsonl 학습 자산.

핵심 API (5종):
    ask_entry_sanity_check(symbol, signal_meta, market_meta) -> LLMVerdict
    ask_exit_sanity_check(symbol, exit_reason, position_meta, market_meta) -> LLMVerdict
    classify_news_sentiment(news_text) -> dict       # 알트 #15
    classify_theme(news_texts) -> dict               # 알트 #7
    interpret_microstructure(funding, oi_delta, lsr, liquidation_recent) -> dict
                                                     # 알트 #3+#4

정책:
- LLM 실패 / 비활성 시 graceful fallback (approve=True, fallback=True, reason=...)
  → 단타 진입 / 청산 path 차단 절대 X.
- 호출 sync (urlopen). 호출자가 fire-and-forget (thread) 로 wrap.
- 365d retention jsonl prune (counter 기반, atomic rename).

학술 / Schema:
- Ollama API: POST /api/generate {model, prompt, stream:false, options:{...}}
  → response: {"response": "...", "done": true, ...}
"""
from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.error import URLError
from urllib.request import Request, urlopen

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)

logger = logging.getLogger("crypto.engine.llm_advisor")

# ── 환경 변수 ────────────────────────────────────────────────────────────────
_OLLAMA_HOST = os.environ.get("CRYPTO_LLM_OLLAMA_URL", "http://localhost:11434")
_OLLAMA_MODEL = os.environ.get("CRYPTO_LLM_MODEL", "qwen2.5:3b")
_OLLAMA_TIMEOUT_S = float(os.environ.get("CRYPTO_LLM_TIMEOUT_SEC", "30"))
_LLM_ENABLED = os.environ.get("CRYPTO_LLM_ENABLED", "1") not in ("0", "false", "False", "")
_LLM_LOG_PATH = Path(
    os.environ.get(
        "CRYPTO_LLM_LOG_PATH",
        str(Settings.llm_advice_log_path),  # 경로 SSOT (byte-id)
    )
)

# ── retention ────────────────────────────────────────────────────────────────
_LOG_RETENTION_DAYS = int(os.environ.get("CRYPTO_LLM_LOG_RETENTION_DAYS", "365"))
_LOG_PRUNE_INTERVAL = int(os.environ.get("CRYPTO_LLM_LOG_PRUNE_INTERVAL", "100"))
_log_call_counter = 0
_log_prune_lock = threading.Lock()


@dataclass
class LLMVerdict:
    approve: bool
    confidence: float            # 0.0 ~ 1.0
    reason: str                  # 짧은 사유
    raw_response: str = ""       # 원본 LLM 출력 (디버깅)
    latency_ms: float = 0.0
    model: str = ""
    fallback: bool = False       # LLM 실패로 fallback 적용 여부


# ── 내부 Ollama 호출 ─────────────────────────────────────────────────────────

def _ollama_generate(
    prompt: str,
    model: Optional[str] = None,
    timeout_s: Optional[float] = None,
    num_predict: int = 200,
    temperature: float = 0.2,
) -> Optional[str]:
    """Ollama ``/api/generate`` 호출. 실패 시 None.

    Args:
        prompt:      LLM 입력
        model:       모델명 (default: env CRYPTO_LLM_MODEL)
        timeout_s:   응답 timeout (default: env CRYPTO_LLM_TIMEOUT_SEC)
        num_predict: 응답 길이 cap
        temperature: 보수성 (낮을수록 결정적)

    Returns:
        텍스트 응답. 실패 시 None.
    """
    url = f"{_OLLAMA_HOST}/api/generate"
    body = json.dumps(
        {
            "model": model or _OLLAMA_MODEL,
            "prompt": prompt,
            "stream": False,
            "options": {
                "temperature": float(temperature),
                "num_predict": int(num_predict),
            },
        }
    ).encode("utf-8")
    req = Request(url, data=body, headers={"Content-Type": "application/json"})
    try:
        with urlopen(req, timeout=(timeout_s or _OLLAMA_TIMEOUT_S)) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return data.get("response", "")
    except (URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
        logger.warning("[llm_advisor] Ollama call fail: %s", exc)
        return None


def _prune_old_log_entries(path: Path, retention_days: int) -> int:
    """jsonl 파일에서 ``retention_days`` 초과 라인 제거 (atomic write).

    동작:
        - tmp 파일에 valid 라인만 write → ``os.replace()`` atomic rename.
        - 도중 크래시 안전 (원본 유지).
        - ts 필드 없거나 파싱 실패 라인은 보존 (안전 default).

    Returns:
        제거된 라인 수. 실패 시 0.
    """
    if not path.exists():
        return 0
    tmp_path: Optional[Path] = None
    try:
        cutoff = time.time() - retention_days * 86400.0
        kept = 0
        pruned = 0
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(path.parent),
            prefix=path.name + ".tmp.",
            delete=False,
        ) as tmp:
            tmp_path = Path(tmp.name)
            with path.open("r", encoding="utf-8") as src:
                for line in src:
                    line_stripped = line.rstrip("\n")
                    if not line_stripped:
                        continue
                    try:
                        row = json.loads(line_stripped)
                        ts = float(row.get("ts", 0.0))
                        if ts > 0 and ts < cutoff:
                            pruned += 1
                            continue
                    except (ValueError, json.JSONDecodeError):
                        pass
                    tmp.write(line_stripped + "\n")
                    kept += 1
        os.replace(str(tmp_path), str(path))
        if pruned > 0:
            logger.info(
                "[llm_advisor] retention prune: kept=%d pruned=%d cutoff=%dd",
                kept, pruned, retention_days,
            )
        return pruned
    except Exception as exc:  # noqa: BLE001
        logger.warning("[llm_advisor] retention prune fail: %s", exc)
        try:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink()
        except Exception:  # noqa: BLE001
            pass
        return 0


def _log_verdict(
    context: str,
    symbol: str,
    verdict: LLMVerdict,
    input_summary: Dict[str, Any],
) -> None:
    """모든 LLM 판단을 jsonl 영속 저장. 매 ``_LOG_PRUNE_INTERVAL`` 호출마다 prune."""
    global _log_call_counter
    try:
        _LLM_LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        row = {
            "ts": time.time(),
            "context": context,
            "symbol": symbol,
            "input": input_summary,
            "verdict": asdict(verdict),
        }
        with _LLM_LOG_PATH.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
    except Exception as exc:  # noqa: BLE001
        logger.debug("[llm_advisor] log fail: %s", exc)

    try:
        with _log_prune_lock:
            _log_call_counter += 1
            should_prune = (_log_call_counter % max(1, _LOG_PRUNE_INTERVAL) == 0)
        if should_prune and _LOG_RETENTION_DAYS > 0:
            _prune_old_log_entries(_LLM_LOG_PATH, _LOG_RETENTION_DAYS)
    except Exception as exc:  # noqa: BLE001
        logger.debug("[llm_advisor] prune trigger fail: %s", exc)


def _parse_verdict_text(text: str) -> Tuple[bool, float, str]:
    """LLM 응답 → (approve, confidence, reason).

    기대 양식:
        VERDICT: APPROVE|REJECT
        CONFIDENCE: 0.0~1.0
        REASON: <한 줄 이유>

    파싱 실패 시 보수적으로 (True, 0.5, "parse_fail").
    """
    approve = True
    confidence = 0.5
    reason = "parse_fail"
    try:
        for line in (text or "").splitlines():
            line = line.strip()
            up = line.upper()
            if up.startswith("VERDICT:"):
                val = line.split(":", 1)[1].strip().upper()
                approve = val.startswith("APPROVE")
            elif up.startswith("CONFIDENCE:"):
                try:
                    confidence = float(line.split(":", 1)[1].strip())
                    confidence = max(0.0, min(1.0, confidence))
                except (ValueError, IndexError):
                    pass
            elif up.startswith("REASON:"):
                reason = line.split(":", 1)[1].strip()[:200]
    except Exception:  # noqa: BLE001
        pass
    return approve, confidence, reason


def _parse_label_block(text: str, valid_labels: List[str]) -> Tuple[str, float, str]:
    """일반 분류 응답 파싱.

    기대 양식:
        LABEL: <one of valid_labels>
        CONFIDENCE: 0.0~1.0
        REASON: <한 줄>

    Returns:
        (label, confidence, reason). 매치 실패 시 ("기타"/"중립" 등 안전 default).
    """
    safe_default = valid_labels[-1] if valid_labels else "unknown"
    label = safe_default
    confidence = 0.5
    reason = "parse_fail"
    try:
        for line in (text or "").splitlines():
            line = line.strip()
            up = line.upper()
            if up.startswith("LABEL:"):
                raw = line.split(":", 1)[1].strip()
                # 정확 매치 (대소문자 무시 + valid_labels 우선)
                matched = None
                for cand in valid_labels:
                    if cand.lower() == raw.lower():
                        matched = cand
                        break
                if matched is None:
                    # 부분 포함 매치
                    for cand in valid_labels:
                        if cand.lower() in raw.lower():
                            matched = cand
                            break
                if matched is not None:
                    label = matched
            elif up.startswith("CONFIDENCE:"):
                try:
                    confidence = float(line.split(":", 1)[1].strip())
                    confidence = max(0.0, min(1.0, confidence))
                except (ValueError, IndexError):
                    pass
            elif up.startswith("REASON:"):
                reason = line.split(":", 1)[1].strip()[:200]
    except Exception:  # noqa: BLE001
        pass
    return label, confidence, reason


# ── Public API ──────────────────────────────────────────────────────────────

def ask_entry_sanity_check(
    symbol: str,
    signal_meta: Dict[str, Any],
    market_meta: Optional[Dict[str, Any]] = None,
) -> LLMVerdict:
    """진입 직후 LLM sanity check (fire-and-forget 가정).

    Args:
        symbol:       코인 심볼 (예: "BTCUSDT")
        signal_meta:  {side, entry_price, stop_loss, take_profit_1, take_profit_2,
                       grade, trade_style, engine_name, analysis_score, leverage,
                       rr_ratio} — 미주입 키는 "?" 처리.
        market_meta:  {regime, funding, oi_delta, fear_greed, btc_dominance} — 선택.

    Returns:
        LLMVerdict — caller 가 approve 확인 후 사후 검토. 진입 path 차단 X.

    정책:
    - ``CRYPTO_LLM_ENABLED=0`` 시 즉시 fallback approve.
    - Ollama 실패 시 fallback=True approve=True.
    """
    if not _LLM_ENABLED:
        return LLMVerdict(
            approve=True, confidence=1.0, reason="llm_disabled",
            fallback=True, model="(disabled)",
        )

    market_meta = market_meta or {}
    t0 = time.time()

    side = signal_meta.get("side", "?")
    entry = signal_meta.get("entry_price", "?")
    sl = signal_meta.get("stop_loss", "?")
    tp1 = signal_meta.get("take_profit_1", "?")
    tp2 = signal_meta.get("take_profit_2", "?")
    grade = signal_meta.get("grade", "?")
    style = signal_meta.get("trade_style", "?")
    engine = signal_meta.get("engine_name", "?")
    score = signal_meta.get("analysis_score", "?")
    lev = signal_meta.get("leverage", "?")
    rr = signal_meta.get("rr_ratio", "?")

    regime = market_meta.get("regime", "unknown")
    funding = market_meta.get("funding", "?")
    oi_delta = market_meta.get("oi_delta", "?")
    fng = market_meta.get("fear_greed", "?")
    btc_dom = market_meta.get("btc_dominance", "?")

    prompt = (
        "You are a final safety-check advisor for a CRYPTO perpetual-futures "
        "auto-trading system (scalp + swing). Review the following entry signal "
        "and judge whether it is safe to enter.\n\n"
        f"Symbol: {symbol}\n"
        f"Side: {side}\n"
        f"Entry: {entry}  Stop: {sl}  TP1: {tp1}  TP2: {tp2}\n"
        f"Grade: {grade}  Style: {style}  Engine: {engine}\n"
        f"Score: {score}  Leverage: {lev}x  R:R: {rr}\n\n"
        f"Market regime: {regime}\n"
        f"Funding: {funding}  OI Δ: {oi_delta}  F&G: {fng}  BTC.D: {btc_dom}\n\n"
        "Consider: funding-rate skew, OI / liquidity context, recent liquidation "
        "cascade risk, and whether R:R justifies the leverage.\n\n"
        "Reply ONLY in this exact format:\n"
        "VERDICT: APPROVE or REJECT\n"
        "CONFIDENCE: 0.0 to 1.0\n"
        "REASON: one-line rationale (max 80 chars)\n"
    )

    raw = _ollama_generate(prompt)
    latency = (time.time() - t0) * 1000.0

    if raw is None:
        verdict = LLMVerdict(
            approve=True, confidence=0.5, reason="llm_unavailable",
            latency_ms=latency, model=_OLLAMA_MODEL, fallback=True,
        )
    else:
        approve, conf, reason = _parse_verdict_text(raw)
        verdict = LLMVerdict(
            approve=approve, confidence=conf, reason=reason,
            raw_response=raw[:500], latency_ms=latency,
            model=_OLLAMA_MODEL, fallback=False,
        )

    _log_verdict(
        context="entry_sanity",
        symbol=symbol,
        verdict=verdict,
        input_summary={
            "side": side, "grade": grade, "style": style,
            "engine": engine, "score": score, "leverage": lev, "rr": rr,
            "regime": regime,
        },
    )
    return verdict


def ask_exit_sanity_check(
    symbol: str,
    exit_reason: str,
    position_meta: Dict[str, Any],
    market_meta: Optional[Dict[str, Any]] = None,
) -> LLMVerdict:
    """청산 직전(또는 직후) LLM sanity check.

    Args:
        symbol:       심볼
        exit_reason:  HARD_SL_HIT / TP1_HIT / TP2_HIT / TIME_STOP / TRAILING_SL / 등
        position_meta:{side, entry_price, current_price, avg_cost, pnl_pct,
                       stop_loss, take_profit_1, take_profit_2, hold_minutes,
                       trade_style, leverage}
        market_meta:  선택 — {regime, funding, ...}

    Returns:
        LLMVerdict — approve=True 면 청산 PROCEED, approve=False 면 HOLD 권고.
        실패/타임아웃 시 approve=True (PROCEED 유지) + fallback=True.

    정책:
    - 청산 path 절대 차단 X — 본 함수 호출 자체가 hint 만 제공.
    - position_monitor 가 호출 시 verdict.approve=False + non-fallback +
      ``CRYPTO_LLM_EXIT_SANITY_ENABLED=1`` 조합 일 때만 1 cycle 지연 처리.
    """
    if not _LLM_ENABLED:
        return LLMVerdict(
            approve=True, confidence=1.0, reason="llm_disabled",
            fallback=True, model="(disabled)",
        )

    market_meta = market_meta or {}
    t0 = time.time()

    side = position_meta.get("side", "?")
    entry = position_meta.get("entry_price", position_meta.get("avg_cost", "?"))
    current = position_meta.get("current_price", "?")
    pnl_pct = position_meta.get("pnl_pct", 0.0)
    try:
        pnl_str = f"{float(pnl_pct) * 100:+.2f}%"
    except (TypeError, ValueError):
        pnl_str = "?"
    sl = position_meta.get("stop_loss", "?")
    tp1 = position_meta.get("take_profit_1", "?")
    tp2 = position_meta.get("take_profit_2", "?")
    hold = position_meta.get("hold_minutes", "?")
    style = position_meta.get("trade_style", "?")
    lev = position_meta.get("leverage", "?")
    regime = market_meta.get("regime", "unknown")

    prompt = (
        "You are an exit safety-check advisor for a CRYPTO perpetual-futures "
        "auto-trading system. Decide whether the proposed exit is appropriate "
        "or premature.\n\n"
        f"Symbol: {symbol}  Side: {side}\n"
        f"Exit reason: {exit_reason}  Style: {style}  Leverage: {lev}x\n"
        f"Entry: {entry}  Current: {current}  P&L: {pnl_str}\n"
        f"SL: {sl}  TP1: {tp1}  TP2: {tp2}  Hold: {hold}min\n"
        f"Market regime: {regime}\n\n"
        "If REJECT, the system will delay exit by ONE cycle (~5min) and re-check. "
        "You must cite an academic / risk-management reason in the REASON line if "
        "you say REJECT.\n\n"
        "Reply ONLY in this exact format:\n"
        "VERDICT: APPROVE or REJECT\n"
        "  (APPROVE = exit appropriate, REJECT = hold recommended / premature)\n"
        "CONFIDENCE: 0.0 to 1.0\n"
        "REASON: one-line rationale (max 80 chars)\n"
    )

    raw = _ollama_generate(prompt)
    latency = (time.time() - t0) * 1000.0

    if raw is None:
        verdict = LLMVerdict(
            approve=True, confidence=0.5, reason="llm_unavailable",
            latency_ms=latency, model=_OLLAMA_MODEL, fallback=True,
        )
    else:
        approve, conf, reason = _parse_verdict_text(raw)
        verdict = LLMVerdict(
            approve=approve, confidence=conf, reason=reason,
            raw_response=raw[:500], latency_ms=latency,
            model=_OLLAMA_MODEL, fallback=False,
        )

    _log_verdict(
        context="exit_sanity",
        symbol=symbol,
        verdict=verdict,
        input_summary={
            "exit_reason": exit_reason, "side": side, "style": style,
            "pnl_pct": pnl_pct, "hold_minutes": hold,
        },
    )
    return verdict


# ── 알트 framework 분류 (알트 sub-agent 가 추후 wire-in) ─────────────────────

_NEWS_LABELS = ["호재", "악재", "중립"]
_THEME_LABELS = ["AI", "RWA", "L2", "L1", "메인", "밈", "기타"]


def classify_news_sentiment(news_text: str) -> Dict[str, Any]:
    """알트 #15 — 뉴스/상장/루머 호재악재 분류.

    Args:
        news_text: 뉴스/공시/소셜 텍스트 (최대 2000자 권장).

    Returns:
        ``{"label": "호재"|"악재"|"중립", "confidence": 0.0~1.0,
           "reason": str, "fallback": bool, "raw": str, "model": str,
           "latency_ms": float}``

    정책:
    - LLM 실패 시 ``{"label": "중립", "fallback": True, ...}``.
    """
    if not _LLM_ENABLED:
        return {
            "label": "중립", "confidence": 1.0, "reason": "llm_disabled",
            "fallback": True, "raw": "", "model": "(disabled)", "latency_ms": 0.0,
        }
    text = (news_text or "").strip()
    if not text:
        return {
            "label": "중립", "confidence": 1.0, "reason": "empty_input",
            "fallback": True, "raw": "", "model": _OLLAMA_MODEL, "latency_ms": 0.0,
        }
    snippet = text[:2000]
    t0 = time.time()
    prompt = (
        "당신은 코인 시장 뉴스 분류 어시스턴트입니다. 다음 텍스트를 "
        "'호재' / '악재' / '중립' 중 하나로 분류하세요.\n\n"
        "분류 기준:\n"
        "- 호재: 상장 / 파트너십 / 기술 업그레이드 / 큰 매수세 / 호의적 규제\n"
        "- 악재: 상장폐지 / 해킹 / 규제 강화 / 청산 / 대량 매도 / 부정 루머\n"
        "- 중립: 일반 뉴스 / 분석 / 시황 / 모호함\n\n"
        f"텍스트:\n```\n{snippet}\n```\n\n"
        "다음 양식으로만 답하세요:\n"
        "LABEL: 호재 또는 악재 또는 중립\n"
        "CONFIDENCE: 0.0~1.0\n"
        "REASON: 한 줄 사유 (60자 이내)\n"
    )
    raw = _ollama_generate(prompt)
    latency = (time.time() - t0) * 1000.0
    if raw is None:
        out = {
            "label": "중립", "confidence": 0.5, "reason": "llm_unavailable",
            "fallback": True, "raw": "", "model": _OLLAMA_MODEL,
            "latency_ms": latency,
        }
    else:
        label, conf, reason = _parse_label_block(raw, _NEWS_LABELS)
        out = {
            "label": label, "confidence": conf, "reason": reason,
            "fallback": False, "raw": raw[:500], "model": _OLLAMA_MODEL,
            "latency_ms": latency,
        }
    # jsonl 로깅
    _log_verdict(
        context="news_sentiment",
        symbol="-",
        verdict=LLMVerdict(
            approve=(out["label"] != "악재"),
            confidence=out["confidence"],
            reason=out["reason"],
            raw_response=out["raw"],
            latency_ms=out["latency_ms"],
            model=out["model"],
            fallback=out["fallback"],
        ),
        input_summary={"text_len": len(text), "label": out["label"]},
    )
    return out


def classify_theme(news_texts: List[str]) -> Dict[str, Any]:
    """알트 #7 — 테마 회전 분류 (AI / RWA / L2 / L1 / 메인 / 밈 / 기타).

    Args:
        news_texts: 뉴스/소셜 텍스트 리스트. 합쳐서 최대 ~3000자.

    Returns:
        ``{"theme": str, "confidence": 0.0~1.0, "reason": str, "fallback": bool,
           "raw": str, "model": str, "latency_ms": float}``
    """
    if not _LLM_ENABLED:
        return {
            "theme": "기타", "confidence": 1.0, "reason": "llm_disabled",
            "fallback": True, "raw": "", "model": "(disabled)", "latency_ms": 0.0,
        }
    if not news_texts:
        return {
            "theme": "기타", "confidence": 1.0, "reason": "empty_input",
            "fallback": True, "raw": "", "model": _OLLAMA_MODEL, "latency_ms": 0.0,
        }
    joined = "\n---\n".join(str(t or "") for t in news_texts)
    snippet = joined[:3000]
    t0 = time.time()
    prompt = (
        "당신은 코인 시장 테마 분류 어시스턴트입니다. 다음 뉴스/소셜 글들을 "
        "보고 현재 가장 강한 테마 한 가지를 고르세요.\n\n"
        "테마 후보:\n"
        "- AI: AI 토큰 / GPU / 머신러닝 관련 (FET, RNDR, TAO 등)\n"
        "- RWA: 실물자산 토큰화 (ONDO, POLYX, MKR 등)\n"
        "- L2: 이더리움 L2 (ARB, OP, MATIC 등)\n"
        "- L1: 비이더 메인넷 (SOL, AVAX, ATOM 등)\n"
        "- 메인: BTC / ETH 본진\n"
        "- 밈: 밈코인 (DOGE, SHIB, PEPE, WIF 등)\n"
        "- 기타: 위 어디에도 속하지 않거나 혼재\n\n"
        f"텍스트:\n```\n{snippet}\n```\n\n"
        "다음 양식으로만 답하세요:\n"
        "LABEL: AI 또는 RWA 또는 L2 또는 L1 또는 메인 또는 밈 또는 기타\n"
        "CONFIDENCE: 0.0~1.0\n"
        "REASON: 한 줄 사유 (60자 이내)\n"
    )
    raw = _ollama_generate(prompt)
    latency = (time.time() - t0) * 1000.0
    if raw is None:
        out = {
            "theme": "기타", "confidence": 0.5, "reason": "llm_unavailable",
            "fallback": True, "raw": "", "model": _OLLAMA_MODEL,
            "latency_ms": latency,
        }
    else:
        label, conf, reason = _parse_label_block(raw, _THEME_LABELS)
        out = {
            "theme": label, "confidence": conf, "reason": reason,
            "fallback": False, "raw": raw[:500], "model": _OLLAMA_MODEL,
            "latency_ms": latency,
        }
    _log_verdict(
        context="theme_classify",
        symbol="-",
        verdict=LLMVerdict(
            approve=True, confidence=out["confidence"], reason=out["reason"],
            raw_response=out["raw"], latency_ms=out["latency_ms"],
            model=out["model"], fallback=out["fallback"],
        ),
        input_summary={
            "n_texts": len(news_texts), "joined_len": len(joined),
            "theme": out["theme"],
        },
    )
    return out


def interpret_microstructure(
    funding: Optional[float],
    oi_delta: Optional[float],
    lsr: Optional[float],
    liquidation_recent: Optional[float],
    symbol: str = "-",
) -> Dict[str, Any]:
    """알트 #3+#4 — 펀딩/OI/LSR/청산 미시구조 이상 패턴 해석.

    Args:
        funding:            현재 펀딩 비율 (예: 0.0008 = 0.08%/8h)
        oi_delta:           1h OI 변화율 (예: 0.05 = +5%)
        lsr:                long/short ratio (예: 1.2 = long heavy)
        liquidation_recent: 최근 1h 청산 USD (대략치)
        symbol:             선택 — 로깅용

    Returns:
        ``{"verdict": "BULLISH"|"BEARISH"|"NEUTRAL"|"CAUTION",
           "confidence": 0.0~1.0, "reason": str, "fallback": bool,
           "raw": str, "model": str, "latency_ms": float}``
    """
    if not _LLM_ENABLED:
        return {
            "verdict": "NEUTRAL", "confidence": 1.0, "reason": "llm_disabled",
            "fallback": True, "raw": "", "model": "(disabled)", "latency_ms": 0.0,
        }

    def _fmt(v: Any, default: str = "?") -> str:
        if v is None:
            return default
        try:
            return f"{float(v):.6g}"
        except (TypeError, ValueError):
            return default

    t0 = time.time()
    prompt = (
        "You are a crypto perpetual-futures microstructure analyst. Given the "
        "following data, classify the SHORT-TERM bias and call out any anomalies.\n\n"
        f"Symbol: {symbol}\n"
        f"Funding rate: {_fmt(funding)} (per 8h, positive = longs pay shorts)\n"
        f"OI delta (1h): {_fmt(oi_delta)} (fractional, e.g. 0.05 = +5%)\n"
        f"Long/Short ratio: {_fmt(lsr)} (>1 = long heavy)\n"
        f"Liquidation last 1h (USD): {_fmt(liquidation_recent)}\n\n"
        "Heuristics to weigh:\n"
        "- Extreme positive funding + long-heavy LSR + rising OI = squeeze risk (CAUTION/BEARISH).\n"
        "- Negative funding + short-heavy LSR + rising OI = potential short-squeeze (BULLISH).\n"
        "- Sharp OI drop + heavy liquidation = post-flush mean-reversion candidate.\n\n"
        "Reply ONLY in this exact format:\n"
        "LABEL: BULLISH or BEARISH or NEUTRAL or CAUTION\n"
        "CONFIDENCE: 0.0 to 1.0\n"
        "REASON: one-line rationale (max 80 chars)\n"
    )
    raw = _ollama_generate(prompt)
    latency = (time.time() - t0) * 1000.0
    valid = ["BULLISH", "BEARISH", "CAUTION", "NEUTRAL"]
    if raw is None:
        out = {
            "verdict": "NEUTRAL", "confidence": 0.5, "reason": "llm_unavailable",
            "fallback": True, "raw": "", "model": _OLLAMA_MODEL,
            "latency_ms": latency,
        }
    else:
        label, conf, reason = _parse_label_block(raw, valid)
        out = {
            "verdict": label, "confidence": conf, "reason": reason,
            "fallback": False, "raw": raw[:500], "model": _OLLAMA_MODEL,
            "latency_ms": latency,
        }
    _log_verdict(
        context="microstructure",
        symbol=symbol,
        verdict=LLMVerdict(
            approve=(out["verdict"] != "BEARISH"),
            confidence=out["confidence"],
            reason=out["reason"],
            raw_response=out["raw"],
            latency_ms=out["latency_ms"],
            model=out["model"],
            fallback=out["fallback"],
        ),
        input_summary={
            "funding": funding, "oi_delta": oi_delta, "lsr": lsr,
            "liquidation_recent": liquidation_recent,
            "verdict": out["verdict"],
        },
    )
    return out


def is_llm_available() -> bool:
    """Ollama 서비스 헬스 체크 (빠른 ping, 2s timeout)."""
    try:
        req = Request(f"{_OLLAMA_HOST}/api/version")
        with urlopen(req, timeout=2.0) as resp:
            return resp.status == 200
    except Exception:  # noqa: BLE001
        return False


__all__ = [
    "LLMVerdict",
    "ask_entry_sanity_check",
    "ask_exit_sanity_check",
    "classify_news_sentiment",
    "classify_theme",
    "interpret_microstructure",
    "is_llm_available",
]
