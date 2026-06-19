# IMP-207 — AI Status & Observability

> Phase 7-6 (Phase 6). 운영 가시성.
> SSOT 상위: [IMP-200_AI_NATIVE_CORE.md](../IMP-200_AI_NATIVE_CORE.md)

## 책임

AI Native 봇이 "지금 무엇을 생각하고 있는지" 사람이 1초 안에 파악.

## 산출물

### Telegram 명령어

- `/ai_status` — 현재 MarketContext 요약 (scenario / weapon weights top-5 / 마지막 LLM 호출 시각)
- `/ai_position <symbol>` — 해당 포지션의 마지막 LLM 결정 + 다음 review 시점
- `/ai_evo` — 어제 nightly 갱신 summary

### 대시보드 (HTML, 선택)

`docs/ai_dashboard.html` — STOCKBOT_V2 패턴 재사용
- 시간대별 시나리오 변천 그래프
- LLM 호출 빈도 + 액션 분포
- 가중치 변화 heatmap (어제~오늘)
- 트리거 이벤트 timeline

### 로깅

- `data/ai_decisions.jsonl` — 모든 LLMReviewResponse 영구 저장
- `data/market_context_history.jsonl` — 시나리오 변천
- `data/evolution_history.jsonl` — nightly 갱신 이력

## 구현

- `engine/learn/ai_native/observability.py`
- bot.py Telegram handler 통합

## 검증

- /ai_status 응답 < 1초
- 모든 LLM 결정이 jsonl에 저장됨
- 대시보드 1주 보존 데이터 시각화
