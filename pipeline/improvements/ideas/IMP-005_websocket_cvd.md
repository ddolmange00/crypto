# IMP-005 — WebSocket aggTrade 기반 실시간 CVD

> Phase: 4 | 임팩트: 🟠 High | 상태: 🟢 코드 완료 (default OFF) | 적용일: 2026-05-18

---

## 동기

기존 `engine/observe/analysis/order_flow.py`의 `cvd_values()`는 OHLCV 캔들 기반 근사:
- 양봉: +volume / 음봉: -volume / 도지: 0

**캔들 내부의 실제 매수/매도 비율 무시** → CVD 시그널의 실제 edge 의심.

특히 SOL combo matrix에서 1위 VWAP+CVD가 Walk-Forward Bucket A(Bear)에서 Sharpe -0.076 미통과 → 알파 검증팀 "Curve Fitting CAUTION" 실증. CVD 정확도 의심이 SOL 운영의 핵심 변수.

총괄 directive c55c32a7 (2026-05-18) IMP 우선순위 A — 본 트랙으로 결정.

---

## 설계

### 1. CVD Accumulator (`engine/observe/scanner/cvd_accumulator.py` 신규)

- Binance aggTrade WebSocket stream에서 tick-by-tick CVD 정밀 계산
- `is_buyer_maker=False` → taker buy → CVD += qty
- `is_buyer_maker=True` → taker sell → CVD -= qty
- 시간 bucket 단위 누적 (15m + 1h 동시 지원)
- thread-safe (WS thread 쓰기 / 메인 thread 읽기)
- bounded memory (max_buckets FIFO eviction)
- 글로벌 싱글톤 (`get_global_accumulator()`)

### 2. binance_ws_client 통합

`_handle_aggtrade()` 핸들러에서 매 aggTrade 수신 시 accumulator에 자동 누적.
누적 비용 미미 (dict update). 시그널 엔진 옵션과 무관하게 항상 누적해두고 사용 여부는 옵션 결정.

### 3. cvd_values() 옵션 확장

```python
def cvd_values(candles, use_ws=False, symbol=None, bucket_size_ms=900_000):
    # use_ws=False (default): 기존 OHLCV 경로
    # use_ws=True + symbol: WS 정밀 CVD 우선, 데이터 부족 시 OHLCV fallback
```

### 4. CVDDivergenceSignalEngine 옵션 분기

settings.use_websocket_cvd 캐시 조회 → cvd_values()에 옵션 전달.
default OFF이므로 기존 동작 변경 없음.

---

## 적용 위치

### 신규 파일
- `engine/observe/scanner/cvd_accumulator.py` — CvdAccumulator + 글로벌 싱글톤
- `tests/test_cvd_accumulator.py` — 16 단위 테스트

### 변경 파일
- `engine/observe/scanner/binance_ws_client.py` — aggTrade 핸들러에 accumulator 누적
- `engine/observe/analysis/order_flow.py` — cvd_values() 옵션 추가
- `engine/decide/signal/cvd_divergence_signal.py` — settings 옵션 분기
- `config/settings.py` — `use_websocket_cvd: bool = False` + env `USE_WEBSOCKET_CVD`

---

## 검증

| 항목 | 결과 |
|---|---|
| 단위 테스트 (cvd_accumulator) | 16건 PASS |
| 회귀 (전체) | 455 PASS (이전 439 + 신규 16) |
| 회귀 발생 | 0건 |

### Step 1 (백테스트) 한계
역사 aggTrade 데이터 없음 → 백테스트로 WS CVD 검증 불가.
검증은 **paper monitoring 단계에서만 가능**:
- 봇 운영 중 cvd_accumulator 누적 vs OHLCV CVD 비교
- CVD 신호 발생률 백테스트 대비 70% 이상 유지 (총괄 안전장치 #5)

---

## 활성화 방법

`.env` 추가:
```bash
USE_WEBSOCKET_CVD=1
```

또는 `config/settings.py` 직접:
```python
use_websocket_cvd: bool = True
```

봇 시작 시 다음 흐름:
1. binance_ws_client가 aggTrade stream 구독 (기존 동작)
2. accumulator에 모든 trade 누적 (옵션 무관, 항상)
3. CVDDivergenceSignalEngine.evaluate() → use_ws=True → accumulator 조회
4. 데이터 충분 시 WS CVD 사용, 부족 시 OHLCV fallback (자동)

---

## 롤백 방법

```python
# config/settings.py
use_websocket_cvd: bool = False
```

또는 `.env`에서 `USE_WEBSOCKET_CVD` 제거. 옵션 OFF면 cvd_values() 기존 OHLCV 경로.

---

## Paper Monitoring 단계 (향후)

총괄 안전장치 #5 명시:
- 1주 후 첫 점검: CVD 신호 발생률 백테스트 대비 70% 이상
- 70% 미만 → IMP-005 효과 의심 → 추가 조정 또는 비활성화

SOL_CROWN(현재 활성)은 CVD 미포함이라 IMP-005 영향 없음.
SOL_CROWN_AGGRESSIVE(VWAP+CVD) 재검증은 IMP-005 활성화 후 가능.

---

## 향후 확장

1. **VWAP 정밀 계산**: accumulator에 price 보관 중 → tick-level VWAP 계산 가능
2. **OFI (Order Flow Imbalance)**: bid/ask depth 추가 (IMP-027과 결합)
3. **CVD 시계열 시각화**: 운영 대시보드용 export
