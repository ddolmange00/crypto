---
type: research
status: in-progress
updated: 2026-07-12
campaign: trade-rebuild Wave 3
component: entry
basis: [whitepaper/04_entry.md, trade/strategy/DESIGN.md, flow_V2/README.md]
---

# Wave 3 — 04_entry 조사 (이중트랙)

> 캠페인 규칙 1: 외부 investigate + 내부 지형 이중트랙(opus 실행). 백서 §2-2 기조사분은 재조사 금지, 갭만.
> 상태: 외부 트랙 ✅ 완료(2026-07-12) · 내부 트랙 🟠 진행 중(완료 시 §B 병합).

## §A. 외부 이론·문헌 갭 조사 (opus researcher, 2026-07-12)

### A-0. 백서 04 §2-2 기조사분 (재조사 안 함)

(A) 메타레이블링 side/size 분리(López de Prado AFML) · (B) fractional Kelly+파라미터 불확실성(Sukhov 2026 SSRN 6195358) · (C) EV/expectancy 정본+셋업 base-rate · (D) shrinkage=Bühlmann credibility 동형 · (E) limit fill adverse selection 정성(arXiv 2407.16527). DESIGN.md 정직기록의 미검증 prior(RHO_PRIOR·ALPHA_Z 등)=페이퍼 실측 확정 대상이라 조사 제외.

### A-1. ⭐갭 A — fractional Kelly ↔ vol-targeting 이중할인 (가장 load-bearing)

- **주장(합의, 3+ 독립 출처):** 단일자산 Kelly fraction = Sharpe/σ. Sharpe 일정 시 vol-targeting과 Kelly 사이징은 **수학적으로 같은 연산** — 둘을 곱셈으로 각각 걸면 리스크 스케일링 이중 적용. Kelly 초과성장률 = Sharpe²/2.
- **함의:** 백서 진단1(축소배수 기하붕괴)·§2-3③(vol_target·damper를 곱이 아닌 `fraction` 단일 스칼라 `min` 결합으로 재편)의 결정적 이론 근거(백서에 없던 신규). 현행 `_compute_combined_mult`의 `kelly_factor × vol_target_factor` 동시 곱 = 이중할인 — S3 교체 시 우선 제거 대상.
- 출처: Wikipedia Kelly criterion · qoppac(Rob Carver) "Kelly versus Classical portfolio theory" · Outcast Beta "Kelly, capital market parabola & Sharpe".

### A-2. 갭 B — resting limit fill확률·adverse selection 정량 (백서 (E) 정성→정량)

- **이론:** limit 주문 가치 `V(q,δ)=α(q)·δ−β(q)` (α=fill확률, β=adverse selection, q=큐 위치) — Moallemi–Yuan(SSRN 2996221).
- **crypto perp 실증(arXiv 2502.18625, Binance BTC perp):** fill확률 큐 임밸런스로 ~30%↔~90%(큐 크기 회귀 R²=0.946). adverse selection(1s markout) front −0.058bp vs back −0.775bp. "음수익 주문일수록 잘 체결" — 체결 조건부 rebate 후 순 −0.3bp(마켓메이킹 맥락).
- **⚠️경계(uncertain):** 위 수치는 양측 마켓메이킹 맥락 — 우리 단방향 진입(zone 복귀 fire)에 부호·크기 그대로 대입 금지(시그널 edge가 상쇄하는 구조). 내부 페이퍼 cohort 실측 보정 필요.
- **함의:** 백서 §1.5 정직화 lock(페이퍼 raw touch-fill 상방편향)·진단5(EV의 fee/funding 미반영)의 정량 근거.

### A-3. 갭 C — funding 창·세션 유동성 (cost_R 항 수치화)

- **funding 크기(합의):** Binance 8h settle 기준 baseline ≈ 0.01%/8h(연 ~11%), 통상 0.01~0.03%/8h(연 15~25%). BTC/ETH 중앙값 <0.01%. swing 1~3일 보유 = 3~9주기 → 0.03~0.09%(baseline)~0.27~0.81%(elevated).
- **funding 타이밍 마찰(합의):** settle 타임스탬프 보유자에게만 부과 → 창 전후 진입/청산 몰림 → spread/depth 주기 패턴. 스캘퍼는 직전 flat 관행.
- **적용:** §2-3② `cost_R=(2·fee+funding·expected_hold)/risk_per_unit`의 funding 항에 baseline 0.01%/8h~elevated 0.03%/8h × style별 expected_hold. scalp=무시가능(창 회피만 유효), swing만 유의.
- **US/Asia 세션 유동성 정량 = 문헌 부재**(못 찾음, 정직 기록) — 내부 시간대별 slippage cohort로만 확정 가능.
- 출처: MetaMask perp funding mechanics · Coinbase Learn funding rates · BitMEX 2025 Q3 Derivatives Report.

### A-4. 갭 D — win-rate shrinkage k 문헌 표준값

- **방법(합의):** k=EPV/VHM(Bühlmann 1967)이 원리값, 실무는 데이터 추정 또는 judgment 선택. (Loss Data Analytics Ch.9 · actuar CRAN vignette)
- **⚠️정직 기록:** 백서 §1.5의 **k=150/70(swing/scalp) 수치 자체는 외부 문헌 출처를 찾지 못함** — 트레이딩 win-rate 이항 도메인 표준 k는 문헌에 없다. 150/70=내부 판단값으로 취급. 유일한 원리적 확정 경로 = `estimate_shrink_k_epv_vhm` 자체 데이터 실측 추정(백서 미배선분).

### A-5. 갭 E — grade(A/B/C) 이산 tier 사이징 문헌

- 연속확률→연속사이즈(메타레이블링)가 정본(합의). **이산 grade tier 배수(1.20/1.00/0.75/0.25 류)의 cohort 검증 문헌 = 부재** — 직관값 확인. 백서 진단2(score 69↔70 사이 33% 점프=정보손실)·§2-3①(calibrate(gate_score)→연속 p̂ 대체) 방향이 문헌 정합. calibrate는 과거 체결 cohort 오프라인 학습+단조성 검증 필수.

### A-6. 적용 권고 요약표

| 갭 | 권고 | 상태 |
|---|---|---|
| A Kelly↔vol-target | `fraction` 단일 스칼라 `min` 결합 재편(§2-3③) — 곱셈 이중할인 제거 우선 | 합의 |
| B fill/adverse | cost_R에 fill-조건부 항 고려하되 MM 수치 직접 대입 금지 — 실측 보정 | uncertain(실측 필요) |
| C funding | cost_R funding 항 = 0.01~0.03%/8h × expected_hold(style별). scalp 무시가능 | 합의(세션 유동성=부재) |
| D shrinkage k | 150/70 문헌 정박 주장 금지 — EPV/VHM 실측 추정 배선이 유일 경로 | 방법 합의·수치 부재 |
| E grade tier | 이산 배수=직관값 확정 — 연속 calibrate(p̂) 방향 문헌 정합 | 합의 |

- 코드 SSOT(백서 지목 교체 대상): `engine/observe/analysis/entry_quality_score.py`(EV축) · `engine/decide/grade/win_prior.py`(k·prior) · `engine/execute/execution/executor.py`(`_compute_combined_mult` :2158/:2313 · 발주 seam :960) · `engine/risk/risk/kelly_sizing.py`(:142) · `engine/decide/grade/{grade,grade_sizing}.py`(이산 tier).
- 원출처 URL 전체 = 세션 transcript(외부 researcher 반환) — 위 각 절에 저자·매체 병기.

## §B. 내부 코드 지형 전수 조사 (opus researcher, 2026-07-12 — 전 file:line 실코드 검증)

> **0-D 정정:** whitepaper/04_entry.md(2026-07-10 스냅샷)의 executor 라인 참조는 전부 stale — 아래가 현재 실라인.
> (백서→실제: execute_signal 246→**247** · _execute_signal_locked 461→**488** · OrderRequest 960→**988** · evaluate_order 1016→**1044** · submit_order 1034→**1062** · _compute_combined_mult 2158→**2187** · _position_size 2348→**2400** · _apply_seq_gate 1759→**1787**)

### B-1. 진입층 인벤토리

- **executor.py(~2490 LOC)** = 진입 + broker 인계 + 진입 로깅 + ladder leg2 발주. **관리부 없음**(position_monitor 소유 — clean 분리).
- `_execute_signal_locked`(:488, ~630줄) 실행 순서: 소유전략 spec(:514-524) → tier_policy(:525) → vol_of_vol freeze(:564) → initial gates+grade(:589) → dup/maker 가드(:645) → 전략 max_concurrent(:654, dormant) → IMP-372 reprice(:700) → seq(:764) → structural_stop(:772) → ladder observe(:777) → stop_floor(:821) → low_vol(:826) → over_ext(:833) → fee_edge(:840) → style/leverage(:852/:866) → combined_mult(:876) → position_size(:881) → ladder/slippage(:898/:950) → **OrderRequest seam :988-1018**(strategy_id/fire_mode carry :1013) → zone 좌표(record-only :1024) → **evaluate_order :1044** → **submit_order :1062**.
- **사이징 곱(:2365-2369) = 실측 11-factor**: ev_size·seq_size·kelly·damper(min-결합)·grade·lves·confluence·vol_target·style_regime·trend_phase·**consensus**(mixing 재클램프 :2357). ⚠️문서 drift: docstring "10 factor"·백서 "10"·SYSTEM_FLOW_MAP "8" 전부 불일치 — 실제 11.
- `_position_size`(:2400): risk_budget→qty, sm≤0→0 qty(:2437), per-trade cap clamp(:2454), abs_notional(:2466), **total-margin budget**(:2475, count 한도 대체+pending_resting_margin 차감).
- 위성 본체: seq_quality(`engine/risk/risk/seq_quality.py` decide_entry_mode:466) · kelly_sizing(:142, b=이력 payoff :241) · win_prior(shrunk_p_win:141, prior_trend **0.505**·k **5000** 임시 un-gate, estimate_shrink_k_epv_vhm:208 **미배선**) · entry_quality_score(entry_ev:124 — 순수 기하 RR만, fee/funding 미반영) · grade(classify_grade:43) · grade_sizing(:58) · threshold_resolver(:483) · leverage_policy(:72) · trade_style_policy(`engine/execute/execution/` 단일 본체) · gate_policy(fee_edge:87/seq:135/alt:194 3-tier).
- 조립층: engine_profile.build_entry_decision(:1322, consensus_size_mult 소비 :1424→carry :1451) · entry_evidence(:109) · thesis_builder(build_thesis:189, D2 EV hard-veto :241-248) · fire 어댑터=trade/strategy/scenario/fire.py(:78).
- `resolve_entry_p_win` 3점 배선(동일 SSOT): zone_scenario.py:387 · thesis_builder.py:248 · executor.py:1811.

### B-2. 봉합 자국 G1~G25 (이주 시 유실 금지 — 특히 G5/G13/G14/G21=실사고 수정)

| # | 가드 | file:line |
|---|---|---|
| G1 | 심볼 진입락 | executor.py:92/:259 |
| G2 | duplicate guard(장애 fail-open) | :1716-1736 |
| G3 | maker working-order fail-CLOSED(IMP-223B) | :1738-1784 |
| G4 | 전략 max_concurrent(마스터 OFF 뒤 dormant) | :654-689 |
| G5 | IMP-372 stale 체결가 reprice | :700-760 |
| G6 | SEQ 코드버그 re-raise fail-CLOSED | :1838-1843 |
| G7 | stop_floor | :1916-1947 |
| G8 | structural_stop widen(zone skip :1959) | :1949-1986 |
| G9 | low_vol sufficiency | :1988-2070 |
| G10 | fee_edge breakeven WR | :2072-2131 |
| G11 | over_extension(dormant OFF) | :2133-2185 |
| G12 | slippage walk cap | :950-976 |
| G13 | sm≤0→0 qty(IMP-308) | :2437-2438 |
| G14 | per-trade cap clamp(W2-S5) | :2454-2456 |
| G15 | abs_notional cap(IMP-225) | :2466-2469 |
| G16 | total-margin budget(+pending_resting) | :2475-2488 |
| G17 | vol_of_vol freeze(AB-0028, MR 면제) | :564-587 |
| G18 | coord 무결성+min_sl(fire/thesis D1) | fire.py:78·thesis :217 |
| G19 | 결정론 coid(fire.py:29) | — |
| G20 | 학습 격리 engine="ZoneScenario" | fire.py |
| G21 | kelly base UNSCALED(2026-07-08 REFUTE) | :2210 |
| G22 | damper min-결합(이중감쇠 방지) | :2258 |
| G23 | evaluate_order 경유(05 소유 byte-identical) | :1044 |
| G24 | submit_order 경유(08 소유 byte-identical) | :1062 |
| G25 | scout_only 강제+R-fire 보수 폴백(R-2③) | :404-464 |

### B-3. 이주 경계 판정

- **wrapper 삭제 대상**: engine/decide/signal/{grade,seq_quality,thesis_builder}.py(re-export 확정) + {thesis_type,threshold_resolver}.py(패턴 추정, **미확인**) + engine/execute/execution/scenario_fire.py. executor가 wrapper를 import(:60) — 이주 시 import 교체.
- **entry 소유**: entry_quality_score·win_prior·grade·grade_sizing·threshold_resolver·seq_quality·leverage_policy·kelly_sizing·trade_style_policy·gate_policy + executor 진입부 전체. ⚠️kelly/seq/leverage가 물리적으로 engine/risk/risk/에 있으나 **진입 사이징 로직이지 안전코어 아님** — 경계는 폴더가 아니라 역할. risk 안전코어=risk_engine·kill_switch만.
- **executor 절단선**: 진입결정(:247~885) / 발주조립·handoff(:988~1062, 이미 위임 구조) / 진입로깅(:1075~1328, learn 인접) / ladder leg2(:1352) / 게이트 위임(:1498~2185) / 사이징(:2187~2489) — extract-method 완료 상태라 메서드 단위 이주 가능.

### B-4. 테스트 커버 지도

진입 코어 18파일 ≈ **251 케이스**: test_executor_entry_pipeline 33 · test_leverage_policy 29 · test_thesis_builder 27 · test_gate_policy 25 · test_seq_quality 24 · test_win_prior 23(un-gate baseline 핀 포함) · test_entry_quality_score 20 · test_kelly_sizing 18 · test_over_extension_gate 15 · test_fee_edge_gate 14 · test_scenario_fire 12 · test_executor 10 · test_seq_ev_parity 6 · test_imp378 6 · test_abs_notional_cap 6 · test_cap_binding_pin 4 · test_path_gate_coverage_pin 4 · test_mixing_consumer 4 · test_grade_threshold_contract 4.

### B-5. 개선 후보 관찰 (설계 판정은 plan.md)

1. 11-factor 곱 = 품질축 이중카운트(kelly+grade+ev+confluence) + 축소축 기하붕괴 — 백서 §2 진단과 일치.
2. 문서 drift: 실 곱 항 11 vs 문서 10/8.
3. EV 게이트 임시 un-gate 사실상 무력(prior 0.505·k 5000 → RR≥1.0 하드컷과 동치). 회귀가드 핀 존재.
4. Kelly b=이력 payoff vs 백서 정점 b=계획 RR — 공식 교체 시 사이즈 스케일 급변(오프라인 패리티 필수).
5. conviction(AUC 0.49) dead 필드 부채 — via-negativa 삭제 후보(백서 S4).
6. entry_ev가 fee/funding 미반영 — fee_edge_gate와 이원화.
7. estimate_shrink_k_epv_vhm dead code(§A-4의 유일 원리 경로가 미배선).
8. wrapper 중복 5~6파일.
9. count 캡 5종 마스터 OFF 뒤 잔존 — dead 판정 필요(G16이 실효 대체).
10. Tier1Dispatcher 라이브 인스턴스화 0건 — 삭제 후보.

## §C. E3 선행 실측 — fee_edge→cost_R flip replay (opus 분석, 2026-07-12)

- **⭐구조 등가 발견:** fee_edge `breakeven_wr=(risk+cost)/(reward+risk)`(fee_edge_gate.py:112, cost=2·fee+**slippage 0.0005**)와 신 EV의 `(1+cost_R)/(RR+1)`은 **동일량** — 두 게이트는 같은 값을 다른 임계(실효 0.55[GATE_MODE=data_gen 3단] vs p̂)와 비교할 뿐. flip = 임계차 + cost 구성차로 결정.
- **⭐백서 공식의 slippage 누락 = 무음 완화:** 백서 cost_R(2·fee+funding·hold) 그대로면 revert 계열 BLOCK→PASS 14,647/27,590(53% 개방, 사후 net-R mean −0.547R = 전부 −EV 개방). **slippage 포함 시** revert = 실효 fee_edge와 near-parity(경계 32건), filled 251건 = 일방 stricter-superset(BP=0, trend p̂ 0.505 조임 누적 −1.91R 회피).
- **경계 대칭 확인:** div0·wrong-side·degenerate = 양 게이트 모두 fail-CLOSED(안전). fee 소스 = settings.fee_rate 0.0004 왕복 0.08% 동일 승계(parity).
- **판정: 채택 + 필수 조정 3건** — (a) cost_R에 slippage_buffer 0.0005 포함(미반영=기각) (b) funding 항 = `side_sign·funding·settle_교차횟수`(long +/short −, scalp·day=교차 0=funding 0 → §A-3 정합, swing 민감도 +0.70R@elevated·9settle) (c) 문서 lock: E3 차단력은 p̂ 종속 — p̂ un-gate(S1) 해제 전 "EV=유일 차단축" 서술 금지.
- 정직 한계: shadow 표본=contrarian 3엔진(trend 0건)·전 구간 −EV 시기(net-R 사후검증 편향 — 주근거=구조 등가)·실 funding 스냅샷 부재(문헌 민감도만).
- 스크립트: scratchpad/e3_flip_replay.py.

## §D. E6 선행 실측 — 구/신 사이징 분포 발산 (opus 분석, 2026-07-12)

- **감사 불가 실증(백서 진단 1):** 11 factor 중 로그 복원 가능 = seq 1개뿐(9개=fire-time snapshot 미영속, grade·consensus는 로그 존재 자체 無) — 곱 제거 = 정보손실 0.
- **구 kelly_factor ≡ 1.0(이미 no-op):** R-history 정상 로드(median 31표본)에도 payoff-Kelly full_k median −0.43(−EV 코호트) + 양edge 11건은 min_sample<20 → 전건 neutral floor 붕괴.
- **b 교체 효과 = 0:** (b=이력payoff→계획RR) 델타 0.000%p — 발산은 전부 p̂ 채널(raw 0.427→prior 0.546)에서 옴 = **E4 un-gate 상속**(공식 교체 자체는 스케일 중립).
- **캡 바인딩:** 신 f_kelly는 Kelly cap 5% 포화 81%·per-trade 1.5% 바인딩 86% → **effective 신/구 median 1.25×, >2× 발산 0건**(per-trade cap 유지 시 교체 안전).
- **⭐floor 충돌(E6 결정):** neutral floor(1.5%)==per-trade cap(1.5%) → floor 유지 시 신 effective ≡ 1.5% 상수(Kelly 장식화). **lead 판정 = floor 0 채택**(백서 pseudocode) — 근거: E3 EV 게이트 통과 신호는 EV≥0 ⇒ f=(rr·p̂−(1−p̂))/rr ≥ cost_r/rr > 0 구조 보장(2026-07-08 floor의 0-fill 나선 방어가 EV 게이트로 대체됨), 저RR 꼬리 14%만 1.5% 아래 변별.
- 스크립트: scratchpad/e6_size_divergence.py(교체 후 패리티 재실행용).


## 자료조사·아이디어 — 2026-07-14 literature theory prior (paper 불신)

> **원칙:** Stage-2 paper raw WR 은 신뢰 부족 → **의사결정 입력에서 제외**.  
> prior 는 문헌 base-rate + 레짐 조건 **부호**만. 기계 JSON = `pipeline/results/stage2_lit_prior_theory.json`.

### Setup base-rate (수치 정박)

| setup | prior | band | 근거 요약 | verdict |
|---|---:|---|---|---|
| trend/breakout | **0.40** | 0.30–0.45 | 실무 합의 low WR; Axiory &lt;40%; breakout large-n 예 ~36%; 백서 문헌 중앙 보수 | CONFIRMED range |
| mean reversion | **0.55** | 0.55–0.70 | high WR 실무 합의; 블로그 70–90는 상단 편향 → **하한 0.55** 채택 | CONFIRMED range · floor |

### 레짐 조건 (부호 정박 · 크기=판단)

문헌 합의 부호만 확실: **TF ↔ trend regime 유리 / chop 불리**, **MR ↔ chop 유리 / strong trend 불리** (ADX 20/25 필터 관행과 동형).  
`{up,down}` 방향 대칭(선물 TSMOM). **셀별 WR 절대표는 외부 표준 부재** → delta 는 setup band 안 판단값.

| setup | regime | theory prior | 식 |
|---|---|---:|---|
| trend | up_trend / down_trend | **0.45** | 0.40+0.05 |
| trend | up_chop / down_chop | **0.32** | 0.40−0.08 |
| revert | up_chop / down_chop | **0.62** | 0.55+0.07 |
| revert | up_trend / down_trend | **0.45** | 0.55−0.10 |

### k

Bühlmann **방법** k=EPV/VHM 만 문헌. 수치 150/70 = 내부 판단(갭 D).  
data untrusted 단계 = **pure prior**(raw shrink 0) 또는 k 초대형 — paper ledger 로 k̂ 피팅 금지.

### 정적 prior zip (이론 vs un-gate vs lit)

| cell | theory | ungate | lit |
|---|---:|---:|---:|
| *\|trend trend-regime | 0.45 | 0.505 | 0.40 |
| *\|trend chop | 0.32 | 0.505 | 0.40 |
| *\|revert chop | 0.62 | 0.55 | 0.55 |
| *\|revert trend-regime | 0.45 | 0.55 | 0.55 |

**함의:** un-gate 는 chop|trend 를 0.505 로 과대 · trend|revert 를 0.55 로 과대.  
글로벌 0.40 복귀는 chop|trend 를 덜 조이고, trend|revert 는 전혀 안 조임 → 이론 표가 더 정합.

env/code 미적용. 상세 출처 목록 = JSON `sources` 필드.

