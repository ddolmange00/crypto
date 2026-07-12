"""engine/learn/review/orphan_closer.py — Reconcile 시 외부 청산 종목 trade_log 검출.

⭐ 2026-05-24 신설 — 근본 원인 수정.

문제 (2026-05-24 진단):
- 봇 종료 중 거래소가 SL/TP 자체 체결 → 봇이 monitor 통해 청산 못 함
- 봇 재시작 시 IMP-100 reconcile 가 broker.positions 를 거래소 SSOT 로 갱신
- 사라진 종목 = 외부 청산. **그러나 trade_log 의 미청산 opener 는 그대로 남음**
- 결과: trade_without_state orphan 누적 (SOLUSDT 4건 / XRPUSDT 1건 / BTCUSDT 1건)

초기 해결:
- reconcile 직후 본 모듈 호출 — 거래소 활성 symbol set 받음
- trade_log 의 미청산 opener 중 거래소 없는 종목 → auto close 라인 추가
- exit_price = 거래소 markPrice 또는 entry_price (정확 청산가 모름 인정)
- note="orphan_auto_close" 마킹 — 사후 추적 가능

현재 정책:
- orphan 자동 close 감지는 기본 ON/advisory-only.
- env ``CRYPTO_ORPHAN_AUTO_CLOSE=0`` 은 감지도 끄는 rollback/진단 경로다.
- 실제 장부 close 는 ``CRYPTO_ORPHAN_AUTO_CLOSE_APPLY=1`` 과
  ``CRYPTO_ORPHAN_AUTO_CLOSE_CONFIRM=manual-reconciliation-approved`` 를 함께
  둔 수동 복구 세션에서만 허용한다.

안전:
- 기본 ON 상태에서도 실제 장부 close 는 apply+confirm 없이는 실행되지 않는다.
- 보수적 정책: pair_id 매칭 정상 동작 (LIFO opener → 같은 symbol+direction 매칭)
- 발생 횟수 로그 (대량 발생 시 운영자 인지)
"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from config.settings import Settings  # 경로 SSOT (DATA_LAYER §5-D cat6 fix)

logger = logging.getLogger("crypto.engine.learn.review.orphan_closer")
_APPLY_CONFIRM_VALUE = "manual-reconciliation-approved"


def _truthy_env(name: str, default: str = "0") -> bool:
    raw = os.environ.get(name, default).strip().lower()
    return raw in ("1", "true", "yes", "on")


def is_enabled() -> bool:
    return _truthy_env("CRYPTO_ORPHAN_AUTO_CLOSE", "1")


def is_apply_enabled() -> bool:
    """Return True only for an explicitly approved ledger mutation session."""
    if not is_enabled():
        return False
    if not _truthy_env("CRYPTO_ORPHAN_AUTO_CLOSE_APPLY"):
        return False
    confirm = os.environ.get("CRYPTO_ORPHAN_AUTO_CLOSE_CONFIRM", "").strip()
    return confirm == _APPLY_CONFIRM_VALUE


def find_open_orphans(
    trade_log_path: Path,
    active_symbols: Iterable[str],
) -> list[dict]:
    """trade_log 에서 미청산 opener 중 active_symbols 에 없는 항목 list.

    Returns:
        [{"id", "symbol", "direction", "side", "qty", "price", "ts", "mode"}, ...]
    """
    active_set = {str(s).strip().upper() for s in active_symbols if s}
    if not trade_log_path.exists():
        return []
    try:
        with trade_log_path.open("r", encoding="utf-8") as f:
            trades = json.load(f)
        if not isinstance(trades, list):
            return []
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("[orphan_closer] trade_log read fail: %s", exc)
        return []

    # opener 식별: pair_id is None + (LONG/BUY) or (SHORT/SELL)
    openers: list[dict] = []
    matched_pair_ids: set[str] = set()
    for t in trades:
        if not isinstance(t, dict):
            continue
        pair_id = t.get("pair_id")
        if pair_id:
            matched_pair_ids.add(str(pair_id))
            continue
        direction = str(t.get("direction", "")).upper()
        side = str(t.get("side", "")).upper()
        is_opener = (
            (direction == "LONG" and side == "BUY")
            or (direction == "SHORT" and side == "SELL")
        )
        if is_opener:
            openers.append(t)

    # 미청산 opener = id 가 matched_pair_ids 에 없음
    open_openers = [t for t in openers if str(t.get("id", "")) not in matched_pair_ids]

    # 거래소 활성에 없는 종목만 필터
    return [
        t for t in open_openers
        if str(t.get("symbol", "")).strip().upper() not in active_set
    ]


def auto_close_orphans(
    trade_logger: Any,
    active_symbols: Iterable[str],
    *,
    mark_prices: Optional[dict[str, float]] = None,
    mode: str = "binance_virtual",
    trade_log_path: Optional[Path] = None,
) -> int:
    """미청산 opener auto-close. trade_logger.log_trade(...) 호출.

    Args:
        trade_logger: ``log_trade(...)`` 메서드 보유 (또는 module-level 함수)
        active_symbols: 현재 거래소에 실제 보유 중인 symbol iterable
        mark_prices: 가능하면 exit_price 로 사용. 없으면 entry_price.
        mode: 청산 마킹 모드
        trade_log_path: trade_log.json 경로 (None → default `data/trade_log.json`)

    Returns:
        auto-close 된 건수.
    """
    if not is_enabled():
        return 0

    if trade_log_path is None:
        # 경로 SSOT (cat6 fix): 구 Path(__file__).parent×3 은 engine/ 에서 멈춰 engine/data/trade_log.json
        # (부재)을 가리켜 orphan 탐지가 상시 dead no-op 이었다(§5-B dirname×N 버그 class 누락 잔존).
        # canonical Settings.trade_log_path 로 교정 → advisory 탐지 재활성. 실제 장부 close 는
        # is_apply_enabled()(APPLY=1 + CONFIRM 토큰) 이중게이트가 별도로 막는다(미변경).
        trade_log_path = Settings.trade_log_path

    try:
        orphans = find_open_orphans(trade_log_path, active_symbols)
    except Exception as exc:  # noqa: BLE001
        logger.warning("[orphan_closer] find_open_orphans fail: %s", exc)
        return 0

    if not orphans:
        return 0

    if not is_apply_enabled():
        logger.warning(
            "[orphan_closer] detected %d orphan opener(s), but auto-close is "
            "advisory-only. Set CRYPTO_ORPHAN_AUTO_CLOSE_APPLY=1 and "
            "CRYPTO_ORPHAN_AUTO_CLOSE_CONFIRM=%s only inside an approved manual "
            "reconciliation session.",
            len(orphans),
            _APPLY_CONFIRM_VALUE,
        )
        return 0

    mark_prices = mark_prices or {}
    closed = 0
    for opener in orphans:
        try:
            symbol = str(opener.get("symbol", "")).strip().upper()
            direction = str(opener.get("direction", "")).upper()
            qty = float(opener.get("qty", 0.0) or 0.0)
            entry_price = float(opener.get("price", 0.0) or 0.0)
            if qty <= 0 or entry_price <= 0:
                continue
            exit_price = float(mark_prices.get(symbol, entry_price))
            # close 측 side: LONG 청산 = SELL / SHORT 청산 = BUY
            close_side = "SELL" if direction == "LONG" else "BUY"
            # trade_logger 가 module 또는 instance
            log_fn = getattr(trade_logger, "log_trade", None) or trade_logger
            if not callable(log_fn):
                logger.warning("[orphan_closer] trade_logger has no log_trade")
                return closed
            log_fn(
                symbol=symbol,
                side=close_side,
                direction=direction,
                qty=qty,
                price=exit_price,
                signal=str(opener.get("signal", "") or "orphan_auto"),
                mode=mode,
                note="orphan_auto_close",
            )
            closed += 1
            logger.info(
                "[orphan_closer] auto-closed %s %s qty=%s entry=%.6f exit=%.6f",
                symbol, direction, qty, entry_price, exit_price,
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("[orphan_closer] auto-close one fail: %s", exc)
            continue

    if closed > 0:
        logger.warning(
            "[orphan_closer] 외부 청산 종목 %d 건 trade_log auto-close 완료",
            closed,
        )
    return closed
