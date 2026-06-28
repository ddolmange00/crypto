# 그레이드-차등 진입 + 포지션 생애주기 — 구현급 딥 스펙 (2026-06-28)

> 상위 설계 = `GRADED_ENTRY_POSITION_LIFECYCLE_DESIGN.md`(비전·아키텍처·역행 결정로직).
> 본 파일 = 그 4개 하위컴포넌트(a~d)의 **구현급 딥 스펙**(공식·수치 prior·실코드 매핑), 각 외부 딥서치 grounding.
> 작성 방식: `/loop` 로 a→b→c→d 순차 딥서치+설계. 대표님 수동규칙은 *참고*(전문 리서치 우선, 노이즈 배제).
> 봇 OFF·testnet/paper. 수치=문헌 prior(0-A), 실데이터 정합=Stage-2.

---

## §a. 그레이드 → 사이즈 연속 매핑 (0-fill 해소 + 차등 비중)

### 문제
현재: 이진 게이트(score≥64 pass/fail) → score 6~34 vs cutoff 64 → 100% 차단(0-fill). grade_sizing 은 A+1.2/A1.0/B0.75/**C0.0(차단)** 3-tier 이산.
목표: **연속/세분 등급 → 비중(risk_pct)·배율(leverage) 단조 매핑.** 낮은 등급도 *scout 사이즈*로 진입(차단 아님), -EV 하드플로어만 컷.

### 딥서치 grounding (Exa 2026-06-28)
- **Full Kelly 는 추정오차에 brittle.** 표준 문헌은 검증도에 따라 **half ~ tenth Kelly** 사용. [AI Fin Hub "Kelly with Uncertain Edge"; Browne-Whitt "Bayesian Kelly"; "Optimal Betting Under Parameter Uncertainty"]
- ⭐ **Cross-over rule(정량)**: p̂ 가 Beta posterior 이고 *유효표본 < ~300 paired* 이면 **eighth-Kelly(0.125×)** 가 생존 디폴트, 더 검증되면 quarter(0.25×). MC(p0.54/b1.15/500): quarter=median 11.7x·ruin 0.6%, eighth=median 3.7x·**ruin 0%**. → *불확실한 edge 는 작게* 가 생존을 산다.
- **함의**: 등급=edge 검증도의 proxy. 고등급=검증된 큰 edge→큰 Kelly분수, 저등급=노이즈 edge→작은 분수. **소표본 shrinkage**(James-Stein류: 등급별 edge 를 글로벌 prior 로 축소)로 소표본 노이즈가 사이즈로 증폭되는 것 차단.

### 설계 — 3층 곱(기존 `_compute_combined_mult` 확장)
`risk_pct = base_risk × grade_size_mult × kelly_confidence_frac`, 그 후 hard cap.

1. **score → grade (연속화·cutoff 폐기).** classify_grade 의 binary cutoff 제거. score 를 **분위수 기반 등급**으로(절대 64 아님 — score 분포가 6~34라 절대문턱 무의미). 등급 경계는 funnel 누적 분포의 분위수(예 상위 10%/30%/60%/그외)로 — *상대* 등급. -EV 하드플로어(RR<1·coord·min_sl·risk·kill)만 진입 차단.
   - 0-A: 절대 score 의미가 회복되기 전까지(엔진 스케일 정합=별도 작업) **분위수 등급**이 안전(스케일 무관).
2. **grade → size_mult (연속 단조).** 이산 3-tier → 연속. prior 곡선(문헌 fractional-Kelly 단조):
   - A+(상위~10%): 1.0×(full half-Kelly 허용) · A(~30%): 0.7× · B(~60%): 0.5× · C/scout(그외, -EV 아님): **0.25×(eighth-Kelly scout)** · -EV: 0(컷).
   - 대표님 택 "중도": B↑ 정상비중, C=scout 소액, D이하(=−EV 근처)만 차단.
3. **kelly_confidence_frac (소표본 shrinkage).** 등급별 net-R 표본 n 으로 Kelly 분수 조절: n≥~300 → quarter(0.25), n<~300 → eighth(0.125), n<min_sample(20) → fixed scout(현 fallback). edge 는 글로벌 prior 로 shrink(Beta posterior 평균). [cross-over rule 적용]
4. **hard cap 보존**: per-trade ≤ `kelly_max_pct`(5%), `_resolve_combined_mult_clamp`, heat/concurrent/correlation/dup/liquidation_buffer 전부 유지.

### 실코드 매핑
- `engine/decide/grade/grade.py classify_grade` — binary cutoff → 분위수 등급 분류(allow_entry 는 -EV 하드플로어만 False).
- `engine/execute/execution/grade_sizing.py` — 3-tier 이산 → 연속 곡선 + scout tier(C≠0).
- `engine/risk/risk/kelly_sizing.py` — confidence_frac(n→quarter/eighth) + shrinkage 층 추가(현 hard min_sample cutoff 대체).
- `engine/execute/execution/executor.py _compute_combined_mult` — grade_factor 를 위 연속 곡선으로, kelly_factor 에 confidence_frac.
- funnel(`score_funnel`/`entry_decisions`) — score 분위수 분포 산출(등급 경계 데이터 정합=Stage-2).

### 안전·검증
- order-path/risk/사이징·learning → `/codex-safety`+`/codex-quant`(또는 deep-review) + 2-lens REFUTE.
- lookahead 주의(§6): 등급별 edge·Kelly history 가 *미래 청산결과*를 진입사이징에 누설 금지(net-R cohort 시점성).
- 0-fill 회귀가드: 분위수 등급이 전 분포 차단하지 않음을 테스트(최소 scout tier 항상 진입가능, -EV 제외).
- ⚠️ 등급 경계 *수치*(분위수·n 임계·곡선 계수)는 funnel 데이터 정합 후 확정(맹목 임계 금지 — design-first-data-last).

### Stage 구분
- Stage-1(지금): cutoff 폐기 + scout-tier 연속곡선 *구조* 도입(0-fill 해소). 곡선 계수=문헌 prior.
- Stage-2: 분위수 경계·n 임계·shrinkage 계수 실데이터 정합 + conviction 연속화(AUC 검증 후).

> 출처: aifinhub.io/articles/kelly-with-uncertain-edge-quarter-vs-eighth · finance.martinsewell.com BrWh96(Bayesian Kelly) · researchgate Optimal Betting Under Parameter Uncertainty · (기존) MacLean-Thorp-Ziemba Half Kelly.

---

## §b. Scale-in 레벨 수학 + Blended-Avg RR 게이트

### 문제
"테제 살아있을 때 계획된 평단(scale-in)"을 **어디에·얼마씩·언제** 넣을지의 정량. 대표님 핵심 우려:
"추가했다 바로 손절나면 안 타느니만 못함." → 추가가 평단을 SL 에 너무 붙이면 조기손절 = 자멸.

### 딥서치 grounding (Exa 2026-06-28)
- **가중평균 진입가 = scale-in 수학의 토대**: `avg = Σ(lot_i × price_i) / Σ lot_i`. 새 leg 가 클수록 평단이
  현재가/SL 쪽으로 크게 이동 → "minor retracement 가 수익거래를 손실로" → **조기 stop-out**. [QuantStrategy
  "Math Behind Pyramiding"]
- ⭐ **Decreasing(테이퍼) 모델이 정석**: lot 2.0→1.0→0.5. *평단을 덜 움직여* SL/break-even 과 논리적 거리 유지
  → 조기손절 방지(=대표님 우려의 정확한 수학적 해법). Equal-unit/increasing 은 평단 급이동·위험증폭. [동]
- **그리드/마틴게일 EA 실패원인 = exposure collapse**(무한 등간격 추가, 캡 없음). 안전=**구조-레벨 배치(등간격
  그리드 아님) + 총노출 하드캡 + 테이퍼**. [MQL5 "Why Most Grid EAs Fail"; FxShare "Mathematics of Exposure Collapse"]
- ⚠️ 메모리 주의: blended-avg RR 게이트가 과거 fill≈0 의 정곡이었음(평단기준 RR 게이트가 너무 빡세면 진입봉쇄).
  → 게이트는 *scale-in leg 품질*만 판정(초기진입은 §a 등급으로), -EV 만 컷.

### 설계
**B1. 레벨 배치 = 구조좌표(등간격 그리드 절대 금지).**
- enter1 = zone band 접점(현 zone_scenario), enter2 = *다음 더 깊은 구조 지지/저항*(sr_levels) — ATR배수·고정%
  간격 아님. 구조가 없으면 enter2 없음(단일 leg). [그리드 실패 회피 = 구조 앵커]
- 불변식(기존 zone_scenario): `enter1 > enter2 > structural_sl`(long). enter2 는 SL *위* → 추가해도 컷까지 room.

**B2. 테이퍼(분할비율) = decreasing.**
- leg 비율 prior: 2-leg [0.6, 0.4] 또는 [0.67, 0.33](enter1 큼). 3-leg(스윙) [0.5, 0.3, 0.2]. *증가형 금지*.
- 단 **leg_risk_budget Σrisk 고정**과 reconcile: 테이퍼는 *명목 비율*, 총 risk(Σ|entry_i−SL|×qty_i)는 초기 예산
  ≤ 유지. = decreasing 명목 + 총위험 캡 동시.

**B3. Blended-Avg RR 게이트(평단 기준).**
- 평단: `avg = Σ(qty_i×price_i)/Σqty_i`. 게이트: `RR_blended = (TP − avg)/(avg − SL) ≥ RR_min`(long).
- **적용 시점·강도(메모리 fill≈0 교훈 반영)**: 초기 enter1 진입은 §a 등급이 판정(여기서 RR 빡센 컷 금지).
  enter2 *추가 시점*에만 blended RR 재계산 → 추가 후 RR 이 RR_abs_min(=1.0, 수학적 -EV 선) 미만이면 **추가 보류**
  (초기 포지션은 유지). 즉 게이트가 *진입을 막는 게 아니라 나쁜 추가를 막음*.
- 추가는 RR 을 *개선 또는 유지*할 때만(평단 내려가며 TP 거리 늘고 SL 거리 줄어듦의 순효과 +).

**B4. "추가 직후 손절" 차단 불변식 (대표님 우려).**
- 추가 후 `avg − SL ≥ k × noise_floor`(min_sl_pct 재사용, k≥1) — 평단이 SL 노이즈권 안이면 추가 무효.
- 추가 후 SL 은 no-retreat(평단 방향 상향만, 후퇴 금지).
- 추가 횟수 캡: 단타 ≤1 / 스윙 ≤2~3(대표님 prior, §d 에서 trade_style 분리 확정). 총 qty ≤ 2× 초기.

### 실코드 매핑
- `engine/execute/execution/ladder_plan.py` — 레벨 배치(구조좌표)·테이퍼 비율. 현 dormant 실발주 활성(§P2).
- `engine/execute/execution/leg_risk_budget.py` — Σrisk 고정 + 테이퍼 명목비율 reconcile.
- `engine/execute/execution/leg2_placement.py` — enter2 구조 지지선 선택(이미 존재).
- **신규** `blended_avg_rr_gate` — 평단 RR 재계산(추가 시점), 설계만 존재(`9c22af3`)→구현. compute_rr/grade_from_rr SSOT 재사용.
- `engine/observe/analysis/zone_scenario.py` — enter1>enter2>SL 불변식(존재) + B4 noise 거리 가드 추가.
- `engine/manage/manage/pyramiding_engine.py` — scale-in(손실측, 테제생존) 분기(현 불타기/수익측만).

### 안전·검증
- order-path/risk → `/codex-safety` + 2-lens REFUTE. 마틴게일 차단 테스트(테제무효화 시 추가차단·총노출캡·평단 SL거리).
- 그리드-failure 회귀가드: 등간격 무한추가 불가(구조레벨 한정·횟수캡·Σrisk캡) 테스트.

### Stage 구분
- Stage-1: 레벨 배치·테이퍼·blended RR 게이트·불변식 *구조* 구현(prior 비율). ladder 실발주 활성.
- Stage-2: 테이퍼 비율·RR_min·k·횟수캡 실데이터 정합(cohort).

> 출처: quantstrategy.io Math-Behind-Pyramiding(lot-size·avg-price·decreasing) · nexusfi Scaling-In-Out Playbook ·
> mql5.com/21833 Why-Grid-EAs-Fail · fxsharerobots Mathematics-of-Exposure-Collapse · tradingrisklab Multiple-Entries.
