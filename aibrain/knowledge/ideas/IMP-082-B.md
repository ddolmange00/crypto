---
imp: IMP-082-B
title: entry_block soft penalty 실 적용
status: backlog
phase: 8
impact: high
tags: []
source: REGISTRY.md
depends_on: ["[[IMP-082]]"]
created: 2026-06-06
updated: 2026-06-06
---

# entry_block soft penalty 실 적용

IMP-082 1단계 인프라(entry_block_mode soft 마킹)를 실제 적용한다. 통합 위치: bot.py signal score 산출 후 penalty 차감. default OFF flag 유지하며 hook 코드만 진입.

> 상세: pipeline/improvements/REGISTRY.md (IMP-082-B)
