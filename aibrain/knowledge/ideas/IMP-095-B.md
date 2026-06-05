---
imp: IMP-095-B
title: nightly_backtest subprocess 실행
status: done
phase: 8
impact: moderate
tags: []
source: REGISTRY.md
depends_on: ["[[IMP-095]]"]
created: 2026-06-06
updated: 2026-06-06
---

# nightly_backtest subprocess 실행

scripts/nightly_backtest.py가 backtest.py를 subprocess로 호출하고 결과를 parse하여 queue done/failed로 기록한다. 코드 완료.

> 상세: pipeline/improvements/REGISTRY.md (IMP-095-B)
