---
type: session_result
date: 2026-07-14
topic: alt leverage hard cap 5x + entry/manage doctrine lock
status: complete
---

# session 2026-07-14 — 알트 레버 5x 상한

## Priority Snapshot

- **✅** non-BTC leverage hard cap **5x** (`leverage_policy`)
- **✅** BTC 기존 사다리 유지 (settings.max_leverage, 현 10)
- **Doctrine (대표님):** 수익 핵심 = **진입 전략 + 포지션관리** · 진입 과차단 지양 · 레버·사이즈·관리 비대칭으로 극대화
- **S0:** 없음 · safety_invariant PASS · test_leverage_policy PASS

## Changed

- `trade/entry/leverage_policy.py` — `_effective_cap` · `CRYPTO_ALT_LEVERAGE_MAX` (default 5)
- `tests/test_leverage_policy.py` — ETH/SOL/XRP cap 기대값 갱신 + env override

## Before → After (A+ scalp, max_leverage=10)

| symbol | before | after |
|---|---:|---:|
| BTC | 10 | 10 |
| ETH | 8 | **5** |
| SOL | 6 | **5** |
| XRP | 6 | **5** |

## Rollback

```bash
# 알트 상한만 완화 (예: 구 체감)
CRYPTO_ALT_LEVERAGE_MAX=10
# 또는 정책 제거 = 코드 revert
```

## Phase impact

- 알트 고등급 scalp 레버 하향 (리스크 상한 정합)
- 진입 차단 완화 슬라이스는 **미착수** (별도 order-path)

## Ideas / Deferred

- BTC 상한 개인 관행 20x 재검토 — 현 settings=10 유지 (명시 요청 시)
- EV/SEQ hard-block → size soft 전환 (진입 널널 도리)
