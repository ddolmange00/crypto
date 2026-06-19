# IMP-200 — AI Native Core (마스터 설계)

> **2026-05-24 신설 — 주인님 비전 반영**  
> 정적 quant → AI-Native 자가진화 봇. 진입은 룰 + 가중치, **포지션 관리는 LLM 동적 판단**.
> 누적 P&L 극대화 + 사람이 못 하는 정밀 24/7 관리.

---

## 0. 핵심 원칙

1. **LLM = 전략 레이어** (시장 해석 + 가중치 산출, 5~15분 주기) — 의사결정자 X
2. **봇 = 전술 레이어** (가중치 룩업 + 빠른 실행, 매 틱) — LLM 호출 0
3. **포지션 관리는 LLM 동적** — 변동성/시그널/마일스톤 트리거 시만 LLM 호출
4. **AND-gate 폐기**, weighted scoring 채택
5. **자가진화** — Nightly LLM 복기 → 가중치 모델 자동 갱신
6. **차단은 마지막 수단** — kill_switch / black swan / 거래소 장애만

---

## 1. 환경 제약 (객관 사실)

- **MacBook Air M4, 16GB unified memory, 디스크 가용 25GB**
- 가용 로컬 모델: **qwen2.5:3b/7b, deepseek-r1:7b, llama3:8b** (모두 ~5GB 이하)
- qwen2.5:14b는 swap 발생 (응답 30s+) — Nightly 전용만 허용
- qwen2.5:32b / llama3.3:70b — **물리적 불가**
- 향후 메모리 확장(M4 Pro/Max) 또는 클라우드 무료 티어 결합 시 재평가

**모델 배치 (옵션 A 확정 — 로컬 only, 무료, 2026-05-24 확정)**:

| Phase / 용도 | 빈도 | 모델 | 사유 |
|---|---|---|---|
| **Trigger 1차 분류** | 매 틱 | (룰 기반, LLM 미호출) | ms 단위 응답 필요 |
| **IMP-201 시장 분석** | 5~15분 비동기 | **qwen2.5:7b** 단독 | 빠르고 JSON 안정. 다양성 불필요 (한 시점 한 시나리오) |
| **IMP-203 포지션 의사결정** | 트리거 충족 시 | **qwen2.5:7b + llama3.1:8b Dual** | lineage 다른 두 모델 합의 → 안전망 핵심 |
| **IMP-204 Universe Discovery** | 15분 | **qwen2.5:7b** | 시장 분석과 동일 워크로드, 메모리 공유 |
| **IMP-205 Nightly 복기** | 1일 1회 | **qwen2.5:14b** (swap 허용) | 시간 무제한 → 품질 우선. 단독 적재 |
| **Fallback (Dual 한쪽 실패)** | 비상 | 단독 모델로 그대로 진행 | HOLD 강제 X — 거래 멈춤 방지 (누적 P&L 보호) |
| **Fallback (둘 다 실패)** | 비상 | 직전 캐시 → 정적 룰 회귀 | L3 timeout 안전망 |

### 1.1. 벤치마크 결과 (2026-05-24, M4 16GB)

`scripts/bench_ollama.py` 실측 (2 runs each):

| 모델 | 평균 | min(warm) | max(cold) | JSON 파싱 | Schema 일치 | 결정 |
|---|---|---|---|---|---|---|
| qwen2.5:7b | 10.5s | **6.3s** | 14.7s | 100% | 100% | ✅ 메인 |
| llama3.1:8b | 15.6s | **7.7s** | 23.4s | 100% | 100% | ✅ Dual 파트너 |
| deepseek-r1:7b | 60s+ timeout | — | — | — | — | ❌ 제외 (reasoning 토큰 폭증) |

**결론**:
- Warm 상태 두 모델 모두 < 10s → Dual 합의 max(t1,t2) ≈ 10s 실시간 가능
- lineage 완전 다름 (Alibaba vs Meta) → 합의 안전망 의미 살아남
- deepseek-r1는 nightly에서도 쓰지 않음 (thinking 폭주 일관)

---

## 2. 아키텍처

```
┌──────────────── LLM 전략 레이어 (5~15분 비동기) ────────────────┐
│  MarketScenarioAnalyzer (IMP-201)                              │
│    ↓ 정량수치 수집 (BTC dom / funding / OI / 매크로 / 청산)     │
│    ↓ LLM 시나리오 분류 + 가중치 산출                            │
│    ↓ MarketContext { weapon_weights, trigger_weights, ...}     │
│    ↓ TTL 캐시 (5~15분)                                          │
└────────────────────────────────────────────────────────────────┘
                            ↓ 룩업
┌──────────── 봇 전술 레이어 (매 스캔 / 매 봉, 동기) ──────────────┐
│  WeightedAggregator (IMP-202)                                  │
│    시그널 엔진 30+ 발화 → 가중치 룩업 → 가중 점수 합산           │
│    → 액션 결정 (진입/관리)                                       │
│    → 즉시 실행 (LLM 호출 0)                                      │
└────────────────────────────────────────────────────────────────┘
                            ↓
┌────────── Dynamic Position Manager (IMP-203, 핵심) ────────────┐
│  TriggerScorer  (매 틱 — 룰 기반, LLM 가중치 반영)              │
│    → 임계 통과 시만 LLMReviewer 호출                            │
│  ContextBuilder → LLMReviewer (Dual 7b 합의)                    │
│    → ActionExecutor (HOLD/ADD/EXIT/EXTEND/...)                  │
│    → 안전망 L1~L4                                               │
└────────────────────────────────────────────────────────────────┘
                            ↓
┌──────────── 자가진화 루프 (Nightly, 시간 무제한) ───────────────┐
│  SelfEvolutionLoop (IMP-205) — qwen2.5:14b                     │
│    어제 trades 전체 복기 → 가중치 모델 baseline 갱신            │
│    트리거 가중치 / weapon weights / persona 배수 학습           │
└────────────────────────────────────────────────────────────────┘
```

---

## 3. 데이터 스키마

### 3-1. MarketContext (IMP-201 출력)

```python
@dataclass(frozen=True)
class MarketContext:
    scenario: str                          # "BTC_TREND_ALT_WEAK" 등
    confidence: float                      # 0.0~1.0
    weapon_weights: dict[str, float]       # engine_name → 가중치 (0.0~2.0)
    trigger_weights: dict[str, float]      # trigger_event → 가중치 (0~50)
    tier_multipliers: dict[str, float]     # "btc"/"major_alt"/"small_alt" → 배수
    style_preference: str                  # "scalp" / "swing" / "mixed"
    position_policy: dict                  # addon_aggressiveness, exit_speed 등
    ttl_until: datetime
    llm_model: str
    llm_latency_ms: float
    raw_reasoning: str
```

### 3-2. LLMReviewRequest / Response (IMP-203)

```python
@dataclass(frozen=True)
class LLMReviewRequest:
    position: PositionSnapshot           # entry/current/SL/TP/R/persona/holding_min
    market: MarketContext                # IMP-201 캐시 결과
    multi_tf: dict[str, TFState]         # 1m/5m/15m/1h/4h
    micro: MicroSnapshot                 # obi/funding/oi_change/liquidations
    triggers_fired: list[str]            # 발동된 트리거 이유
    history: list[LLMReviewResponse]     # 직전 N건
    constraints: SafetyConstraints       # max_addon_qty_mult 등

@dataclass(frozen=True)
class LLMReviewResponse:
    action: str                          # HOLD / ADD_PARTIAL / TIGHTEN_SL / ...
    confidence: float
    reasoning: str
    params: dict                         # addon_qty_ratio, new_sl, new_tp2, ...
    next_review_in_min: int
    risk_flags: list[str]
    llm_model: str
    llm_latency_ms: float

# 허용 액션 10종
ACTIONS = [
    "HOLD", "ADD_PARTIAL", "TIGHTEN_SL", "TRAIL_LOOSE", "TRAIL_TIGHT",
    "PARTIAL_EXIT", "FULL_EXIT", "EXTEND_HORIZON", "DOWNGRADE_HORIZON", "HEDGE_SMALL"
]
```

### 3-3. WeaponSet (가중 점수 룩업)

```python
@dataclass(frozen=True)
class WeaponSet:
    """봇 전술 레이어에서 매 시그널 발화 시 룩업하는 가중치 set."""
    weights: dict[str, float]            # engine_name → multiplier
    tier_factors: dict[str, float]
    min_score_to_enter: int              # AND-gate 폐기 — score 임계만 유지
    cooldown_sec: int
    ttl_until: datetime
```

---

## 4. Dual-LLM 합의 (안전망 핵심)

포지션 의사결정에서 **qwen2.5:7b + deepseek-r1:7b 동시 호출**:
- 두 모델 액션 일치 → 즉시 실행
- 일치 + confidence 평균 > 0.6 → 일반 실행
- 불일치 → 보수 액션 (HOLD or TIGHTEN_SL) 선택 + 로그
- 둘 다 타임아웃 → 직전 캐시 또는 정적 fallback

→ 사람은 못 하는 "두 전문가 동시 자문 + 합의 액션" 자동화.

---

## 5. 안전망 4중

| 계층 | 검증 |
|---|---|
| **L1 Schema** | JSON 파싱 실패 → HOLD fallback |
| **L2 Sanity** | new_sl이 entry보다 더 멀어지면(LONG SL↓) 거부 / 추매 누적 cap 초과 거부 / SL·TP가 현재가 ±15% 벗어나면 거부 |
| **L3 Timeout** | 응답 timeout 시 직전 캐시 액션 유지 |
| **L4 Kill-switch** | 봇 단의 마지막 줄 — daily loss / freq-kill / black swan 우선 |

---

## 6. 트리거 점수 시스템 (동적)

| 카테고리 | 이벤트 | base 가중치 | 동적 조정 |
|---|---|---|---|
| 변동성 | 5m ATR > 2× median | 30 | IMP-201 → 추세장↓ / 횡보장↑ |
| 변동성 | 1m vol > 5× median | 25 | 동일 |
| 변동성 | OI ±3% / 1분 | 20 | |
| 모멘텀 | RSI 5m 70↑/30↓ | 15 | |
| 모멘텀 | EMA20/50 5m cross | 15 | |
| 시그널 | 동방향 재발화 (score≥80) | 25 | |
| 시그널 | **역방향 발화** | 35 | 즉시발동 후보 |
| 호가 | 대형 청산 가까이 | 30 | 추세장↑ |
| R-mile | ±0.5R / ±1R / ±2R | 15~20 | |
| 이벤트 | FOMC/CPI 30분 전 | 25 | |
| 시간 | 마지막 호출 후 N분 | 10~25 | |

**임계값**:
- 트리거 총합 ≥ 60 → LLM 호출
- 트리거 총합 ≥ 100 → 즉시 호출 (쿨다운 무시)
- 동일 포지션 쿨다운: 30초 (즉시발동 예외)

base 가중치는 IMP-205가 nightly로 학습 갱신. IMP-201 시장 컨텍스트가 단기 가중. → 어제·일주일·시장상태 3 layer.

---

## 7. Phase 로드맵 (총 11주 ≈ 3개월)

| Phase | 기간 | 산출물 | IMP |
|---|---|---|---|
| **1** | 1주 | 마스터 설계 + 패키지 골격 + 스키마 + Ollama 벤치 | IMP-200 |
| 2 | 2주 | LLM 전략 레이어 (MarketScenarioAnalyzer) | IMP-201 |
| 3 | 2주 | 봇 전술 레이어 (WeightedAggregator + AND-gate 폐기) | IMP-202 |
| **4** | 3주 | **DynamicPositionManager** (TriggerScorer + Dual LLM + ActionExecutor) ⭐ | IMP-203 |
| 5 | 2주 | 동적 universe + 자가진화 | IMP-204, IMP-205 |
| 6 | 1주 | Legacy 폐기 + 운영 안정화 | IMP-206, IMP-207 |

---

## 8. 검증 전략 (단계별)

각 Phase 마다:
1. 단위 테스트 (PASS 회귀 0)
2. paper 모드 shadow 운영 (실행 X, 로그만) N일
3. paper 모드 실행 (작은 사이즈) N일
4. 지표 비교 — 누적 P&L / 평균 R / WR / LLM 호출 빈도
5. 기준 충족 시 default ON 또는 다음 Phase 진입

---

## 9. Legacy 흡수 매핑

Phase 7(AI Native)이 흡수/대체할 Phase 6 항목:

| 기존 IMP | 흡수 방식 |
|---|---|
| IMP-081 Adaptive Grade Threshold | WeaponSet.min_score_to_enter 동적화로 대체 |
| IMP-093/094 LLM 복기 + 대시보드 | IMP-205로 통합 |
| IMP-097 Online Bayesian Threshold | IMP-205로 통합 |
| IMP-098 A/B Shadow Mode | Phase 4 검증 단계에 내장 |
| IMP-099 Regime Auto-Switch | IMP-201 시나리오 분류로 대체 |
| IMP-035 entry_block_utc / 60분 강제청산 / 1R 고정 추매 | IMP-203 동적 판단으로 대체 |

---

## 10. 패키지 구조

```
engine/learn/ai_native/
├── __init__.py
├── schemas.py              # MarketContext, LLMReviewRequest/Response, WeaponSet
├── llm_client.py           # 멀티모델 라우터 (qwen 7b / deepseek-r1 7b / qwen 14b nightly)
├── scenario_analyzer.py    # IMP-201 (5~15분 비동기)
├── weighted_aggregator.py  # IMP-202
├── trigger_scorer.py       # IMP-203 트리거 점수
├── context_builder.py      # IMP-203 LLM 입력 구성
├── llm_reviewer.py         # IMP-203 Dual LLM 합의
├── action_executor.py      # IMP-203 액션 실행
├── universe_discovery.py   # IMP-204
├── evolution_loop.py       # IMP-205 nightly
└── safety.py               # L1~L4 안전망
```

기존 `engine/llm_advisor.py` 는 advisory 용도로 유지 (sanity check). ai_native와는 별개.

---

## 11. 실패/롤백 시나리오

| 사고 | 자동 대응 |
|---|---|
| LLM 응답 타임아웃 | 직전 캐시 액션 유지 → 정적 룰 fallback |
| LLM JSON 파싱 실패 | HOLD 액션 + 알림 |
| Dual LLM 불일치 | 보수 액션 선택 + 로그 |
| 메모리 부족 (swap 폭주) | 7b 단독 운영 모드 자동 전환 |
| Ollama 서버 다운 | AI Native 자동 비활성 + 정적 룰 회귀 + Telegram 알림 |
| 가중치 모델 폭주 (nightly 갱신 후 PF 급락) | 7일 rollback + 폭주 가중치 격리 |

---

## 12. 환경변수 (최소 SSOT — env 슬림화 방향)

```bash
# AI Native 최상위 토글
CRYPTO_AI_NATIVE_ENABLED=0           # default OFF, 검증 후 ON
CRYPTO_AI_NATIVE_MODE=local          # local / hybrid / cloud (향후)

# 모델 배치 (Phase별, 2026-05-24 벤치 후 확정)
CRYPTO_AINC_MODEL_SCENARIO=qwen2.5:7b          # IMP-201 시장 분석
CRYPTO_AINC_MODEL_REALTIME_A=qwen2.5:7b        # IMP-203 Dual A
CRYPTO_AINC_MODEL_REALTIME_B=llama3.1:8b       # IMP-203 Dual B (lineage 다양)
CRYPTO_AINC_MODEL_UNIVERSE=qwen2.5:7b          # IMP-204 universe
CRYPTO_AINC_MODEL_NIGHTLY=qwen2.5:14b          # IMP-205 nightly (swap)

# 안전 bound (sanity 검증용 hard cap만 — 정적이지만 죽지 않는 것)
CRYPTO_AINC_MAX_ADDON_QTY_MULT=2.0
CRYPTO_AINC_MAX_SL_PCT=0.05
CRYPTO_AINC_LLM_TIMEOUT_SEC=10
```

→ 기존 .env 50줄 토글 → AI Native 활성 시 5~10줄로 슬림.

---

## 13. 다음 단계 (Phase 1 작업 항목)

- [x] IMP-200 마스터 문서 작성 ← 본 문서
- [ ] IMP-201~207 개별 stub 문서
- [ ] REGISTRY.md Phase 7 신설
- [ ] engine/learn/ai_native/ 패키지 + schemas.py
- [ ] Ollama 모델 추가 pull (deepseek-r1:7b)
- [ ] Ollama 벤치 스크립트
- [ ] 스키마 단위테스트

---

> **본 문서가 Phase 7 SSOT.** 모든 하위 IMP는 본 문서의 원칙·아키텍처·스키마를 준수.
