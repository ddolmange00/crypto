# IMP-375 — 동적 LLM 매매 시나리오 마스터 카탈로그

> 작성: 2026-06-06 (주인님 /goal 지시 1단계 산출물).
> 목적: "포지션 보유 5초 fast-tier + 30분 deep + 이벤트 즉시 재분석 + 추세전환 단/장기 분류 + 지지선 역진입 + 스윙 분할 + 동적 hold/sl/tp"의
> **전체 시나리오 공간을 정밀 enumerate** → 각 시나리오를 "검증된 현재 코드 커버리지"로 태깅 → 갭 도출 → 엔진 설계 → phase 배정.
> 권위: 본 파일은 **설계 스펙(idea)**. 실행 추적 SSOT = `project_brain/state/backlog/AB-0020~`. active phase = `PHASE_STATUS.md`.
> 검증 원칙(0-A): 모든 커버리지 태그는 직독한 file:line 근거. 추정 금지.

---

## 0. 현재 시스템 검증 사실 (2026-06-06 직독)

| 항목 | 검증된 실제 상태 | 근거 |
|---|---|---|
| AI Native 가동 | **라이브(shadow 아님)**. `CRYPTO_AI_NATIVE_ENABLED=1`, `POSITION_MGR_HOOK=1`, **`DRY_RUN=0`**, `ASYNC_LLM_ENABLED=1` | `.env:328-330,457` |
| Provider 라우팅 | SCENARIO·POSITION_MANAGER → **Gemini**(gemini-2.5-flash-lite); realtime A/B·universe → **ollama qwen2.5:3b** | `.env:18-28` |
| LLM 포지션 관리 루프 | bot.py monitor loop(~30s) → `orchestrator.propose_position_action` → trigger scorer → LLM review → action_executor (async worker) | `bot.py:3647-3703`, `orchestrator.py:251` |
| position_monitor LLM 훅 | **stub(사문)** — 실제 context build·propose는 bot.py orchestrator | `position_monitor.py:182-200` |
| 시장 시나리오 분석 | `MarketScenarioAnalyzer` 백그라운드 worker, 기본 600s, TTL 10분, regime_metadata(changed/change_type) 산출 | `scenario_analyzer.py:37,344,366` |
| scenario force-refresh | **없음** — `get_current()` 조회전용, `refresh()`는 worker만. min-interval 60s 가드 | `scenario_analyzer.py:352-357,366-412` |
| key_levels(지지/저항) | `analyze_key_levels()` 완성된 순수함수(nearest_support/at_support/confluence_bonus) — **소비 엔진 0** | `engine/observe/analysis/key_levels.py:55-129` |
| LLM 액션 enum | HOLD/TIGHTEN_SL/TRAIL_LOOSE/TRAIL_TIGHT/ADD_PARTIAL/PARTIAL_EXIT/FULL_EXIT/EXTEND_HORIZON/DOWNGRADE_HORIZON/HEDGE_SMALL (10종, wired) | `action_executor.py:13-24` |
| 추세전환 단/장기 분류 | **완전 부재** (`trend_reversal`/`short_term`/`long_term` 0건) | grep 0 hits |

**결론:** 주인님 설계 골격(두뇌 루프)은 가동 중. 갭은 "정밀 동적 두뇌"로 가는 6개 축에 집중됨 (§3).

---

## 1. 시나리오 분류 체계 (6 축)

동적 매매에서 발생하는 상황을 6개 축으로 분해한다. 각 축의 cross-product가 "수십~수백 시나리오"를 만든다.

```
축 A. 두뇌 운영 (cadence/provider/trigger)   — 언제·무엇으로 생각하나
축 B. 진입 (entry)                          — regime × trend-state × setup × tier
축 C. 보유 중 동적 관리 (in-trade)           — hold/sl/tp 라인 이동
축 D. 추세전환 (trend reversal 단기/장기)     — 핵심 신규 축
축 E. 이벤트/뉴스 대응                        — 30분 주기 깨고 즉시 대응
축 F. 포트폴리오/리스크 메타                   — 다포지션·상관·heat
```

태그 범례: ✅ 존재(file:line) · 🟡 부분/observe/OFF · ❌ 없음(신규설계)

---

## 2. 시나리오 enumerate (커버리지 태깅)

### 축 A — 두뇌 운영 cadence/provider/trigger

| # | 시나리오 | 현재 커버리지 | 근거 / 갭 |
|---|---|---|---|
| A1 | 포지션 **무보유** 시 — 주기 시장 스캔(진입 탐색) | ✅ | bot.py scan loop |
| A2 | 포지션 **보유** 시 — 5초마다 가벼운(rate-limit free) 모델로 포지션 점검 | ❌ | 현재 ~30s monitor + trigger-driven; position manager=**Gemini**(하루 한도). 주인님 의도=보유 중엔 **무료 ollama 3b 5s fast-tier**, Gemini는 deep용 보존 → **G-CADENCE** |
| A3 | 30분 주기 deep 시장분석 (느린 정확 모델) | 🟡 | scenario worker 기본 **600s(10분)**, provider Gemini. 주기·역할 정렬 필요 → **G-CADENCE** |
| A4 | LLM 호출 트리거 점수제 (이벤트 합산 ≥60 시 호출) | ✅ | trigger_scorer.py (threshold 60, immediate 100) |
| A5 | 동일 포지션 LLM 쿨다운(30s) | ✅ | trigger_scorer cooldown |
| A6 | 비동기 LLM(빠른 SL/TP 집행이 LLM 대기에 안 막힘) | ✅ | IMP-330, bot.py:3666 |
| A7 | ollama 포화 시 호출 축소(SC n=1) | ✅ | IMP-370, `.env:338` |
| A8 | Gemini 일일 한도 소진 시 ollama fallback | 🟡 | provider 라우팅은 있으나 한도-소진 자동 강등 경로 미검증 → **G-CADENCE** |

### 축 B — 진입 (entry)

| # | 시나리오 | 현재 커버리지 | 근거 / 갭 |
|---|---|---|---|
| B1 | 상승추세 + 15m 눌림 reclaim → 롱 | ✅ | trend_pullback.py:74 |
| B2 | 하락추세 + 15m dead-cat 이탈 → 숏 | ✅ | breakdown_signal.py:51 |
| B3 | 1h/4h/1d 다층 추세 정렬 필터 | ✅ | trend_pullback.py:103-178 |
| B4 | 4-TF confluence 등급 부스트(1m/3m/5m/15m) | ✅ | multi_tf_confluence.py:103 |
| B5 | 고확신 스윙(4h+1h 정렬+RS+RVOL) | ✅ | mtf_confluence_swing.py:68 (IMP-275) |
| B6 | 피보 0.5~0.618 되돌림 진입(ADX≥25) | ✅ | fibonacci_pullback_signal.py |
| B7 | VWAP 돌파/거부 진입 | ✅ | vwap_reclaim_signal.py |
| B8 | Wyckoff Spring(swing_low 이탈→회복) | ✅ | wyckoff_spring_signal.py |
| B9 | Wyckoff UTAD(swing_high 이탈→회복) | ✅ | wyckoff_utad_signal.py |
| B10 | HTF 4h swing failure | ✅ | htf_swing_failure_signal.py |
| B11 | 청산 sweep 후 회복 진입 | ✅ | liquidation_recover.py |
| B12 | **하락추세인데 과대낙폭 + 주요 지지선 도달 → 역추세 롱** | ❌ | key_levels.py 함수만 존재, **소비 엔진 0** → **G-DIPBUY** |
| B13 | 스윙 **1차 진입**(정규 entry) | ✅ | trend_pullback/breakdown 정규 |
| B14 | 스윙 **2차 진입**(SL 후 동일방향 재신호) | 🟡 | al_brooks_second_entry_signal.py:59 — 1차/2차 SL·TP **차별화 없음** → **G-LADDER** |
| B15 | 피라미딩 불타기(R-milestone add-on) | 🟡 | IMP-088 코드완료 **default OFF** → **G-LADDER**(활성화) |
| B16 | 진입 시 trade_style(scalp/swing) 결정 | ✅ | trend_pullback.py:199-227 |
| B17 | fee 손익분기 게이트(음수기대 차단) | ✅ | IMP-220 ON |
| B18 | 저변동 압축 진입 차단(observe) | 🟡 | IMP-357 observe, 임계 표본대기 |
| B19 | 뉴스/이벤트 윈도우 진입 차단 | 🟡 | IMP-C3 코드완료 default OFF, WS guard IMP-226 ON |
| B20 | **지지선/저항선이 진입 confluence 점수에 반영** | ❌ | key_levels confluence_bonus 미연결 → **G-DIPBUY** 동반 |

### 축 C — 보유 중 동적 관리 (in-trade hold/sl/tp)

| # | 시나리오 | 현재 커버리지 | 근거 / 갭 |
|---|---|---|---|
| C1 | +1R 도달 → SL 본절(BE) 이동 | ✅ | breakeven_r.py:134 |
| C2 | BTC regime change → SL 빠른 타이트(ATR×0.8) | 🟡 | btc_fast_sl.py 일부 OFF |
| C3 | TP1 전 우호이동 → 결정론 이익 trail(ratchet) | ✅ | pre_tp_profit_trail.py:82 |
| C4 | MFE peak 후 되돌림 → SL을 locked-profit로 ratchet | 🟡 | pre_tp_giveback.py observe (IMP-359) |
| C5 | TP1 후 Chandelier trail | ✅ | chandelier_stop.py:103 |
| C6 | 강추세 winner → TP2 바깥 재앵커(ratchet-only) | ✅ | dynamic_tp_reanchor.py (IMP-301 ON) |
| C7 | exhaustion(추세죽음+되돌림) → TP 하향 조기익절 | 🟡 | tp_downward.py observe, 임계 표본대기 |
| C8 | TP1 부분익절 + SL→BE 원자영속 | ✅ | position_monitor.py:726, IMP-367 |
| C9 | scalp→swing 승격(추세 flip 시) | ✅ | style_manager.py:99, IMP-227 ON |
| C10 | 승격 시 scalp TP1 이익 보존 | 🟡 | IMP-366 observe |
| C11 | 시간스탑(scalp 60m/swing 1440m) | ✅ | triple_barrier.py:177 |
| C12 | RUNNER 입증 시 시간제한 적응 연장 | ✅ | adaptive_time_stop.py:101 |
| C13 | LLM 동적 TIGHTEN_SL/TRAIL/PARTIAL/EXTEND/DOWNGRADE | ✅ | action_executor 10종, no-retreat guard |
| C14 | SL no-retreat 락(보호방향만) | ✅ | IMP-345 ON |
| C15 | **시장상황(거래량/OI/청산/장세)별 TP·SL 동적 조정의 LLM 입력화** | ✅ | propose_position_action(atr/oi/rsi/obi/liq/signal score) → LLM |
| C16 | **단기추세전환 감지 → 보유 scalp "주의"(SL타이트/부분청산/hold)** | ❌ | 추세전환 분류 부재로 직접 트리거 없음 → **G-REVERSAL** |
| C17 | 동적 TP **하향** 경로 | 🟡 | tp_downward.py 존재 observe (enforce 표본대기) |

### 축 D — 추세전환 (trend reversal, 단기/장기) ★핵심 신규

| # | 시나리오 | 현재 커버리지 | 근거 / 갭 |
|---|---|---|---|
| D1 | **단기 추세전환**(5m/15m 구조 변화: HH/HL→LH/LL, EMA cross, momentum div) 감지 | ❌ | **G-REVERSAL** |
| D2 | **장기 추세전환 신호**(1h/4h/1d 구조 변화, HTF EMA cross, 주요 레벨 break) 감지 | ❌ | **G-REVERSAL** |
| D3 | 단기 vs 장기 **분류**(어느 TF에서 발생한 전환인가) | ❌ | scenario_analyzer regime_metadata는 regime-level만(change_type), TF-분류 없음 → **G-REVERSAL** |
| D4 | 단기전환 + 보유 **scalp** → 주의(빠른 BE/부분청산/trail tight) | ❌ | **G-REVERSAL** → C16 |
| D5 | 단기전환 + 보유 **swing** → 무시 or 소폭(노이즈) | ❌ | **G-REVERSAL** |
| D6 | 장기전환 + 보유 포지션 **역방향** → 강한 방어(FULL/PARTIAL EXIT 우선검토) | ❌ | **G-REVERSAL** |
| D7 | 장기전환 + 신규 진입 **방향 전환**(추세추종 재정렬) | ❌ | **G-REVERSAL** + scenario regime |
| D8 | 전환 확정 전 "전환 경고"(early warning) vs 확정 구분 | ❌ | **G-REVERSAL**(confidence 단계화) |
| D9 | 전환 감지 → trigger 이벤트로 LLM review 우선 호출 | ❌ | event_collector에 `trend_reversal_*` 이벤트 추가 → **G-REVERSAL** wiring |

### 축 E — 이벤트/뉴스 대응 (30분 깨고 즉시)

| # | 시나리오 | 현재 커버리지 | 근거 / 갭 |
|---|---|---|---|
| E1 | ATR/volume/OI spike(z≥1.5) 감지 | ✅ | event_collector.py:41-52 |
| E2 | 대형 청산($500K+) 감지 | ✅ | event_collector.py:63 |
| E3 | FOMC ±30분 윈도우 | ✅ | event_collector fomc_close |
| E4 | BTC 도미넌스 flip | ✅ | event_collector btc_dom_flip |
| E5 | spike/이벤트 → **포지션 LLM** 호출(트리거 점수) | ✅ | trigger_scorer immediate=100 |
| E6 | spike/이벤트 → **시장 시나리오 즉시 재분석(force-refresh)** | ❌ | get_current() 캐시만, refresh는 worker만 → **G-FORCEREFRESH** |
| E7 | 뉴스(hack/delist/halt/regulation/approval) 발생 → 즉시 대응 | 🟡 | IMP-C3 News Gate 코드완료 **default OFF**, 진입차단 전용(보유대응 미연결) → **G-FORCEREFRESH** + 뉴스 트리거 |
| E8 | 이벤트 후 추세전환 체크로 자동 진입 | ❌ | D축 + E6 결합 → **G-REVERSAL**+**G-FORCEREFRESH** |
| E9 | 급변 빈발 시 force-refresh 폭주 방지(min-interval/cooldown) | 🟡 | scenario min-refresh 60s 가드 재사용 → **G-FORCEREFRESH** |

### 축 F — 포트폴리오/리스크 메타

| # | 시나리오 | 현재 커버리지 | 근거 |
|---|---|---|---|
| F1 | 동일 symbol 중복 포지션 차단 | ✅ | duplicate_position_guard (IMP-B) |
| F2 | 고상관(ρ≥0.8) 동시 방향 차단 | ✅ | correlation_guard (Phase D) |
| F3 | portfolio heat 전포지션 cap | ✅ | IMP-364 ON |
| F4 | 동시 진입 cap / 단일 symbol 비중 cap | ✅ | universe config |
| F5 | 일일 손실한도 + 연속손실(디스크 영속) | ✅ | IMP-365 ON |
| F6 | 킬스위치 fail-closed | ✅ | IMP-361 ON |
| F7 | 장기 추세전환 시 **포트폴리오 전체 노출 축소** | ❌ | **G-REVERSAL** D6 확장(향후) |

---

## 3. 갭 종합 → 신규 작업 (우선순위: safety > revenue > quality)

| 갭 ID | 제목 | 커버 시나리오 | impact | 신규/보강 | phase 제안 | AB |
|---|---|---|---|---|---|---|
| **G-REVERSAL** | 추세전환 단/장기 분류 엔진 + scalp 방어 | D1-D9, C16, E8, F7 | revenue★(keystone) | 신규 | Phase 3 | AB-0020 |
| **G-FORCEREFRESH** | 이벤트 → 시장 시나리오 즉시 재분석 배선 + 뉴스 트리거 | E6-E9, A8 | revenue | 배선 | Phase 3 | AB-0021 |
| **G-CADENCE** | 보유 중 5초 fast-tier(무료 ollama) + 30분 deep + provider 역할정렬 | A2,A3,A8 | revenue/cost | 보강 | Phase 3 | AB-0022 |
| **G-DIPBUY** | 지지선 역추세 dip-buy 롱 엔진(key_levels consume) + confluence 연결 | B12,B20 | revenue | 신규 | Phase 3→4검증 | AB-0023 |
| **G-LADDER** | 스윙 1차/2차 분할진입 차별화 + 피라미딩 활성화 | B14,B15 | revenue | 보강/활성화 | Phase 3 | AB-0024 |

### 구현 순서 (의존성 기반)
1. **G-REVERSAL** (keystone — D·E·C16·F7 전부 여기 의존). 순수 분류기 먼저(테스트 가능·무위험) → Codex quant → 트리거 wiring(observe).
2. **G-FORCEREFRESH** (E8이 G-REVERSAL 결과를 즉시 재평가에 쓰려면 필요). 배선.
3. **G-CADENCE** (보유 중 저비용 고빈도 점검 — fast-tier가 G-REVERSAL을 5초마다 돌릴 수 있게).
4. **G-DIPBUY** (독립 엔진 — 병렬 가능).
5. **G-LADDER** (활성화 중심 — 표본 관측 동반).

---

## 4. 갭별 엔진 설계 (요지 — 상세는 각 AB)

### G-REVERSAL — `engine/observe/analysis/trend_reversal.py` (신규 순수 모듈)
- **입력**: candles_5m/15m/1h/4h/1d (보유분), 현재가, (선택)ATR.
- **산출**: `TrendReversalReport(kind, direction, horizon, confidence, evidence)`:
  - `kind`: NONE / EARLY_WARNING / CONFIRMED
  - `horizon`: SHORT_TERM(5m·15m 구조) / LONG_TERM(1h·4h·1d 구조)
  - `direction`: BULLISH_FLIP / BEARISH_FLIP
  - `confidence`: 0~1 (TF 동의 수·강도 기반)
  - `evidence`: HH/HL→LH/LL 깨짐, EMA(9/21·20/50) cross, momentum divergence, 주요 key_level break.
- **판정 로직(결정론)**: 각 TF에서 swing 구조(higher-high/higher-low 체인) 산출 → 깨짐 감지. short=5m/15m 합의, long=1h/4h/1d 합의. EMA cross + RSI/MACD divergence 가중. **lookahead 금지**(현재 봉 종가까지만).
- **무위험성**: 순수함수, 부작용 0, risk-path 미접촉 → 단독 빌드·테스트·Codex quant 후 wiring.

### G-REVERSAL wiring (observe 우선)
- `event_collector`에 트리거 이벤트 추가: `trend_reversal_short`, `trend_reversal_long`(가중치는 trigger_weights로 LLM/scenario가 조정).
- 보유 scalp + short reversal → trigger 점수↑ → LLM review 우선 호출(주인님 "단타 주의"). 결정론 액션 강제 아님(LLM 제안 + safety clamp).
- observe 모드: 초기엔 `trend_reversal` 이벤트를 journal에만 기록 → 분포 관측 후 trigger 가중 enforce.

### G-FORCEREFRESH — scenario_analyzer + orchestrator
- `MarketScenarioAnalyzer`에 `request_refresh(reason, quant_inputs)` 추가: min-interval(60s) 존중하되 worker 주기와 무관하게 즉시 refresh 1회. 동시성은 기존 `_refresh_lock` 재사용.
- orchestrator/bot.py: immediate 트리거(score≥100) 또는 뉴스 이벤트 발생 시 `request_refresh` 호출 → 다음 포지션 review가 fresh 시나리오 사용.
- 뉴스: IMP-C3 News Gate 결과를 트리거 이벤트로 연결(보유 대응까지). default 활성화는 관측 후.

### G-CADENCE — bot.py monitor + llm_client provider
- 보유 포지션 존재 시 **fast-tier 루프**: 5초 주기, `ModelRole.POSITION_MANAGER`를 **ollama 3b(무료·rate-limit free)** 로, deep scenario(30분)는 Gemini/정확 ollama 유지. env로 fast-tier 주기·모델 분리.
- Gemini 일일 한도 근접 시 자동 ollama 강등(provider 라우팅 fallback 명시).
- ⚠️ 5초 고빈도는 LLM 매틱 호출이 아니라 **결정론 trigger-score 점검을 5초로, LLM 호출은 트리거 충족 시만**(비용/포화 안전). 주인님 "5초마다 호출"의 안전 구현.

### G-DIPBUY — `engine/decide/signal/support_dip_long_signal.py` (신규 엔진)
- `analyze_key_levels` 소비 + 하락추세 + 과대낙폭(RSI 과매도/ATR 확장) + `at_support`(주요 강도 4~5 레벨) + 반전캔들(reversal_candle.py) → 역추세 롱(보수 사이즈·타이트 SL=지지선 하단).
- trade_style=scalp 고정(역추세=고위험) + key_level confluence_bonus 진입 점수 반영.

### G-LADDER — al_brooks_second_entry + pyramiding 활성화
- 1차/2차 SL·TP 차별화: 2차는 1차 실패맥락(강한 역봉 등) 반영해 SL 조정·사이즈 축소. IMP-088 피라미딩 default OFF→관측 활성화(한 번에 하나).

---

## 5. 검증 게이트 (CLAUDE.md §0-G / codex_delegation §3·§6)
- G-REVERSAL: 분류 로직=퀀트·lookahead 위험 → **Codex /codex-quant** 필수. 학습/관리 의사결정 영향 → safety도.
- G-FORCEREFRESH·G-CADENCE: LLM 호출경로·provider → **Codex /codex-review**.
- G-DIPBUY: 신규 진입엔진(역추세=고위험) → **/codex-quant + /codex-safety**. 백테=고TF만, 분/스캘프는 testnet 관측.
- G-LADDER: position_sizing·portfolio → **codex_required**.
- 공통: 회귀 `pytest tests/ -q` 0 fail, observe→enforce 2단, rollback flag.
</content>
</invoke>
