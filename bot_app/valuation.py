"""bot_valuation.py — 가격/valuation 권위 helper (bot.py 에서 추출).

[2026-06-19 P8] bot.py(orchestrator) 에서 가격 권위·마크/valuation 가격 SSOT helper 6종을 분리.
공유 상태(_state/_state_lock)는 bot_state(leaf) 에서 import → bot.py 와 순환 없음.
behavior-preserving: 함수 본문은 원본과 byte-identical(이동만).

- _price_authority: trigger/valuation 가격 권위 venue(mainnet_public 기본).
- _get_mark_price: 마크프라이스(WS 캐시→REST fallback).
- _valuation_use_last / _valuation_ws_max_age_sec / _ws_price_for_monitor_enabled: valuation 플래그.
- _get_valuation_price: 손익/equity 평가가 SSOT(lastPrice 우선, markPrice fallback).
"""

from __future__ import annotations

import os
import time
from typing import Optional

from bot_app.state import _state, _state_lock


def _price_authority() -> str:
    """S1-4 price SSOT: trigger/valuation/시그널 가격 권위 venue.
    mainnet_public(기본): 진짜 시장가 — testnet WS/REST 가격이 mainnet 과 괴리·튐(주인님 관측)
    → trigger/valuation 오발화 위험. 체결만 binance_virtual(testnet), fill 괴리는 divergence guard.
    binance_virtual: testnet 체결 venue 정합(WS testnet 우선). cross-authority fallback 금지."""
    return os.getenv("CRYPTO_PRICE_AUTHORITY", "mainnet_public").strip().lower()


def _get_mark_price(symbol: str) -> Optional[float]:
    """마크 프라이스 조회 — WS 캐시 우선, 없으면 REST fallback (Step 18 통합)."""
    # 1순위: WS 캐시 (지연 100ms) — S1-4: authority=binance_virtual 일 때만(testnet WS).
    # mainnet_public(기본)은 testnet WS markPrice 괴리·튐 위험 → REST(mainnet) 로.
    with _state_lock:
        ws_client = getattr(_state, "ws_client", None)
    if ws_client is not None and _price_authority() in ("binance_virtual", "hybrid"):
        try:
            cached = ws_client.get_mark_price(symbol)
            if cached:
                return cached
        except Exception:  # noqa: BLE001
            pass
    # 2순위: REST 폴링 fallback (지연 1~5초)
    try:
        from engine.observe.scanner.binance_live_client import BinanceLiveClient
        return BinanceLiveClient().get_mark_price(symbol)
    except Exception:  # noqa: BLE001
        return None


def _valuation_use_last() -> bool:
    # IMP-295: PnL/DD/reverse-exit valuation 가격을 lastPrice(체결가) 우선으로.
    # testnet markPrice(인덱스 마크)가 유동성 얇아 garbage → IMP-289/290 와 동일 SSOT 통일.
    # =0 시 legacy(markPrice). default ON.
    return os.getenv("CRYPTO_VALUATION_USE_LAST", "1").strip().lower() \
        not in ("0", "false", "no", "off")


def _valuation_ws_max_age_sec() -> float:
    # IMP-295 S1 fix: WS 체결가 stale 거부 임계(초). outage 중 버퍼된 오래된 trade 차단.
    try:
        v = float(os.getenv("CRYPTO_VALUATION_WS_MAX_AGE_SEC", "15"))
    except (TypeError, ValueError):
        return 15.0
    return v if v > 0 else 15.0


def _ws_price_for_monitor_enabled() -> bool:
    # S1-4: monitor TP/SL trigger 의 testnet WS 사용은 authority=binance_virtual 일 때만.
    # mainnet_public(기본): testnet WS 가격 괴리·튐(주인님 관측) → trigger 는 mainnet REST.
    if _price_authority() not in ("binance_virtual", "hybrid"):
        return False
    return os.getenv("CRYPTO_WS_PRICE_ENABLED", "1").strip().lower() \
        not in ("0", "", "false", "no", "off")


def _get_valuation_price(
    symbol: str,
    *,
    allow_mark_fallback: bool = True,
) -> Optional[float]:
    """IMP-295: 손익/equity 평가용 가격 SSOT — lastPrice(체결가) 우선, markPrice fallback.

    IMP-289(TP/SL 트리거)·IMP-290(LLM R) 과 동일 기준으로 전 lifecycle 가격을 통일한다.
    1) WS aggTrade 최신 체결가(**ts_ms stale 검증** — outage 중 오래된 trade 거부)
    2) REST ticker/price(캐시) → 3) markPrice fallback(allow_mark_fallback=True 일 때만).

    allow_mark_fallback=False (예: live DD-kill 입력): lastPrice 없으면 None 반환 →
    호출자가 그 심볼을 skip(testnet mark garbage 가 DD-kill 오발동시키는 것 차단, Codex S1).
    플래그 CRYPTO_VALUATION_USE_LAST OFF 면 기존 _get_mark_price 그대로.
    """
    if not _valuation_use_last():
        return _get_mark_price(symbol)
    # 1순위: WS 최신 체결가 (ts_ms stale 검증) — S1-4: authority=binance_virtual 일 때만(testnet WS).
    # mainnet_public(기본)은 testnet 체결가 괴리·튐 위험 → REST(mainnet) lastPrice 로.
    with _state_lock:
        ws_client = getattr(_state, "ws_client", None)
    if ws_client is not None and _price_authority() in ("binance_virtual", "hybrid"):
        try:
            trades = ws_client.get_recent_trades(symbol, 1)
            if trades:
                t = trades[-1]
                px = float(getattr(t, "price", 0.0) or 0.0)
                ts_ms = float(getattr(t, "ts_ms", 0.0) or 0.0)
                age = (time.time() * 1000.0 - ts_ms) / 1000.0 if ts_ms > 0 else None
                # ts 없으면(0) 보수적으로 사용 안 함 → REST 로. ts 있으면 max_age 이내만.
                if px > 0 and age is not None and age <= _valuation_ws_max_age_sec():
                    return px
        except Exception:  # noqa: BLE001
            pass
    # 2순위: REST lastPrice (IMP-289, 캐시)
    try:
        from engine.observe.scanner.binance_live_client import BinanceLiveClient
        last = BinanceLiveClient().get_last_price(symbol)
        if last and last > 0:
            return last
    except Exception:  # noqa: BLE001
        pass
    # 3순위: markPrice fallback (lastPrice 불가 시) — DD-kill 입력은 끔(garbage 차단).
    if allow_mark_fallback:
        return _get_mark_price(symbol)
    return None
