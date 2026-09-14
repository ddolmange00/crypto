# market_data/ — 현재 `observe/` (R1이 여기로 이동)

**책임**: 거래소 public 시장데이터를 취득·정규화해 하위 계층이 신뢰할 단일 사실로 만든다.

**입력**: `observe/sources/`의 거래소 REST/WS 원시 응답, 매크로 캘린더.

**출력**: `SymbolSnapshot`(observe/models.py), `MarketRegime`/`MarketOverlay`, health/quality 판정.

**절대 하지 않는 것**: 전략 의견 생성 · 매매 의사결정 · 자체 주문/체결 · 미확정 데이터의 미래 참조(lookahead).

**핵심 파일** (현재 `observe/`):
- `capture.py` = "지금 이 심볼의 SymbolSnapshot을 어떻게 조립하나?"
- `models.py` = "정규화된 시장 사실의 불변 계약은 무엇인가?"
- `health.py`/`quality.py` = "이 데이터를 신뢰해도 되는가?"
- `market_view.py` = "BTC 앵커 기준 이 심볼의 상대강도는?"
- `sources/` = "거래소별 원시 응답을 어떻게 가져오나?"
