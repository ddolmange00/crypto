# engine/observe/analysis/ — 시장분석(Observe) + 지지/저항 엔진

> 컴포넌트: ①시장분석 · ③지지저항 · 계층: Observe · 전역 phase: [[PHASE_STATUS]] §5컴포넌트 업그레이드 — ①시장분석(활성)
> 상세 설계 SSOT: [[MARKET_ANALYSIS_OBSERVE_REDESIGN]](pipeline/improvements/) — A→A' 결합 재설계.

## 1. 목적
시장 상태를 **여러 직교 정보원(추세·모멘텀·flow·포지셔닝·옵션·거시)에서 관측**해, 하류(Scenario/Thesis)가
소비할 **단일 시장상태 벡터(방향·강도·conviction) + 지지/저항 zone(강도·기하)**를 산출한다. 결함은 "무엇을
계산하나"가 아니라 "**어떻게 합치나**"였다(수동 가산상수·argmax·strength합 conviction → AUC≈0.49 무변별).

## 2. 구조 (모듈 맵)
| 모듈 | 역할 | 상태 |
|---|---|---|
| `confluence.py`(507줄) | 라이브 결합 점수 (수동 가산상수 — **A' 슬라이스 C 에서 6그룹 Score 로 교체 예정**) | 🔴 라이브(교체 대상) |
| `effective_breadth.py` | 상관-aware 결합 수학 (BR_eff·N_eff·shrunk_ic·conviction) — A' 척추 | 🟢 라이브(슬라이스 A) |
| `cross_engine_confluence.py` | 직교그룹 합의 등급 + √N_eff strength | 🟢 observe(슬라이스 A) |
| `zone_score.py` | S/R zone raw feature 정규화 + **ZoneStrength 가중합**(§4.1) | 🟢 observe(슬라이스 B) |
| `sr_levels.py` | TF-aware graded S/R zone (GradedZone 6 raw feature) | 🟢 라이브 |
| `zone_scenario.py` | zone → 진입 좌표(entry/SL/TP) | 🟢 라이브 |
| `approach_character.py` | 접근 성격(orderly/panic → hold/break) | 🟢 observe |
| `entry_quality.py` | expected_net_R(first-passage) | 🟢 observe |
| `btc_multitf_state.py`·`btc_dominance.py` | BTC 다중TF anchor (G6) | 🟡 계산만(미배선) |
| `regime입력`(→ engine/observe/regime) | 레짐 verdict (소프트 prior) | 🟡 observe |
| `cvd_imbalance·order_flow·orderbook·vwap·volume_profile·positioning` | G3 flow / G4 포지셔닝 신호 | 🟢 라이브(일부) |
| `indicators·technical·ma_alignment·multi_timeframe·vol_state·divergence·fibonacci·ichimoku·elliott·hurst` | 지표·G1/G2 | 🟢 라이브 |

## 3. 설계·업그레이드 계획 (A→A', 상세 = [[MARKET_ANALYSIS_OBSERVE_REDESIGN]])
raw 신호 계산은 유지, **결합 아키텍처 교체**: 정규화(winsor±3σ→z/rank) → 6 직교 소스 그룹 → 그룹내 denoise /
그룹간 등가중 → `|Score|·√BR_eff·shrunk_IC` conviction. WHERE = zone-strength(승법 anchor×가법 modifier) +
family-confluence `√N_eff`. 방향은 setup 소유(지지롱/저항숏), regime/MTF/BTC = 소프트 prior(veto 금지).
척추수학 = `BR_eff = N/(1+(N−1)ρ̄)`(Buckle 2004) — 4-패널 전부 수렴.

**빌드 순서**: A(✅)→B(✅)→**C(confluence 6그룹 Score, codex_required, 다음)**→D(conviction 교체, learning_loop)→
E(BTC anchor 배선·ADX-Hurst trend-range·basis+funding%ile·liq forward map·WS spot-perp CVD/OFI/microprice).

## 4. 목표
- conviction net-R 변별 AUC **>0.55**(현재 0.49) — D 완료 + forward cohort 후 검정.
- 결합이 상관 신호 이중카운트 제거(effective breadth) + 교차소스 합의 보상.
- zone-strength 단일 등급(S/A/B/C) = 절대floor + 분위 하이브리드.
- 각 슬라이스: 회귀0 + (codex_required 영역) Codex/deep-review S0/S1=0 + 문헌 prior 수치(0-A, IC-reweightable).

## 5. 완료사항
| 항목 | 일자 | 검증 | 커밋 |
|---|---|---|---|
| 토대 `effective_breadth.py`(BR_eff/N_eff/shrunk_ic/conviction) | 06-19 | 22 PASS, codex_optional(순수) | 2df1295 |
| 슬라이스 A: `cross_engine_confluence` 카운트→√N_eff | 06-19 | 회귀 PASS, observe | 2df1295 |
| 슬라이스 B: `zone_score` ZoneStrength 가중합(§4.1) | 06-19 | 108 PASS, Claude+**Codex 독립검수**(S2 적발→보완) | 808138c |

## 6. 자료조사·아이디어 (running log — 새 파일 금지, 여기 날짜로 누적)
### 2026-06-19
- **4-패널 이론 종합**(퀀트/시장구조/차트MTF/내부) → 결합 = normalize→6직교그룹→denoise/등가중→√BR_eff·shrunk_IC.
  문헌: Grinold-Kahn IR=IC√BR · Buckle 2004 BR_eff · DeMiguel 1/N>최적화 OOS · Cont OFI · Stoikov microprice ·
  Peters 프랙탈 · ScienceDirect fib 무-edge. → [[MARKET_ANALYSIS_OBSERVE_REDESIGN]] §10 인용.
- **MI-013 GEX(딜러 감마)** — G5 옵션 차원 업그레이드(max-pain→GEX, 크립토=Deribit OI). routing=Phase defer 슬라이스 E(G5).
- **MI-014 overfit 검증법**(PBO/walk-forward/deflated-Sharpe) — forward-IC/OOS 도리 형식화. routing=⑦ 학습 defer.
- zone-strength 박사패널 교정: noisy-OR 볼륨족·s_approach 분리 주입·width 강도서 제외·honest-cap·절대floor+분위 grade.
