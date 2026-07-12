"""Bounded LLM entry parameter policy for binance_virtual testnet.

The LLM may suggest entry SL/TP shape, but it never submits orders and it
cannot exceed deterministic clamps. On any failure, the original signal is
returned unchanged.
"""
from __future__ import annotations

import dataclasses
import json
import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D)
from trade.learn.ai_native.llm_client import ModelRole, gbnf_schema_enabled, generate_json
from trade.observe.analysis.technical import wilder_atr
from trade.infra.common.time_utils import iso_now_kst

logger = logging.getLogger("crypto.engine.learn.ai_native.entry_parameter_policy")

_FALSE_VALUES = {"", "0", "false", "False", "no", "off"}

# REALTIME_A entry-param LLM 재호출 throttle. persistent 후보(QUEUE_PULLBACK 미체결 등)가
# 매 스캔(~30s) 동일 (symbol,side)로 LLM 을 재호출 → Gemini 일일쿼터 소진(실측 주범: XRP
# 324콜/4h, 총 864콜→체결 ~3). (symbol,side) 쿨다운으로 윈도우 내 재호출 skip. 실패호출도
# 쿨다운(다운된 LLM 30s 재시도 차단). 안전게이트(risk/kill/duplicate)는 불변 — 단
# outcome-neutral 은 아님(Codex S2): 쿨다운 윈도우 동안 same (symbol,side) 진입은 LLM-refined
# SL/TP 대신 엔진/floor baseline SL/TP 로 degrade(=AI refinement coverage 감소, 안전 regression 아님).
_entry_param_cooldown_lock = threading.Lock()
_last_entry_param_call_ts: dict[tuple[str, str], float] = {}
_REQUIRED_KEYS = (
    "apply",
    "confidence",
    "sl_atr_mult",
    "tp1_r",
    "tp2_r",
    "horizon_min",
)

# P3 (2026-06-12) GBNF schema-constrained decoding 용 JSON Schema.
# 라이브 qwen2.5:3b 이 ``format='json'`` 에서 요청 안 한 verbose 'reasoning' 키를 먼저 발행해
# num_predict(160) 예산을 소진 → 마지막 'confidence' 키가 truncate(missing confidence 92%, 실측).
# schema 로 (a) required 6키 강제 (b) ``additionalProperties:false`` 로 군더더기 키(reasoning 등)
# 차단 → 디코딩 단계에서 정확히 6키만 발행(키 누락·truncation 구조적 제거). type 만 강제하고 수치
# 범위(confidence 0~1, sl/tp 범위)는 schema 가 아닌 기존 post-hoc clamp(_confidence_value/_clamp/
# _levels_from_multiples)가 담당(GBNF 는 임의 numeric range 미강제 — 안전은 clamp 가 SSOT).
# required 는 _REQUIRED_KEYS 에서 파생(중복 SSOT 제거, GPT 구조감사).
_SCHEMA_TYPE_BY_KEY: dict[str, str] = {
    "apply": "boolean",
    "confidence": "number",
    "sl_atr_mult": "number",
    "tp1_r": "number",
    "tp2_r": "number",
    "horizon_min": "integer",
}


def _entry_schema() -> dict[str, Any]:
    """진입 파라미터 응답 JSON Schema (required = _REQUIRED_KEYS 파생)."""
    return {
        "type": "object",
        "properties": {k: {"type": _SCHEMA_TYPE_BY_KEY[k]} for k in _REQUIRED_KEYS},
        "required": list(_REQUIRED_KEYS),
        "additionalProperties": False,
    }


def _env_bool(name: str, default: bool) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip() not in _FALSE_VALUES


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def is_enabled(*, mode: Optional[str]) -> bool:
    """Only activate for approved non-real-money runtimes (binance_virtual / paper).

    IMP-353: paper(메인넷-가격) 도 binance_virtual 과 동일한 비실거래 검증 venue 이므로
    동일 전략 geometry 를 보존한다(전환 시 LLM entry-parameter 조정 동작 일치). 실거래 mode 만 차단."""
    if str(mode or "").lower() not in ("binance_virtual", "paper"):
        return False
    return _env_bool("CRYPTO_AINC_ENTRY_PARAMS_ENABLED", True)


def journal_path() -> Path:
    return Path(
        os.environ.get(
            "CRYPTO_AINC_ENTRY_PARAMS_JOURNAL",
            str(Settings.ai_native_entry_params_path),  # 경로 SSOT (byte-id)
        )
    )


def _append_journal(entry: dict[str, Any]) -> None:
    try:
        path = journal_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
    except Exception as exc:  # noqa: BLE001
        logger.warning("[entry_parameter_policy] journal append failed: %s", exc)


def _clamp(value: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, value))


def _safe_float(value: Any, default: Optional[float] = None) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    if out != out or out in (float("inf"), float("-inf")):
        return default
    return out


def _confidence_value(value: Any) -> float:
    out = _safe_float(value, 0.0)
    if out is None or out < 0:
        return 0.0
    if out > 1.0:
        if out <= 100.0:
            out = out / 100.0
        else:
            return 0.0
    return _clamp(out, 0.0, 1.0)


def _atr_from_snapshot(snapshot: Any) -> Optional[float]:
    candles = list(getattr(snapshot, "candles_15m", ()) or ())
    if len(candles) < 15:
        return None
    atr = wilder_atr(candles, 14)
    if atr is None or atr <= 0:
        return None
    return float(atr)


def _current_levels(signal: Any) -> dict[str, Any]:
    entry = float(getattr(signal, "entry_price", 0.0) or 0.0)
    sl = float(getattr(signal, "stop_loss", 0.0) or 0.0)
    tp1 = float(getattr(signal, "take_profit_1", 0.0) or 0.0)
    tp2 = float(getattr(signal, "take_profit_2", 0.0) or 0.0)
    side = str(getattr(signal, "side", "") or "").lower()
    risk = abs(entry - sl) if entry > 0 and sl > 0 else 0.0
    if side == "short":
        tp1_r = (entry - tp1) / risk if risk > 0 else 0.0
        tp2_r = (entry - tp2) / risk if risk > 0 else 0.0
    else:
        tp1_r = (tp1 - entry) / risk if risk > 0 else 0.0
        tp2_r = (tp2 - entry) / risk if risk > 0 else 0.0
    return {
        "entry": entry,
        "stop_loss": sl,
        "tp1": tp1,
        "tp2": tp2,
        "risk": risk,
        "tp1_r": round(tp1_r, 4),
        "tp2_r": round(tp2_r, 4),
    }


def _build_prompt(signal: Any, snapshot: Any, *, atr_val: float) -> str:
    levels = _current_levels(signal)
    mark_price = float(getattr(snapshot, "mark_price", 0.0) or levels["entry"])
    funding_rate = float(getattr(snapshot, "funding_rate", 0.0) or 0.0)
    side = str(getattr(signal, "side", "") or "").lower()
    context = {
        "symbol": getattr(signal, "symbol", ""),
        "side": side,
        "engine_name": getattr(signal, "engine_name", ""),
        "preset_name": getattr(signal, "preset_name", ""),
        "trade_style": getattr(signal, "trade_style", ""),
        "analysis_score": getattr(signal, "analysis_score", 0),
        "analysis_verdict": getattr(signal, "analysis_verdict", ""),
        "analysis_reasons": list(getattr(signal, "analysis_reasons", ()) or ())[:8],
        "entry_factors": list(getattr(signal, "entry_factors", ()) or ())[:8],
        "context_summary": list(getattr(signal, "context_summary", ()) or ())[:8],
        "mark_price": mark_price,
        "funding_rate": funding_rate,
        "atr_15m": atr_val,
        "current_levels": levels,
    }
    sl_min = _env_float("CRYPTO_AINC_ENTRY_SL_ATR_MIN", 0.8)
    sl_max = _env_float("CRYPTO_AINC_ENTRY_SL_ATR_MAX", 1.8)
    tp1_min = _env_float("CRYPTO_AINC_ENTRY_TP1_R_MIN", 1.0)
    tp1_max = _env_float("CRYPTO_AINC_ENTRY_TP1_R_MAX", 2.0)
    tp2_min = _env_float("CRYPTO_AINC_ENTRY_TP2_R_MIN", 1.5)
    tp2_max = _env_float("CRYPTO_AINC_ENTRY_TP2_R_MAX", 4.0)
    max_sl_pct = _env_float("CRYPTO_AINC_ENTRY_MAX_SL_PCT", 0.05)
    return (
        "You are a bounded crypto futures entry parameter selector for Binance "
        "USD-M Futures testnet. You do not place orders. This signal is "
        "already approved by non-LLM entry logic; your job is not trade "
        "eligibility. Choose bounded initial SL/TP parameters for this "
        "already-approved signal.\n\n"
        f"CONTEXT JSON:\n{json.dumps(context, ensure_ascii=False, default=str)}\n\n"
        "OUTPUT compact strict JSON only with exactly these keys: apply, "
        "confidence, sl_atr_mult, tp1_r, tp2_r, horizon_min.\n"
        "Rules:\n"
        "- confidence must be a number from 0.0 to 1.0.\n"
        f"- sl_atr_mult must be in [{sl_min}, {sl_max}].\n"
        f"- tp1_r must be in [{tp1_min}, {tp1_max}] and >= 1.0.\n"
        f"- tp2_r must be in [{tp2_min}, {tp2_max}] and > tp1_r.\n"
        "- horizon_min must be 30~240.\n"
        f"- stop distance must stay <= {max_sl_pct} of entry after clamps.\n"
        "- Use apply=true when the context is usable and the bounded numeric "
        "parameters are credible.\n"
        "- If no aggressive adjustment is needed, still use apply=true with "
        "conservative in-range values close to the current profile.\n"
        "- Use apply=false only when input data is unusable, stale, severely "
        "contradictory, or no credible bounded parameters can be selected.\n"
        "- Do not invent market facts. Use only CONTEXT JSON.\n"
        "- Do not include explanations or extra keys."
    )


def _levels_from_multiples(
    *,
    signal: Any,
    atr_val: float,
    sl_atr_mult: float,
    tp1_r: float,
    tp2_r: float,
) -> Optional[tuple[float, float, float]]:
    entry = float(getattr(signal, "entry_price", 0.0) or 0.0)
    if entry <= 0 or atr_val <= 0:
        return None
    side = str(getattr(signal, "side", "") or "").lower()
    is_long = side != "short"
    max_sl_pct = _env_float("CRYPTO_AINC_ENTRY_MAX_SL_PCT", 0.05)
    risk_dist = min(atr_val * sl_atr_mult, entry * max_sl_pct)
    if risk_dist <= 0:
        return None
    if is_long:
        sl = entry - risk_dist
        tp1 = entry + risk_dist * tp1_r
        tp2 = entry + risk_dist * tp2_r
        if not (sl < entry < tp1 < tp2):
            return None
    else:
        sl = entry + risk_dist
        tp1 = entry - risk_dist * tp1_r
        tp2 = entry - risk_dist * tp2_r
        if not (tp2 < tp1 < entry < sl):
            return None
    return sl, tp1, tp2


def _entry_param_cooldown_sec() -> float:
    """동일 (symbol,side) entry-param LLM 재호출 최소 간격(초). default 300(5분).
    0 = 비활성(기존 동작: 매 호출). 롤백=0 → byte-identical."""
    try:
        return max(0.0, float(os.environ.get("CRYPTO_AINC_ENTRY_PARAMS_COOLDOWN_SEC", "300")))
    except (TypeError, ValueError):
        return 300.0


def apply_llm_entry_parameters(
    signal: Any,
    snapshot: Any,
    *,
    mode: Optional[str],
) -> tuple[Any, dict[str, Any]]:
    """Return ``(signal_or_adjusted_signal, decision_meta)``.

    The adjusted signal is allowed only for binance_virtual and only after
    schema, confidence, numeric clamps, and inversion checks pass.
    """
    base_meta: dict[str, Any] = {
        "ts": iso_now_kst(),
        "symbol": getattr(signal, "symbol", ""),
        "mode": mode,
        "applied": False,
        "reason": "disabled",
    }
    if not is_enabled(mode=mode):
        return signal, base_meta
    if snapshot is None:
        return signal, {**base_meta, "reason": "missing_snapshot"}
    atr_val = _atr_from_snapshot(snapshot)
    if atr_val is None:
        return signal, {**base_meta, "reason": "missing_atr"}

    # 재호출 throttle: 동일 (symbol,side) 가 쿨다운 내면 LLM 호출 skip(엔진 SL/TP 유지).
    # 미체결 persistent 후보의 매-스캔 재호출이 Gemini 일일쿼터를 소진하던 것 차단. admit
    # 시점에 ts 기록(lock 내) → 동시 스레드 중복호출·실패호출 재시도까지 쿨다운 적용.
    _cd = _entry_param_cooldown_sec()
    if _cd > 0.0:
        _key = (getattr(signal, "symbol", ""), str(getattr(signal, "side", "") or "").lower())
        _now = time.monotonic()
        with _entry_param_cooldown_lock:
            _last = _last_entry_param_call_ts.get(_key)   # None = 최초 호출(무조건 admit)
            if _last is not None and (_now - _last) < _cd:
                return signal, {**base_meta, "reason": "entry_param_cooldown"}
            _last_entry_param_call_ts[_key] = _now

    timeout_s = _env_float("CRYPTO_AINC_ENTRY_PARAMS_TIMEOUT_SEC", 20.0)
    prompt = _build_prompt(signal, snapshot, atr_val=atr_val)
    parsed, llm_meta = generate_json(
        ModelRole.REALTIME_A,
        prompt,
        timeout_s=timeout_s,
        # QA(2026-06-07): 96→160. 6키 JSON 에 96토큰은 빠듯 → 마지막 'confidence' 키가 truncate
        # 되어 schema 거부(missing 'confidence' ~92%, 최근 90%) → LLM SL/TP 튜닝 유실. 160 헤드룸
        # 확보(3b latency 영향 미미). P3(2026-06-12): num_predict 만으론 truncation 미해결(라이브
        # 106 missing 잔존) → GBNF schema 로 군더더기 키 차단해 구조적 해결(아래 schema=).
        num_predict=_env_int("CRYPTO_AINC_ENTRY_PARAMS_NUM_PREDICT", 160),
        temperature=_env_float("CRYPTO_AINC_ENTRY_PARAMS_TEMPERATURE", 0.2),
        required_keys=_REQUIRED_KEYS,
        # P3: GBNF schema-constrained decoding(키 누락 0). flag OFF → None=기존 format='json'.
        schema=_entry_schema() if gbnf_schema_enabled() else None,
    )
    if parsed is None:
        meta = {**base_meta, "reason": "llm_unavailable", "llm_meta": llm_meta}
        _append_journal(meta)
        return signal, meta

    confidence = _confidence_value(parsed.get("confidence"))
    floor = _env_float("CRYPTO_AINC_ENTRY_PARAMS_MIN_CONF", 0.65)
    apply_flag = bool(parsed.get("apply"))
    if not apply_flag:
        meta = {
            **base_meta,
            "reason": "llm_apply_false",
            "confidence": confidence,
            "llm_meta": llm_meta,
            "parsed": parsed,
        }
        _append_journal(meta)
        return signal, meta
    if confidence < floor:
        meta = {
            **base_meta,
            "reason": "confidence_below_floor",
            "confidence": confidence,
            "floor": floor,
            "llm_meta": llm_meta,
            "parsed": parsed,
        }
        _append_journal(meta)
        return signal, meta

    raw_sl = _safe_float(parsed.get("sl_atr_mult"))
    raw_tp1 = _safe_float(parsed.get("tp1_r"))
    raw_tp2 = _safe_float(parsed.get("tp2_r"))
    if raw_sl is None or raw_tp1 is None or raw_tp2 is None:
        meta = {**base_meta, "reason": "invalid_numeric_params", "parsed": parsed, "llm_meta": llm_meta}
        _append_journal(meta)
        return signal, meta

    sl_mult = _clamp(raw_sl, _env_float("CRYPTO_AINC_ENTRY_SL_ATR_MIN", 0.8), _env_float("CRYPTO_AINC_ENTRY_SL_ATR_MAX", 1.8))
    tp1_r = _clamp(raw_tp1, _env_float("CRYPTO_AINC_ENTRY_TP1_R_MIN", 1.0), _env_float("CRYPTO_AINC_ENTRY_TP1_R_MAX", 2.0))
    tp2_r = _clamp(raw_tp2, _env_float("CRYPTO_AINC_ENTRY_TP2_R_MIN", 1.5), _env_float("CRYPTO_AINC_ENTRY_TP2_R_MAX", 4.0))
    if tp2_r <= tp1_r:
        tp2_r = min(_env_float("CRYPTO_AINC_ENTRY_TP2_R_MAX", 4.0), tp1_r + 0.5)
    if tp2_r <= tp1_r:
        meta = {**base_meta, "reason": "invalid_tp_order_after_clamp", "parsed": parsed, "llm_meta": llm_meta}
        _append_journal(meta)
        return signal, meta

    levels = _levels_from_multiples(
        signal=signal,
        atr_val=atr_val,
        sl_atr_mult=sl_mult,
        tp1_r=tp1_r,
        tp2_r=tp2_r,
    )
    if levels is None:
        meta = {**base_meta, "reason": "invalid_levels_after_clamp", "parsed": parsed, "llm_meta": llm_meta}
        _append_journal(meta)
        return signal, meta

    sl, tp1, tp2 = levels
    clamp_flags = []
    if sl_mult != raw_sl:
        clamp_flags.append("sl_atr_mult_clamped")
    if tp1_r != raw_tp1:
        clamp_flags.append("tp1_r_clamped")
    if tp2_r != raw_tp2:
        clamp_flags.append("tp2_r_clamped")

    old_summary = tuple(getattr(signal, "context_summary", ()) or ())
    new_signal = dataclasses.replace(
        signal,
        stop_loss=sl,
        take_profit_1=tp1,
        take_profit_2=tp2,
        preset_name=f"{getattr(signal, 'preset_name', '') or ''}+LLM_ENTRY_PARAMS".strip("+"),
        context_summary=old_summary + (
            f"LLM_ENTRY_PARAMS conf={confidence:.2f} sl_atr={sl_mult:.2f} tp1R={tp1_r:.2f} tp2R={tp2_r:.2f}",
        ),
    )
    meta = {
        **base_meta,
        "applied": True,
        "reason": "ok",
        "confidence": confidence,
        "llm_meta": llm_meta,
        "raw_params": {
            "sl_atr_mult": raw_sl,
            "tp1_r": raw_tp1,
            "tp2_r": raw_tp2,
            "horizon_min": parsed.get("horizon_min"),
        },
        "clamped_params": {
            "sl_atr_mult": sl_mult,
            "tp1_r": tp1_r,
            "tp2_r": tp2_r,
        },
        "clamp_flags": clamp_flags,
        "old_levels": _current_levels(signal),
        "new_levels": _current_levels(new_signal),
        "reasoning": str(parsed.get("reasoning", ""))[:500],
        "risk_flags": list(parsed.get("risk_flags", []) or [])[:10],
    }
    _append_journal(meta)
    logger.info(
        "[entry_parameter_policy] applied %s conf=%.2f SL %.6f->%.6f TP1 %.6f->%.6f TP2 %.6f->%.6f",
        getattr(signal, "symbol", ""),
        confidence,
        getattr(signal, "stop_loss", 0.0),
        sl,
        getattr(signal, "take_profit_1", 0.0),
        tp1,
        getattr(signal, "take_profit_2", 0.0),
        tp2,
    )
    return new_signal, meta


# ── IMP-122 (2026-05-26): LLM decision ↔ broker fill linking ────────────
# Schema-additive only — separate append-only journal so existing analytics
# stays valid. Audit P0-3 가 발견한 "matched_closed=1, unmatched=628" 의
# 인과 매칭 단절을 시간 윈도우 추측이 아니라 explicit ID 매칭으로 복구.

def _links_journal_path() -> Path:
    return Path(
        os.environ.get(
            "CRYPTO_AINC_ENTRY_PARAMS_LINKS_JOURNAL",
            str(Settings.ai_native_entry_params_links_path),  # 경로 SSOT (DATA_LAYER §5-D-2)
        )
    )


def link_entry_params_to_trade(
    symbol: str,
    trade_id: str,
    *,
    decision_ts: Optional[str] = None,
    max_lag_sec: float = 60.0,
    journal_path_override: Optional[Path] = None,
    links_path_override: Optional[Path] = None,
) -> Optional[str]:
    """Link the most recent ``applied=True`` entry_params decision for ``symbol``
    to a concrete broker fill ``trade_id``.

    Strategy: scan the entry_params journal backward, find the latest record
    matching (symbol, applied=True) whose ``ts`` is within ``max_lag_sec``
    seconds of *now*. Skip records already linked (by checking the links
    journal). Append the link as a new row to the separate links journal
    so the source entry_params journal stays untouched and concurrent-safe.

    Returns the linked ``decision_ts`` (string) on success, ``None`` when no
    suitable candidate exists or any IO step fails.
    """
    from datetime import datetime as _dt, timezone as _tz

    sym = (symbol or "").strip().upper()
    tid = (trade_id or "").strip()
    if not sym or not tid:
        return None

    src_path = journal_path_override or journal_path()
    link_path = links_path_override or _links_journal_path()
    if not src_path.exists():
        return None

    # Build set of already-linked (decision_ts, symbol) keys so we don't
    # double-link the same decision to multiple trades.
    linked_keys: set[tuple[str, str]] = set()
    if link_path.exists():
        try:
            with link_path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    try:
                        row = json.loads(line)
                    except Exception:  # noqa: BLE001
                        continue
                    key = (str(row.get("decision_ts") or ""), str(row.get("symbol") or "").upper())
                    if key[0]:
                        linked_keys.add(key)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[IMP-122] links journal read failed: %s", exc)

    # Scan source journal back-to-front for the requested decision_ts when the
    # caller preserved it; otherwise fall back to the latest recent unlinked row.
    try:
        with src_path.open("r", encoding="utf-8") as fh:
            records = fh.readlines()
    except Exception as exc:  # noqa: BLE001
        logger.warning("[IMP-122] entry_params journal read failed: %s", exc)
        return None

    now = _dt.now(tz=_tz.utc)
    found_decision_ts: Optional[str] = None
    requested_ts = str(decision_ts or "").strip()
    for raw in reversed(records):
        try:
            rec = json.loads(raw)
        except Exception:  # noqa: BLE001
            continue
        if str(rec.get("symbol") or "").upper() != sym:
            continue
        if not bool(rec.get("applied")):
            continue
        ts_str = str(rec.get("ts") or "")
        if not ts_str:
            continue
        if requested_ts and ts_str != requested_ts:
            continue
        if (ts_str, sym) in linked_keys:
            continue
        if not requested_ts:
            try:
                ts_dt = _dt.fromisoformat(ts_str)
                if ts_dt.tzinfo is None:
                    ts_dt = ts_dt.replace(tzinfo=_tz.utc)
                lag = abs((now - ts_dt).total_seconds())
            except Exception:  # noqa: BLE001
                continue
            if lag > max(0.0, float(max_lag_sec)):
                continue
        found_decision_ts = ts_str
        break

    if not found_decision_ts:
        return None

    # Append link to the separate links journal (concurrent-safe).
    try:
        link_path.parent.mkdir(parents=True, exist_ok=True)
        with link_path.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "linked_ts": now.isoformat(),
                        "decision_ts": found_decision_ts,
                        "symbol": sym,
                        "trade_id": tid,
                        "match_type": "explicit_decision_ts" if requested_ts else "latest_recent",
                    },
                    ensure_ascii=False,
                ) + "\n"
            )
    except Exception as exc:  # noqa: BLE001
        logger.warning("[IMP-122] links journal append failed: %s", exc)
        return None

    logger.info("[IMP-122] linked entry_params %s decision_ts=%s trade_id=%s",
                sym, found_decision_ts, tid)
    return found_decision_ts


__all__ = [
    "apply_llm_entry_parameters",
    "is_enabled",
    "link_entry_params_to_trade",
    "journal_path",
]
