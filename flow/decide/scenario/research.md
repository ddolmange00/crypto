# flow/decide/scenario — 자료조사·아이디어 (research)

> 코드 = `engine/decide/scenario/` · 계획·완료보고서 = [plan.md](plan.md) · 인덱스 [flow/README](../../README.md).
> ⚠️ order-path/born_pct = codex_required 최고위험. 구현은 대표님+Codex 게이트.

---

## 2026-06-22 — 미러 스윕 #6 감사 (6파일 order-path 코어) + SOTA

### 감사 findings (researcher, **S0 4축 전부 clean·S1=0** — order-path 코어 안전)
scenario_queue.py(40KB)·pipeline.py(25KB)·scenario_fire·types·policy + 의존(zone_scenario·thesis_builder·executor) 전수.
- ⭐**born_pct 부호**: long `enter1<mark` + `sl<enter1<tp`(zone_scenario.py:222/277) / short 미러 `enter1>mark` + `tp<enter1<sl`(249/282). build_scenario_signal·thesis D1·compute_rr 3중 일관. **부호 역전 없음(S0=0)**.
- ⭐**좌표 lookahead**: fire trigger `_touched`=현재 mark만(scenario_queue.py:365), 재앵커 기준=frozen `enter1`(zone_scenario.py:438), live `m`은 free-fall 판정에만. enqueue↔fire tp 앵커 동일계산(`min{z.lo>enter1}`) = 과거 tp_room 사고(center-routing 불일치) 정합 복원. **미래/forming 0(S0=0)**.
- ⭐**frozen-mutation**: TradeSignal=frozen=True → `replace` 패턴만(scenario_fire.py:126), ZoneScenario=non-frozen이라 in-place 합법, 재앵커 rec=`{**rec}` 사본. **과거 Codex S1 재발 없음(S0=0)**.
- ⭐**kill_switch/실거래 우회**: fire는 executor full-gate만 경유(regime/reversal/SR/setup_quality/duplicate), risk_submit 직행 부재, broker=paper/binance_virtual 고정. fire_fn=None(--once)=주문0. **우회 없음(S0=0)**.
- fail-CLOSED: thesis build 예외·zone_aux 예외 = block(pipeline.py:218/257, 2026-06-21 Codex 경화). double-fire 차단(fire-after-save 불변+fired_legs idempotency). 고아 차단(진입후 ABORT금지→MANAGE 인계).
- **S2 uncertain**: 재앵커 RR churn — 가격 무변동 구조 재탐지로 tp 더 가까워져 D2 `rr<1.0` blocked→fire_block_count 누적→N회 ABORT 가능. **안전방향(보수적 차단)**, cohort 미검증 → forward 관측. **S3**: cooldown jitter(safe-leakage)·room_* stale(행동무관).

### SOTA (CLI gh+jina 심층 — exa/jina 바이너리 이 머신 미설치→gh api+r.jina.ai)
**메타결론: 현 구현이 production 베스트프랙티스를 이미 자체 재발명**(Nautilus FSM·fire-after-save·Freqtrade timeout-count·doomed-evict·cooldown·dedup·fire-시점 재앵커). 진짜 갭 2개:
- **TOP-1 확률적 maker 체결(touch≠fill)**: Nautilus `FillModel`(prob_fill_on_limit·prob_slippage Bernoulli). 현 MARKET fire=항상체결 가정. → named-scenario별 zone-touch→실체결 비율 observe 계측(project_maker_fill_study 패턴, scenario_transitions.jsonl fire_status 이미 기록). observe-safe·봇ON 데이터 후.
- **TOP-2 양측 first-passage expected-net-R**: P(TP-first) vs P(SL-first)로 RR 게이트(D2) 강화. first-hitting-time/triple-barrier(López de Prado) = 시나리오 terminal 3-set 동형. ⚠️drift 추정=과적합 함정 → **observe headline 먼저**(정적 RR과 나란히 기록), enforce는 데이터+대표님+Codex.
**TIER2**: 명시적 FSM TransitionTable(이미 우선순위 상태머신 보유=novelty 낮음)·timeout-count(=`_fire_block_abort_n` 이미 구현)·orderbook-aware maker-limit(WS 인프라 선결).
**기각**: Avellaneda-Stoikov/pure-MM(directional 도메인 불일치)·HFT 마이크로초(testnet 무관)·sweep-reclaim 별도 상태머신(STEP4서 "MR return=retest 진입=불요" 종결)·drift-enforce 직행(과적합)·정적 RR 추가 magic number(0-A 위반).
출처: Nautilus base.pyx/fill.pyx(24k★)·Freqtrade(51k★)·Hummingbot·first-hitting-time·triple-barrier(전부 gh api/r.jina.ai CLI).

### 보완 판정 (Codex 다운 — order-path는 코드 변경 안 함)
**코드 결함 0건** → 즉시 수정 대상 없음. order-path 코어 + Codex 다운이라 **코드 변경 없이 감사+backlog가 정답**(plan.md "order-path=대표님+Codex 게이트" 준수). 테스트 갭(재앵커→D2→fire_block 통합)도 order-path 크리티컬이라 Codex 검증 없이 작성 시 false-confidence 위험 → backlog. 자가검증=group A 4안전축 전수 확인(모델-독립 아님, Codex 복구 시 재앵커 경로[2026-06-21 신규] 교차 권장).

### backlog (전부 order-path/데이터 게이트 — 대표님+Codex)
- 재앵커 RR churn 빈도 cohort 측정 → 강도/거리 floor 판정(codex_quant).
- maker 체결확률 observe 계측(봇ON 데이터 후) → maker-limit 전환 근거.
- expected-net-R first-passage observe headline → (입증 시) D2 RR 게이트 강화.
- 재앵커→D2→fire_block end-to-end 통합테스트(Codex 게이트).

### 2026-06-22 (Stage1 R2 — ④ STEP4 6-named-scenario 종결)
- **재평가 결론: 6-named-scenario 전부 구현+배선+테스트 활성, 7-상태머신 불요 확정(전 type).**
  `_TIGHT_SCENARIO_TYPES`(zone_scenario.py:35)=breakout_retest_long·sweep_reclaim_L/S·support_breakdown_short
  → `_route_scenario_type`(engine+side, 미등록·AlBrooks/MaxPain carve-out→MR) → `_build_meanreversion(sl_mode=tight)`.
- **상태머신 불요 근거(0-A)**: 이벤트 검출(돌파/스윕/리클레임)은 *엔진 firing 조건이 이미 수행* —
  WyckoffUTAD docstring:7 "next bar reclaims"+reclaim_candle 검증 후 발화, WyckoffSpring 대칭, LiqRecover=
  liquidation_usdt 트리거. → 시나리오 층 close-based 재검출 중복 → tight-SL retest 기하 공급 + MR
  return-to-level 진입이 정답. `_next_state` 전 type→MR 폴백 유지(재배선 불요).
- 테스트: `test_route_scenario_type`(전 라우팅+carve-out)·`test_breakout_retest_long_tight_sl`·
  `test_breakdown_short_tight_sl`+sweep, 전부 PASS. **유일 잔여=reclaim/sweep 좌표공식 정밀화=Stage 2 데이터**.

### 2026-06-22 (Stage1 R7 — W6 거대함수 분할: executor 정리)
- executor `_execute_signal_locked` 668→505 LOC: gate 트리오 extract-method(over_extension/fee_edge/
  low_vol → _apply_*_gate, _apply_seq_gate 패턴). 전부 Codex /codex-review 행동보존 확인·byte-identical·
  coverage-pin(test_path_gate_coverage_pin) 갱신. order-path(최고가치) 정리 완료.
- scan(_run_scan_once_impl 1273)·check_and_act(1068) = doctrine-defer(PHASE_STATUS W6 "핵심경로 비차단·
  컴포넌트 작업 中 동반"=opportunistic). 고결합 mega-fn standalone 자율추출=회귀위험>이득(봇OFF 기능가치0).
