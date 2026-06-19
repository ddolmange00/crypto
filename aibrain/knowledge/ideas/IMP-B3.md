---
imp: IMP-B3
title: Liquidity Gap 스캘핑 엔진
status: done
phase: unassigned
impact: high
tags: []
source: REGISTRY.md
depends_on: [[IMP-A1]]
created: 2026-06-06
updated: 2026-06-06
---

# Liquidity Gap 스캘핑 엔진

`engine/observe/analysis/orderbook.py` 에 `detect_liquidity_gap()` 추가(ask/bid 양측 max gap bps). `engine/decide/signal/liquidity_gap_signal.py` 신규 — 최대 gap + OBI confluence 같은 방향 → entry. SL=gap×0.5, TP1=gap, TP2=2×gap. env: `CRYPTO_LIQUIDITY_GAP_ENABLED=0` default / min_bps=5 / max_spread_bps=30 / min_obi=0.15 / levels=10. 신규 11 단위테스트. IMP-A1 fast path 와 함께 운영 권장(REST 60초 캐시 stale). 코드 완료(2026-05-25, default OFF).

> 상세: pipeline/improvements/REGISTRY.md (IMP-B3)
