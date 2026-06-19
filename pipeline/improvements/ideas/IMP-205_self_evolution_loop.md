# IMP-205 — SelfEvolutionLoop

> Phase 7-5 (Phase 5). Nightly 자가진화.
> SSOT 상위: [IMP-200_AI_NATIVE_CORE.md](../IMP-200_AI_NATIVE_CORE.md)

## 책임

매일 새벽 LLM이 어제 trades 전체 복기 → 가중치 모델 baseline 갱신.
사람이 안 해도 매일 봇이 어제 결과로 오늘 학습.

## 입력

- 어제 closed trades (`data/trade_log.json`)
- 어제 LLM 결정 이력 (`data/llm_review_history.jsonl`)
- 어제 MarketContext 시나리오 변천
- 어제 trigger 발동 → 액션 → 결과 매핑

## 모델

`qwen2.5:14b` (swap 허용, 시간 무제한). 정확도 우선.

## 출력

```python
EvolutionUpdate(
    trigger_weight_delta: dict[str, float],       # ±20% 이내
    weapon_weight_delta: dict[str, float],
    persona_multiplier_delta: dict[str, float],
    min_score_to_enter_delta: int,
    summary: str,
    accepted: bool,                                # 변동 폭 cap 검증 후
)
```

## 안전망

- 변동 cap ±20% — 폭주 방지
- nightly 갱신 후 PF 급락 시 → 7일 rollback + 가중치 격리
- `data/evolution_history.jsonl` 영구 보존
- 사람 검토 대기 모드 옵션 (env `CRYPTO_AINC_EVO_AUTO_APPLY=0`)

## 구현

- `engine/learn/ai_native/evolution_loop.py`
- cron 또는 봇 백그라운드 daemon (매일 03:00 KST)
- 결과 Telegram 요약 발송

## 검증

- 1개월 운영 — 누적 P&L 추이 / 가중치 변화 visualizer
- A/B — auto_apply 0/1 비교
