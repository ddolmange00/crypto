---
imp: IMP-B1
title: Keltner Channel + RSI 신호 엔진
status: done
phase: unassigned
impact: high
tags: []
source: REGISTRY.md
depends_on: []
created: 2026-06-06
updated: 2026-06-06
---

# Keltner Channel + RSI 신호 엔진

`engine/observe/analysis/indicators.py` 에 `keltner_channel()` + `keltner_channel_series()` + `KeltnerBand` dataclass. `engine/decide/signal/keltner_rsi_signal.py` 신규 — bull(채널 lower 밖→안 reclaim + RSI 50선 상향)/bear(mirror). 5m/15m TF 사용. env: `CRYPTO_KELTNER_RSI_ENABLED=0` default + period/atr/multiplier/rr_target 6종. 신규 9 단위테스트. 리포트 §3.1 3번 권장 조합 충족. 코드 완료(2026-05-25, default OFF).

> 상세: pipeline/improvements/REGISTRY.md (IMP-B1)
