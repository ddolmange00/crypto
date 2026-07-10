---
type: design
status: active
updated: 2026-07-05
component: entry
tags: [crypto, entry, plan]
---

# 07_entry — 작업 계획

> `structure.md` = 최종 형태 권위. 이 파일 = 거기 도달하는 작업 계획(날짜 누적).
> ★★review_priority(order-path·사이징·broker) — 각 order-path 변경은 2-lens REFUTE(safety-reviewer + quant-reviewer) 필수.

## 개편 슬라이스
1. **RR 하드컷 폐지 → EV 판단** — 현재 RR≥1.0 3중 강제(SEQ_LIVE_RR_MIN 1.3·RR_ABS_MIN 1.0·blended)를 EV=승률×RR로 대체. -EV 하드플로어(coord·min_sl·risk·kill)만 하드 차단.
   - ✅**Stage-1(2026-07-05, EV 구조 도입)**: `entry_quality_score.py` EV SSOT(`entry_ev`·`is_negative_ev`·`default_win_prior`, EV=p_win×RR−(1−p_win)×1R) + `zone_scenario` enqueue rr_poor 컷을 EV 축으로 재표현. default p_win=1/(1+SEQ_RR_ABS_MIN)=0.5 → **라이브 byte-identical**(2-lens REFUTE 실측, round-3 격자 발산 0). 2-lens·pytest S0=0.
   - ✅**S2 이원화 핵심 해결(2026-07-05)**: fire D2(`thesis_builder.py:246`)를 `is_negative_ev`로 통일 → enqueue↔fire 동일 EV SSOT(거동 보존, `eqs_grade`는 confidence/eqs 필드용 유지). Stage-2 p_win 차등 시 fire 자동 동반.
   - ✅**Stage-2 잔여 ①② 구현 완료 (2026-07-05 P2, Opus)**: ①seq 전체 EV 통일 — `decide_entry_mode(health, p_win=None)` 시그니처 확장 + `:458` 절대 floor 를 `is_negative_ev(rr, p_win)`(rr None 보수통과 보존) + Fresh/Warm/Stale RR 문턱을 `entry_ev(rr,p_win) ≥ margin` 등가 재표현(margin=`default_win_prior()×(1+RR_th)−1` 호출 시 유도, `CRYPTO_SEQ_EV_MARGIN_LIMIT/_NOW`=명시 override 전용). **p_win=None byte-identical 증명** = rr 301격자×age4×momentum2×rvol4 전수 구/신 판정 대조 발산 0(`tests/test_seq_ev_parity.py`). ②p_win 차등 배선 — `win_prior.resolve_entry_p_win`(engine_health=Kelly W 동일 SSOT + shrunk_p_win + TTL캐시 `CRYPTO_EV_PWIN_CACHE_TTL_SEC=300`, fail-soft→setup prior) 을 enqueue(`zone_scenario`)·fire D2(`thesis_builder`)·seq(executor `_apply_seq_gate` 메인+observe 리바이스) **3지점 동일 소스 주입**. 배선 전 flip 리플레이(최근 20k entry_decisions): **개방(거부→허용) 73 · 엄격화(허용→거부) 6,649** — 추세형(Breakdown/Donchian/Scalp1m류, breakeven→1.5~1.77) 대량 엄격화·회귀형(NakedPOCRevisit 등, →0.818) 개방 = 설계 의도 방향 실증. S2-d `estimate_shrink_k_epv_vhm`(Bühlmann k̂=EPV/VHM 진단기, 계산-only) 동반. 테스트 격리 = conftest `_isolate_ev_pwin_source`(engine_health→tmp, 이론 prior 결정적). ③blended는 leg2-only(변경 불요). env override(ABS_MIN≠1.0) 경계 1틱 발산=문서 lock(자금영향 0).
2. **분위수 등급 + scout-tier**(§a 녹이기) — `grade.py classify_grade` binary cutoff 폐기→분위수 등급, `grade_sizing.py` 3-tier 이산→연속 곡선 + scout(C 0.25×≠0). 단조 불변식 유지(test_grade_threshold_contract). 0-fill 즉효.
3. **side-neutral 셋업품질 게이트** — `_apply_setup_quality_gate` cond_sat(IMP-255)을 진입 score 권위로, confluence 방향점수는 soft tilt(±)로 강등(방향 채점 매립=도리#1 위반 방지, G1 심층해부).
4. **심볼당 방향 충돌 순노출 조정** — duplicate_position_guard 이진 차단 → 순노출 조정 신설.
5. **반응형 데이터 경로 배선** — 06_reactive `tier1_dispatcher`→`execute_signal`을 게이트/사이징 경로에 정식 배선(scenario와 동일 게이트).
6. **coid 멱등**(구현완료·sign-off 대기) — deterministic coid + lost-response reconcile, seam :933 pass-through.
7. **paper resting LIMIT 시뮬**(S4a~S4e) — 섀도우에서 ladder leg2·maker 진입 검증(binance_virtual 전환 아님).

## 흡수 이력 (구 flow distill — 2026-07-04 재편)
### execute/entry (facade — 미러 스윕 #10, S0/S1=0)
- scan 엔진 → 진입 후보 정규화 facade(`MarketContext→SignalResult→EntryScenario→EntryDecision→EntryPlan`). broker/risk/submit 미접촉 data-only. EntryEngine 게이트 DORMANT(`for_executor_handoff`), entry_plan dead-data — 진짜 결정 downstream. **blended-RR hook=scenario 경로**(facade 아님).

### execute/execution (발주·브로커 — 미러 스윕 #11, 최대 66파일, S0/S1=0 감사시점)
- 발주 단일 chokepoint `risk_submit.submit_order_with_risk_gate`(evaluate_order→allowed면만 submit). 유일 비게이트 raw=event_reduce None-branch(ALL_BLOCK fix 적용).
- mainnet 차단 3중 게이트(allowlist demo-fapi → settings.validate·broker init·client init raise). `_base_url` init 후 불변. mainnet fapi 참조는 전부 공개 GET 마켓데이터(정책 허용).
- 사이징 체인 `_compute_combined_mult`(8-factor 곱)→clamp(default OFF)→risk_budget→qty=min(예산/risk_unit, notional cap, abs cap). sm≤0 skip, NaN/Inf→1.0. RiskEngine per-trade cap 백스톱.
- ladder leg2/pending-maker(IMP-284, default OFF): leg1 MARKET + leg2 post-only LIMIT(구조 지지선), maker_registry 멱등 reserve→finalize, SL 터치 시 leg2 즉시취소.
- ⭐coid 멱등 double-fill S1(구현완료·Codex sign-off, 대표님 sign-off 대기): deterministic coid + lost-response reconcile(MARKET 전용, LIMIT maker leg2 orphan 방지).
- ⬆️ 업그레이드: §a 사이징(grade_factor 연속 곡선·kelly confidence_frac) + §b scale-in(ladder_plan·leg_risk_budget·leg2_placement) — 기존 executor/ladder 업그레이드 + dormant 녹이기(규율과 함께).

### decide/grade (등급→레버리지/사이징 — 미러 스윕 #8, S0/S1=0)
- `classify_grade(score)` → A+(≥80)/A(≥70)/B(≥60)/C(<cutoff). threshold_resolver(20KB) regime/tier/vol_state/funding cutoff. 등급↔레버리지 단조성 정상(역전 0), 사이징 부호 정확, lookahead 없음(engine_params=offline holdout+default OFF), kill 우회 불가(grade=evaluate_order 상류 tightening).
- ⬆️ §a: classify_grade binary cutoff 폐기→분위수, grade_sizing 3-tier→연속+scout. G1: analysis_score base=confluence(방향-편향, 역추세 셋업 붕괴 6~34) → 분위수 + side-neutral cond_sat 권위.

### PAPER_RESTING_LIMIT_DESIGN (섀도우 resting LIMIT)
- 핵심 차단 1점: `pending_maker_submit.py:112`가 status NEW만 WORKING 전이하는데 paper는 NEW 미반환 → S4a(resting store + OrderStatus.NEW 반환). S4b(monitor tick cross-check, lookahead 0=현재 mark만). S4c(lifecycle paper 어댑터). S4d(leg2 gate 완화). S4e(SL-hit cancel 훅). 활성=`CRYPTO_PAPER_RESTING_SIM_ENABLED`(신규)+ladder+lifecycle 플래그. mainnet 누수 0(내부 시뮬).

### GRADED_ENTRY §a (사이징 부분만 — §b/c는 09_manage)
- §a 3층 곱: score→분위수 등급(cutoff 폐기) → 등급별 사이즈 곡선(A+1.0/A0.7/B0.5/scout0.25/-EV 0) → kelly confidence_frac(n→quarter/eighth, James-Stein shrinkage). Stage-1=구조 도입(prior 계수), Stage-2=분위수 경계·n 임계 데이터 정합.

## EV Stage-2 설계 확정 (2026-07-05 Fable — P2 구현 계약)

> probe 6건 판정 반영(touch-fill·funding 미계상·WS forming S1 별도 수정·LLM 시점정합 clean·MMR 실측). prior 검증 = ② 라이브 cohort 계약 준수.

- **S2-a p_win 차등 배선(본체)**: enqueue(`zone_scenario.py:355`)·fire(`thesis_builder.py:246`)의 `is_negative_ev(rr)` → `is_negative_ev(rr, p_win=resolve_entry_p_win(engine, trade_style))`. 신규 accessor = `win_prior.resolve_entry_p_win`: engine_health(build_learning_positions net-R — Kelly W 동일 SSOT)에서 raw/n 로드 + `shrunk_p_win` 적용, **TTL 캐시**(kelly history 로딩 패턴 재사용 — 후보당 디스크 재읽기 금지). 효과: 회귀형(prior 0.55) breakeven RR 1.0→**0.818**(진입 확대) · 추세형(0.40) →**1.5**(기하 엄격화). **배선 전 오프라인 flip 리플레이**(최근 저널/entry_decisions 표본에 old/new 판정 대조 — 허용↔거부 전환 수를 engine×style 별 보고, 데이터 빈약 시 rr 격자 경계표). 토글 신설 금지(방식 개편 도리) — 조정은 기존 prior/k env 로만.
- **S2-b seq EV 통일(EV 등가 재표현→차등 자동동반)**: `decide_entry_mode` 시그니처에 `p_win: float | None = None` 추가(기본 None=현행). ① `:458 rr<SEQ_RR_ABS_MIN→SKIP` → `is_negative_ev(rr, p_win)→SKIP` ② Fresh/Warm/Stale 매트릭스 RR 문턱을 **EV-margin 등가 재표현**: `rr≥SEQ_LIVE_RR_MIN` → `entry_ev(rr,p_win) ≥ margin_limit`, margin 은 기존 RR env 에서 **유도**(`margin = default_win_prior()×(1+RR_th)−1`; ABS_MIN=1.0 기본에서 margin_limit=0.15R·margin_now=0.5R) — **p_win 미주입 시 경계 완전 일치(byte-identical, EV 는 rr 의 단조 아핀변환)**. 신규 env 는 명시 override 용만. executor 호출부가 p_win 주입 → seq 이원화 해소 + [[project_seq_rr_gate_lock]] 마진락 자동 완화.
- **S2-d k=EPV/VHM 진단기(계산-only)**: `win_prior.estimate_shrink_k_epv_vhm(cells)` — 엔진별 (p̂ᵢ,nᵢ)에서 EPV=mean(p̂ᵢ(1−p̂ᵢ)), VHM=max(var(p̂ᵢ)−mean(p̂ᵢ(1−p̂ᵢ)/nᵢ), ε), k̂=EPV/VHM. 미배선(진단 반환만) — 표본 축적 시 현행 k(150/70) 이론 정박 추적용(Bühlmann 정본).
- **정직화 lock(probe 반영)**: raw 실측은 페이퍼 회계 기준 — **touch-fill 상방편향(resting)·funding 무청구 venue**(swing 실거래 대비 0.05~0.5R 낙관). k 이론주도(150/70)가 소표본·편향을 흡수하는 것이 현 방어 — 실계좌 전환 전 cohort 보정 재검토(주석·문서 명시, silent 금지).
- **S2-c 분위수 등급 = 후속 슬라이스**(funnel 데이터 정합 필요 — 이번 P2 범위 밖, 구조 설계만 유지).
- **검수**: 2-lens REFUTE **Fable 상향**(게이트 거동변경) + `/deep-review order-path` + `/indie-review`(모듈 분할). 구현 = Opus.

## P2 검수 보완 (2026-07-05, 3채널 findings 반영 — 정직화·정합성 수정, 수치 튜닝 아님)

**적용분(코드)**: A(S1) seq p_win 키 이원화 봉합 — executor `_apply_seq_gate` 가 `source_engine or engine_name`(원엔진)으로 resolve → enqueue(zone_scenario)·fire D2(thesis_builder)·seq **3지점 origin-engine SSOT 통일**(regime_side_gate polarity 선례 동일). · B(S2) EV-prior 추세 분류 갭 — `win_prior._EV_TREND_EXTRA`(TrendInitiation·AlBrooks2ndEntry; polarity `_TREND_FOLLOWING` 불변) + env `CRYPTO_EV_TREND_EXTRA_ENGINES` override. 신규 추세 엔진이 revert prior(0.55)로 silent 완화되던 갭 봉합. · C 방어/정직화: shrink_k `max(0,k)`(음수 k ZeroDivisionError 방어) · `estimate_shrink_k_epv_vhm` between-var=표본분산(n_cells−1)·VHM≤ε→k=None(동질셀 오도 제거) + docstring "**비가중 근사**(canonical Bühlmann-Straub 아님)"로 정직화 · `_seq_ev_margins` NaN 검사 `math.isfinite`(±inf 완화 구멍 봉합) · `is_trend_following` except 폴백 EV fail-strict(trend 0.40=보수) + warning · `liq_gate_mmr_by_symbol` float coerce 저장 + env 파서 fail-loud. 통합 커버리지: 실 trade_log→reconstructor→engine_health→shrunk end-to-end 테스트 신설.

**정직화 lock (문서)**:
1. **touch-fill 편향 방어**: k 이론주도(150/70)의 raw 흡수는 **n<k 구간 한정** 시한부 — scalp k=70 에서 n=70 이면 raw 가중 50%, n=500 이면 88%(n/(n+k)). 표본 축적 시 편향된 페이퍼 승률이 지배 → **engine_health rolling window/n 캡 도입 = 후속 설계 항목(S2-c 인접, backlog ②)**.
2. **[[project_seq_rr_gate_lock]] 마진락 완화 방향 정직화**: p_win>0.5(회귀형)에서만 완화(breakeven→0.818); **p_win<0.5(추세형)은 매트릭스 margin(p0=0.5 고정 유도)에서 오히려 조임**(breakeven→1.5~1.77). 설계 의도의 EV 엄격화 방향이나, 매트릭스 margin(default_win_prior 균일 p0)과 절대 floor(p_win 차등) 의 **이중차등 = S2-c 재검토 항목**(backlog ③).
3. **byte-identical 서술**: RR **env 기본값 한정**(LIVE_RR_MIN 1.3·ENTER_NOW 2.0·ABS_MIN 1.0). override(≠기본)로 p 가 비이진이면 경계 1틱 보수 발산(신 컷 미세 더 거부) — 자금영향 0.
4. **flip 리플레이 라벨 정직화**: 아래 표는 **후보 scan-flow proxy 리플레이**(entry_decisions 최근 20k = 고유 트레이드 수 아님 · 신호레벨 rr 재계산 · 현재 engine_health 스냅샷 소급). entry_decisions 는 `chosen_engine`=**origin** 엔진(never "ZoneScenario")로 기록 → **A(source_engine) 수정은 entry_decisions-level 리플레이 결과와 byte-identical**(A 효과는 라이브 executor seq 게이트에서 나타남 — 아래 참조).

**flip 재측정 (A/B 적용 후, 계산-only 라이브 무접촉 — 최근 20k entry_decisions)**:
- **TOTAL: 개방(거부→허용) 73 · 엄격화(허용→거부) 6,758**(구 6,649 대비 +109 = B 가 TrendInitiation n=1991·AlBrooks2ndEntry n=760 을 revert 0.55→trend 0.40 재분류. 두 엔진의 이번 표본 rr 은 양컷 통과라 flip 자체는 0이나 p_win 축이 교정됨 — silent revert-완화 갭 봉합의 실증).
- 방향: 추세형(Breakdown scalp breakeven→1.77·Donchian→1.72·Day15m→1.52·TrendPullback→1.57) 대량 엄격화 · 회귀형(FearGreed/LSR/NakedPOC 등 →0.818~0.846) 개방 = 설계 의도 방향 유지.
- backlog lock: ①**zone-fire cohort p_win 귀속** — 성과는 ZoneScenario 키로 집계되나 게이트는 원엔진 키(A) → 실측 수렴이 원엔진 cohort 에 도달 못 함(source_engine 별 cohort 분리 검토). ②engine_health rolling window/n 캡(touch-fill 편향 시한부). ③매트릭스 margin p0=0.5 이중차등 재검토(S2-c). ④`CRYPTO_GATE_MODE=data_gen`(default=legacy)은 rr≥1.0 bypass 로 EV 엄격화 무효 — data_gen 사용 시 인지.

## ⚠️ 추세형 EV 차단 임시 un-gate (대표님 판정 2026-07-05 — env default 만, 공식·로직 불변)

> **사유**: 추세 스캘핑 알고리즘이 **아직 미완성**이라, 현재의 낮은 페이퍼 승률(raw≈0.36)로 추세형 진입을 EV 게이트가 **조기 차단하면 안 됨**. 알고리즘 완성 후 실측 승률로 차단 여부 판정 예정. **shrinkage/EV 공식(로직) 절대 불변 — env 기본값(prior·k)만 조정.**

- **조정값(default 만, `win_prior.py`)**: `CRYPTO_EV_PRIOR_TREND` **0.40 → 0.505**(Stage-1 균일 0.50 중립 근처, 미세 상방으로 raw 하방 드리프트 상쇄) · `CRYPTO_EV_SHRINK_K` / `_SCALP` **150/70 → 5000/5000**(미완성-알고 raw 비중 대폭 축소 = prior 지배). 회귀형(`PRIOR_REVERT` 0.55)·`_EV_TREND_EXTRA`·B 분류는 불변. **문헌값(0.40·150·70)은 코드 docstring 에 보존**(삭제 금지) — env override 로 즉시 복귀.
- **값 선택 근거(flip 리플레이 실증, 계산-only)**: 목표=trend "strict"(허용→거부) ~0 · revert open 유지. shrinkage n = engine_health 표본(Breakdown n=47 등, entry_decisions row 수 아님). PRIOR 0.50 정확값은 raw 하방 드리프트로 shrunk p_win=0.499(<0.50) → rr=1.0-정확 추세 scalp 신호(전량, Breakdown scalp 2487건 median rr=1.0)가 여전히 flip → **0.505 필요**(worst Breakdown p_win 0.5037≥0.50 → breakeven 0.985<1.0 통과). k 5000 = PRIOR 0.505 에서 strict 0 되는 하한(2000) 위 margin-of-safety.
- **flip 재측정 (조정 후 default, 최근 20k entry_decisions)**: **개방(거부→허용) 73 · 엄격화(허용→거부) 0**. 전 추세형 엔진 p_win≈0.504~0.505(breakeven≈0.98<1.0 → RR1.0 신호 통과, Stage-1 중립 복귀) · 회귀형 p_win 0.55 불변(NakedPOC 68·DoubleTop 등 open 유지). 조정 전(문헌값 0.40/150/70)=개방 73·엄격화 6,758 → **조정 후 엄격화 0**(추세 조기차단 제거).
- **⚠️ margin-of-safety(임시성 명시)**: k 5000 이라도 표본 n 이 크게 늘면(예 Breakdown n≫500) raw(0.36)가 다시 지배 → trend p_win<0.50 재발 = 차단 재등장. 즉 이 un-gate 는 **본질적으로 시한부** — 추세 알고리즘 완성 전 재점검 필수(silent 방치 금지).
- **복귀 조건**: 추세 스캘핑 알고리즘 보완 + **완성 시스템의 실측 승률** 확보 → 문헌값(PRIOR_TREND 0.40 · k 150/70) 복귀 = 그때 EV 기반 추세 차단 재도입. 회귀가드 = `tests/test_win_prior.py::test_trend_scalp_ungate_baseline_default`(문헌값 복귀 시 이 테스트가 깨지며 "의도적 baseline 이었음" 명시).

### 복귀조건 '알고리즘 보완' 진행 (2026-07-06 — 대표님 지시 실행, session_20260706)
- ✅ **진단 완료**: 워크플로 6병렬(외부이론2·내부엔진맵2·게이트커버리지·데이터) + lead 실측 probe. 근본=① HTF 미정렬 chop 발화 ② RR 1:1 breakeven 미달 ③ EV un-gate로 방어부재. Day15m(유일 HTF)이 양venue 최선.
- ✅ **L1 HTF 정렬 게이트 · L2 scalp TP resolver SSOT** (커밋 `ff48618`, 상세=05_scenario/plan.md) — 진단 RC-1·RC-2 처방.
- ✅ **L3-a MTFConfluenceSwing 추세등재** (커밋 `b077637`) — `win_prior._EV_TREND_EXTRA`에 추가(추세추종 로직인데 EV에서 revert prior 0.55 오분류 봉합, RC-5). is_trend_following=True → trend prior.
- ✅ **L3-b 학습 venue=paper 고정** (커밋 `b077637`, 상세=10_learn/plan.md) — EV p_win·Kelly W가 런타임 binance_virtual(가짜SL) 학습하던 것 봉합. 문헌값 복귀 시 유효 paper 승률로 판정하게 됨(RC-3 prep).
- ⬜ **다음 = Stage-2 실측**: L1+L2+L3이 엔진 거동 근본변경 + 학습 paper 전환 → **봇 paper 가동으로 개선 WR 실측** 후 문헌값(0.40·150/70) 복귀 = EV 추세 차단 재도입. (paper trend 표본 극빈 n<20 → 현재 Kelly/EV 폴백, 데이터 축적 필요.)

## 최종 아키텍처 정렬 (2026-07-05 전면 감사 — SYSTEM_FLOW_MAP Part B~D)

- **판정: 유지 — EV Stage-2 가 로드맵 P2 최우선 트랙.** 외부 정본 대조(research.md 2026-07-05): EV=승률×RR 축은 Van Tharp expectancy 정본 정합, shrinkage 식 `prior+(raw−prior)·n/(n+k)` 는 **Bühlmann credibility 와 정확 동형**(Beta-Binomial 후행평균의 다른 얼굴 — 임의 발명 아님). → **k 를 EPV/VHM(셋업내분산/셋업간분산)으로 이론 정박** 가능(8fa632f 방향 재확인). Half-Kelly 0.5 **유지 판정**(quarter 도 이론 정당하나 0.5=합리적 중앙값. MTZ 1차: "half 도 대drawdown 잔존" — "half=안전" 인용 금지).
- **P2 probe (uncertain 실측 확정 — §7-8④)**: ① PaperBroker resting LIMIT 이 touch-fill 인가 penetration 요구인가(외부합의: touch-fill=승률 체계적 과대평가 — 페이퍼/백테 승률 신뢰도 급소) ② EV 게이트 funding-drag 반영 여부(perp funding=월 수 % carry).
- **P3-1**: OrderRequest seam(`executor.py:933`) — max_concurrent 집계·S5 귀속·leg2 태그 관통 동시해결 급소#1. 설계 = Fable.
- **문서 정리(P0 경량)**: seq_quality 소유 이중선언(07·08 structure 양쪽 SSOT 주장) → **07 소유 확정** 제안(거주=risk 유지, 08 과 조율 — structure.md 수정은 별도 승인). 사이징 배율 3벌 표기(현행 1.2/1.0/0.75/scout0.25 · 목표 1.0/0.7/0.5/0.25 · 분위수 서술) → 본 plan §a 를 목표 SSOT 단일로.
- **모델 티어**: EV Stage-2·seam 설계 = Fable · 구현 = Opus · 2-lens REFUTE = Opus 하한, 사이징·게이트 거동변경분은 **Fable 상향**(§7-0 고위험 적대검수) · probe = Opus.
