# 진입+시장관찰 15단계 실흐름 지도 + 결함목록 (SSOT)

> 2026-06-15 대표님 지시(급급한 듬성듬성 금지 → 세분화·분류·모듈매핑). read-only 조사(코드 미수정).
> 워크플로 wc5s340e1 (13 에이전트, 소비자 grep 추적). 단계=관찰 O1~O5 + 진입 E1~E10.
> 최종 목적: O4→E2/E5/E7 연결부 미배선·우회·죽은 피처 봉합. 봉합(Phase C/D/E)은 codex_required.

# CRYPTO_PROJECT 진입+관찰 파이프라인 15단계 통합 실흐름 지도

> 범례 — 상태: working(작동) / partial(부분) / observe_only(관측만) / dead(죽음) / gap(부재). 우선순위: P0(치명)~P3(사소).
> 핵심 통찰(검증됨): **관찰값(O1~O5)·진입컨텍스트(O4)·판단값(conviction/eligibility/btc정렬)이 대량 산출되나, 실제 fire-시점 의사결정은 전부 fresh-recompute 로 우회 → 산출물의 절대다수가 journal/dashboard/offline-learning 전용 죽은 산출물.** O4 87개 ctx 키 중 라이브 진입결정 직접 구동 0건.

---

## [관찰] O1 데이터수집 — LiveMarketDataClient.get_snapshot → MarketSnapshot

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| market_data.py:330-510 | get_snapshot | 7 클라이언트 | MarketSnapshot(31필드) | bot.py:2707-2782, main.py:273, confluence.py:127 | working | 컨테이너 정상 | WS 1m/Tier1 경로 snapshot=None 진입 | 타당 | P2 |
| binance_live_client.py:633 | get_candles | klines 15m/1h/4h/1d | candles_* | 전 signal 엔진 + confluence:131 | working | 없음 | 없음 | 타당 | none |
| market_data.py:344-369 | get_snapshot | klines 1m~1mo | candles_1m/3m/5m/30m/1w/1mo | scalp/day 엔진, btc_multitf, sr_levels | working/partial | trend_30m/1w/1mo=record-only | OFF시 empty→자동skip | 타당 | P3 |
| binance_live_client.py:209/282 | get_mark_price/funding | premiumIndex | mark_price, funding_rate | risk_engine:510/577, trend_pullback:101, confluence:152 | working | 없음 | 없음 | 타당 | none |
| binance_live_client.py:415 | get_long_short_ratio_percentile | LSR 24h 롤링 | long_short_ratio_pct | **engine_profile:509→entry_decisions.jsonl 뿐** | observe_only | **죽음**(signal=절대임계 2.5/0.4) | 해당없음 | 타당(설계상observe) | P2 |
| binance_live_client.py:457/482 | get_top_trader/taker_ratio | topLongShort/taker | top_lsr/taker_ratio | crowd_fade_signal:88/120(실발화)+a5_observe | working | a5_observe=journal | 없음 | 타당 | none |
| market_data.py:95 | (event_flags 필드) | 미설정 | event_flags=() 항상빈값 | events.py:34, confluence:153 | **dead** | **미생성 producer 부재** | 해당없음 | 소비코드만 타당 | **P1** |
| market_data.py:94 | (news_sentiment 필드) | 미설정 | news_sentiment=None | events.py:70-73, confluence:152 | dead | 의도적 dormant | 해당없음 | producer 의도부재 | P2 |
| market_data.py:100 | (speech_events 필드) | 미설정 | speech_events=() | confluence:160→aggregator:96 | dead | 미생성 producer 부재 | 해당없음 | 소비만 타당 | P2 |
| confluence.py:318/327 | analyze_snapshot | getattr(macro_bias/events) | None(미실행분기) | 해당없음 | **dead** | **존재안하는 필드명**(실제=macro_events/event_flags) | 해당없음 | 부타당(0-A위반성) | P2 |
| us_market_client.py:100 | get_live_snapshot | yfinance | us_indices | confluence:157 evaluate_market_bias만(직접read 0) | working | 없음 | daily_bias 직접 fetch(bot.py:1940)=이중소스 | 타당 | P3 |

## [관찰] O2 레짐·추세상태 — 6경로 공존(macro/confluence/cell/policy/classifier/engine_gate)

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| macro_regime_provider.py:135 | get_macro_regime | macro_bias(yfinance+FRED) | risk_regime/threshold_regime | preset_selector:79, market_data:27→20+엔진, session:287 | working | reasons=로깅 | 없음(SSOT) | 타당 | none |
| regime_classifier.py:118 | classify_momentum_verdict | ctx 스칼라 합성 | momentum_verdict/block_reasons | **thesis_builder:233 D3 veto(enforce)**, engine_profile:955(observe) | working | engine_profile ctx 경로=observe | trend-follow+misaligned 3-AND 일때만 | 타당(§Part2 실측) | P2 |
| confluence.py:110 | classify_regime+apply_regime_direction_policy | 1d 추세 | block_long/block_short | **40+ 신호엔진 방향 hard-block** | working | 없음 | soft(env) 전환시 regime단독차단만 해제 | 논쟁적(지지반등롱 +EV blanket차단) | **P1** |
| regime_side_gate.py + executor.py:1359 | evaluate_regime_side | signal,snapshot,cutoff | side_blocked/effective_score | executor:329(enforce 실차단) | working | shadow_runner=부수 | execute_signal 경로 전용 | 타당 | none |
| regime_engine_gate.py + executor.py:1422 | evaluate_regime_fit | engine×regime | should_block | executor:323(default off=no-op) | observe_only | default off→라이브 0차단 | default off=전진입 우회 | 타당 | P3 |
| regime_policy.py:30 + executor.py:256 | regime_from_bias_verdict | DailyBias verdict | grade_regime(on/neutral/off) | executor:261 resolve_tier_policy | working | base.py:111 regime필드=vestigial | macro(5min) vs grade(daily) 이중피드 divergence | 타당(divergence 의심) | P2 |
| btc_multitf_state.py:114 | build_btc_multitf_state | BTC 전TF EMA | trend_confidence/htf_align_score | **engine_profile:635 ctx 기록 + dashboard:3098 뿐** | observe_only | **죽음(거의)** — 진입결정·사이징·conviction 무소비 | **전 진입경로가 우회** | 타당하나 '1순위BTC' 미션 미배선 | **P1** |
| technical.py | trend_direction_from_candles | candles, EMA | bullish/bearish/None | **전 추세산출 단일SSOT**(regime_cell/btc/thesis/profile) | working | 없음 | 없음(순수함수) | 타당 | none |
| daily_bias_report.py + bot.py:1948 | generate_daily_bias | macro/event/구조 | verdict | bot.py:2348 STAND_DOWN early-return, grade tier | working/partial | confidence/score/reasons=알림만. **FAVORED 방향선호 미연결** | STAND_DOWN scan-wide | 타당(방향산출 일부미소비) | P2 |

## [관찰] O3 구조지도(S/R) — sr_levels SSOT vs key_levels 진입게이트 이원화

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| sr_levels.py:292 | build_sr_map | snapshot, tfs | SRLevelMap(by_tf GradedZone) | zone_scenario:93/255(LIVE좌표), engine_profile:541(observe) | working | raw강도 필드 하류 미소비 | sr_gate/signal은 key_levels/vpvr 직접소비 | 타당 | none |
| sr_levels.py:306 | select_style_sr | srmap, sr_tfs, mark | StyleSR(경계 hi/lo) | **zone_scenario:96→build_zone_scenario→fire(LIVE)** | working | 없음(유일 살아있는 O3 출력) | 없음 | 타당 | P3 |
| sr_levels.py:325 | select_directional_sr | srmap | StyleSR(center기준) | engine_profile:549/563→ctx, btc_multitf:180 | observe_only | **예** — ctx/btc_multitf as_dict 뿐 | 진입은 select_style_sr | 타당(표시분리) | P2 |
| sr_levels.py:355 | select_significant_sr | srmap, top_n | prominence 상위 zone | engine_profile:556→dashboard:3087 | observe_only | **예** — 100% dashboard 전용 | 진입 미호출 | 타당 | P2 |
| sr_levels.py:60 | build_tf_levels(GradedZone) | TF캔들, ATR | prominence_atr/touch/volume/age/width/n_levels/family_density | **5필드 production 소비자 0(tests뿐)**. family_density만 density로 운반 | **dead** | **치명** — raw강도 6필드중 5개 의사결정 미소비 | 강도기반 선택 부재(거리만) | 산출타당, 미연결 | **P1** |
| zone_scenario.py:142 | build_zone_scenario(density) | family_density | ZoneScenario.density | scenario_queue:248(journal), Position.exit_target_density | **dead** | **예** — Position까지 plumb 되나 청산/관리 READ 0 | 강도게이트 부재 | 운반타당, 활용0 | P2 |
| support_resistance_gate.py:167 | evaluate_sr_entry_gate | signal, snapshot→key_levels | SRGateResult(blocks) | **executor:1502(LIVE 차단)** | partial | support=enforce, resistance default off | key_levels(하드코딩 strength)에 의존=sr_levels 우회 | 타당하나 강도 SSOT 이원화 | **P1** |
| key_levels.py:55 | analyze_key_levels | price, 1d/1h | KeyLevel(strength 하드코딩 1-5) | sr_gate:181(LIVE) | working | 없음 | sr_levels는 price만 ingest, strength 버림 | 타당하나 강도 하드코딩(0-A 충돌) | P2 |

## [관찰] O4 진입컨텍스트피처 — engine_profile._build_decision_context (87 키)

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| engine_profile.py:496 | _build_decision_context | regime 인자 | ctx['regime'] | engine_eligibility:171(elig=죽음), dashboard | observe_only | 예 | executor:327 별도 live snapshot | 타당, 미배선 | P2 |
| engine_profile.py:531-575 | 파생계산 | candles | trend_1h/4h/atr_pct/rvol_15m | engine_eligibility(죽음). **thesis_builder:145 fresh 재계산(ctx 미참조)** | observe_only | 예(ctx사본) — 재계산본이 D3에 살아있음 | thesis D3 fresh recompute | 재계산 lookahead-safe | P2 |
| engine_profile.py:538-568 | per-TF S/R | sr_levels selectors | sr_15m/1h/4h_* (~16키) | dashboard:3080 뿐 | observe_only | **예**(코드주석 자인 'record-only') | 진입좌표=zone_scenario 독립 | 타당 | P3 |
| engine_profile.py:602-620 | MTF 추세라벨 | candles_per_tf | trend_1m~1mo, align_score | dashboard:3071 뿐 | observe_only | **예 전부**(코드주석 '어떤 진입결정도 안읽음') | confluence MTF 별도 | 타당(forward cohort 후) | P2 |
| engine_profile.py:635-651 | BTC 정렬 observe | snapshot.btc_multitf_state | btc_trend_confidence/btc_thesis_aligned | btc_thesis_aligned→carry(scenario_queue:162 '안읽음'). 나머지 dashboard | observe_only | **예** — '대표님 thesis 1순위'가 측정만 | carry되나 D3는 심볼4h 재계산 | 타당, 게이트미배선 | **P1** |
| engine_profile.py:710-757 | B2 ZoneMap | _srmap, entry/sl/tp | zone_*/eqr_*/tp_* (18키) | eqr→EQS 내부재사용(EQS도 죽음). dashboard | observe_only | **예 대부분**(주석 '소비자 0') | 좌표=zone_scenario 독립 | 수식타당, enforce 보류 | **P1** |
| engine_profile.py:776-785 | A1 EQS | ctx 재사용 | eqs_rr/eqs_grade | dashboard:2974 뿐. **thesis D2는 fire mark RR 재계산** | observe_only | 예 | thesis:214 compute_rr 재계산 | 타당, 이중산출 | P2 |
| engine_profile.py:843-849 | B5 approach | snapshot, side | appr_character/predicts/aligned | scenario확률(죽음)+dashboard. **D6은 재호출** | observe_only | 예(ctx사본) | thesis:254 classify_approach 재호출 | 타당, 이중산출 | P2 |
| engine_profile.py:868-871 | Phase C 확률 | appr/liq_trap 재사용 | scenario_p_hold/break/sweep | dashboard:3062/3142 뿐 | observe_only | **예** — A/B/C 확률 발주 미반영 | 시나리오큐=좌표도달만 | 타당, enforce 캘리브 후 | **P1** |
| engine_profile.py:889-893 | over_extension ctx | over_ext_gate | over_ext_score/action | live 0건. cohort join 뿐 | observe_only | 예 | executor:613 fresh 재호출 | 타당, cohort전용 | P2 |
| engine_profile.py:964-966 | 레짐엔진 observe | ctx 합성 | regime_verdict/label/block_reasons | carry(scenario_queue:160). **thesis D3 fresh recompute** | observe_only | **예**(carry사본) — scenario_queue:156 '안읽음' | D3:233 fresh recompute | 타당(재계산SSOT), carry dead | **P1** |
| engine_profile.py:997-1000 | eligibility observe | feature_buckets, map | elig_verdict/basis/net_r/strength | carry(scenario_queue:163). **thesis D4 명시 DEFER** | observe_only | **예** — scenario_queue:164 'D6 EV-first입력' 주석 오류 | thesis D4 의도적 우회 | 타당, enforce미배선+오도주석 | **P1** |
| engine_profile.py:513-521,668-676,1006 | RS/sector/tier | snapshot 객체 | rs_vs_btc/sector/rs_1h~1d/tier | **소비자 전무**(grep 0) | **dead** | **완전 죽음** | RS가중 미적용, alt_gate 별도호출 | 타당, 완전미배선 | P2-P3 |

## [관찰] O5 정규화·신뢰도평가 — 통합 레이어 부재

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| binance_live_client.py:67 | compute_staleness_meta | response_time_ms | is_stale/is_blocked/age | **자기래퍼+test 뿐**(grep: 의사결정 0) | **dead** | **죽음** — docstring 'is_blocked시 차단 권장'하나 호출자 없음 | get_snapshot=plain 변종(메타없음)만 사용 | 로직타당, 미배선 효과0 | **P1** |
| binance_live_client.py:243-280 | get_mark_price/premium_index_with_meta | symbol | meta-attached value | **없음**(test만) | **dead** | **죽음** — 신뢰도부착 변종 미채택 | get_snapshot이 plain 직접호출 | 타당, 미진입 | **P1** |
| market_data.py:46-125 | MarketSnapshot dataclass | (구조정의) | as_of/age/is_stale/reliability **필드 0개** | 전 파이프라인 | **missing** | **신뢰도 차원 부재** — 필드없어 읽을수없음 | 정규화레이어 자체 부재 | O5 미존재 근원 | **P1** |
| market_data.py:481 | get_snapshot | funding=None | funding_rate=0.0 silent fallback | events.py:35/45, funding_flow:9/16 | gap | missing↔neutral 미구분 | None→0.0 마스킹 전파 | 부적절(0-A silent-fail 위반) | P2 |
| market_data.py:409-413 | get_snapshot | mark=None→candle→0.0 | mark_price(출처추적불가) | 전 신호엔진, entry_reprice | partial | fallback 출처 메타 미표시 | entry_reprice가 사후 차단(E7/E8) | 부분타당, 0.0위험 | P2 |
| entry_reprice.py + executor.py:413 | evaluate_entry_reprice | signal.entry + live mark | RepriceResult(blocked/reanchor) | **executor:417 reject/450 교체(실차단)** | working | 없음 | default ON. **O5 아닌 E7/E8 위치** | 타당(testnet 가짜가격 유일 가드) | none |
| session_risk_schedule.py + tradeability.py | liquidity_score | KST 세션시계 | liquidity_score 0-100 | executor:83(로그), bot.py:2387(텔레그램), quant_collector | observe_only | 준-죽음 — 수치 의사결정 미소비, 세션시계≠오더북 깊이 | entry_permission(별도)만 게이트 | 부적절(저유동 탐지 부적합) | P2 |

---

## [진입] E1 신호생성 → candidate pool

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| bot.py:2424 | _build_signal_engine_pool | 고정18엔진 | all_engines | bot.py:2815 candidates=evaluate | working | 없음 | 없음(풀 SSOT) | 타당 | none |
| bot.py:2815 | candidates=[e.evaluate(snapshot)] | snapshot | List[TradeSignal] | bot.py:2916 argmax, 2929 build_entry_decision, 2971 cross_engine | working | 없음 | **_ws_kline_consumer(3598)=lifecycle/shadow 미적용** | 타당 | P2 |
| engine_registry.py:34 + bot.py:1358 | active_subset/_lifecycle_active | engines, env | kept/excluded | bot.py:2815 평가풀 | working | 없음(FearGreed/LSR 현재 제외) | WS scalp 미경유 | 타당 | P2 |
| multi_tf_confluence.py:99 + bot.py:2828 | combine_multi_tf_signals | scalp/day sigs | combined_score/grade/agreeing | bot.py:2836 argmax 재등록 | working | fired_engines=telegram:218 알림만 | **main.py --once 미실행** | 타당, +30boost 상관중복위험 | P2 |
| engine_profile.py:1048 | build_entry_decision | chosen+candidates | EntryDecision+enqueue | bot.py:2929 jsonl, **내부:1119 enqueue** | partial | conviction sizing OFF | 없음(유일 enqueue경로) | **결함커플링: 로깅OFF시 enqueue 정지(1102-1105 자인)** | **P1** |
| grade.py:37 + executor.py:351 | classify_grade | analysis_score | GradeDecision(allow_entry) | executor:351-358 C차단+grade_sizing | working | 없음 | E8/E5에서 호출 | 타당 | none |
| adaptive_grade.py / auxiliary_booster.py / tier1 fast-path | (각) | — | grade/boost/signal | **tests만 / backtest만 / 텔레그램알림만** | dead/observe | 완전 죽음(라이브 미import/백테전용/알림) | 라이브 미경유 | 코드valid, 미배선 | P2-P3 |

## [진입] E2 후보선택+진입결정 (argmax/conviction)

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| bot.py:2916 | argmax max(analysis_score) | candidates | signal(단일) | bot.py:2929 build_entry_decision, enqueue | working | 없음 | WS-scalp(3614) 자체 argmax 우회 | 단일축, conviction/n_bases 0기여. 동점 비결정 tie-break | P2 |
| engine_profile.py:1028 | compute_conviction | bases, side | conviction | carry(scenario rec), data_rollup:105, calibration(offline). thesis:295 confidence | observe_only | **죽음** — 진입분기/사이징/게이트 0건(grep). AUC0.49 | argmax는 conviction산출 前 선택완료 | 공식타당, 입력 59% generic 오염 | **P1** |
| engine_profile.py:1075 | n_bases | bases, side | n_bases | scenario_queue:158('아무소비자도 안읽음'), data_rollup, ledger | **dead** | **죽음** — 다근거 합의수 진입/사이징 미반영 | argmax 산출 前 선택종료 | count 정확, 미연결 | P2 |
| engine_profile.py:1060 | bases[] 빌드 | candidates, snapshot | bases(strength/profile_verified) | attribution(offline), ledger | observe_only | 죽음(의사결정측) — strength로 차단/가중 0 | argmax 상류 | profile_verified 위생타당, 행동미연결 | P2 |
| thesis_builder.py:295 | _compute_confidence | carry conviction | Thesis.confidence | **없음**(bot.py:1050은 is_valid만) | **dead** | **죽음** — 비-veto rank, 단일fire경로라 순위대상 없음 | is_valid만 소비, confidence 우회 | carry stale, 존재의의 소멸 | P2 |
| bot.py:3614/3622 | WS-scalp 자체 argmax | mtf_sigs | signal | **gate만**(execute/enqueue 어디로도 X) | **dead** | **전체 죽음** — B5가 execute_signal 폐기, enqueue 대체 미배선=WS진입 0건 | scan argmax+build_entry_decision 통째 우회 | 주석↔코드 불일치(3538 'enqueue 상류서 됨' 거짓) | **P1** |

## [진입] E3 논리검증 (thesis veto)

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| thesis_builder.py:180 | build_thesis | rec, leg, mark, snapshot | (Thesis|None, disq[]) | **bot.py:1048-1068 _fire_fn: not is_valid→'blocked'(실차단)** | working | confidence/eqs/conviction/n_bases/regime_verdict_fire/block_reasons=journal:1059-1063 표시 뿐 | **Tier1 청산재진입(reentry:151)이 execute_signal 직접→thesis veto 완전우회** | 타당(D1좌표→D2 RR→D3 Worst-Pocket 3-AND→D6 approach. 전 fresh-recompute) | P2 |
| thesis_builder.py:75 | is_valid (property) | disqualifiers | bool | bot.py:1050(유일 차단게이트) | working | 없음 | Tier1 재진입 미검사 | 타당(decision_id/confidence veto제외) | none |
| thesis_builder.py:125 | _recompute_momentum_verdict | fire snapshot | regime_verdict_fire | thesis:237 D3 veto 기여 | working | 없음(D3입력). **carry rec['regime_verdict'] 안읽힘=죽은carry** | snapshot=None시 fire skip | 타당 | P3 |
| thesis_builder.py:251-272 | D6 approach / D7 over_ext | snapshot | disq.append | D6=is_valid 활성. **D7=mode!=enforce면 dormant** | partial | D7 default observe=미발화(데이터반증) | snapshot=None시 skip | 타당(D7 mode-gate 존중) | P2 |

## [진입] E4 진입좌표산출 (zone_scenario)

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| zone_scenario.py:50 | build_zone_scenario | snapshot, StyleSpec.sr_tfs, carry | ZoneScenario(enter1/2/sl/tp+carry) | maybe_enqueue→enqueue_scenario. engine_profile:909/executor:846(별도) | working | carry필드 regime/elig/btc/room/density fire 미소비 | 없음(유일 큐잉). Tier1 미경유 | 타당(born_pct/D1 straddle/min_sl_pct 가드, 불변검증) | **P1** |
| zone_scenario.py:184-211 | carry→ZoneScenario 필드 | carry dict | regime_verdict/elig/btc_thesis_aligned | regime/elig=**write만**(fire 미독). analysis_score만 실독(grade) | **dead** | **죽은carry** — D3 fresh recompute, D4 defer | 해당없음 | carry타당, fire 안읽음=단절 잔재 | **P1** |
| zone_scenario.py:170-182 | room 산출 | compute_expected_net_r | room_fav_r/room_sufficient | scenario_queue:248 journal+dashboard. fire는 compute_rr 직접 | observe_only | **예** — driftless null(exp≡−fee_r) | 해당없음 | 타당(cohort용) | P2 |
| zone_scenario.py:214 | refresh_fire_coords | rec, fire mark, snapshot | (None,reason)=발주금지 | **bot.py:1022 _rfc: skip→'skipped'(실차단)** | working | 없음 | frozen 진행(fail-soft) | 타당(P2.5 center-routing-agnostic) | P3 |

## [진입] E5 품질·안전게이트 (병목·우회 핵심)

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| executor.py:239 | _execute_signal_locked(게이트체인 호스트) | signal,ctx,snapshot | ExecutionReport | **fire _fire_fn(bot.py:1123, snapshot 전달)=유일 order path** | working | 없음 | main.py --once는 pre-executor 게이트 미경유 / leg2 RiskEngine만 | 타당(단일 chokepoint) | none |
| regime_side_gate.py + executor:329 | evaluate_regime_side | signal,cutoff | block/effective_score | executor:330 block return(enforce) | working | 없음 | default ON | 타당·키스톤 | none |
| support_resistance_gate.py + executor:339 | _apply_sr_gate | signal,snapshot | blocks | executor:1532 | observe_only | **default observe, resistance enforce off** | observe→실차단 거의0. zone aux는 SR 미포함 | **fire-path 주석(bot.py:1075 'SR이미enforce')↔default observe 불일치(과신뢰)** | **P1** |
| setup_quality_gate.py + executor:345 | evaluate_setup_quality | signal,tier_policy | block/gate_score | executor:351 classify_grade→C차단 | working | 없음 | default ON | 타당 | P3 |
| executor.py:396 | _apply_entry_guards(duplicate) | grade,positions | block | executor:397 block return | working | 없음 | submit_order_with_risk_gate 직행은 duplicate 미적용 | 타당(KEEP HARD) | none |
| seq_quality.py + executor:473 | _apply_seq_gate | signal,fire_ts | block/seq_size_mult | executor:476 block, :1062 사이징 | working | **legacy GATE_MODE(default)면 항상 SHADOW(차단)** | legacy=marginal 전량차단 | **SEQ문턱(1.5/2.0)≥설계천장(1.5R) 충돌(전수 마진락)** | **P1** |
| over_extension_gate.py + executor:613 | evaluate_from_signal | signal,snapshot | block/size_down | executor:645(enforce시) | observe_only | default observe(enforce 데이터반증) | observe→실차단0 | observe 정당 | P3 |
| fee_edge_gate.py + executor:661 | evaluate_fee_edge | signal,fee | block/breakeven_wr | executor:691 block | working | legacy GATE_MODE→SHADOW | legacy marginal 전량차단 | 타당(정당거부) | P2 |
| engine_eligibility.py + engine_profile:981 | classify_eligibility | engine,buckets,map | elig_verdict | carry→ZoneScenario. **thesis D4 명시 DEFER** | **dead** | **예** — suppress 행동 미반영 | 전 진입경로 우회 | 타당, 미배선 | **P1** |
| zone_entry_quality.py + bot.py:1078 | evaluate_zone_aux_gates(B5C) | signal,snapshot,btc | block/observe | bot.py:1093 block. observe→journal | observe_only | **부분** — alt/micro/adx 전부 default observe(block False). **news 누락** | observe→실차단0. news 미커버 | 타당, v1 observe-only | **P1** |
| bot.py:2987/3035/3059/3104 | scan-loop alt/micro/adx/news 게이트 | signal,snapshot | continue(drop)/score | continue→즉시진입(폐기)·alert만. shadow_runner journal | **dead** | **예(order-path)** — build_entry_decision(2929) **하류**(2987~)라 enqueue 못막음 | **핵심우회: enqueue가 게이트 상류(2929)라 zone fire가 alt/micro/adx/news 전부 우회** | 순서결함(즉시진입 잔재) | **P0** |

## [진입] E6 시나리오큐 상태머신

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| scenario_queue.py:219 | enqueue_scenario | ZoneScenario | 큐record+journal | evaluate_scenario_pass:353 _load | working | carry regime_verdict/elig/btc fire 미독(thesis fresh) | tier1_dispatcher:269 직접execute(단 dispatcher 미배선=dead) | 타당(중복미적재, atomic, fcntl lock) | P2 |
| scenario_queue.py:262 | _next_state | rec, mark, elapsed | (new_state, abort) | evaluate_scenario_pass:369 | working | 없음 | mark부재시 TTL외 미전진 | 타당(진입前만 abort-evict, 진입後 MANAGE 인계=무보호고아 차단) | none |
| scenario_queue.py:331 | evaluate_scenario_pass | mark_fn, fire_fn, snapshot_fn | transitions+fire디스패치 | bot.py:1161 _maybe_scenario_pass | working | 없음(fire=실주문) | 없음(fire-after-save) | 타당(double-fire 차단 멱등) | none |
| engine_profile.py:1107 | maybe_enqueue_scenario(호출부) | snapshot, side, carry | enqueue 호출 | zone_scenario.maybe_enqueue | partial | 없음 | **enqueue가 entry_decision_log_enabled() 게이트 뒤(1109 자인)=로깅OFF시 진입정지** | 부분타당(계약역전) | **P1** |

## [진입] E7 발화시점검증 (fire)

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| bot.py:995 | _fire_fn(오케스트레이터) | rec, leg, mark | status(filled/blocked/skipped) | evaluate_scenario_pass:438 | working | 없음 | 없음(유일경로). R0: snapshot결손→skip(fail-closed) | 타당(검증순서: build→snapshot→refresh_coords→thesis veto→aux→execute_signal) | none |
| scenario_fire.py:32 | build_scenario_signal | rec, leg, mark | MARKET TradeSignal(engine='ZoneScenario') | bot.py:1000 _fire_fn | working | 없음 | 없음 | 타당(좌표무결 재검, 학습오염 차단) | none |
| executor.py:217 | execute_signal(fire 풀게이트) | _sig, ctx, snapshot | ExecutionReport | bot.py:1126 _fire_fn | working | 없음 | 없음(risk_submit 직행금지) | 타당(scan-time 게이트 전부 fresh 재평가, 우회0) | none |
| zone_entry_quality.py:51 | evaluate_zone_aux_gates | signal, snapshot, btc | observe[] | bot.py:1078(block→'blocked', observe→journal) | observe_only | **예** — v1 observe(block False)→journal 뿐 | (이 게이트가 scan-loop 우회분 메우는 보강 자체) | 타당(설계대로 observe) | P2 |
| thesis_builder.py:180 | build_thesis(키스톤) | rec,leg,mark,snapshot | (Thesis|None, disq) | bot.py:1049 not is_valid→'blocked' | partial | D4 defer/D5 OFF/D7 dormant. carry 5스칼라 fresh-recompute로 미소비 | snapshot=None시 그룹B skip(R0이 닫음) | 타당, 활성veto=D2/D3/D6 | P3 |

## [진입] E8 리스크게이트 + 사이징

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| risk_engine.py:211 | evaluate_order(단일 chokepoint) | OrderRequest, RiskContext | RiskDecision(allowed) | **executor:860, risk_submit:60(5경로 전부 통과)** | working | 없음 | 없음(단일관문). 단 내부에 품질게이트 없음→직행은 품질우회 | 타당(kill/lev/notional/risk/heat/corr/concurrent. 내부SSOT worst-case 병합) | none |
| kill_switch.py | should_block_entry/exit | KillMode+reduce_only | bool | risk_engine:217/228 | working | 없음 | 없음(F3 carve-out=의도) | 타당(ALL_BLOCK시 보호SL만 carve-out) | none |
| executor.py:1813 | _compute_combined_mult | signal,ctx,snapshot,kelly | combined_mult(8-factor 곱) | executor:751 _position_size | partial | clamp/confluence/vol_target journal=activation_readiness(offline)만 | **add-on/leg2/tier1 reentry/event_reducer/action_executor 통째 우회. WS/Tier1=snapshot/pnl 없어 factor 침묵1.0** | 타당, 비대칭 | P2 |
| kelly_sizing.py:137 | compute_kelly_size | pnl_r_history | KellySizeResult(risk_pct) | executor:1831 kelly_factor | partial | full_kelly/win_rate/payoff=logger만 | WS/Tier1/add-on/leg2 pnl 미전달→fallback(factor 1.0) | 타당(zero-win=no-entry, conviction 미사용 의도) | P2 |
| executor.py:1940 | _position_size | signal,equity,mult | quantity | executor:751→OrderRequest→broker | working | 없음 | add-on/leg2/reentry 자체qty | 타당(R4-5 sym_mult 정합) | P2 |
| risk_engine.py:496/563 + executor:1989/1210 | cap 산식 | qty,lev,sl,equity | reasons/clip qty | evaluate_order, leg2 pre-clip | partial | 없음 | **공식 3사이트 손복제(SSOT 부재, property test 없음)** | 현재 일치, 드리프트 위험 | **P1** |

## [진입] E9 실행 (executor → risk gate → broker)

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| executor.py:217 | execute_signal/_locked | signal,ctx,snapshot | ExecutionReport | bot.py:1123, tier1_dispatcher:269, reentry:151 | working | 없음 | risk_submit 직행(add-on/leg2/reentry/exit)=품질·사이징 skip | 타당(_entry_lock, fail-OPEN/CLOSED 일관) | none |
| risk_submit.py:44 | submit_order_with_risk_gate | broker,request | OrderResult | position_monitor/action_executor/event_reducer/bot:3224/3414, executor:1261 | working | 없음 | **executor 품질게이트 우회 경로(RiskEngine만)** | 타당(exit는 품질불요. build_risk_context fresh) | P3 |
| paper_broker.py:150/binance_virtual:1557 | submit_order | OrderRequest, price | OrderResult(FILLED/fill) | executor:878, risk_submit:67. fill→record_trade_result | working | 없음 | 없음(최종종착) | 타당(preflight, RMW 직렬화, TP1 멱등) | none |
| executor.py:889 + _log_entry_trade:997 | record_trade_result + trade_logger | realized_pnl | daily_pnl, trade_log_id | risk_engine 손실한도, learning_loop | working | 없음(진입측) | **청산 원장구멍(R4-1): LLM/event_reducer 청산 close 레코드 미생성** | 타당(진입측) | P2 |

## [진입] E10 진입후 즉시 관리초기화 (post-fill atomic init)

| 모듈(file) | 함수 | 입력 | 출력 | 소비자(실추적) | 상태 | 죽은산출물 | 우회경로 | 논리타당성 | 우선 |
|---|---|---|---|---|---|---|---|---|---|
| paper_broker.py:351 | open_position | OrderRequest | Position(sl/tp/trade_style/opened_at) | **position_monitor:296 broker.positions(SSOT, 직접read)** | working | 없음 | 없음(원자적) | 옳음(SL/TP/style 동시부착) | none |
| base.py:240 | Position.__post_init__ | stop_loss | initial_stop_loss | triple_barrier favorable_r, monitor:467 | working | 없음 | 없음 | 옳음(R 기준선 1회고정) | none |
| triple_barrier.py:166 | resolve_max_hold | trade_style, fav_r | max_hold_minutes | position_monitor:467 TIME_STOP | working | 없음 | 없음(style 파생) | 옳음(별도부착 불요) | none |
| bot.py:1131-1142 | post-fill bookkeeping | filled | freq_kill, position_store | freq_kill→kill_switch(의사결정). position_store→dashboard/sync/audit | partial | position_store=의사결정 미소비(monitor=broker.positions) | **try/except best-effort=broker fill과 비원자(예외시 freq-kill 누락→과발화 우회)** | 부분(주석1130 자인) | P2 |
| entry_parameter_policy.py:470 | link_entry_params_to_trade(IMP-122) | symbol, trade_id | links.jsonl | **호출부 0**(grep 확인. critical_data_backup만 파일읽음) | **dead** | **완전 죽음** — 커밋 dea29e2가 유일 호출부 삭제 | 해당없음 | **bot.py:3541 주석 '_fire_fn 담당'=거짓. link_rate 영구0** | **P1** |
| bot.py:3292/3523 | _apply_persona_router/_apply_llm_entry_parameters | signal, snapshot | SL/TP 조정 signal | **없음(fire기준)** — 지역변수(legacy execute_signal 폐기구역) | **dead** | **죽음** — build_scenario_signal이 구조SL로 재생성=조정 미반영 | fire 전체가 이 mutation 우회 | 문제(B5 폐기 후 dead. persona/LLM SL/TP 진입영향 0) | **P1** |
| position_thesis.py:59 + position_monitor:421 | check_position_thesis | side, fresh snapshot mss | would_thesis_exit | position_monitor:439 journal(observe-only, 실청산X) | observe_only | 죽음(의사결정측) — 진입 thesis도 Position persist 안됨 | 해당없음 | 부분(보유중 thesis 무효화→청산 미연결) | P2 |

## ⛓️ 연결부 계약 단절 (O4→E2/E5/E7)
- [O4→E7] conviction(engine_profile.py:1028)이 fire-시점 의사결정에 0건 배선 — argmax(bot.py:2916)가 conviction 산출 前 후보선택을 끝내고, thesis veto(is_valid)는 conviction/confidence 미참조(D5 OFF). 소비자=jsonl/data_rollup/calibration(offline)/scenario carry(미소비)/Thesis.confidence(비-veto). AUC≈0.49 무변별 확정. 관찰값→판단값(conviction)→발화 계약이 통째 끊김
- [O4→E5/E7] eligibility(elig_verdict suppress, engine_profile.py:997)가 carry→ZoneScenario(zone_scenario.py:208)→scenario_queue:163 까지 운반되나 thesis D4(thesis_builder.py:242)가 명시 DEFER(observe-only) — 어떤 게이트/veto도 suppress 를 행동 미반영. scenario_queue.py:164 'elig_engine_net_r=D6 EV-first 입력' 주석은 거짓(D6은 approach_panic). 판단값→게이트 계약 단절
- [O2→E7] btc_multitf_state.trend_confidence/htf_align_score(btc_multitf_state.py:114)='1순위 BTC 방향성' 미션 코어인데 진입결정·사이징·conviction 0건 소비(소비자=engine_profile:635 ctx + dashboard:3098). carry된 btc_thesis_aligned(scenario_queue:162)도 fire 미독 — D3 _thesis_misaligned(thesis_builder.py:170)가 BTC앵커 아닌 심볼 자체 4h로 재계산. 관찰값(BTC정렬)→좌표→발화 계약 끊김
- [O4→E7] regime_verdict(engine_profile.py:964) carry(scenario_queue:160) 가 fire-시점 thesis D3(thesis_builder.py:233)에서 안 읽힘 — D3는 _recompute_momentum_verdict(snapshot)로 fresh 재계산(stale carry veto 차단 정책). carried regime_verdict/regime_block_reasons=표시폴백(thesis_builder.py:300)+journal 뿐 = dead carry. 판단값→게이트 이중산출(carry vs fresh)
- [O4→E4] zone room(eqr_room_fav_r/room_sufficient, engine_profile.py:710)·scenario확률(scenario_p_hold/break, engine_profile.py:868) 등 '대표님 thesis 핵심 측정값'이 게이트 0배선. 진입좌표는 zone_scenario.build_zone_scenario가 독립 호출(ctx 미참조), room게이팅·확률발주는 dashboard 표시만. 관찰값→좌표→발화 미연결
- [O4→E5/E7] over_extension·approach_character·EQS-RR이 ctx(engine_profile.py:843/776/889)와 fire-시점 enforce(thesis:254 classify_approach 재호출 / thesis:214 compute_rr 재계산 / executor:613 evaluate_from_signal 재호출) 양쪽에서 각각 계산 — ctx 사본은 cohort join/표시 전용 dead, 실 enforce는 별경로. 동일 의미값 이중산출로 ctx↔fire 계약 분리
- [O5→E1] 데이터 신뢰도(freshness/stale/missing)가 관찰단계에서 신호생성으로 전달 안 됨 — compute_staleness_meta+get_*_with_meta(binance_live_client.py:67/243)는 완성·테스트됐으나 get_snapshot이 plain 변종만 호출(소비자0=dead). MarketSnapshot에 as_of/age/is_stale 필드 부재. funding_rate or 0.0(market_data.py:481)이 missing을 neutral로 위장해 events.py/funding_flow 게이트 오통과. 유일 실효가드(entry_reprice)는 O5 아닌 E7/E8 위치
- [O3→E5] S/R 강도 진실원 이원화 — LIVE 진입게이트 support_resistance_gate(executor.py:1502)는 key_levels 하드코딩 strength 1-5를, sr_levels SSOT는 GradedZone raw-feature를. GradedZone raw강도 5필드(prominence/touch/volume/age/width)는 production 소비자 0(tests뿐). 관찰값(구조강도)→게이트 계약이 두 갈래로 갈라져 sr_levels 강도층 우회

## 🐛 결함 목록 (P0~P3)
- [P0][E5] scan-loop alt/micro/adx/news 게이트(bot.py:2987/3035/3059/3104)가 build_entry_decision 의 enqueue(bot.py:2929, 내부 engine_profile.py:1119) **하류**(2987~)에 위치 + 즉시진입 폐기(B5) → order-path 우회. zone fire가 이 4게이트 전부 건너뜀. B5C zone aux(bot.py:1078)가 alt/micro/adx 3개만 observe 재커버, news 미커버. 게이트가 enqueue보다 늦어 실효성 상실(즉시진입 시대 잔재)
- [P1][E1/E2/E6] build_entry_decision(engine_profile.py:1102-1119) — 유일 라이브 진입 큐잉 maybe_enqueue_scenario가 entry_decision_log_enabled() 게이트 뒤에 묶임(코드주석 1103-1105 자인). CRYPTO_ENTRY_DECISION_LOG_ENABLED=0 시 로깅과 함께 진입 enqueue도 동반 정지=진입 전면 침묵중단. 로깅↔진입 미디커플(계약 역전)
- [P1][E2] WS-scalp 경로(bot.py:3549~3835)가 자체 argmax(3614/3622)로 signal 산출하나 execute_signal/enqueue/build_entry_decision 어디로도 미배선(grep 0건) — WS 진입 0건(죽은 경로). B5가 legacy execute_signal 폐기하며 enqueue 대체경로 미배선. 주석(3538 'enqueue 상류서 됨')↔코드 불일치
- [P1][E2] conviction(engine_profile.py:1028)·n_bases(:1075)·bases.strength/profile_verified(:1060) 전부 죽은 판단값 — 진입/선택/사이징/게이트 어디서도 비교 0건(grep). scenario_queue.py:155 주석이 'n_bases 아무 소비자도 안읽음' 명시. AUC0.49 무변별. argmax가 conviction 산출 前 선택 종료라 다근거 합의가 후보선택에 0기여
- [P1][O4/E4/E6] carry된 regime_verdict/elig_verdict/elig_engine_net_r/elig_strength/btc_thesis_aligned 가 ZoneScenario(zone_scenario.py:184-211)·scenario rec(scenario_queue.py:160-165)까지 운반되나 fire/veto 미소비 = 죽은 carry. regime=D3 fresh-recompute, elig=D4 DEFER, btc=D3 심볼4h 재계산. scenario_queue.py:164 'elig_engine_net_r=D6 EV-first입력' 주석 오류
- [P1][O2/O4] btc_multitf_state trend_confidence/htf_align_score(btc_multitf_state.py:114, engine_profile.py:635)가 진입결정/사이징/conviction 어디에도 미배선 — '1순위 BTC 방향성 소프트 프라이어' 미션이 코드상 죽은 피처. 소비자=ctx 기록 + dashboard:3098 뿐
- [P1][O3] GradedZone raw강도 5필드(prominence_atr/touch_count/volume_at_level/age_bars/width_atr, sr_levels.py:60) production 소비자 0(tests만) — 강도 측정 인프라 통째로 의사결정 미배선. select_directional_sr/select_significant_sr 전 출력(sr_*/sig_* ctx)도 dashboard+journal 전용
- [P1][O3/E5] S/R 강도 SSOT 이원화 — LIVE 진입게이트 support_resistance_gate(executor.py:1502)는 key_levels 하드코딩 strength를, sr_levels SSOT는 raw-feature를 사용. 단일 SSOT 미달성. + SR 게이트 fire-path 주석(bot.py:1075 'SR이미enforce')이 실제 default observe와 불일치(과신뢰, 실차단 0)
- [P1][O4] zone room/scenario확률/EQS 등 18+ ctx 키(engine_profile.py:710-893)가 record-only(코드주석 다수 '소비자0 자인'). 진입좌표·room·확률은 zone_scenario 독립계산 또는 thesis fresh-recompute로 우회 — ctx 사본 이중산출 dead
- [P1][O5] compute_staleness_meta+get_mark_price_with_meta/get_premium_index_with_meta(binance_live_client.py:67/243-280) 완전 죽은 산출물 — 완성·테스트됐으나 get_snapshot이 plain 변종만 호출(grep: 의사결정 소비자 0). docstring 'is_blocked시 진입차단 권장'의 호출자 부재
- [P1][O5] MarketSnapshot dataclass(market_data.py:46-125)에 as_of/age/is_stale/reliability/data_quality 필드 0개 — 관찰값↔신뢰도를 묶는 일관 계약 자체가 설계에 없음. scan→signal 사이 품질 게이트 0
- [P1][O1] event_flags(market_data.py:95) 미생성 — get_snapshot이 절대 채우지 않아 events.py:34·confluence:153 이벤트플래그 리스크게이트가 항상 빈 tuple 수신=dead. + confluence.py:318/327 snapshot.macro_bias/events getattr가 존재안하는 필드명 참조(영구 None 분기, 0-A 위반성)
- [P1][O2] confluence 1d bull→block_long hard-block(confluence.py:110) default hard가 지지반등 롱 +EV(support_bounce_study)를 blanket 차단 — DEMOTE→soft 키스톤 미활성(EV누수 의심)
- [P1][E5/E7] B5C zone aux gate(alt/micro/adx, zone_entry_quality.py:51) v1 observe-only — block 미발동(default observe), observe[]→journal 뿐. scan-loop 게이트를 fire시점 재커버 의도이나 실차단 미배선 + news 게이트 누락(high-severity 뉴스 zone 진입 차단 경로 0)
- [P1][E5] SEQ 게이트 문턱(1.5/2.0)≥설계천장(1.5R) 충돌(seq_quality.py, QUEUE_PULLBACK 전수 마진락) + legacy GATE_MODE(default)가 marginal 전량 SHADOW 차단
- [P1][E8] cap 공식 3사이트 손복제(SSOT 부재) — _position_size(executor.py:1989) ↔ RiskEngine(risk_engine.py:518/535/554) ↔ leg2 pre-clip(executor.py:1210). property test 없음, 한 곳 수정시 타 2곳 누락 드리프트 위험(PLAN R0-2)
- [P1][E10] link_entry_params_to_trade(entry_parameter_policy.py:470, IMP-122) 완전 dead — 호출부 0(grep 확인), 커밋 dea29e2가 유일 호출부 삭제. bot.py:3541 주석 '_fire_fn 담당'은 거짓. entry_params 결정↔실체결 귀속 끊김, daily_self_review link_rate 영구 0
- [P1][E10] _apply_llm_entry_parameters_to_signal(bot.py:3523)·_apply_persona_router_to_signal(bot.py:3292)의 SL/TP 조정이 fire 진입 미반영 — build_scenario_signal이 scenario rec 구조 SL로 재생성하며 우회(dead mutation). LLM/persona 진입 SL/TP 영향 0
- [P2][O1] long_short_ratio_pct(binance_live_client.py:415) 죽은 산출물 — 소비자 entry_decisions.jsonl 기록뿐, signal은 절대임계 2.5/0.4 직접 사용. news_sentiment(market_data:94)·speech_events(:100) 미생성=감성/연설 게이트 dormant
- [P2][O2] daily_bias verdict LONG_FAVORED/SHORT_FAVORED 방향선호(daily_bias_report.py)가 grade tier 외 진입 방향 게이트 미연결. + macro(5min) vs grade_regime(daily) 이중피드 divergence(executor.py:266 observe만)
- [P2][O3] family_density→density→exit_target_density(zone_scenario.py:142)가 Position까지 plumb 되나 청산/관리/게이트 READ 0(grep)=죽은 carry
- [P2][O5] missing→0.0 마스킹(market_data.py:481 funding or 0.0, :409 mark→candle→0.0) — fetch 실패를 neutral로 위장(0-A silent-fallback 위반). + low-liquidity 정규화 부재(liquidity_score=KST 세션시계, 오더북 깊이 아님) + candle freshness(timestamp age) 미검증
- [P2][E1] _ws_kline_consumer(bot.py:3598) WS scalp가 _lifecycle_active_engines/_shadow_only_exec_filter 미적용(lifecycle/shadow 우회) + main.py --once가 optional 엔진+multi_tf confluence 누락(축소경로) + auxiliary_booster가 backtest만 소비(라이브 score parity 갭)
- [P2][E3] Tier1 청산재진입(tier1_liquidation_reentry.py:151 + tier1_dispatcher.py:269)이 execute_signal 직접 호출→build_thesis(E3) veto 완전우회. ADA류·regime bleed-bucket 차단 미적용(단 dispatcher 자체 bot/main 미배선 확인됨)
- [P2][E8] 사이징 사슬 우회 5경로(add-on bot.py:3414/leg2 executor:1261/tier1 reentry:151/event_reducer/action_executor)가 _compute_combined_mult 미경유→RiskEngine만 통과. WS/Tier1=snapshot/pnl 미전달로 confluence/vol_target/kelly factor 침묵 1.0(경로별 사이즈 상이)
- [P2][E9] 청산 원장구멍(PLAN R4-1) — LLM FULL/PARTIAL_EXIT·event_reducer 청산이 trade_logger close 레코드 미생성(action_executor:790·event_position_reducer:240 reduce-only PnL만)→학습 net-R 재구성 누락
- [P2][E10] post-fill bookkeeping(bot.py:1131-1142)이 broker fill과 비원자(try/except best-effort)—예외시 freq-kill 카운트 누락→과발화 게이트 우회 가능(주석1130 자인). position_thesis(position_monitor:421) would_thesis_exit observe-only(실청산0)
- [P3][E1] adaptive_grade.py 완전 죽은 모듈(테스트만, 라이브 미import). tier1 fast-path는 텔레그램 알림만(default OFF dormant). fired_engines=telegram 알림 표시만
- [P3][O3/O2] select_significant_sr/directional_sr·MTF추세라벨·RS per-TF·ctx tier 등 다수 ctx 키 dashboard/journal 전용. regime_engine_gate(F) default off=no-op. D8 regime_limits default observe(identity 반환)

## 🔧 봉합 순서 (Phase C 연결 → D conviction/argmax → E E10 관리초기화)
- [Phase C — 연결봉합 / P0 최우선] E5 게이트 토폴로지 정상화: scan-loop alt/micro/adx/news 게이트(bot.py:2987~3119)가 enqueue 하류라 zone fire를 못 막는 구조를 해소. 두 방향 중 택1 — (a)B5C zone aux gate(zone_entry_quality.py)에 news 게이트 추가 + alt/micro/adx/news 4개 모두 zone-cohort(n≥30 would-block×forward net-R) 검증 후 observe→enforce 승격, (b)scan-loop 죽은 게이트(2987~) 명시 제거(즉시진입 잔재). 어느 쪽이든 'fire-path 주석(bot.py:1075 SR이미enforce)↔실제 default observe' 거짓 주석 정정 동반
- [Phase C / P1] 로깅↔진입 디커플: maybe_enqueue_scenario(engine_profile.py:1107-1119)를 entry_decision_log_enabled() 게이트 밖으로 분리 — CRYPTO_ENTRY_DECISION_LOG_ENABLED=0 시에도 진입 enqueue 는 살아있게(로깅과 매매 독립). 계약 역전 봉합(코드주석 1103-1105 자인)
- [Phase C / P1] O5 신뢰도 계약 신설: MarketSnapshot dataclass(market_data.py:46-125)에 as_of/age/is_stale/data_quality 필드 추가 + get_snapshot 이 get_mark_price_with_meta/get_premium_index_with_meta(이미 완성·테스트된 죽은 코드) 채택 → compute_staleness_meta.is_blocked를 scan→signal 사이 품질게이트로 배선. missing→0.0 마스킹(market_data.py:481/409)을 명시 None+sentinel 로 교체(events.py/funding_flow가 missing↔neutral 구분)
- [Phase C / P1] O1 event_flags producer 배선 또는 명시 폐기 — get_snapshot 이 event_flags 를 채우게 하거나(events.py:34 게이트 활성화) 아예 제거(소비코드 정리). confluence.py:318/327 dead hook(snapshot.macro_bias/events 존재안하는 필드명) 제거(0-A 위반 정리)
- [Phase C / P1] BTC 정렬 배선(대표님 1순위 미션): btc_thesis_aligned(carry, scenario_queue:162) 또는 btc_multitf_state.trend_confidence 를 thesis D3 _thesis_misaligned(thesis_builder.py:170)의 BTC앵커 입력으로 연결 — 현재 심볼 자체 4h만 보는 v1을 BTC-앵커 레이어로 확장(forward cohort 검증 후). 죽은 carry를 살아있는 게이트로
- [Phase C / P1] eligibility(elig_verdict suppress) D4 DEFER 해소: forward/OOS cohort n≥30 + /codex-quant 후 thesis_builder.py:242 의 명시 DEFER를 soft-prior 또는 size-down enforce로 승격. scenario_queue.py:164 'D6 EV-first입력' 오도 주석 정정. (LSR×funding_flat +EV 포켓 거짓억제 위험 가드 동반)
- [Phase C / P1] S/R 강도 SSOT 단일화: GradedZone raw강도 6필드(sr_levels.py:60) cohort 검증(P5) 후 support_resistance_gate(executor.py:1502)가 key_levels 하드코딩 strength 대신 sr_levels raw-feature 강도 소비하도록 통합 — 강도 진실원 이원화 해소. /codex-quant 필수(과적합)
- [Phase D — conviction·argmax 재설계 / P1] conviction 파이프라인 결정: AUC0.49 무변별이 입력 59% generic DEFAULT 오염 때문인지 진단 후 — (a)증거품질(엔진 setup_conditions emit) 개선 후 재측정 → 게이트/사이징 배선, 또는 (b)conviction 폐기 결정. argmax(bot.py:2916) 단일축을 다근거(n_bases≥2)·cross_engine_confluence 가중 선택으로 재설계(alpha-combination 메모: IC≤0이라 유효N 정직화·음IC제거 먼저). 동점 결정성(2차 정렬키) 추가. learning_loop 변경=Codex+Quant 둘 다 감사(§6)
- [Phase D / P1] O4 이중산출 정리: over_extension/regime_verdict/approach/EQS-RR/zone좌표가 ctx(cohort join)와 fire-시점 fresh-recompute 양쪽 계산되는 중복 — fire-recompute를 SSOT로 두고 ctx는 cohort join 전용임을 명문화하거나, ctx 산출을 fire가 재사용하도록 통합(stale-carry veto 정책과 양립하는 범위에서). 죽은 ctx 사본(rs_vs_btc/sector/tier 등 완전 미소비)은 제거
- [Phase E — E10 관리초기화 / P1] IMP-122 link_entry_params_to_trade(entry_parameter_policy.py:470) 재배선 또는 폐기 결정 — _fire_fn(bot.py:1131~ post-fill)에서 link 호출 복원(entry_params↔실체결 귀속, link_rate 복구) 또는 함수+거짓주석(bot.py:3541) 제거. persona/LLM SL/TP(bot.py:3292/3523)가 fire 진입에 반영되게 하려면 build_scenario_signal(scenario_fire.py:32) 또는 enqueue 시점에 조정값 주입(현재 구조SL 재생성으로 우회)
- [Phase E / P2] E10 원자성 보강: post-fill bookkeeping(bot.py:1131-1142) freq_kill 카운트를 broker fill과 원자적으로 묶어 예외시 과발화 게이트 우회 차단. 진입 thesis(_fire_fn build_thesis)·position_thesis를 Position에 persist → 보유중 thesis 무효화 would_thesis_exit를 observe→enforce 검토. 청산 원장구멍(R4-1): LLM/event_reducer 청산에 trade_logger close 레코드 생성(학습 net-R 정합)
- [Phase E / P1·E8] cap 공식 SSOT 추출: 3사이트 손복제(_position_size executor:1989 / RiskEngine:518/535/554 / leg2 pre-clip executor:1210)를 단일 함수로 추출 + property test 추가(PLAN R0-2, 드리프트 차단). 사이징 사슬 우회 5경로(add-on/leg2/tier1/event_reducer/action_executor)의 _compute_combined_mult 적용 여부 정책 결정. codex_required(position_sizing §3)

## ⚖️ 대표님 확인/결정 필요
- [키스톤 결정 1] confluence 1d 방향 hard-block(confluence.py:110) DEMOTE→soft 전환 여부 — CRYPTO_REGIME_DIRECTION_SOFT=hard(default)가 지지반등 롱 +EV(support_bounce_study 5y, 하락장 롱 +0.315%)를 blanket 차단해 라이브 롱7149/숏0=100%숏 코드근본. 데이터/백테 근거 충분하나 방향 게이트 키스톤이라 명시 활성(env soft 전환)이 운영 판단 필요. 코드 수정 아닌 환경변수 전환
- [키스톤 결정 2] conviction 운명 — AUC0.49(동전던지기) 무변별이 확정된 상태. (a)증거품질 개선 후 부활 vs (b)폐기 중 대표님 방향 결정 필요. 현재 conviction/n_bases/bases가 산출·학습기록되나 의사결정 0배선=순수 낭비. argmax 단일축 재설계와 묶인 결정
- [정합성 — 주석 거짓 3건] 코드↔주석 불일치가 신뢰를 오염시킴: ①bot.py:3541 'entry_params 링크는 _fire_fn 담당'(실제 호출부 0=거짓) ②bot.py:1075 'SR은 executor에서 이미 enforce'(실제 default observe=과신뢰) ③scenario_queue.py:164 'elig_engine_net_r=D6 EV-first입력'(실제 D6=approach_panic=오도). 봉합 전이라도 주석만 먼저 정정 권장(추측 발화 방지, 0-A/0-D)
- [우선순위 확인] P0 1건(E5 게이트 토폴로지)이 유일 치명 — zone fire가 alt/micro/adx/news 게이트를 전부 우회(B5C가 3개만 observe 재커버, news 0). 이게 'ADA롱 형편없던' 류 진입을 막을 안전망이 fire 경로에 얇은 직접 원인. Phase C 최우선 착수 권장
- [범위 확인] 본 작업은 '지도+결함'만 — 실제 봉합(Phase C/D/E)은 codex_required 영역(gate_policy/position_sizing/learning_loop) 다수 포함이라 각 단계 완료 전 /codex-safety·/codex-quant 게이트(S0/S1=0) 필수. learning_loop(conviction/eligibility/attribution) 변경은 Codex+Quant 둘 다(§6). 단계별 격리(single change=rollback plan) 준수
- [검증 한계] Tier1 dispatcher/reentry의 execute_signal 직접호출(thesis veto·사이징사슬 우회)은 코드상 존재하나 bot.py/main.py 배선 미확인 구간 — dispatcher가 라이브 기동되는지(CRYPTO_WS_FAST_PATH_ENABLED + not paper_mode) 별도 확인 필요. 현재 default OFF+paper라 dormant로 판단되나 운영 전 재검 권장
