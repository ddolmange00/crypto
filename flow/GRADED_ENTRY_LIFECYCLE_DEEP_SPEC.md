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
- `engine/execute/execution/leg_risk_budget.py` — Σrisk 고정 + 테이퍼 명목비율 reconcile. ✅ Σrisk reconcile DONE.
- ✅ `ladder_weights.py` (2026-06-29 **B2 구현**) — decreasing 테이퍼: raw 동적점수를 `[floor, cap]` 선형
  재매핑(구 cap=0.70 직접clamp→증가형 leg2>leg1 허용 제거), cap 하드 0.50(env 상한, leg2≤leg1 불변식).
  `_leg_weights` 정적 default 0.5,0.5→0.6,0.4 + 증가형 swap. quant-lens REFUTE **S0/S1=0**(불변식 수학적 보장).
  S3 defer→Stage-2: normalization 을 도달가능 raw 범위로 재캘리브(동적 변별폭 [~0.32,~0.49] 수축, 안전 무해).
- `engine/execute/execution/leg2_placement.py` — enter2 구조 지지선 선택(이미 존재).
- ✅ `blended_avg_rr_gate.py` (2026-06-29 **구현**) — 평단 RR(B3) + noise(B4) 게이트. `build_ladder_plan` 에 배선:
  leg2 추가가 평단 RR<RR_abs_min(B3) 또는 평단이 SL 노이즈권(B4)이면 `_no`→단일진입 fallback(나쁜 추가만 차단).
  `entry_quality_score.compute_rr` SSOT 재사용. F3 원자성=single-leg→`_position_size` full-budget(2-lens REFUTE 확인,
  leg1 2배위험 refuted). 2-lens 적대검수(safety+quant) **S0/S1=0**, 보완 3건(B4·_tp 분리·rr_min sanitize·B4 음성테스트) 반영.
- `engine/observe/analysis/zone_scenario.py` — enter1>enter2>SL 불변식(존재) + B4 noise 거리 가드 추가.
- ✅ `engine/manage/manage/pyramiding_engine.py` — **P3 결론(2026-06-29)**: 손실측 scale-in 은 *반응적
  add 분기 신설이 아니라*(=마틴게일, deep-spec §b 리서치#1 averaging-down≠scaling-in) **사전계획 resting
  ladder leg2(P2)** 로만. `evaluate_addon`(불타기/수익측)은 R<트리거(손실)에서 차단 유지 = 반응적 물타기
  영구금지(test_p3 음성 lock). 손실측 scale-in = enter2(더깊은 구조지지) resting leg2 가 §6.5 트리로 거버넌스.
- ✅ **P3 §6.5 결정트리 배선(2026-06-29)** — 트리는 *신규 엔진이 아니라* 기존 자산의 거버넌스 레이어로 실현:
  ① 테제무효화→CUT = `position_monitor` ⑤-S4(THESIS_INVALIDATED `_close_full`, live) + **신규 `bot_app/loops.py`
  eager leg2 cancel sweep**(비-SL full-close 도 working/resting leg2 즉시취소 — 데몬-lag 마틴게일 창 제거,
  불변식#3). ② 생존+레벨→scale-in = P2 resting leg2 fill(blended-RR B3 + noise B4 + Σrisk캡 plan-time 검사 +
  paper orphan-guard same-tick). ③ 헷지 = **P4(범위 밖)**. ④ HOLD = 기본. 2-lens(self+indie) + pytest lock.

### 안전·검증
- order-path/risk → `/codex-safety` + 2-lens REFUTE. 마틴게일 차단 테스트(테제무효화 시 추가차단·총노출캡·평단 SL거리).
- 그리드-failure 회귀가드: 등간격 무한추가 불가(구조레벨 한정·횟수캡·Σrisk캡) 테스트.

### Stage 구분
- Stage-1: 레벨 배치·테이퍼·blended RR 게이트·불변식 *구조* 구현(prior 비율). ladder 실발주 활성.
- Stage-2: 테이퍼 비율·RR_min·k·횟수캡 실데이터 정합(cohort).

> 출처: quantstrategy.io Math-Behind-Pyramiding(lot-size·avg-price·decreasing) · nexusfi Scaling-In-Out Playbook ·
> mql5.com/21833 Why-Grid-EAs-Fail · fxsharerobots Mathematics-of-Exposure-Collapse · tradingrisklab Multiple-Entries.

---

## §c. 헷지 발동·해제 엔진

> ⏸️ **보류 (2026-06-29 대표님 결정).** 진입/체결조차 아직 제대로 안 되는 단계에서 고난이도 헷지
> 알고리즘은 노이즈만 낄 수 있다 → **나중에 매매 안정화 후 "매매 스타일 업그레이드" 때 재고**. 메모만 박제.
>
> **⛔ 구현 전 해소 필수 — 구조적 blocker (2026-06-29 검증, action_executor/paper_broker/binance_virtual 실코드):**
> 설계 §c 의 "부분 델타헷지(HR<1, **코어 테제 유지**)"는 **hedge-mode(dualSidePosition=true, 롱+숏 동시보유)**
> 가 전제다. 그러나 현 venue 둘 다 one-way:
> - **binance_virtual 데모 = one-way 확정**(`binance_virtual.py:579-580`, probed 2026-06-04). 반대측
>   reduce_only=False 주문은 코어를 *net-reduce/flip* 할 뿐 헷지 leg 생성 안 함.
> - **paper_broker = 헷지 표현 불가**(`paper_broker.py:261-263` → 반대측 non-reduce 가 `_open_or_add_short`
>   로 라우팅 → 기존 LONG 에 qty 가산 = **포지션 상태 손상**).
> - ⚠️ 따라서 **기존 `HEDGE_SMALL`(action_executor.py:842, LLM action)도 one-way 계정에서 의미 깨짐**
>   (헷지가 아니라 코어 축소/flip). 재고 시 함께 정리.
>
> **재개 시 택1**: (A) 이벤트-스코프 *부분 de-risk* 로 재정의(one-way 즉시 가능: reduce_only 부분청산→이벤트
> 통과 후 재진입, 정의된 unwind=재진입 필수·time-boxed) — 진짜 델타헷지 아니나 "이벤트 스파이크 생존+코어
> 유지" 의도 충족, 저위험. (B) 진짜 hedge-mode 활성(데모 dualSidePosition=true + paper dual-position 모델링
> + one-way 가정 전면 감사) — 설계대로지만 계정모드 변경+대규모 빌드. → 매매 안정화 후 대표님 재결정.
>
> 아래 설계 본문(C1~C4·결정트리·외부 grounding)은 재개 시 출발점으로 보존.

### 문제
대표님: "헷지 잡을 때·안 잡을 때 구분이 생명. 바보같이 하면 손실 2배." → 헷지를 *언제·얼마·언제풀지*의
결정엔진. 손실 영구잠금(procrastination)=손실 2배 트랩 차단이 핵심.

### 딥서치 grounding (Exa 2026-06-28)
- **델타헷지 수학**: 포트폴리오 Δ(Π)=Δ(pos)+n·Δ(fut). 헷지비율 HR=헷지할 포지션 비율, n=-HR·(pos가치)/(fut가치).
  **partial hedge = HR<1**(완전중립 HR=1 = 사실상 청산). 방향성 포지션엔 *부분* 헷지(코어 노출 유지). [XT 기관 헷지 quant]
- ⭐ **이벤트 3단계 = 발동·해제 타이밍의 정석**: macro week(CPI/FOMC)는 (1) 이벤트 *전* IV front-load →
  **pre-event risk control(헷지 ON)**, (2) 발표 *직후* **vol crush** → 방향 drift 해소 → **post-event 헷지 unwind**,
  (3) charm/intraday 정리. = 헷지는 *이벤트 통과 도구*, 발표 후 vol crush 에 해제. [vcalgo CPI/FOMC vol-crush; YMI FOMC systematic; flashalpha event playbook]
- **비용 = funding + basis risk + margin**: 헷지 leg 이 funding 내고 basis 어긋나면 "위험감소 무효"(=손실 2배).
  → **funding-cost 게이트**: 헷지 예상 보호가치 > 헷지 funding·수수료 비용일 때만. [§b Greeks.live 재인용 + XT]

### 설계 — 이벤트-스코프 부분 델타헷지 (defined-unwind 강제)
**C1. 발동(ENTER HEDGE) — AND 조건(전부 충족시만):**
1. 포지션 테제 **살아있음**(invalidated_by_scenario=False). 무효화면 헷지 아닌 **CUT**.
2. **정의된 위협 + 정의된 unwind 트리거 존재**(아래 둘 중 1):
   - (a) **이벤트형**: event_calendar 의 알려진 고임팩트 이벤트(FOMC/CPI) 윈도 임박 ∧ 구조SL 이 이벤트
     예상 변동폭 안(이벤트 spike 가 테제 전개 전 SL 관통 위험). unwind=발표+vol crush 후.
   - (b) **외인 급변형**: 청산 cascade/극단 변동 spike 가 SL 일시 위협 ∧ 코어 테제 구조 유지. unwind=변동 정상화.
3. **funding 게이트**: 헷지 보유기간 예상 funding·수수료 < 헷지로 회피하는 기대손실(SL 관통 확률×손실). 아니면 헷지 금지(차라리 HOLD/CUT).
4. tier 허용(현 HEDGE_SMALL=BTC tier; 확장은 데이터 후).

**C2. 헷지 비율(HR) = partial.**
- HR prior 0.3~0.5(부분 — 코어 방향 유지, 완전중립=청산과 동일이라 배제). "HEDGE_SMALL" 정합.
- 사이징: 이벤트 예상 변동폭 σ_event 로 *SL 관통을 막을 최소 HR* = clamp((|entry−SL|까지 buffer 필요분)/σ_event, 0.3, 0.6). 과헷지(HR↑) = funding 낭비.

**C3. 해제(UNWIND) — 트리거 필수(이게 손실2배 차단):**
- 이벤트형: 발표 후 vol crush 확인(IV/실현변동 하락) 또는 이벤트 윈도 종료 → 즉시 unwind, 코어 방향 복원.
- 외인형: 변동 정상화(rvol/ATR 회귀) → unwind.
- ⛔ **unwind 트리거 없는 헷지 금지** — "막연한 불안" 헷지 = funding 낭비 + 결정 회피 = 손실 2배. 헷지는 항상
  *defined exit* 와 쌍.
- 헷지 중 테제 **무효화 시 → 코어 CUT + 헷지도 정리**(헷지로 죽은 테제 끌지 않음).

**C4. 안티-트랩 불변식 (대표님 "손실 2배" 직접 차단):**
- 헷지 = 손실 *영구잠금* 금지(정의된 unwind 필수). 방향성 손실을 헷지로 잠그면 양쪽 funding=손실 2배.
- 헷지 누적 금지(HR 1회, 재헷지 cooldown). 역방향 노출이 코어 초과 금지(HR≤1).
- kill_switch/risk-gate 경유(현 HEDGE_SMALL reduce_only=False 이므로 entry-like = 안전게이트 통과).

### 헷지 vs 컷 vs 홀드 결정 (상위 설계 §6.5 결정트리와 일관)
| 상황 | 액션 |
|---|---|
| 테제 무효화 | CUT (헷지 금지) |
| 테제 생존 + 정의된 이벤트/급변 위협 + unwind 트리거 + funding 우호 | HEDGE (partial, time-boxed) |
| 테제 생존 + 막연한 불안(unwind 트리거 없음) | HOLD or CUT (헷지 금지) |
| 테제 생존 + 사전계획 레벨 도달 | SCALE-IN(§b), 헷지 아님 |

### 실코드 매핑
- `engine/learn/ai_native/action_executor.py:842 HEDGE_SMALL` — 발동조건(C1)·HR(C2)·unwind(C3) 배선. 현 LLM action → 결정적 트리거(이벤트/급변) 추가.
- `engine/observe/scanner/event_calendar_client.py` — 이벤트 윈도 감지(FOMC/CPI). 헷지 발동 입력.
- funding rate(MarketSnapshot.funding_rate) — funding 게이트(C1.3).
- `engine/observe/analysis/position_thesis.py invalidated_by_scenario` — 무효화 시 CUT 우선(헷지 차단).
- **신규** hedge_lifecycle(발동·HR·unwind 상태기계) 또는 position_monitor 관리액션 확장.
- rvol/ATR(MarketSnapshot) — 외인 급변 감지 + unwind(정상화).

### 안전·검증
- order-path(역방향 노출)/risk → `/codex-safety` + 2-lens REFUTE. 헷지=entry-like → kill/risk 게이트 필수.
- 손실2배 회귀가드: unwind 트리거 없는 헷지 불가·헷지중 무효화→CUT·HR≤1·재헷지 cooldown 테스트.
- funding 게이트 lookahead 주의(헷지 EV 계산이 미래 funding 누설 금지 — 현재 funding_rate 만).

### Stage 구분
- Stage-1: 이벤트-스코프 부분헷지 *구조*(발동 AND조건·HR·unwind 트리거·안티트랩) 구현. HR/σ_event prior.
- Stage-2: HR·funding 임계·이벤트 변동폭 추정 실데이터 정합. tier 확장(BTC→alt).

> 출처: xt.com institutional-hedging-quant(델타·HR·n 공식) · vcalgo.com CPI-FOMC-vol-crush(3단계·unwind) ·
> youngmoneyinvestments FOMC-systematic · flashalpha event-playbook · (재) Greeks.live basis/funding risk.

---

## §d. 단타 vs 스윙 생애주기 분리 (trade_style별 규율 차등)

### 문제
같은 사이징·컷·물타기·헷지 규율을 모든 스타일에 쓰면 "조용히 출혈"(scalp 노이즈 vs swing churn). a~c
규율을 trade_style(scalp/day/swing — 기존 필드)별로 차등해야 함. 대표님: 단타 물1회·스윙 2~3회·스윙 헷지 활용.

### 딥서치 grounding (Exa 2026-06-28)
- ⭐ **스타일별 RR/WR/빈도/holdtime 정량표** [WildandFree]:

  | 스타일 | RR target | 승률 | 빈도/일 | hold | 성격 |
  |---|---|---|---|---|---|
  | **scalp** | 1.0~1.5 | 60~75% | 20~50+ | 초~분 | 고빈도·고승률·작은먹이 |
  | **day** | 2~3 | 40~55% | 3~10 | 분~시간 | 균형 |
  | **swing** | 3~5 | 30~45% | 0~2 | 일~주 | 저빈도·큰먹이 |

  → "scalp RR 을 swing 에 쓰면 타깃 안 맞음 / swing RR 을 scalp 에 쓰면 먹이 작아 손실 못 메움."
- **phase-fit** [Upper Hand Lab]: scalp 은 *rotational/messy(accumulation)* 에서 노이즈를 우위로 — clean expansion
  에선 강함을 fade 하다 overtrading 자멸. swing 은 *clean structure/expansion* 에서 우위 — accumulation/transition
  에선 churn 을 "인내"로 착각하다 출혈. **스타일 단독 부족 → regime(phase)이 스타일 room 결정.**
- 대표님 prior(단타 물1·스윙 2~3·스윙 헷지) = 문헌 패턴과 *일치*(scalp 최소 add·빠른 컷, swing 다중 add·헷지 여유).

### 설계 — trade_style × regime 차등 생애주기
| 차원 | scalp | day | swing |
|---|---|---|---|
| §a 사이즈 grade 곡선 | 보수(고WR·작은먹이=작은 risk_pct) | 중 | full(저빈도·큰edge=full half-Kelly) |
| §a RR 하드플로어 | ≥1.0(수학 -EV선) | ≥1.5 | ≥2.0 |
| §b scale-in 최대 add | **≤1**(대표님) | 1~2 | **2~3**(대표님) |
| §b 테이퍼 | (단일 leg 위주) | [0.6,0.4] | [0.5,0.3,0.2] |
| 컷 규율 | **빠른 컷**(노이즈에 죽음, time-stop 짧게) | 균형 | **인내**(구조 살아있으면 홀드, time-stop 길게) |
| §c 헷지 | 거의 안 함(너무 빠름=funding 낭비) | 이벤트만 | **적극 활용**(대표님, 보유 길어 이벤트 노출↑) |
| time-stop | 초~분(기존 scalp 60min 재검토) | 분~시간 | 일~주 |
| regime room | rotational/accumulation 우위 | 균형 | expansion 우위 |
- **regime 게이트(soft)**: scalp×expansion = 사이즈 down(fade 자멸 회피), swing×accumulation = 선별 강화(churn 회피).
  방향 veto 아님(도리#1) — *사이즈/선별* 모듈레이션만.

### 실코드 매핑
- `trade_style`(기존 신호 필드, scalp/day/swing) — 전 차원 분기 키. STYLE_SEPARATION_DESIGN 캠페인 연속.
- `tier_policy_resolver`(style 인자 이미 받음) — RR 플로어·add 캡·time-stop 을 style별 셀로.
- §a grade_sizing / §b ladder_plan / §c hedge_lifecycle — 전부 style 파라미터화.
- ✅ `regime_classifier` — phase(accumulation/expansion) → style room soft 모듈레이션. **구현완료(2026-06-30,
  STYLE_SEPARATION 완성)**: `engine/execute/execution/style_regime_size.py` — classify_regime_cell vol축
  (trend=expansion/chop=accumulation) × style → down-only size factor(scalp×expansion·swing×accumulation→0.75,
  그외 1.0). executor combined_mult 9번째 factor. 방향 veto 아님·기존 threshold 비중복. SSOT=STYLE_SEPARATION_DESIGN §6.
- 기존 STYLE_SEPARATION_DESIGN(S1~S5) + open_path trade_style — 토대 재사용(중복 신설 금지).

### 안전·검증
- order-path/risk → `/codex-safety`+`/codex-quant`. style별 캡(add≤style_max·RR≥style_floor) 회귀 테스트.
- 도리#1: regime 은 방향 veto 아닌 size/선별 soft 만(기존 불변식 유지).

### Stage 구분
- Stage-1: style×regime 차등 *구조* 도입(prior 표 수치). 
- Stage-2: RR플로어·add캡·time-stop·grade곡선을 style별 cohort 로 실데이터 정합.

> 출처: wildandfreetools RR-by-style · upperhandlab phase-specific-risk-rules · xt scalping-vs-swing · traderssecondbrain pyramiding/take-profit.

---

## §통합 — 단일 생애주기 + 구현 순서 (a~d 종합)

### 한 줄 요약
**진입은 등급으로 차등(작게라도 진입=0-fill해소, §a) → 생애주기가 알파(테제생존시 계획 scale-in §b /
이벤트시 부분헷지 §c / 무효화시 즉시컷) → 전부 trade_style×regime 으로 차등(§d) → 파산방지 불변식 상시.**
= "고수익(많은 차등진입+이긴포지션 키움)·저손실(무효화 즉시컷+Σrisk캡)·미친정확도(관리가 평범진입 전환)·
포지션관리의神(생애주기 자체가 24/7 무피로 알파)."

### 핵심 불변식 (전 §관통 — 마틴게일/손실2배 차단)
1. 추가(scale-in/pyramid)는 **테제 생존 ∧ 총위험≤초기예산 ∧ 컷선이 추가레벨 아래** 일 때만(§b).
2. 헷지는 **정의된 unwind 트리거 + funding 우호** 일 때만, 손실 영구잠금 금지(§c).
3. **테제 무효화 → 추가·헷지 중단 + 즉시 CUT**(§6.5 결정트리, S4 live).
4. heat/RoR = projected-total(add 완료 기준). add 캡(scalp≤1·swing≤2~3), 총qty≤2×.
5. 진입 하드차단 = -EV 4종(RR<flr·coord·min_sl·risk/kill)만. 그 외는 등급 사이즈로(차단 아님).

### 구현 순서 (상위 P1~P5 매핑, 의존성)
- **P1**(0-fill 즉효) = §a: cutoff폐기→분위수등급+scout-tier 연속곡선. *최우선·매매 시작점*.
- **P2** = §b 토대: ladder 실발주 활성 + leg_risk_budget Σ캡 + blended-RR 게이트 + B4 불변식.
- ✅ **P3**(2026-06-29 완료) = §b 물타기 일반화(테제생존 손실 scale-in) + §6.5 결정트리 배선. **결론: 손실측
  scale-in=사전계획 resting leg2(P2)로만, 반응적 물타기 영구금지(anti-martingale).** 신규=`bot_app/loops.py`
  비-SL full-close eager leg2-cancel sweep(데몬-lag 마틴게일 창 제거) + test_p3 불변식 lock. 검증=session_20260629_p3_*.
- ⏸️ **P4** = §c 헷지 엔진(이벤트-스코프 부분헷지·unwind) + §d style 차등. **§c 보류**(2026-06-29 대표님:
  one-way venue blocker + 진입 우선, 매매 안정화 후 스타일 업그레이드 때 재고 — §c 상단 배너). **§d 는
  STYLE_SEPARATION 캠페인(S2-b~S5)에 녹임**(중복 신설 금지, tier_policy 재사용). → P4 실질 보류.
- **P5**(Stage-2) = a~d 수치 전부 funnel/cohort 실데이터 정합(grade곡선·테이퍼·HR·RR플로어·add캡).

각 P: order-path/risk/사이징/learning → 슬라이스마다 `/codex-safety`+`/codex-quant`(가용시) + 2-lens REFUTE.
S0(실거래/kill/lookahead) 즉시차단, 마틴게일-안전캡 누락=S1 즉시보완. 수치는 prior로 두고 Stage-2 정합.

### 엔진별 분배 매핑 (2026-06-28 — 본 deep-spec=참조, 실행계획은 각 엔진 plan.md에 "기존 업그레이드"로 녹임)
> 대표님 도리: 분리 떠돌이 설계 금지 → 각 엔진 plan.md `## ⬆️ 업그레이드 계획` 섹션이 actionable SSOT.

| 엔진 plan.md | 받은 § | 녹일 dormant(떠돌이) |
|---|---|---|
| `flow/decide/grade/plan.md` | §a cutoff폐기·연속곡선·scout | (없음, grade_sizing ON) |
| `flow/risk/risk/plan.md` | §a confidence/shrinkage · §b projected-heat | (없음) |
| `flow/execute/execution/plan.md` | §a combined_mult · §b ladder | **LADDER_EXECUTE·MAKER/LIMIT/PENDING_MAKER** |
| `flow/manage/manage/plan.md` | §b 손실 scale-in · §c hedge · §6.5 결정트리 | **ADDON** · EXIT_VOL×3(정당, cohort) |
| `flow/decide/scenario/plan.md` | §b 좌표 불변식 · blended-RR 게이트 | blended_avg_rr_gate(설계만→구현) |
| `flow/learn/ai_native/plan.md` | §c HEDGE_SMALL 규율 · LLM ADD 캡 | (ADDON 연동) |
| `flow/infra/policy/plan.md` | §d style 차등(RR플로어·add캡·time-stop) | (addon 천장 명문화) |
| `flow/observe/regime/plan.md` | §d phase-fit(soft size/선별) | (없음, observe) |

**떠돌이 종결 원칙**: ADDON/LADDER/MAKER 등은 *그냥 켜기* 아니라 해당 § 규율과 함께 통합 시 졸업(대표님 도리
"검증후켜기 핑계 금지 → 설계완성해서 단일 시스템에 녹임"). EXIT_VOL×3·OVER_EXTENSION=데이터반증 정당 OFF(이미 판정, bot-ON cohort 재평가).

### 대표님 결정 대기
- P1 scout 최소사이즈·하드플로어 경계 / 물타기 공격성 최종 수치(단타1·스윙2~3 확정) / P1 구현 착수 시점.
