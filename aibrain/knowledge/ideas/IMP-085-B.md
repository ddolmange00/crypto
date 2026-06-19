---
imp: IMP-085-B
title: tier risk multiplier executor 곱셈
status: backlog
phase: 8
impact: high
tags: []
source: REGISTRY.md
depends_on: ["[[IMP-085]]"]
created: 2026-06-06
updated: 2026-06-06
---

# tier risk multiplier executor 곱셈

IMP-085 tier_risk_multiplier를 사이징에 통합한다. 통합 위치: engine/execute/execution/executor.py 사이징 단계에서 risk_pct × tier_multiplier. default OFF flag 유지.

> 상세: pipeline/improvements/REGISTRY.md (IMP-085-B)
