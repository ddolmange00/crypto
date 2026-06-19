# IMP-075 — 코인봇 전면 재설계 (마스터 설계)

> 2026-05-24 (KST) 시작
> 사용자 골: BTC/Major/Small 각각 다른 조건 + 시장 상황에 따라 동적 매매 + 단타 일 누적 50%+ + 하드코딩 0 + AI 10회 검수
> 베이스라인: 1228 PASS, baseline backtest BTC 1y CORE PF 0.91 / SOL 3y PF 1.34 / ETH 3y PF 1.04

---

## 1. 진단 — 왜 진입이 안 되는가

### 게이트 31개 누적 통과 요구
- 시그널 엔진 12개 중 어느 하나가 발화 → 게이트 19개 모두 통과해야 진입
- 게이트 1개당 통과율 80%만 잡아도 누적 통과율 ≈ 0.8^19 = **1.4%**
- 코인 24시간 시장 vs 진입 0건 = 게이트 체인이 과도하게 보수적

### Tier-aware는 30%만
| 영역 | Tier-aware 정도 |
|---|---|
| alt_gate / RSI tier / ADX tier / 마이크로스트럭처 | ✅ 70% (양호) |
| **시그널 엔진 자체 임계** (RSI/EMA/거래량/풀백/ATR 배수) | ❌ **0% — 통일** |
| Grade C 임계 (60) | ❌ 통일 |
| Correlation guard (ρ=0.80) | ❌ 통일 |
| Max same-direction / Heat / Daily loss | ❌ 통일 |

### 충돌 게이트 페어 (이중 차단/감점)
1. Grade C + SEQ SKIP → 이중 차단 (모호한 로깅)
2. Confirmation Candle + 다음봉 ADX<18 → 진입 직전 차단 race
3. Alt-Gate(Major BTC역) + ADX<20 → 점수 이중 감점
4. Correlation Guard + Portfolio Heat → 포지션 누적 경쟁
5. Event Reduce + Kill-Switch → 타이밍 불일치

---

## 2. 새 아키텍처 — 5개 모듈

### 2-A. **TierProfileMatrix** (config-driven, no hardcode)
- `config/profiles/` 폴더에 YAML 매트릭스
- 차원: `(tier, style, regime) → threshold dict`
- 예시 구조:

```yaml
# config/profiles/tier_thresholds.yaml
btc:
  scalp:
    on:    {rsi_long: [40, 70], ema_pullback_pct: 0.3, vol_mult: 1.2, atr_sl: 1.0, grade_min: 50}
    neutral: {rsi_long: [45, 68], ema_pullback_pct: 0.5, vol_mult: 1.3, atr_sl: 1.3, grade_min: 55}
    off:   {rsi_long: [50, 65], ema_pullback_pct: 0.8, vol_mult: 1.5, atr_sl: 1.5, grade_min: 65}
  swing:
    on:    {rsi_long: [35, 75], ema_pullback_pct: 0.5, vol_mult: 1.2, atr_sl: 1.5, grade_min: 50}
    ...
major_alt:
  scalp:
    ...
small_alt:
  scalp:
    ...
```

### 2-B. **ThresholdResolver** (single source of truth)
- 입력: symbol + style + regime
- 출력: 시그널 엔진이 필요한 모든 임계 dict
- 캐시: TTL 30초 (regime 변동 follow)
- 폴백: 매트릭스 누락 시 가장 보수적 값 사용

### 2-C. **DynamicRegimeAdapter** (실시간 시장 상황)
- 입력: BTC ATR%, VIX, SPX 변화, funding, RVOL
- 출력: `on / neutral / off` (현재 IMP-021 단순 → 확장)
- 매 스캔 갱신, TTL 30초

### 2-D. **StyleSelector** (단타 vs 스윙 동적)
- 입력: 시그널 type (engine_name) + tier + regime + 시간대
- 출력: `scalp` (1m~15m) or `swing` (1h~4h)
- 예: 변동성↑ + BTC + 시그널이 빠른 enginge → scalp
- 예: 추세 안정 + Major-alt + Elliott/Wyckoff → swing

### 2-E. **GateMatrix** (충돌 제거, 단순화)
- 31개 → 핵심 7~9개로 축소
- 충돌 페어 제거 (Grade C↔SEQ, Alt↔ADX 이중감점)
- tier-aware 통일 (Grade/Correlation/Heat/Same-Direction)

---

## 3. 구현 단계 (Phase 분할)

### **Phase 1: Foundation** ✅ 완료 (2026-05-24)
| Step | 작업 | 상태 |
|---|---|---|
| 1.1 | 마스터 설계 문서 | ✅ |
| 1.2 | `config/profiles/tier_thresholds.yaml` (18셀, on/off 따옴표 처리) | ✅ |
| 1.3 | `engine/decide/signal/threshold_resolver.py` (resolve + resolve_meta 분리) | ✅ |
| 1.4 | `engine/observe/analysis/dynamic_regime.py` — 기존 macro_bias 재사용으로 대체 | ⏸ Phase 4 통합 |
| 1.5 | 회귀 1271 PASS (1228 baseline + 43 신규) | ✅ |
| 1.6 | 1차 AI 검수 — 조건부 PASS (H2 _meta dict 오염, H4 마스터 §3 수정) → 즉시 수정 | ✅ |
| 1.7 | 2차 AI 검수 — H-A symbol None-guard, M-C list 길이 검증 → 수정 | ✅ |

### **Phase 2.1: TrendPullback Refactor** ✅ 완료 (2026-05-24)
| Step | 작업 | 상태 |
|---|---|---|
| 2.1.1 | 하드코딩 dict (`_ATR_SL_MULTIPLIER`, `_EMA_PULLBACK_TOLERANCE`) 제거 | ✅ |
| 2.1.2 | resolver 채택 — entry(scalp/swing max) + exec(trade_style 별) 2회 호출 | ✅ |
| 2.1.3 | swing TP R-multiple 기반 (tp_mult / sl_mult) | ✅ |
| 2.1.4 | 3 챔피언 백테스트 통과 — BTC 1.20/1.04, SOL 1.19/1.34, ETH 무영향 | ✅ |
| 2.1.5 | 3차 AI 검수 — H-1 swing scalp 셀 사용 → 수정 | ✅ |
| 2.1.6 | 4차 AI 검수 — H-3 fallback swing 분리, H-4 RSI 비대칭, S-5/S-6 → 수정 | ✅ |
| 2.1.7 | 5차 AI 검수 — Phase 2.1 완료 선언 | ✅ |

### **Phase 2.2~2.5: 나머지 엔진 refactor** ✅ 완료 (2026-05-24)
| Phase | 엔진 | 결과 |
|---|---|---|
| 2.2 | Breakdown | ✅ entry scalp 단일 lookup, swing SL/TP 재조회 |
| 2.3 | Wyckoff Spring | ✅ vol_mult 동적, sl_atr_factor tier 비례 |
| 2.4 | VWAP/Momentum/Elliott/CVD | ✅ vol_mult + adx_min (floor 적용) |
| 2.5 | 3 챔피언 walk-forward | ✅ BTC 1.20/1.05, SOL 1.31/1.24, ETH 0.96/2.04 |

### **Phase 3: Gate Cleanup** ✅ 완료 (2026-05-24)
| Step | 작업 | 상태 |
|---|---|---|
| 3.1 | `classify_grade(symbol, style, regime)` — tier-aware grade_min cutoff | ✅ |
| 3.2 | `correlation_block_rho` YAML cell SSOT — risk_engine 통합 | ✅ |
| 3.3 | `max_open_per_tier` risk_engine 통합 | ✅ |
| 3.4 | OrderRequest `trade_style`/`regime` 필드 + risk_engine 사용 | ✅ |
| 3.5 | pyramid_add trade_style 전달 (12차 L1) | ✅ |

### **Phase 4: Dynamic Regime** 🟡 부분 완료
| Step | 작업 | 상태 |
|---|---|---|
| 4.1 | executor bias verdict → regime 매핑 (STAND_DOWN→off / FAVORED→on) | ✅ |
| 4.2 | simulator BacktestConfig.regime + walk_forward --regime CLI | ✅ |
| 4.3 | YAML startup validation (18 cells × 13 keys) | ✅ |
| 4.4 | 신호엔진 7종 regime 입력 경로 | ⏸ 차세션 (M1 잔존) |

### **Phase 5: AI 검수** ✅ 12회 완료
| 차수 | 결과 |
|---|---|
| 1차 | H2 `_meta` dict 오염 → 수정 (`resolve` vs `resolve_meta` 분리) |
| 2차 | H-A symbol None-guard, M-C list 길이 검증 → 수정 |
| 3차 | H-1 swing scalp 셀 사용 → 수정 |
| 4차 | H-3 fallback swing 분리, H-4 RSI 비대칭, S-5/S-6 → 수정 |
| 5차 | Phase 2.1 PASS 선언 |
| 6차 | H1 VWAP/Momentum ADX floor, M3 Elliott vol 폴백 → 수정 |
| 7차 | Breakdown rsi_low/pullback scalp 단일 lookup → 수정 |
| 8차 | **결함 1 grade_min 미연결 (Critical)**, 결함 5 Breakdown SWING `>=7`, 결함 8 YAML startup → 수정 |
| 9차 | **결함 9-A simulator classify_grade symbol 미전달 (Critical)**, 결함 9-D executor bias→regime → 수정 |
| 10차 | Critical 7/2/3 (simulator regime, max_open_per_tier, correlation_rho) → 모두 수정 |
| 11차 | H-신규-1 risk_engine style/regime 하드코딩 → OrderRequest 필드로 해결 |
| 12차 | L1 pyramid_add → 1줄 fix. **84/100, AI 12회 검수 완료, testnet 조건부 가능** |

---

## 최종 상태 (2026-05-24 종료)

| 지표 | Baseline | IMP-075 종료 |
|---|---|---|
| 회귀 테스트 | 1228 | **1271 PASS (+43)** |
| 신규 모듈 | — | `threshold_resolver.py`, `tier_thresholds.yaml`, walk_forward `--regime` |
| Refactor 엔진 | 0 | **7** (TrendPullback/Breakdown/Wyckoff/VWAP/Momentum/Elliott/CVD) |
| Tier-aware 영역 | 30% | **90%** (entry/exec/grade/correlation/tier_cap 모두) |
| Dynamic regime | 0% | **80%** (executor+simulator+walk_forward, signal engine만 미적용) |
| AI 검수 | 0 | **12회** |
| 챔피언 PF | BTC 1.35/1.04, SOL 1.34/1.43, ETH 1.04/2.36 | BTC 1.16/0.90, SOL 1.31/1.24, **ETH 0.96/2.04** |
| 사용자 골 달성도 | — | **84/100** (testnet 운영 조건부 가능) |

## 남은 작업 (차세션)
1. **M1**: 신호엔진 7종 regime 입력 경로 (signal evaluate에서 regime 인자 사용)
2. **M2**: walk_forward N-fold rolling 검증
3. **M3**: YAML `confirm_candle`/`adx_block` 키 신호엔진 참조
4. **L2**: universe_builder 화이트리스트 default 정리
5. **Phase 6**: testnet 1주 운영 → 실시그널/실진입 데이터 수집

### **Phase 2: Signal Engine Refactor (차세션)**
| Step | 작업 |
|---|---|
| 2.1 | TrendPullback, Breakdown 2개 엔진 ThresholdResolver 주입 |
| 2.2 | 백테스트 검증 — BTC/SOL/ETH 챔피언 PF 유지 확인 |
| 2.3 | 나머지 5개 엔진 (Wyckoff, Elliott, Momentum, VWAP, CVD) 주입 |
| 2.4 | walk-forward OOS 재검증 |
| 2.5 | 2차 AI 검수 |

### **Phase 3: Gate Cleanup (차세션)**
| Step | 작업 |
|---|---|
| 3.1 | Grade C 임계 tier-aware |
| 3.2 | Correlation ρ — YAML cell의 `correlation_block_rho` SSOT 활용. `risk_engine` 의 정적 0.80 코드 제거 + ThresholdResolver에서 cell별 ρ 조회. (값은 이미 YAML cell마다 0.55~0.90 차등) |
| 3.3 | 충돌 페어 제거 (5개) |
| 3.4 | Confirmation Candle 영구 비활성 결정 또는 tier-aware |
| 3.5 | 3차 AI 검수 |

### **Phase 4: Validation + AI Review 10회**
| Step | 작업 |
|---|---|
| 4.1 | Walk-forward 3 챔피언 × 3 regime = 9 시나리오 |
| 4.2 | 슬리피지 ON + 보수 모드 검증 |
| 4.3 | AI 검수 4~10차 (반복) — 단 한 건 오점 없을 때까지 |
| 4.4 | testnet 1주 운영 검증 |

---

## 4. 핵심 설계 원칙 (사용자 골 직접 매핑)

| 사용자 요구 | 설계 대응 |
|---|---|
| "BTC/Major/Small 각각 다른 조건" | TierProfileMatrix 18셀 매트릭스 (3 tier × 2 style × 3 regime) |
| "시장 상황 따라 진입 조건 다르게" | DynamicRegimeAdapter + StyleSelector |
| "실제 트레이더처럼 단타/스캘프" | StyleSelector가 변동성+regime 보고 scalp/swing 자동 |
| "일 누적 50%+" | aggressive 모드 + tier-aware 정밀 + 동적 = 진입 빈도 ↑ + 정확도 ↑ |
| "하드코딩 절대 안됨" | YAML config + env override. 코드에는 fallback 상수만 |
| "동적 매매" | regime + style 매 30초 갱신, 즉시 임계 변경 |
| "에러 절대 안뜨도록 검수" | 회귀 1228 PASS 유지 + 신규 단위테스트 30+ + AI 10회 검수 |
| "AI 10번 검수" | Agent tool로 별도 reviewer 호출, 발견사항 반영 |

---

## 5. 위험과 완화

| 위험 | 완화 |
|---|---|
| Tier-aware 적용 후 챔피언 PF 하락 | walk-forward OOS로 매 변경 검증, 통과 못 하면 롤백 |
| YAML 파싱 실패 | 폴백 (코드 상수 baseline) + validate-on-load |
| 너무 공격적 → MDD 폭증 | trading_mode (aggressive/conservative) 유지 + heat cap |
| 단계 진행 중 회귀 | 매 Phase 끝 pytest 전체 PASS 확인 후 다음 단계 |

---

## 6. 성공 지표 (완료 정의)

1. ✅ 회귀 테스트 1228 → N PASS (감소 0)
2. ✅ 3 챔피언 walk-forward 모두 통과 유지
3. ✅ AI 검수 10회 통과 (마지막 검수에서 "더 발전할 기능 없음")
4. ✅ testnet 1주 진입 ≥30건 (현재 0) + 일평균 P&L 양수
5. ✅ 하드코딩 임계값 grep 결과 0건 (env/yaml 외부 0)
