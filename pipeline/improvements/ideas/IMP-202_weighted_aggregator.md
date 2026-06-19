# IMP-202 — WeightedSignalAggregator

> Phase 7-3 (Phase 3). 봇 전술 레이어 — AND-gate 폐기.
> SSOT 상위: [IMP-200_AI_NATIVE_CORE.md](../IMP-200_AI_NATIVE_CORE.md)

## 책임

시그널 엔진 N개 발화 → MarketContext.weapon_weights 룩업 → 가중 점수 합산 → 진입/관리 액션.
**LLM 호출 0** (캐시 룩업만, O(1)).

## 변경 지점

- `engine/decide/signal/confluence.py` 가중치 합산 부분만 hook으로 분리
- `engine/learn/ai_native/weighted_aggregator.py` 신규
- AND-gate 제거 — 누적 31개 게이트 → 점수 임계 1개 + L4 kill-switch만
- 진입 결정: `score ≥ MarketContext.min_score_to_enter` (default 60, 동적 조정)

## 입력

- list[TradeSignal] (발화된 시그널들)
- WeaponSet (캐시에서 룩업)
- MarketSnapshot (tier 식별용)

## 출력

```python
AggregatedDecision(
    final_score: int,
    side: "LONG" | "SHORT" | None,
    contributing_engines: list[str],
    weights_applied: dict[str, float],
    should_enter: bool,
)
```

## 구현 순서

1. 가중치 룩업 + 합산 로직
2. 기존 confluence.py와 병행 동작 (env CRYPTO_AI_NATIVE_ENABLED=1 시 교체)
3. AND-gate 제거 — 단, kill_switch / freq_kill / black_swan 은 유지

## 검증

- 단위테스트 — 가중치 변화 시 점수 합산 정확성
- shadow 운영 — 기존 confluence와 비교 (진입 빈도 / 일관성)
- 회귀 PASS

---

## 구현 상태 (2026-05-24)

✅ **코드 완료 (default OFF, `CRYPTO_AI_NATIVE_ENABLED=0`)**

### 신규 파일

- `engine/learn/ai_native/weighted_aggregator.py` — 가중치 적용 모듈
  - `ai_native_enabled()` — env 토글
  - `compute_boosted_score(base, engine, tier, ctx, max_boost)` — 핵심 산식: `base × clamp(weapon_w × tier_w, 0, max_boost)` → clamp 0~100
  - `apply_to_signal(signal, ctx, tier)` — frozen dataclass에 `dataclasses.replace`로 보정 점수 적용. 변화 없으면 원본 그대로 반환 (allocation 절약).
  - `apply_to_candidates(candidates, ctx, tier_for_callable)` — list 일괄 처리
  - `passes_min_score(score, ctx)` — 진입 임계 체크. ctx confidence<0.4 시 +5pt 패널티
  - `explain(signal, ctx, tier)` — 디버그용 breakdown dict

### bot.py 통합 지점

- bot.py line ~661 (max() 직전) hook 삽입
- 봇 흐름: `candidates = [eng.evaluate(snap) for eng in engines]` → **(NEW) AI Native hook** → `signal = max(candidates, ...)`
- 토글 OFF 시 hook 무시 — 기존 코드 경로 100% 보존
- 예외 발생 시 logger.warning 후 통과 (거래 멈춤 X)

### 환경변수

- `CRYPTO_AI_NATIVE_ENABLED` (default 0)
- `CRYPTO_AINC_MIN_SCORE` (default 60)
- `CRYPTO_AINC_MAX_BOOST` (default 2.0, clamp 1.0~3.0)

### 테스트 (`tests/test_imp202_weighted_aggregator.py`)

**39 PASS** — env 토글(7) / min_score+max_boost (5) / `compute_boosted_score` clamp+tier+unknown (8) / `apply_to_signal` 변경/no-op/None/non-dataclass (4) / `apply_to_candidates` per-symbol routing + 예외 (3) / `passes_min_score` low/high confidence (3) / `explain` (2) / parametrize 7건

### 통합 회귀

**1394 PASS** (직전 1355 + 신규 39, 회귀 0건)

### 다음 단계 (Phase 4)

IMP-203 DynamicPositionManager — 트리거 점수 + LLM Dual 합의 + ActionExecutor. **포지션 관리 = 알파 100x** 영역.

### 롤백

env `CRYPTO_AI_NATIVE_ENABLED=0` (default). hook 자체는 try/except로 안전.
