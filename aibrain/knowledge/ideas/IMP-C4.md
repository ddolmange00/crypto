---
imp: IMP-C4
title: Bayesian threshold update (grade-cutoff 자동 제안)
status: done
phase: unassigned
impact: moderate
tags: []
source: REGISTRY.md
depends_on: []
created: 2026-06-06
updated: 2026-06-06
---

# Bayesian threshold update (grade-cutoff 자동 제안)

`engine/risk/risk/bayesian_threshold.py` 신규 — `BetaPosterior`(α/β/samples + 정규근사 lower confidence bound) + `BayesianThresholdAdvisor`(4 grade 독립 추적 + suggest_grade_cutoff). Beta(1,1) prior, win→α+=1 / loss→β+=1. 표본 N≥min_samples 이면 lower bound ≥ target_winrate 인 가장 낮은 grade 권장. 저장: `data/bayesian_threshold.json`. env: `CRYPTO_BAYESIAN_THRESHOLD_ENABLED=0` default / min_samples=30 / target=0.50 / confidence=0.90. 신규 21 단위테스트. Phase 6 — 30+ paired trade 누적 후만 활성화. 코드 완료(2026-05-25, default OFF, Phase 6 BLOCKED 정책 준수).

> 상세: pipeline/improvements/REGISTRY.md (IMP-C4)
