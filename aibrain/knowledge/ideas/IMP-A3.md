---
imp: IMP-A3
title: 엔진별 분봉 force-close (Scalp1m=2분/Scalp3m=10분/Day5m=20분/Day15m=60분)
status: done
phase: unassigned
impact: high
tags: []
source: REGISTRY.md
depends_on: []
created: 2026-06-06
updated: 2026-06-06
---

# 엔진별 분봉 force-close

`engine/execute/execution/triple_barrier.py` 에 `resolve_max_hold()` + `get_max_hold_for_engine()` + `is_per_engine_enabled()` 추가. `position_monitor.py` line 212 이 resolver 사용. env: `CRYPTO_TB_PER_ENGINE_ENABLED=0` default / `CRYPTO_MAX_HOLD_SCALP_1M_MIN=2` 등. 신규 15 단위테스트. 1m 단타가 5분~1시간 보유로 늘어지는 것 방지. 롤백: env=0. 코드 완료(2026-05-25, default OFF).

> 상세: pipeline/improvements/REGISTRY.md (IMP-A3)
