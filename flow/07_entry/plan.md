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
   - ⬜**Stage-2 잔여**: ①`seq_quality.py:458`(live_rr 타이밍+내부 RR 매트릭스 1.3/2.0)는 `:458`만 EV로 바꾸면 seq 내부 이원화 → **seq 전체 p_win 재설계와 함께** 통일(지금 부분 변경 회피) ②등급/setup 별 p_win 차등(cohort=진입 확대)=승률/gap 데이터 실측 후(design-first-data-last) ③blended는 leg2-only(변경 불요). env override(ABS_MIN≠1.0) 경계 1틱 발산=문서 lock(자금영향 0).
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

## 최종 아키텍처 정렬 (2026-07-05 전면 감사 — SYSTEM_FLOW_MAP Part B~D)

- **판정: 유지 — EV Stage-2 가 로드맵 P2 최우선 트랙.** 외부 정본 대조(research.md 2026-07-05): EV=승률×RR 축은 Van Tharp expectancy 정본 정합, shrinkage 식 `prior+(raw−prior)·n/(n+k)` 는 **Bühlmann credibility 와 정확 동형**(Beta-Binomial 후행평균의 다른 얼굴 — 임의 발명 아님). → **k 를 EPV/VHM(셋업내분산/셋업간분산)으로 이론 정박** 가능(8fa632f 방향 재확인). Half-Kelly 0.5 **유지 판정**(quarter 도 이론 정당하나 0.5=합리적 중앙값. MTZ 1차: "half 도 대drawdown 잔존" — "half=안전" 인용 금지).
- **P2 probe (uncertain 실측 확정 — §7-8④)**: ① PaperBroker resting LIMIT 이 touch-fill 인가 penetration 요구인가(외부합의: touch-fill=승률 체계적 과대평가 — 페이퍼/백테 승률 신뢰도 급소) ② EV 게이트 funding-drag 반영 여부(perp funding=월 수 % carry).
- **P3-1**: OrderRequest seam(`executor.py:933`) — max_concurrent 집계·S5 귀속·leg2 태그 관통 동시해결 급소#1. 설계 = Fable.
- **문서 정리(P0 경량)**: seq_quality 소유 이중선언(07·08 structure 양쪽 SSOT 주장) → **07 소유 확정** 제안(거주=risk 유지, 08 과 조율 — structure.md 수정은 별도 승인). 사이징 배율 3벌 표기(현행 1.2/1.0/0.75/scout0.25 · 목표 1.0/0.7/0.5/0.25 · 분위수 서술) → 본 plan §a 를 목표 SSOT 단일로.
- **모델 티어**: EV Stage-2·seam 설계 = Fable · 구현 = Opus · 2-lens REFUTE = Opus 하한, 사이징·게이트 거동변경분은 **Fable 상향**(§7-0 고위험 적대검수) · probe = Opus.
