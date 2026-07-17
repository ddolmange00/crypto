---
type: session_result
date: 2026-07-18
slice: stage2-21 (H3a)
component: 03_strategy, 04_scenario, weapons
tags: [crypto, flow_v3, stage2, A5, BM2, H3a, organ]
---

# Stage 2 슬라이스 21 — H3a: A5_htf_day_pullback + BM2_vol_contraction_scalp (+ organ 2종)

## [원인/목표]
H3 조사(`session_20260718_stage2_slice21_h3_research.md`)에서 "gap ∅" 반증 후 분할된 첫 묶음 — 즉시 이식 가능 판정된 A5(Day15m HTF pullback)와 BB/스퀴즈 organ 1종만 필요한 BM2(VolCon 스퀴즈 돌파).

## [수정 내용]
- organ 가산(`strategy/pattern_primitives.py` — **git diff 실측 138 insertions·삭제 0**, 기존 함수 무변경): `bollinger_bands`(population std)·`bollinger_bandwidth_series`(스퀴즈 width 히스토리)·`prior_window_mean_volume`(trigger 제외 mean). L4 로컬 `_bollinger`·기존 `median_volume` 소비자 무접촉(이원화 방지, L4 흡수는 이관 노트).
- `weapons/A5_htf_day_pullback/`: 1h EMA20/50 bias + 15m EMA20 pullback(tol 0.010) + prev.high/low 돌파 트리거, SL=min/max(prev,trig)∓0.5×ATR. BOTH. regime={TREND,TRANSITION}.
- `weapons/BM2_vol_contraction_scalp/`: BB(20,2σ) width 스퀴즈(0.55×avg20) + 밴드 돌파 + 1h EMA 정렬 + RSI 78/22 + vol 1.5×prior-mean, SL=max/min(recent5, close∓1.5ATR, BB mid)+ATR fallback. BOTH.
- entry = **IMPULSE_LEG break-leg 밴드**(깨진 레벨→트리거 종가, BM1과 동일 의미) — retest-limit 계약(E-TC). 로스터 **14 ACTIVE**.
- 검수 보완: ①BM2 allowed_regimes → {RANGE,TRANSITION,TREND}(UNKNOWN만 배제, 3중 소스 일괄+테스트) ②`prior_window_mean_volume` docstring 거짓 parity 주장 정정.

## [영향 범위]
V3 트리 한정: organ 가산 + 무기 2패키지 + 로스터 테스트 4파일 + 신규 테스트 2파일. execute/risk/infra/L4/기존 무기 무접촉(git 확인).

## [검증 결과]
- 2렌즈: **grok 독립 + quant-reviewer(opus) 모두 S0=0·S1=0**(quant는 4방향 SL 기하 손계산 전부 건전·fail-closed 확인. grok S1 주장은 quant 동일 사실 S3 분류 → lead 판정 S2=문서 결함).
- pytest tests/auto_trade / compileall / safety — 보완 포함 최종 수치는 커밋 메시지 참조(전부 EXIT 0).

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | volume baseline: legacy volcon=trigger 포함 vs V3=제외(게이트 소폭 완화) + docstring 거짓 parity | grok S1·quant S3 | **S2 accepted(문서 결함)** | 구현 유지(자기참조 제거=표준 RVOL·`_common.py:55-65` 계열 통일), docstring 정정 |
| 2 | BM2 regime {RANGE,TRANSITION}이 1h EMA 정렬 조건과 잠재 모순(TREND 배제 = 과차단) | grok S2 + lead §3-J | **accepted** | 3-regime 확장(UNKNOWN만 배제), 3중 소스 일괄+테스트 |
| 3 | break-leg entry: BM2에서 구조 SL이 레그 안이면 REJECT(legacy 시장가 대비 발화 소실) | grok S2·quant S2 | accepted-as-intended | V3 retest 계약의 fail-closed 결과(기하 오류 아님 — quant 4방향 검증). **페이퍼 관찰 항목**: retest 미발생 시 미체결로 fill rate 하락 |
| 4 | BM2 스퀴즈 current 창 = trigger 제외(legacy는 포함) | grok S2 | accepted-as-intended | closed-bar 규율 문서화 완료 |
| 5 | noise_buffer=0 wick-graze 편향 | grok 제기 | **REFUTED(quant)** | invalidation evaluator = close 기반, buffer 미소비. L2 하드구조 SL 선례 동일 |
| 6 | noise_buffer 필드 전 무기 런타임 미소비 | grok S3·quant 확인 | latent 기록 | 소비자 배선 시(Stage 3) 의미 확정 필요 |
| 7 | BM2 flow detector side가 structure와 동일 소스(독립 표 아님) | quant S2 | latent 기록 | 결정적(분기 위험 0) — 2-evidence 의미론 주석 수준 |
| 8 | A5/BM2 지표 창 prior-only vs legacy full(경계 근처 발화 갈림) | grok S2·quant 확인 | accepted-as-intended | RF1 규율 승격 — parity PARTIAL로 정직 기록 |
| 9 | 심볼별 sl_mult 붕괴(단일 1.5)·ToD baseline·div 가산 미이식 | grok S3 | defer | 캘리브레이션/후속 소관(문서화 완료) |
| 10 | 경계 픽스처가 정확 경계 아님(스퀴즈 0.55·vol 1.5×) | quant S3 | defer | 메커니즘은 검증됨 — 후속 커버리지 |

**S0 잔존: 없음**(양 렌즈 일치). pattern_primitives 가산성 = lead git diff 실측 확정.

## [남은 위험 요소 / 이관]
- **페이퍼 관찰 2건**: ①retest-limit fill rate(강모멘텀 돌파 미체결 — 양 렌즈 수렴) ②volume baseline 완화의 발화 빈도 영향.
- noise_buffer 소비자 부재(#6) — Stage 3 배선 시 확정.
- H1 CandleRequirement 하드코딩(50/52)이 ema_slow 다이얼 상향 시 silent 무발화(quant latent — fail-safe 방향).
- L4 `_bollinger` → organ 흡수(byte-parity 테스트 존재) — 후속 리팩터.
- G2 gross-RR 바닥·BM7 보류 건은 기존 open 유지.
