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
