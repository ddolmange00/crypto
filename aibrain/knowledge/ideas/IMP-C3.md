---
imp: IMP-C3
title: News/Sentiment 게이트
status: done
phase: unassigned
impact: high
tags: []
source: REGISTRY.md
depends_on: []
created: 2026-06-06
updated: 2026-06-06
---

# News/Sentiment 게이트

`engine/risk/risk/news_sentiment_gate.py` — `NewsSentimentGate`(thread-safe ring-buffer 100 events) + `classify_headline` 키워드 자동 분류(hack 80/delist 75/halt 70/regulation 60/macro 55/approval 50) + `ingest_social_events()` bridge. 실제 API: `social_monitor_client.py` 가 NewsAPI/CryptoPanic/Nitter RSS 폴링 → `MarketSnapshot.social_events` 주입 → `bot.py _ingest_news_gate_events_from_snapshots()` 등록 → `_evaluate_news_entry_gate()` 가 진입 직전 확인. high-impact 이벤트 window 안이면 `news_gate:*` 사유 차단 + shadow blocked-opportunity 기록. env: `CRYPTO_NEWS_GATE_ENABLED=0` default / window=30min / min_impact=50. 보강 후 관련 PASS, safety invariant PASS. 코드 완료(2026-05-25, default OFF).

> 상세: pipeline/improvements/REGISTRY.md (IMP-C3)
