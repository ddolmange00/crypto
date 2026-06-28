# flow/decide/signal — ② 차트패턴/방향 (시그널 엔진) 계획

> 코드 = `engine/decide/signal/` · **이 파일 = 계획→완료보고서** · 자료조사·감사 = [research.md](research.md) · 인덱스 [flow/README](../../README.md).
> (§6 running log = C-캠페인 이력 보존; 신규 자료조사는 research.md 로.)
> 컴포넌트: ②차트패턴/방향(✅ C-1~C-6 완료) · 계층: Scenario(decide) · 전역 phase: [[PHASE_STATUS]]
> 상세 설계 SSOT: [[SIGNAL_SCENARIO_REDESIGN]](pipeline/board/) — A→A' 신호 결합·등급.

## 1. 목적
Observe 시장읽기를 **방향성 신호/시나리오**로 변환. ~50 시그널 엔진이 각자 setup 기반 방향(지지→롱/저항→숏)으로
TradeSignal 발화 → 합의 결합 → 등급 → 진입. **결함은 ①과 동형**: "어떤 신호냐"가 아니라 "어떻게 합치고 등급매기나"
(수동 보너스·가산 boost → 상관 이중카운트, AUC 0.49).

## 2. 구조 (모듈 맵 — 7계층 경로 engine.decide.signal.*)
| 모듈 | 역할 | 상태 |
|---|---|---|
| `engine_registry.py` | lifecycle filter free-func(active_subset/partition_shadow, bot+main 공유=이미통합). EngineRegistry 클래스=test-only dead. @register_engine=미구현(연기) | 🟢 (C-6 해소) |
| `engine_roster.py` | 라이브 엔진 NAME roster SSOT(main scan 50 + WS fast-path 3 union) — 의미맵 coverage 기준 | 🟢 (C-6, observe) |
| `engine_lifecycle.py` | ACTIVE/DISABLED_MAINTENANCE/EXPERIMENTAL+AUTO_SUPPRESSED(shadow) | 🟢 라이브 |
| `engine_profile.py` | per-engine 측정/조건 프로필 + build_entry_decision + compute_conviction(①D 완료) | 🟢 라이브 |
| `base.py` | SignalEngineProtocol.evaluate(snapshot)→TradeSignal | 🟢 |
| `multi_tf_confluence.py` | 4-TF 합의 boost +5/+12/+20/+30 (**가산 — C-1서 IC·√N_eff 교체**) | 🔴 라이브(교체대상) |
| `trend_pullback`·`breakdown_signal`·`multi_tf/*`·`setup_primitives` 등 ~50 엔진 | 각 setup 발화 | 🟢 라이브 |
| `thesis_type.py` | engine→thesis_type 라우팅 SSOT(ENGINE_THESIS allowlist) | 🟢 |
| (cross) `engine.observe.analysis.cross_engine_confluence` | 직교그룹 √N_eff 합의(①slice A, observe) | 🟢 observe(C-1 재사용) |
| (cross) `engine.observe.analysis.effective_breadth` | IC 결합 수학(①토대, 재사용) | 🟢 |

## 3. 설계·업그레이드 계획 (A→A', 상세 = [[SIGNAL_SCENARIO_REDESIGN]])
**①의 effective_breadth/IC 결합을 엔진 합의에 적용**(가산 boost→IC-weight·√N_eff) + 패턴은 기하 아닌 *확인조건*으로
채점(folklore 차단) + 시나리오 분류기(geometry+volume+approach→thesis_type) + order-flow 게이트(absorption→
anticipatory / exhaustion→suppress = 1m −EV 치료). 척추 = IR=IC·√N_eff(①과 동일). 방향=setup 불변(veto 금지).

**빌드 순서**: **C-1(다엔진 합의 IC·√N_eff, ①툴킷 직접적용, codex_req)**→C-2(신호품질 6그룹)→C-3(시나리오 분류기)→
C-4(order-flow 게이트, 1m −EV)→C-5(folklore 차단+thesis_type conflict)→C-6(EngineRegistry 통합)→C-7(등급 AUC, 봇ON후).

## 4. 목표
- 가산 boost 제거 → 상관 엔진 이중카운트 해소(N_eff). 직교엔진 합의 보상.
- 패턴 folklore(대칭삼각/페넌트/표준플래그/wedge) 방향 trigger 차단(기하≠수익, Lo 2000).
- 1m momentum 끝물추격(−EV) → exhaustion suppress.
- 등급 percentile+단조 net-R+AUC>0.55(현 0.49) 검정은 봇ON 후 제일 마지막(Stage 2) → 등급 enforce 강도는 그 뒤 조정.
- 각 슬라이스: 회귀0 + codex_required면 Codex/deep-review 검수(S0만 차단) + 문헌 prior(0-A).

## 5. 완료사항
| 항목 | 일자 | 검증 | 커밋 |
|---|---|---|---|
| (착수) 2-패널 연구종합 → A' 설계 SSOT | 06-20 | 문헌 prior(0-A) | e44eecf |
| C-1: 다엔진 합의 √N_eff 결합(`engine_consensus.py`, observe) — 가산 boost A' 대체 | 06-20 | 5434 PASS, Codex(S2 taxonomy·S3 보완) | 562d276 |
| C-2: 단일신호 6차원 품질(`signal_quality.py`, observe) — cross-DIMENSION √N_eff + thesis-aware veto | 06-20 | 전체 PASS+17신규, Codex xhigh S0/S1=0(S2 regime의미·S3 이중호출 수정) | 7b0b917 |
| C-3: price-action 시나리오 분류기(`scenario_classifier.py`, observe) — Spring/Breakdown/MR 판별 + route 일치 기록 | 06-20 | 전체 PASS+12신규, Codex xhigh S0/S1/S2=0(S3 mark가드) | 555af9e |
| C-4: order-flow 상태 라벨(`order_flow_state.py`, observe) — ABSORPTION 축(over_ext relabel, 재계산 0) | 06-20 | 전체 PASS+12신규, Codex xhigh S0/S1/S2=0(S3 non-mapping 가드) | 70d1a50 |
| ⭐라이브 검증: C-1~C-4 observe 필드 실데이터 populate + 방향=setup 불변식(continuation veto/reversal 면제) 라이브 확인 | 06-20 | 발주 0 smoke, 파이프라인 무크래시 완주 | (검증) |
| C-5: folklore 차단(weapon-toggle default-OFF) + pattern_tier observe + thesis_type med-conflict 해소 | 06-20 | 전체 PASS+15신규, Codex xhigh S0/S1=0(S2 metadata drift·S3 docstring 수정) | c978371 |
| C-6: 라이브 엔진 roster SSOT(`engine_roster.py`, 두 풀 union) + cross-map drift coverage | 06-20 | 전체 PASS+7신규, Codex xhigh S0/S1/S2=0(S3 regex 주석) | (커밋중) |

## 6. 자료조사·아이디어 (running log — 새 파일 금지, 여기 날짜로 누적)
### 2026-06-20 (② 착수)
- **2-패널(내부 signal-layer 지도 + 외부 TA/quant)** → 핵심: ②결함=①과 동형(수동 보너스·가산 boost→AUC0.49).
  기하≠수익(Lo-Mamaysky-Wang 2000), edge=확인조건(volume·location·HTF). 34엔진 ρ̄0.5=N_eff~1.9(√1.9 boost).
- 내부 gap: ①EngineRegistry 통합 ②신호품질 IC등급(①툴킷 적용) ③STEP4 breakdown+7-state ④anticipatory engine ⑤folklore/conflict.
- 패턴 등급: A(cup-handle/inv-H&S/double-bottom)·B(strict)·**C folklore 차단**(대칭삼각·페넌트·표준플래그·wedge).
- 시나리오 판별자: Spring(1~2%관통+abnormal vol+종가 reclaim) vs Breakdown(종가 beyond+follow-through+no reclaim).
- order-flow state: absorption→anticipatory / exhaustion(z≥|2|·>1.5-2ATR·CVD div)→suppress / ambiguous→confirm.
- **C-1 구현**: `engine_consensus.compute_engine_consensus`(cross_engine √N_eff 재사용)→boost_v2(=√N_eff-aware,
  상관 multi-TF 무보상[4 price그룹→+0] / 직교 4그룹→+30 = D2 치료). observe(bot_scan 로그, 라이브 count-ladder 불변).
  Codex S2 보완: 직교엔진 4종(FundingFlow/LiquidityGap/FearGreedExtreme/Tier1LiquidationReentry) 그룹 taxonomy 추가.
  ⚠️ 잔여(enforce 전): boost_v2 를 entry_decision context 에 전 결정 기록(현재 n_groups≥2 로그만 — 0-baseline 표본편향).
- **C-2 구현**: `signal_quality.compute_signal_quality(side, engine, ctx)` = 한 신호의 **cross-DIMENSION** 품질
  (C-1=cross-ENGINE 과 직교, 박사 진단으로 중복 아님 확인). 6 차원(HTF25·location20·volume/CVD20·momentum15·
  geometry10·context10) ctx **재사용**(재계산 0) → 차원 상관 부분행렬 `n_eff_from_corr` → `Q·√N_eff`(raw 가중합
  금지=D2 치료, conviction 동형). hard-veto = **thesis_type-aware**: HTF 역행 veto 는 continuation(TREND_PULLBACK/
  BREAKOUT)만, reversal(지지반등롱 등)+UNKNOWN+med-conflict 3엔진 면제(방향=setup 잠금 보존, load-bearing).
  engine_profile `_build_decision_context` return 직전 주입(sq_* observe, 라이브 불변, env
  CRYPTO_SIGNAL_QUALITY_OBSERVE_ENABLED). Codex xhigh: observe-only+방향불변식 유지 확인, S0/S1=0. 수정:
  S2 regime_verdict 매핑(allow/block=방향-무관 favorability지 bull/bear 아님 — 폐기된 방향읽기 재도입 차단),
  S3 empty-dims veto 이중호출 제거. **잔여(enforce 전)**: sq_score 를 entry_decision 에 전 결정 기록(forward AUC),
  차원별 IC 측정 후 가중 보정(현 weight=문헌 prior), geometry 차원 입력 빈약(over_ext_score 역수 단일).
- **C-3 ⚠️ staleness 발견 + 구현**: 박사 grounding 결과 STEP4 시나리오 스캐폴딩(`zone_scenario.scenario_type` 필드·
  `build_zone_scenario` 디스패처·`_route_scenario_type` 엔진명 라우팅·tight/deep SL·MR byte-identical)이 **이미
  빌드·live**(진입 churn 작업서, 메모 "구현 대기"는 stale). 메모대로면 재구현 함정. **진짜 남은 갭 3개**:
  ①상태머신 S1+ 분기(`_next_state_momentum`/`_next_state_sweep`, scenario_queue.py:374-376 주석 스텁) —
  **행동변경**(born_pct 부호 S0·고아 불변식 S1·codex_required), ②SSOT 드리프트(엔진명 frozenset vs
  thesis_type.ENGINE_THESIS 이중맵 → resolve_thesis_type 통일, momentum-impulse 제외 curation 보존 필수=
  naive BREAKOUT→tight 는 over-route S1), ③**price-action 분류기(observe)** ← 이번 구현.
  `scenario_classifier.classify_scenario(side, candles, zone.lo/hi, mark, route_scenario_type)` = 후보가 닿은
  target zone 과의 실제 상호작용(침투%·reclaim·follow-through·비정상거래량)으로 Spring(sweep_reclaim)/Breakdown/
  MR(mr_bounce)/ambiguous 분류 + **엔진명-라우팅과 일치 여부**(route_agrees) 기록. 라우터는 *엔진 이름만* 보고
  scenario_type 정함(live 가격행동 blind) → 분류기가 그 검증층. `_build_decision_context` zone 블록서 _sup/_res
  (.lo/.hi)+candles_15m **재사용**(재계산 0) 주입. scn_pa_* observe(라우팅/상태전이/사이징 불변, env
  CRYPTO_SCENARIO_CLASSIFIER_OBSERVE_ENABLED). Codex xhigh: observe-only+long/short 부호정합 확인, S0/S1/S2=0,
  S3 mark _finite 가드. **잔여(enforce 전)**: ①②는 cohort(route_agrees=False 진입의 net-R 열위 검정)+Codex
  /codex-safety·/codex-quant 후 = 대표님 결정 게이트(order-path born_pct 행동변경). breakout_retest PA 탐지는
  반대-레벨 맥락 필요라 보류(엔진명 라우터가 _BREAKOUT_RETEST_ENGINES 담당).
- **C-4 ⚠️ 중복·반증 진단 + reframe**: 박사 진단 — 설계의 "exhaustion→suppress" 게이트는 over_extension_gate
  (ext_score×flow_confirm 2-factor, 이미 observe)와 **~70% 중복** + **데이터 반증**(project_over_extension_
  enforce_refuted: ext↑→net-R↑, would-block=least-bad, 진짜 손실원=저-ext chop). → suppress 명제 과신 금지·
  enforce 금지. **유일 비중복·비반증 축 = ABSORPTION**(저-ext+강한 방향 flow+고거래량=매집, over_ext action이
  저-ext를 전부 `pass`로 뭉개 "흡수 vs 무신호" 구분 못 함). born_pct pullback 불변은 1m momentum 경로
  (Scalp1m entry=last.close, build_zone_scenario 우회)를 안 덮음 → 거기서 흡수 라벨 차별가치.
  `order_flow_state.classify_order_flow_state(verdict)` = over_ext verdict **컴포넌트만 재사용**(재계산·새
  z-score·네트워크 0 = lookahead·learning-loop codex_required 위험 0 — C-2 vs conviction 동일 규율).
  ABSORPTION/EXHAUSTION(over_ext block relabel)/AMBIGUOUS. over_ext _thresholds() 재사용(임계 드리프트 차단).
  engine_profile over_ext 블록서 _oev 재사용 주입. of_state observe(over_ext 단일 SSOT action 경로 불변, env
  CRYPTO_ORDER_FLOW_STATE_OBSERVE_ENABLED). Codex xhigh: pure relabel·재계산/lookahead 0·observe-only·분류
  정합 확인, S0/S1/S2=0, S3 non-mapping flow_components 가드. **잔여(enforce 전)**: real-taker footprint
  (cvd_imbalance.net_taker_imbalance + divergence_baseline lookahead-safe z)로 흡수정밀화=enforce-grade(§6
  Codex+Quant 필요), of_state 를 1m/scalp cohort 로 절대검정(흡수 진입 net-R 우위), exhaustion-suppress는
  refuted 코호트 뒤집기 전 enforce 절대금지.
- **⭐ C-1~C-4 라이브 검증(2026-06-20)**: 대표님 지시로 봇 켜 기계검증. 라이브 BTCUSDT 스냅샷으로
  `_build_decision_context` 호출 → sq_*/scn_pa_*/of_* 전부 실데이터 populate(None 아닌 sane 값), 파이프라인
  무크래시 완주(FearGreed API 실패도 graceful). **방향=setup 불변식 라이브 확정**: htf=-4 하락추세서
  TrendPullback(continuation)=HTF veto YES / SupportDipLong·WyckoffSpring·CrowdFade(reversal)=면제 → 지지반등롱
  생존. 데이터 수집(쓰레기 코호트) 안 함=순수 기계검증. 결론=봇 ON-for-data 는 시스템 완성 후(도리 "진입확립
  전 데이터=쓰레기").
- **C-5 folklore 차단 + thesis 해소**: 박사 진단 — 차트패턴 13개 *전부 live*(env default ON, docstring
  "default-OFF"는 stale 거짓), tier 메커니즘 부재(전 패턴 flat +3), folklore 5종 evaluate()=순수 geometry
  (확인조건 0=Lo 2000). **PART1**: ①`pattern_reliability.py` PATTERN_TIER(A 5/B 3/C_folklore 5) observe label
  (engine_profile ctx 주입, C-7 등급 소비후보) ②folklore 5종(SymTriangle·Bull/BearFlag·Rising/FallingWedge)
  weapon-toggle **default-OFF**(EntryPluginSpec.default_enabled=False, env=1 가역 재활성 — 도리 #6 허용·behavioral·
  bot OFF·design §3.1 승인). **PART2** thesis_type med-conflict 해소(observe-safe, 유일 소비자=signal_quality):
  MaxPainPin LIQUIDITY_SWEEP→**RANGE_REVERSAL 교정**(magnet fade, sweep 기하 없음, scalp 일치), CVDDivergence=
  TREND_PULLBACK 확정(continuation, 충돌은 regime_side_gate 독립주석)·Day5m=BREAKOUT 확정. `_HTF_VETO_EXCLUDE_
  ENGINES` {CVDDivergence,Day5m,MaxPainPin}→**{Day5m}만**(CVDDivergence veto 적용=교정, MaxPainPin reversal 자동면제).
  Codex xhigh S0/S1=0(folklore 가역+no-crash·thesis observe-safe·MaxPainPin=RANGE_REVERSAL 정답 확인). 수정:
  S2 metadata drift(env_governance default·synthetic usage·system_registry enabled_by_default가 folklore를
  default-ON으로 거짓표기 → default_enabled 반영, 일관성 테스트 PASS)·S3 docstring drift. **잔여**: folklore
  net-R 절대검정은 봇 ON 후(가역이라 재활성 가능), tier-C down-weight enforce=C-7.
- **C-6 EngineRegistry 통합**: 박사 진단 — **~70% 설계메모 과장**(C-1~C-5 동형). `@register_engine` 데코레이터
  =미구현(docstring 약속만), `EngineRegistry` 클래스=tested-but-dead(프로덕션 미인스턴스화), lifecycle 필터
  (active_subset/partition_shadow free-func)=이미 bot+main 공유 통합. 흩어진 per-engine 맵=의도적 계층분리
  (god-object 통합은 회귀). **진짜 갭=엔진 풀이 둘**(main scan taxonomy 50 + WS fast-path `fast_path_runner.py`
  Tier1 3종)인데 NAME roster SSOT 부재 → 의미맵 드리프트 미강제(test 가 hand-maintain 53명). `engine_roster.py`
  =두 풀 union roster SSOT(`class_to_logical` = resolve_logical_name 문자열판 재사용, override+suffix-strip).
  test_engine_roster=cross-map coverage(roster⊆ENGINE_THESIS no-UNKNOWN·양방향·sl_basis 전건·WS↔runner 일치),
  test_thesis_type hand-roster→derive 교체. pure-additive(엔진 풀/order 경로 불변, byte-identical, 생산 소비자 0).
  Codex xhigh S0/S1/S2=0(class_to_logical 53전수 resolve_logical_name 일치·완전성·byte-identical 확인, S3 regex 주석).
  **연기(behavioral, 봇 ON·안정화 후)**: @register_engine 자체등록·풀 조립 통합(무edge, order-path-adjacent).

## 7. 감사 루프 완료보고서 (2026-06-22 — 미러 스윕 #5)
**목적**: ②차트패턴 ~86파일(66 최상위 + chart_patterns 7 + multi_tf 8 + alt_specific 5, engine_profile 96KB)을 C-1~C-6 캠페인 후 정밀 재감사 — order-path 인접·Codex 다운이라 observe-safe 보완 위주.
**방법**: researcher ×4 그룹(결합코어/게이트/엔진배치1/엔진배치2) + general-purpose 웹 SOTA(CLI exa+jina). 상세 [research.md](research.md).
**결과: 전체 S0/S1 = 0** — 성숙·안전. forming-drop 전TF 이중방어 + 엔진별/중앙 부호가드 + alt_gate 차단부호 정확 + self-fetch 공개GET 경계 clean.
**보완(✅ observe-safe)**: ⭐**docstring 드리프트 3건 정정**(`signal_quality`·`scenario_classifier`·`order_flow_state` — "observe-only/byte-identical/안 읽음" 거짓라벨 → ④-D′ tilt 가 favorability 로 읽어 analysis_score ±5→fire-grade 변경 명시). 코드 무변경, **감사 정확성 보호**(Codex 다운 자가검수 오도 방지). ⚠️0-A: entry_evidence.py/test 는 이미 정확 → 그룹 A 과지적 기각.
**검증**: 5597 PASS(doc only 무변경). ⚠️자급검증(Codex 프로세스 사망). order-path tilt 경로는 Codex 복구 시 교차 권장(현재 doc 정정뿐 S0위험 0).
**backlog**: multi_tf +30→√N_eff 실교체(C-1, codex_required)·online eligibility regret-balancing(SOTA, learning_loop)·consensus 실측상관(결합가중 Equal 유지)·alt_gate cosmetic 위생·session/donchian SL-floor·FundingFlow 토글 parity. 차트패턴 edge=방향 setup 으로만(Mt.Gox 실증: 오늘날 시장 일반화 불가) + cohort 실측.

## 8. ⭐ P1b — scan/alt_gate directional-veto 제거 + G1 fill 재진단 (2026-06-29)
> graded-entry-lifecycle §a 후속. SSOT=[[GRADED_ENTRY_LIFECYCLE_DEEP_SPEC]]·grade plan §7. 대표님 승인(scan 전체 캐스케이드).

**구현(✅ 커밋, pytest 5695 PASS, 2-lens S0=0):**
- `alt_gate.py` 방향-편향 score veto 2곳 제거(도리#1): ①`_evaluate_small_alt_hard_gate` step6 `analysis_score<entry_score_min` → tier sanity 만 ②major_alt `btc_misaligned and analysis_score<threshold` → 기록만(passed=True). side-neutral 품질(rvol/quote_vol/spread/orderflow/liquidation)은 유지.
- `bot_app/scan.py` alt(801)/micro(832)/adx(856) 하드드롭 `continue` → observe-only. legacy classify_alt_gate(GATE_EXECUTE/SHADOW) 제거. news_gate 유지(재난안전).

**⚠️ 정직 재진단(라이브 02:12 P1a 재시작 후 로그):** 위 변경은 **도리#1 정합·올바른 정리지만 binding 0-fill 차단이 아니었다.**
1. **enqueue 가 scan 게이트보다 上流**(`scan.py:721` build_entry_decision→maybe_enqueue_scenario, 게이트 764+). → scan-time `SKIP[drop]`/`OBSERVE` 는 *초기 fill 무관*(이미 enqueue). 효과=하류 add-on/reverse_exit 재활성(2-lens S2: 저품질 재신호 피라미딩 가능 — 설계확인 대상) + 도리#1 정합.
2. **fire-time grade-C 차단은 P1a 가 이미 해소**(02:12 재시작 후 "grade C block" 로그 소멸).
3. **P1a 후 진짜 binding 0-fill = `Invalid position size from signal risk`**(`executor.py:734` qty≤0; combined_mult=grade scout 0.25×·kelly_factor 등이 qty 를 0/min_notional 미만으로) + `fee_edge`(정당 -EV). → **deep-spec §a 사이징(grade_sizing/kelly scout floor ≥ min_notional)** 이 진짜 다음 작업.

**다음(대표님 승인 2026-06-29):** P1b 유지 + §a scout 사이징 floor 착수(`Invalid position size` 0-A 정밀진단=어느 factor 가 qty 를 0으로 만드는지 → scout/kelly 바닥 ≥ 거래소 min_notional).
