# IMP-201 — MarketScenarioAnalyzer

> Phase 7-2 (Phase 2). LLM 전략 레이어 (5~15분 비동기).
> SSOT 상위: [IMP-200_AI_NATIVE_CORE.md](../IMP-200_AI_NATIVE_CORE.md)

## 책임

정량 시장수치 → LLM 시나리오 분류 → `MarketContext` 산출 → TTL 캐시.

## 입력

- BTC dominance + 가격 변화율
- 펀딩 rate 매트릭스 (BTC/ETH/Top alts)
- OI 변화율 (5분/1시간)
- 매크로 (VIX/DXY/SPX/10Y)
- 청산 히트맵 (직전 1시간)
- 옵션 IV (Deribit, 이미 연결됨)
- 뉴스 헤드라인 N건 (NewsAPI/CryptoPanic)

## 출력 (engine.learn.ai_native.schemas.MarketContext)

```python
MarketContext(
    scenario="BTC_TREND_ALT_WEAK",  # 또는 BTC_RANGE / RISK_OFF / EVENT_VOL_SPIKE / ...
    confidence=0.75,
    weapon_weights={engine_name: float},
    trigger_weights={trigger_event: float},
    tier_multipliers={"btc": ..., "major_alt": ..., "small_alt": ...},
    style_preference="scalp" | "swing" | "mixed",
    position_policy={...},
    ttl_until=now + 10min,
    llm_model="qwen2.5:7b",
    ...
)
```

## 구현 순서

1. `engine/learn/ai_native/scenario_analyzer.py` 신규
2. 정량 수치 수집기 (기존 macro_bias / deribit_skew / liquidation heatmap 재사용)
3. LLM 프롬프트 템플릿 (JSON 응답 강제)
4. 비동기 worker (threading + 5~15분 sleep)
5. TTL 캐시 (스레드 안전)
6. 폴백: LLM 실패 → 직전 캐시 또는 정적 baseline

## 검증

- 단위테스트 — 모의 LLM 응답 → MarketContext 변환
- shadow 7일 — 시장 변동 시 시나리오 변경이 합리적인가 수동 점검
- LLM 응답시간 < 15s 평균

---

## 구현 상태 (2026-05-24)

✅ **코드 완료 (default OFF, AI_NATIVE_ENABLED=0)**

### 신규 파일

- `engine/learn/ai_native/llm_client.py` — Ollama HTTP 호출 라우터. `ModelRole` enum(SCENARIO/REALTIME_A/REALTIME_B/UNIVERSE/NIGHTLY) + `generate_json(role, prompt, required_keys)` + L1~L3 안전망(schema/timeout/fallback). Ollama `format=json` 옵션 활용. role별 env override 가능 (`CRYPTO_AINC_MODEL_*`).
- `engine/learn/ai_native/quant_collector.py` — `collect_inputs(snapshots, macro, session)` — MarketSnapshot iterable + macro_bias dict 받아서 LLM 입력 표준 dict 출력. BTC/major_alt 분류 + ATR%/vol_z 산출.
- `engine/learn/ai_native/scenario_analyzer.py` — `MarketScenarioAnalyzer` 클래스. TTL 캐시(default 10분) + min refresh interval(60초) + 스레드 안전(refresh_lock 비차단). LLM 실패 시 직전 캐시 → baseline fallback.

### 환경변수

- `CRYPTO_AINC_OLLAMA_URL` (default `http://localhost:11434`)
- `CRYPTO_AINC_TIMEOUT_SEC` (default 60)
- `CRYPTO_AINC_NIGHTLY_TIMEOUT_SEC` (default 300)
- `CRYPTO_AINC_SCENARIO_TTL_MIN` (default 10)
- `CRYPTO_AINC_SCENARIO_MIN_REFRESH_SEC` (default 60)
- `CRYPTO_AINC_MODEL_SCENARIO` (default `qwen2.5:7b`)
- `CRYPTO_AINC_MODEL_REALTIME_A` / `_B` / `_UNIVERSE` / `_NIGHTLY`

### 안전망

- L1 schema: JSON 파싱 + required_keys 검증 (`scenario`/`confidence`/`weapon_weights`/`trigger_weights`/`tier_multipliers`/`style_preference`/`position_policy`)
- L2 sanity: 값 clamp (confidence 0~1, weapon/trigger 0~2, tier 0.3~1.5, style enum)
- L3 timeout: 60s timeout → 직전 캐시 유지
- L4 fallback: 캐시도 없으면 `_baseline_context()` (모든 무기 1.0, neutral)

### 테스트 (`tests/test_imp201_scenario_analyzer.py`)

16 PASS — `_coerce_float_map` clamp + bad input / `_to_market_context` full parse + clamp + missing policy / `_baseline_context` / `_build_prompt` / `MarketScenarioAnalyzer` refresh success/fail/no-cache/throttle/thread-safety / `collect_inputs` BTC+major routing + macro/session + missing data.

### 통합

미통합 — Phase 3(IMP-202)에서 bot.py 통합 예정. 현재는 모듈 단독 import + mock 테스트만.

### 롤백

env `CRYPTO_AI_NATIVE_ENABLED=0` (default). 통합 후에도 같은 토글로 비활성.
