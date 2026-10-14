# Crypto Research LAB v2 — additive shell

## 원칙
- 기존 `strategy_campaign_bt`, `r3_execution`, `r4_portfolio`, `_coord` 코드는 이동/수정하지 않는다.
- 신규 연구는 이 LAB shell에서 기존 모듈을 import/call하는 방식으로 시작한다.
- 시장 데이터 SSOT는 LAB 밖 `C:\Users\ddolm\orca\data\bars\crypto.sqlite3`이다.
- LAB은 원본 시장 데이터를 복사하거나 소유하지 않는다.
- Core Universe v1: BTCUSDT, ETHUSDT, SOLUSDT, XRPUSDT.
- Timeframes: 5m raw + 15m/1h/4h/1d gap-aware derived.

## 영역
- `backtest/`: 돈이 되는 전략/관리 정책인지 검증.
- `study/`: 시장 현상, 패턴, 조건부 outcome을 연구. 주문 정책과 분리.
- `results/`: 기존 결과 보존. 새 결과도 run-id별 immutable 산출 권장.

## 안전 경계
기존 runtime/paper DB/정본 정책을 연구 때문에 변경하지 않는다. 신규 candidate가 필요로 하는 기능은 우선 adapter/import로 연결하고, 공용 코드 수정이 필요하면 별도 구현 계획으로 승격한다.
