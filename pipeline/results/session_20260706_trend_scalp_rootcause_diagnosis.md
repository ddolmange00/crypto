# session 2026-07-06 — 추세 스캘핑 승률 36% 근본원인 진단 (조사 완료)

> 대표님 2026-07-05 지시(추세 스캘핑 알고리즘 조사·보완 — 승률 36~40% 근본진단→보완→완성후 실측→차단 재도입)의
> **조사(진단) 단계 산출.** 방법 = 진단 워크플로(6병렬 조사: 외부이론2·내부엔진맵2·게이트커버리지1·데이터1) +
> lead 실측 probe(데이터 트랙 실패분 직접 완성). read-only, 코드 0줄 변경. 원본 = task wg8g6jrv8 output.

## 1. 진단 요약 (3줄)
- **"36% 승률" 자체는 결함이 아니다** — 추세추종 저TF 문헌 base-rate 30~45%(strong). 진짜 문제 = **RR목표 1.5 → breakeven WR 40% > raw 0.36~0.39** = **fee 전에도 구조적 -EV**. RR 1:1 엔진(TrendPullback scalp·MomentumBurst·Breakdown scalp)은 breakeven 50% 필요 = 절망적.
- **지배 가설 RC-1** = 저TF 추세엔진 대부분이 **HTF 추세정렬 필터 없이** 단일TF 지표로 chop에서 무필터 발화. 실증: **Day15m(유일 HTF 정렬 보유)이 양 venue 일관 최선**. 단 paper 표본 극빈(엔진당 n=2~9)이라 per-engine 확정은 미완.
- **이를 막을 내부 게이트가 현재 전무** — regime_engine_gate는 저TF 스캘프 `_TF_EXEMPT` 제외 + 추세군엔 감점만(hard-block 아님), over_extension default OFF, trend_phase는 사이즈 축소만, EV 게이트 임시 un-gate(k5000).

## 2. 근본원인 ranked (코드 진단)
- **RC-1 (high on code, 방향지지·paper 미확정)**: 저TF 추세엔진 HTF 정렬 부재 → chop fakeout. 필터 primitive(ADX·hurst·trend_phase)는 **이미 존재하나 저TF 추세엔진 진입조건에 미배선**(재사용 미배선, '부재' 아님). Day15m(`day_15m_signal.py:101-105` 1h EMA20/50 정렬)만 견고. 영향: Scalp1m·Scalp1mAlma·Day5m·MomentumBurst(HTF 무), TrendPullback·Breakdown(HTF 완화: EMA20>EMA50 → close≥EMA20 단일선, `trend_pullback.py:126`).
- **RC-2 (high, 표본무관 산술)**: RR목표 1.5 + raw 0.36 = -EV. 저TF 추세추종의 +EV 원천인 비대칭 payoff(+3~10R)는 고TF 장기추종 실측이라 분단위 스캘프(RR1.5)에 이식 불가. TrendPullback/MomentumBurst/Breakdown scalp = RR 1:1(breakeven 50%).
- **RC-3 (의도된 상태)**: EV 게이트 un-gate(PRIOR_TREND 0.505·k5000) → 추세엔진 RR≥1.0이면 EV 컷 무조건 통과. 근본원인 아니라 **근본원인을 노출시킨 조건**. 문헌값(0.40·k150/70) 복귀 시 EV<0 ⟺ RR<1.5 강한 차단.
- **RC-4 (medium-high)**: fee/frequency chop 과매매 bleed. 내부 실증 정합([[project_entry_zero_scalp_squeeze]]·[[project_low_freq_root_cause]]). RC-1과 결합 시 저품질 고빈도가 fee 잠식.
- **RC-5 (latent S2)**: MTFConfluenceSwing = 추세로직인데 `win_prior._TREND_FOLLOWING`/`_EV_TREND_EXTRA` 미등재 → EV에서 revert prior(0.55) 오분류 → p_win 과대추정. 단 env 기본 OFF라 조건부. regime_engine_gate._TREND_ENGINES(등재)와 win_prior(미등재)의 '추세' 정의 이원화.

## 3. 실측 probe (lead 직접, engine_health SSOT, min_n=1 전엔진 노출)
> scratchpad/trend_cohort_probe.py. compute_engine_health = trade_log 오프라인 재구성(봇 미기동, safe-probe).

| 코호트 | paper (도리상 성능 SSOT) | binance_virtual (현 active venue·testnet) |
|---|---|---|
| 추세추종 전체 | n=62, WR **0.387**, netR/tr −0.141, sum −8.76 | n=109, WR 0.275, netR/tr −0.314, sum −34.17 |
| 회귀/기타 전체 | n=142, WR 0.380, netR/tr −0.283, sum −40.19 | n=53, WR 0.226, netR/tr −0.220 |
| **HTF-robust** (Day15m) | n=9, WR 0.444, **netR/tr −0.068** | n=34, WR 0.382, **netR/tr −0.051** |
| **HTF-less** (Scalp1m/Alma/Day5m) | n=14, WR 0.357, netR/tr **+0.047** | n=28, WR 0.250, netR/tr **−0.795** |
| **HTF-relaxed** (Break/Trend/Donchian) | n=29, WR 0.483, netR/tr −0.179 | n=43, WR 0.209, netR/tr −0.232 |
| phase-dep (AlBrooks2ndEntry) | n=10, **WR 0.100**, netR/tr −0.362 | — |

**판독(정직화):**
1. "36%" 전제 방향성 성립(paper 0.387). **추세·회귀 양 코호트 다 net-음수** = 시스템 전반 출혈(추세 전용 아님). 회귀 ZoneScenario 단독 −24.19R(n=90) = 최대 출혈원.
2. **RC-1 = 방향 지지·paper 미확정.** Day15m(유일 HTF-robust) 양 venue 일관 최선 = HTF 가설 지지. 그러나 **paper에선 HTF-less가 +net-R(n=14)** 이고 엔진당 n=2~9 극빈. testnet HTF-less −0.795는 **가짜SL 무효**(Scalp1m −1.025/tr = testnet 아티팩트, [[feedback_backtest_vs_testnet]]).
3. **RC-2 = 표본무관 확실**(산술). **paper 최악 = AlBrooks2ndEntry(WR 0.10, n=10)** = '마틴게일성 재진입' 약점 실증.
4. **신규 S2**: EV 게이트 p_win 소스 = `resolve_active_venue()` = **binance_virtual**. win_prior 정직화 lock 주석은 "페이퍼 회계 기준"이라 명기 = **문서-코드 불일치**. 문헌값 복귀 시 가짜SL testnet 승률을 EV가 소비(현재 k5000이라 무해). → p_win 소스를 paper로 고정하거나 명문화 필요.

## 4. 게이트 커버리지 갭 (현 무필터 통과 실패모드)
① 저TF 추세 스캘프 chop 진입 = 완전 무필터(_TF_EXEMPT + 저TF 대체 chop 필터 부재). ② 끝자락 진입 방어 부재(over_extension OFF, 데이터-반증 dormant). ③ 역국면 진입 미차단(trend_phase = 사이즈 축소만). ④ EV 게이트 추세엔진 무력화(un-gate). ⑤ 품질게이트(seq/regime/EV)는 사후필터 — '신호생성 로직 자체 결함' 미포착.

## 5. 개선방향 (Stage-1 이론완성 도리 = 관찰없이 실경로 갈아끼움)
- **L1 (최고확신) — HTF 정렬 게이트 배선**: HTF-less 저TF 추세엔진(Scalp1m·Scalp1mAlma·Day5m·MomentumBurst)에 **Day15m의 `htf_bull`(1h EMA20/50) 패턴 재사용**. Day15m 일관 최선 = 이론+실측 지지. RC-1 직접 처방. 신규 primitive 0(재사용).
- **L2 — RR/fee 재정합**: RR 1:1 엔진(TrendPullback scalp·MomentumBurst·Breakdown scalp) RR목표 상향 or fee floor 배선(`trend_pullback.py`의 `_MIN_SCALP_TP_FACTOR` 패턴을 MomentumBurst에). RC-2 처방(표본무관).
- **L3 (latent 봉합) — MTFConfluenceSwing 로스터 등재** + EV p_win venue 소스 명문화(paper 고정). RC-5·신규 S2 처방.
- **[불채택] over_extension 재활성** — 내부 실측이 이미 enforce 반증([[project_over_extension_enforce_refuted]]). 외부이론 지지에도 내부 데이터 우선(0-G).

## 6. 잔여 위험 / 미확정
- **데이터 극빈**: paper 추세 코호트 n=62(엔진당 n<10). per-engine 근본원인 robust 확정·개선 검증 **불가** → 개선은 이론주도(Stage-1), 검증은 데이터 축적 후(Stage-2). 대표님 지시 "완성후 실측→차단 재도입"의 실측은 데이터 dependency.
- 검수 미완: 본 진단은 read-only breadth. L1~L3 구현은 review_priority(gate_policy·entry·signal) → 2-lens REFUTE(safety+quant)+/indie-review 필수.
- 미검증 외부수치(1-5m 돌파 70-80% fail·Turtle 30-40%·pullback 감소율 등) = blog/curve-fit or 상이 자산·TF. 방향성만 채택, 파라미터 load-bearing 금지.

---

## 7-C. L3 (latent 봉합 + 학습 venue 교정, 2026-07-06 — 대표님 판정)

**L3-a — MTFConfluenceSwing 추세 로스터 등재(RC-5)**: `win_prior._EV_TREND_EXTRA_DEFAULT`에 추가 →
EV에서 revert prior(0.55) 오분류 제거(is_trend_following=True, setup_win_prior=trend). 1-line + 주석.

**L3-b — 학습 venue = paper 고정(신규 S2 봉합)**: EV p_win·Kelly W가 `resolve_active_venue()`=런타임
binance_virtual(가짜SL testnet net-R, IMP-352)에서 학습하던 것을 `resolve_learning_venue()` 신설(default
paper·env `CRYPTO_LEARNING_VENUE` override·필터OFF=None)로 전환. 전환 지점 = win_prior(EV p_win) +
trade_logger `get_pnl_r_history_by_signal` **모듈+인스턴스 양쪽**(라이브 Kelly=인스턴스) + status mirror.
런타임/리포팅(dashboard·status)은 resolve_active_venue 유지.

**검수(learning_loop 최중)**: 2-lens REFUTE(quant+safety) + /indie-review(deepseek, learning-loop focus).
- ⭐**T1(S2, 양렌즈 accepted)**: 초기 diff가 **모듈레벨(테스트 전용) get_pnl_r_history_by_signal만 전환**,
  라이브 Kelly=**인스턴스 메서드(trade_logger.py:1449)** 미전환 → EV(paper)/Kelly(bv) 이원화 상존.
  **봉합 완료**: 인스턴스도 resolve_learning_venue + 가드 테스트(런타임 bv→학습 paper 확증·롤백 검증).
- **T5(S2, 양렌즈)**: self_evolution(weapon_weights)·data_rollup·attribution 등 다른 학습경로 미전환 =
  학습소스 부분 이원화 → **✅ 후속 완료(아래 7-D)**.
- T2(死나선)·T3(test-compat)·T6(lookahead)·T7(롤백) = rejected(견고). indie "lookahead S0" = 오탐(2-lens 반증).
- **S0=0**. pytest **6011 passed**(+resolve_learning_venue·T1 가드).

## 7-D. T5 follow-up 완료 — 학습경로 venue 전수 통일 (2026-07-06)

resolve_learning_venue(paper)를 **전 학습·성과분석 경로**로 확장: `data_rollup`·`self_evolution`(×2)·
`threshold_advisor`·`attribution`·`weekly_review`·`daily_self_review` 6파일 15건 전환. 유지(런타임)=display
(dashboard·status)·position 회계(trade_logger merge/gross)·diagnostic scripts.
**검수(learning_loop 최중, 2-lens REFUTE)**: **S0=0·S1=0, U1~U5 전 반증**(양 렌즈). ⭐U1 검증=weekly/daily 는
순수 display 아니라 self_evolution_scheduler(Loop C)·improvement_proposer 학습 입력→paper 정합. **이원화 0**
(weekly가 paper positions 1회 구성→attribution 전달). test-compat byte-identical, pytest **6011**.

⚠️ **즉효 낮음(의도)**: paper trend 표본 극빈(TrendPullback n=3·Day5m n=2 < min_sample 20) → Kelly=fallback·
EV=prior 폴백(안전). 즉 올바른 아키텍처지만 paper 데이터 축적하며 활성화(= "완성후 실측" 정합). 봇 paper
가동으로 데이터 쌓여야 학습 실효. **Stage-2 실측 = 대표님 봇 가동 몫.**

---

## 7-B. 구현 (대표님 판정 = L1+L2 함께 "구조 완성", 2026-07-06)

**L1 — HTF 정렬 게이트 (RC-1 처방)** — 저TF 추세엔진에 1h EMA20/50 정렬 필터:
- 공용 헬퍼 `_common.py:htf_trend_bias(candles_1h)` → long/short/None(1h<50봉 or flat=fail-open) + `lowtf_htf_align_enabled()`(env `CRYPTO_LOWTF_HTF_ALIGN_ENABLED` default ON). 패턴 SSOT=Day15m.
- 배선: **Scalp1m·Scalp1mAlma·Day5m** (side 결정 후 `if b is not None and side!=b: return None`). ⚠️MomentumBurst는 이미 1h EMA 정렬 보유 → L1 제외(실코드 확인).
- ⚠️latent lock(§3-J, 검수 T3): 헬퍼는 **추세추종 전용** — reversal 엔진 재사용 금지(docstring 명시).

**L2 — scalp TP resolver SSOT + fee floor (RC-2 처방)** — 하드코딩 RR 1:1(breakeven 50%) 봉합:
- `trend_pullback.py`·`breakdown_signal.py` scalp 블록: 하드코딩 1R/2R → `risk × (tp1_mult/sl_mult)`(swing이 이미 쓰던 동일 공식, resolver SSOT). fee floor 유지.
- `momentum_burst_signal.py`: resolver로 `_rr1/_rr2` 산출 + **fee floor 신규 추가**(기존 부재). SL=1.5ATR 유지(무차원 RR 비율을 실 risk에 적용).
- 불변식 감사: 전 scalp 셀 `tp1_mult≥sl_mult` → **rr1≥1 보장**(TP가 1R 아래로 회귀 불가). BTC scalp rr1=1.2·ETH 1.385(breakeven 50%→45%/42%).

**검증(완료 게이트):** `pytest 6009 passed` (신규 HTF 게이트 테스트 8 + momentum geometry 2). 2-lens 적대검수(quant+safety REFUTE, T1~T8): **S0=0·S1 accepted=0·apply_now**(양 렌즈). 반증 성공=lookahead(forming봉 드롭)·short 부호·fail-open producer(live 100봉/backtest 60봉 공급)·downstream(blended_rr 동적산출). 보완 반영=T3 helper 추세전용 lock·T5 momentum RR 의미·T7 fail-open 주석 정직화(문서, 로직 무변경). indie-review(로컬 deepseek 7b)=컨텍스트 한계로 무산.

**⚠️ 잔여/미확정 (Stage-2):**
- **실측 검증 = 데이터 축적 후**(대표님 지시 "완성후 실측"). 진단 paper cohort는 **게이트 前 데이터** → L1 후 트렌드 WR 변화는 봇 ON 재측정 필요(검수 T7 지적).
- **EV 게이트 차단 재도입**: L1로 WR 개선 실측 확인 후 `win_prior` 문헌값(PRIOR_TREND 0.40·k150/70) 복귀 = 그때(RC-3).
- **T3 방향게이트 도리 판정**: 검수 quant=uncertain·safety=rejected(per-engine eligibility, Day15m 선례). 대표님 판단 항목으로 surface(env-gated 가역).
- EV p_win venue 소스=binance_virtual(가짜SL) 신규 S2(§3 판독 4) — 미봉합(별도 트랙).
