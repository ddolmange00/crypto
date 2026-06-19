# 라운드 4-C 브리핑 — IR-P1-6 Exchange 필터 (stepSize·minNotional)

작성일: 2026-05-17
담당: 코더 C

---

## 문제

Binance 선물 testnet은 주문 수량에 **stepSize**(LOT_SIZE 필터)와
**minNotional**(최소 명목 금액) 규칙을 강제한다.

현재 코드는 이 필터를 적용하지 않아 testnet에서 주문이 즉시 거부됨.

예: BTC stepSize = 0.001 → 0.00347 BTC 주문 → `quantity=0.003`으로 내림해야 통과.

---

## 수정 방법

### Step 1: 파일 읽기

반드시 전체 읽기:
- `engine/observe/scanner/binance_live_client.py` — 현재 API 호출 방식 파악
- `engine/execute/execution/binance_virtual.py` — 주문 생성 흐름 파악
- `engine/execute/execution/executor.py` — 수량 계산 위치 파악

### Step 2: BinanceLiveClient에 exchange_info 메서드 추가

`engine/observe/scanner/binance_live_client.py`에 추가:

```python
def get_symbol_filters(self, symbol: str) -> dict:
    """Binance Futures exchange info에서 symbol 필터 반환.
    
    반환 예:
    {
        "step_size": 0.001,      # LOT_SIZE 필터
        "min_qty": 0.001,
        "min_notional": 5.0,     # MIN_NOTIONAL 필터
    }
    """
    url = "https://fapi.binance.com/fapi/v1/exchangeInfo"
    # 실제 API 호출 방식은 현재 코드와 일치하게 구현
    # 응답에서 symbols 배열 → symbol 매칭 → filters 파싱
    ...
```

**Binance Futures fapi 엔드포인트 사용** (spot이 아닌 futures).
현재 코드의 HTTP 호출 방식(requests / urllib)을 읽어 일관성 유지.

**캐싱 필수**: exchange_info는 자주 변하지 않으므로 클래스 변수에 캐시:
```python
_filter_cache: dict = {}  # symbol → filters

def get_symbol_filters(self, symbol: str) -> dict:
    if symbol not in self._filter_cache:
        # API 호출 후 캐시
        self._filter_cache[symbol] = ...
    return self._filter_cache[symbol]
```

### Step 3: 수량 보정 유틸 함수 추가

`engine/execute/execution/binance_virtual.py` 또는 별도 유틸에 추가:

```python
import math

def apply_lot_size(quantity: float, step_size: float) -> float:
    """stepSize에 맞게 수량을 내림 처리."""
    if step_size <= 0:
        return quantity
    precision = max(0, round(-math.log10(step_size)))
    factor = 10 ** precision
    return math.floor(quantity * factor) / factor
```

### Step 4: 주문 실행 전 필터 적용

`binance_virtual.py`의 주문 처리 직전에:

```python
# exchange filter 적용
try:
    filters = live_client.get_symbol_filters(order.symbol)
    quantity = apply_lot_size(order.quantity, filters["step_size"])
    if quantity < filters["min_qty"]:
        logger.warning("수량 %s < min_qty %s — 주문 스킵", quantity, filters["min_qty"])
        return  # 또는 REJECTED 반환
    notional = quantity * mark_price
    if notional < filters["min_notional"]:
        logger.warning("명목금액 %s < min_notional %s — 주문 스킵", notional, filters["min_notional"])
        return
except Exception as exc:
    logger.warning("exchange_info 조회 실패 — 필터 스킵: %s", exc)
    # 필터 실패 시에도 주문은 그대로 진행 (testnet 연결 문제 등)
```

**`live_client`를 binance_virtual.py에서 접근하는 방법**:
- `BinanceLiveClient`를 `__init__`에 주입하거나 내부에서 직접 생성.
- 현재 코드를 읽고 가장 자연스러운 방식 선택.

### Step 5: paper_broker.py에는 적용 불필요

paper_broker는 실제 거래소에 주문하지 않으므로 Exchange 필터 불필요.

---

## Binance Futures fapi 참고

```
GET https://fapi.binance.com/fapi/v1/exchangeInfo

응답 구조:
{
  "symbols": [
    {
      "symbol": "BTCUSDT",
      "filters": [
        {"filterType": "LOT_SIZE", "minQty": "0.001", "stepSize": "0.001"},
        {"filterType": "MIN_NOTIONAL", "notional": "5"}
      ]
    }
  ]
}
```

---

## 완료 조건

1. `python3 -m pytest tests/ -q` → 전체 PASS (신규 회귀 0건)
2. `python3 -c "from engine.observe.scanner.binance_live_client import BinanceLiveClient; print('OK')"` → OK
3. `python3 -c "from engine.execute.execution.binance_virtual import BinanceFuturesVirtualBroker; print('OK')"` → OK

---

## 결과 저장

`/Users/ljm/CRYPTO_PROJECT/pipeline/rounds/R4/coder_C.json`
