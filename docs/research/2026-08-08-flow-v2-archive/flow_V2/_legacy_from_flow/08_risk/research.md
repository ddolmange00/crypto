---
type: research
status: active
updated: 2026-07-05
component: risk
tags: [crypto, risk, research]
---

# 08_risk — 자료조사·근거

> 리스크 게이트·사이징·재검증 루프의 설계 근거. 실코드·문헌·백테 근거 누적. 구 flow/risk/risk/research.md distill(유실 0).

## A. Fractional Kelly — 포지션 사이징 (exa: NexusFi, kxccex, Duke/Harvey)
- **Full Kelly 금지 합의**: full Kelly risk-of-ruin ≈ 20~43%. Half Kelly(k=0.5) → ruin 1.5~12%(성장률 ~25%↓, 변동성 ~75%↓)="sweet spot". Quarter Kelly(k=0.25) → ruin <1%. 성장률은 k에 선형, 드로다운 위험은 지수 → fractional 압도적 유리.
- **크립토 perp = quarter Kelly가 working ceiling**(kxccex desk): win-rate/payoff 비정상성 · leverage 증폭 · tail event.
- ⭐**상관 포지션은 Kelly 독립성 위반** — long BTC + long ETH 동시 = 독립 베팅 아님 → 합산 노출 과대사이징. 수정 = (a)결합 포지션 Kelly 또는 (b)양쪽 분수 축소. → `correlation_guard`(ρ≥0.80 동방향 차단)와 직결, **√N_eff haircut** 확장 가능.
- ⭐**Kelly는 target 아니라 ceiling으로**: `f=(bp−q)/b`, 추정오차 보호 위해 산출값을 상한으로. → 현 구현(kelly_sizing.py `risk=min(scaled,cap)`)이 정확히 ceiling 패턴.
- **CRYPTO 현황**: Half Kelly(×0.5)+5% cap — 합의(half~quarter)와 정렬. 단 5% cap > per-trade 1.5% 하드캡 → 실효 천장은 RiskEngine 1.5%(의도된 천장, previously-adjudicated "재flag 금지").

## A'. 그레이드→사이즈 §a Kelly 정밀화 근거 (Exa 2026-06-28, GRADED §a)
- **Full Kelly 는 추정오차에 brittle** — 검증도에 따라 half~tenth Kelly. [AI Fin Hub; Browne-Whitt Bayesian Kelly; Optimal Betting Under Parameter Uncertainty]
- ⭐**Cross-over rule(정량)**: p̂ 가 Beta posterior 이고 유효표본 < ~300 paired 이면 **eighth-Kelly(0.125×)** 가 생존 디폴트, 더 검증되면 quarter(0.25×). MC(p0.54/b1.15/500): quarter=median 11.7x·ruin 0.6%, eighth=median 3.7x·ruin 0% → 불확실한 edge 는 작게가 생존을 산다.
- **함의**: 등급=edge 검증도 proxy. 고등급=검증된 큰 edge→큰 분수. **소표본 shrinkage**(James-Stein: 등급별 edge→글로벌 prior 축소)로 소표본 노이즈 증폭 차단. = kelly_sizing confidence_frac 개편(hard min_sample cutoff 대체).
- 출처: aifinhub.io kelly-with-uncertain-edge · finance.martinsewell.com BrWh96 · researchgate Optimal Betting Under Parameter Uncertainty.

## B. Volatility Targeting (exa: Keel, StockAlpha, Duke PDF)
- **공식**: `position_scale = target_vol / realized_vol`(역스케일). realized vol = rolling N일 σ×연율화. 크립토 lookback 20일, 전통 60일.
- **근거 = 변동성 자기상관**: 고변동 군집 → 정적 사이즈는 고변동 과위험. vol-target 상쇄(Sharpe↑·DD 평탄).
- **가드레일**: exposure floor(10~20%)·cap(1.2~1.5×)·weight-clipping(±10pp)·최소 보유기간·crash-gap 비상프로토콜.
- **CRYPTO 현황**: vol_target_sizing 이산버킷(panic 0.55<normal 1.00<calm 1.15), clamp[0.40,1.25] — floor/cap 정렬. default observe. backlog: vol_state 전환 hysteresis(버킷 경계 whipsaw).

## C. Kill Switch / Circuit Breaker (exa: KlawTrade docs)
- **7개 독립 트리거**: consecutive_losses(5)·daily_loss(−3%)·weekly_loss(−7%)·max_drawdown(−15%)·vix(35)·max_positions(10)·system_errors(3회/5분).
- **trip 시퀀스**: halt → optional flatten → alert → cooldown(60분) → log. **자동 재개 없음 — 인간 검토 필수**.
- **CRYPTO 현황**: kill_switch = entry_only/all_block 2모드 + freq-kill + disk 영속. daily/consec-loss = risk_engine.py:271-274. ⚠️**갭: weekly_loss·max_drawdown(peak) breaker default 미가동**(live_drawdown_monitor default OFF) → backlog 1순위(안전강화).

## D. Correlation / Portfolio Heat (exa: Thrive)
- **correlation-adjusted heat**: nominal heat(개별 risk 합) vs correlation-adjusted heat(실제 포트 risk). "20% 분산"이 고상관 시 실효 20% 단일위험. 클러스터·beta·max potential loss.
- **상관은 스트레스 시 급등**(정확히 분산 필요한 순간) → 실시간 상관행렬.
- **CRYPTO 현황**: correlation_guard(side-aware ρ≥thr) + portfolio heat(risk_engine.py:365-421, Σ(mark−SL)·qty/equity). 단 heat은 **선형합(상관 무시)** → backlog: correlation-adjusted heat.

## E. Liquidation / Leverage buffer (exa: Coinbase, MetaMask)
- liquidation = 마진 < maintenance margin. 저레버리지가 최선 방어(3x ≪ 10x). liquidation buffer·SL·분산.
- **CRYPTO 현황**: risk_engine._evaluate_entry liquidation_buffer = 1/leverage ≥ 0.05(10x=0.10 통과). funding-기반 de-risk 미구현 → backlog.

## ⭐ 재검증 루프 근거 (GRADED §b projected-heat, Exa 2026-06-28)
- **constant-maximum-loss**: tranche 추가마다 stop 타이트닝 → 총위험 budget 이하(= leg_risk_budget Σrisk=budget). [position management SOTA]
- **projected-total heat 필요성**: 현 heat 산정이 current+new order 만 → 여러 add 누적 시 숨은 레버리지. add 완료 기준(projected) 산정이 마틴게일/숨은 레버리지 차단. → risk_engine.py:366 개편.
- **latent 확인(실코드 0-A)**: add-on leg 은 `submit_order_with_risk_gate`(position_monitor.py:1420/1715/1838) 경유 evaluate_order 재통과(개별 order per-trade 1.5% cap 재검) — 그러나 heat 은 add-완료 projected 기준 아님 = 청산가 이동 미검증 latent(structure.md §7).

## 감사 findings (구 flow #9 distill — accepted 전부 S2/S3)
- **S2 Kelly cap 비대칭**(kelly 5% > per-trade 1.5%, 강신호 기각·과대사이징 아님) — RiskEngine 1.5% = 의도된 천장. Codex MCP oversize 불가 HOLDS.
- **S2** event_reduce None-branch 게이트우회(다른 컴포넌트 execute) · shared tmp atomic_io(infra) · live_dd peak 미영속(default OFF) · SEQ momentum/drift dormant · fee_edge taker-cost 과대계상(보수).
- **S3** tp_policy backtest-only · SEQ side exact-match(latent) · portfolio-heat default OFF(by-design).

## 생성적 아이디어 (구 #9 ranked, hype 판정)
| # | 아이디어 | hype | hook | 게이트 |
|---|---|---|---|---|
| 1 | weekly-loss + max-DD(peak) breaker | LOW(prop-desk 표준) | risk_engine 영속 payload + 게이트 | 안전강화 高 |
| 2 | correlation-adjusted heat(√N_eff shrink) | MEDIUM | `_current_heat` scale risk_engine.py:409 | 설계완성→live |
| 3 | correlated Kelly haircut 1/√N_eff | MEDIUM | executor `_compute_combined_mult` | order-path→대표님 |
| 4 | Kelly cap을 RiskEngine ceiling과 정렬 | LOW | executor 사이징 | order-path |
| 5 | SEQ momentum/drift 축 live 배선 | LOW hype·高 value | executor SEQ | observe-diff 선행 |
| 6 | live_drawdown_monitor peak 디스크 영속 | LOW | live_drawdown_monitor | default OFF→enable |
| 7 | funding-spike 선제 de-risk | LOW/legit | reduce_only 경로 재사용 | liquidation→quant |
| 8 | maker-aware fee_edge cost | LOW-MED | fee_edge_gate | order-path |
| 9 | kill state cooldown_until | LOW-MED | set_kill payload | 안전강화 |
| 10 | regime gate → 연속 size-taper | LOW/legit | RegimeFitDecision | 중복권위 정리 선행 |

## 미해결·후속
- projected-total heat 임계·Σ위험 불변식 수치 = GRADED §b prior + 봇ON cohort 정합(Stage-2).
- Kelly confidence_frac n 임계(~300)·shrinkage 계수 = 문헌 prior 후 실데이터 정합(0-A, design-first-data-last).

## 2026-07-05 — 외부 SOTA 교차검증: Kelly 1차출처·vol targeting·상관 (전면 감사 자료조사 트랙)

- ⭐**MacLean-Thorp-Ziemba 1차 논문 직접 대조**(§A 기존 서술 정밀화): full Kelly 는 "성장률-최적, 단 추정 정확할 때만". 평균 추정오차가 분산·공분산 대비 **20:2:1 로 치명적**, **overbetting > underbetting**(비대칭 — 과대가 과소보다 훨씬 비쌈), 2×Kelly = 무위험 성장률로 붕괴. half-Kelly(δ=−1) = 성장 ≤25% 희생으로 음성장 보호. ⚠️ "half=75%성장/25%분산" 수치는 2차 근사이며 **MTZ 1차는 "half Kelly 도 대drawdown 잔존" 경고 — "half 면 안전" 인용 금지**. drawdown↑→fraction↓ 결합은 1차 확인. 출처: [MacLean-Thorp-Ziemba(Berkeley)](https://www.stat.berkeley.edu/~aldous/157/Papers/Good_Bad_Kelly.pdf) · [Kelly 원식](https://en.wikipedia.org/wiki/Kelly_criterion) · [불확실성 하 Kelly 시뮬](https://matthewdowney.github.io/uncertainty-kelly-criterion-optimal-bet-size.html). → **현 Half-Kelly 0.5 + cap 유지 판정**(quarter 도 이론 정당하나 성장 희생 비용 — 0.5 = 합리적 중앙값).
- **Vol targeting = "항상 유효" 아님**(§B 보강): Sharpe 개선·MDD 감소 실증 다수(예: MDD −30.8%→−13.8%)이나 글로벌 주식시장 실패·drawdown 악화 사례 존재(Conditional Volatility Targeting). Kelly f*=μ/σ² 와 구조 정합(둘 다 σ² 반비례)이나 **정량 결합 공식은 미검증** — vol_target×kelly 곱 결합 시 이중 감쇠 여부는 자체 검증 필요. 출처: [Man Group](https://www.man.com/insights/the-impact-of-volatility-targeting) · [Conditional Volatility Targeting(FAJ)](https://www.tandfonline.com/doi/full/10.1080/0015198X.2020.1790853).
- **상관 관리 합의**(§D 보강): 동일방향 고상관 동시진입 = 실질 단일 베팅 — binary veto 보다 **연속 risk-contribution 감쇠**가 학술 정합. 단 correlation_guard 는 안전가드라 binary BLOCK **유지 위에 가산**(제거 아님) — F4/P3-4 인접, defer 가능.
