---
imp: IMP-A1
title: WS 메인루프 승격 + 100ms depth 진입 트리거
status: done
phase: unassigned
impact: critical
tags: []
source: REGISTRY.md
depends_on: []
created: 2026-06-06
updated: 2026-06-06
---

# WS 메인루프 승격 + 100ms depth 진입 트리거

`engine/infra/ws/fast_path_runner.py` 신규 — FastPathRunner + FastPathThreadHandle(asyncio daemon thread). depth20@100ms + aggTrade WS 콜백 → compute_imbalance + TFI accumulator → `Tier1OBIExtremeSignal.evaluate` → signal_callback. bot.py main() 에 옵션 ON 시 daemon thread 시작 + finally shutdown. env: `CRYPTO_WS_FAST_PATH_ENABLED=0` default. 신호 콜백은 텔레그램 알림만(executor 직결은 paper monitoring 후 별도 IMP-A1-b). 신규 16 단위테스트. 코드 완료(2026-05-25, default OFF).

> 상세: pipeline/improvements/REGISTRY.md (IMP-A1)
