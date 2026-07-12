"""JSON-based trade log with BUY-SELL pair matching and P&L statistics.

Ported from STOCKBOT_V2/utils/trade_logger.py and adapted for CRYPTO_PROJECT.

File: data/trade_log.json
Schema per entry:
  {
    "id":        "hex8",
    "ts":        "ISO8601 KST",
    "symbol":    "BTCUSDT",
    "side":      "BUY" | "SELL",
    "direction": "LONG" | "SHORT",
    "qty":       float,
    "price":     float,
    "stop_loss": float | null,
    "tp1":       float | null,
    "tp2":       float | null,
    "signal":    str,
    "mode":      "paper" | "binance_virtual",
    "note":      str,
    "pair_id":   null (entry) | "matched entry id" (exit)
  }

P&L for LONG:  (sell_price - buy_price) / buy_price × 100
P&L for SHORT: (buy_price - sell_price) / buy_price × 100  [reversed]
"""
from __future__ import annotations

import json
import logging
import math
import os
import threading
import uuid
from pathlib import Path
from typing import Dict, List, Optional

from engine.decide.signal.tier_classifier import classify_symbol_tier
from engine.learn.review.version_log import current_build_id

from engine.time_utils import iso_now_kst, today_kst
from config.settings import Settings  # 경로 SSOT (DATA_LAYER_AUDIT §5-B/§5-D): canonical

logger = logging.getLogger(__name__)

# 경로 SSOT: 구 dirname×3 은 engine/ 에서 멈춰 engine/data/trade_log.json 에 기록 → 대시보드는
# data/trade_log.json 을 읽어 청산내역 메타 전부 null(2026-06-21 ×4 교정) → canonical Settings.trade_log_path 수렴.
# str 유지: _LOG_PATH + ".tmp" 등 str 연산 + 테스트 patch 전제.
_LOG_PATH = str(Settings.trade_log_path)
_LOG_LOCK = threading.RLock()

MAJOR_ALT_QUALITY_SYMBOLS = ("ETHUSDT", "SOLUSDT", "XRPUSDT", "BNBUSDT")
_QUALITY_SCHEMA = "major_alt_quality_v1"


def _load() -> list:
    if not os.path.exists(_LOG_PATH):
        return []
    try:
        with open(_LOG_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, list):
            return data
        logger.warning("trade_log.json is not a list — resetting")
        return []
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("trade_log load failed: %s", exc)
        return []


def _save(trades: list) -> None:
    os.makedirs(os.path.dirname(_LOG_PATH), exist_ok=True)
    tmp = _LOG_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(trades, f, ensure_ascii=False, indent=2)
    os.replace(tmp, _LOG_PATH)


def compute_fill_vs_trigger_bps(
    fill_price: float, trigger_price: Optional[float]
) -> Optional[float]:
    """IMP-310: 체결가가 트리거(판단)가 대비 얼마나 벌어졌나 (bps, 부호 = fill/trigger - 1).

    SSOT — testnet 체결가(demo avgPrice)와 트리거 결정가(public futures mark)의 괴리 측정.
    trigger 가 None 이거나 ≤0 이면 None(측정 불가). 산식은 position_monitor._log_exit 의
    기존 inline 계산과 동일(동일 입력 → 동일 결과). 순수 함수 — 부작용 없음.
    NaN/Inf(손상 레코드)는 None 으로 거부 — 통계 오염 방지(Codex S3).
    """
    # IMP-326(#9): 산식 SSOT = engine.execute.execution.price_metrics(neutral). 값 동일·위임만.
    from engine.execute.execution.price_metrics import fill_vs_trigger_bps
    return fill_vs_trigger_bps(fill_price, trigger_price)


def log_trade(
    symbol: str,
    side: str,            # "BUY" (entry for long / exit for short) | "SELL" (exit for long / entry for short)
    direction: str,       # "LONG" | "SHORT"
    qty: float,
    price: float,
    stop_loss: Optional[float] = None,
    tp1: Optional[float] = None,
    tp2: Optional[float] = None,
    signal: str = "",
    mode: str = "paper",
    note: str = "",
    fee: Optional[float] = None,
    spread_bps: Optional[float] = None,
    slippage_bps: Optional[float] = None,
    trigger_price: Optional[float] = None,
    fill_vs_trigger_bps: Optional[float] = None,
    volatility_atr_pct: Optional[float] = None,
    volatility_zone: Optional[str] = None,
    vol_state: Optional[str] = None,
    exit_vol_state: Optional[str] = None,
    entry_reason: str = "",
    exit_reason: str = "",
    regime: str = "",
    leverage: Optional[int] = None,
    trade_style: Optional[str] = None,
    entry_trade_style: Optional[str] = None,
    entry_score: Optional[int] = None,
    strategy_id: str = "",
    source_engine: str = "",
    fire_mode: str = "",
) -> str:
    """Record a trade. Returns the generated trade id.

    For LONG trades:  BUY = open, SELL = close
    For SHORT trades: SELL = open, BUY = close

    Pair matching uses LIFO: each closing trade is matched to the most recent
    unmatched opening trade for the same symbol+direction.
    """
    with _LOG_LOCK:
        trades = _load()
        trade_id = uuid.uuid4().hex[:8]
        ts = iso_now_kst()

        sym = symbol.strip().upper()
        dir_u = direction.strip().upper()
        side_u = side.strip().upper()

        # Determine if this is an opening or closing trade
        is_long_open = dir_u == "LONG" and side_u == "BUY"
        is_long_close = dir_u == "LONG" and side_u == "SELL"
        is_short_open = dir_u == "SHORT" and side_u == "SELL"
        is_short_close = dir_u == "SHORT" and side_u == "BUY"
        is_close = is_long_close or is_short_close
        is_partial_close = is_close and str(note or "").lower() == "partial_close"

        pair_id = None
        opener: Optional[dict] = None
        if is_close:
            # Find the most recent unmatched opening trade for this symbol+direction.
            # IMP-354: 같은 venue(mode) 의 opener 만 매칭 — venue 전환 중 paper close 가
            # 과거 binance_virtual open 에 cross-venue pair 되는 것 차단(Codex S1).
            openers = [
                t for t in trades
                if t["symbol"] == sym
                and t["direction"] == dir_u
                and t.get("pair_id") is None
                and t["side"] == ("BUY" if dir_u == "LONG" else "SELL")
                and t.get("mode") == mode
            ]
            if openers:
                opener = openers[-1]
                if not is_partial_close:
                    opener["pair_id"] = trade_id
                pair_id = opener["id"]

        entry: dict = {
            "id": trade_id,
            "ts": ts,
            "symbol": sym,
            "side": side_u,
            "direction": dir_u,
            "qty": round(float(qty), 6),
            "price": round(float(price), 4),
            "signal": signal,
            "mode": mode,
            "note": note,
            "pair_id": pair_id,
            "build_id": current_build_id(),  # Phase 2: 버전 귀속 stamp (version_log SSOT)
        }
        if stop_loss is not None:
            entry["stop_loss"] = round(float(stop_loss), 4)
        if tp1 is not None:
            entry["tp1"] = round(float(tp1), 4)
        if tp2 is not None:
            entry["tp2"] = round(float(tp2), 4)
        if fee is not None:
            entry["fee"] = round(float(fee), 8)
        if is_close and trigger_price is not None:
            entry["trigger_price"] = round(float(trigger_price), 4)
            if fill_vs_trigger_bps is None:  # IMP-310: SSOT auto-derive (trigger 넘긴 모든 close 커버)
                fill_vs_trigger_bps = compute_fill_vs_trigger_bps(price, trigger_price)
        if is_close and fill_vs_trigger_bps is not None:
            entry["fill_vs_trigger_bps"] = round(float(fill_vs_trigger_bps), 4)
        # Step0 (2026-05-30): R-multiple 오염 차단 — 개시 시 불변 기준 보존.
        # merge_addon_entry/BE 이동이 price·stop_loss 를 덮어써도 initial_* 는 불변 →
        # R 은 초기 진입가·초기 SL 기준으로만 산출 (risk≈0 폭발 방지).
        if is_long_open or is_short_open:
            entry["initial_entry_price"] = round(float(price), 4)
            if stop_loss is not None:
                entry["initial_stop_loss"] = round(float(stop_loss), 4)
        # Step1 (2026-05-30): 체결 시점 학습 regime 셀 기록 (engine×regime 학습 라벨).
        if (is_long_open or is_short_open) and regime:
            entry["regime"] = regime
        # 대시보드 청산내역 표시용 — 진입/청산 레코드에 레버리지·매매스타일 보존.
        # 청산 시점 값은 live position 에서 전달되어 scalp→swing 승격을 반영한다.
        if leverage is not None:
            try:
                entry["leverage"] = int(leverage)
            except (TypeError, ValueError):
                pass
        if trade_style:
            entry["trade_style"] = str(trade_style)
        # M-E (2026-07-12): 진입 시점 스타일 태그(신규 키·append-only·하위호환). 청산 레코드의
        # trade_style 은 승격 반영된 보유 스타일(SWING)이라, 진입 SCALP≠보유 SWING 재귀속을 위해
        # 진입 태그를 별도 스탬프한다(exit 경로가 position.entry_trade_style.value 전달). 읽기 소비(재귀속)
        # 는 Wave4 learn — 여기선 데이터 축적만(지금부터 쌓여야 재귀속 가능). 기존 trade_style 대체 금지.
        if entry_trade_style:
            entry["entry_trade_style"] = str(entry_trade_style)
        # E5-잔여 (Wave3, 2026-07-12): 진입 시점 analysis_score 를 opener·close 레코드에 별도 스탬프
        # (신규 키·append-only·하위호환). E5 실측: gate_score/entry_score 가 어떤 로그에도 영속되지
        # 않아 calibrate 재측정 데이터 자체가 부재(S2). Position.entry_score 는 broker 왕복에만 보존되고
        # opener/close 레코드로는 버려짐 → 지금부터 축적해야 향후 재측정 가능. 읽기 소비(calibrate)는
        # Wave4 재측정 몫 — 여기선 생산·영속만. 0=미채점(레거시/복원)도 유효 데이터라 명시 기록(키 부재≠0).
        if entry_score is not None:
            try:
                entry["entry_score"] = int(entry_score)
            except (TypeError, ValueError):
                pass
        # P3-2 (S5 by_strategy): 전략 귀속 태그(진입 hook 이 signal.strategy_id/fire_mode 전달).
        # reconstructor 가 opener.strategy_id 를 CleanPosition 으로 carry → data_rollup by_strategy 집계.
        if strategy_id:
            entry["strategy_id"] = str(strategy_id)
        # 엔진 귀속 SSOT: scenario 단일경로 이후 signal="ZoneScenario" 로 붕괴한 발원 엔진을
        # 보존(진입 hook 이 signal.source_engine 전달). reconstructor 가 opener.source_engine 을
        # CleanPosition 으로 carry → data_rollup by_strategy 가 source_engine 우선 집계.
        if source_engine:
            entry["source_engine"] = str(source_engine)
        if fire_mode:
            entry["fire_mode"] = str(fire_mode)
        _attach_quality_fields(
            entry,
            spread_bps=spread_bps,
            slippage_bps=slippage_bps,
            volatility_atr_pct=volatility_atr_pct,
            volatility_zone=volatility_zone,
            vol_state=vol_state,
            exit_vol_state=exit_vol_state,
            entry_reason=entry_reason,
            exit_reason=exit_reason,
            opener=opener,
        )
        if is_close:
            _attach_close_outcome_fields(entry, opener)

        trades.append(entry)
        _save(trades)
        return trade_id


def _round_optional(value: Optional[float], digits: int = 4) -> Optional[float]:
    if value is None:
        return None
    try:
        return round(float(value), digits)
    except (TypeError, ValueError):
        return None


def _attach_quality_fields(
    entry: dict,
    *,
    spread_bps: Optional[float] = None,
    slippage_bps: Optional[float] = None,
    volatility_atr_pct: Optional[float] = None,
    volatility_zone: Optional[str] = None,
    vol_state: Optional[str] = None,
    exit_vol_state: Optional[str] = None,
    entry_reason: str = "",
    exit_reason: str = "",
    opener: Optional[dict] = None,
) -> None:
    """Persist Phase 2-C per-symbol quality fields for major alts."""
    symbol = str(entry.get("symbol") or "").upper()
    tier = classify_symbol_tier(symbol) if symbol else ""
    inherited = opener or {}
    if tier:
        entry["symbol_tier"] = tier

    # Keep exit attribution for every symbol.  Major-alt quality fields add
    # richer context below, but BTC and other tiers still need an auditable
    # close reason in trade_log.
    if entry_reason or inherited.get("entry_reason"):
        entry["entry_reason"] = str(entry_reason or inherited.get("entry_reason", ""))
    if exit_reason:
        entry["exit_reason"] = str(exit_reason)

    # IMP-356: volatility_atr_pct/zone 을 전 심볼(BTC 포함) 기록 — MFE-path 분석의 regime 축.
    # 기존엔 MAJOR_ALT 만 저장(아래 게이트) → BTC volatility_zone 누락으로 engine×vol 분석 불가.
    # major-alt 전용 quality 필드(quality_schema/spread/slippage)는 아래 게이트 그대로 유지.
    # OFF 시 이 블록 skip → MAJOR_ALT 만 저장하는 기존 동작 100% 보존(회귀 0).
    from engine.learn.review.mfe_path_observer import mfe_path_observer_enabled
    if mfe_path_observer_enabled():
        if "volatility_atr_pct" not in entry:
            entry["volatility_atr_pct"] = _round_optional(
                volatility_atr_pct
                if volatility_atr_pct is not None
                else inherited.get("volatility_atr_pct")
            )
        if "volatility_zone" not in entry:
            entry["volatility_zone"] = str(
                volatility_zone
                if volatility_zone is not None and volatility_zone != ""
                else inherited.get("volatility_zone", "")
            )
        # AB-0026 D1: **진입시점** vol_state(calm/normal/elevated/panic). 전 심볼 기록
        # (volatility_zone 과 동축) → cohort_performance_report --by vol_state 가능.
        # ⚠️ 범위(Codex S2): 이건 entry-time 값 → **D5 사이징·AB-0031 진입게이트** 검증엔 정합.
        # **D6 청산게이트**(chandelier/partial/maxhold)는 *청산시점* vol_state 를 보므로 이 필드로
        # 검증 불가(별도 exit_vol_state 필요). D8 은 regime 기반(--by regime). opener 보유 시 close 상속.
        _vs = (vol_state if vol_state else inherited.get("vol_state", ""))
        if "vol_state" not in entry and _vs:
            entry["vol_state"] = str(_vs)
        # AB-0027 D6: **청산시점** vol_state(exit_vol_state) — close 레코드에만 기록.
        # ⚠️ opener 상속 금지(이건 *청산 순간* 값, entry-time vol_state 와 별개). D6 청산게이트
        # (chandelier/partial/maxhold)는 position_monitor.vol_state_by_symbol 의 청산시점 값을 보므로
        # entry-time vol_state 로는 enforce 방향 검증 불가 → 별도 필드. cohort --by exit_vol_state.
        # opener(진입)에는 exit_vol_state 가 None 으로만 들어와 미기록 → 진입/청산 분리 보존.
        # Codex S3 하드닝: caller 규율(only _log_exit 가 전달)에 더해 callee 도 close-only 를 구조
        # 강제 — exit_reason 부재(=opener/비청산)면 exit_vol_state 무시. _log_exit 는 모든 close
        # 경로에서 exit_reason 을 non-empty(FULL_CLOSE/PARTIAL_CLOSE fallback)로 보장하므로 회귀 0.
        if "exit_vol_state" not in entry and exit_vol_state and exit_reason:
            entry["exit_vol_state"] = str(exit_vol_state)

    if symbol not in MAJOR_ALT_QUALITY_SYMBOLS:
        return

    entry["quality_schema"] = _QUALITY_SCHEMA
    entry["quality_symbol"] = symbol
    entry["spread_bps"] = _round_optional(
        spread_bps if spread_bps is not None else inherited.get("spread_bps")
    )
    slip_key = "exit_slippage_bps" if exit_reason else "entry_slippage_bps"
    entry[slip_key] = _round_optional(slippage_bps)
    if exit_reason and "entry_slippage_bps" in inherited:
        entry["entry_slippage_bps"] = inherited.get("entry_slippage_bps")
    entry["volatility_atr_pct"] = _round_optional(
        volatility_atr_pct
        if volatility_atr_pct is not None
        else inherited.get("volatility_atr_pct")
    )
    entry["volatility_zone"] = str(
        volatility_zone
        if volatility_zone is not None and volatility_zone != ""
        else inherited.get("volatility_zone", "")
    )
    entry["entry_reason"] = str(entry_reason or inherited.get("entry_reason", ""))
    entry["exit_reason"] = str(exit_reason or "")


def _attach_close_outcome_fields(entry: dict, opener: Optional[dict]) -> None:
    if opener is None:
        return
    pnl = _compute_pnl_pct(opener, entry)
    entry["pnl_pct"] = round(pnl, 4)
    if pnl > 0:
        entry["outcome"] = "win"
    elif pnl < 0:
        entry["outcome"] = "loss"
    else:
        entry["outcome"] = "breakeven"
    r_multiple = _compute_r_multiple(opener, entry)
    if r_multiple is not None:
        entry["r_multiple"] = round(r_multiple, 4)


def get_trades(symbol: Optional[str] = None) -> list:
    trades = _load()
    if symbol:
        return [t for t in trades if t["symbol"] == symbol.upper()]
    return trades


def get_open_positions() -> list:
    """Return all unmatched opening trades (active positions)."""
    trades = _load()
    return [
        t for t in trades
        if t.get("pair_id") is None
        and t["side"] in ("BUY", "SELL")
        and t.get("direction") in ("LONG", "SHORT")
        # An opener: BUY for LONG, SELL for SHORT
        and (
            (t["direction"] == "LONG" and t["side"] == "BUY")
            or (t["direction"] == "SHORT" and t["side"] == "SELL")
        )
    ]


def _compute_pnl_pct(opener: dict, closer: dict) -> float:
    """Compute P&L % for a matched pair, net of fees.

    Fees are stored in each record's ``fee`` field (absolute USDT amount).
    If fee data is absent the calculation degrades to gross price-based P&L.
    """
    op = float(opener.get("price") or 0)
    cp = float(closer.get("price") or 0)
    qty = float(opener.get("qty") or 0)
    if op <= 0:
        return 0.0
    if opener["direction"] == "LONG":
        gross_pnl = (cp - op) * qty
    else:  # SHORT
        gross_pnl = (op - cp) * qty
    buy_fee = float(opener.get("fee") or 0)
    sell_fee = float(closer.get("fee") or 0)
    net_pnl = gross_pnl - buy_fee - sell_fee
    notional = op * qty if qty > 0 else op
    return net_pnl / notional * 100 if notional > 0 else 0.0


def get_stats() -> dict:
    """Compute overall performance statistics from closed pairs."""
    trades = _load()
    if not trades:
        return {
            "n_total": 0, "n_closed": 0, "n_open": 0,
            "win_rate": 0.0, "avg_return": 0.0,
            "best_trade": None, "worst_trade": None,
            "mdd": 0.0, "total_pnl": 0.0,
            "closed_trades": [],
        }

    opener_map: dict = {}
    for t in trades:
        if (t["direction"] == "LONG" and t["side"] == "BUY") or \
           (t["direction"] == "SHORT" and t["side"] == "SELL"):
            opener_map[t["id"]] = t

    closed = []
    for t in trades:
        is_closer = (
            (t["direction"] == "LONG" and t["side"] == "SELL") or
            (t["direction"] == "SHORT" and t["side"] == "BUY")
        )
        if is_closer and t.get("pair_id") and t["pair_id"] in opener_map:
            opener = opener_map[t["pair_id"]]
            pnl = _compute_pnl_pct(opener, t)
            closed.append({
                "symbol": t["symbol"],
                "direction": t["direction"],
                "open_ts": opener["ts"],
                "close_ts": t["ts"],
                "open_price": opener["price"],
                "close_price": t["price"],
                "qty": opener["qty"],
                "pnl_pct": round(pnl, 2),
                "win": pnl > 0,
                "signal": opener.get("signal", ""),
            })

    open_count = sum(
        1 for t in trades
        if t.get("pair_id") is None
        and (
            (t["direction"] == "LONG" and t["side"] == "BUY") or
            (t["direction"] == "SHORT" and t["side"] == "SELL")
        )
    )

    n_closed = len(closed)
    n_total = len(trades)

    if n_closed == 0:
        return {
            "n_total": n_total, "n_closed": 0, "n_open": open_count,
            "win_rate": 0.0, "avg_return": 0.0,
            "best_trade": None, "worst_trade": None,
            "mdd": 0.0, "total_pnl": 0.0,
            "closed_trades": [],
        }

    wins = [c for c in closed if c["win"]]
    pnls = [c["pnl_pct"] for c in closed]
    win_rate = len(wins) / n_closed * 100
    avg_return = sum(pnls) / n_closed
    total_pnl = sum(pnls)

    best = max(closed, key=lambda c: c["pnl_pct"])
    worst = min(closed, key=lambda c: c["pnl_pct"])

    # Max drawdown on equity curve
    equity = 100.0
    peak = 100.0
    max_dd = 0.0
    for c in sorted(closed, key=lambda c: c["close_ts"]):
        equity *= 1 + c["pnl_pct"] / 100
        if equity > peak:
            peak = equity
        dd = (peak - equity) / peak * 100
        if dd > max_dd:
            max_dd = dd

    return {
        "n_total": n_total,
        "n_closed": n_closed,
        "n_open": open_count,
        "win_rate": round(win_rate, 1),
        "avg_return": round(avg_return, 2),
        "best_trade": {"symbol": best["symbol"], "pnl_pct": best["pnl_pct"]},
        "worst_trade": {"symbol": worst["symbol"], "pnl_pct": worst["pnl_pct"]},
        "mdd": round(max_dd, 2),
        "total_pnl": round(total_pnl, 2),
        "closed_trades": closed,
    }


def get_daily_pnl() -> float:
    """Sum of P&L % for trades closed today (KST)."""
    today = today_kst()
    trades = _load()
    opener_map = {t["id"]: t for t in trades}
    total = 0.0
    for t in trades:
        is_closer = (
            (t.get("direction") == "LONG" and t["side"] == "SELL") or
            (t.get("direction") == "SHORT" and t["side"] == "BUY")
        )
        if is_closer and t["ts"][:10] == today and t.get("pair_id"):
            opener = opener_map.get(t["pair_id"])
            if opener:
                total += _compute_pnl_pct(opener, t)
    return round(total, 2)


def _compute_r_multiple(opener: dict, closer: dict) -> Optional[float]:
    """매칭 쌍에서 R배수 계산.

    R = (exit_price - entry_price) / |entry_price - stop_loss|  for LONG
      = (entry_price - exit_price) / |stop_loss - entry_price|  for SHORT

    stop_loss 없으면 None 반환.
    """
    try:
        # Step0 (2026-05-30): 초기 진입가·초기 SL 우선(불변). 없으면 구 레코드 fallback.
        entry_price = float(
            opener.get("initial_entry_price", opener.get("price", 0)) or 0
        )
        exit_price = float(closer.get("price", 0))
        stop_loss = opener.get("initial_stop_loss", opener.get("stop_loss"))
        direction = closer.get("direction", "")
    except (TypeError, ValueError):
        return None

    if stop_loss is None:
        return None
    try:
        sl = float(stop_loss)
    except (TypeError, ValueError):
        return None

    risk = abs(entry_price - sl)
    if risk <= 0 or entry_price <= 0:
        return None

    if direction == "LONG":
        return (exit_price - entry_price) / risk
    elif direction == "SHORT":
        return (entry_price - exit_price) / risk
    return None


# ── IMP-347: Kelly R-history 위생(hygiene) 플래그 ────────────────────────────
def _kelly_rhistory_hygiene_enabled() -> bool:
    """net-R + (옵션)window 로 Kelly R-history 정화. default ON(정합성 수정 — gross 는 fee drag
    를 숨겨 사이징 오염). OFF=긴급 롤백(legacy gross 전체)."""
    raw = (os.getenv("CRYPTO_KELLY_RHISTORY_HYGIENE_ENABLED", "1") or "").strip().lower()
    return raw not in ("0", "false", "no", "off", "")


def _kelly_rhistory_lookback_days() -> int:
    """Kelly R-history close_ts lookback(일). 0=무제한(default OFF). self_evolution 의
    CRYPTO_EVOLVE_LOOKBACK_DAYS 와 별개(표본 게이트가 달라 분리)."""
    try:
        return max(0, int(os.getenv("CRYPTO_KELLY_RHISTORY_LOOKBACK_DAYS", "0")))
    except (TypeError, ValueError):
        return 0


def _kelly_rhistory_min_ts() -> str:
    return (os.getenv("CRYPTO_KELLY_RHISTORY_MIN_TS", "") or "").strip()


def _kelly_rhistory_require_trade_style() -> bool:
    """opener.trade_style 부여(계측) 포지션만 학습 — 레거시 미계측 제외. default OFF
    (켜면 표본 급감 → Kelly fallback; 대표님 승인 시에만)."""
    raw = (os.getenv("CRYPTO_KELLY_RHISTORY_REQUIRE_TRADE_STYLE", "0") or "").strip().lower()
    return raw in ("1", "true", "yes", "on")


def _norm_trade_style(x) -> str:
    """trade_style 정규화 (str/enum/None → lower 문자열).

    Codex S2: 프로젝트 SSOT(trade_style_policy.coerce_to_valid_style)대로 enum 은 ``str(enum)``
    이 'TradeStyle.DAY' 라 그대로 .lower() 하면 'day' cell 과 불일치 → 조용한 engine-pool 퇴행.
    enum 이면 ``.value`` 우선 추출 후 정규화(문자열 입력은 byte-identical no-op)."""
    v = getattr(x, "value", x)
    return str(v).strip().lower() if v is not None else ""


def _r_history_from_positions(
    trades: list, signal_name: str, limit: int = 200, symbol: Optional[str] = None,
    *, venue: Optional[str] = None, trade_style: Optional[str] = None,
) -> List[float]:
    """IMP-304/347: **포지션 단위** R배수 이력 (partial+full 1포지션 병합 = 이중계상 차단).

    구버그: closer 마다 R 을 추가해 partial+final 거래가 R 2샘플로 Kelly 사이징에 주입(double-count).
    수정: `position_reconstructor.reconstruct_positions` (병합, 학습 SSOT) 사용 → 1청산포지션 = R 1개.
    close_ts 시간순, 최신 limit.

    IMP-347 (Codex S1): hygiene ON(default) → **net-R(r_multiple_net, fee 반영)** + Kelly 전용
    window/require_trade_style(default OFF) 를 `build_learning_positions` 공용 경로로 적용
    (self_evolution 과 동일 정화 SSOT). hygiene OFF → 기존 gross(r_multiple) 전체(긴급 롤백).
    두 경로 모두 fill_artifact 가드 적용(IMP-337).
    """
    if not trades:
        return []
    hygiene = _kelly_rhistory_hygiene_enabled()
    try:
        if hygiene:
            from engine.learn.review.position_reconstructor import build_learning_positions
            positions = build_learning_positions(
                trades,
                venue=venue,  # IMP-354: active venue 만(paper↔binance_virtual net-R 혼입 차단)
                lookback_days=_kelly_rhistory_lookback_days(),
                min_ts=_kelly_rhistory_min_ts(),
                require_trade_style=_kelly_rhistory_require_trade_style(),
                apply_fill_guard=True,
            )
            r_attr = "r_multiple_net"
        else:
            from engine.learn.review.position_reconstructor import (
                apply_fill_artifact_guard,
                reconstruct_positions,
            )
            positions = apply_fill_artifact_guard(
                reconstruct_positions(trades, venue=venue).positions  # IMP-354
            )
            r_attr = "r_multiple"
    except (NameError, AttributeError, ImportError, TypeError, KeyError) as exc:
        # 코드버그(position_reconstructor rename→ImportError, .positions/CleanPosition 계약
        # 드리프트→AttributeError 등)는 ERROR 로 명시 표면화(0-A·per-case). reconstruct_positions
        # /build_learning_positions 는 정상 trade 데이터를 .get/_f/isinstance/math.isfinite 로
        # 내부 흡수하므로(데이터 부족은 빈 positions→[]) 이 except 엔 주로 코드버그가 도달한다.
        # ⚠️ 단 _load() 가 row 의 dict 여부를 보장하진 않아 corrupt ledger(non-dict row)의
        # AttributeError 도 드물게 들어올 수 있어 메시지는 "code bug or corrupt ledger" 로 정직히
        # 표기(Codex S2). re-raise 는 안 함: []→Kelly min_sample 미충족→base size 는 안전한 설계
        # 폴백이고, 히스토리 결함으로 전 엔진 진입을 abort 하는 건 과도(sizing enhancement,
        # 안전게이트 아님). silent Kelly 전역 비활성을 ERROR 로 가시화하는 loud-graceful.
        logger.error(
            "[kelly_r_history] reconstruct failed (code bug or corrupt ledger row) — "
            "Kelly disabled→base size: %s", exc,
        )
        return []
    except Exception:  # noqa: BLE001 — 데이터/ts-parse 등 예기치 못한 이상만 방어적 빈(base size)
        return []
    sym_u = symbol.upper() if symbol else None
    style_u = _norm_trade_style(trade_style)  # Codex S2: enum-safe
    rows = []  # (close_ts, r, pos_style)
    for p in positions:
        if signal_name and (getattr(p, "signal", "") or "") != signal_name:
            continue
        if sym_u and (getattr(p, "symbol", "") or "").upper() != sym_u:
            continue
        r = getattr(p, r_attr, None)
        if r is not None:
            rows.append((
                getattr(p, "close_ts", "") or "",
                round(float(r), 4),
                _norm_trade_style(getattr(p, "trade_style", "")),  # S5(P2-1), enum-safe
            ))
    rows.sort(key=lambda x: x[0])  # close_ts 오름차순(오래된→최신)

    def _truncate(lst: List[float]) -> List[float]:
        return lst[-limit:] if (limit and len(lst) > limit) else lst

    # style-separation S5(P2-1): style 미지정 → engine-pool(기존 거동 byte-identical).
    if not style_u:
        return _truncate([r for _, r, _ in rows])

    # (engine, style) cell 분할. Breakdown/TrendPullback 은 한 엔진명으로 scalp~swing 을 동적
    # emit → 엔진명만 keyed 시 R-history 가 style 혼합 pooling = Kelly sizing EV 오염(Codex S2).
    # cell 표본 ≥ Kelly min_sample 이면 style-cell 사용, 미달이면 engine-pool 폴백(표본 starve
    # 회피 — 봇 ON cohort 누적 전까지 현행 거동 유지 = 순수 additive). limit 은 선택 풀에 적용.
    from trade.entry.kelly_sizing import kelly_min_sample
    style_rs = [r for _, r, s in rows if s == style_u]
    if len(style_rs) >= kelly_min_sample():
        return _truncate(style_rs)
    return _truncate([r for _, r, _ in rows])


def get_pnl_r_history_by_signal(
    signal_name: str,
    limit: int = 200,
    symbol: Optional[str] = None,
    *,
    trade_style: Optional[str] = None,
) -> List[float]:
    """signal_name(engine_name) 기준 R배수 이력 — Kelly 동적 사이징 입력용.

    IMP-051 → IMP-304 → IMP-347: 포지션 단위(partial+full 병합) net-R(hygiene ON). `_r_history_from_positions` 위임.
    IMP-354 → **L3-b(2026-07-06)**: 학습 venue = **resolve_learning_venue**(paper 고정) 로 R-history 구성 —
    런타임 binance_virtual 가짜SL net-R(IMP-352)을 Kelly 사이징에 미혼입. EV p_win(win_prior)과 동일 SSOT.
    S5(P2-1): ``trade_style`` 지정 시 (signal, style) cell 분할 — cell 표본<min_sample 이면
    engine-pool 폴백(starve 회피). None=기존 engine-pool(byte-identical).
    """
    from engine.learn.review.ledger_venue import resolve_learning_venue
    return _r_history_from_positions(
        _load(), signal_name, limit=limit, symbol=symbol,
        venue=resolve_learning_venue(), trade_style=trade_style,
    )


def get_pnl_r_history_status_by_signal(
    signal_name: str,
    limit: int = 200,
    symbol: Optional[str] = None,
) -> dict:
    """IMP-347 관측성(read-only 진단): Kelly R-history 정화 단계별 카운트 + 요약.

    silent fallback 방지 — net-R/window 로 표본이 줄어 Kelly 가 fallback(min_sample 미충족)
    으로 떨어지는지 가시화한다. 정책/사이징 변경 없음(순수 조회).
    """
    from trade.entry.kelly_sizing import kelly_min_sample
    from engine.learn.review.position_reconstructor import (
        apply_fill_artifact_guard,
        reconstruct_positions,
    )
    trades = _load()
    hygiene = _kelly_rhistory_hygiene_enabled()
    r_attr = "r_multiple_net" if hygiene else "r_multiple"
    sym_u = symbol.upper() if symbol else None
    status: dict = {
        "signal": signal_name, "symbol": symbol,
        "hygiene_enabled": hygiene, "r_basis": r_attr,
        "lookback_days": _kelly_rhistory_lookback_days() if hygiene else 0,
        "min_ts": _kelly_rhistory_min_ts() if hygiene else "",
        "require_trade_style": _kelly_rhistory_require_trade_style() if hygiene else False,
        "min_sample": kelly_min_sample(),
    }
    from engine.learn.review.ledger_venue import resolve_learning_venue
    _venue = resolve_learning_venue()  # L3-b: Kelly R-history(get_pnl_r_history_by_signal)와 동일 venue
    try:
        all_pos = reconstruct_positions(trades, venue=_venue).positions
        status["n_reconstructed"] = len(all_pos)
        r_list = _r_history_from_positions(
            trades, signal_name, limit=limit, symbol=symbol, venue=_venue,
        )
        status["n_signal_r"] = len(r_list)
        status["meets_min_sample"] = len(r_list) >= kelly_min_sample()
        status["avg_r"] = round(sum(r_list) / len(r_list), 4) if r_list else None
        # signal-matched (window 전, 가드만) 비교용 — window/net 으로 줄어든 폭 가시화
        guarded = apply_fill_artifact_guard(all_pos)
        n_sig_guarded = sum(
            1 for p in guarded
            if (not signal_name or (getattr(p, "signal", "") or "") == signal_name)
            and (not sym_u or (getattr(p, "symbol", "") or "").upper() == sym_u)
            and getattr(p, r_attr, None) is not None
        )
        status["n_signal_guarded_prewindow"] = n_sig_guarded
    except Exception as exc:  # noqa: BLE001
        status["error"] = repr(exc)
    return status


def get_stats_by_engine() -> dict:
    """IMP-064b: 엔진별 PF/WR/P&L 집계.

    Returns:
        {
          engine_name (str): {
            "n_closed": int,
            "wins": int,
            "losses": int,
            "win_rate": float (%),
            "total_pnl_pct": float,
            "avg_r": float | None,
            "profit_factor": float | None,  # None when no losses (undefined)
          },
          ...
        }

    "unknown" / empty signal 은 별도 키로 묶는다.

    IMP-305: **포지션 단위(reconstructor)** 집계 — partial+final 을 1거래로 병합(이중집계 차단).
    구버그: closer 마다 n_closed+1 → partial+full=2거래로 승률·거래수·PF 왜곡.
    """
    trades = _load()
    if not trades:
        return {}
    from engine.learn.review.position_reconstructor import reconstruct_positions, clean_stats_by_cell
    from engine.learn.review.ledger_venue import resolve_active_venue
    # IMP-354: /stats 도 active venue 기준(paper 활성 시 과거 binance_virtual 통계 미혼입).
    positions = reconstruct_positions(trades, venue=resolve_active_venue()).positions
    cells = clean_stats_by_cell(positions, by_regime=False)  # {engine: clean_stats(...)}
    out = {}
    for engine, st in cells.items():
        pf = st.get("profit_factor")
        # reconstructor 빈-signal 센티넬 "UNKNOWN" → 기존 계약 키 "unknown" 정규화.
        key = "unknown" if (not engine or engine == "UNKNOWN") else engine
        out[key] = {
            "n_closed": int(st.get("n_closed", 0) or 0),
            "wins": int(st.get("n_wins", 0) or 0),
            "losses": int(st.get("n_losses", 0) or 0),
            "win_rate": st.get("win_rate", 0.0),
            "total_pnl_pct": st.get("total_pnl_pct", 0.0),
            "avg_r": round(st["avg_r"], 3) if st.get("avg_r") is not None else None,
            # clean_stats 는 무손실 시 inf → 소비처(/stats)는 None 을 "—" 로 표시.
            "profit_factor": (round(pf, 2) if pf is not None and pf != float("inf") else None),
        }
    return out


class TradeLogger:
    """Instance-based wrapper around the module-level trade log functions.

    Adds in-memory MFE/MAE tracking per open position.
    The underlying JSON log file is configurable via ``log_path``.

    Parameters
    ----------
    log_path:
        Path to the JSON trade log file.  Defaults to the module-level
        ``_LOG_PATH`` (``data/trade_log.json``).
    """

    def __init__(self, log_path: Optional[Path] = None) -> None:
        self._log_path: str = str(log_path) if log_path is not None else _LOG_PATH
        # L-A (2026-07-12): 락 단일화 SSOT — 인스턴스도 모듈 `_LOG_LOCK` 동일 객체를 공유한다.
        # 이유: log_path=None(라이브 봇 싱글톤)이면 self._log_path == _LOG_PATH 로 같은
        # trade_log.json 을 모듈 log_trade(exit_accounting/scan_helpers)와 인스턴스 log_trade/
        # merge 가 동시에 read-modify-write 한다. 별도 RLock 두 개면 상호배제가 안 돼
        # concurrent lost write·pair_id clobber 가 난다 → 하나의 락으로 통일해 원천 제거.
        # log_path 가 기본과 다를 때(테스트 tmp_path 등)는 서로 다른 파일을 같은 락으로
        # 직렬화하는 과보호일 뿐 무해(정확성 불변). 프로세스-로컬 RLock 이라 xdist 프로세스
        # 격리에도 영향 없음.
        self._lock = _LOG_LOCK
        # key: symbol (upper), value: {"entry_price": float, "side": str,
        #                               "mfe_pct": float, "mae_pct": float}
        self._open_positions: Dict[str, dict] = {}
        # IMP-303: MFE/MAE 디스크 영속 경로 — 재시작 시 복원(in-memory만이라 재시작 가로지른
        # 포지션의 MFE/MAE 가 0 으로 리셋 → trade_log mfe/mae 오염 → P4 counterfactual·학습 왜곡).
        self._excursions_path: str = str(Path(self._log_path).parent / "open_excursions.json")
        self._load_excursions()

    def _load_excursions(self) -> None:
        """IMP-303: 부팅 시 보유 포지션 MFE/MAE 복원 (fail-soft — 실패해도 빈 dict)."""
        try:
            p = Path(self._excursions_path)
            if not p.exists():
                return
            data = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                for sym, v in data.items():
                    if isinstance(v, dict) and "entry_price" in v:
                        self._open_positions[str(sym).upper()] = {
                            "entry_price": float(v.get("entry_price", 0.0) or 0.0),
                            "side": str(v.get("side", "")),
                            "mfe_pct": float(v.get("mfe_pct", 0.0) or 0.0),
                            "mae_pct": float(v.get("mae_pct", 0.0) or 0.0),
                        }
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            logger.warning("[trade_logger] excursions load failed (non-fatal): %s", exc)

    def _persist_excursions(self) -> None:
        """IMP-303: _open_positions(MFE/MAE) 원자적 디스크 저장 (lock 보유 중 호출, fail-soft)."""
        try:
            p = Path(self._excursions_path)
            p.parent.mkdir(parents=True, exist_ok=True)
            tmp = p.with_suffix(p.suffix + ".tmp")
            tmp.write_text(json.dumps(self._open_positions, ensure_ascii=False), encoding="utf-8")
            tmp.replace(p)
        except OSError as exc:
            logger.warning("[trade_logger] excursions persist failed (non-fatal): %s", exc)

    # ------------------------------------------------------------------
    # Internal helpers (instance-scoped log file)
    # ------------------------------------------------------------------

    def _load(self) -> list:
        if not os.path.exists(self._log_path):
            return []
        try:
            with open(self._log_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, list) else []
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("TradeLogger load failed: %s", exc)
            return []

    def _save(self, trades: list) -> None:
        os.makedirs(os.path.dirname(self._log_path) or ".", exist_ok=True)
        tmp = self._log_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(trades, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self._log_path)

    # ------------------------------------------------------------------
    # Public API — mirrors module-level functions
    # ------------------------------------------------------------------

    def active_opener_keys(self, symbol: str, direction: str) -> dict:
        """IMP-280 3c: 현재 열린 포지션의 trade_log opener 키 — response_log join 용.

        newest 미매칭 opener(symbol·direction·pair_id None·open-side) → {pair_id(=opener id),
        decision_id}. 없으면 {}. read-only(주문/상태 무영향). 청산 처리 *전*에 호출해야
        opener 의 pair_id 가 아직 None 이라 매칭됨(서브에이전트 ordering 주의).
        """
        sym = str(symbol or "").strip().upper()
        dir_u = str(direction or "").strip().upper()
        open_side = "BUY" if dir_u == "LONG" else "SELL"
        with self._lock:
            trades = self._load()
        openers = [
            t for t in trades
            if t.get("symbol") == sym and t.get("direction") == dir_u
            and t.get("pair_id") is None and t.get("side") == open_side
        ]
        if not openers:
            return {}
        o = openers[-1]
        return {"pair_id": o.get("id"), "decision_id": o.get("decision_id")}

    def log_trade(
        self,
        symbol: str,
        side: str,
        direction: str,
        qty: float,
        price: float,
        stop_loss: Optional[float] = None,
        tp1: Optional[float] = None,
        tp2: Optional[float] = None,
        signal: str = "",
        mode: str = "paper",
        note: str = "",
        fee: Optional[float] = None,
        spread_bps: Optional[float] = None,
        slippage_bps: Optional[float] = None,
        trigger_price: Optional[float] = None,
        fill_vs_trigger_bps: Optional[float] = None,
        entry_trigger_price: Optional[float] = None,
        volatility_atr_pct: Optional[float] = None,
        volatility_zone: Optional[str] = None,
        vol_state: Optional[str] = None,
        exit_vol_state: Optional[str] = None,
        entry_reason: str = "",
        exit_reason: str = "",
        regime: str = "",
        decision_id: str = "",
        entry_mode: str = "",
        size_mult: Optional[float] = None,
        sl_basis: str = "",
        leverage: Optional[int] = None,
        trade_style: Optional[str] = None,
        entry_trade_style: Optional[str] = None,
        entry_score: Optional[int] = None,
        strategy_id: str = "",
        source_engine: str = "",
        fire_mode: str = "",
    ) -> str:
        """Record a trade. Returns the generated trade id.

        Also registers the position in ``_open_positions`` for MFE/MAE
        tracking when it is an opening trade, and writes MFE/MAE into
        the closing trade record when it is a closing trade.
        """
        with self._lock:
            trades = self._load()
            trade_id = uuid.uuid4().hex[:8]
            ts = iso_now_kst()

            sym = symbol.strip().upper()
            dir_u = direction.strip().upper()
            side_u = side.strip().upper()

            is_long_open = dir_u == "LONG" and side_u == "BUY"
            is_long_close = dir_u == "LONG" and side_u == "SELL"
            is_short_open = dir_u == "SHORT" and side_u == "SELL"
            is_short_close = dir_u == "SHORT" and side_u == "BUY"
            is_open = is_long_open or is_short_open
            is_close = is_long_close or is_short_close
            is_partial_close = is_close and str(note or "").lower() == "partial_close"

            pair_id = None
            opener: Optional[dict] = None
            if is_close:
                # IMP-354: 같은 venue(mode) opener 만 매칭(cross-venue pair 차단, Codex S1).
                openers = [
                    t for t in trades
                    if t["symbol"] == sym
                    and t["direction"] == dir_u
                    and t.get("pair_id") is None
                    and t["side"] == ("BUY" if dir_u == "LONG" else "SELL")
                    and t.get("mode") == mode
                ]
                if openers:
                    opener = openers[-1]
                    if not is_partial_close:
                        opener["pair_id"] = trade_id
                    pair_id = opener["id"]

            entry: dict = {
                "id": trade_id,
                "ts": ts,
                "symbol": sym,
                "side": side_u,
                "direction": dir_u,
                "qty": round(float(qty), 6),
                "price": round(float(price), 4),
                "signal": signal,
                "mode": mode,
                "note": note,
                "pair_id": pair_id,
                "build_id": current_build_id(),  # Phase 2: 버전 귀속 stamp (version_log SSOT)
            }
            if stop_loss is not None:
                entry["stop_loss"] = round(float(stop_loss), 4)
            if tp1 is not None:
                entry["tp1"] = round(float(tp1), 4)
            if tp2 is not None:
                entry["tp2"] = round(float(tp2), 4)
            if fee is not None:
                entry["fee"] = round(float(fee), 8)
            if is_close and trigger_price is not None:
                entry["trigger_price"] = round(float(trigger_price), 4)
                if fill_vs_trigger_bps is None:  # IMP-310: SSOT auto-derive (trigger 넘긴 모든 close 커버)
                    fill_vs_trigger_bps = compute_fill_vs_trigger_bps(price, trigger_price)
            if is_close and fill_vs_trigger_bps is not None:
                entry["fill_vs_trigger_bps"] = round(float(fill_vs_trigger_bps), 4)
            # IMP-372 (2026-06-27): opener entry-side artifact 측정 — 진입 체결가 vs 진입시점 live mark.
            # close-side fill_vs_trigger 의 entry 대칭(동일 SSOT 산식). 재구성기가 이 값으로
            # '진입 stale 가짜 win'(괴리 큼)과 '정상 빠른 스캘프 TP1 win'(괴리≈slippage)을 직접 변별
            # → 시간창(60s) 단독 의존 제거. entry_trigger_price None(레거시/mark 부재)이면 미기록.
            if is_open and entry_trigger_price is not None:
                _e_bps = compute_fill_vs_trigger_bps(price, entry_trigger_price)
                if _e_bps is not None:
                    entry["entry_trigger_price"] = round(float(entry_trigger_price), 4)
                    entry["entry_fill_vs_trigger_bps"] = round(float(_e_bps), 4)
            # Step0 (2026-05-30): R-multiple 오염 차단 — 개시 시 불변 기준 보존.
            if is_open:
                entry["initial_entry_price"] = round(float(price), 4)
                if stop_loss is not None:
                    entry["initial_stop_loss"] = round(float(stop_loss), 4)
            # Step1 (2026-05-30): 체결 시점 학습 regime 셀 기록.
            if is_open and regime:
                entry["regime"] = regime
            # IMP-280 (3a): 경험 체인 join 키 — entry_decisions ↔ trade_log 연결.
            if is_open and decision_id:
                entry["decision_id"] = decision_id
            # IMP-280 (3b): SEQ 진입 모드/사이즈 배수 (이미 계산되나 버려지던 결정 메타).
            if is_open and entry_mode:
                entry["entry_mode"] = entry_mode
            if is_open and size_mult is not None:
                entry["size_mult"] = round(float(size_mult), 4)
            # IMP-280 (3d): 실집행 stop 의 정직한 basis 라벨 (atr/pct/liq/swing/combined:…/persona_atr).
            if is_open and sl_basis:
                entry["sl_basis"] = sl_basis
            # 대시보드 청산내역 표시용 — 레버리지·매매스타일 보존.
            # 청산 레코드의 값은 live position 에서 전달되어 scalp→swing 승격을 반영한다.
            if leverage is not None:
                try:
                    entry["leverage"] = int(leverage)
                except (TypeError, ValueError):
                    pass
            if trade_style:
                entry["trade_style"] = str(trade_style)
            # M-E (2026-07-12): 진입 시점 스타일 태그(신규 키·append-only·하위호환). 청산 레코드의
            # trade_style 은 승격 반영된 보유 스타일이라, 진입 SCALP≠보유 SWING 재귀속을 위해 진입
            # 태그를 별도 스탬프(exit 경로가 position.entry_trade_style.value 전달). 소비=Wave4 learn.
            if entry_trade_style:
                entry["entry_trade_style"] = str(entry_trade_style)
            # E5-잔여 (Wave3, 2026-07-12): 진입 시점 analysis_score 스탬프(신규 키·append-only·하위호환).
            # opener/close 레코드로 버려지던 entry_score 를 지금부터 축적해 calibrate 재측정 데이터 확보.
            # 소비=Wave4 재측정. 0=미채점도 유효(키 부재≠0). 상세=module log_trade 동일 주석.
            if entry_score is not None:
                try:
                    entry["entry_score"] = int(entry_score)
                except (TypeError, ValueError):
                    pass
            # P3-2 (S5 by_strategy): 전략 귀속 태그(진입 hook 이 signal.strategy_id/fire_mode 전달).
            # reconstructor 가 opener.strategy_id 를 CleanPosition 으로 carry → data_rollup by_strategy 집계.
            if strategy_id:
                entry["strategy_id"] = str(strategy_id)
            # 엔진 귀속 SSOT: scenario 단일경로 이후 signal="ZoneScenario" 로 붕괴한 발원 엔진을
            # 보존(진입 hook 이 signal.source_engine 전달). reconstructor 가 opener.source_engine 을
            # CleanPosition 으로 carry → data_rollup by_strategy 가 source_engine 우선 집계.
            if source_engine:
                entry["source_engine"] = str(source_engine)
            if fire_mode:
                entry["fire_mode"] = str(fire_mode)
            _attach_quality_fields(
                entry,
                spread_bps=spread_bps,
                slippage_bps=slippage_bps,
                volatility_atr_pct=volatility_atr_pct,
                volatility_zone=volatility_zone,
                vol_state=vol_state,
                exit_vol_state=exit_vol_state,
                entry_reason=entry_reason,
                exit_reason=exit_reason,
                opener=opener,
            )

            # MFE/MAE: embed into closing record, initialise for opening
            if is_open:
                side_key = "long" if dir_u == "LONG" else "short"
                self._open_positions[sym] = {
                    "entry_price": float(price),
                    "side": side_key,
                    "mfe_pct": 0.0,
                    "mae_pct": 0.0,
                }
                self._persist_excursions()  # IMP-303: 진입 즉시 영속(재시작 복원 기준점)
            elif is_close:
                pos = self._open_positions.get(sym)
                if pos is not None:
                    entry["mfe_pct"] = round(pos["mfe_pct"], 4)
                    entry["mae_pct"] = round(pos["mae_pct"], 4)
                    if not is_partial_close:
                        del self._open_positions[sym]
                        self._persist_excursions()  # IMP-303: 청산 시 제거 반영
                _attach_close_outcome_fields(entry, opener)

            trades.append(entry)
            self._save(trades)
            return trade_id

    def merge_addon_entry(
        self,
        *,
        symbol: str,
        direction: str,
        added_qty: float,
        added_price: float,
        stop_loss: Optional[float] = None,
        tp1: Optional[float] = None,
        tp2: Optional[float] = None,
        fee: Optional[float] = None,
        slippage_bps: Optional[float] = None,
    ) -> Optional[str]:
        """Merge a same-direction add-on fill into the active opener.

        Pyramiding/add-on orders are position increases, not independent active
        positions. Keeping one open trade row with weighted average price lets
        ledger audit compare trade_log, PositionStateStore, and broker quantity
        without creating a false duplicate-active-position finding.
        """
        sym = symbol.strip().upper()
        dir_u = direction.strip().upper()
        if dir_u not in {"LONG", "SHORT"}:
            return None
        try:
            add_qty = float(added_qty)
            add_price = float(added_price)
        except (TypeError, ValueError):
            return None
        if add_qty <= 0 or add_price <= 0:
            return None

        open_side = "BUY" if dir_u == "LONG" else "SELL"
        side_key = "long" if dir_u == "LONG" else "short"
        # IMP-354: add-on merge 는 opener 를 mutate → 같은 venue opener 만 후보(cross-venue
        # 병합 차단). resolve_active_venue()=None(필터 OFF/legacy)면 mode 조건 무시(백compat).
        from engine.learn.review.ledger_venue import resolve_active_venue
        _venue = resolve_active_venue()
        with self._lock:
            trades = self._load()
            openers = [
                t for t in trades
                if t.get("symbol") == sym
                and t.get("direction") == dir_u
                and t.get("pair_id") is None
                and t.get("side") == open_side
                and (_venue is None or t.get("mode") == _venue)
            ]
            if not openers:
                return None

            opener = openers[-1]
            try:
                old_qty = float(opener.get("qty") or 0.0)
                old_price = float(opener.get("price") or 0.0)
            except (TypeError, ValueError):
                return None
            if old_qty <= 0 or old_price <= 0:
                return None

            new_qty = old_qty + add_qty
            new_price = (
                (old_price * old_qty) + (add_price * add_qty)
            ) / new_qty
            opener["qty"] = round(new_qty, 6)
            opener["price"] = round(new_price, 4)
            # IMP-372 v2 (desync 차단, deep-review S2): opener.price 가 평단으로 바뀌면 leg1 기준
            # entry-side 괴리(entry_fill_vs_trigger_bps)는 더 이상 평단 진입을 안 가리킨다 → 무효화
            # (재구성기가 leg1 잔재로 stale 오판하지 않게). 재구성기는 addon_count>0 도 미판정.
            opener.pop("entry_fill_vs_trigger_bps", None)
            opener.pop("entry_trigger_price", None)
            opener["addon_count"] = int(opener.get("addon_count") or 0) + 1
            opener["addon_qty"] = round(
                float(opener.get("addon_qty") or 0.0) + add_qty,
                6,
            )
            opener["last_addon_price"] = round(add_price, 4)
            if stop_loss is not None:
                opener["stop_loss"] = round(float(stop_loss), 4)
            if tp1 is not None:
                opener["tp1"] = round(float(tp1), 4)
            if tp2 is not None:
                opener["tp2"] = round(float(tp2), 4)
            if fee is not None:
                opener["fee"] = round(
                    float(opener.get("fee") or 0.0) + float(fee),
                    8,
                )
                opener["addon_fee"] = round(
                    float(opener.get("addon_fee") or 0.0) + float(fee),
                    8,
                )
            if slippage_bps is not None:
                opener["last_addon_slippage_bps"] = round(float(slippage_bps), 4)

            tracked = self._open_positions.get(sym)
            if tracked is not None:
                tracked["entry_price"] = float(opener["price"])
                tracked["side"] = side_key
            else:
                self._open_positions[sym] = {
                    "entry_price": float(opener["price"]),
                    "side": side_key,
                    "mfe_pct": 0.0,
                    "mae_pct": 0.0,
                }
            self._persist_excursions()  # IMP-303: addon entry_price 갱신 영속

            self._save(trades)
            return str(opener.get("id") or "")

    def merge_ladder_leg_entry(
        self,
        *,
        symbol: str,
        direction: str,
        client_order_id: str,
        added_qty: float,
        added_price: float,
        fee: Optional[float] = None,
    ) -> Optional[str]:
        """IMP-284 ③-C: 분할진입 leg(leg2) 체결을 active opener 에 병합 — **client_order_id 멱등**.

        merge_addon_entry 와 구조는 같으나 (1) addon_count 를 올리지 않는다(계획된 분할 = 추매 아님),
        (2) client_order_id 기준 멱등 — 같은 leg 가 재호출돼도 qty/fee 를 다시 더하지 않는다(opener
        의 ladder_leg_ids 에 이미 있으면 no-op). lifecycle finalizer 의 exactly-once 보장 토대(Codex S1).

        Returns: opener id (병합 또는 이미 병합됨) / 후보 없거나 입력불량 시 None.
        """
        sym = symbol.strip().upper()
        dir_u = direction.strip().upper()
        coid = str(client_order_id or "").strip()
        if dir_u not in {"LONG", "SHORT"} or not coid:
            return None
        try:
            add_qty = float(added_qty)
            add_price = float(added_price)
        except (TypeError, ValueError):
            return None
        if add_qty <= 0 or add_price <= 0:
            return None

        open_side = "BUY" if dir_u == "LONG" else "SELL"
        side_key = "long" if dir_u == "LONG" else "short"
        from engine.learn.review.ledger_venue import resolve_active_venue
        _venue = resolve_active_venue()
        with self._lock:
            trades = self._load()
            # 멱등(Codex S1): 같은 venue·symbol·direction 의 **모든** trade(청산된 opener 포함)에서
            # 먼저 coid 기병합을 찾는다. opener 가 leg merge 후 청산(pair_id 세팅)되면 아래 active
            # opener 필터가 못 잡아 None 반환 → lifecycle 영구 defer + 재귀속 위험. 청산 후에도
            # "이미 병합됨"을 인지해야 exactly-once 복구가 완전.
            for t in trades:
                if (
                    t.get("symbol") == sym and t.get("direction") == dir_u
                    and t.get("side") == open_side
                    and (_venue is None or t.get("mode") == _venue)
                    and coid in (t.get("ladder_leg_ids") or [])
                ):
                    return str(t.get("id") or "")

            openers = [
                t for t in trades
                if t.get("symbol") == sym
                and t.get("direction") == dir_u
                and t.get("pair_id") is None
                and t.get("side") == open_side
                and (_venue is None or t.get("mode") == _venue)
            ]
            if not openers:
                return None

            opener = openers[-1]
            leg_ids = opener.get("ladder_leg_ids") or []
            try:
                old_qty = float(opener.get("qty") or 0.0)
                old_price = float(opener.get("price") or 0.0)
            except (TypeError, ValueError):
                return None
            if old_qty <= 0 or old_price <= 0:
                return None

            new_qty = old_qty + add_qty
            new_price = ((old_price * old_qty) + (add_price * add_qty)) / new_qty
            opener["qty"] = round(new_qty, 6)
            opener["price"] = round(new_price, 4)
            # IMP-372 v2 (desync 차단, deep-review S2): 평단 갱신 → leg1 entry-side 괴리 무효화
            # (재구성기는 ladder_leg_count>0 도 미판정). merge_addon_entry 와 대칭.
            opener.pop("entry_fill_vs_trigger_bps", None)
            opener.pop("entry_trigger_price", None)
            opener["ladder_leg_ids"] = list(leg_ids) + [coid]
            opener["ladder_leg_count"] = int(opener.get("ladder_leg_count") or 0) + 1
            opener["ladder_leg_qty"] = round(
                float(opener.get("ladder_leg_qty") or 0.0) + add_qty, 6)
            opener["last_ladder_leg_price"] = round(add_price, 4)
            if fee is not None:
                opener["fee"] = round(float(opener.get("fee") or 0.0) + float(fee), 8)

            tracked = self._open_positions.get(sym)
            if tracked is not None:
                tracked["entry_price"] = float(opener["price"])
                tracked["side"] = side_key
            else:
                self._open_positions[sym] = {
                    "entry_price": float(opener["price"]),
                    "side": side_key, "mfe_pct": 0.0, "mae_pct": 0.0,
                }
            self._persist_excursions()
            self._save(trades)
            return str(opener.get("id") or "")

    def update_position_price(self, symbol: str, mark_price: float, side: str) -> None:
        """Update MFE/MAE for an open position with the current mark price.

        Parameters
        ----------
        symbol:
            Trading pair, e.g. ``"BTCUSDT"``.
        mark_price:
            Current mark/last price.
        side:
            ``"long"`` or ``"short"`` (case-insensitive).
        """
        sym = symbol.strip().upper()
        side_l = side.strip().lower()

        with self._lock:
            pos = self._open_positions.get(sym)
            if pos is None:
                # Position not tracked yet — initialise lazily so callers
                # do not need to call log_trade first in tests.
                logger.debug(
                    "update_position_price: no open position for %s — skipping", sym
                )
                return

            entry_price = pos["entry_price"]
            if entry_price <= 0:
                return

            if side_l == "long":
                excursion_pct = (mark_price - entry_price) / entry_price * 100
            elif side_l == "short":
                excursion_pct = (entry_price - mark_price) / entry_price * 100
            else:
                logger.warning("update_position_price: unknown side '%s'", side)
                return

            _prev_mfe, _prev_mae = pos["mfe_pct"], pos["mae_pct"]
            pos["mfe_pct"] = max(pos["mfe_pct"], excursion_pct)
            pos["mae_pct"] = min(pos["mae_pct"], excursion_pct)
            # IMP-303: 새 극값일 때만 영속(매틱 write 줄임 + 재시작 복원).
            if pos["mfe_pct"] != _prev_mfe or pos["mae_pct"] != _prev_mae:
                self._persist_excursions()

    def get_open_position_excursions(self, symbol: str) -> Optional[dict]:
        """Return current MFE/MAE snapshot for an open position.

        Returns ``None`` if the symbol is not being tracked.
        """
        sym = symbol.strip().upper()
        with self._lock:
            pos = self._open_positions.get(sym)
            if pos is None:
                return None
            return {
                "symbol": sym,
                "entry_price": pos["entry_price"],
                "side": pos["side"],
                "mfe_pct": round(pos["mfe_pct"], 4),
                "mae_pct": round(pos["mae_pct"], 4),
            }

    def get_trades(self, symbol: Optional[str] = None) -> list:
        with self._lock:
            trades = self._load()
        if symbol:
            return [t for t in trades if t["symbol"] == symbol.upper()]
        return trades

    def get_stats(self) -> dict:
        """Compute overall performance statistics from the instance log file."""
        with self._lock:
            trades = self._load()
        if not trades:
            return {
                "n_total": 0, "n_closed": 0, "n_open": 0,
                "win_rate": 0.0, "avg_return": 0.0,
                "best_trade": None, "worst_trade": None,
                "mdd": 0.0, "total_pnl": 0.0,
                "closed_trades": [],
            }

        opener_map: dict = {}
        for t in trades:
            if (t["direction"] == "LONG" and t["side"] == "BUY") or \
               (t["direction"] == "SHORT" and t["side"] == "SELL"):
                opener_map[t["id"]] = t

        closed = []
        for t in trades:
            is_closer = (
                (t["direction"] == "LONG" and t["side"] == "SELL") or
                (t["direction"] == "SHORT" and t["side"] == "BUY")
            )
            if is_closer and t.get("pair_id") and t["pair_id"] in opener_map:
                opener = opener_map[t["pair_id"]]
                pnl = _compute_pnl_pct(opener, t)
                closed.append({
                    "symbol": t["symbol"],
                    "direction": t["direction"],
                    "open_ts": opener["ts"],
                    "close_ts": t["ts"],
                    "open_price": opener["price"],
                    "close_price": t["price"],
                    "qty": opener["qty"],
                    "pnl_pct": round(pnl, 2),
                    "win": pnl > 0,
                    "signal": opener.get("signal", ""),
                })

        open_count = sum(
            1 for t in trades
            if t.get("pair_id") is None
            and (
                (t["direction"] == "LONG" and t["side"] == "BUY") or
                (t["direction"] == "SHORT" and t["side"] == "SELL")
            )
        )

        n_closed = len(closed)
        n_total = len(trades)

        if n_closed == 0:
            return {
                "n_total": n_total, "n_closed": 0, "n_open": open_count,
                "win_rate": 0.0, "avg_return": 0.0,
                "best_trade": None, "worst_trade": None,
                "mdd": 0.0, "total_pnl": 0.0,
                "closed_trades": [],
            }

        wins = [c for c in closed if c["win"]]
        pnls = [c["pnl_pct"] for c in closed]
        win_rate = len(wins) / n_closed * 100
        avg_return = sum(pnls) / n_closed
        total_pnl = sum(pnls)

        best = max(closed, key=lambda c: c["pnl_pct"])
        worst = min(closed, key=lambda c: c["pnl_pct"])

        # Max drawdown on equity curve
        equity = 100.0
        peak = 100.0
        max_dd = 0.0
        for c in sorted(closed, key=lambda c: c["close_ts"]):
            equity *= 1 + c["pnl_pct"] / 100
            if equity > peak:
                peak = equity
            dd = (peak - equity) / peak * 100
            if dd > max_dd:
                max_dd = dd

        return {
            "n_total": n_total,
            "n_closed": n_closed,
            "n_open": open_count,
            "win_rate": round(win_rate, 1),
            "avg_return": round(avg_return, 2),
            "best_trade": {"symbol": best["symbol"], "pnl_pct": best["pnl_pct"]},
            "worst_trade": {"symbol": worst["symbol"], "pnl_pct": worst["pnl_pct"]},
            "mdd": round(max_dd, 2),
            "total_pnl": round(total_pnl, 2),
            "closed_trades": closed,
        }

    def get_daily_pnl(self) -> float:
        """Sum of P&L % for trades closed today (KST), using the instance log file."""
        today = today_kst()
        with self._lock:
            trades = self._load()
        opener_map = {t["id"]: t for t in trades}
        total = 0.0
        for t in trades:
            is_closer = (
                (t.get("direction") == "LONG" and t["side"] == "SELL") or
                (t.get("direction") == "SHORT" and t["side"] == "BUY")
            )
            if is_closer and t["ts"][:10] == today and t.get("pair_id"):
                opener = opener_map.get(t["pair_id"])
                if opener:
                    total += _compute_pnl_pct(opener, t)
        return round(total, 2)

    def get_pnl_r_history_by_signal(
        self,
        signal_name: str,
        limit: int = 200,
        symbol: Optional[str] = None,
        *,
        trade_style: Optional[str] = None,
    ) -> List[float]:
        """인스턴스 로그 파일 기준 signal_name R배수 이력 반환 (Kelly 사이징 입력).

        IMP-051 → IMP-304: 포지션 단위(partial+full 병합) R — closer-단위 이중계상 차단.
        `_r_history_from_positions`(reconstructor SSOT) 위임.
        IMP-354 → **L3-b(2026-07-06)**: 봇 런타임 Kelly 사이징의 실제 경로(pipeline.py:75) —
        학습 venue = **resolve_learning_venue**(paper 고정). 런타임 binance_virtual 가짜SL net-R
        (IMP-352)을 Kelly W 에 미혼입, EV p_win(win_prior)과 동일 SSOT(이원화 방지 — 2-lens T1 봉합).
        S5(P2-1): ``trade_style`` 지정 시 (signal, style) cell 분할 — cell 표본<min_sample 이면
        engine-pool 폴백. None=기존 거동(byte-identical).
        """
        from engine.learn.review.ledger_venue import resolve_learning_venue
        with self._lock:
            trades = self._load()
        return _r_history_from_positions(
            trades, signal_name, limit=limit, symbol=symbol,
            venue=resolve_learning_venue(), trade_style=trade_style,
        )
