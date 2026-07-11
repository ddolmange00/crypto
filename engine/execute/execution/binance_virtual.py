"""Binance USDⓈ-M Futures virtual/testnet execution adapter.

This module is intentionally restricted to Binance Futures testnet. It rejects
mainnet URLs even if credentials exist and keeps all order placement behind the
shared risk-gated Executor.
"""

from __future__ import annotations

import hmac
import hashlib
import json
import logging
import math
import os
import threading
import time
from contextlib import nullcontext
from dataclasses import asdict
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, Optional

from engine.execute.execution.order_query import OrderQueryResult
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

logger = logging.getLogger(__name__)
from uuid import uuid4

from config.settings import (
    ALLOWED_BINANCE_VIRTUAL_BASE_URLS,
    BINANCE_VIRTUAL_MODE,
    Settings,
)
from engine.execute.execution.base import (
    Broker,
    OrderFill,
    OrderRequest,
    OrderResult,
    OrderSide,
    OrderStatus,
    OrderType,
    Position,
    PositionSide,
    sl_mutation_lock_enabled,
)
from trade.entry.trade_style_policy import coerce_to_valid_style
# codex S3 (2026-06-03): price_metrics 는 math/typing 만 의존하는 neutral leaf 모듈
# (engine import 0 → 순환 없음). _build_fill 함수-로컬 import 였으나 item 2 로 _build_fill
# 이 _position_guard() 안에서 실행되면서 'lock 보유 중 import lock' 경로가 생겨 모듈 스코프로
# 끌어올린다(첫 import file-load 가 임계구역 밖에서 1회 끝나게).
from engine.execute.execution.price_metrics import adverse_slippage_bps
from engine.observe.scanner.binance_live_client import BinanceLiveClient
from engine.time_utils import now_kst


Transport = Callable[[Request, float], bytes]


def _parse_iso_dt(raw):
    """ISO 문자열 → datetime (실패/None 시 None). 디스크 metadata 복원용."""
    if not raw:
        return None
    try:
        return datetime.fromisoformat(raw)
    except (TypeError, ValueError):
        return None


_DISASTER_STOP_ENABLED_ENV = "CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED"
_DISASTER_STOP_BUFFER_BPS_ENV = "CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_BUFFER_BPS"
_MAX_DISASTER_STOP_BUFFER_BPS = 500.0
# IMP-346: Binance USDⓈ-M Futures Algo Order migration (effective 2025-12-09).
# Conditional orders (STOP_MARKET/TAKE_PROFIT_MARKET/STOP/TAKE_PROFIT/TRAILING_STOP_MARKET)
# moved to POST /fapi/v1/algoOrder; the legacy /fapi/v1/order rejects them with -4120
# STOP_ORDER_SWITCH_ALGO. demo-fapi.binance.com supports the algo family (probed 2026-06-04).
_ALGO_ORDER_ENABLED_ENV = "CRYPTO_BINANCE_ALGO_ORDER_ENABLED"
# 미러스윕 #11 확정 S1 (coid 멱등 double-fill): submit 응답유실(timeout-after-match / 429·5xx 재시도
# 소진 / -4116 duplicate) 후 origClientOrderId 로 실체결을 조회·정산해, REJECTED 오판→scenario_queue
# 재발주→중복체결 체인을 끊는다. default ON(안전 불변식). =0 롤백 = 예외→즉시 REJECTED(진단용).
_LOST_RESPONSE_RECONCILE_ENV = "CRYPTO_LOST_RESPONSE_RECONCILE_ENABLED"
# 부팅 reconcile 후 거래소-native 보호주문(STOP/TP) verify + re-arm 토글(default ON).
# 진입 시 protective 발주 실패로 거래소 STOP 이 없는 포지션(GAP-B), 또는 ratchet 으로 디스크 SL 이
# 진입시점 wider 거래소 STOP 보다 타이트해진 포지션(GAP-A)을 재시작 시 정합화한다. =0 롤백.
_BOOT_PROTECTION_REARM_ENABLED_ENV = "CRYPTO_BOOT_PROTECTION_REARM_ENABLED"


class BinanceVirtualError(RuntimeError):
    """Raised when the Binance virtual API request fails."""

    def __init__(self, message: str, payload: Optional[dict] = None) -> None:
        super().__init__(message)
        self.payload = payload or {}


class BinanceFuturesClient:
    """Small standard-library Binance USDⓈ-M Futures testnet client."""

    USER_AGENT = "crypto-project-binance-virtual/0.1"

    def __init__(
        self,
        api_key: str,
        api_secret: str,
        base_url: str,
        recv_window_ms: int = 5000,
        timeout_seconds: float = 10.0,
        transport: Optional[Transport] = None,
        time_ms: Optional[Callable[[], int]] = None,
    ) -> None:
        self._api_key = api_key
        self._api_secret = api_secret
        self._base_url = base_url.rstrip("/")
        self._recv_window_ms = recv_window_ms
        self._timeout_seconds = timeout_seconds
        self._transport = transport or self._default_transport
        self._time_ms = time_ms or (lambda: int(time.time() * 1000))
        if self._base_url not in ALLOWED_BINANCE_VIRTUAL_BASE_URLS:
            raise RuntimeError("Refusing to use a non-testnet Binance futures URL")
        if not api_key or not api_secret:
            raise ConfigurationErrorForCredentials(
                "BINANCE_TESTNET_API_KEY and BINANCE_TESTNET_SECRET_KEY are required"
            )

    def signed_request(
        self,
        method: str,
        path: str,
        params: Optional[Dict[str, Any]] = None,
        *,
        retry_429_sleep: float = 60.0,
    ) -> dict:
        payload = dict(params or {})
        payload["timestamp"] = self._time_ms()
        payload["recvWindow"] = self._recv_window_ms
        query = urlencode(payload)
        signature = hmac.new(
            self._api_secret.encode("utf-8"),
            query.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        signed_query = f"{query}&signature={signature}"
        return self._request(method.upper(), path, signed_query, signed=True, retry_429_sleep=retry_429_sleep)

    def change_margin_type(self, symbol: str, margin_type: str = "ISOLATED") -> dict:
        return self.signed_request(
            "POST",
            "/fapi/v1/marginType",
            {"symbol": symbol, "marginType": margin_type},
        )

    def change_leverage(self, symbol: str, leverage: int) -> dict:
        return self.signed_request(
            "POST",
            "/fapi/v1/leverage",
            {"symbol": symbol, "leverage": leverage},
        )

    def new_order(self, params: Dict[str, Any]) -> dict:
        return self.signed_request("POST", "/fapi/v1/order", params)

    def cancel_order(
        self,
        symbol: str,
        order_id: Optional[int] = None,
        orig_client_order_id: Optional[str] = None,
    ) -> dict:
        """IMP-A2: DELETE /fapi/v1/order. order_id 또는 orig_client_order_id 중 하나 필수."""
        params: Dict[str, Any] = {"symbol": symbol}
        if order_id is not None:
            params["orderId"] = order_id
        elif orig_client_order_id is not None:
            params["origClientOrderId"] = orig_client_order_id
        else:
            raise BinanceVirtualError("cancel_order requires order_id or orig_client_order_id")
        return self.signed_request("DELETE", "/fapi/v1/order", params)

    def cancel_all_orders(self, symbol: str) -> dict:
        """IMP-A2: DELETE /fapi/v1/allOpenOrders. 해당 심볼 모든 open order 취소.

        ⚠️ 이 엔드포인트는 *일반 주문(LIMIT/MARKET maker)* 만 취소한다. 조건부 STOP/TP 는
        2025-12-09 Algo 마이그레이션 이후 별도 Algo 주문이므로 여기서 취소되지 않는다
        (IMP-346: algo 취소는 cancel_all_algo_orders / cancel_algo_order 사용).
        """
        return self.signed_request("DELETE", "/fapi/v1/allOpenOrders", {"symbol": symbol})

    # ── IMP-346: Algo Order API (conditional STOP/TP, Binance 2025-12-09 migration) ──
    def new_algo_order(self, params: Dict[str, Any]) -> dict:
        """POST /fapi/v1/algoOrder — algoType=CONDITIONAL 조건부 주문(STOP_MARKET 등)."""
        return self.signed_request("POST", "/fapi/v1/algoOrder", params)

    def cancel_algo_order(
        self,
        *,
        algo_id: Optional[int] = None,
        client_algo_id: Optional[str] = None,
    ) -> dict:
        """DELETE /fapi/v1/algoOrder — algoId 또는 clientAlgoId 중 하나 필수.

        공식 스펙상 symbol 파라미터는 받지 않는다(algoId/clientAlgoId 가 전역 식별자).
        """
        params: Dict[str, Any] = {}
        if algo_id is not None:
            params["algoId"] = algo_id
        elif client_algo_id is not None:
            params["clientAlgoId"] = client_algo_id
        else:
            raise BinanceVirtualError(
                "cancel_algo_order requires algo_id or client_algo_id"
            )
        return self.signed_request("DELETE", "/fapi/v1/algoOrder", params)

    def cancel_all_algo_orders(self, symbol: str) -> dict:
        """DELETE /fapi/v1/algoOpenOrders — 해당 심볼 모든 open algo(조건부) 주문 취소."""
        return self.signed_request("DELETE", "/fapi/v1/algoOpenOrders", {"symbol": symbol})

    def list_open_algo_orders(self, symbol: Optional[str] = None) -> list:
        """GET /fapi/v1/openAlgoOrders — 현재 open algo 주문 목록(orphan 정리용 조회)."""
        params: Dict[str, Any] = {}
        if symbol:
            params["symbol"] = symbol
        result = self.signed_request("GET", "/fapi/v1/openAlgoOrders", params)
        if isinstance(result, list):
            return result
        if isinstance(result, dict):
            return [result]
        return []

    def _place_conditional_order(
        self,
        *,
        order_type: str,
        symbol: str,
        side: str,
        quantity: float,
        trigger_price: float,
        reduce_only: bool,
        client_order_id: Optional[str],
        working_type: str,
    ) -> dict:
        """IMP-346: route a conditional STOP/TP order to the correct endpoint.

        Flag ON (default): POST /fapi/v1/algoOrder (algoType=CONDITIONAL), using
        ``triggerPrice``/``clientAlgoId``. The algo response carries ``algoId``/
        ``clientAlgoId``; we add ``orderId``/``clientOrderId`` *aliases* so legacy
        consumers (place_protective_orders / place_disaster_stop_order id reads)
        stay unchanged, while preserving the raw algo fields.

        Flag OFF: legacy POST /fapi/v1/order with ``stopPrice``/``newClientOrderId``
        (diagnostic rollback only — Binance rejects these with -4120 since 2025-12-09).
        """
        if is_binance_algo_order_enabled():
            params: Dict[str, Any] = {
                "algoType": "CONDITIONAL",
                "symbol": symbol,
                "side": side.upper(),
                "type": order_type,
                "quantity": _format_decimal(quantity),
                "triggerPrice": _format_decimal(trigger_price),
                "reduceOnly": "true" if reduce_only else "false",
                "workingType": working_type,
            }
            if client_order_id:
                params["clientAlgoId"] = client_order_id
            resp = self.new_algo_order(params)
            if isinstance(resp, dict):
                # Compatibility aliases for legacy id consumers (do not overwrite if present).
                if resp.get("clientOrderId") is None and resp.get("clientAlgoId") is not None:
                    resp["clientOrderId"] = resp.get("clientAlgoId")
                if resp.get("orderId") is None and resp.get("algoId") is not None:
                    resp["orderId"] = resp.get("algoId")
            return resp
        # Legacy /fapi/v1/order path (diagnostic rollback — broken on demo since 2025-12-09).
        legacy: Dict[str, Any] = {
            "symbol": symbol,
            "side": side.upper(),
            "type": order_type,
            "quantity": _format_decimal(quantity),
            "stopPrice": _format_decimal(trigger_price),
            "reduceOnly": "true" if reduce_only else "false",
            "workingType": working_type,
        }
        if client_order_id:
            legacy["newClientOrderId"] = client_order_id
        return self.new_order(legacy)

    def place_stop_market_order(
        self,
        symbol: str,
        side: str,
        quantity: float,
        stop_price: float,
        *,
        reduce_only: bool = True,
        client_order_id: Optional[str] = None,
        working_type: str = "MARK_PRICE",
    ) -> dict:
        """IMP-A2 (P1): STOP_MARKET 발주. reduce_only 기본 True (포지션 보호용).

        working_type: MARK_PRICE (default, 마크가격 기준) 또는 CONTRACT_PRICE.
        Binance Futures STOP_MARKET 은 stop/trigger price 도달 시 시장가 청산.
        IMP-346: stop_price 는 algo 엔드포인트에서 triggerPrice 로 매핑된다.
        """
        return self._place_conditional_order(
            order_type="STOP_MARKET",
            symbol=symbol,
            side=side,
            quantity=quantity,
            trigger_price=stop_price,
            reduce_only=reduce_only,
            client_order_id=client_order_id,
            working_type=working_type,
        )

    def place_take_profit_market_order(
        self,
        symbol: str,
        side: str,
        quantity: float,
        stop_price: float,
        *,
        reduce_only: bool = True,
        client_order_id: Optional[str] = None,
        working_type: str = "MARK_PRICE",
    ) -> dict:
        """IMP-A2 (P1): TAKE_PROFIT_MARKET 발주. reduce_only 기본 True.

        IMP-346: stop_price 는 algo 엔드포인트에서 triggerPrice 로 매핑된다.
        """
        return self._place_conditional_order(
            order_type="TAKE_PROFIT_MARKET",
            symbol=symbol,
            side=side,
            quantity=quantity,
            trigger_price=stop_price,
            reduce_only=reduce_only,
            client_order_id=client_order_id,
            working_type=working_type,
        )

    @property
    def last_position_mutation_mono(self) -> float:
        """S1-4: 마지막 로컬 포지션 변경(진입/추매/청산) monotonic 시각 — freshness guard."""
        return self._last_position_mutation_mono

    def get_position_risk(self, symbol: Optional[str] = None, *, fast: bool = False) -> list:
        """IMP-100 — GET /fapi/v2/positionRisk. 거래소 SSOT 포지션 조회.

        symbol=None 이면 전체. 반환은 list[dict] (positionAmt / entryPrice / leverage / ...).

        fast=True (S1-4 background reconciler 전용): 429 시 60s 블로킹 없이 fail-fast
        (BinanceVirtualError 즉시 raise) → 호출자가 cache error 처리. monitor SL/TP hot
        path 가 reconcile REST 의 60s sleep 에 막히는 것 방지. 주문/기타 경로는 fast=False.
        """
        params: Dict[str, Any] = {}
        if symbol:
            params["symbol"] = symbol
        result = self.signed_request(
            "GET", "/fapi/v2/positionRisk", params,
            retry_429_sleep=(0.0 if fast else 60.0),
        )
        if isinstance(result, list):
            return result
        if isinstance(result, dict):
            return [result]
        return []

    def get_order(
        self,
        symbol: str,
        *,
        order_id: Optional[int] = None,
        orig_client_order_id: Optional[str] = None,
    ) -> "OrderQueryResult":
        """IMP-223B Slice1: GET /fapi/v1/order — 주문 상태 조회(maker 체결 감지 토대).

        primary key = origClientOrderId(223B deterministic client_order_id). orderId 는 보조.
        조회 실패(네트워크/타임아웃/429/5xx/timestamp/-2013)는 **CANCELED/final 로 환원하지
        않고** OrderQueryResult(ok=False, final=False, error_type=...) 로 정규화 반환한다.

        ⚠️ 본 슬라이스는 조회 전용 — 주문 제출/취소/registry/monitor 없음.
        """
        # 지연 import(순수 모듈 → client 단방향 의존, 순환 방지)
        from engine.execute.execution.order_query import (
            normalize_order_response,
            classify_order_query_error,
            error_result,
        )

        params: Dict[str, Any] = {"symbol": symbol}
        if orig_client_order_id is not None:
            params["origClientOrderId"] = orig_client_order_id
        elif order_id is not None:
            params["orderId"] = order_id
        else:
            raise BinanceVirtualError(
                "get_order requires order_id or orig_client_order_id"
            )
        try:
            raw = self.signed_request("GET", "/fapi/v1/order", params)
        except BinanceVirtualError as exc:
            error_type = classify_order_query_error(exc.payload, str(exc))
            return error_result(symbol=symbol, error_type=error_type, payload=exc.payload)
        return normalize_order_response(raw)

    def get_account_balance(self, asset: str = "USDT") -> Optional[float]:
        """GET /fapi/v2/balance — 자산별 walletBalance 조회 (거래소 SSOT 잔고).

        Returns:
            float (walletBalance) — 자산 없거나 응답 이상 시 None.
            walletBalance = 입금 + 실현 PnL (미실현 PnL 미반영).
        """
        result = self.signed_request("GET", "/fapi/v2/balance", {})
        if not isinstance(result, list):
            return None
        for row in result:
            if not isinstance(row, dict):
                continue
            if row.get("asset") == asset:
                try:
                    return float(row.get("balance", row.get("walletBalance", 0.0)))
                except (TypeError, ValueError):
                    return None
        return None

    def get_user_trades(
        self,
        symbol: str,
        *,
        start_ms: Optional[int] = None,
        limit: int = 500,
    ) -> list:
        """GET /fapi/v1/userTrades — 계정 체결 내역(실현손익 SSOT).

        각 row: side("BUY"/"SELL"), price, qty, realizedPnl(commission 제외 gross),
        commission, time(ms), id 등. ghost-drop(외부/native 청산) 회계의 실현손익 산출에 쓰인다
        (positionRisk 는 청산 후 stale 가능 → userTrades 가 SSOT). limit 기본 500(체결多 포지션도
        커버 — 잘려서 청산 체결 누락 시 회계는 coverage 부족→보수적 추정 폴백으로 안전 degrade).

        fail-fast: ghost-drop 핸들링(monitor reconcile 경로)에서 호출되므로 429 시 60s
        블로킹하지 않고 즉시 raise(retry_429_sleep=0.0) → 호출자(브로커 wrapper)가 None 처리.
        """
        params: Dict[str, Any] = {"symbol": symbol, "limit": max(1, min(int(limit), 1000))}
        if start_ms is not None:
            params["startTime"] = int(start_ms)
        result = self.signed_request(
            "GET", "/fapi/v1/userTrades", params, retry_429_sleep=0.0,
        )
        return result if isinstance(result, list) else []

    def create_listen_key(self) -> Optional[str]:
        """POST /fapi/v1/listenKey — user data stream 시작(API-key only, 서명 불필요).
        S1-4 C: ACCOUNT_UPDATE 실시간 포지션 수신용. 60분 유효(keepalive 로 연장)."""
        try:
            result = self._request(
                "POST", "/fapi/v1/listenKey", "", signed=False,
                api_key_only=True, retry_429_sleep=0.0,
            )
        except BinanceVirtualError as exc:
            logger.warning("listenKey 생성 실패: %s", exc)
            return None
        return result.get("listenKey") if isinstance(result, dict) else None

    def keepalive_listen_key(self) -> bool:
        """PUT /fapi/v1/listenKey — keepalive(30분 주기 권장). 실패 시 False(재발급 유도)."""
        try:
            self._request(
                "PUT", "/fapi/v1/listenKey", "", signed=False,
                api_key_only=True, retry_429_sleep=0.0,
            )
            return True
        except BinanceVirtualError as exc:
            logger.warning("listenKey keepalive 실패: %s", exc)
            return False

    def close_listen_key(self) -> None:
        """DELETE /fapi/v1/listenKey — graceful 종료."""
        try:
            self._request(
                "DELETE", "/fapi/v1/listenKey", "", signed=False,
                api_key_only=True, retry_429_sleep=0.0,
            )
        except BinanceVirtualError:
            pass

    def _request(self, method: str, path: str, query: str, signed: bool, *, retry_429_sleep: float = 60.0, api_key_only: bool = False) -> dict:
        url = f"{self._base_url}{path}"
        body = None
        if method == "GET":
            url = f"{url}?{query}" if query else url
        else:
            body = query.encode("utf-8")
        headers = {"User-Agent": self.USER_AGENT}
        if signed or api_key_only:  # S1-4 C: listenKey 는 서명 없이 API-key 헤더만 필요
            headers["X-MBX-APIKEY"] = self._api_key
        request = Request(url, data=body, headers=headers, method=method)
        try:
            raw = self._transport(request, self._timeout_seconds)
        except HTTPError as exc:
            # Rate limit(429): retry_429_sleep>0 면 그만큼 대기 후 1회 재시도(기본 60s).
            # retry_429_sleep<=0 (S1-4 positionRisk fast fetch) → 대기·재시도 없이 fail-fast
            # → background reconciler 가 즉시 cache error 처리, monitor SL/TP hot path 무차단.
            if exc.code == 429:
                if retry_429_sleep > 0:
                    logger.warning(
                        "Binance rate limit hit (429), waiting %.0fs before retry", retry_429_sleep
                    )
                    time.sleep(retry_429_sleep)
                    try:
                        raw = self._transport(request, self._timeout_seconds)
                    except HTTPError as retry_exc:
                        payload = _decode_json(retry_exc.read())
                        raise BinanceVirtualError(
                            f"Binance virtual API HTTP {retry_exc.code}: {payload}", payload
                        ) from retry_exc
                    except (URLError, TimeoutError, OSError) as retry_exc:
                        raise BinanceVirtualError(
                            f"Binance virtual API retry failed: {retry_exc}"
                        ) from retry_exc
                    return _decode_json(raw)
                # fail-fast: sleep/retry 없이 즉시 예외 (background 격리 경로 전용)
                payload = _decode_json(exc.read())
                raise BinanceVirtualError(
                    f"Binance virtual API HTTP 429 (fail-fast): {payload}", payload
                ) from exc
            # 서버 오류(5xx): 5초 대기 후 1회 재시도
            if exc.code >= 500:
                logger.warning(
                    "Binance server error %d, retrying in 5s", exc.code
                )
                time.sleep(5)
                try:
                    raw = self._transport(request, self._timeout_seconds)
                except HTTPError as retry_exc:
                    payload = _decode_json(retry_exc.read())
                    raise BinanceVirtualError(
                        f"Binance virtual API HTTP {retry_exc.code}: {payload}", payload
                    ) from retry_exc
                except (URLError, TimeoutError, OSError) as retry_exc:
                    raise BinanceVirtualError(
                        f"Binance virtual API retry failed: {retry_exc}"
                    ) from retry_exc
                return _decode_json(raw)
            payload = _decode_json(exc.read())
            raise BinanceVirtualError(
                f"Binance virtual API HTTP {exc.code}: {payload}", payload
            ) from exc
        except URLError as exc:
            raise BinanceVirtualError(f"Binance virtual API network error: {exc}") from exc
        except TimeoutError as exc:
            raise BinanceVirtualError("Binance virtual API timeout") from exc
        except OSError as exc:
            raise BinanceVirtualError(f"Binance virtual API transport error: {exc}") from exc
        return _decode_json(raw)

    def _default_transport(self, request: Request, timeout_seconds: float) -> bytes:
        with urlopen(request, timeout=timeout_seconds) as response:  # nosec B310
            return response.read()


class ConfigurationErrorForCredentials(RuntimeError):
    """Raised when virtual API credentials are absent."""


def is_exchange_native_disaster_stop_enabled() -> bool:
    """Enable a server-side reduce-only STOP_MARKET fail-safe after entry."""
    raw = os.getenv(_DISASTER_STOP_ENABLED_ENV, "1")
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def is_binance_algo_order_enabled() -> bool:
    """Route conditional STOP/TP orders through the Algo Order API (IMP-346).

    Binance moved conditional orders (STOP_MARKET/TAKE_PROFIT_MARKET/...) to
    POST /fapi/v1/algoOrder on 2025-12-09; the legacy /fapi/v1/order now rejects
    them with -4120 STOP_ORDER_SWITCH_ALGO.

    Default ON: the legacy endpoint is fully broken for these order types on the
    demo/testnet runtime, so exchange-native protective/disaster STOPs only place
    via the algo endpoint. ``=0`` reverts to the legacy /fapi/v1/order path, which
    is a *diagnostic* rollback only (legacy placement no longer works) — NOT a
    protective rollback. The demo account is one-way mode (dualSidePosition=False,
    probed 2026-06-04), so reduceOnly is valid and positionSide is omitted.
    """
    raw = os.getenv(_ALGO_ORDER_ENABLED_ENV, "1")
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def is_lost_response_reconcile_enabled() -> bool:
    """submit 예외 후 origClientOrderId 조회로 실체결을 정산해 중복발주(double-fill)를 막는다.

    미러스윕 #11 확정 S1: market entry 의 coid 미전달 + new_order 예외→REJECTED 일괄처리는,
    "응답만 유실됐고 주문은 매칭된" 경우를 "무주문"으로 오판한다 → scenario_queue 가 revert/재발주
    (scenario_queue.py:605) → 새 주문으로 **중복체결**. ON 이면 예외 시 GET /fapi/v1/order(by
    origClientOrderId)로 거래소 실상태를 확인해 *종결 체결*이면 진실(FILLED)을 반환 → 재발주 차단 +
    lost-response window(S2) 동시 해소. 조회 실패/미종결/미체결은 절대 FILLED 로 승격하지 않는다
    (order_query 의 '에러는 final 아님' 불변식, 대표님 승인).

    default ON (안전 불변식 수정 → testnet 검증 환경에서 켜고 관측). =0/false/no/off 시 예외→즉시
    REJECTED 로 롤백 = 재발주 시 중복체결 위험 복귀(진단용 rollback 전용). deterministic coid 는
    이 플래그와 독립(항상 ON, 순수 하드닝) — 본 플래그는 *정산 행위*만 토글한다.
    """
    raw = os.getenv(_LOST_RESPONSE_RECONCILE_ENV, "1")
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def get_exchange_native_disaster_stop_buffer_bps() -> float:
    """Return the configured extra distance beyond the strategy SL.

    The value is a buffer applied away from the entry-risk boundary:
    long stops move lower, short stops move higher. The cap prevents a typo in
    an environment variable from turning the disaster stop into a meaningless
    exchange order.
    """
    raw = os.getenv(_DISASTER_STOP_BUFFER_BPS_ENV, "50").strip()
    try:
        value = float(raw)
    except ValueError:
        logger.warning(
            "%s=%r is invalid; using 0 bps",
            _DISASTER_STOP_BUFFER_BPS_ENV,
            raw,
        )
        return 0.0
    if value <= 0:
        return 0.0
    if value > _MAX_DISASTER_STOP_BUFFER_BPS:
        logger.warning(
            "%s=%.4f exceeds max %.4f; clamping",
            _DISASTER_STOP_BUFFER_BPS_ENV,
            value,
            _MAX_DISASTER_STOP_BUFFER_BPS,
        )
        return _MAX_DISASTER_STOP_BUFFER_BPS
    return value


def is_protective_writeback_guard_enabled() -> bool:
    """place_protective_orders 의 REST 후 metadata write-back race 가드 토글(IMP-PWBG).

    이 단일 플래그가 두 가드를 함께 켠다(같은 write-back race, 효과 분리/롤백용 단일 옵션):
      - SL : side-aware no-retreat (후퇴 방향 write-back skip → 더 타이트한 기존값 유지)
      - TP1: snapshot no-clobber (REST 중 re-anchor 됐으면 늦은 write-back skip)

    default ON(정합성/버그 수정 → testnet 검증 환경에서 켜고 관측). =0/false/no/off 시
    기존 무조건 덮어쓰기 동작으로 롤백.
    """
    return os.getenv("CRYPTO_PROTECTIVE_WRITEBACK_GUARD_ENABLED", "1").strip().lower() \
        not in ("0", "false", "no", "off")


def _protective_sl_write_allowed(
    side: PositionSide,
    current_stop: Optional[float],
    pending_stop: float,
) -> bool:
    """side-aware no-retreat 판정 (codex-safety 2026-06-04 S1).

    place_protective_orders 의 REST 후 write-back 이 current.stop_loss 를 덮어쓰기 전에
    호출. REST in-flight(guard 밖) 동안 monitor/LLM 이 공유 mutable Position 의 stop_loss 를
    보호방향으로 더 타이트하게 조정했을 수 있으므로, 늦은 write-back 이 SL 을 후퇴(=리스크
    증가)시키지 않게 한다. 기존 프로젝트 표준(breakeven_r.ratchet_breakeven_stop /
    action_executor add-on sl_retreat_blocked)과 동일한 LONG=상향·SHORT=하향 의미.

    True(갱신 허용):
      - current_stop 이 None/비정상(<=0/NaN) — 최초 세팅(진입 시 stop_loss=None 채우기)
      - LONG : pending_stop >= current_stop (상향 = 보호방향, equal=fresh entry no-op 포함)
      - SHORT: pending_stop <= current_stop (하향 = 보호방향, equal 포함)
    False(skip = 후퇴 차단, 더 타이트한 기존값 유지):
      - LONG : pending_stop <  current_stop
      - SHORT: pending_stop >  current_stop
    """
    if current_stop is None:
        return True
    try:
        cur = float(current_stop)
    except (TypeError, ValueError):
        return True
    if cur <= 0 or cur != cur:  # 비정상 기존값(0/음수/NaN)은 최초 세팅처럼 허용
        return True
    if side == PositionSide.LONG:
        return pending_stop >= cur
    return pending_stop <= cur


def is_boot_protection_rearm_enabled() -> bool:
    """부팅 reconcile 후 거래소-native 보호주문(STOP/TP) verify + re-arm 여부. default ON.

    ``CRYPTO_BOOT_PROTECTION_REARM_ENABLED=0`` 이면 rollback(재시작 시 verify/재발주 skip).
    verify 는 거래소 통신 성공 경로(``_reconcile_with_exchange``)에서만 수행 —
    거래소 상태를 못 읽은 disk-only 폴백은 검증 기준이 없어 대상 아님.
    """
    raw = os.getenv(_BOOT_PROTECTION_REARM_ENABLED_ENV, "1")
    return raw.strip().lower() not in {"0", "false", "no", "off", ""}


def _algo_order_is_reduce_only(order: dict) -> bool:
    """openAlgoOrders row 의 reduceOnly 를 bool/문자열 모두 허용해 정규화한다."""
    val = order.get("reduceOnly")
    if isinstance(val, bool):
        return val
    if isinstance(val, str):
        return val.strip().lower() in {"true", "1", "yes", "on"}
    return False


def _algo_order_trigger_price(order: dict) -> Optional[float]:
    """조건부 algo 주문의 트리거 가격. 발주 시 ``triggerPrice`` 로 보내므로 우선하고,
    legacy/변형 응답의 ``stopPrice`` 를 폴백으로 읽는다(양수만 유효)."""
    for key in ("triggerPrice", "stopPrice"):
        raw = order.get(key)
        if raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return None


def _algo_order_coid(order: dict) -> str:
    """발주 시 심은 clientAlgoId(protective 'sl-'/disaster 'dsl-'/TP 'tp-'). 응답 별칭
    ``clientOrderId`` 폴백."""
    return str(order.get("clientAlgoId") or order.get("clientOrderId") or "")


class BinanceFuturesVirtualBroker(Broker):
    """Risk-gated Binance Futures testnet broker adapter."""

    def __init__(
        self,
        settings: Settings,
        client: Optional[BinanceFuturesClient] = None,
        log_path: Optional[Path] = None,
        clock: Optional[Callable[[], datetime]] = None,
        live_client: Optional[BinanceLiveClient] = None,
    ) -> None:
        if settings.mode != BINANCE_VIRTUAL_MODE:
            raise RuntimeError("Binance virtual broker requires binance_virtual mode")
        if settings.binance_virtual_base_url not in ALLOWED_BINANCE_VIRTUAL_BASE_URLS:
            raise RuntimeError("Refusing to use a non-testnet Binance futures URL")
        self._settings = settings
        self._client = client or BinanceFuturesClient(
            api_key=os.getenv("BINANCE_TESTNET_API_KEY", ""),
            api_secret=os.getenv("BINANCE_TESTNET_SECRET_KEY", ""),
            base_url=settings.binance_virtual_base_url,
            recv_window_ms=settings.binance_recv_window_ms,
        )
        self._live_client = live_client or BinanceLiveClient()
        self._cash_balance = settings.starting_balance_usdt
        self._positions: Dict[str, Position] = {}
        # 2026-06-03 (codex S2): scan(_apply_local_position_update) ↔ monitor
        # (reconcile_runtime) 가 별도 스레드에서 _positions dict/Position 필드를 lock 없이
        # 동시 수정 → read-modify-write race(add-on qty/entry 갱신 ↔ reconcile qty 축소).
        # RLock 으로 '_positions dict 구조 + Position 필드 조작' 임계구역만 직렬화한다.
        # ⚠️ REST(new_order/cancel/positionRisk)는 절대 lock 안에 넣지 않는다 — monitor SL/TP
        # 집행이 네트워크 대기에 묶이는 S1 역효과 방지(codex). flag OFF 시 _position_guard()
        # 는 no-op(nullcontext) → 기존 동작 그대로(롤백). lock 은 _save_positions_to_disk
        # 호출(아래 507) 전에 초기화되어야 한다.
        self._positions_lock = threading.RLock()
        self._positions_lock_enabled = _positions_lock_enabled()
        # IMP-367 (Codex S1-B): save 직렬화 전용 락(paper `_save_lock` 와 동형). 없으면
        # save A 가 old snapshot(예: TP1 前 tp1_hit=False)을 뜬 뒤, save B 가 최신(TP1 後
        # tp1_hit=True)으로 replace, A 의 늦은 replace 가 old 로 되돌려 → 재시작 reconcile 시
        # qty 만 줄고 tp1_hit=False metadata 복원 → TP1 double-partial 재발. _positions_lock
        # 과 분리 — 디스크 I/O 가 monitor SL/TP 집행을 블로킹하지 않게.
        self._save_lock = threading.Lock()
        # S1-4: 마지막 로컬 포지션 변경(진입/추매/청산)의 monotonic 시각. background
        # reconciler snapshot freshness guard 용 — fetch 시작이 이 시각보다 과거면 그
        # snapshot 으로 destructive(ghost drop/qty 축소) apply 금지(stale 오판 차단).
        self._last_position_mutation_mono: float = 0.0
        # Gap2 (2026-06-04 codex-safety): 런타임 wallet resync 의 double-count race 가드.
        # submit_order 가 new_order REST~_apply(현금 반영) 동안 _inflight_order_count +1 →
        # resync 는 count>0 면 write skip(체결-적용 창에서 wallet 덮어쓰기로 delta 이중계상 차단).
        # _last_cash_resync_mono = 마지막 resync monotonic(스캔 매 사이클 호출돼도 self-throttle).
        self._inflight_order_count: int = 0
        self._last_cash_resync_mono: float = 0.0
        # S1-4: background reconciler 가 fast-fetch 한 positionRisk snapshot cache.
        # {raw, fetch_started_mono, fetched_at_mono, error}. monitor 는
        # reconcile_runtime(allow_fetch=False) 로 이 cache 만 사용(REST hot path 제거).
        self._reconcile_snapshot: Optional[dict] = None
        self._orders: list[OrderResult] = []
        self._configured_symbols: set[str] = set()
        self._log_path = log_path or settings.binance_virtual_order_log
        self._clock = clock or now_kst
        # IMP-100 (2026-05-24): 포지션 정합성 — 디스크 metadata load + 거래소 reconcile.
        # 우선순위: 거래소 응답 = SSOT (qty/entry/leverage/side). 디스크 = metadata 보조
        # (signal_engine, opened_at, initial_stop_loss, stop_loss, take_profit_1/2).
        # 환경변수: CRYPTO_POSITION_RECONCILE_ENABLED=1 default ON. 0 시 skip (테스트용).
        self._positions_path: Path = getattr(
            settings, "binance_virtual_positions_path",
            Path("data/positions_binance_virtual.json"),
        )
        self._reconcile_enabled = os.getenv(
            "CRYPTO_POSITION_RECONCILE_ENABLED", "1"
        ).strip().lower() not in {"0", "false", "no", "off"}
        if self._reconcile_enabled:
            disk_meta = self._load_positions_metadata_from_disk()
            self._reconcile_with_exchange(disk_meta)
            self._reconcile_cash_balance_with_exchange()
            # 재구성 후 디스크 재기록 (유령 포지션 제거 반영)
            self._save_positions_to_disk()
            # 거래소에 없는 종목 = 외부 청산 후보. 기본은 advisory-only이며
            # 별도 수동 승인 토큰 없이는 trade_log close 기록을 쓰지 않는다.
            try:
                from engine.learn.review.orphan_closer import auto_close_orphans, is_enabled
                from engine.learn.review import trade_logger as _tl_module
                if is_enabled():
                    active_symbols = set(self._positions.keys())
                    auto_close_orphans(
                        _tl_module,
                        active_symbols=active_symbols,
                        mode="binance_virtual",
                    )
            except Exception as _orphan_exc:  # noqa: BLE001
                logger.warning(
                    "IMP-100 — orphan auto-close failed (non-fatal): %s", _orphan_exc,
                )

    def _position_guard(self):
        """_positions 임계구역 컨텍스트매니저. flag ON → RLock(직렬화), OFF → no-op(기존 동작). = 락 계층 L2.

        ⭐ 락 계층 SSOT = executor.py `_ENTRY_LOCKS` 정의부(L1~L5 표·순서 불변식·L1·L2 통합금지 근거).

        ⚠️ 범위 한정(codex S2): '_positions dict 구조 + Position 필드 직접 조작'만 감싼다.
        REST 네트워크 호출(new_order/cancel/get_position_risk)은 절대 이 안에 두지 말 것
        — monitor SL/TP 집행이 네트워크 대기에 블로킹되는 S1 역효과. 또한 positions getter 가
        mutable Position 객체를 공유 반환하므로(호출부가 직접 mutate: position_monitor.py),
        이 lock 은 'dict 구조 + 내부 RMW write-write' 직렬화까지만 보장하고, 외부 호출부의
        lock 밖 Position 필드 read/write 까지 격리하지는 않는다(별건 — 본 변경 범위 외).
        RLock 이라 re-entrant — 같은 스레드 중첩 acquire 안전.
        """
        if getattr(self, "_positions_lock_enabled", False):
            return self._positions_lock
        return _NULL_POSITION_GUARD

    def _load_positions_metadata_from_disk(self) -> Dict[str, dict]:
        """디스크에서 metadata 로드. 손상되거나 없으면 빈 dict."""
        try:
            if not self._positions_path.exists():
                return {}
            with self._positions_path.open("r", encoding="utf-8") as fh:
                data = json.load(fh)
            if not isinstance(data, dict):
                return {}
            return data.get("positions", {}) or {}
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning(
                "IMP-100 — positions metadata load failed (%s), starting fresh",
                exc,
            )
            return {}

    def _save_positions_to_disk(self) -> None:
        """현재 포지션 + metadata 디스크 저장. 다음 부팅 시 reconcile 보조."""
        if not getattr(self, "_reconcile_enabled", True):
            return
        # IMP-367 (Codex S1-B): save 전체(snapshot+write+replace)를 `_save_lock` 으로 직렬화한다.
        # 그렇지 않으면 stale snapshot 의 늦은 replace 가 최신 SSOT(예: TP1 後 tp1_hit=True)를
        # 되돌려 double-partial 재발(paper `_save_lock` 와 동형 — 2026-06-04 codex S1 의 binance 판).
        # codex S2: snapshot 생성(self._positions.items() 순회)만 _position_guard() 로 직렬화 —
        # 동시 reconcile/_apply 의 dict 변경(del/추가)으로 'dictionary changed size during
        # iteration' 크래시 차단. 디스크 I/O(mkdir/write/replace)는 _position_guard 밖(I/O 지연이
        # 임계구역을 점유해 SL 집행을 늦추지 않게) — 단 _save_lock 안. payload 는 _position_guard
        # 안에서 완성된 순수 dict 라 밖에서 안전.
        with self._save_lock:
            with self._position_guard():
                payload = {
                    "saved_at": self._clock().isoformat(),
                    "positions": {
                        sym: {
                            "symbol": p.symbol,
                            "quantity": p.quantity,
                            "entry_price": p.entry_price,
                            "leverage": p.leverage,
                            "side": p.side.value if hasattr(p.side, "value") else str(p.side),
                            "stop_loss": p.stop_loss,
                            "take_profit_1": p.take_profit_1,
                            "take_profit_2": p.take_profit_2,
                            "initial_stop_loss": p.initial_stop_loss,
                            "initial_entry_price": getattr(p, "initial_entry_price", None),  # IMP-297
                            "pre_promotion_tp1": getattr(p, "pre_promotion_tp1", None),  # IMP-366
                            "max_favorable_r": getattr(p, "max_favorable_r", None),  # IMP-359
                            "time_stop_partial_done": bool(getattr(p, "time_stop_partial_done", False)),  # W2 F1
                            "be_moved_by_r": p.be_moved_by_r,
                            "tp1_hit": p.tp1_hit,
                            "partial_tp1_done": p.partial_tp1_done,
                            "pyramid_legs": p.pyramid_legs,
                            "initial_quantity": p.initial_quantity,
                            "signal_engine": p.signal_engine,
                            # Track D fix (2026-06-01): SCALP→SWING 승격 후 재시작 시
                            # trade_style 미영속 → SCALP 퇴행 → swing 포지션이 60min
                            # time-stop 으로 조기청산되던 버그. 승격 상태를 디스크에 보존.
                            "trade_style": p.trade_style.value if hasattr(p.trade_style, "value") else str(p.trade_style),
                            # M-E (2026-07-12): 진입 태그 영속(승격 후 SCALP≠SWING 재귀속용). enum→.value.
                            "entry_trade_style": (
                                p.entry_trade_style.value
                                if hasattr(getattr(p, "entry_trade_style", None), "value")
                                else getattr(p, "entry_trade_style", None)
                            ),
                            # Track A (2026-06-01): 승격 시각 보존 (재시작 후 이력 표시).
                            "promoted_at": p.promoted_at.isoformat() if getattr(p, "promoted_at", None) else None,
                            "trail_atr_mult": getattr(p, "trail_atr_mult", None),
                            "opened_at": p.opened_at.isoformat() if p.opened_at else None,
                            # Overhaul P3 (observe-only): zone 구조좌표 persist(재시작 보존).
                            "structural_exit_target": getattr(p, "structural_exit_target", None),
                            "structural_invalidation": getattr(p, "structural_invalidation", None),
                            "exit_target_density": getattr(p, "exit_target_density", 0),
                            "scenario_basis": getattr(p, "scenario_basis", "") or "",
                            "scenario_type": getattr(p, "scenario_type", "") or "",
                            # S4 (전략층): 소유 태그 persist(재시작 보존).
                            "strategy_id": getattr(p, "strategy_id", "") or "",
                            "entry_score": int(getattr(p, "entry_score", 0) or 0),  # E 승격 타점(영속)
                            "fire_mode": getattr(p, "fire_mode", "") or "",
                        }
                        for sym, p in self._positions.items()
                    },
                }
            try:
                self._positions_path.parent.mkdir(parents=True, exist_ok=True)
                # 디스크 I/O 는 _position_guard 밖(SL 집행 무차단)이되 _save_lock 안 — tmp 파일명에
                # 고유 토큰을 붙여 동시 writer 격리 + replace(atomic rename). _save_lock 직렬화로
                # stale snapshot 의 late replace 자체가 차단된다(IMP-367 S1-B).
                tmp = self._positions_path.with_suffix(
                    self._positions_path.suffix + f".{uuid4().hex[:8]}.tmp"
                )
                try:
                    with tmp.open("w", encoding="utf-8") as fh:
                        json.dump(payload, fh, sort_keys=True)
                    tmp.replace(self._positions_path)
                except OSError:
                    tmp.unlink(missing_ok=True)  # 실패 시 orphan tmp best-effort 정리 후 재raise
                    raise
            except OSError as exc:
                logger.warning("IMP-100 — positions metadata save failed: %s", exc)

    def _reconcile_cash_balance_with_exchange(self) -> None:
        """거래소 USDT walletBalance를 SSOT로 _cash_balance 갱신.

        시작 시 settings.starting_balance_usdt(10000 default) 하드코딩 문제 해결.
        실패 시 기존 값 유지 + warning. 봇 동작은 멈추지 않음.
        """
        try:
            wallet = self._client.get_account_balance("USDT")
        except (BinanceVirtualError, AttributeError) as exc:
            logger.warning(
                "cash_balance reconcile — exchange fetch fail (%s), keeping starting=%.2f",
                exc, self._cash_balance,
            )
            return
        if wallet is None or wallet <= 0:
            logger.warning(
                "cash_balance reconcile — exchange returned %s, keeping starting=%.2f",
                wallet, self._cash_balance,
            )
            return
        prev = self._cash_balance
        self._cash_balance = float(wallet)
        logger.info(
            "cash_balance reconcile — exchange USDT walletBalance=%.2f (was starting=%.2f)",
            self._cash_balance, prev,
        )

    def resync_cash_balance_with_exchange(
        self, *, min_interval_sec: Optional[float] = None
    ) -> bool:
        """Gap2 (2026-06-04 codex-safety): 런타임 USDT walletBalance 재동기화.

        boot reconcile(``_reconcile_cash_balance_with_exchange``)은 init 1회뿐 → runtime 에는
        ``_cash_balance`` 가 local delta(realized_pnl - fee)로만 누적된다. funding fee 미반영,
        외부/native 청산 PnL(runtime reconcile 은 qty 만 축소하고 cash 는 미기입), fee 라운딩
        으로 거래소 지갑과 드리프트 → 이 equity 가 risk sizing(risk_submit.py)·live_drawdown 에
        쓰여 사이징/DD 가 왜곡된다. 주기적으로 거래소 USDT walletBalance(=입금+실현PnL, boot 와
        동일 소스)를 SSOT 로 덮어써 드리프트를 제거한다.

        ⚠️ USDT-only 모델 — USDC/BTC 담보는 equity 에 포함하지 않는다(boot reconcile 과 일관).
        다중자산(multi-assets) total equity 모델로 전환하려면 별도 소스가 필요(잔여로 추적).

        double-count race 가드(codex): wallet REST 는 lock 밖, write 는 ``_position_guard()``
        안에서 하되 (1) in-flight 주문 0건 (2) fetch 시작 이후 local mutation 없음 일 때만 덮어
        쓴다. new_order 체결이 wallet 에 반영됐는데 그 ``_apply`` delta 가 write '후'에 더해지는
        창은 ``_inflight_order_count`` 가 막는다(submit_order 가 new_order~_apply 동안 +1).

        Args:
            min_interval_sec: 최소 호출 간격(초). None 이면 env(``CRYPTO_CASH_RESYNC_INTERVAL_SEC``,
                default 300). 스캔 루프가 매 사이클 호출해도 self-throttle. <=0 이면 매 호출 수행.

        Returns: True=resync 수행, False=비활성/throttle/실패/race-skip.
        """
        if not _cash_resync_enabled():
            return False
        if min_interval_sec is None:
            min_interval_sec = _cash_resync_interval_sec()
        now_mono = time.monotonic()
        if (
            min_interval_sec > 0
            and self._last_cash_resync_mono > 0
            and (now_mono - self._last_cash_resync_mono) < min_interval_sec
        ):
            return False  # throttle — 직전 resync 이후 간격 미경과
        # throttle stamp 는 fetch 전에 찍는다(실패해도 즉시 재호출로 API 를 두드리지 않게).
        self._last_cash_resync_mono = now_mono
        fetch_start_mono = time.monotonic()  # race 가드용 — wallet fetch '이전' 시각
        try:
            wallet = self._client.get_account_balance("USDT")
        except (BinanceVirtualError, AttributeError) as exc:
            logger.warning(
                "cash resync — exchange fetch fail (%s), keeping local=%.2f",
                exc, self._cash_balance,
            )
            return False
        if wallet is None or wallet <= 0:
            # 런타임 0/음수: API 이상이 훨씬 흔하다(진짜 0 = testnet 전액 손실, 희귀). glitchy 0
            # 으로 equity 를 0 으로 만들면 live_dd kill 오발동 위험 → 덮어쓰지 않고 ERROR 로 인지만
            # 한다(status quo 와 동일하게 보수적; fail-closed 전환은 owner 정책 — 잔여로 보고).
            logger.error(
                "cash resync — exchange walletBalance=%s (abnormal), keeping local=%.2f",
                wallet, self._cash_balance,
            )
            return False
        with self._position_guard():
            # codex S1: 체결-적용 창(new_order~_apply) 에 있으면 write 보류 → double-count 차단.
            if self._inflight_order_count != 0:
                logger.info(
                    "cash resync — skip (%d order(s) in-flight, double-count guard)",
                    self._inflight_order_count,
                )
                return False
            # fetch 시작 이후 local _apply(cash mutation) 가 끼었으면 stale → 보류(다음 사이클).
            if self._last_position_mutation_mono >= fetch_start_mono:
                logger.info("cash resync — skip (local mutation raced fetch, double-count guard)")
                return False
            prev = self._cash_balance
            self._cash_balance = float(wallet)
        drift = float(wallet) - prev
        if abs(drift) > 1e-9:
            logger.warning(
                "cash resync — exchange USDT walletBalance=%.4f, local was %.4f "
                "(drift %+.4f) → synced",
                float(wallet), prev, drift,
            )
        return True

    def fetch_user_trades(
        self,
        symbol: str,
        *,
        start_ms: Optional[int] = None,
        limit: int = 500,
    ) -> Optional[list]:
        """userTrades(실현손익 SSOT) 조회 wrapper — 실패 시 None(호출자가 추정 폴백).

        ghost-drop(외부/native 청산) 회계 전용(engine/execute/execution/external_close_accounting).
        client.get_user_trades 가 raise(네트워크/429/서명/타임아웃) 하면 None 으로 정규화한다
        (positionRisk reconcile wrapper 와 동일 fail-soft 계약). REST 자체는 lock 밖 —
        monitor SL/TP 집행을 블로킹하지 않는다(get_user_trades 가 retry_429_sleep=0 fail-fast).
        """
        try:
            return self._client.get_user_trades(symbol, start_ms=start_ms, limit=limit)
        except (BinanceVirtualError, AttributeError) as exc:
            logger.warning(
                "userTrades fetch failed %s (start_ms=%s): %s", symbol, start_ms, exc,
            )
            return None

    def _reconcile_with_exchange(self, disk_meta: Dict[str, dict]) -> None:
        """거래소 positionRisk 응답을 SSOT로 _positions 재구성.

        - 거래소 비제로 포지션 → Position 객체 신규 생성 (qty/entry/leverage/side)
        - 디스크 metadata 있으면 SL/TP/signal_engine/opened_at 등 보조 필드 복원
        - 거래소엔 없는데 디스크엔 있는 symbol → 유령 포지션, 무시
        """
        try:
            raw = self._client.get_position_risk()
        except (BinanceVirtualError, AttributeError) as exc:
            logger.warning(
                "IMP-100 — exchange positionRisk fetch failed (%s); "
                "falling back to disk-only state",
                exc,
            )
            # 디스크만 신뢰 (degraded mode)
            self._restore_from_disk_only(disk_meta)
            return

        restored: Dict[str, Position] = {}
        for entry in raw:
            try:
                symbol = entry.get("symbol", "")
                pos_amt = float(entry.get("positionAmt", 0) or 0)
                if symbol == "" or abs(pos_amt) < 1e-12:
                    continue
                entry_price = float(entry.get("entryPrice", 0) or 0)
                leverage = int(float(entry.get("leverage", 1) or 1))
                if entry_price <= 0:
                    logger.warning(
                        "IMP-100 — %s entryPrice=%s invalid, skipping reconcile",
                        symbol, entry_price,
                    )
                    continue
                side = PositionSide.LONG if pos_amt > 0 else PositionSide.SHORT
                quantity = abs(pos_amt)
                meta = disk_meta.get(symbol, {}) if isinstance(disk_meta, dict) else {}
                # 디스크 metadata 가 다른 side 라면 무시 (거래소 우선)
                if meta.get("side") and meta["side"] != side.value:
                    meta = {}
                opened_at_raw = meta.get("opened_at")
                opened_at = None
                if opened_at_raw:
                    try:
                        opened_at = datetime.fromisoformat(opened_at_raw)
                    except (TypeError, ValueError):
                        opened_at = None
                promoted_at = _parse_iso_dt(meta.get("promoted_at"))  # Track A
                restored[symbol] = Position(
                    symbol=symbol,
                    quantity=quantity,
                    entry_price=entry_price,
                    leverage=max(1, leverage),
                    side=side,
                    stop_loss=meta.get("stop_loss"),
                    take_profit_1=meta.get("take_profit_1"),
                    take_profit_2=meta.get("take_profit_2"),
                    initial_stop_loss=meta.get("initial_stop_loss"),
                    be_moved_by_r=bool(meta.get("be_moved_by_r", False)),
                    tp1_hit=bool(meta.get("tp1_hit", False)),
                    partial_tp1_done=bool(meta.get("partial_tp1_done", False)),
                    pyramid_legs=int(meta.get("pyramid_legs", 0) or 0),
                    initial_quantity=float(meta.get("initial_quantity", quantity) or quantity),
                    opened_at=opened_at,
                    signal_engine=str(meta.get("signal_engine", "") or ""),
                    trail_atr_mult=meta.get("trail_atr_mult"),
                    # Track D fix (2026-06-01): 승격된 swing 스타일 복원 (구버전 디스크 →
                    # 키 없으면 "scalp" 기본 = 하위호환). Position.__post_init__ 이 str→enum 변환.
                    trade_style=meta.get("trade_style") or "scalp",
                    # M-E: 진입 태그 복원(구버전 키없음→None→__post_init__ 가 trade_style 로 폴백, 하위호환).
                    entry_trade_style=meta.get("entry_trade_style") or None,
                    promoted_at=promoted_at,  # Track A: 승격 이력 복원
                    # IMP-297: 디스크 meta 의 첫 진입가 복원(없으면 __post_init__ 이 거래소 avg fallback).
                    initial_entry_price=meta.get("initial_entry_price"),
                    pre_promotion_tp1=meta.get("pre_promotion_tp1"),  # IMP-366
                    max_favorable_r=meta.get("max_favorable_r"),  # IMP-359
                    time_stop_partial_done=bool(meta.get("time_stop_partial_done", False)),  # W2 F1
                    # Overhaul P3 (observe-only): zone 구조좌표 복원(구버전 → 키 없으면 default = 하위호환).
                    structural_exit_target=meta.get("structural_exit_target"),
                    structural_invalidation=meta.get("structural_invalidation"),
                    exit_target_density=int(meta.get("exit_target_density", 0) or 0),
                    scenario_basis=str(meta.get("scenario_basis", "") or ""),
                    scenario_type=str(meta.get("scenario_type", "") or ""),
                    # S4 (전략층): 소유 태그 복원(구버전 meta = 키 없음 → "" 하위호환).
                    strategy_id=str(meta.get("strategy_id", "") or ""),
                    entry_score=int(meta.get("entry_score", 0) or 0),  # E 승격 타점(reconcile 영속)
                    fire_mode=str(meta.get("fire_mode", "") or ""),
                )
            except (TypeError, ValueError) as exc:
                logger.warning(
                    "IMP-100 — reconcile entry parse failed %s: %s", entry, exc
                )
                continue
        self._positions = restored
        if restored:
            logger.info(
                "IMP-100 — reconciled %d position(s) from exchange: %s",
                len(restored), list(restored.keys()),
            )
        else:
            logger.info("IMP-100 — exchange returned no open positions")
        # 거래소 통신 성공 경로에서만 보호주문 verify/re-arm(disk-only 폴백은 미호출 —
        # 거래소 상태 미확인이라 verify 불가). 실패는 warning + 계속(부팅 crash 금지).
        self._rearm_protective_orders_on_boot()

    def _restore_from_disk_only(self, disk_meta: Dict[str, dict]) -> None:
        """거래소 fetch 실패 시 디스크 metadata 기반 복원 (degraded)."""
        if not disk_meta:
            return
        for symbol, meta in disk_meta.items():
            try:
                side_str = str(meta.get("side", "long") or "long").lower()
                side = PositionSide(side_str) if side_str else PositionSide.LONG
                qty = float(meta.get("quantity", 0) or 0)
                entry_price = float(meta.get("entry_price", 0) or 0)
                if qty <= 0 or entry_price <= 0:
                    continue
                opened_at_raw = meta.get("opened_at")
                opened_at = None
                if opened_at_raw:
                    try:
                        opened_at = datetime.fromisoformat(opened_at_raw)
                    except (TypeError, ValueError):
                        opened_at = None
                promoted_at = _parse_iso_dt(meta.get("promoted_at"))  # Track A
                self._positions[symbol] = Position(
                    symbol=symbol,
                    quantity=qty,
                    entry_price=entry_price,
                    leverage=int(meta.get("leverage", 1) or 1),
                    side=side,
                    stop_loss=meta.get("stop_loss"),
                    take_profit_1=meta.get("take_profit_1"),
                    take_profit_2=meta.get("take_profit_2"),
                    initial_stop_loss=meta.get("initial_stop_loss"),
                    be_moved_by_r=bool(meta.get("be_moved_by_r", False)),
                    tp1_hit=bool(meta.get("tp1_hit", False)),
                    partial_tp1_done=bool(meta.get("partial_tp1_done", False)),
                    pyramid_legs=int(meta.get("pyramid_legs", 0) or 0),
                    initial_quantity=float(meta.get("initial_quantity", qty) or qty),
                    opened_at=opened_at,
                    signal_engine=str(meta.get("signal_engine", "") or ""),
                    trail_atr_mult=meta.get("trail_atr_mult"),
                    # Track D fix (2026-06-01): 승격된 swing 스타일 복원 (disk-only degraded 경로).
                    trade_style=meta.get("trade_style") or "scalp",
                    # M-E: 진입 태그 복원(구버전 키없음→None→__post_init__ 가 trade_style 로 폴백, 하위호환).
                    entry_trade_style=meta.get("entry_trade_style") or None,
                    promoted_at=promoted_at,  # Track A: 승격 이력 복원
                    initial_entry_price=meta.get("initial_entry_price"),  # IMP-297
                    pre_promotion_tp1=meta.get("pre_promotion_tp1"),  # IMP-366
                    max_favorable_r=meta.get("max_favorable_r"),  # IMP-359
                    time_stop_partial_done=bool(meta.get("time_stop_partial_done", False)),  # W2 F1
                    # Overhaul P3 (observe-only): zone 구조좌표 복원(disk-only degraded 경로, 하위호환).
                    structural_exit_target=meta.get("structural_exit_target"),
                    structural_invalidation=meta.get("structural_invalidation"),
                    exit_target_density=int(meta.get("exit_target_density", 0) or 0),
                    scenario_basis=str(meta.get("scenario_basis", "") or ""),
                    scenario_type=str(meta.get("scenario_type", "") or ""),
                    # S4 (전략층): 소유 태그 복원(구버전 meta = 키 없음 → "" 하위호환).
                    strategy_id=str(meta.get("strategy_id", "") or ""),
                    entry_score=int(meta.get("entry_score", 0) or 0),  # E 승격 타점(reconcile 영속)
                    fire_mode=str(meta.get("fire_mode", "") or ""),
                )
            except (TypeError, ValueError) as exc:
                logger.warning(
                    "IMP-100 — disk-only restore failed for %s: %s", symbol, exc
                )

    def _is_within_drop_grace(self, position: "Position") -> bool:
        """IMP(2026-06-01 S1): 방금 연 포지션이 ghost-drop grace 내인가.

        opened_at 이후 grace_sec 미만이면 True(드롭 보류 — 거래소 propagation lag).
        grace<=0(legacy)/opened_at 없음/계산불가 → False(기존 즉시 드롭).
        """
        grace = _runtime_drop_grace_sec()
        if grace <= 0:
            return False
        opened = getattr(position, "opened_at", None)
        if not isinstance(opened, datetime):
            return False
        try:
            now = self._clock()
            if opened.tzinfo is None and now.tzinfo is not None:
                opened = opened.replace(tzinfo=now.tzinfo)
            elif opened.tzinfo is not None and now.tzinfo is None:
                now = now.replace(tzinfo=opened.tzinfo)
            age = (now - opened).total_seconds()
        except (TypeError, ValueError):
            return False
        if age < 0:  # clock skew
            age = 0.0
        return age < grace

    def refresh_reconcile_snapshot(self) -> bool:
        """S1-4 background reconciler 전용: positionRisk 를 fast(429 fail-fast) fetch 해
        내부 snapshot cache 를 갱신한다. monitor 는 reconcile_runtime(allow_fetch=False) 로
        이 cache 만 사용 → SL/TP hot path 가 REST 60s sleep 에 막히지 않는다.

        Returns: True=신선 snapshot 저장, False=fetch 실패(429/network — error snapshot 저장).
        """
        started = time.monotonic()
        try:
            raw = self._client.get_position_risk(fast=True)
        except (BinanceVirtualError, AttributeError) as exc:
            self._reconcile_snapshot = {
                "raw": None,
                "fetch_started_mono": started,
                "fetched_at_mono": time.monotonic(),
                "error": str(exc),
            }
            logger.debug("[reconcile] fast positionRisk fetch 실패: %s", exc)
            return False
        self._reconcile_snapshot = {
            "raw": raw,
            "fetch_started_mono": started,
            "fetched_at_mono": time.monotonic(),
            "error": None,
        }
        return True

    def update_reconcile_snapshot_from_user_stream(self, positions: Dict[str, dict]) -> None:
        """S1-4 C: user data stream(ACCOUNT_UPDATE) 실시간 snapshot → _reconcile_snapshot.
        REST 폴링 대신 push 로 ghost/qty 즉시 반영(S2 해소). ACCOUNT_UPDATE 에 leverage 없음
        → local position 값 보충(leverage drift sync no-op 보장), entry 0(미수신)도 local 보충.
        positions: {SYMBOL: {qty(>0), side('LONG'/'SHORT'), entry}}. user stream 이 pa=0(청산)은
        이미 제외하므로 여기 오는 건 nonzero. (local 에만 있고 여기 없으면 reconcile 이 ghost drop
        — 그래서 C-4 에서 연결/재연결 직후 REST baseline 주입이 필수: codex(2) 이벤트단독 SSOT 금지.)"""
        raw = []
        for sym, p in positions.items():
            try:
                side = p.get("side", "LONG")
                qty = abs(float(p.get("qty", 0) or 0))
                if qty <= 0:
                    continue
                signed_qty = qty if side == "LONG" else -qty
                local = self._positions.get(sym)
                lev = local.leverage if local is not None else 1
                entry = float(p.get("entry", 0) or 0)
                if entry <= 0 and local is not None:
                    entry = local.entry_price
                raw.append({
                    "symbol": sym,
                    "positionAmt": str(signed_qty),
                    "entryPrice": str(entry),
                    "leverage": str(lev),
                })
            except (TypeError, ValueError, AttributeError):
                continue
        self._reconcile_snapshot = {
            "raw": raw,
            "fetch_started_mono": time.monotonic(),
            "fetched_at_mono": time.monotonic(),
            "error": None,
        }

    def reconcile_runtime(self, snapshot: Optional[dict] = None, *, allow_fetch: bool = True, max_snapshot_age_sec: float = 60.0) -> list[str]:
        """런타임 포지션 정합 — 거래소 SSOT 로 로컬 _positions 의 유령 포지션 제거.

        부팅 reconcile(IMP-100, ``_reconcile_with_exchange``)과 달리 살아있는
        포지션의 in-memory 세션 상태(tp1_hit, ratcheted stop_loss 등)는 보존한다.
        거래소 positionRisk 에 없는(외부/네이티브 청산된) 로컬 포지션만 제거하여
        PositionMonitor 의 reduce-only 청산 재발사 무한루프(거래소
        'ReduceOnly Order is rejected' 폭주)를 차단한다.

        거래소가 더 작은 nonzero 수량을 보고하면(부분 청산) 로컬 quantity 를
        그 값으로 낮춰 'reduce-only quantity exceeds' 거부도 예방한다.

        S1-4 (raw 결정 3경로):
        - snapshot 인자: background 가 fast-fetch 한 cache dict → 그 raw 로 apply(REST X).
        - allow_fetch=True (기존 무인자 호출, 하위호환): 직접 get_position_risk() fetch.
        - allow_fetch=False (monitor hot path): 내부 _reconcile_snapshot 만 사용, cache
          miss/error 면 no-op([]) — REST 60s sleep 으로 SL 집행이 막히는 것 방지.
        freshness guard: fetch 가 마지막 포지션 mutation 보다 과거면 stale → destructive
        apply 보류(추매 직후 stale snapshot 이 ghost/qty 축소로 오판하는 것 차단, codex S1).

        Returns: 제거된 유령 symbol 리스트 (없으면 빈 리스트).
        """
        if not getattr(self, "_reconcile_enabled", True):
            return []
        # Gap1 (2026-06-04 codex-safety): 로컬 장부가 비어도 '이미 손에 든 raw'(snapshot 인자 /
        # allow_fetch=False cache)가 있으면 거래소-only orphan adopt 위해 진행한다. 단 빈 장부
        # 때문에 '새 REST fetch' 를 트리거하지는 않는다(기존 계약 — empty local + snapshot 없음 +
        # allow_fetch=True → REST 0회: test_runtime_reconcile_noop_when_no_local_positions).
        # orphan-adopt OFF 면 기존처럼 빈 장부에서 즉시 반환.
        if not self._positions:
            if not _reconcile_adopt_orphans_enabled() or (snapshot is None and allow_fetch):
                return []
        fetch_started_mono: Optional[float] = None
        if snapshot is not None:
            raw = snapshot.get("raw")
            fetch_started_mono = snapshot.get("fetch_started_mono")
            if raw is None:
                return []  # error snapshot — local 보존
        elif allow_fetch:
            fetch_started_mono = time.monotonic()  # fetch 전 stamp(정확한 freshness)
            try:
                raw = self._client.get_position_risk()
            except (BinanceVirtualError, AttributeError) as exc:
                logger.warning(
                    "runtime reconcile — positionRisk fetch failed (%s); keeping local state",
                    exc,
                )
                return []
        else:
            cached = self._reconcile_snapshot
            if not cached or cached.get("raw") is None:
                return []  # cache miss/error → no-op (monitor hot path 무차단)
            # S1(codex): snapshot TTL — user stream stale/끊김 + REST 백스톱 지연으로 오래된
            # snapshot 이면 destructive(ghost drop) 금지(stale 오삭제 차단, background 갱신까지 보류).
            _fetched = cached.get("fetched_at_mono", 0.0) or 0.0
            if _fetched > 0 and (time.monotonic() - _fetched) > max_snapshot_age_sec:
                return []
            raw = cached["raw"]
            fetch_started_mono = cached.get("fetch_started_mono")
        # S1-4 freshness guard: fetch 가 마지막 mutation 보다 과거면 stale → destructive 보류
        if (
            fetch_started_mono is not None
            and fetch_started_mono < self._last_position_mutation_mono
        ):
            logger.info(
                "[reconcile] snapshot stale (fetch_started<last_mutation) → destructive apply 보류"
            )
            return []
        exchange_amt: Dict[str, float] = {}
        exchange_pos: Dict[str, dict] = {}  # IMP-292: nonzero 포지션 메타(side/entry/lev)
        for entry in raw:
            try:
                sym = entry.get("symbol", "")
                if not sym:
                    continue
                amt = float(entry.get("positionAmt", 0) or 0)
                exchange_amt[sym] = amt
                if abs(amt) >= 1e-12:
                    exchange_pos[sym] = {
                        "qty": abs(amt),
                        "side": PositionSide.LONG if amt > 0 else PositionSide.SHORT,
                        "entry_price": float(entry.get("entryPrice", 0) or 0),
                        "leverage": max(1, int(float(entry.get("leverage", 1) or 1))),
                    }
            except (TypeError, ValueError):
                continue
        # codex S2: 거래소 raw 파싱(REST 결과)은 lock 밖, '_positions 구조/필드 조작' 만
        # _position_guard() 로 직렬화(scan _apply 와의 write-write race 차단). 디스크 저장은
        # lock 해제 후 — _save_positions_to_disk 가 snapshot build 만 재-lock(I/O 는 밖).
        with self._position_guard():
            dropped, changed, adopted = self._apply_runtime_reconcile(
                exchange_amt, exchange_pos, fetch_started_mono=fetch_started_mono,
            )
        if changed:
            self._save_positions_to_disk()
        if dropped:
            logger.warning(
                "runtime reconcile — dropped %d ghost position(s) absent on exchange: %s",
                len(dropped), dropped,
            )
            # IMP-346 (Codex S1): 외부/수동/네이티브 청산으로 거래소가 flat → 로컬 ghost drop
            # 시, 그 심볼의 거래소-잔존 protective/disaster STOP(이제 algo 주문)은 positionRisk
            # reconcile 에 안 잡히는 orphan 이 된다(reconcile 은 포지션만 보고 주문은 안 봄).
            # native/disaster 보호가 켜져 있을 때만 dropped 심볼의 보호주문을 정리한다
            # (_position_guard 밖 — REST). 실패는 경고(orphan < 무방비; 다음 정리 대기).
            try:
                from engine.execute.execution.paper_broker import (
                    is_exchange_native_protection_enabled,
                )
                if (
                    is_exchange_native_protection_enabled()
                    or is_exchange_native_disaster_stop_enabled()
                ):
                    for _sym in dropped:
                        self.cancel_protective_orders(_sym)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "[IMP-346] ghost-drop protective cancel failed: %s", exc,
                )
        if adopted:
            # Gap1: 거래소-only(외부진입/크래시생존/오삭제후재출현) orphan 을 로컬 편입(bare
            # Position, SL=None). 이후 scan-loop IMP-101 이 ATR SL/TP 부여 → 자동관리. 그 전까지
            # find_orphan_position_symbols 가 신규진입을 차단(bot.py IMP-101). 편입 시점엔
            # 거래소-native 보호주문이 없으므로 ERROR 로 즉시 인지하게 한다.
            logger.error(
                "runtime reconcile — ADOPTED %d exchange-only orphan position(s) into local "
                "book (metadata-less; IMP-101 scan-loop will assign SL/TP): %s",
                len(adopted), adopted,
            )
        return dropped

    def _apply_runtime_reconcile(
        self,
        exchange_amt: Dict[str, float],
        exchange_pos: Dict[str, dict],
        *,
        fetch_started_mono: Optional[float] = None,
    ) -> tuple[list[str], bool, list[str]]:
        """reconcile_runtime 의 _positions 조작부(ghost drop / qty·side·entry·leverage sync /
        Gap1 orphan adopt).

        ⚠️ 호출자가 _position_guard() 를 보유한 상태에서만 호출(codex S2: scan _apply 와의
        write-write race 직렬화). 순수 in-memory _positions/Position 조작 — REST/디스크 I/O
        없음(디스크 저장은 호출자가 lock 해제 후 수행). Returns: (dropped, changed, adopted).

        fetch_started_mono: Gap1 orphan adopt 의 in-lock freshness recheck 용(stale snapshot
        으로 방금 닫힌 포지션 재-adopt 방지). None 이면 recheck 생략.
        """
        dropped: list[str] = []
        adopted: list[str] = []  # Gap1: 거래소-only orphan 으로 신규 편입한 symbol
        changed = False  # IMP-292: drift sync 변경 시에도 디스크 저장 트리거
        sync_drift = _runtime_reconcile_sync_drift()
        for symbol in list(self._positions.keys()):
            amt = exchange_amt.get(symbol, 0.0)
            if abs(amt) < 1e-12:
                # 거래소에 포지션 없음 = 유령 (외부/네이티브 청산됨).
                # ⚠️ IMP(2026-06-01 S1 fix): 방금 연 포지션은 거래소 positionRisk
                # propagation lag 로 아직 0/누락일 수 있다 → grace 내면 드롭 보류
                # (race 로 라이브 포지션 오삭제 → 중복 재진입 방지). grace 후엔 정상 드롭.
                if self._is_within_drop_grace(self._positions[symbol]):
                    logger.warning(
                        "runtime reconcile — skip ghost-drop %s (fresh, within %ds grace; "
                        "exchange propagation lag)", symbol, _runtime_drop_grace_sec())
                    continue
                del self._positions[symbol]
                dropped.append(symbol)
                changed = True
                continue
            # 부분 청산 반영: 거래소 수량이 로컬보다 작으면 로컬을 낮춤
            local = self._positions[symbol]
            exch_qty = abs(amt)
            exch = exchange_pos.get(symbol)

            # IMP-292 ①: SIDE MISMATCH → 거래소 기준 rebuild (qty reduce/adopt 보다 우선).
            # wrong-side 유지 시 PositionMonitor SL/TP·full-close 방향·PnL 전부 역전(치명).
            # grace 로 미루지 않음 — wrong-side 관리가 lag 보다 위험.
            if sync_drift and exch is not None and local.side != exch["side"]:
                if exch["entry_price"] > 0:
                    self._positions[symbol] = Position(
                        symbol=symbol,
                        quantity=exch["qty"],
                        entry_price=exch["entry_price"],
                        leverage=exch["leverage"],
                        side=exch["side"],
                        initial_quantity=exch["qty"],
                    )
                    logger.error(
                        "runtime reconcile — %s SIDE DRIFT local=%s → exchange=%s → REBUILD "
                        "(세션상태 무효화, 재adoption 대상)",
                        symbol, local.side.value, exch["side"].value,
                    )
                    changed = True
                    continue  # rebuild 했으니 이 symbol 의 이후 qty/meta sync 건너뜀
                # ⚠️ Codex S1 fix: rebuild 불가(거래소 entry invalid)여도 fallthrough 금지.
                # wrong-side local 에 qty reduce/adopt·leverage sync 가 적용되면 더 위험 →
                # 이 symbol 은 손대지 않고 skip (다음 틱 재시도, 그때 entry 정상화되면 rebuild).
                logger.error(
                    "runtime reconcile — %s side drift 이나 거래소 entryPrice=%s invalid → "
                    "rebuild 보류 + qty/meta sync skip (wrong-side 미변경, 다음 틱 재시도)",
                    symbol, exch["entry_price"],
                )
                continue

            if exch_qty + 1e-9 < local.quantity:
                logger.warning(
                    "runtime reconcile — %s qty drift local=%.8f → exchange=%.8f",
                    symbol, local.quantity, exch_qty,
                )
                local.quantity = exch_qty
                changed = True
            elif exch_qty > local.quantity + 1e-9:
                # ⚠️ IMP(2026-06-01 S1 fix): 거래소 수량 > 로컬(예: ghost-race 중복진입 잔재).
                # 미처리 시 full-close 가 local.quantity 만 청산 → 초과분 unmanaged orphan.
                # adopt: 로컬 qty 를 거래소에 맞춰 올려 full-close 가 전량 flatten 하게(orphan heal).
                if _reconcile_adopt_exchange_qty():
                    logger.warning(
                        "runtime reconcile — %s exchange qty %.8f > local %.8f → ADOPT "
                        "(중복/외부 진입 추정, full-close 가 전량 청산하도록 흡수)",
                        symbol, exch_qty, local.quantity,
                    )
                    local.quantity = exch_qty
                    changed = True
                else:
                    logger.warning(
                        "runtime reconcile — %s exchange qty %.8f > local %.8f (adopt OFF) "
                        "→ 초과분 unmanaged 가능", symbol, exch_qty, local.quantity,
                    )

            # IMP-292 ②: SAME-SIDE entry_price / leverage drift sync (거래소 SSOT).
            # propagation lag 동안(drop-grace 내) 보류 — lag/부분 snapshot 오동기화 방지.
            if (
                sync_drift
                and exch is not None
                and local.side == exch["side"]  # Codex S1 fix: same-side 일 때만 (방어)
                and not self._is_within_drop_grace(local)
            ):
                if exch["entry_price"] > 0 and local.entry_price > 0:
                    rel = abs(exch["entry_price"] - local.entry_price) / local.entry_price
                    if rel > _ENTRY_DRIFT_THRESHOLD:
                        logger.warning(
                            "runtime reconcile — %s entry drift local=%.8f → exchange=%.8f "
                            "(%.2fbps) → sync (initial_stop_loss=R기준선 유지)",
                            symbol, local.entry_price, exch["entry_price"], rel * 10000,
                        )
                        local.entry_price = exch["entry_price"]
                        changed = True
                if exch["leverage"] != local.leverage:
                    logger.warning(
                        "runtime reconcile — %s leverage drift local=%dx → exchange=%dx → sync",
                        symbol, local.leverage, exch["leverage"],
                    )
                    local.leverage = exch["leverage"]
                    changed = True

        # Gap1 (2026-06-04 codex-safety): 거래소-only orphan adopt — 거래소엔 nonzero 인데 로컬
        # _positions 에 없는 symbol 을 bare Position 으로 편입(stop_loss=None, signal_engine="").
        # init _reconcile_with_exchange 는 거래소→로컬 전체 rebuild 로 orphan 을 흡수하지만 runtime
        # reconcile 은 로컬 symbol 만 순회 → 외부진입/크래시생존/오삭제후재출현 포지션이
        # PositionMonitor·risk 회계 밖에 남던 갭. bare 편입 시 (1) heat/duplicate/correlation/
        # concurrent 회계에 포함 (2) scan-loop IMP-101(position_adopter)이 ATR SL/TP 부여해 자동
        # 관리 (3) 그 전까지 find_orphan 이 신규진입 차단(이중 안전망). SL 은 여기서 만들지 않는다
        # (IMP-101 = SL/TP SSOT, DRY). monitor 는 stop_loss=None 이면 자동관리 skip → reduce-only
        # 재발사 루프 위험 없음. flag OFF 시 미편입(기존 동작).
        if _reconcile_adopt_orphans_enabled():
            # in-lock freshness recheck(codex): outer guard(reconcile_runtime) 와 lock 획득 사이
            # race 로 snapshot 이 stale 해졌을 수 있다 → fetch 가 마지막 mutation 보다 과거면 방금
            # 닫힌 포지션을 재-adopt 할 위험 → 보류(다음 틱 재시도).
            _stale = (
                fetch_started_mono is not None
                and fetch_started_mono < self._last_position_mutation_mono
            )
            if not _stale:
                for symbol, meta in exchange_pos.items():
                    if symbol in self._positions:
                        continue
                    entry_price = meta.get("entry_price", 0.0)
                    if entry_price is None or entry_price <= 0:
                        # init reconcile 과 동일 정책(entryPrice<=0 skip — SL/R 수식 불가).
                        logger.warning(
                            "runtime reconcile — orphan %s entryPrice=%s invalid → adopt skip",
                            symbol, entry_price,
                        )
                        continue
                    self._positions[symbol] = Position(
                        symbol=symbol,
                        quantity=meta["qty"],
                        entry_price=entry_price,
                        leverage=meta["leverage"],
                        side=meta["side"],
                        initial_quantity=meta["qty"],
                    )
                    adopted.append(symbol)
                    changed = True
        return dropped, changed, adopted

    @property
    def cash_balance(self) -> float:
        return self._cash_balance

    @property
    def positions(self) -> Dict[str, Position]:
        # codex S2: dict 스냅샷 복사를 lock 하에 수행 → 동시 reconcile/_apply 의 구조 변경 중
        # 복사로 인한 'dictionary changed size during iteration' 차단. ⚠️ 반환 dict 안의
        # Position 은 공유 mutable 객체(호출부가 직접 mutate: position_monitor.py) — 이 lock 은
        # dict 구조 스냅샷만 보장하고 객체 필드의 lock 밖 동시 mutate 까지 막지는 않는다.
        with self._position_guard():
            return dict(self._positions)

    @property
    def orders(self) -> list[OrderResult]:
        return list(self._orders)

    @staticmethod
    def _build_order_params(request: OrderRequest, order_id: str) -> Dict[str, Any]:
        """Binance Futures new_order 파라미터 빌드 (순수 — API 콜 전 분리, 테스트 가능).

        IMP-284 MVP③-C①: LIMIT + post_only 면 timeInForce="GTX"(post-only, 즉시체결 시 거부).
        그 외 LIMIT 은 기존처럼 "GTC". MARKET 은 TIF 없음.
        """
        order_params: Dict[str, Any] = {
            "symbol": request.symbol,
            "side": request.side.value.upper(),
            "type": request.order_type.value.upper(),
            "quantity": _format_decimal(request.quantity),
            "reduceOnly": "true" if request.reduce_only else "false",
            "newClientOrderId": order_id,
            "newOrderRespType": "RESULT",
        }
        # IMP-A2: LIMIT 분기 — price + timeInForce 추가.
        if request.order_type == OrderType.LIMIT and request.price is not None:
            order_params["price"] = _format_decimal(request.price)
            # IMP-284 MVP③-C①: post_only → GTX(maker-only), 아니면 GTC.
            order_params["timeInForce"] = "GTX" if getattr(request, "post_only", False) else "GTC"
        return order_params

    def submit_order(self, request: OrderRequest, market_price: float) -> OrderResult:
        # Gap2 (2026-06-04 codex-safety): cash-resync double-count race 가드. 주문의 체결-적용
        # 창(new_order REST ~ _apply 로 _cash_balance 반영) 동안 _inflight_order_count>0 로
        # 표시 → resync_cash_balance_with_exchange 가 그 창에서 거래소 wallet 을 덮어써 직후
        # _apply delta 가 이중 가산되는 것을 차단한다. 카운터 조작은 _position_guard()(RLock,
        # reentrant)로 직렬화. try/finally 로 모든 종료 경로에서 반드시 감소(예외/early-return 포함).
        with self._position_guard():
            self._inflight_order_count += 1
        try:
            return self._submit_order_impl(request, market_price)
        finally:
            with self._position_guard():
                self._inflight_order_count -= 1

    def _submit_order_impl(self, request: OrderRequest, market_price: float) -> OrderResult:
        order_id = request.client_order_id or f"cpv-{uuid4().hex[:12]}"
        rejection = self._preflight_rejection(request, market_price)
        if rejection is not None:
            result = OrderResult(
                order_id=order_id,
                status=OrderStatus.REJECTED,
                request=request,
                reason=rejection,
            )
            self._record_order(result)
            return result

        # Exchange 필터(LOT_SIZE / MIN_NOTIONAL) 적용
        filter_rejection, request = self._apply_exchange_filters(request, market_price, order_id)
        if filter_rejection is not None:
            self._record_order(filter_rejection)
            return filter_rejection

        try:
            if not request.reduce_only:
                self._ensure_symbol_risk_config(request.symbol, request.leverage)
            order_params = self._build_order_params(request, order_id)
            response = self._client.new_order(order_params)
        except BinanceVirtualError as exc:
            # ⭐ 미러스윕 #11 확정 S1 (coid 멱등 double-fill) Fix B — lost-response 정산.
            # new_order 예외는 "주문 미발주"가 아니라 "응답 유실(체결 여부 불명)"일 수 있다(timeout-
            # after-match / 429·5xx 재시도 소진 / -4116 duplicate). 무조건 REJECTED 로 보고하면
            # scenario_queue 가 무주문으로 오판해 재발주(scenario_queue.py:605) → 중복체결(S1).
            # origClientOrderId 로 거래소 실상태를 조회해 *종결 체결*이면 진실(FILLED)을 반환 → 재발주 차단.
            # ⚠️ MARKET 전용(Codex 검수3 S1): 확정 S1 벡터는 scenario MARKET 진입이며, MARKET 은 즉시
            # 체결/실패라 'NEW resting' 미종결 상태가 없어 정산이 안전(FILLED 아니면 보수 REJECTED).
            # post-only LIMIT(maker leg2)은 별도 pending_maker registry + get_order 폴링 lifecycle 이
            # 소유 — 여기서 NEW working order 를 REJECTED 로 내리면 registry cleanup 이 live 주문을 orphan
            # 시킨다(pending_maker_submit.py:123). 그 경로는 건드리지 않는다.
            if is_lost_response_reconcile_enabled() and request.order_type == OrderType.MARKET:
                reconciled = self._reconcile_lost_response(
                    request, order_id, market_price, exc
                )
                if reconciled is not None:
                    return reconciled
            result = OrderResult(
                order_id=order_id,
                status=OrderStatus.REJECTED,
                request=request,
                reason=str(exc),
            )
            self._record_order(result)
            return result

        return self._finalize_order_response(request, response, market_price, order_id)

    def _reconcile_lost_response(
        self,
        request: OrderRequest,
        order_id: str,
        market_price: float,
        exc: BinanceVirtualError,
    ) -> Optional[OrderResult]:
        """submit 예외 후 origClientOrderId 로 실체결을 조회·정산(미러스윕 #11 확정 S1, Fix B).

        반환:
          OrderResult(FILLED/PARTIALLY_FILLED) — 거래소가 *종결 체결*을 확인 → 진실 보고(재발주 차단).
          None — 조회 실패/미발견/미종결/미체결 = 체결 불명 → 호출부가 기존대로 REJECTED(보수).

        ⚠️ order_query 불변식(대표님 승인): 네트워크/타임아웃/-2013/미종결은 절대 final·FILLED 로
        오판하지 않는다(ok·final·status 3중 확인). 잔여 재발주 창은 deterministic coid 의 거래소
        dedup(-4116) + monitor orphan-adopt 가 backstop. 정상 체결과 *동일* 회계
        (`_finalize_order_response`)로 정산 → fill/cash/포지션/native 보호주문 산식 분기 0. 예외는
        new_order 직후(local apply 前)라 이중적용 없음.
        """
        try:
            q = self._client.get_order(request.symbol, orig_client_order_id=order_id)
        except Exception as q_exc:  # noqa: BLE001 — 조회 실패 = 체결 불명 → REJECTED(보수)
            logger.warning(
                "[coid-reconcile] %s get_order 실패 (coid=%s): %s → REJECTED 보수처리",
                request.symbol, order_id, q_exc,
            )
            return None
        # 에러(ok=False)·미종결(final=False)은 절대 FILLED 로 승격 금지.
        if not (q.ok and q.final):
            return None
        if q.status not in ("FILLED", "PARTIALLY_FILLED"):
            return None   # CANCELED/EXPIRED/REJECTED = 거래소 확인 무체결 → REJECTED
        try:
            executed = float(q.executed_qty)
        except (TypeError, ValueError):
            executed = 0.0
        if executed <= 0:
            return None
        # 거래소가 실제 체결을 확인 → 정상 체결 응답을 합성해 동일 회계로 1회 정산(응답유실분).
        synthetic = {
            "status": q.status,
            "executedQty": str(q.executed_qty),
            "avgPrice": str(q.avg_price),
            "clientOrderId": q.client_order_id or order_id,
            "orderId": q.order_id,
        }
        logger.warning(
            "[coid-reconcile] %s 응답유실 후 거래소 실체결 확인 (coid=%s status=%s qty=%s) → "
            "FILLED 정산(중복발주 차단). 원예외=%s",
            request.symbol, order_id, q.status, q.executed_qty, str(exc)[:80],
        )
        return self._finalize_order_response(request, synthetic, market_price, order_id)

    def _finalize_order_response(
        self,
        request: OrderRequest,
        response: dict,
        market_price: float,
        order_id: str,
    ) -> OrderResult:
        """new_order(또는 lost-response 정산) 성공 응답 → fill 정산·local apply·native 보호주문·기록.

        정상 submit 경로와 reconcile 경로가 공유하는 단일 회계 SSOT(분기/divergence 차단).
        """
        status = _map_order_status(str(response.get("status", "")))
        fill = None
        applied_request = request
        if status in (OrderStatus.FILLED, OrderStatus.PARTIALLY_FILLED):
            # partial fill: executedQty 만큼만 fill 객체 생성 후 local 반영
            executed_qty = _positive_float(response.get("executedQty"))
            if executed_qty and executed_qty > 0:
                if status == OrderStatus.PARTIALLY_FILLED and executed_qty < request.quantity:
                    # 실제 체결 수량으로 request를 교체 (frozen dataclass → replace 사용)
                    from dataclasses import replace as _dc_replace
                    applied_request = _dc_replace(request, quantity=executed_qty)
                # codex S1 (2026-06-03 codex-safety): _build_fill 의 realized_pnl 읽기와
                # local apply 를 단일 _position_guard() 홀드에 묶어 동일 스냅샷에서 current
                # 존재 여부를 평가한다. 둘 사이에 monitor reconcile_runtime 의 ghost-drop 이
                # 끼면 _build_fill 은 realized_pnl≠0 으로 로깅되는데 apply 는 current=None
                # no-op → 'logged PnL ≠ applied cash' 불일치/유실이 난다(위 _apply SELL
                # fail-closed 가드와 한 쌍). guard 는 reentrant(RLock)·순수 in-memory →
                # REST/디스크 I/O 는 이 블록 밖에 유지(monitor SL 집행 무차단 §_position_guard).
                with self._position_guard():
                    fill = self._build_fill(applied_request, response, market_price)
                    self._apply_local_position_update_locked(
                        applied_request, fill.price, fill.realized_pnl, fill.fee
                    )
            else:
                status = OrderStatus.REJECTED
        reason = None if fill is not None else f"Binance returned {response.get('status')}"
        result = OrderResult(
            order_id=str(response.get("clientOrderId") or response.get("orderId") or order_id),
            status=status,
            request=request,
            fill=fill,
            reason=reason,
        )
        if fill is not None:
            # local apply 는 위 _position_guard() 블록에서 이미 수행됨(codex S1, 동일
            # 스냅샷 정합). 여기서는 lock 밖 후속(디스크 영속 + native 보호주문)만 처리한다.
            # IMP-100: 체결 후 디스크 영속 (재시작 시 metadata 복구용)
            self._save_positions_to_disk()
            # IMP-A2 (2026-05-25): 진입 성공 + 옵션 ON 시 native protective order
            # 자동 발주. reduce_only 청산엔 발주 안함 (포지션 종료 케이스).
            if not request.reduce_only:
                try:
                    from engine.execute.execution.paper_broker import (
                        is_exchange_native_protection_enabled,
                    )
                    _native_protect_on = is_exchange_native_protection_enabled()
                    _native_disaster_on = is_exchange_native_disaster_stop_enabled()
                    # IMP-327 #2 (검수 S1): 진입/추매 직전 해당 심볼 기존 보호주문 취소.
                    # 신규 진입엔 open order 가 없어 no-op. add-on(추매, reduce_only=False
                    # 재진입, aggressive 모드 CRYPTO_ADDON_ENABLED=1)은 옛 수량 STOP 을
                    # 제거한 뒤 아래에서 현재(증가된) 수량으로 재발주 → 중복/수량 부정합 방지.
                    if _native_protect_on or _native_disaster_on:
                        # IMP-327 #2 (검수 S1): 교체 전 기존 STOP 취소. 반환 False(실패)면
                        # 중복 STOP 잔존 가능 → 경고(아래 place 는 그대로 진행: 중복 STOP <
                        # 무방비). cancel 실패 반환값을 무시하면 add-on 시 STOP 이 누적된다.
                        if not self.cancel_protective_orders(request.symbol):
                            logger.warning(
                                "[IMP-327] %s 기존 보호주문 취소 실패 — 재발주 시 중복 STOP 가능",
                                request.symbol,
                            )
                    # IMP-327 #2 (검수 S1): 진입/추매 직전 cancel 후 현재(추매 합산) 수량으로
                    # 재발주 → 중복/수량 부정합 방지. #4+#d: cancel 이 old STOP 을 지운 뒤
                    # place 가 실패하면 무방비 윈도우가 생기므로 미발주 시 1회 재시도한다.
                    _native_res = None
                    for _attempt in (1, 2):
                        if _native_protect_on:
                            _native_res = self.place_protective_orders(
                                symbol=request.symbol,
                                stop_price=request.stop_loss,
                                take_profit_price=request.take_profit,
                            )
                        elif _native_disaster_on:
                            _native_res = self.place_disaster_stop_order(
                                symbol=request.symbol,
                                stop_price=request.stop_loss,
                            )
                        else:
                            break
                        if _native_res and _native_res.get("stop_order_id"):
                            break  # 발주 성공
                        if _attempt == 1:
                            logger.warning(
                                "[IMP-327] %s NATIVE STOP 1차 미발주 — 재시도", request.symbol,
                            )
                    # #4: 재시도 후에도 미발주면 포지션은 열렸으나 거래소 보호가 없다.
                    # silent warning 으로 묻지 말고 ERROR 로 승격해 즉시 인지하게 한다.
                    if _native_res is not None and not _native_res.get("stop_order_id"):
                        logger.error(
                            "[IMP-327] NATIVE STOP 재시도 후에도 미발주 — %s 거래소 보호 없음"
                            "(봇 폴링 SL 만 의존, 봇 다운 시 무방비, stop_loss=%s)",
                            request.symbol, request.stop_loss,
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "[IMP-A2] auto native protection hook failed %s: %s",
                        request.symbol, exc,
                    )
            else:
                # IMP-327 (검수 S1 orphan STOP): reduce_only 청산으로 포지션이 완전
                # 종료(flat)되면 거래소에 남은 native 보호주문(orphan STOP/TP)을 정리한다.
                # 미정리 시 동일 심볼 재진입 포지션을 조기 reduce 하거나 중복 STOP 이
                # 누적된다. native 옵션 OFF 면 거래소 주문 자체가 없으므로 cancel skip
                # (no-op 보장 — 불필요한 cancel_all API 호출 회피). 부분청산(symbol 잔존)
                # 은 STOP 유지 → 수량 정합은 별건(검수 S1 #2).
                if applied_request.symbol not in self._positions:
                    try:
                        from engine.execute.execution.paper_broker import (
                            is_exchange_native_protection_enabled,
                        )
                        if (
                            is_exchange_native_protection_enabled()
                            or is_exchange_native_disaster_stop_enabled()
                        ):
                            self.cancel_protective_orders(applied_request.symbol)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning(
                            "[IMP-327] orphan protective cancel failed %s: %s",
                            applied_request.symbol, exc,
                        )
        self._record_order(result, raw_response=response)
        return result

    def _get_symbol_filter_values(self, symbol: str) -> Dict[str, float]:
        """Return exchange filters with static universe fallback for precision fields."""
        try:
            filters = dict(self._live_client.get_symbol_filters(symbol) or {})
        except Exception as exc:  # noqa: BLE001
            logger.warning(
                "get_symbol_filters failed for %s, using universe fallback: %s",
                symbol,
                exc,
            )
            filters = {}

        try:
            from config.universe import get_symbol_meta
            meta = get_symbol_meta(symbol)
        except Exception:  # noqa: BLE001
            meta = None

        if (filters.get("step_size", 0.0) or 0.0) <= 0 and meta and meta.step_size > 0:
            filters["step_size"] = meta.step_size
            logger.debug(
                "step_size fallback for %s: %.8f (universe.py)",
                symbol, meta.step_size,
            )
        if (filters.get("tick_size", 0.0) or 0.0) <= 0 and meta and meta.tick_size > 0:
            filters["tick_size"] = meta.tick_size
            logger.debug(
                "tick_size fallback for %s: %.8f (universe.py)",
                symbol, meta.tick_size,
            )
        if (filters.get("min_notional", 0.0) or 0.0) <= 0 and meta and meta.min_notional > 0:
            filters["min_notional"] = meta.min_notional

        return {
            "step_size": float(filters.get("step_size", 0.0) or 0.0),
            "min_qty": float(filters.get("min_qty", 0.0) or 0.0),
            "tick_size": float(filters.get("tick_size", 0.0) or 0.0),
            "min_notional": float(filters.get("min_notional", 0.0) or 0.0),
        }

    def _apply_exchange_filters(
        self,
        request: OrderRequest,
        market_price: float,
        order_id: str,
    ) -> tuple[Optional[OrderResult], OrderRequest]:
        """LOT_SIZE / MIN_NOTIONAL 필터를 적용한다.

        Returns
        -------
        (None, adjusted_request)          — 필터 통과 시
        (REJECTED OrderResult, request)   — 필터 위반 시
        """
        filters = self._get_symbol_filter_values(request.symbol)
        step_size = filters.get("step_size", 0.0)
        tick_size = filters.get("tick_size", 0.0)
        min_qty = filters.get("min_qty", 0.0)
        min_notional = filters.get("min_notional", 0.0)

        # LOT_SIZE: stepSize 적용
        adjusted_qty = apply_lot_size(request.quantity, step_size) if step_size > 0 else request.quantity

        adjusted_price = request.price
        if request.order_type == OrderType.LIMIT and request.price is not None and tick_size > 0:
            tick_mode = "floor" if request.side == OrderSide.BUY else "ceil"
            adjusted_price = apply_price_tick(request.price, tick_size, mode=tick_mode)
            if adjusted_price <= 0:
                reason = f"PRICE_FILTER rejected: normalized LIMIT price {adjusted_price:.8f} <= 0"
                logger.warning("%s %s", request.symbol, reason)
                result = OrderResult(
                    order_id=order_id,
                    status=OrderStatus.REJECTED,
                    request=request,
                    reason=reason,
                )
                return result, request

        # min_qty 검사
        if min_qty > 0 and adjusted_qty < min_qty:
            reason = (
                f"LOT_SIZE rejected: quantity {adjusted_qty:.8f} < minQty {min_qty:.8f}"
            )
            logger.warning("%s %s", request.symbol, reason)
            result = OrderResult(
                order_id=order_id,
                status=OrderStatus.REJECTED,
                request=request,
                reason=reason,
            )
            return result, request

        # min_notional 검사
        if min_notional > 0 and not request.reduce_only:
            notional_price = (
                adjusted_price
                if request.order_type == OrderType.LIMIT and adjusted_price is not None
                else market_price
            )
            notional = adjusted_qty * notional_price
            if notional < min_notional:
                reason = (
                    f"MIN_NOTIONAL rejected: notional {notional:.4f} < minNotional {min_notional:.4f}"
                )
                logger.warning("%s %s", request.symbol, reason)
                result = OrderResult(
                    order_id=order_id,
                    status=OrderStatus.REJECTED,
                    request=request,
                    reason=reason,
                )
                return result, request

        # 수량/가격이 변경된 경우 request 교체
        if adjusted_qty != request.quantity or adjusted_price != request.price:
            from dataclasses import replace as _dc_replace
            request = _dc_replace(request, quantity=adjusted_qty, price=adjusted_price)

        return None, request

    def _preflight_rejection(self, request: OrderRequest, market_price: float) -> Optional[str]:
        # IMP-363 [S1]: universe 밖이라도 reduce_only 청산은 면제 (포지션 갇힘 방지).
        # Codex F5: 플래그는 settings(SSOT) 에서 — risk_engine 과 동일 소스로 정합.
        if request.symbol not in self._settings.symbols and not (
            request.reduce_only
            and getattr(self._settings, "reduce_only_symbol_exempt_enabled", True)
        ):
            return f"{request.symbol} is outside the approved universe"
        # leverage cap — 진입만 검사. reduce_only 청산은 기존 leverage 그대로 전송.
        if not request.reduce_only and request.leverage > self._settings.max_leverage:
            return "Leverage exceeds configured cap"
        # IMP-A2 (2026-05-25): LIMIT 옵션 ON 시 허용.
        if request.order_type == OrderType.LIMIT:
            from engine.execute.execution.paper_broker import is_limit_order_enabled
            if not is_limit_order_enabled():
                return "Binance virtual v0 supports market orders only (CRYPTO_LIMIT_ORDER_ENABLED=0)"
            if request.price is None or request.price <= 0:
                return "LIMIT order requires positive price"
        elif request.order_type != OrderType.MARKET:
            return f"Unsupported order_type: {request.order_type.value}"
        if market_price <= 0:
            return "Market price must be positive"

        # one-way mode: 반대 방향 포지션이 있으면 신규 진입 차단
        if not request.reduce_only:
            existing = self._positions.get(request.symbol)
            if existing is not None:
                if request.side == OrderSide.BUY and existing.side == PositionSide.SHORT:
                    return (
                        f"one-way mode: cannot open LONG while SHORT position exists for {request.symbol}"
                    )
                if request.side == OrderSide.SELL and existing.side == PositionSide.LONG:
                    return (
                        f"one-way mode: cannot open SHORT while LONG position exists for {request.symbol}"
                    )

        # reduce-only side 검증: 청산 방향과 로컬 포지션 side가 일치해야 한다
        if request.reduce_only:
            position = self._positions.get(request.symbol)
            if position is None:
                return f"reduce-only rejected: no open position for {request.symbol}"
            if request.side == OrderSide.SELL and position.side != PositionSide.LONG:
                return f"reduce-only SELL rejected: {request.symbol} position is {position.side.value}, not LONG"
            if request.side == OrderSide.BUY and position.side != PositionSide.SHORT:
                return f"reduce-only BUY rejected: {request.symbol} position is {position.side.value}, not SHORT"
            if request.quantity > position.quantity:
                return (
                    f"reduce-only quantity {request.quantity:.8f} "
                    f"exceeds position size {position.quantity:.8f}"
                )

        return None

    def _ensure_symbol_risk_config(self, symbol: str, leverage: int) -> None:
        if symbol in self._configured_symbols:
            return
        try:
            self._client.change_margin_type(symbol, "ISOLATED")
        except BinanceVirtualError as exc:
            code = exc.payload.get("code")
            if code != -4046:
                raise
        self._client.change_leverage(symbol, leverage)
        self._configured_symbols.add(symbol)

    def place_protective_orders(
        self,
        symbol: str,
        stop_price: Optional[float] = None,
        take_profit_price: Optional[float] = None,
    ) -> Dict[str, Optional[str]]:
        """IMP-A2 (P1): Exchange-native STOP_MARKET + TAKE_PROFIT_MARKET 발주.

        position 기준 reverse side 로 reduce-only 발주. 봇 다운/네트워크 단절
        상황에서도 거래소가 SL/TP 보장. position.signal_engine 을 metadata 로
        client_order_id 에 포함하여 추적성 확보.

        실패는 silent (logger.warning) — 진입은 성공한 상태이므로 protection
        실패만으로 청산 트리거 X. 한쪽만 성공해도 결과 dict 의 해당 키만 채움.

        Returns:
            {"stop_order_id": <str|None>, "tp_order_id": <str|None>}
        """
        result: Dict[str, Optional[str]] = {
            "stop_order_id": None,
            "tp_order_id": None,
        }
        # codex S2 race fix (2026-06-03 codex-safety): (symbol→Position) identity + side + qty
        # 스냅샷을 _position_guard() 하에서 일관 캡처한다. 이후 REST 발주는 guard 밖에서 하고
        # (monitor SL/TP 집행이 네트워크 대기에 묶이는 S1 역효과 방지 §_position_guard), 메타데이터
        # write-back 은 아래에서 동일성 재확인 후에만 수행한다.
        with self._position_guard():
            position = self._positions.get(symbol)
            if position is None:
                logger.warning("[IMP-A2] place_protective_orders: no position for %s", symbol)
                return result
            if position.quantity <= 0:
                return result
            snap_side = position.side
            snap_qty = position.quantity
            # IMP-PWBG: TP1 no-clobber 기준 스냅샷(REST 중 promote_to_swing 등 re-anchor 감지용).
            snap_tp = position.take_profit_1
        # reduce side: long → SELL / short → BUY
        reduce_side = "SELL" if snap_side == PositionSide.LONG else "BUY"
        # codex S2: REST 발주 성공 시에만 set 되는 write-back 보류 값(guard 밖에서 산출,
        # 아래 재-guard 블록에서 스냅샷 동일성 확인 후 Position 필드에 반영).
        pending_stop: Optional[float] = None
        pending_tp: Optional[float] = None
        # codex-safety 2026-06-04 S1 (orphan-cancel): 발주 성공한 reduce-only 주문의 client_order_id
        # 를 보존 → write-back skip(rebuild/ghost-drop) 시 *이 주문만* 정밀 취소(symbol-wide cancel
        # 금지 — 동시 재진입/새 포지션의 정상 보호주문 오취소 방지).
        placed_stop_coid: Optional[str] = None
        placed_tp_coid: Optional[str] = None
        if stop_price is not None and stop_price > 0:
            try:
                normalized_stop = self._normalize_protective_price(
                    symbol, stop_price, position, purpose="stop",
                )
                stop_coid = f"sl-{uuid4().hex[:12]}"
                resp = self._client.place_stop_market_order(
                    symbol=symbol,
                    side=reduce_side,
                    quantity=snap_qty,
                    stop_price=normalized_stop,
                    reduce_only=True,
                    client_order_id=stop_coid,
                )
                result["stop_order_id"] = str(
                    resp.get("clientOrderId") or resp.get("orderId") or ""
                )
                pending_stop = normalized_stop
                placed_stop_coid = stop_coid
                logger.info(
                    "[IMP-A2] STOP_MARKET placed %s side=%s qty=%.8f stop=%.4f id=%s",
                    symbol, reduce_side, snap_qty, normalized_stop,
                    result["stop_order_id"],
                )
            except (BinanceVirtualError, ValueError) as exc:
                logger.warning("[IMP-A2] STOP_MARKET failed %s: %s", symbol, exc)
        if take_profit_price is not None and take_profit_price > 0:
            try:
                normalized_tp = self._normalize_protective_price(
                    symbol, take_profit_price, position, purpose="take_profit",
                )
                tp_coid = f"tp-{uuid4().hex[:12]}"
                resp = self._client.place_take_profit_market_order(
                    symbol=symbol,
                    side=reduce_side,
                    quantity=snap_qty,
                    stop_price=normalized_tp,
                    reduce_only=True,
                    client_order_id=tp_coid,
                )
                result["tp_order_id"] = str(
                    resp.get("clientOrderId") or resp.get("orderId") or ""
                )
                pending_tp = normalized_tp
                placed_tp_coid = tp_coid
                logger.info(
                    "[IMP-A2] TAKE_PROFIT_MARKET placed %s side=%s qty=%.8f tp=%.4f id=%s",
                    symbol, reduce_side, snap_qty, normalized_tp,
                    result["tp_order_id"],
                )
            except (BinanceVirtualError, ValueError) as exc:
                logger.warning("[IMP-A2] TAKE_PROFIT_MARKET failed %s: %s", symbol, exc)
        # codex S2 race fix: REST 후 재-guard. self._positions[symbol] 가 스냅샷과 *동일한
        # Position 객체(identity)* 일 때만 메타데이터를 write-back 한다. 동시 reconcile_runtime 의
        # IMP-292 side-mismatch rebuild(새 Position 으로 교체) 또는 ghost-drop(del)은 identity 를
        # 깨뜨리므로 정확히 차단 → stale(분리된) 객체에 쓰지 않고 skip + 경고(보호 메타 유실/혼합 방지).
        #
        # ⚠️ 게이트는 identity 만 본다(codex-safety 2026-06-04 S1 fix):
        #  - side 는 별도 검사 불요 — reconcile rebuild 는 항상 *새 객체*로 교체하고 런타임에
        #    in-place `position.side =` 변이가 없으므로(base.py 생성자 fallback 한정) identity 가
        #    side 변화를 이미 포함한다.
        #  - qty 변동(부분청산 in-place reduce, *같은 객체*)에는 skip 하지 않는다. SL/TP 가격은
        #    qty 무관이고 객체는 살아있으므로 write-back 해야 한다 — 아니면 stop_loss=None 으로 남아
        #    position_monitor 가 "no stop_loss → management skipped" 로 관리에서 빼는 회귀가 난다.
        # 거래소 STOP/TP 는 이미 발주됨(result 에 id 보존). 발주 수량이 stale 한 케이스(rebuild/drop)
        # 의 orphan 정합은 다음 reconcile/관리 틱 + IMP-327 orphan cancel 이 처리한다(별건).
        metadata_written = False
        # codex-safety 2026-06-04 S1 (orphan-cancel): identity 가 깨져 write-back 을 skip 하면
        # 방금 거래소에 발주한 STOP/TP 는 old-qty/wrong-side reduce-only orphan 으로 남는다 →
        # guard 밖에서 cancel 한다(아래). IMP-327 이 다음 entry/close 까지 미루던 공백을 메운다.
        orphan_cancel_needed = False
        if pending_stop is not None or pending_tp is not None:
            with self._position_guard():
                current = self._positions.get(symbol)
                if current is position:
                    _guard_on = is_protective_writeback_guard_enabled()
                    if pending_stop is not None:
                        # IMP-PWBG (codex-safety 2026-06-04 S1): side-aware SL no-retreat.
                        # REST in-flight(guard 밖) 중 monitor/LLM 이 공유 Position 의 stop_loss 를
                        # 보호방향으로 더 타이트하게 조정했을 수 있다. guard ON(기본)이면 후퇴 방향
                        # (LONG 하향/SHORT 상향) write-back 을 skip 해 더 타이트한 기존값을 유지
                        # (SL 후퇴=리스크 증가 차단). 최초 세팅(None)·보호방향·equal(fresh entry
                        # no-op)은 허용. OFF 면 기존 무조건 덮어쓰기로 롤백.
                        if not _guard_on or _protective_sl_write_allowed(
                                current.side, current.stop_loss, pending_stop):
                            # IMP-SLLOCK: ON 시 per-position 락 하 no-retreat write. 여기는 이미
                            # broker _position_guard() 보유 중 → 락순서 broker→sl(사이클 無).
                            # OFF 시 기존 직접 write(롤백). PWBG 가드와 독립·중첩 무해.
                            if sl_mutation_lock_enabled() and hasattr(current, "set_stop_loss"):
                                current.set_stop_loss(pending_stop)
                            else:
                                current.stop_loss = pending_stop
                            metadata_written = True
                        else:
                            # 후퇴 차단 → skip. 단 현재(더 타이트한) authoritative SL 을 영속해
                            # 재시작 restore 갭을 막는다(codex-safety 2026-06-04 S2 finding 6:
                            # monitor 는 자체 디스크 저장 경로가 없어 미저장 시 looser 복원 위험).
                            metadata_written = True
                            logger.info(
                                "[IMP-PWBG] %s SL write-back skip(no-retreat) — 발주 SL=%.4f 이 "
                                "현재 tighter SL=%.4f 대비 후퇴방향(side=%s) → 기존값 유지·영속",
                                symbol, pending_stop, float(current.stop_loss),
                                current.side.value,
                            )
                    if pending_tp is not None:
                        # IMP-PWBG (codex-safety 2026-06-04 S2): TP1 snapshot no-clobber.
                        # position_monitor 가 promote_to_swing()→style_manager 로 take_profit_1 을
                        # in-place re-anchor 한다(TP1 은 monotonic 아님=양방향). REST in-flight 중
                        # 그 re-anchor 가 일어났으면(현재 != snap_tp) 늦은 write-back 이 덮어써
                        # clobber 되므로, 스냅샷과 동일할 때만(=동시 변경 없음) write. OFF 면 롤백.
                        if not _guard_on or current.take_profit_1 == snap_tp:
                            current.take_profit_1 = pending_tp
                            metadata_written = True
                        else:
                            logger.info(
                                "[IMP-PWBG] %s TP1 write-back skip(no-clobber) — REST 중 re-anchor "
                                "감지(snap=%s → 현재=%s), 발주 TP=%.4f 미반영",
                                symbol, snap_tp, current.take_profit_1, pending_tp,
                            )
                else:
                    orphan_cancel_needed = True
                    logger.warning(
                        "[IMP-A2] %s 보호 메타 write-back skip — 발주 중 Position 교체/삭제"
                        "(reconcile rebuild/ghost-drop). 거래소 STOP=%s TP=%s 는 발주됨 → "
                        "orphan cancel 시도(guard 밖).",
                        symbol, result["stop_order_id"] or "-", result["tp_order_id"] or "-",
                    )
        # codex S2: 디스크 영속은 write-back 이 실제로 수행된 경우에만(우리가 갱신한 메타가 있을 때).
        # _save_positions_to_disk 는 guard 밖 — 내부에서 snapshot build 만 재-lock(I/O 는 lock 밖).
        if metadata_written:
            self._save_positions_to_disk()
        # codex-safety 2026-06-04 S1 (orphan-cancel): write-back skip(rebuild/ghost-drop) 시 방금
        # 발주한 orphan reduce-only STOP/TP 를 *우리 client_order_id 로만* 정밀 취소한다. cancel
        # REST 는 _position_guard() *밖*에서만 수행(monitor SL/TP 집행 무차단 §_position_guard).
        # symbol-wide cancel_all 금지(codex S1): 동시 재진입/새 포지션의 정상 보호주문 오취소 방지.
        # metadata_written 과 상호배타(둘 다 실행되지 않음). 개별 실패는 helper 가 경고(silent 금지).
        if orphan_cancel_needed:
            self._cancel_orphan_protective_orders(
                symbol, [placed_stop_coid, placed_tp_coid],
            )
        return result

    def place_disaster_stop_order(
        self,
        symbol: str,
        stop_price: Optional[float] = None,
        *,
        buffer_bps: Optional[float] = None,
    ) -> Dict[str, Optional[str]]:
        """Place a wider exchange-native reduce-only STOP_MARKET fail-safe.

        This method intentionally does not overwrite ``position.stop_loss``.
        The local strategy/LLM manager may keep a tighter dynamic SL while the
        Binance-side disaster stop remains as a network-outage backstop.

        codex-safety 2026-06-04 S1 (orphan-cancel): place_protective_orders 와 동일하게
        (symbol→Position) identity 스냅샷을 _position_guard() 하에서 캡처하고, REST 발주는
        guard 밖에서(monitor SL 집행 무차단 §_position_guard), 발주 후 재-guard 하여 identity 가
        깨졌으면(동시 reconcile rebuild/ghost-drop) 방금 발주한 orphan STOP 을 cancel 한다.
        position.stop_loss 를 mutate 하지 않으므로(위) metadata-write race 는 없고 orphan-STOP
        만 대상이다.

        Returns:
            {"stop_order_id": <str|None>, "stop_price": <str|None>}
        """
        result: Dict[str, Optional[str]] = {
            "stop_order_id": None,
            "stop_price": None,
        }
        # codex-safety 2026-06-04 S1 (orphan-cancel + snapshot consistency): identity 스냅샷을 guard
        # 하에서 일관 캡처(snap_side/snap_qty/snap_entry_price/snap_stop_loss). 이후 compute/validate
        # 는 *스냅샷 스칼라*로만 수행한다 — entry_price 는 add-on 평균(~2097/2150)·same-side reconcile
        # drift(~1240)에서 *같은 객체 in-place* 로 바뀌므로(identity 유지 → 재-guard 가 못 잡음, codex
        # S1) live position.entry_price 를 검증에 쓰면 frozen snap_qty 와 기준이 어긋난다. side 는
        # in-place 변이 없음(rebuild=새 객체)이라 _normalize 에 live position(=side 읽기) 전달은 안전.
        with self._position_guard():
            position = self._positions.get(symbol)
            if position is None:
                logger.warning("[IMP-A2] place_disaster_stop_order: no position for %s", symbol)
                return result
            if position.quantity <= 0:
                return result
            snap_side = position.side
            snap_qty = position.quantity
            snap_entry_price = position.entry_price
            snap_stop_loss = position.stop_loss

        base_stop = stop_price if stop_price is not None else snap_stop_loss
        if base_stop is None or base_stop <= 0:
            logger.warning("[IMP-A2] disaster STOP skipped %s: missing stop price", symbol)
            return result

        try:
            actual_buffer_bps = (
                get_exchange_native_disaster_stop_buffer_bps()
                if buffer_bps is None
                else max(0.0, min(float(buffer_bps), _MAX_DISASTER_STOP_BUFFER_BPS))
            )
            disaster_stop = _compute_disaster_stop_price(
                side=snap_side,
                base_stop=float(base_stop),
                buffer_bps=actual_buffer_bps,
            )
            normalized_stop = self._normalize_protective_price(
                symbol, disaster_stop, position, purpose="stop",
            )
            _validate_disaster_stop_price(snap_side, snap_entry_price, normalized_stop)
        except (TypeError, ValueError) as exc:
            logger.warning("[IMP-A2] disaster STOP skipped %s: %s", symbol, exc)
            return result

        reduce_side = "SELL" if snap_side == PositionSide.LONG else "BUY"
        # codex-safety 2026-06-04 S1 (orphan-cancel): 발주 coid 보존 → orphan 일 때 이 주문만 취소.
        dsl_coid = f"dsl-{uuid4().hex[:12]}"
        try:
            resp = self._client.place_stop_market_order(
                symbol=symbol,
                side=reduce_side,
                quantity=snap_qty,
                stop_price=normalized_stop,
                reduce_only=True,
                client_order_id=dsl_coid,
            )
        except (BinanceVirtualError, ValueError) as exc:
            logger.warning("[IMP-A2] disaster STOP_MARKET failed %s: %s", symbol, exc)
            return result

        result["stop_order_id"] = str(
            resp.get("clientOrderId") or resp.get("orderId") or ""
        )
        result["stop_price"] = _format_decimal(normalized_stop)
        logger.info(
            "[IMP-A2] disaster STOP_MARKET placed %s side=%s qty=%.8f "
            "base_stop=%.4f disaster_stop=%.4f buffer_bps=%.2f id=%s",
            symbol,
            reduce_side,
            snap_qty,
            float(base_stop),
            normalized_stop,
            actual_buffer_bps,
            result["stop_order_id"],
        )
        # codex-safety 2026-06-04 S1 (orphan-cancel): REST 후 재-guard 하여 identity 확인. 발주 중
        # 동시 reconcile rebuild(객체 교체)/ghost-drop(삭제)으로 Position 이 바뀌었으면 방금 발주한
        # disaster STOP 은 old side/qty orphan → guard *밖*에서 cancel(실패 시 경고, silent 금지).
        # 부분청산(같은 객체 in-place qty 축소)은 identity 유지 → cancel 안 함(reduce-only STOP 은
        # 잔량만큼만 발동, place_protective_orders 와 동일 판단).
        orphan_cancel_needed = False
        with self._position_guard():
            if self._positions.get(symbol) is not position:
                orphan_cancel_needed = True
        if orphan_cancel_needed:
            # codex S1: symbol-wide cancel_all 금지 — 방금 발주한 dsl coid 만 정밀 취소
            # (동시 재진입/새 포지션의 정상 보호주문 오취소 방지). 실패는 helper 가 경고(silent X).
            logger.warning(
                "[IMP-A2] %s disaster STOP orphan — 발주 중 Position 교체/삭제(reconcile rebuild/"
                "ghost-drop). 거래소 STOP=%s 는 발주됨 → orphan cancel(coid 정밀, guard 밖).",
                symbol, result["stop_order_id"] or "-",
            )
            self._cancel_orphan_protective_orders(symbol, [dsl_coid])
        return result

    def _normalize_protective_price(
        self,
        symbol: str,
        price: float,
        position: Position,
        *,
        purpose: str,
    ) -> float:
        """Normalize native protective stopPrice to tick size in a safe direction."""
        filters = self._get_symbol_filter_values(symbol)
        tick_size = filters.get("tick_size", 0.0)
        if tick_size <= 0:
            return price
        if purpose == "stop":
            mode = "ceil" if position.side == PositionSide.LONG else "floor"
        elif purpose == "take_profit":
            mode = "floor" if position.side == PositionSide.LONG else "ceil"
        else:
            raise ValueError(f"unknown protective price purpose: {purpose}")
        normalized = apply_price_tick(price, tick_size, mode=mode)
        if normalized <= 0:
            raise ValueError(f"normalized protective price must be positive: {normalized}")
        return normalized

    def cancel_protective_orders(self, symbol: str) -> bool:
        """IMP-A2: 해당 심볼의 모든 open order 일괄 취소 (포지션 청산 시 사용).

        IMP-346: 일반 주문(LIMIT/maker)은 cancel_all_orders(/allOpenOrders)로, 조건부
        STOP/TP 는 *별도 algo 주문*이라 거기서 안 잡히므로 algo open 주문을 조회해 개별
        취소한다(cancel-all-algo 의 empty 거동 미검증 회피 → list+per-order 가 robust).
        둘 중 하나라도 실패하면 False 반환(호출자 인지용 — 잔존 시 orphan).
        """
        ok = True
        # 1) 일반 주문(진입 LIMIT/maker) — 항상.
        try:
            self._client.cancel_all_orders(symbol)
            logger.info("[IMP-A2] cancel_all_orders %s OK", symbol)
        except BinanceVirtualError as exc:
            logger.warning("[IMP-A2] cancel_all_orders failed %s: %s", symbol, exc)
            ok = False
        # 2) 조건부 algo 주문(STOP/TP) — 마이그레이션 ON 시. 조회 후 개별 취소.
        if is_binance_algo_order_enabled():
            try:
                open_algos = self._client.list_open_algo_orders(symbol)
            except BinanceVirtualError as exc:
                logger.warning(
                    "[IMP-346] %s open algo 주문 조회 실패: %s — algo orphan 잔존 가능", symbol, exc,
                )
                open_algos = []
                ok = False
            for order in open_algos or []:
                algo_id = order.get("algoId") if isinstance(order, dict) else None
                client_algo_id = order.get("clientAlgoId") if isinstance(order, dict) else None
                if algo_id is None and client_algo_id is None:
                    continue
                try:
                    self._client.cancel_algo_order(
                        algo_id=algo_id, client_algo_id=client_algo_id,
                    )
                    logger.info(
                        "[IMP-346] cancel algo order %s OK (algoId=%s coid=%s)",
                        symbol, algo_id, client_algo_id,
                    )
                except BinanceVirtualError as exc:
                    logger.warning(
                        "[IMP-346] cancel algo order %s 실패 (algoId=%s coid=%s): %s",
                        symbol, algo_id, client_algo_id, exc,
                    )
                    ok = False
        return ok

    def _cancel_orphan_protective_orders(
        self, symbol: str, client_order_ids: list,
    ) -> None:
        """codex-safety 2026-06-04 S1 (orphan-cancel): write-back skip(reconcile rebuild/
        ghost-drop) 후 *우리가 방금 발주한* reduce-only 보호주문만 client_order_id 로 정밀
        취소한다.

        ⚠️ symbol-wide cancel_all_orders 를 쓰지 않는다(codex S1): rebuild/재진입으로 같은
        symbol 에 생긴 *다른 정상 보호주문*까지 오취소해 거래소 fail-safe 가 비는 무방비
        윈도우를 만들 수 있다(cancel_all 은 진입 직전/full-close 정리 전용 — submit_order
        1386/1444). cancel REST 는 _position_guard() *밖*에서만 호출(monitor SL/TP 집행이
        네트워크 대기에 묶이는 S1 역효과 방지 §_position_guard 범위한정). 개별 취소 실패
        (-2011 등 이미 사라진 주문 포함)는 silent 금지 — 경고만(orphan < 무방비; 다음
        entry/close IMP-327 재정리). 발주 실패로 coid=None 인 항목은 skip.
        """
        # IMP-346: 우리가 발주한 coid 는 algo 주문의 clientAlgoId(마이그레이션 ON) 이므로
        # algo cancel 엔드포인트로 취소한다. OFF(legacy)면 기존 일반주문 cancel 경로.
        algo_on = is_binance_algo_order_enabled()
        for coid in client_order_ids:
            if not coid:
                continue
            try:
                if algo_on:
                    self._client.cancel_algo_order(client_algo_id=coid)
                else:
                    self._client.cancel_order(symbol, orig_client_order_id=coid)
                logger.info(
                    "[IMP-A2] %s orphan 보호주문 cancel OK (coid=%s)", symbol, coid,
                )
            except BinanceVirtualError as exc:
                logger.warning(
                    "[IMP-A2] %s orphan 보호주문 cancel 실패 (coid=%s): %s — 거래소에 stale "
                    "reduce-only 주문 잔존 가능(다음 entry/close IMP-327 정리 대기).",
                    symbol, coid, exc,
                )

    def _rearm_protective_orders_on_boot(self) -> None:
        """부팅 reconcile 후 거래소-native 보호주문(STOP/TP) verify + re-arm (GAP-A/B).

        ``_reconcile_with_exchange`` 의 거래소 통신 성공 경로 끝에서만 호출된다. 두 갭:
          - GAP-B: 진입 시 protective 발주가 실패해 재시작 후 거래소에 STOP 이 아예 없는
            포지션 → 디스크 복구된 stop_loss(ratchet 반영값)로 STOP 재발주.
          - GAP-A: STOP 은 있으나 진입시점 wider 값 고정 — 디스크 SL 이 더 타이트(ratchet)
            → 새 tighter STOP 먼저 발주 → 성공 후 구 STOP 취소(fail-safe 순서: 취소부터
            하면 발주 실패 시 무방비 윈도우). 동가/이미 타이트/트리거 불명 → no-op.
        TP 는 부재 시에만 재발주(중복 발주 금지). disaster STOP(coid 'dsl-')은 backstop
        이므로 건드리지 않는다. 모든 거래소 호출 실패는 warning + 계속(부팅 crash 금지 —
        soft 폴링 겹 잔존). 부팅 init 단일 스레드 경로이므로 _position_guard 불요.
        """
        # 지연 import: paper_broker 의 protection 토글(순환 방지 — 기존 관행, line ~1370).
        from engine.execute.execution.paper_broker import (
            is_exchange_native_protection_enabled,
        )
        if not (
            is_exchange_native_protection_enabled()
            and is_boot_protection_rearm_enabled()
        ):
            return
        # stop_loss 가 있는 복구 포지션만 대상(SL 없으면 verify 기준 부재 → skip).
        targets = {
            sym: pos
            for sym, pos in self._positions.items()
            if pos is not None and pos.stop_loss is not None and pos.stop_loss > 0
        }
        if not targets:
            return
        # 심볼별 재조회 남발 금지 — 전체 open algo 1회 조회.
        try:
            open_algos = self._client.list_open_algo_orders()
        except (BinanceVirtualError, AttributeError) as exc:
            logger.warning(
                "[IMP-A2] boot protection re-arm: open algo 주문 조회 실패 (%s) — "
                "보호주문 verify/재발주 skip(soft 폴링 겹 잔존)",
                exc,
            )
            return
        for symbol, position in targets.items():
            try:
                self._rearm_symbol_protection(symbol, position, open_algos or [])
            except (BinanceVirtualError, ValueError) as exc:
                logger.warning(
                    "[IMP-A2] boot protection re-arm %s 실패: %s (다음 관리 틱 대기)",
                    symbol, exc,
                )

    def _rearm_symbol_protection(
        self, symbol: str, position: Position, open_algos: list,
    ) -> None:
        """단일 심볼 보호주문 verify + re-arm. disaster STOP('dsl-')은 제외(backstop 유지)."""
        reduce_side = "SELL" if position.side == PositionSide.LONG else "BUY"
        # 심볼+reduce_side reduce-only algo 주문 분류(disaster 'dsl-' STOP 제외).
        # 2-lens S2 fix: protective STOP 다중 잔존 가능(재시도 부분성공 등) → 전수 수집.
        # 비교 기준 = 가장 타이트한 trigger(LONG=max/SHORT=min). trigger 파싱 불가건은
        # 기준 산출에서 제외하되 GAP-A 취소 대상 리스트에는 유지(중복 STOP 정리).
        protective_stops: list = []  # (coid, algo_id, trigger_price|None)
        tp_present = False
        for order in open_algos:
            if not isinstance(order, dict):
                continue
            if order.get("symbol") != symbol:
                continue
            if str(order.get("side", "")).upper() != reduce_side:
                continue
            if not _algo_order_is_reduce_only(order):
                continue
            otype = str(order.get("type", "")).upper()
            coid = _algo_order_coid(order)
            if otype == "STOP_MARKET":
                if coid.startswith("dsl-"):
                    continue  # disaster backstop — 건드리지 않음
                protective_stops.append(
                    (coid, order.get("algoId"), _algo_order_trigger_price(order)),
                )
            elif otype == "TAKE_PROFIT_MARKET":
                tp_present = True
        disk_sl = float(position.stop_loss)
        normalized_sl = self._normalize_protective_price(
            symbol, disk_sl, position, purpose="stop",
        )
        if not protective_stops:
            # GAP-B: 거래소 STOP 부재 → 디스크 SL 로 재발주.
            self._place_rearm_stop(symbol, reduce_side, position.quantity, normalized_sl)
            logger.info(
                "[IMP-A2] boot re-arm %s STOP 재발주(GAP-B, 거래소 STOP 부재) "
                "side=%s qty=%.8f stop=%.4f",
                symbol, reduce_side, position.quantity, normalized_sl,
            )
        else:
            # 기준 = 수집분 중 가장 타이트한 trigger. 전건 파싱 불가면 기준 불명 → no-op
            # (판정 불가 시 현행 유지 — 중복 잔존은 IMP-327 후속 정리, 과설계 금지).
            triggers = [t for (_c, _a, t) in protective_stops if t is not None]
            tightest_trigger: Optional[float] = None
            if triggers:
                tightest_trigger = (
                    max(triggers)
                    if position.side == PositionSide.LONG
                    else min(triggers)
                )
            eps = self._protection_price_epsilon(symbol, normalized_sl)
            # 디스크 SL 이 보호방향(_protective_sl_write_allowed)이고 1틱 이상 타이트할 때만 갱신.
            if (
                tightest_trigger is not None
                and _protective_sl_write_allowed(
                    position.side, tightest_trigger, normalized_sl,
                )
                and abs(normalized_sl - tightest_trigger) > eps
            ):
                # GAP-A: 새 tighter STOP 먼저 발주 → 성공 후 구 protective STOP *전부* 취소
                # (fail-safe 순서 + 중복 STOP 동시 정리). 개별 취소 실패는 helper 가 warning.
                self._place_rearm_stop(
                    symbol, reduce_side, position.quantity, normalized_sl,
                )
                logger.info(
                    "[IMP-A2] boot re-arm %s STOP tighten(GAP-A) side=%s qty=%.8f "
                    "tightest_old_stop=%.4f new_stop=%.4f (구 STOP %d건 취소)",
                    symbol, reduce_side, position.quantity, tightest_trigger,
                    normalized_sl, len(protective_stops),
                )
                for old_coid, old_algo_id, _old_trigger in protective_stops:
                    self._cancel_rearm_stop(symbol, old_coid, old_algo_id)
        # TP: 부재 시에만 재발주(존재 시 중복 발주 금지).
        tp_price = position.take_profit_1
        if not tp_present and tp_price is not None and tp_price > 0:
            normalized_tp = self._normalize_protective_price(
                symbol, float(tp_price), position, purpose="take_profit",
            )
            tp_coid = f"tp-{uuid4().hex[:12]}"
            self._client.place_take_profit_market_order(
                symbol=symbol,
                side=reduce_side,
                quantity=position.quantity,
                stop_price=normalized_tp,
                reduce_only=True,
                client_order_id=tp_coid,
            )
            logger.info(
                "[IMP-A2] boot re-arm %s TP 재발주(부재) side=%s qty=%.8f tp=%.4f",
                symbol, reduce_side, position.quantity, normalized_tp,
            )

    def _protection_price_epsilon(self, symbol: str, price: float) -> float:
        """가격 동가 판정 ε — 심볼 tick 의 절반(둘 다 tick 정렬 → 1틱 이동만 갱신 유발),
        tick 미상이면 상대 1e-6 폴백(기존 코드 가격비교 관행)."""
        tick = self._get_symbol_filter_values(symbol).get("tick_size", 0.0) or 0.0
        if tick > 0:
            return tick * 0.5
        return abs(price) * 1e-6

    def _place_rearm_stop(
        self, symbol: str, reduce_side: str, quantity: float, stop_price: float,
    ) -> None:
        """protective STOP re-arm 발주(coid 'sl-' — place_protective_orders 와 동일 prefix)."""
        self._client.place_stop_market_order(
            symbol=symbol,
            side=reduce_side,
            quantity=quantity,
            stop_price=stop_price,
            reduce_only=True,
            client_order_id=f"sl-{uuid4().hex[:12]}",
        )

    def _cancel_rearm_stop(
        self, symbol: str, coid: str, algo_id: Optional[int],
    ) -> None:
        """GAP-A 구 protective STOP 정밀 취소(algoId 우선, 없으면 coid). 실패는 warning +
        계속 — 신규 tighter STOP 은 이미 발주됨(구 STOP 잔존 < 무방비). silent 금지."""
        try:
            if is_binance_algo_order_enabled():
                if algo_id is not None:
                    self._client.cancel_algo_order(algo_id=algo_id)
                elif coid:
                    self._client.cancel_algo_order(client_algo_id=coid)
                else:
                    logger.warning(
                        "[IMP-A2] boot re-arm %s 구 STOP cancel skip — 식별자 부재", symbol,
                    )
                    return
            elif coid:
                self._client.cancel_order(symbol, orig_client_order_id=coid)
            else:
                logger.warning(
                    "[IMP-A2] boot re-arm %s 구 STOP cancel skip — 식별자 부재", symbol,
                )
                return
            logger.info(
                "[IMP-A2] boot re-arm %s 구 STOP cancel OK (algoId=%s coid=%s)",
                symbol, algo_id, coid,
            )
        except BinanceVirtualError as exc:
            logger.warning(
                "[IMP-A2] boot re-arm %s 구 STOP cancel 실패 (algoId=%s coid=%s): %s — "
                "stale STOP 잔존 가능(다음 entry/close IMP-327 정리)",
                symbol, algo_id, coid, exc,
            )

    def _build_fill(
        self,
        request: OrderRequest,
        response: dict,
        fallback_price: float,
    ) -> OrderFill:
        quantity = _positive_float(response.get("executedQty")) or request.quantity
        price = _positive_float(response.get("avgPrice")) or fallback_price
        fee = quantity * price * self._settings.fee_rate
        # IMP-310 Slice4: 체결가 vs 제출 레퍼런스(market_price=fallback_price) 실측 adverse slippage
        # (bps, **nonnegative** — 규약 = slippage_model.walk_slippage_bps 와 동일). BUY 는 fill>ref 가
        # adverse((fill-ref)/ref), SELL 는 fill<ref 가 adverse((ref-fill)/ref), 유리한 방향은 0 클램프.
        # avgPrice 결측 시 price=fallback → 0. entry 경로는 본 필드가 유일 execution-noise 측정.
        # **informational only** — net-R/risk/BE 수식 미사용(소비자 전수 확인). 부호있는 close 괴리는
        # 별도 fill_vs_trigger_bps(trade_logger)가 보유. NaN/Inf/ref≤0 → 0.0 (구 하드코딩과 동일 안전).
        # IMP-326(#9): inline adverse bps 제거 → price_metrics SSOT(동일 산식·값 보존).
        # codex S3 (2026-06-03): import 는 모듈 스코프로 이동(lock 내 import 제거).
        slippage_bps = adverse_slippage_bps(price, fallback_price, request.side)
        realized_pnl = 0.0
        if request.side == OrderSide.SELL and request.reduce_only:
            # 롱 청산 — 선물 quantity는 이미 base asset 수량이므로 leverage 곱셈 금지.
            position = self._positions.get(request.symbol)
            if position is not None:
                realized_pnl = (price - position.entry_price) * quantity
        elif request.side == OrderSide.BUY and request.reduce_only:
            # 숏 청산 — 동일 이유로 leverage 곱셈 금지.
            position = self._positions.get(request.symbol)
            if position is not None:
                realized_pnl = (position.entry_price - price) * quantity
        return OrderFill(
            symbol=request.symbol,
            side=request.side,
            quantity=quantity,
            price=price,
            fee=fee,
            slippage_bps=slippage_bps,
            timestamp=self._clock(),
            realized_pnl=realized_pnl,
        )

    def _apply_local_position_update(
        self,
        request: OrderRequest,
        fill_price: float,
        realized_pnl: float,
        fee: float,
    ) -> None:
        # codex S2: 진입/추매/청산의 _positions dict/Position 필드 RMW 를 _position_guard() 로
        # 직렬화(monitor reconcile_runtime 의 동시 qty/side/entry sync 와 write-write race 차단).
        # 본문은 순수 in-memory 조작 — REST/디스크 I/O 없음 → 전체를 감싸도 SL 집행 블로킹 없음.
        with self._position_guard():
            self._apply_local_position_update_locked(
                request, fill_price, realized_pnl, fee
            )

    def _apply_local_position_update_locked(
        self,
        request: OrderRequest,
        fill_price: float,
        realized_pnl: float,
        fee: float,
    ) -> None:
        """⚠️ _position_guard() 보유 상태에서만 호출(codex S2). _positions/Position 직접 조작."""
        # S1-4: 이 _apply 호출 = 로컬 포지션 mutation(진입/추매/청산) → 진입부에서 시각
        # stamp. background snapshot freshness guard 가 이 시각으로 stale apply 를 막는다.
        self._last_position_mutation_mono = time.monotonic()
        if request.side == OrderSide.BUY:
            if request.reduce_only:
                # 숏 청산
                current = self._positions.get(request.symbol)
                if current is None:
                    return
                current.quantity -= request.quantity
                self._cash_balance += realized_pnl - fee
                if current.quantity <= 1e-12:
                    del self._positions[request.symbol]
                elif getattr(request, "partial_tp1", False) and getattr(
                    self._settings, "tp1_atomic_persist_enabled", True
                ):
                    # IMP-367 [S1]: TP1 부분익절 멱등 영속 — lock 안(line 1567 디스크 save 前)
                    # 에서 flag 세팅 → metadata 가 '줄어든 qty + flag' 원자 영속. crash window
                    # double-partial 차단(Codex S1 2026-06-05). 완전청산은 위 del 분기 = no-op.
                    current.tp1_hit = True
                    current.partial_tp1_done = True
                    # IMP-367 (S1-A): SL→BE 도 같은 lock·save 에 원자 적용(no-retreat).
                    _be = getattr(request, "be_stop_loss", None)
                    if _be is not None and hasattr(current, "set_stop_loss"):
                        current.set_stop_loss(_be)
            else:
                # 롱 진입 (또는 숏 추매)
                fee_only = fee
                self._cash_balance -= fee_only
                current = self._positions.get(request.symbol)
                if current is None:
                    self._positions[request.symbol] = Position(
                        symbol=request.symbol,
                        quantity=request.quantity,
                        entry_price=fill_price,
                        leverage=request.leverage,
                        side=PositionSide.LONG,
                        stop_loss=request.stop_loss,
                        take_profit_1=request.take_profit,
                        take_profit_2=request.take_profit_2,
                        opened_at=self._clock(),
                        signal_engine=getattr(request, "signal_engine", "") or "",
                        # TF_STYLE_SR_REDESIGN(2026-06-14): 신호-owns resolved style 고정(토글 폐기).
                        # coerce_to_valid_style = broker 경계 방어(invalid → scalp+WARN).
                        trade_style=coerce_to_valid_style(getattr(request, "trade_style", "scalp")),
                        # Overhaul P3 (observe-only): zone 구조좌표 복사(첫 진입만 — 아래 add 는 current 만 변경).
                        structural_exit_target=getattr(request, "structural_exit_target", None),
                        structural_invalidation=getattr(request, "structural_invalidation", None),
                        exit_target_density=int(getattr(request, "exit_target_density", 0) or 0),
                        scenario_basis=getattr(request, "scenario_basis", "") or "",
                        scenario_type=getattr(request, "scenario_type", "") or "",
                        # S4 (전략층): 발화 소유 태그 복사(첫 진입만).
                        strategy_id=getattr(request, "strategy_id", "") or "",
                        entry_score=int(getattr(request, "entry_score", 0) or 0),  # E 승격 타점 게이트
                        fire_mode=getattr(request, "fire_mode", "") or "",
                    )
                else:
                    total_quantity = current.quantity + request.quantity
                    current.entry_price = (
                        current.entry_price * current.quantity + fill_price * request.quantity
                    ) / total_quantity
                    current.quantity = total_quantity
                    current.leverage = max(current.leverage, request.leverage)
            return

        # SELL: 롱 청산 또는 숏 진입
        current = self._positions.get(request.symbol)
        # codex S1 (2026-06-03 codex-safety): reduce_only SELL(롱 청산)인데 로컬 포지션이
        # 없으면 no-op 으로 fail-closed 한다. 위 BUY 분기(숏 청산: `if request.reduce_only`
        # → `current is None: return`)의 대칭 가드. 이 가드가 없으면 reduce_only SELL 이
        # 아래 `if current is None: # 숏 진입` 으로 빠져 **거짓 SHORT 를 신규 생성**(ghost
        # short)하고, _build_fill 은 position=None 이라 realized_pnl=0 → 청산 PnL 도 유실된다.
        # 재현(드물지만 실재): preflight(LONG 존재 → reduce_only SELL 허용) 통과 후
        # new_order REST 진행 중, monitor reconcile_runtime 이 stale-flat 스냅샷으로 해당
        # symbol 을 ghost-drop(del _positions[symbol]) → 체결 후 이 _apply 가 current=None
        # 으로 실행되는 메서드-간 TOCTOU(preflight→new_order→_apply, lock 범위 밖). 따라서
        # lock 확장이 아닌 apply 단계 fail-closed 가드로 차단한다(lock 을 REST 까지 늘리면
        # monitor SL 집행이 블로킹되는 S1 역효과 → 금지).
        if current is None and request.reduce_only:
            return
        if current is None:
            # 숏 진입
            self._cash_balance -= fee
            self._positions[request.symbol] = Position(
                symbol=request.symbol,
                quantity=request.quantity,
                entry_price=fill_price,
                leverage=request.leverage,
                side=PositionSide.SHORT,
                stop_loss=request.stop_loss,
                take_profit_1=request.take_profit,
                take_profit_2=request.take_profit_2,
                opened_at=self._clock(),
                signal_engine=getattr(request, "signal_engine", "") or "",
                # TF_STYLE_SR_REDESIGN(2026-06-14): 신호-owns resolved style 고정(토글 폐기).
                # coerce_to_valid_style = broker 경계 방어(invalid → scalp+WARN).
                trade_style=coerce_to_valid_style(getattr(request, "trade_style", "scalp")),
                # Overhaul P3 (observe-only): zone 구조좌표 복사(첫 진입만 — 아래 add 는 current 만 변경).
                structural_exit_target=getattr(request, "structural_exit_target", None),
                structural_invalidation=getattr(request, "structural_invalidation", None),
                exit_target_density=int(getattr(request, "exit_target_density", 0) or 0),
                scenario_basis=getattr(request, "scenario_basis", "") or "",
                scenario_type=getattr(request, "scenario_type", "") or "",
                # S4 (전략층): 발화 소유 태그 복사(첫 진입만).
                strategy_id=getattr(request, "strategy_id", "") or "",
                entry_score=int(getattr(request, "entry_score", 0) or 0),  # E 승격 타점 게이트
                fire_mode=getattr(request, "fire_mode", "") or "",
            )
            return
        if request.reduce_only:
            # 롱 청산
            current.quantity -= request.quantity
            self._cash_balance += realized_pnl - fee
            if current.quantity <= 1e-12:
                del self._positions[request.symbol]
            elif getattr(request, "partial_tp1", False) and getattr(
                self._settings, "tp1_atomic_persist_enabled", True
            ):
                # IMP-367 [S1]: TP1 부분익절 멱등 영속 (롱 청산 측) — 위 숏 청산 분기 대칭.
                current.tp1_hit = True
                current.partial_tp1_done = True
                # IMP-367 (S1-A): SL→BE 도 같은 lock·save 에 원자 적용(no-retreat).
                _be = getattr(request, "be_stop_loss", None)
                if _be is not None and hasattr(current, "set_stop_loss"):
                    current.set_stop_loss(_be)
        else:
            # 숏 추매 (기존 숏 포지션에 추가)
            self._cash_balance -= fee
            total_quantity = current.quantity + request.quantity
            current.entry_price = (
                current.entry_price * current.quantity + fill_price * request.quantity
            ) / total_quantity
            current.quantity = total_quantity
            current.leverage = max(current.leverage, request.leverage)

    def _record_order(self, result: OrderResult, raw_response: Optional[dict] = None) -> None:
        self._orders.append(result)
        self._log_path.parent.mkdir(parents=True, exist_ok=True)
        payload = asdict(result)
        payload["status"] = result.status.value
        payload["request"]["side"] = result.request.side.value
        payload["request"]["order_type"] = result.request.order_type.value
        if result.fill is not None:
            payload["fill"]["side"] = result.fill.side.value
            payload["fill"]["timestamp"] = result.fill.timestamp.isoformat()
        if raw_response is not None:
            payload["raw_response"] = raw_response
        with self._log_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(payload, sort_keys=True) + "\n")


def _decode_json(raw: bytes):
    if not raw:
        return {}
    try:
        payload = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise BinanceVirtualError("Binance virtual API returned non-JSON response") from exc
    if not isinstance(payload, (dict, list)):
        raise BinanceVirtualError("Binance virtual API returned unexpected JSON")
    return payload


def _runtime_drop_grace_sec() -> float:
    """IMP(2026-06-01 S1): ghost-drop 보류 grace 초. default 180. 0=legacy 즉시드롭.

    거래소 positionRisk propagation lag 동안 방금 연 포지션을 유령 오삭제하지 않게.
    """
    try:
        v = float(os.getenv("CRYPTO_RUNTIME_RECONCILE_DROP_GRACE_SEC", "180"))
    except (TypeError, ValueError):
        return 180.0
    return v if v >= 0 else 180.0


def _reconcile_adopt_exchange_qty() -> bool:
    """IMP(2026-06-01 S1): 거래소 qty > 로컬 시 로컬을 거래소에 맞춰 adopt(orphan heal).

    default ON. =0 시 legacy(미처리=초과분 unmanaged 경고만). full-close 가 전량 flatten 하도록.
    """
    return os.getenv("CRYPTO_RUNTIME_RECONCILE_ADOPT_EXCHANGE_QTY", "1").strip().lower() \
        not in ("0", "false", "no", "off")


def _reconcile_adopt_orphans_enabled() -> bool:
    """Gap1 (2026-06-04 codex-safety): runtime reconcile 시 거래소-only(로컬 부재) nonzero
    포지션을 로컬 _positions 에 bare 편입(adopt)할지 토글. default ON — runtime 을 init
    reconcile(거래소→로컬 전체 rebuild)과 정합시킨다. 편입 포지션은 metadata-less(stop_loss
    None) → scan-loop IMP-101(position_adopter)이 ATR SL/TP 부여, 그 전까지 find_orphan 이
    신규진입 차단(이중 안전망). =0/false/no/off 시 기존 동작(거래소-only 포지션 미편입 → 단
    PositionMonitor/risk 회계 밖에 남음).
    """
    return os.getenv("CRYPTO_RECONCILE_ADOPT_ORPHANS", "1").strip().lower() \
        not in ("0", "false", "no", "off")


def _cash_resync_enabled() -> bool:
    """Gap2 (2026-06-04 codex-safety): 런타임 USDT walletBalance resync 토글. default ON
    (정합성 수정 — funding/외부청산/fee 드리프트 제거; testnet=검증환경). =0/false/no/off 시
    기존 동작(init 1회 sync 후 local delta 누적만 — 드리프트 허용).
    """
    return os.getenv("CRYPTO_CASH_RESYNC_ENABLED", "1").strip().lower() \
        not in ("0", "false", "no", "off")


def _cash_resync_interval_sec() -> float:
    """Gap2: 런타임 cash resync 최소 간격(초). default 300. 스캔 루프가 매 사이클 호출해도
    self-throttle. <=0 이면 매 호출 resync(테스트/수동)."""
    try:
        v = float(os.getenv("CRYPTO_CASH_RESYNC_INTERVAL_SEC", "300"))
    except (TypeError, ValueError):
        return 300.0
    return v if v >= 0 else 300.0


def _runtime_reconcile_sync_drift() -> bool:
    """IMP-292 (2026-06-01): 런타임 reconcile 시 거래소(SSOT)와 로컬 Position 의
    side / entry_price / leverage drift 동기화. default ON (정합성 backstop).

    - side mismatch(로컬 LONG vs 거래소 SHORT 등) → 거래소 기준 Position rebuild
      (wrong-side 관리는 SL/TP/full-close 방향 역전 = 치명적이라 세션상태 보존보다 우선).
    - entry_price drift > _ENTRY_DRIFT_THRESHOLD(1bps) → 거래소 avg entry 로 sync(R/PnL 정직).
      initial_stop_loss(R 기준선)는 rescale 안 함(과거 baseline 조작 방지).
    - leverage drift → 거래소 leverage 로 sync.
    - same-side entry/leverage sync 는 drop-grace 동안 보류(propagation lag 오동기화 방지).
    =0 시 legacy(qty drift 만 처리).
    """
    return os.getenv("CRYPTO_RUNTIME_RECONCILE_SYNC_DRIFT", "1").strip().lower() \
        not in ("0", "false", "no", "off")


# IMP-292: entry_price drift sync 임계 (상대). 1 bps 미만은 rounding 으로 무시(churn 방지).
_ENTRY_DRIFT_THRESHOLD = 0.0001  # 1 bps = 0.01%


# codex S2 (2026-06-03): _positions dict/Position 필드 동시수정 race 직렬화용 lock 토글.
# flag OFF 시 _position_guard() 가 반환하는 no-op 컨텍스트(기존 동작 그대로 — 롤백 경로).
# nullcontext() 는 stateless·재진입 안전 → 모듈 singleton 공유 OK.
_NULL_POSITION_GUARD = nullcontext()


def _positions_lock_enabled() -> bool:
    """codex S2: scan(_apply) ↔ monitor(reconcile_runtime) 의 _positions dict/Position 필드
    write-write race 를 RLock 으로 직렬화할지 토글. default ON(정합성/버그 수정 → testnet 검증
    환경에서 켜고 관측). =0/false/no/off 시 _position_guard()=no-op → 기존 동작 그대로(롤백).

    ⚠️ lock 범위는 '_positions dict 구조 + Position 필드 조작'만 — REST/디스크 I/O 는 lock 밖
    (monitor SL/TP 집행이 네트워크·I/O 대기에 묶이는 S1 역효과 방지, codex).
    """
    return os.getenv("CRYPTO_POSITIONS_LOCK_ENABLED", "1").strip().lower() \
        not in ("0", "false", "no", "off")


def _format_decimal(value: float) -> str:
    return f"{value:.8f}".rstrip("0").rstrip(".")


def _positive_float(value: Any) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number > 0:
        return number
    return None


def _compute_disaster_stop_price(
    *,
    side: PositionSide,
    base_stop: float,
    buffer_bps: float,
) -> float:
    # codex-safety 2026-06-04 S1: side 만 받는다(스칼라). 호출자가 guard 하에서 캡처한
    # snap_side 를 넘겨 발주 중 in-place 변이(add-on/reconcile)와 무관하게 일관 계산.
    if base_stop <= 0:
        raise ValueError(f"base disaster stop must be positive: {base_stop}")
    buffer_multiplier = max(0.0, min(buffer_bps, _MAX_DISASTER_STOP_BUFFER_BPS)) / 10_000
    if side == PositionSide.LONG:
        return base_stop * (1 - buffer_multiplier)
    return base_stop * (1 + buffer_multiplier)


def _validate_disaster_stop_price(
    side: PositionSide, entry_price: float, stop_price: float,
) -> None:
    # codex-safety 2026-06-04 S1: side/entry_price 스칼라를 받는다 — 호출자가 guard 하에서
    # 캡처한 snap_side/snap_entry_price 로 검증해, 발주 중 entry_price 의 *같은 객체 in-place*
    # 변이(add-on 평균/same-side reconcile drift, identity 유지라 재-guard 미탐지)와 무관하게
    # frozen snapshot 기준 일관 검증한다(frozen qty 와 기준 정합).
    if stop_price <= 0:
        raise ValueError(f"disaster stop must be positive: {stop_price}")
    if side == PositionSide.LONG and stop_price >= entry_price:
        raise ValueError(
            "disaster stop for LONG must remain below entry price "
            f"entry={entry_price:.8f} stop={stop_price:.8f}"
        )
    if side == PositionSide.SHORT and stop_price <= entry_price:
        raise ValueError(
            "disaster stop for SHORT must remain above entry price "
            f"entry={entry_price:.8f} stop={stop_price:.8f}"
        )


def apply_lot_size(quantity: float, step_size: float) -> float:
    """stepSize 규칙에 따라 수량을 내림(floor) 적용한다.

    Parameters
    ----------
    quantity:
        원본 수량.
    step_size:
        Binance LOT_SIZE 필터의 stepSize. 0 이하이면 그대로 반환.

    Returns
    -------
    float
        stepSize의 배수로 내림한 수량.
    """
    if step_size <= 0:
        return quantity
    quantity_d = Decimal(str(quantity))
    step_d = Decimal(str(step_size))
    ticks = (quantity_d / step_d).to_integral_value(rounding=ROUND_FLOOR)
    normalized = ticks * step_d
    next_normalized = (ticks + 1) * step_d

    # Floating arithmetic can turn an exact exchange quantity such as 0.01 into
    # 0.00999999999999. Snap only when the value is effectively on the next
    # step; otherwise preserve the conservative floor behavior.
    tolerance = max(step_size * 1e-9, 1e-12)
    if abs(float(next_normalized - quantity_d)) <= tolerance:
        normalized = next_normalized
    return float(normalized)


def apply_price_tick(price: float, tick_size: float, *, mode: str = "floor") -> float:
    """PRICE_FILTER tickSize 규칙에 따라 가격을 정규화한다.

    mode="floor" 는 요청 가격 이하, mode="ceil" 은 요청 가격 이상인 가장 가까운
    tick 가격을 반환한다. Decimal 기반으로 0.0001 계열 tick 의 부동소수 오차를
    피한다.
    """
    if tick_size <= 0:
        return price
    if mode not in {"floor", "ceil"}:
        raise ValueError(f"unsupported tick normalization mode: {mode}")
    price_d = Decimal(str(price))
    tick_d = Decimal(str(tick_size))
    rounding = ROUND_FLOOR if mode == "floor" else ROUND_CEILING
    ticks = (price_d / tick_d).to_integral_value(rounding=rounding)
    normalized = ticks * tick_d
    return float(normalized)


def _map_order_status(status: str) -> OrderStatus:
    normalized = status.upper()
    if normalized == "FILLED":
        return OrderStatus.FILLED
    if normalized == "PARTIALLY_FILLED":
        return OrderStatus.PARTIALLY_FILLED
    if normalized in {"NEW", "PENDING_NEW"}:
        return OrderStatus.NEW
    return OrderStatus.REJECTED
