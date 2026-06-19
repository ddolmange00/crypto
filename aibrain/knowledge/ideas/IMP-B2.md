---
imp: IMP-B2
title: ALMA + Stochastic 1m scalp 신호 엔진
status: done
phase: unassigned
impact: high
tags: []
source: REGISTRY.md
depends_on: []
created: 2026-06-06
updated: 2026-06-06
---

# ALMA + Stochastic 1m scalp 신호 엔진

`engine/observe/analysis/technical.py` 에 `alma()` + `alma_series()` + `_alma_weights()`(Arnaud Legoux 가우시안 가중). `engine/decide/signal/multi_tf/scalp_1m_alma_signal.py` 신규 — ALMA breakout + Stoch %K/%D cross + volume 1.5×. 1m TF 우선. EMA 기반 Scalp1m 보완(lag↓ noise↓). env: `CRYPTO_ALMA_STOCH_ENABLED=0` default + window/offset/sigma/stoch_period/vol_mult/rr_target. 신규 12 단위테스트. 리포트 §3.1 3번 권장 조합. 코드 완료(2026-05-25, default OFF).

> 상세: pipeline/improvements/REGISTRY.md (IMP-B2)
