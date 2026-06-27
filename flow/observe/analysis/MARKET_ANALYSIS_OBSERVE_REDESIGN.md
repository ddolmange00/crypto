# 시장분석(Observe) A→A' 재설계 — 이론 종합 SSOT

> 작성 2026-06-19. **목적 = 5컴포넌트 중 ①시장분석(Observe 계층)을 A에서 A'으로 업그레이드하는 완전 설계.**
> 대표님 지시(2026-06-19): "이론적으로 좋다고 판명난 것들을 완벽하게 구현 — 데이터로 만드는 게 아니라
> **이론적 수치**로 일단 구현. 기존 계획문서의 좋은 개념 + 실제 전문가 이론 싹 종합해서 하나로,
> 빠진 개념·논리·알고리즘 보완해서 디테일까지 싹 다 잡으면서 완성."
> 전제: 7계층 뼈대 정리 완료([[ARCHITECTURE_MAP_2026-06-17]]), 봇 OFF(06-17 fresh start).
>
> **권위**: 본 문서 = Observe 컴포넌트 업그레이드 설계 SSOT. 상위 = [[UPGRADE_MASTER_PLAN]](순서)·
> PHASE_STATUS(활성). 재사용 설계 = CONFLUENCE_ZONE_DESIGN·TF_STYLE_SR·SYSTEM_DIAGNOSIS·BLUEPRINT.
> 연구 근거 = 4-패널(퀀트/시장구조/차트-MTF/내부종합) 2026-06-19 세션, 인용 §8.

---

## 0. 한 줄 요약

> **A의 결함은 "무엇을 계산하느냐"가 아니라 "어떻게 합치느냐"다.**
> Observe는 좋은 raw 신호를 많이 계산하지만 **수동 가산상수 + argmax + 단순 confluence 카운트 +
> 단순 strength-합 conviction**으로 *틀리게* 합쳐서, 상관된 신호를 이중카운트하고 합의를 버린다(측정된 conviction AUC≈0.49 = 동전던지기).
> A'은 raw 신호 계산은 유지·활성화하되, **결합 아키텍처를 이론 기반(정규화 → ~6 직교 소스 그룹 → 그룹내 denoise / 그룹간 등가중 → √effective-breadth × shrunk-IC 스케일)으로 교체**한다.
> 네 연구 패널이 **모두 같은 수학적 척도** `BR_eff = N/(1+(N−1)ρ̄)` 로 수렴 — 이것이 A'의 척추다.

---

## 1. A의 4대 결합 결함 (실코드 file:line)

| # | 결함 | 실코드 | 이론적 진단 |
|---|---|---|---|
| D1 | **수동 가산상수** — `multi_tf×12`, `vwap±15`, `orderbook±12` 같은 임의 스케일을 raw 합산 | `engine/observe/analysis/confluence.py:119-247`(라이브, 507줄) | 호환 안 되는 스케일을 더하면 *가장 큰 숫자 신호가 예측력 무관하게 지배*. 정규화 부재 |
| D2 | **상관 신호 이중카운트** — multi-TF 추세 신호 여러 개가 겹침(ρ̄≈0.8) | confluence.py 가산 + multi_tf +30 boost | 중요한 건 신호 *개수*가 아니라 *effective breadth*. 3개(ρ̄0.8)→BR_eff 1.25 = 사실상 1개를 3번 셈 |
| D3 | **argmax 단일엔진 선택** — 최고점 엔진 1개만 채택, 합의 폐기 | `bot_app/scan.py:677` | √BR_eff 가 보상하는 *교차소스 합의*를 정확히 버림 |
| D4 | **strength-합 conviction** — 동조 신호 강도 단순합 + same-TF decay | `engine/decide/signal/engine_profile.py:1091-1108`(`compute_conviction`) | IC·직교성·breadth 보정 다 없음 → 가장 큰 상관 클러스터에 지배 → net-R 무변별(AUC 0.49, [[project_conviction_uninformative]]) |

**왜 이게 근본인가**: 과거 −18.5R 의 근본은 끝물 FOMO 진입([[project_low_freq_root_cause]])이지만, *그 진입을 걸러낼 confluence/conviction 신호가 무변별*이라 selectivity 가 작동 못 했다. 결합을 고치면 selectivity 가 산다.

---

## 2. A' 아키텍처 — 통합 시장상태 벡터(Market State Vector)

### 2.1 핵심 구조 — 하드–소프트–하드 안에서 소프트층을 직교화

기존 [[TARGET_ARCHITECTURE]] 의 샌드위치(`:11-33`)는 유지. A'은 **중간 소프트 품질층의 *내부 결합*만 재설계**한다.

```
🔒 Tradeability HARD  (FOMC/session/stand_down/vol-of-vol)        ← 변경 없음
   │
   ▼  ┌─────────────────────────── A' OBSERVE 재설계 범위 ───────────────────────────┐
   │  │  raw 신호 (이미 계산됨 + 활성화)                                              │
   │  │      → 정규화(winsor ±3σ → z-score/rank)                                      │
   │  │      → 6 직교 정보소스 그룹 배정 (G1..G6)                                     │
   │  │      → 그룹内 denoise (IC-weight, prior=1/N)                                  │
   │  │      → 그룹間 등가중 합성 → Score (sign=방향, |·|=강도)                       │
   │  │      → conviction = |Score|·√BR_eff·shrunk_IC                                 │
   │  │      ─────────                                                                │
   │  │  WHERE: zone-strength(승법 anchor × 가법 modifier) + family-confluence √N_eff │
   │  └──────────────────────────────────────────────────────────────────────────────┘
   │
🎚️ SOFT 품질  (EQS·expected_net_R·regime gate·approach, 전부 소프트 — 방향 veto 아님)
   ▼
🔒 Order HARD  (kill/risk/dup/실거래차단)                          ← 변경 없음
```

### 2.2 6 직교 정보소스 (Market State Vector 의 축)

퀀트·시장구조 패널 합의: 신호를 *경제적으로 독립인* ~6 버킷으로 묶어 **그룹内 평균(denoise) → 그룹間 합성(diversify)**.
이것이 D2(이중카운트)의 직접 해법 — 모든 상관 추세-TF가 **G1 한 점수로 collapse**되어 더는 3번 못 셈.

| 그룹 | 측정 차원 | 현재 신호(실코드) | 상태 |
|---|---|---|---|
| **G1 Price/Trend** | 가격 구조·추세 | multi_tf trend(전 TF), EMA pullback, supertrend, breakdown, MSS | 라이브(confluence.py) |
| **G2 Momentum/MeanRev** | 모멘텀·과매수/매도 | RSI, Stoch, BB extension, reversal-candle | 라이브 |
| **G3 Volume/Flow** | 매수/매도 압력 | VWAP, taker flow, **perp CVD**(+spot CVD=빈칸), OFI, OBI/microprice(빈칸) | 부분 |
| **G4 Positioning/Derivs** | 포지셔닝·레버리지 | funding, OI change, LSR(crowd+top), liquidations(heuristic) | 부분 |
| **G5 Options** | 옵션 자석 | max-pain pin, gamma, put/call · **GEX(딜러 감마, MI-013 후보)** | 부분 |
| **G6 Macro/Cross-asset** | 거시·BTC beta | NDX/SPX/VIX/DXY, **BTC multi-TF anchor**(btc_multitf_state 계산만) | designed-unwired |

> ⚠️ **시장구조 패널 collinearity 경고(중요)**: G3 안의 OFI·microprice·OBI·liq-sweep 은 **상호 고상관 단기 book-pressure** → 순진 합산하면 같은 압력을 3중카운트. *그룹内 denoise* 가 이걸 자동 처리.
> 그리고 **G5/G6(레짐·BTC)는 가법 신호가 아니라 *조건/게이트* 층** — 나머지를 *가중*하지 더하지 않는다(아래 §3.5).

---

## 3. 결합 수학 (이론 기반, 즉시 구현 가능)

> 전 단계 default 값 = **문헌 prior**(추측 아님, 0-A 충족 — [[feedback_0a_research_consensus_not_guess]]).
> emit-raw → forward-IC 측정 → IC>0 만 가중 → IC≤0 가지치기 순으로 보정(절대 in-sample 동결 금지).

### 3.1 정규화 (D1 해법)

```
1. winsorize 각 raw 신호 @ ±3σ  (rolling window W=120 bar)     # 이상치 클립 (청산 wick 1개가 지배 못 하게)
2. 정규화:  smooth 신호 → z = (x−μ)/σ  (W=120)
            tail-heavy 신호(funding/liq spike) → rank/quantile 정규화 (이상치 면역)
```

근거: FactSet(±4σ×3pass), 정규화 부재가 "가장 큰 raw 숫자 승리" 병리의 원인(§8 퀀트).

### 3.2 그룹内 denoise

```
S_g = Σ_i (w_i · z_i) / Σ_i w_i        # 그룹 g 내 신호 i
      w_i = shrunk_IC_i,  측정 전 prior IC₀=0.03 (전 신호 동일) → 1/N 등가중
```
상관 추세-TF들이 **하나의 robust G1 점수**로 평균(denoise, 이중카운트 아님). 순진 Gram-Schmidt 직교화는 *금지*(IC 떨어뜨림 — 상관 신호는 참신호+독립노이즈 공유라 평균이 denoise).

### 3.3 그룹間 합성

```
Score = Σ_g (W_g · S_g) / Σ_g W_g       # 그룹 점수는 ~직교 → 등가중이 near-optimal
        W_g = 그룹 prior 가중 (default 전부 동일 = 1/G)
방향 = sign(Score)
```
근거: DeMiguel-Garlappi-Uppal(2009) — 14 최적화모델 × 7 데이터셋 중 *어느 것도* 1/N 을 OOS 에서 못 이김(25자산에 ~3000개월 필요). 크립토(짧은 이력·레짐변동·fat-tail)는 추정오차가 더 나쁨 → **그룹内 등가중 + shrunk-IC 그룹間이 어떤 ML combiner 보다 robust**.

### 3.4 conviction (D4 해법 — AUC 0.49 치료)

```
Conviction = |Score| · √BR_eff · mean_shrunk_IC(firing signals)

  BR_eff   = N_active / (1 + (N_active − 1)·ρ̄)          # effective breadth (Buckle 2004)
  N_active = Score 방향으로 firing 중인 신호 수
  ρ̄        = 그 firing 신호들의 평균 페어 상관 (prior: 그룹内 0.8 / 그룹間 0.1)
  mean_IC  = firing 신호 평균 shrunk-IC (측정 전 IC₀=0.03)
```

세 가지를 옳게 잡음:
1. **개수 아닌 breadth**: 동조 추세-TF 5개(ρ̄0.85)→BR_eff≈1.1→conviction 거의 안 오름. 추세1+flow1+positioning1(ρ̄0.1)→BR_eff≈2.5→크게 오름. *교차소스 합의 보상, 중복 동일소스 합의 무보상* = 핵심 수리.
2. **skill 가중**: 저-IC 신호 합창이 가짜 conviction 못 만듦.
3. **검정 타깃**: conviction decile → 실현 net-R 단조증가 검정(AUC>0.55 = 통과선, 현재 0.49).

### 3.5 IC shrinkage + 게이트층 (G5/G6)

```
IC_shrunk_i = IC_raw_i · n_i / (n_i + k)     # k=50~100 (Stein/Bayes prior=0 skill)
min |IC| 가중 컷 = 0.02 (이하=노이즈, 가중 0)
```
- **레짐(G6 일부)·BTC anchor(G6)는 *게이트/prior*** — Score 를 *가중*(size_mult)하거나 demote 하지, Score 에 더하지 않는다. 방향 veto 절대 금지([[DIRECTION_LOGIC_REDESIGN]] locked, [[feedback_redesign_doctrine]] 도리#1).
  - regime 나쁜환경(§5 bleed cells) → conviction 곱 down(soft demote), 차단 아님.
  - BTC ρ_alt,BTC>0.8 + alt 가 BTC HTF 추세와 충돌 → soft prior 하향, 차단 아님.

---

## 4. WHERE 차원 — zone-strength + family-confluence

> 차트-MTF 패널. 현재 zone geometry(`sr_levels.py:90-105` GradedZone 6 raw feature, `zone_scenario.py` entry 좌표)는
> *이미 라이브*지만 **6 raw feature → 단일 강도점수 결합이 미구현**(`zone_score.py` raw observe만). 이걸 채운다.

### 4.1 zone-strength 공식 (승법 anchor × 가법 modifier)

```
# Stage 1 — 가법 base quality (prior 가중, Σ=1.0)
s_vol      = clip(volume_at_level / volume_at_POC, 0,1)              # 가중 0.30 (단일 최대 feature)
s_touch    = clip(ln(1+touch_count)/ln(1+5), 0,1)                  # 0.20  (포화 log, 선형 아님)
s_approach = clip(0.5·wick_ratio + 0.5·clip(rev_speed/ATR,0,1),0,1) # 0.20  (어떻게 방어됐나)
s_prom     = clip(swing_prominence/(2·ATR), 0,1)                    # 0.15
s_age      = exp(−age/τ_TF)                                         # 0.15  (τ: 15m=216/1h=173/4h=130/1d=87 bar)
Q_base     = 0.30·s_vol + 0.20·s_touch + 0.20·s_approach + 0.15·s_prom + 0.15·s_age

# Stage 2 — 승법 confluence + MTF 증폭
ZoneStrength = Q_base · (1 + 1.0·s_conf) · mtf_zone_mult           # anchor 는 자석 → 곱
grade        = quantile(ZoneStrength)  → S top10% / A 70-90% / B 40-70% / C rest
```
승법 이유: 순수 선형합이면 high touch-count 가 zero-volume zone 을 "사 줌". 자석(volume·confluence·MTF)은 곱으로.

### 4.2 MTF 가중 (∝ ln(TF분))

```
w_TF ∝ ln(TF_minutes)  →  15m 0.13 / 1h 0.20 / 4h 0.27 / 1d 0.36  (정규화 Σ=1)
mtf_zone_mult = 1 + Σ_{HTF 확인, base 제외} w_TF                     # 같은 가격대가 여러 TF 출현
align_score   = Σ_TF w_TF · b_TF · side  ∈ [−1,1]                  # 방향 *소프트* prior (veto 아님)
```
근거: 프랙탈 시장가설(Peters) — HTF level = 더 크고 느린 cohort → 더 강한 반전. **MTF·regime 은 소프트 grader, 방향은 setup 소유**(지지→롱, 저항→숏).

### 4.3 family-confluence (메소드 아닌 *families* 카운트 — D2 의 WHERE 판)

```
# 독립 동적 families: Structure / Volume / Mean-value / Liquidity / Psychological
fam_score_f = 1 − Π_{m∈f}(1 − q_m)                       # noisy-OR (fib+swing=Structure 1개로 합쳐짐)
s_conf      = Σ_f v_f·fam_score_f / Σ_f v_f               # v_f: vol .30/mean .25/struct .20/liq .15/psych .07
N_eff       = (Σ_f 1[f present])² / Σ_f Σ_g ρ_fg          # 독립 families 유효수
confluence_grade ∝ s_conf · √N_eff                        # IR=IC·√N 직관
필수: ≥2 *distinct family* (swing+그 fib=1 family, 2 아님)
```
- **fib 은 primary anchor 아님** — 단독 실증 edge 없음(ScienceDirect/PMC), 이미 존재하는 volume/structure level *보강*만. Structure family 의 member q_m 으로만.
- 이건 `cross_engine_confluence.py:28-45`(직교그룹 채점, observe만)의 정식화 — 라이브 confluence.py 의 수동 가산상수를 대체.

### 4.4 zone 폭 + approach (hold/break)

```
zone_half_width = k_w·ATR_TF   (k_w: 0.5 default / 0.35 scalp / 0.6 swing, TF-matched ATR)
approach_char ∈ {orderly, neutral, panic}    # approach_character.py (B5 라이브)
P_hold_mod    = +0.15 orderly / −0.20 panic / 0 neutral
```
근거 + 자체 실증([[project_support_bounce_study]] 5Y): orderly 접근(RSI≥45·완만)→**74% hold**, panic capitulation(RSI<30·vol≥2x·급락)→**69% break**. panic→지지 = 반등롱 demote.

---

## 5. 시장상태 게이트 — net-R 출혈셀 (실증 앵커)

> [[SYSTEM_DIAGNOSIS_REPORT_2026-06-12]] §2(paper n=97). G6 레짐 게이트의 *조건* 데이터. **소프트 demote, 차단 아님.**

```
나쁜환경(conviction 곱 down): up_chop −0.49R(win25%) ∪ mid_rvol −0.31R ∪ TF_mixed −0.25R ∪ funding_neg −0.36R
좋은환경(prior up):          trend_aligned ∩ OI_up(−0.04R win67%) ∩ (high_rvol ∨ funding_flat)
보존 포켓(+EV 유일):          LSR×funding_flat +0.01R(win55% n11)   ← Kelly 글로벌이 못 보는 조건-aware 가치
```
손실 64%가 2 fade 엔진(FearGreed+LSR)에 집중(`−11.9R/−18.5R`). 이건 §3.5 IC-컷 + eligibility(`engine_profile.py:1037-1060` observe)가 자연 처리.

---

## 6. 빠진 차원 보완 (시장구조 패널 — 이론적 우선순위)

| 차원 | 현 상태 | A' 보완 | 비용 |
|---|---|---|---|
| **G6 BTC anchor 배선** | `btc_multitf_state.py:208` 계산만, unwired | per-alt β/ρ + BTC multi-TF 를 alt Score 의 G6 소프트 prior 로 *배선*. 가장 싸고 high-value(데이터 이미 있음) | 무 |
| **G6 trend-vs-range 축** | regime composite 만(ADX/Hurst 없음) | ADX-14(20/25) + variance-ratio(Lo-MacKinlay) 추가 → up_chop(−0.49R) 정식 식별 | 무(가격만) |
| **G4 basis + funding %ile** | funding 절대임계만 | basis(perp−spot premium) 신호 추가 + funding self-relative %ile(LSR 교훈 이식, [[project_low_freq_root_cause]]) | 무(데이터 있음) |
| **G3 spot-perp CVD split** | perp CVD 만 | spot CVD 추가 → divergence(spot 주도=durable, perp 주도=squeeze-prone). **최고가치 단일 갭** | WS 필요 |
| **G3 OFI/microprice** | OBI/microprice 없음, book=REST | WS diff-depth 후 OFI(Cont 2014)+microprice(Stoikov) | WS 필요 |
| **G4 liq forward map** | heuristic 사후탐지(`liquidation_map.py:94` dead) | OI×leverage-tier(10/25/50/100x) 투영 = forward cluster heatmap; heuristic 은 sweep 확인용 유지 | 무(데이터 있음) |

> **인프라 게이트**: G3 spot-perp CVD·OFI·microprice·liq-sweep 은 **WebSocket book/trade 스트림** 필요(`binance_ws_client.py:411` 존재하나 default-OFF). 공개 마켓데이터 GET·WS = 정책 허용(CLAUDE.md §2, 인증·서명·주문 아님). WS 트랙은 데이터-독립 병행 가능.

**구현 순서(이론적 우선, 비용순)**: ① BTC anchor 배선(G6) → ② ADX/Hurst trend-range(G6) → ③ basis+funding%ile(G4) → ④ liq forward map(G4) → ⑤ WS 인프라 → spot-perp CVD(G3)·OFI·microprice.

---

## 7. Observe 출력 계약 (Scenario/Thesis 가 소비)

A' Observe 가 emit 하는 단일 구조(MarketSnapshot 확장, `market_data.py:60-130`):

```
MarketState:
  # 결합 결과
  score:          float        # sign=방향, |·|=강도 (그룹間 합성)
  group_scores:   {G1..G6: float}      # 그룹별 S_g (attribution 용)
  conviction:     float        # |Score|·√BR_eff·shrunk_IC
  br_eff, rho_bar, n_active:   diagnostics
  # WHERE
  zones:          [GradedZone(ZoneStrength, grade S/A/B/C, family_confluence, approach_char, hold_mod)]
  # 게이트 입력 (소프트)
  regime_label, regime_net_r_bucket, btc_anchor(beta/rho/htf_trend)
  # provenance (학습 join)
  decision_id, raw_features{...}        # 전 raw + 정규화값 emit → forward IC 측정
```
모든 raw·정규화·그룹점수를 decision_id 와 함께 로깅 → forward-IC backfill + AUC 검정(§3.4). **측정이 가중을 결정**(Feature→IC→Calibration→weight, [[TARGET_ARCHITECTURE]] `:63` build-order law).

---

## 8. 구현 매핑 (재사용 vs 신규)

| A' 구성 | 실코드 | 작업 |
|---|---|---|
| 정규화(winsor/z/rank) | ~~신규 `engine/observe/analysis/signal_normalize.py`~~ → **실구현: `engine/observe/analysis/market_state_score.py`**(신규 observe 필드, 라이브 `.score` 불변). `signal_normalize.py` 는 미생성. | ~~신규 (작은 순수함수)~~ → market_state_score.py 가 정규화 포함 흡수(별도 signal_normalize.py 불요). |
| 6 그룹 배정 + 그룹内/間 합성 | `confluence.py:119-247` 수동가산 **교체** | 재작성(구식 가산 삭제, 도리#6) |
| conviction = √BR_eff·IC | `engine_profile.py:1091-1108` `compute_conviction` **교체** | 재작성 (codex_required learning_loop) |
| IC shrinkage + eligibility | `engine_profile.py:1037-1060`(observe) 확장 | 확장 |
| zone-strength 결합 | `zone_score.py:275`(raw observe) → 단일 점수 | 채움 |
| family-confluence √N_eff | `cross_engine_confluence.py:105`(observe) 정식화 | 확장 |
| ADX/Hurst trend-range | `regime_classifier.py:193` 확장 | 추가 |
| BTC anchor 배선 | `btc_multitf_state.py:208`(unwired) → Score G6 | 배선 |
| basis + funding %ile | `market_data.py` get_snapshot | 추가 |
| liq forward map | `liquidation_map.py:94`(dead) 재작성 | 재작성 |
| spot-perp CVD/OFI/microprice | WS 후행 | 신규(WS 게이트) |

**원시블록 재사용**(함정1 회피, [[project_crypto_v2_rebuild]]): 지표·시그널엔진34·sr_levels·zone_scenario·approach_character·entry_quality·btc_multitf_state 는 **계산 그대로 재사용**, *결합/배선만 재작성*.

---

## 9. 안전·검증 게이트

- **codex_required 영역**(완료 전 Codex 또는 [[deep-review]] S0/S1=0): `compute_conviction` 교체(learning_loop §6 — Codex+Quant 둘 다), eligibility/IC(learning_loop), Score 가 sizing 입력으로 가면 position_sizing.
- **불변식**: ①방향 hard-veto 절대 금지(regime/MTF/BTC = 소프트만) ②실거래차단 불가침(공개 GET/WS만) ③kill_switch/dup-guard 우회 금지 ④conviction→size 배선은 **AUC>0.55 검정 전까지 OFF**(현재 sizing OFF 유지 = 관측안전, [[project_conviction_uninformative]]).
- **0-A 수치 출처**: 본 문서 전 default(±3σ, W=120, IC₀=0.03, k=50~100, ρ̄ 0.8/0.1, zone 가중 0.30/0.20/.., ADX 20/25, Hurst 0.5, w_TF∝ln, τ_TF, k_w 0.5)는 **문헌/실증 prior**(§아래 인용) — *동결 아님*, emit-raw→forward-IC→재가중.

---

## 10. 인용 (연구 패널 2026-06-19)

**퀀트(결합):** Grinold-Kahn(1989/99) `IR=IC√BR` · Clarke-deSilva-Thorley(2002) TC · **Buckle(2004) `BR_eff=N/(1+(N−1)ρ̄)`** · DeMiguel-Garlappi-Uppal(2009) 1/N>최적화 OOS · Ledoit-Wolf 공분산 shrinkage · FactSet 신호 가중.
**시장구조:** Cont-Kukanov-Stoikov(2014) OFI · Stoikov(2018) microprice · CoinGlass funding · OI×price 2×2 · HMM/Hurst/variance-ratio 레짐 · BTC dominance/beta.
**차트-MTF:** Peters 프랙탈 시장가설 · Zeiierman/HexaTrades zone-strength · OANDA volume profile · TradeAlgo VWAP · ScienceDirect/PMC fib 무-edge · zone width ±0.5ATR.
**내부 종합:** [[CONFLUENCE_ZONE_DESIGN]] 2-layer/expected_net_R · [[SYSTEM_DIAGNOSIS_REPORT_2026-06-12]] net-R cells · [[TRADING_SYSTEM_REDESIGN_BLUEPRINT]] EQS/multi-basis · [[TARGET_ARCHITECTURE]] build-order law · [[ENTRY_CORE_REBUILD]] S/R authority.
