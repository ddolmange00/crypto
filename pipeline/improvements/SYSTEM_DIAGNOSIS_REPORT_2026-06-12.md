# CRYPTO_PROJECT 매매시스템 심층진단 + 보완 플랜

> 작성 2026-06-12. 방법: Claude 5차원 병렬진단 → Codex(gpt-5.5 xhigh) 진단 claim 교차검증 → 외부 알고리즘 조사(3영역) → GPT Structure Monitor(xhigh) 플랜 아키텍처 감사. 모든 수치는 실코드/실데이터 근거. 교차검수가 교정한 항목은 §8에 명시.
> 데이터 기준: paper venue, `reconstruct_positions(venue='paper')` + fill-artifact guard = net-R SSOT. 봇 PID 56872(paper), cohort 2026-06-11~12.

---

## 0. Executive Summary (한 장)

**한 줄 결론:** 이 봇은 **신호 진입 레벨에서 −EV**다 — 청산·사이징·게이트·학습은 *정확히 작동*하나 **분배할 +EV가 없다(GIGO)**. 근본은 **끝자락(FOMO) 즉발진입**. 별개의 독립 장애로 **LLM 관리층이 사망**(33h 0건).

**핵심 수치(paper, guarded, n=96):** PF **0.40**, 승률 **41%**, avg net_r **−0.20**, total **−454 USDT(−19%)**. avg **gross_r −0.12 (수수료 *전*부터 음수)**. 고표본 주력엔진 전부 음수: FearGreed −0.33(n20), LSR −0.26(n20), Breakdown −0.16(n20). *단 소표본 양수 포켓 존재*(Scalp1mAlma +0.004 n6, SpotPerpCVD +0.10 n3) → "전 엔진 −EV"는 과장, **고표본 주력이 −EV**가 정확.

**메커니즘:** 진입의 **70%가 follow-through 없이 사망** — TIME_STOP 43%(MFE 0.43%=거의 안 움직임), HARD_SL 27%(이익 1.13%p 반납). 익절 도달 9%뿐. 신호가 `entry=last.close`로 **움직임 끝물에 즉발 진입** → 잠깐 꺾여 시간컷/손절 → 청산 후 추세지속 → FOMO 재진입.

**처방 핵심:** 신규 엔진 난립 X. **이미 정답 인프라(`over_extension_gate.py`: geometry×flow 2-factor veto)가 observe 가동 중** → 끝물 진입만 선택적 차단+근접 풀백 재진입. LLM은 **GBNF schema-constrained decoding**으로 구조적 복구.

**결정 필요(§9):** ① 진입 selectivity 우선 승인 ② LLM 복구 즉시착수 승인 ③ zone overhaul P5+ 보류 + scenario_queue 용도 고정.

---

## 1. 진단 — 5차원 (현 시스템 어디가 문제인가)

### 1-A. 매매 성과 (paper venue, net-R SSOT)
- closed n=96(raw 97, fake-win 1 격리). PF 0.40, 승률 41%, avg net_r −0.20, median −0.07, total **−454 USDT(−19%)**.
- **avg gross_r −0.12** → 수수료가 1차 원인이 아님(edge 자체가 음수). fee drag는 추가 −0.078R(2차).
- binance_virtual venue: n162, 더 낮음(−0.28). **단 testnet 가짜SL 오염 가능**([[feedback_backtest_vs_testnet]]) → paper(n96) 우선 신뢰.

### 1-B. 사망지점(exit) — `analyze_early_exit.py`, total_closes=256
| exit | n | 비율 | capture | 의미 |
|---|---|---|---|---|
| TIME_STOP | 109 | 43% | ~−20% | MFE 0.43%(거의 안 움직임), pnl −0.03%(near-BE) — **fee만 누적** |
| HARD_SL | 68 | 27% | −310% | MFE 났다가 SL 반전, 이익 1.13%p 반납 — **손실 본체** |
| TP1+TP2 | 23 | 9% | + | 익절 도달은 9%뿐 |
→ **진입의 70%가 follow-through 없이 죽음 = 끝자락 진입 thesis 데이터 확증**([[project_low_freq_root_cause]]).

### 1-C. LLM 관리 사망 — §3 상세
`ai_native_actions.jsonl`: 06-10=**129** → 06-11=**2** → 06-12=**0**. 정적 청산만 생존, LLM 동적관리 완전 정지.

### 1-D. zone overhaul(P0-P4) born-runaway — **observe-only, 현 realized 매매와 분리**
- reach_rate 8%, aborted_runaway 91%, **born_pct 97%**(발화시점 가격이 이미 enter1 너머 median **1.83R**).
- ⚠️ **scenario execute는 OFF/observe** → 이건 (미가동) zone 설계의 도달성 문제지 *현 realized −EV의 직접 원인 아님*(Codex 교정). 단 **근본은 동일**: 신호가 끝물에 발화한다는 같은 사실의 다른 측면.

### 1-E. 리스크·학습루프 health
- **Kelly = 유일하게 작동하는 closed-loop**: FearGreed n20 full_kelly −1.657 → risk_pct 0 → 1305회 no-entry(음수엔진 per-engine 킬스위치). **정확히 작동 중.**
- **self_evolution = 명목 가동·실질 동결**: min_cell_samples=50 unreachable(최대 셀 21~35건). 16사이클 중 15사이클 weaponΔ=0.
- **conviction = 무용**: AUC 0.511(≈동전), Spearman 0.02. 게이팅/사이징에 켜면 안 됨(현재 OFF=정상).
- 결론: **학습루프는 정확히 작동하나 학습할 +EV가 없다(GIGO의 본질).**

### 1-F. 엔진 커버리지
- 발화 80%+가 momentum-continuation(short) + contrarian-fade(FearGreed/LSR) = **끝물 즉발 패밀리 편중**.
- **14개 엔진 완전 dormant**(13일 0발화): LiquidationRecover/Fibonacci/VWAPReclaim/CVDDiv/FundingContrarian 등.
- **진입타이밍 정밀화 레이어 부재** — `entry=last.close` 외 대안 없음. order-flow(OFI) 진입엔진 미구현.

---

## 2. 핵심 근본원인 (단일 뿌리 + 메커니즘)

```
CR-A. 신호 진입 엣지 부재 (고표본 주력 −EV) ← 단일 최상위 뿌리 (4/5 차원 수렴)
        │  "측정·학습·관리·게이트는 정상, 분배할 +EV가 없음(GIGO)"
        ▼
CR-B. 끝자락 즉발진입 (entry=last.close, 진입타이밍 정밀화 부재)
        │  born-runaway(1.83R 너머) = TIME_STOP 43% + HARD_SL 27% = 70% 사망
        ▼
   처방 = 진입 selectivity/timing (청산·사이징·게이트 아님)

CR-D. LLM 관리 사망 (독립 뿌리) — ollama 단일 3역할 경합 + 15s staleness
CR-C. observe→enforce 게이트 데이터 고갈 (self_evo 동결·P4 표본 5%)
CR-E. join 키 단절 (scenario↔trade decision_id 0 overlap) → counterfactual EV 측정 불가
```

**가장 중요한 통찰:** 모든 차원이 CR-A/B로 수렴한다. **진입 품질이 make-or-break이고, 청산/사이징/게이트 튜닝은 음의 edge를 양으로 못 바꾼다.** [[project_expert_panel_pivot]](시스템 −EV)와 정합.

---

## 3. 왜 LLM이 작동 안 하는가 (상세)

**증상:** 관리 LLM 액션 06-11 00:46 이후 33h 0건. 봇·트리거·LLM백엔드는 *전부 정상*(7b 단독 smoke 4.7s 유효 JSON, 트리거 score 80≥60, propose 워커 ~5s마다 가동).

**근본(leading hypothesis, Codex 일부 미확정 표시):**
1. **[critical] 15s staleness window vs ollama 경합** — `orchestrator.py:354` `pop_ready_proposal(max_age_sec=15.0)` 하드코딩. 라이브 scenario 7b latency **32-40s**(로그 실측), 단일 ollama 인스턴스 경합 → 관리 7b 제안이 15s 초과 → **전량 silent stale-drop** → `apply` 미실행 → 액션 0. 전환점: 2026-06-11 POSITION_MANAGER를 Gemini(1-2s, 무료캡 소진)→ollama 7b(느림) 전환(.env L26-38). 카운트 cliff와 시점 정확히 일치.
   - ⚠️ **Codex 교정**: stale-drop이 durable log로 안 남아 "32-40s→*전량* drop"은 직접 증명 불가. worker 예외·env 불일치도 미배제. → **수정에 진단로그를 *먼저/함께* 넣어 확정해야 함.**
2. **[major] 진입 LLM(3b) confidence 키 절단** — `entry_parameter_policy.py:301` num_predict 부족으로 6키 JSON 마지막 confidence 누락 → `missing keys=[confidence]` → llm_unavailable(라이브 시간당 35~187콜 상당수 실패).
3. **[major] 단일 ollama 3역할 경합** — scenario(7b)·관리(7b)·진입(3b)이 한 인스턴스 큐 경합(.env L20-21에 동일 'ETH 본절 사고' 기록 = 구조적 재발).

**처방(§5 P3):** GBNF schema 강제 + staleness env화(+가격 재검증) + ollama 역할 동시성.

---

## 4. 부족한 부분 채울 알고리즘 (외부조사 — 검증된 것만)

### 4-A. 진입타이밍(끝물 회피) — OFI/order-flow
- **핵심 결론(정직):** 진짜 book-OFI/microprice-Markov는 **L2 event tape 필요 → 이 봇 불가**(testnet 호가 얇음, mainnet은 스냅샷만). **유일하게 데이터-탄탄한 경로 = signed taker aggression(TFI/CVD)** — mainnet 공개 GET(trades·klines takerBuyVol). 봇이 이미 보유(`taker_flow_client`, `microstructure_signal`, `cvd_divergence_signal`).
- **OFI류는 alpha 생성기 아님** — forward OOS R²≈3%, OBI 크립토 단독 비수익. **late-entry *veto/demote* 도구**일 뿐. 진짜 이득=끝물(exhaustion) 진입 *차단*(손실회피)이지 신규 alpha 아님.
- **Absorption/Exhaustion 프레임**이 born-runaway 직접 처방: 흡수완료(CVD 방향전환+failed-push+taker 플립) 후 진입 / 소진(추진 거래량 fade) 시 회피.

### 4-B. pullback/retest 진입 정밀화 (born-runaway "추세는 맞되 늦다" 해소)
- **Holy Grail**(Raschke): ADX>30 강추세 게이트 → 20EMA 되돌림 → **풀백 봉 고가 stop-break(재개 확인)** 진입 → SL=swing-low. *첫* 풀백만.
- **Break-and-Retest**: breakout 즉발 대신 retest 대기, 풀백은 *저거래량*·재개는 *고거래량* 확인.
- **ATR-extension chase 회피**: MA로부터 N ATR 초과 시 chase 금지 → **봇이 이미 구현**(`over_extension_gate` vwap_atr_dist /2.5 정규화 ≥2.5 cap).
- **STOP-ENTRY > limit**: 모든 자료 공통 — limit(falling knife) 대신 *되돌림 봉 돌파+거래량 재개* 후 진입.
- **정직(opportunity cost):** 전수 풀백대기 = 얕은 풀백 시 추세 놓침. → **끝물(ext≥block) 진입만 선택적 지연**(geometry 낮으면 즉발 허용). 봇 over_extension_gate의 ext<mid=pass / ext≥block=queue_pullback 구조가 정확히 이 균형.

### 4-C. LLM 신뢰성
- **GBNF schema-constrained decoding** [strong]: ollama `/api/generate`의 `format`에 JSON Schema 객체 → llama.cpp가 GBNF로 컴파일, 디코딩 단계에서 스키마 외 토큰 logit 마스킹 → **100% valid JSON + required 키 보장**. `format:"json"`(~98%, 누락 가능) 대비 구조적 해결. ollama 0.30.6 즉시 가용.
- **ollama 동시성**: `OLLAMA_NUM_PARALLEL`·`MAX_LOADED_MODELS`≥3 로 역할별 동시상주.
- **LLM 단독 alpha 없음** [strong]: FinMem/FinAgent bias-mitigated 재평가 전 p>0.34, Buy&Hold가 outperform. → **결정론 코어 우위 유지 정당**. LLM=bounded informer(observe→enforce cohort 채점). schema는 *구문* 보장이지 *의미*(좋은 SL/TP) 보장 아님.

---

## 5. 보완 플랜 (Codex+GPT 교차검수 반영 — 우선순위·선후·effort·아키텍처)

> **GPT 구조감사 핵심 교정 반영:** gate=판정만 / queue=typed 재진입만(scenario_queue 오염 금지, **기존 pullback_queue.py 재사용**) / suppression=net-R SSOT eligibility 신규층 / LLM clamp 유지.

### P1 — 진입 selectivity (근본, 최상위 선결) · effort L
- **무엇:** 고표본 음수엔진(Breakdown/LSR/FearGreed)을 regime/조건 cohort로 분해 → 어떤 셀에서도 +EV 없으면 **risk-monotonic suppression/eligibility**(blanket OFF 아님 — 규칙 위반). **위치 = candidate-selection/gate_policy 인접 eligibility 층**(risk_engine/engine_profile 오염 금지, GPT 감사). **net-R SSOT 기반**(기존 `engine/suppression.py`는 미배선+gross PnL 기반 → 그대로 쓰면 SSOT 충돌, net-R로 신규).
- **왜:** 학습루프는 정확히 작동(Kelly가 음수엔진 차단). 입력이 음수면 어떤 사이징도 손실분배.
- **선후:** 모든 학습·zone의 게이트. `/codex-quant`(learning_loop §6).

### P2 — over_extension_gate observe→enforce (끝물 직접 처방) · effort M
- **무엇:** ① 현 observe 데이터로 cohort 채점(ext≥block 진입 forward net-R vs ext<mid, n≥30). ② enforce 시 **gate는 verdict('queue_pullback')만 반환**, 큐 등록은 executor/소형 coordinator가 → **`pullback_queue.py`에 `source="over_extension"` typed enqueue**(scenario_queue 아님). ③ 재진입 트리거 = 20EMA 되돌림 + **풀백 봉 stop-break** + approach_character orderly(panic이면 취소=falling knife 회피) + RVOL 재개.
- **왜:** born_pct 97% = 끝물 즉발 증거. 게이트가 정확히 "geometry 확장 AND flow 다이버전스" veto. 신규엔진 X.
- **선후:** P1과 병행 가능. `/codex-safety`(진입경로=codex_required).

### P3 — LLM 관리 복구 (독립, 즉시착수) · effort S+M
- **무엇:** (a) **GBNF schema** — `llm_client.py:263` `_ollama_generate_json`에 `format=schema dict` → missing-key 0. **단 `parse_response`/`sanitize_response`/ActionExecutor clamp는 유지**(런타임 안전=가격·SL후퇴금지·tier·kill, GPT 감사). `_REQUIRED_KEYS`만 schema에서 파생. (b) staleness window env화(`CRYPTO_AINC_PROPOSAL_MAX_AGE_SEC`) + **apply 직전 가격/포지션 재검증**(stale-price 청산 위험 차단=Codex S1) + **진단 stale-drop 로그**(근본 확정). (c) ollama 역할 동시성 또는 관리 3b 강등 또는 Gemini 유료.
- **왜:** 33h 사망. LLM=bounded informer(단독 alpha 없음 p>0.34).
- **선후:** 완전 독립, 즉시. `/codex-safety`(liquidation_logic).

### P4 — zone overhaul 용도 고정 (오염 방지) · effort S
- **무엇:** **scenario_queue는 zone/MR 전용으로 고정**(over-extension 재진입은 pullback_queue로, GPT 최대단순화). 현 '먼 구조 zone 풀백'(reach 8%)은 **engine-eligibility(MR 엔진만)**로 축소 — momentum은 P2 경로로. P5(실발주)/P6(구조청산)/P7(엔진흡수)는 **P1/P2 검증 후 보류**.
- **왜:** zone-pullback reach 8% = 현 엔진풀 부적합. scenario_queue 이중목적 = SSOT 오염(GPT 최대위험).

### P5 — 학습루프 (P1 후행) · effort M
- self_evo min_cell 동결: P1 후(음수 정리 후 +신호 생기면) 재보정 or "Kelly 단일 SSOT + self_evo 동결 명시". Kelly fallback 보수화(신규엔진 base×0.5). **conviction 영구 OFF 가드**(AUC<0.55). `/codex-quant`.

### 독립 트랙
- **P6 alt_gate observe 재검증**(5종목 0건 → shadow forward net-R). 단 P1 결론(엣지 없음)이 먼저면 알트 확장 가치 낮음.
- **P7 decision_id join 배관**(scenario↔trade 0 overlap → EV counterfactual 복구). P4 후.

### 상호의존
```
P1(진입 selectivity, net-R eligibility) ─┬─ P2(over_ext enforce, 병행) ── OFI veto 강화
   최상위 선결                            ├─ P4(zone 용도고정·MR한정)
                                          └─ P5(학습, P1 후행)
P3(LLM 복구) ── 완전 독립, 즉시착수
```

---

## 6. 매매 방식 — 어떻게 가야 하나

1. **끝물 추격을 멈추고 "움직임 시작"에 진입한다.** 즉발 `last.close` 대신, 과확장(ext≥block) 신호는 *근접 풀백 후 재개 확인(stop-break)* 시에만 진입. 추세 안 늘어난(ext<mid) 신호만 즉발 허용.
2. **음의 edge 엔진을 자금에서 격리한다.** Kelly가 이미 per-engine 차단 중 → eligibility 층으로 명시화(blanket OFF 아님, 표본 양수 포켓 보존).
3. **flow를 alpha가 아닌 veto로 쓴다.** TFI/CVD divergence = 소진 진입 차단(손실회피), 단독 진입신호 금지.
4. **LLM은 bounded informer.** 결정론 코어가 매매 주체, LLM은 schema로 신뢰성 확보 후 observe→enforce 채점된 보조.
5. **observe→enforce 게이트를 실제로 켠다** — 단 데이터 임계가 거래빈도와 정합해야(self_evo 50 동결 교훈). "측정 풍년, 행동 OFF" 함정 탈출.

---

## 7. 현 Phase 어디가 문제, 어디 보완

| 영역 | 상태 | 문제 | 보완 |
|---|---|---|---|
| zone overhaul P0-P4 | observe 라이브 | born-runaway 97%(먼 zone, momentum 부적합) | P4: MR한정 eligibility, 용도고정. P5+ 보류 |
| over_extension_gate | observe | 끝물 직접 처방인데 enforce 미전환 | **P2: cohort 후 enforce**(최고 ROI) |
| LLM 관리 | 사망 33h | staleness+경합+키절단 | **P3: GBNF+window+동시성**(즉시) |
| self_evolution | 동결 | min_cell 50 unreachable | P5: 재보정 or 동결 명시(P1 후) |
| 진입 selectivity | Kelly만 작동 | eligibility 층 부재(음수엔진 첫20건 무차별) | **P1: net-R eligibility**(근본) |
| alt_gate | 100% 차단 | 5종목 0건=EV 검증불가 | P6: shadow 재검증(저우선) |

---

## 8. 교차검수가 교정한 것 (정직성 기록)

**Codex(진단 claim 검증):**
- ✏️ "전 엔진 −EV"는 과장 → **고표본 주력 −EV**(소표본 양수 포켓 Scalp1mAlma/SpotPerpCVD 존재).
- ✏️ raw vs guarded 수치 혼합 교정(Breakdown raw −0.033 vs guarded −0.087). 일관되게 guarded 사용.
- ✏️ LLM 근본(15s stale-drop)은 **leading hypothesis, 직접증명 불가** → 수정에 진단로그 선행.
- ✏️ born-runaway는 **observe-only → realized −EV와 분리**(같은 레벨 혼동 금지).
- ✏️ P1 "정리"는 blanket OFF 아님(규칙 위반) → risk-monotonic suppression.

**GPT(플랜 아키텍처 감사):**
- ✏️ **scenario_queue 이중목적 = SSOT 오염(최대위험)** → over-extension 재진입은 **기존 pullback_queue.py(source 태그)** 사용. scenario_queue는 zone/MR 전용.
- ✏️ gate=verdict만, 큐 등록은 executor/coordinator(단일책임).
- ✏️ suppression 위치 = gate_policy 인접 eligibility 층(risk_engine/engine_profile 오염 금지), net-R SSOT.
- ✏️ LLM schema는 clamp **대체 아님**(런타임 안전 유지), `_REQUIRED_KEYS`만 파생.

**S0/S1:** S0(실거래누수)=0. S1=① LLM 관리 비작동 잔존(근본 미계측) ② staleness 단순확대=stale-price 청산위험 → 가격재검증 동반 필수.

---

## 9. 결정 필요사항 (주인님)

1. **착수 우선순위** — 권장: **P3(LLM 즉시·독립) + P2(over_ext enforce, 끝물 직접처방) 병행 → P1(eligibility)**. P1이 근본이나 effort L이라 P2/P3가 빠른 ROI.
2. **zone overhaul 처분** — 권장: **P5+ 보류**, scenario_queue 용도 고정(MR/zone), momentum은 over_extension 경로로. (P0-P4 관측인프라는 유지·활용.)
3. **LLM 방향** — ollama 무료 GBNF로 복구 vs 유료 Gemini 복귀. 권장: **무료 GBNF 먼저**(구조적 해결, 비용 0), 안정 후 유료 검토.

> 어느 방향이든 지시 주시면 단일 IMP 단위로 observe→검증(codex_required 슬래시)→enforce 사다리로 구현하겠습니다.

---

# Part 2 — "어디서 버는가" 조건부 EV (2026-06-12 추가, 주인님 피드백 반영)

> Part 1은 "왜 잃는가"였다. 주인님 지적: **"어떤 상황에서 버는가"가 빠졌다 — FearGreed=−0.33R은 너무 거칠다.**
> 도구: `scripts/analyze_conditional_ev.py`(net-R ↔ decision_id ↔ entry_decisions context, 97 paper close 전수 join).
> ⚠️ 정직: n=97 → directional(통계 확정 아님). 단 **여러 독립 cut이 같은 결론으로 수렴**하면 신뢰도↑.

## 2-1. 손실은 균일하지 않고 *집중*된다 (핵심 발견)

**Shapley-lite (leave-one-out PF):** 손실의 64%가 2개 fade 엔진에 집중.
| 제거 | 나머지 n | sum | PF | win |
|---|---|---|---|---|
| (전체) | 97 | −18.5R | 0.41 | 41% |
| −FearGreed | 77 | −11.9R | 0.49 | 42% |
| −FearGreed −LSR | 57 | **−6.6R** | **0.51** | 44% |
| −FearGreed −LSR −(소표본 3) | 51 | −3.6R | **0.65** | 47% |

→ **contrarian-fade(FearGreed+LSR, n=40)가 −11.9R = 손실의 64%.** 이 둘이 주 출혈원.

## 2-2. +EV/least-bad vs 손실 sink (조건별, n≥8)

**least-bad(breakeven 근접 — "벌 수 있는 조건"):**
| 조건 | mean_r | win | n |
|---|---|---|---|
| **OI 상승** | **−0.04R** | **67%** | 12 |
| TF 정렬(1h==4h) | −0.11R | 43% | 49 |
| high rvol | −0.11R | 50% | 20 |
| down_trend regime | −0.12R | 44% | 45 |
| funding flat | −0.12R | 43% | 65 |
| rs strong(상대강도 상위) | −0.14R | 45% | 31 |
| **LSR×funding_flat** | **+0.01R** | **55%** | 11 ← 유일 +EV 셀 |

**손실 sink(차단 후보):**
| 조건 | mean_r | win | n |
|---|---|---|---|
| **up_chop regime** | **−0.49R** | **25%** | 12 |
| funding negative | −0.36R | 37% | 30 |
| mid rvol(횡보대) | −0.31R | 36% | 33 |
| TF mixed(1h≠4h) | −0.25R | 40% | 47 |
| LSR×funding_neg | −0.60R | 11% | 9 |

## 2-3. 이게 말하는 것 = **레짐 게이트** (주인님 thesis 데이터 확증)

엔진들은 *균일하게* 나쁜 게 아니다. **chop(up_chop·mid-rvol)·TF불일치(mixed)·극단funding(neg)**에서 출혈하고,
**추세(aligned·down_trend)·OI상승·고rvol·상대강도상위**에서 breakeven 근접한다. 여러 독립 cut이 동일 결론으로 수렴:

```
나쁜 환경(차단): up_chop ∪ mid_rvol ∪ TF_mixed ∪ funding_neg     ← 출혈 집중
좋은 환경(허용): trend_aligned ∩ OI_up ∩ (high_rvol ∨ funding_flat) ← breakeven 근접
```

→ **레짐 게이트(momentum/fade 허용조건)** 가 손실을 구조적으로 줄인다. 주인님 제안(BTC>MA200·Funding 중립·OI증가·Breadth → momentum 허용 / 반대면 금지)이 데이터로 정확히 확증됨. **이게 진입 게이트보다 상위 레버.**

## 2-4. 빠졌던 계층 — 시장 → 종목 → 진입 → 관리

Part 1은 **진입**만 다뤘다. 자동매매 수익 = 4계층이고, 본 봇의 약점은 *상위 2계층*에 있다:

| 계층 | 현 상태 | 데이터 근거 | 보완 |
|---|---|---|---|
| **① 시장(레짐)** | **부재** (가장 큰 갭) | up_chop −0.49 vs down_trend −0.12; chop 차단 시 손실 대폭↓ | **레짐 엔진 신규** — trend×vol×funding×OI×breadth → momentum allow/block |
| **② 종목(selection)** | rs 기록만(미사용) | rs_strong −0.14 vs weak −0.21 | "좋은 종목 ≠ 지금 살 종목" — Scanner(상대강도/유동성) ⊥ Entry 분리 |
| **③ 진입(entry)** | Part 1 처방 | born-runaway, over_extension | over_extension enforce(P2) |
| **④ 관리(management)** | LLM 사망 + TIME_STOP capture −20% | analyze_early_exit | LLM 복구(P3) + 관리 기여도 측정 |

**가장 큰 구조적 추가 = ① 레짐 엔진.** STOCKBOT_V3의 Scanner/Observe/Entry/Manage 완전분리와 동일 철학.
코인에선 "끝물 추격", 주식에선 "장전 후보" 문제로 발현 — 뿌리는 같다(**좋은 종목 ≠ 지금 살 자리**).

## 2-5. LLM 역할 (주인님 동의 + V3 적용)

- **LLM = 해설자**(뉴스·섹터·실적·이벤트 *해석*), **NOT decision engine**(1m 타이밍·SL·TP·사이즈·체결).
- Decision Engine = 규칙(결정론 코어 S등급). LLM 단독 alpha 없음(문헌 p>0.34). → V3에서도 동일 원칙.

## 2-6. 갱신된 우선순위 (Part 1 + 레짐 추가)

```
P0(신규·최상위): 레짐 엔진 observe — trend×vol×funding×OI(×breadth) → momentum allow/block 계측
                 (이미 entry_decisions context에 전 입력 기록 중 = 즉시 observe 가능)
P1: 진입 selectivity (fade 엔진 FearGreed/LSR eligibility — 손실 64% 집중원)
P2: over_extension enforce (끝물 직접처방)
P3: LLM 복구 (독립·즉시)
P4: zone 용도고정 / P5 학습(P1후) / P6 alt재검증 / P7 join배관
```

> **데이터가 가리키는 단일 최고 레버 = 레짐 게이트.** "어디서 버는가"의 답은 *"chop를 피하고 추세+OI상승+TF정렬에서만 친다"*.
> 단 n=97 directional → 레짐 엔진은 observe로 배포해 cohort 확정 후 enforce(즉흥 금지, [[feedback_trading_algo_vetting]]).
