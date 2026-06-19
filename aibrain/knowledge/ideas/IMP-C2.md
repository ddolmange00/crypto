---
imp: IMP-C2
title: Live drawdown monitor + alert/entry-kill
status: done
phase: unassigned
impact: critical
tags: []
source: REGISTRY.md
depends_on: []
created: 2026-06-06
updated: 2026-06-06
---

# Live drawdown monitor + alert/entry-kill

`engine/risk/risk/live_drawdown_monitor.py` — `LiveDrawdownMonitor`(peak/current/dd_pct + thread-safe + idempotent triggers). bot.py 에 `_live_dd_monitor_loop` daemon thread + `_state.live_dd_monitor`. 기본 연결: DD 10% → 텔레그램 경고 콜백(실제 감축/레버리지 변경 없음), DD 15% → entry-only kill 콜백(`set_kill(True, reason="live_dd_kill", mode="entry_only")` + 텔레그램). env: `CRYPTO_LIVE_DD_MONITOR_ENABLED=0` default / delev=0.10 / kill=0.15 / interval=60s. 신규 14 단위테스트. 회복 시 trigger 자동 해제 X(안전 우선, 수동 reset). 실제 auto-deleverage 주문은 별도 승인 필요. 코드 완료(2026-05-25, default OFF).

> 상세: pipeline/improvements/REGISTRY.md (IMP-C2)
