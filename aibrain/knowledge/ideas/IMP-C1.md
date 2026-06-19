---
imp: IMP-C1
title: Dynamic slippage walk 모델
status: done
phase: unassigned
impact: high
tags: []
source: REGISTRY.md
depends_on: []
created: 2026-06-06
updated: 2026-06-06
---

# Dynamic slippage walk 모델

`engine/execute/execution/slippage_model.py` 에 `walk_order_book()`(qty 누적 평균가) + `walk_slippage_bps()`(mid 대비 bps) + `estimate_max_qty_within_bps()`(임계 내 max qty) + 4 헬퍼. env: `CRYPTO_SLIPPAGE_WALK_ENABLED=0` default / `_MAX_BPS=30` / `_LEVELS=20`. broker 통합은 후속 IMP-C1-b(orderbook cache 주입 필요). 신규 15 단위테스트. 코드 완료(2026-05-25, default OFF).

> 상세: pipeline/improvements/REGISTRY.md (IMP-C1)
