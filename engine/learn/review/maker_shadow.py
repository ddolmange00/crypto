"""engine/learn/review/maker_shadow.py — IMP-223B Slice 3: maker 진입 shadow(측정 전용).

목적: maker(post-only) 진입을 **실제로 켜기 전에**, 실제로 거래된 taker 진입 신호에 대해
"maker 였다면" 시나리오를 기록한다. 거래소 주문 0(submit=0) — 순수 측정.

측정 질문(Slice 4 rollout 판단 근거):
- would_submit: 신호시점 호가로 산정한 maker limit 가 + 가상 taker 기준점(adverse 측정).
  price_improvement_bps = (taker − maker) 부호조정. 진입측 fee 절감 추정(taker→maker).
- would_fill / would_expire: 이후 1m 캔들로 TTL 내 체결가능성 추론(아래 bias label 참조).

⚠️ submit=0 가드(본 슬라이스 불변식):
- 거래소 주문/취소/조회(new_order/cancel_order/get_order) **호출 금지**.
- MakerWorkingOrderRegistry **쓰기 금지**(registry 는 실 working order 전용 — shadow 가 들어가면
  실제 진입을 차단하는 사고). shadow 는 본 모듈 자체 JSONL 로거에만 남는다.

⚠️ would_fill 추론 bias(정직 라벨, 분석 시 반드시 인지):
- kline low/high touch = "그 가격에 체결이 있었다"만 의미. 내 maker 주문이 queue priority 를
  받아 체결됐다는 보장은 없음 → **체결률 낙관 편향**. `fill_inference="kline_touch_queue_unknown"`.
- 1m 캔들 내부 touch 가 TTL 경계 전/후인지 모호 → `ttl_overlap`(full/partial) + `strict_fill`
  (캔들이 TTL 윈도우에 완전 포함될 때만 True) 보조 기록.

측정은 default ON(CRYPTO_MAKER_SHADOW_ENABLED=1) — 순수 관측이라 위험 0, rollout 데이터 선수집.
실제 maker 주문 플래그(CRYPTO_MAKER_ENTRY_ENABLED)와 독립.
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional
from uuid import uuid4

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D-2)
from engine.execute.execution.base import OrderSide
from engine.execute.execution.maker_entry import compute_maker_entry_price, maker_counterfactual_snapshot
from engine.time_utils import iso_now_kst

logger = logging.getLogger("crypto.engine.learn.review.maker_shadow")

_DEFAULT_SHADOW_ENGINES = {"Scalp3m", "Scalp1m", "Day15m"}
_CANDLE_INTERVAL_MS = 60_000  # 1m


# ── 플래그 ────────────────────────────────────────────────────────────────

def maker_shadow_enabled() -> bool:
    """shadow 측정 스위치. default ON(순수 관측·submit 0 → 위험 0, rollout 데이터 수집)."""
    return os.getenv("CRYPTO_MAKER_SHADOW_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on")


def maker_shadow_engine_enabled(engine: str) -> bool:
    if not maker_shadow_enabled():
        return False
    raw = os.getenv("CRYPTO_MAKER_SHADOW_ENGINES", "").strip()
    allowed = {e.strip() for e in raw.split(",") if e.strip()} if raw else _DEFAULT_SHADOW_ENGINES
    return engine in allowed


def _ttl_ms() -> int:
    try:
        return max(1_000, int(os.getenv("CRYPTO_MAKER_SHADOW_TTL_MS", "60000")))
    except (TypeError, ValueError):
        return 60_000


def _maker_fee_bps() -> float:
    try:
        return float(os.getenv("CRYPTO_MAKER_FEE_BPS", "2.0"))
    except (TypeError, ValueError):
        return 2.0


def _taker_fee_bps() -> float:
    try:
        return float(os.getenv("CRYPTO_TAKER_FEE_BPS", "4.0"))
    except (TypeError, ValueError):
        return 4.0


def _shadow_path() -> Path:
    # 경로 SSOT (DATA_LAYER §5-D-2): 구 default "data/..." 는 cwd-상대 → canonical Settings.
    return Path(os.getenv("CRYPTO_MAKER_SHADOW_PATH", str(Settings.maker_shadow_path)))


# ── 순수 측정 함수(테스트 용이) ───────────────────────────────────────────

def price_improvement_bps(side: OrderSide, maker_price: float, hypothetical_taker: float) -> float:
    """maker vs 가상 taker 가격개선(bps). 양수 = maker 가 유리(BUY 더 싸게/SELL 더 비싸게)."""
    if hypothetical_taker is None or hypothetical_taker <= 0:
        return 0.0
    if side == OrderSide.BUY:
        diff = hypothetical_taker - maker_price       # 더 싸게 사면 절약
    else:
        diff = maker_price - hypothetical_taker        # 더 비싸게 팔면 이득
    return diff / hypothetical_taker * 1e4


def _candle_ts_ms(candle: Any) -> Optional[int]:
    ts = getattr(candle, "timestamp", None)
    if ts is None:
        return None
    try:
        return int(ts.timestamp() * 1000)
    except (AttributeError, TypeError, ValueError):
        return None


@dataclass(frozen=True)
class FillInference:
    status: str             # "pending" / "would_fill" / "would_expire"
    fill_ts_ms: Optional[int] = None
    strict_fill: bool = False
    ttl_overlap: str = ""   # "full" / "partial"


def infer_fill(
    side: OrderSide,
    maker_price: float,
    candles: List[Any],
    submit_ts_ms: int,
    ttl_ms: int,
    *,
    interval_ms: int = _CANDLE_INTERVAL_MS,
) -> FillInference:
    """1m 캔들 touch 기반 maker 체결 추론.

    BUY @P: TTL 윈도우와 겹치는 이후 캔들 중 low<=P 있으면 would_fill.
    SELL @P: high>=P 있으면 would_fill.
    touch 없고 윈도우가 가용 데이터로 완전 경과 → would_expire. 아직 미경과 → pending.
    """
    window_end = submit_ts_ms + ttl_ms
    parsed: List[tuple] = []  # (c_start, c_end, low, high) — 유효 캔들만
    max_c_end = 0
    for c in candles:
        cs = _candle_ts_ms(c)
        if cs is None:
            continue
        # Codex S2: high/low 유효성 먼저 검증 — invalid 캔들은 touch 도, 윈도우-경과(max_c_end)
        # 판정에도 쓰지 않는다(쓰레기 캔들이 false would_expire 를 만들지 않게).
        try:
            low = float(getattr(c, "low"))
            high = float(getattr(c, "high"))
        except (TypeError, ValueError, AttributeError):
            continue
        if not (math.isfinite(low) and math.isfinite(high)):
            continue
        ce = cs + interval_ms
        max_c_end = max(max_c_end, ce)
        if ce > submit_ts_ms and cs < window_end:  # 제출 이후 + 윈도우 겹침
            parsed.append((cs, ce, low, high))
    parsed.sort(key=lambda t: t[0])
    for cs, ce, low, high in parsed:
        touched = (side == OrderSide.BUY and low <= maker_price) or (
            side == OrderSide.SELL and high >= maker_price
        )
        if touched:
            strict = cs >= submit_ts_ms and ce <= window_end
            return FillInference(
                status="would_fill",
                fill_ts_ms=cs,
                strict_fill=strict,
                ttl_overlap="full" if strict else "partial",
            )
    if max_c_end >= window_end:
        return FillInference(status="would_expire")
    return FillInference(status="pending")


# ── 로거 + pending 추적(in-memory + JSONL append-only) ─────────────────────

_PENDING: Dict[str, dict] = {}
_LOCK = threading.RLock()


def _now_ms() -> int:
    return int(time.time() * 1000)


def _append(event: dict) -> None:
    path = _shadow_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError as exc:
        logger.warning("[maker_shadow] write fail: %s", exc)


def _best_bid_ask(orderbook: Optional[dict]) -> tuple:
    if not isinstance(orderbook, dict):
        return None, None
    bids = orderbook.get("bid_prices") or []
    asks = orderbook.get("ask_prices") or []
    try:
        bid = float(bids[0]) if bids else None
        ask = float(asks[0]) if asks else None
    except (TypeError, ValueError, IndexError):
        return None, None
    return bid, ask


def log_would_submit(
    *,
    symbol: str,
    side: OrderSide,
    signal_side: str,
    engine_name: str,
    decision_id: str,
    trade_log_id: Optional[str],
    real_entry_price: float,
    real_qty: float,
    orderbook: Optional[dict],
    now_ms: Optional[int] = None,
) -> Optional[str]:
    """실제 taker 체결이 난 진입에 대해 maker counterfactual would_submit 기록.

    호가/tick 비정상이면 skip(None 반환). 거래소 주문은 일절 하지 않는다.
    """
    best_bid, best_ask = _best_bid_ask(orderbook)
    if best_bid is None or best_ask is None:
        return None
    try:
        from config.universe import get_symbol_meta
        meta = get_symbol_meta(symbol)
        tick = float(getattr(meta, "tick_size", 0.0)) if meta is not None else 0.0
    except Exception:  # noqa: BLE001
        tick = 0.0
    if tick <= 0:
        return None

    quote = compute_maker_entry_price(side, best_bid, best_ask, tick)
    if not quote.valid or quote.price is None:
        return None
    cf = maker_counterfactual_snapshot(side, best_bid, best_ask)
    hyp_taker = cf["hypothetical_taker_entry"]
    improvement = price_improvement_bps(side, quote.price, hyp_taker)
    notional = abs(float(real_qty) * float(real_entry_price))
    fee_saved = notional * (_taker_fee_bps() - _maker_fee_bps()) / 1e4

    ts_ms = now_ms if now_ms is not None else _now_ms()
    ttl = _ttl_ms()
    shadow_id = f"mks-{uuid4().hex[:12]}"
    event = {
        "schema": "maker_shadow_v1",
        "event": "would_submit",
        "shadow_id": shadow_id,
        "ts": iso_now_kst(),
        "submit_ts_ms": ts_ms,
        "symbol": symbol,
        "side": side.value if hasattr(side, "value") else str(side),
        "signal_side": signal_side,
        "engine_name": engine_name,
        "decision_id": decision_id or "",
        "trade_log_id": trade_log_id or "",
        "real_entry_price": float(real_entry_price),
        "real_qty": float(real_qty),
        "maker_price": quote.price,
        "hypothetical_taker_entry": hyp_taker,
        "best_bid_at_signal": best_bid,
        "best_ask_at_signal": best_ask,
        "price_improvement_bps": round(improvement, 4),
        "ttl_ms": ttl,
        "expires_at_ms": ts_ms + ttl,
        "maker_fee_bps_assumed": _maker_fee_bps(),
        "taker_fee_bps_assumed": _taker_fee_bps(),
        "entry_fee_saved_est_usdt": round(fee_saved, 6),
        "inference_status": "pending",
    }
    with _LOCK:
        _PENDING[shadow_id] = {
            "shadow_id": shadow_id,
            "symbol": symbol,
            "side": side,
            "maker_price": quote.price,
            "submit_ts_ms": ts_ms,
            "ttl_ms": ttl,
            "hypothetical_taker": hyp_taker,
        }
    _append(event)
    return shadow_id


def _finalize(rec: dict, inference: FillInference) -> None:
    side = rec["side"]
    filled = inference.status == "would_fill"
    if filled:
        # maker 체결가정가 = maker_price(보수). taker 대비 slippage(부호: 음수=유리).
        slip = -price_improvement_bps(side, rec["maker_price"], rec["hypothetical_taker"])
        event = {
            "schema": "maker_shadow_v1",
            "event": "would_finalize",
            "shadow_id": rec["shadow_id"],
            "ts": iso_now_kst(),
            "symbol": rec["symbol"],
            "final_status": "would_fill",
            "fill_inference": "kline_touch_queue_unknown",
            "strict_fill": inference.strict_fill,
            "fill_kline_ts_ms": inference.fill_ts_ms,
            "fill_price_assumed": rec["maker_price"],
            # Codex S2: submit 시각을 straddle 하는 캔들(cs<submit)은 음수 latency 유발 →
            # 0 으로 클램프(체결이 제출 전일 수 없음). ttl_overlap 으로 모호성은 별도 라벨.
            "fill_latency_ms": max(0, inference.fill_ts_ms - rec["submit_ts_ms"])
            if inference.fill_ts_ms is not None else None,
            "slippage_vs_taker_bps": round(slip, 4),
            "ttl_overlap": inference.ttl_overlap,
            "missed": False,
        }
    else:
        event = {
            "schema": "maker_shadow_v1",
            "event": "would_cancel",
            "shadow_id": rec["shadow_id"],
            "ts": iso_now_kst(),
            "symbol": rec["symbol"],
            "final_status": "would_expire",
            "missed": True,
            "reason": "ttl_no_kline_touch",
        }
    _append(event)


def evaluate_with_candles(symbol: str, candles_1m: List[Any], now_ms: Optional[int] = None) -> int:
    """symbol 의 pending shadow 들을 최신 1m 캔들로 finalize 시도. finalize 개수 반환."""
    finalized = 0
    with _LOCK:
        targets = [r for r in _PENDING.values() if r["symbol"] == symbol]
    for rec in targets:
        inf = infer_fill(
            rec["side"], rec["maker_price"], list(candles_1m or ()),
            rec["submit_ts_ms"], rec["ttl_ms"],
        )
        if inf.status == "pending":
            continue
        _finalize(rec, inf)
        with _LOCK:
            _PENDING.pop(rec["shadow_id"], None)
        finalized += 1
    return finalized


def refresh_maker_shadow_from_snapshots(snapshots: Any) -> int:
    """스캔 스냅샷 리스트로 pending shadow 일괄 finalize(bot 스캔 루프 hook)."""
    if not maker_shadow_enabled():
        return 0
    total = 0
    for snap in (snapshots or ()):
        try:
            sym = getattr(snap, "symbol", None)
            candles = getattr(snap, "candles_1m", ()) or ()
            if sym:
                total += evaluate_with_candles(sym, list(candles))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[maker_shadow] refresh fail %s: %s", getattr(snap, "symbol", "?"), exc)
    return total


def reset_pending_for_test() -> None:
    """테스트 격리용 — in-memory pending 초기화."""
    with _LOCK:
        _PENDING.clear()


__all__ = [
    "maker_shadow_enabled", "maker_shadow_engine_enabled",
    "price_improvement_bps", "infer_fill", "FillInference",
    "log_would_submit", "evaluate_with_candles", "refresh_maker_shadow_from_snapshots",
    "reset_pending_for_test",
]
