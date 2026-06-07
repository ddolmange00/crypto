---
imp: IMP-016-B
title: sl_mult env hook signal engine 적용
status: rejected
phase: 8
impact: moderate
tags: []
source: REGISTRY.md
depends_on: ["[[IMP-016]]"]
created: 2026-06-06
updated: 2026-06-06
---

# sl_mult env hook signal engine 적용

IMP-016 sl_mult env를 signal engine SL 산출에 연결한다. 통합 위치: trend_pullback/breakdown SL 산출 시 ENV override 적용.

> 상세: pipeline/improvements/REGISTRY.md (IMP-016-B)


> ⛔ 상태정정 (2026-06-07 감사): superseded/미빌트 → rejected. 사유: CRYPTO_SL_MULT_OVERRIDE는 백테 harness(sl_grid_search)만, signal engine 미적용
