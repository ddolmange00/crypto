# IMP-204 — DynamicUniverseDiscovery

> Phase 7-5 (Phase 5). 동적 화이트리스트.
> SSOT 상위: [IMP-200_AI_NATIVE_CORE.md](../IMP-200_AI_NATIVE_CORE.md)

## 책임

Binance USDⓈ-M perp 전체 스캔 → 점수화 → Top-N 화이트리스트.
주기적 갱신 (15분), 진입 중 종목 강제 교체 X.

## 입력

- `/fapi/v1/exchangeInfo` 전체 perp 리스트
- 24h 거래량 / OI 변화율 / RVOL / 30d trend score
- 펀딩 (극단 제외 옵션)

## LLM 활용

- 1차 룰 필터 (거래량/OI 임계)
- 2차 LLM (qwen2.5:7b) — "이 종목들 중 진입 가치 있는 종목" 선별
- 출력: Top-15 + 점수 + 코멘트

## 출력

```python
DynamicWhitelist(
    symbols: list[str],
    scores: dict[str, float],
    reasoning: dict[str, str],
    next_refresh: datetime,
)
```

## 구현

- `engine/learn/ai_native/universe_discovery.py`
- bot.py 스캔 루프에서 화이트리스트 룩업 (정적 SYMBOLS 폐기)
- 진입 중 심볼은 화이트리스트에서 빠져도 유지 (이탈만 X)
- `/universe` 텔레그램 명령어

## 검증

- 1개월 운영 — 화이트리스트 회전율 / 신규 종목의 진입 빈도+P&L
- 안전: BTC/ETH는 항상 포함 (override)
