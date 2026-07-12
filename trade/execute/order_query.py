"""engine/execute/execution/order_query.py — IMP-223B Slice 1: 주문 상태 조회 정규화(순수).

배경: maker(post-only) 진입의 체결 감지(223B)는 거래소 주문 상태 폴링에 의존한다.
현재 client 에는 주문조회 API 가 없어 신규 `get_order` 래퍼를 추가하되, **이 모듈은
거래소 raw 응답/에러를 상태머신이 안정적으로 쓸 normalized 결과로 변환하는 순수 로직만** 담는다.
(라이브 주문 제출·registry·monitor·duplicate blocking 은 본 슬라이스 범위 밖 — 보류.)

⚠️ 안전 불변식(주인님 승인 조건):
- 네트워크/타임아웃/429/5xx/timestamp 오류를 **CANCELED 나 final 로 오판하지 않는다.**
  에러는 error_type 으로 분리하고 `final=False`(상태 불명) 로 둔다. 후속 슬라이스의
  monitor 가 grace/재시도 후에만 종결 판정한다.
- NOT_FOUND(-2013) 도 본 슬라이스에서는 `final=False` — 발주 직후 propagation lag 와
  실제 부재를 본 슬라이스만으로 구분하지 않는다(monitor 가 책임).
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any, Optional


# Binance USDⓈ-M Futures 주문 상태 — 종결(terminal) 집합.
_FINAL_STATUSES = frozenset(
    {"FILLED", "CANCELED", "EXPIRED", "EXPIRED_IN_MATCH", "REJECTED"}
)
# open/working 으로 보는 상태(참고용; final 판정은 위 집합의 보수적 멤버십으로만).
_OPEN_STATUSES = frozenset({"NEW", "PARTIALLY_FILLED", "PENDING_NEW"})


@dataclass(frozen=True)
class OrderQueryResult:
    """주문 조회 정규화 결과.

    ok        : 거래소가 주문 레코드로 응답했는가(True) / 조회 자체 실패(False).
    final     : 주문이 종결 상태(FILLED/CANCELED/EXPIRED/REJECTED)에 도달했는가.
                **에러(ok=False)는 항상 final=False** — 상태 불명을 종결로 오판 금지.
    status    : 정규화된 거래소 상태 문자열(에러 시 None).
    error_type: ok=False 일 때만 — TIMEOUT/NETWORK/RATE_LIMIT/SERVER/TIMESTAMP/NOT_FOUND/UNKNOWN.
    raw       : 거래소 원응답(성공) 또는 에러 payload(실패) — 디버깅/감사용 보존.
    """
    ok: bool
    final: bool
    status: Optional[str]
    error_type: Optional[str]
    symbol: Optional[str]
    client_order_id: Optional[str]
    order_id: Optional[int]
    orig_qty: Decimal
    executed_qty: Decimal
    price: Decimal
    avg_price: Decimal
    side: Optional[str]
    type: Optional[str]
    time_in_force: Optional[str]
    raw: dict

    @property
    def is_filled(self) -> bool:
        return self.ok and self.status == "FILLED"

    @property
    def is_partial(self) -> bool:
        return self.ok and self.status == "PARTIALLY_FILLED"


def _to_decimal(value: Any, default: str = "0") -> Decimal:
    """Decimal 안전 파싱(코드베이스의 qty/price Decimal 관례 유지). 실패 시 default."""
    if value is None:
        return Decimal(default)
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError, TypeError):
        return Decimal(default)


def _to_int(value: Any) -> Optional[int]:
    if value is None:
        return None
    try:
        return int(value)
    except (ValueError, TypeError):
        return None


def normalize_order_response(raw: dict) -> OrderQueryResult:
    """거래소 GET /fapi/v1/order 성공 응답(dict) → OrderQueryResult.

    status 가 종결 집합에 들어야만 final=True(미인식 status 는 보수적으로 final=False).
    """
    if not isinstance(raw, dict):
        # 성공 경로인데 dict 가 아니면(예상 밖 응답) 상태 불명으로 처리 — final 금지.
        return OrderQueryResult(
            ok=False, final=False, status=None, error_type="UNKNOWN",
            symbol=None, client_order_id=None, order_id=None,
            orig_qty=Decimal("0"), executed_qty=Decimal("0"),
            price=Decimal("0"), avg_price=Decimal("0"),
            side=None, type=None, time_in_force=None,
            raw={"unexpected": repr(raw)},
        )
    status = raw.get("status")
    status = str(status) if status is not None else None
    return OrderQueryResult(
        ok=True,
        final=(status in _FINAL_STATUSES),
        status=status,
        error_type=None,
        symbol=raw.get("symbol"),
        client_order_id=raw.get("clientOrderId"),
        order_id=_to_int(raw.get("orderId")),
        orig_qty=_to_decimal(raw.get("origQty")),
        executed_qty=_to_decimal(raw.get("executedQty")),
        price=_to_decimal(raw.get("price")),
        avg_price=_to_decimal(raw.get("avgPrice")),
        side=raw.get("side"),
        type=raw.get("type"),
        time_in_force=raw.get("timeInForce"),
        raw=raw,
    )


def classify_order_query_error(
    payload: Optional[dict], message: str = ""
) -> str:
    """조회 실패의 error_type 분류(절대 final/CANCELED 로 환원하지 않음).

    payload: BinanceVirtualError.payload (거래소 {"code":int,"msg":str}) — 없을 수 있음.
    message: 예외 메시지(네트워크/타임아웃 등 payload 없는 경우 보조 판별).
    """
    code = None
    if isinstance(payload, dict):
        code = payload.get("code")
    # 거래소 에러코드 우선
    if code == -2013:
        return "NOT_FOUND"          # "Order does not exist" — 단, final 아님(lag 가능)
    if code == -1021:
        return "TIMESTAMP"          # recvWindow/시계 오차 — 재시도 대상
    if code == -1003:
        return "RATE_LIMIT"
    # payload 없는 transport 계열은 메시지로 판별
    msg = (message or "").lower()
    if "timeout" in msg:
        return "TIMEOUT"
    if "network" in msg:
        return "NETWORK"
    if "http 429" in msg or "rate limit" in msg:
        return "RATE_LIMIT"
    # HTTP 5xx
    for code5 in ("http 500", "http 502", "http 503", "http 504"):
        if code5 in msg:
            return "SERVER"
    # Codex S3: 429/5xx 재시도 소진 후 transport 실패("retry failed: ...")는
    # 위 단어를 못 잡아 UNKNOWN 으로 떨어진다 → transient(연결 계열)로 명시 분류.
    # (안전성은 final=False 로 무관하나, monitor 의 재시도 정책 정확도용.)
    if "retry failed" in msg:
        return "NETWORK"
    return "UNKNOWN"


def error_result(
    *,
    symbol: Optional[str],
    error_type: str,
    payload: Optional[dict] = None,
) -> OrderQueryResult:
    """조회 실패 → OrderQueryResult(ok=False, final=False). 상태 불명을 종결로 오판 금지."""
    return OrderQueryResult(
        ok=False,
        final=False,                # ⚠️ 에러는 절대 final 아님(주인님 승인 불변식)
        status=None,
        error_type=error_type,
        symbol=symbol,
        client_order_id=None,
        order_id=None,
        orig_qty=Decimal("0"),
        executed_qty=Decimal("0"),
        price=Decimal("0"),
        avg_price=Decimal("0"),
        side=None,
        type=None,
        time_in_force=None,
        raw=payload or {},
    )


__all__ = [
    "OrderQueryResult",
    "normalize_order_response",
    "classify_order_query_error",
    "error_result",
]
