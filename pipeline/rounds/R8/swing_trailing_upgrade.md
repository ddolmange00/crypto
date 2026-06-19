# Swing Trailing 업그레이드 — 큰 추세 발라먹기

작성일: 2026-05-17

---

## 문제 진단

기존 구조:
- A+ 등급 Donchian **5봉** trailing (1h 기준 5시간 — 너무 짧음)
- A 등급 trailing 없음 → TP2 고정(2.618R) ceiling
- 5년 백테스트: 최대 pnl_r = 2.54R, 3R 이상 = 0건

수익 거래 평균 0.99R — 사실상 1R도 못 먹고 나오는 구조.

---

## 수정 사항

### 1. `engine/risk/risk/tp_policy.py` — swing 전용 정책 추가

```
trade_style = "swing":
  A+ : TP1(30%) → Donchian 20봉 trailing (나머지 70%)
  A  : TP1(50%) → Donchian 10봉 trailing (나머지 50%)
  B  : TP1(100%) 즉시 종료 (등급 B는 스타일 무관 보수적)

trade_style = "scalp": (기존 유지)
  A+ : TP1(50%) → Donchian 5봉 trailing
  A  : TP1(50%) → TP2 고정 + BE
  B  : TP1(100%) 즉시 종료
```

`resolve_tp_policy(grade, trade_style="scalp")` 서명에 trade_style 추가.

### 2. `engine/infra/backtest/simulator.py` — TP2 고정 ceiling 제거

swing trailing 모드 시:
```
Long  → effective_tp2 = +inf  (candle.high >= inf → 항상 False)
Short → effective_tp2 = -inf  (candle.low  <= -inf → 항상 False)
```

trailing SL만이 exit 역할 → TP2 고정값이 큰 추세를 조기 차단하는 문제 해결.

---

## 결과 비교 (BTCUSDT 1h 5yr, TRIPLE_CROWN)

| 항목 | 개선 전 | **개선 후** |
|---|---|---|
| PF | 1.61 | **2.00** |
| MDD | 2.8% | 3.0% |
| Sharpe | 2.961 | 3.167 |
| 총 P&L | $+2,369 | **$+3,978** |
| 최대 pnl_r | 2.54R | **14.88R** |
| 3R 이상 | 0건 | 6건 |
| 10R 이상 | 0건 | 2건 |
| SL 평균 P&L | -$29.7 | **+$0.7** |

SL 평균 P&L이 양전환 = trailing SL이 BE 이상으로 상승 후 청산됨.

---

## 테스트

405 PASS (회귀 없음)
