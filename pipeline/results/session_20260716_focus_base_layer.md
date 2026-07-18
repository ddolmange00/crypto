---
type: session_result
status: done
date: 2026-07-16
tags: [crypto, dashboard, focus-observe, htf-base]
---

# Session — 집중관찰 카드 = HTF 베이스 + 유력 전략

## Priority Snapshot

- **✅** `symbol_base_context` 산출·캐시 (`data/observe/symbol_base/{SYM}.json`)
- **✅** 스캔 루프 stale 시 갱신 (TTL 기본 1h)
- **✅** observe_panel: `base` + `strategy_overlay` 부착
- **✅** 대시보드 UI: 상단 베이스 · 하단 유력 전략
- **주문 경로 무변경**

## 정의 (대표님)

집중관찰 ≠ 스캔 엔진 발화 로그.  
카드 본체 = 잘 안 바뀌는 HTF 추세·근거·강 S/R·매물대.  
오버레이 = 현재 유력 전략(없으면 “없음”).

## Files

| 파일 | 역할 |
|---|---|
| `trade/observe/analysis/symbol_base_context.py` | 신규 SSOT |
| `bot_app/scan.py` | 스냅샷 후 refresh_if_stale |
| `trade/infra/ops/crypto_dashboard_state.py` | 카드 조립 |
| `dashboard/templates/index.html` | 렌더 |
| `tests/test_symbol_base_context.py` | 단위 |

## Tests

`pytest tests/test_symbol_base_context.py tests/test_crypto_dashboard_state.py` → PASS

## Ops

봇 스캔 1회 후 `data/observe/symbol_base/*.json` 생성 → 대시보드 export/새로고침.

### TF별 갱신 (v2, 2026-07-16 이어서)

| 레이어 | 기본 TTL | 봉 마감 |
|---|---|---|
| 1h | 1h | 1h 봉 변경 시 |
| 4h | 4h | 4h 봉 변경 시 |
| 1d | 24h | 일봉 변경 시 |
| 1w | 7d | 주봉 변경 시 |
| 1mo | 28d | 월봉 변경 시 |
| structure (강 S/R) | 4h | 4h 봉 기준 |

수치 env: `CRYPTO_SYMBOL_BASE_TTL_1H` / `_4H` / `_1D` / `_1W` / `_1MO` / `_STRUCTURE` (초).  
방식 토글 아님. schema=`symbol_base.v2` · 레이어 단위 partial refresh.
