# Dormant/미완성 통합·정리 설계 (2026-06-23)

> **대표님 지시:** "전부 모아서 버릴거 버리고 괜찮은거는 기존 시스템에 녹아들게 합칠 수 있게 설계
> 마무리짓고 넣자. 미완성된 채로 떠돌다 우연히 발견되는 것 금지. 관찰먼저/검증후켜기 핑계 없이,
> 지금 이 섀도우모드 매매 안에 싹 녹아들게 *하나의 매매 시스템*으로 완벽 구축. 그 후 데이터로 '왜
> 이때 숏/롱 안 쳤나' 역추적 → 과하게 막는 엔진/수치 완화·삭제."
> SSOT 도리: [[feedback_no_dormant_finish_and_integrate]] · [[project_dormant_flag_audit]] · [[feedback_observe_first_abolished]]

## 🏁 캠페인 완료 요약 (2026-06-23)
전수감사 33 플래그 → 처리 완료. **삭제 8 · 녹임(INTEGRATE) 5 · 과차단완화/삭제 2 · 적법 KEEP(B/E) 다수 · Stage-2 추적 2.**
- **DELETE(8)**: dominance 방향가산점·bayesian_threshold·mgmt_prompt_compact·dashboard_autostart·cross_engine_filter·confirmation_candle·volcon_sl_floor·btc_fast_sl regime_changed트리거.
- **INTEGRATE(5, 단일 섀도우 시스템 녹임)**: btc_fast_sl(fast_profit_r tighten)·slippage_walk(executor cap)·tick-CVD(use_websocket_cvd, forming가드+dedup 선결)·WS fast-path(scenario 단일경로 합류). 전부 Codex S0=0.
- **과차단 완화/삭제(2)**: cross_engine_filter·confirmation_candle 삭제(fill↓·도리충돌).
- **Stage-2 추적(2, 정직 OFF)**: exit_vol×3(방향=bot-ON 데이터 의존)·over_extension veto(반증, of_state 측정기는 live). undiscovered dormant=0(D-5 sweep).
- **백로그**: Tier1 OBI per-symbol cooldown(S2) · Tier1 measurement profile 0-A · deflated-Sharpe/WFE.

> 다음 단계(대표님 비전): 봇 ON → 섀도우 거래데이터로 "왜 이때 숏/롱 안 쳤나" 역추적 → 과차단 엔진/수치 완화·삭제.

## 원칙
1. **두 길뿐: INTEGRATE(설계 완성 → 단일 섀도우 매매시스템에 녹임, observe 토글 없이 live) 또는 DELETE.** "OFF로 두고 나중에" 금지.
2. **섀도우모드(testnet/paper)=안전판.** 설계 완성되면 바로 섀도우 live. 코드가드 4종(mainnet 실주문·kill_switch·심볼·주문단일경로)만 불변.
3. **과차단 경계:** 진입을 *과하게 막는* 게이트/수치(fill↓)는 켜기 아닌 **완화·삭제**. 진입 많이 → 데이터로 역추적이 대표님 철학.
4. **설계 먼저(0-A 근거·file:line) → 구현 → Codex(order-path/risk/SL/learning) → pytest EXIT=0.**

---

## 판정표 (전수감사 33개 → DELETE / INTEGRATE / 재평가 / KEEP)

### 🗑️ DELETE (미완성+도리충돌 / 버그 / 미배선·소음)
| 플래그 | file:line | 삭제 근거 |
|---|---|---|
| `CRYPTO_DOMINANCE_SHORT_BIAS_ENABLED` | btc_dominance.py:73 | 소비처 0(no-op) + 방향가산점 = 방향=setup주도 도리충돌. 미완성+도리충돌 → 삭제 |
| `CRYPTO_AINC_MGMT_PROMPT_COMPACT_ENABLED` | context_builder.py:116 | 버그원(100% missing_new_sl, [[project_llm_saturation]]). compact 경로 자체 삭제(full 프롬프트만 유지) |
| `CRYPTO_BAYESIAN_THRESHOLD_ENABLED` | bayesian_threshold.py:47 | live 미배선(소비처0) + conviction 시기상조([[project_conviction_uninformative]]). 삭제(재설계 시 부활) |
| `CRYPTO_DASHBOARD_AUTOSTART` | dashboard_autostart.py:93 | 구 V2 대시보드(STOCKBOT_V3가 현 대시보드, [[project_dashboard_arch]]). deprecated → 삭제 |

### 🔄 INTEGRATE (설계 완성 → 섀도우 매매시스템에 녹임)
| 플래그 | file:line | 통합 방식 | Codex 영역 |
|---|---|---|---|
| `CRYPTO_WS_FAST_PATH_ENABLED` + `use_websocket_cvd` | fast_path_runner.py:63 / settings.py:142 | WS depth20/forceOrder/aggTrade/tick-CVD 신호를 **scenario/executor 단일경로 직결**(현재 텔레그램 알림만). **선결: CVD forming-bucket leak(S0) + aggTrade dedup 수정** | order-path + lookahead = /codex-safety+/codex-quant |
| `CRYPTO_VOLCON_SL_FLOOR_ENABLED` | volatility_contraction.py:63 | SL risk_per_unit ATR-floor(R:R 인플레/whipsaw 방지) live 녹임 | stop_loss(S1) = /codex-safety+/codex-quant |
| `CRYPTO_BTC_FAST_SL_ENABLED` | btc_fast_sl.py:42 | BTC 급락 SL ratchet(tighten-only). **선결: regime_changed producer 배선**(현재 무발화) | SL/청산 = /codex-safety |
| `CRYPTO_SLIPPAGE_WALK_ENABLED` | slippage_model.py:109 | √-impact sizing을 broker에 배선(orderbook cache 주입 선결) | sizing = /codex-quant |

### ⚠️ 재평가 (과차단 의심 — 켜기 아닌 완화/삭제 판단)
| 플래그 | file:line | 쟁점 |
|---|---|---|
| `CRYPTO_CROSS_ENGINE_FILTER_ENABLED` | cross_engine_filter.py:34 | 헤더 "검증후 ON 예정"이나 다엔진합의=**fill↓** + 신호다양성 도리충돌([[feedback_signal_diversity]]). 현 진입경로(bot_scan vs scenario pipeline) active 확인 후 **삭제 or 대폭완화** |
| `CRYPTO_CONFIRMATION_CANDLE_ENABLED` | confirmation_candle.py:44 | 1봉 지연 = scalp 사멸(과차단). **삭제 or swing-only 제한**. 대표님 철학상 과차단=완화 |

### ⏸️ 보류 (방향 검증 = Stage-2, R9 비활성무기 유지)
- `CRYPTO_EXIT_VOL_CHANDELIER/PARTIAL/MAXHOLD_ENABLED` — 방향 미검증(R9). 봇 ON 데이터로 방향 확정 후 녹임 or 삭제.
- `CRYPTO_OVER_EXTENSION_GATE_ENABLED` — 데이터 반증([[project_over_extension_enforce_refuted]]). **삭제 후보**(반증됐으니) — 단 2-factor 기계 레짐-의존 보존 가치 재판단.

### ✅ KEEP (정당 — 건드리지 않음)
- **실거래 실행계열(B, testnet opt-in)**: maker_entry·limit_order·ladder_execute·pending_maker·native_protection·addon·dry_run → 별도 트랙(분할진입 maker lifecycle [[project_ladder_entry_imp284]]), 대표님+Codex 게이트.
- **운영/인프라(E)**: ab_shadow·gemini_shadow·live_dd_monitor·boot_audit_autofix·auto_enqueue·universe_llm·monitor_mark_fallback(OFF가 안전) → 거동 무관/안전, 선택적.

---

## 의존성 순서 (자율 루프 슬라이스)
**foundation-first, 비가역(삭제)은 0-A 근거 확실 후:**
1. **D-1 삭제군** (소음 제거, 비가역 → 근거 확실): dominance·mgmt_compact·bayesian·dashboard_autostart. 각 소비처 0/대체존재 재확인 후 삭제 + 테스트 갱신.
2. **D-2 과차단 재평가**: cross_engine_filter·confirmation_candle 현 진입경로 active 여부 정밀조사 → 삭제 or 완화(swing-only). over_extension 삭제 판단.
3. **D-3 INTEGRATE(비-order-path 먼저)**: volcon_sl_floor(SL, Codex) → slippage_walk(sizing 배선) → btc_fast_sl(producer 배선).
4. **D-4 INTEGRATE(order-path, 최대 검수)**: ✅**D-4a 완료** = CVD leak/dedup 선결 해소 + tick-CVD(use_websocket_cvd) default ON. ✅**D-4b 완료** = ws_fast_path 신호 → scenario enqueue 단일경로 합류 + default ON(Codex S0=0, S1 conviction-exclude 수정).
5. **D-5**: exit_vol·over_extension 최종 판단(보류분).

각 슬라이스: 설계 완성(본 문서 갱신) → 구현(녹임 or 삭제) → Codex 영역매칭 → pytest EXIT=0 → 커밋 → slice-tree 브리핑.

## ★ 메타발견 (2026-06-23 D-3 자료조사) — signal SL/TP ≠ fire 권위
researcher 정밀매핑: **진입 fire 좌표(SL/TP)는 scenario watcher 가 zone 구조좌표로 완전 산출**(structural_sl
= zone.lo∓buffer×ATR, tp=min overhead). signal 의 stop_loss/take_profit 은 **enqueue carry dict 에 키조차
없고**(engine_profile.py:1402-1421), scenario_fire 가 record.structural_sl 로 TradeSignal 생성(scenario_fire.py:86).
= 진입 재설계(zone-scenario 좌표 SSOT, [[project_entry_redesign_structural_complete]]) 의 의도된 결과 —
signal 은 방향/트리거만, 좌표는 zone. **함의: signal SL 을 개선하던 dormant(volcon_sl_floor 등)는 전부 fire 무효.**
whipsaw 방지는 zone 경로(scenario_min_sl_pct·fire-time min SL 가드)가 이미 담당.

## D-3 판정 (researcher 근거)
- **D-3a volcon_sl_floor → 삭제**: signal SL override 로 floor 실효 0(default OFF 라 삭제=byte-identical). zone 경로가 whipsaw 방지 담당.
- **D-3b slippage_walk → 배선완성 후 녹이기(Stage 2)**: 실효 Y(sizing 축소)나 orderbook depth-ladder 주입 + _position_size min-cap 2단 배선 필요(중). position_sizing=Codex.
- **D-3c btc_fast_sl → 배선완성 후 녹이기(Stage 2)**: position_monitor 호출은 이미 배선. fast_profit_r 트리거는 enable 만으로 작동하나, regime_changed producer 부재(Position 에 필드 자체 없음). SL=Codex. tighten-only no-retreat 확인됨.

## 진행 로그
- 2026-06-23 **D-5 완료 → 🏁 dormant 통합 캠페인 종료(정직확인 closure)**: 잔여 default-OFF 플래그 전수 sweep(10건 `,"0"` + over_extension `_env_bool(...,False)`)로 **undiscovered dormant = 0** 확정. 전부 기존 분류 귀속: ①**exit_vol×3**(chandelier_stop:218/partial_exit:72/triple_barrier:200 = CRYPTO_EXIT_VOL_*_ENABLED default "0") = 완전배선·is_enabled 게이트·OFF. broken-dormant(fast_path식 telegram-only) 아님 — **방향(출구 edge) 미검증이라 bot-ON 거래데이터 의존**(feedback_design_first_data_last: 데이터=제일 마지막). **Stage-2 추적**(활성화=bot-ON exit-cohort 방향확정 + 대표님 결정, 출구거동 변경이라). ②**over_extension veto**(over_extension_gate:56 default OFF) = 데이터-반증([[project_over_extension_enforce_refuted]] 3중반증 block=least-bad)이나 falsifiable(재검토 트리거 문서화) + **2-factor 측정기(of_state)는 entry_evidence/_of_favorability + engine_profile _ctx 에 live 재사용**(veto만 OFF·측정 live=dormant 아님). ③**B(testnet opt-in 실거래계열)**: limit_order·native_protection·ladder·maker·pending = KEEP(대표님+Codex 게이트). ④**E(운영)**: live_dd·gemini_shadow = KEEP(OFF-safe). **결론: 잔여 OFF 플래그는 전부 완전배선+게이트+문서화된 적법 무기/실거래 토글(도리 "개별 무기 on/off 허용") — "관찰핑계 방치" 안티패턴 아님.** 코드변경 불요. 🏁 **캠페인 전체 완료**(아래 §완료 요약).
- 2026-06-23 **D-4b 완료(WS fast-path 단일 주문경로 합류)**: fast_path(별도 thread, Tier1 OBI/funding/liq)를 텔레그램-only dormant → scenario enqueue 단일경로 녹임(dfdd8a6). researcher 매핑: WS-scalp(W1, bot_loops:547)이 이미 동일패턴(`_last_snapshots` 조달→build_entry_decision→maybe_enqueue_scenario→watcher zone fire)으로 별도 thread enqueue 中 = 선례·de-risked. **신규 route_fast_path_signal_to_scenario(bot_loops)**: snapshot 조달(lock)+mark 갱신+안전게이트(event/kill fail-CLOSED/grade C/orphan, WS-scalp 정합)+build_entry_decision. 별도 발주경로 신설 X(코드가드)·즉시발주 Tier1Dispatcher(dormant, 큐 우회=끝물추격) 미채택. bot.py 핸들러=알림+route. **is_fast_path_enabled default OFF→ON**(라이브 무기 편입, paper skip 유지·전 안전게이트·virtual broker=안전). ★Codex /codex-safety+review S0=0(주문단일경로·kill우회·실거래누수·lookahead 0 확인), **S1 적발+수정**: Tier1=_PROFILE_EXEMPT(generic conviction)인데 evidence tilt(±5점)가 generic conviction 으로 OBI/funding/liq 점수왜곡 → entry_evidence `include_conviction` 파라미터로 profile-unverified 만 generic conviction 제외(sq/zstr/of/scn 시장상태 보존=과교정 회피, of_state 는 microstructure 유효). profile-verified=byte-identical(Codex 회귀 확인). S3=텔레그램 "enqueued"→"routed". pytest 5655 EXIT=0. 봇 OFF. **백로그**: S2(OBI depth20@100ms callback/journal churn — scenario dedup 으로 중복주문 차단되나 journal churn 가능 → Tier1 OBI per-(symbol,side) cooldown) · Tier1 measurement profile(OBI/funding/liq real key_conditions, 0-A 연구=Stage-2). 다음 = D-5(정직확인 닫기).
- 2026-06-23 **D-4a 완료(tick-CVD 녹임 = use_websocket_cvd default ON)**: 선결 2개 해소 후 WS 정밀 CVD 를 단일 섀도우 시스템에 녹임(3커밋). **①forming-bucket lookahead 가드(1875d6f)**: candles=마감봉인데 WS CVD 가 진행 중 forming bucket 까지 정렬하면 미래누설(S0). cvd_accumulator.get_cumulative_cvd 에 end_bucket_ms 파라미터(get_bucket_deltas `bucket_start_ms<=end_bucket_ms` 필터) + order_flow.cvd_values 가 candles[-1].timestamp→end_bucket_ms 산출해 forming 제외(taker_flow[:-1] 동형). ★Codex S0 적발=timestamp 부재 시 None→WS forming 포함(fail-OPEN) → **fail-CLOSED 재설계**(end_bucket_ms 산출불가 시 WS 미사용·OHLCV forming-safe fallback)+tz-naive→UTC(S2). **②aggTrade dedup(b19b013)**: 재연결/중복배달 → cache deque(compute_realtime_cvd→microstructure_signal)+accumulator 양쪽 이중집계. _AggTrade.agg_id("a") + _LatestCache._last_agg_id 심볼별 추적 → add_trade 가 agg_id<=last skip+False, _handle_aggtrade 가 False 시 accumulator early-return(ingest 단일 dedup). <=비교라 false-accept(이중집계) 불가. **③default ON(1a3ea11)**: settings.use_websocket_cvd False→True. cvd_values=forming 가드 유일 chokepoint(우회 0)·봇OFF/warm-up<60 시 len부족→OHLCV fallback. Codex xhigh 3패스(forming S0→fail-closed→S0=0 / dedup S0/S1=0 / 최종 lookahead sign-off S0=0). 테스트 8종(forming-drop·fail-closed·tz-naive·dedup×4) 추가, pytest 5653 EXIT=0. 봇 OFF. ⚠️실효(WS-CVD edge)는 봇ON 데이터 후. 다음 = D-4b(ws_fast_path executor 직결).
- 2026-06-23 **D-3b 완료(slippage_walk 녹임)**: snapshot.orderbook=REST depth-ladder(binance_live_client:623, market_data:416)=walk 인자 형식 일치 → 봇ON depth 불요·코드 배선 완성. executor 730(_position_size+ladder 後·OrderRequest 前) slippage cap 배선: estimate_max_qty_within_bps(depth, max_bps 30) 로 qty *축소만*(증가 0·None fail-soft). cap 발동 시 ladder 분할 취소. is_walk_enabled default OFF→ON. Codex xhigh /codex-safety+/codex-quant S0=0, **S1 수정**: None(데이터부족 fail-soft) vs 0.0(wide-spread 체결불가→blocked) 분리(processed_any 플래그 + executor cap==0 blocked, 회귀가드 테스트). S2(paper min_notional 무검사)=slippage 범위밖 일반이슈 defer / S3(executor 통합 배선테스트)=0.0 단위+Codex 갈음 defer. conftest 격리. pytest 5645 EXIT=0. ⚠️실효(thin-book cap)는 봇ON depth 실데이터 후 검증. 다음 = D-4(ws_fast_path+tick-CVD).
- 2026-06-23 **D-3c 완료(btc_fast_sl 녹임)**: (1)regime_changed 트리거+함수 삭제(producer 부재 dormant·Position 필드 없음·false-regime 위험·아키텍처 부자연 → 레짐 SL 은 disaster_stop/chandelier/kill 위임). (2)is_enabled default OFF→ON(fast_profit_r=moved≥0.3R 시 BTC SL ATR×0.8 tighten). tighten-only no-retreat·early_guard·tp1 가드 불변. 주문 아님(position.stop_loss mutate, 청산은 기존 risk-gate). conftest 격리(ENABLED=0). 테스트 갱신. pytest 5643 EXIT=0. Codex xhigh /codex-safety S0/S1=0(no-retreat·부호·주문우회·중첩 ratchet-only binding·사이징 qty불변 전부 rejected), S3 알림문구 정정. 다음 = D-3b(slippage_walk).
- 2026-06-23 **대표님 승인: order-path 배선 지금 진행**. D-3b/c·D-4 녹이기를 자율 구현(각 Codex /codex-safety sign-off), 일부 봇ON 데이터 의존분은 완전검증 후행. 순서=D-3c(btc_fast_sl, 호출 이미배선+tighten-only)→D-3b(slippage orderbook 배선)→D-4(ws_fast_path+tick-CVD, CVD leak/dedup 선결).
- 2026-06-23 **D-3a 완료**: volcon_sl_floor 삭제(_sl_floor_enabled/_atr_frac 함수2 + long/short 적용분기2 + floor 테스트). signal SL 이 fire 좌표 권위 아님(scenario zone override, §메타발견) + default OFF → 삭제=byte-identical. whipsaw 방지는 zone 경로 담당. pytest 5642 EXIT=0. order-path 아님(signal SL fire 무관)=Codex 불요. ⏭ D-3b(slippage_walk)·D-3c(btc_fast_sl)=producer 배선(중 비용·order-path/SL Codex·일부 봇ON) → 녹이기는 대표님 승인 영역. D-4(ws_fast_path)=order-path 승인. D-5=exit_vol(방향검증 Stage2)·over_extension veto(이미 OFF 보존).
- 2026-06-23: 전수감사(33 플래그) + 본 판정 설계 수립. 다음 = D-1 삭제군.
- 2026-06-23 **D-2 완료(과차단 재평가)**: ★researcher 정밀매핑 = bot_scan candidate 루프는 **fill 기준 dead**(enqueue 가 게이트보다 앞·실제 fill=scenario watcher _maybe_scenario_pass→execute_signal). cross_engine_filter(IMP-020)·confirmation_candle(IMP-013) = enqueue 이후 게이트라 fill 영향 0 + cross_engine=신호다양성 도리위반 + confirmation=style-blind 15m 과차단 → **둘 다 삭제**(모듈+bot_scan 블록2+trading_modes 10줄+테스트2). over_extension 은 2-factor 측정기가 of_state/entry_evidence tilt 에 live 재사용이라 **파일 보존**(veto 분기만 D-5). cross_engine_confluence(별개 observe boost)는 보존. pytest 5643 EXIT=0. Codex /codex-safety S0/S1/S2=0(단일경로 불변·dead 입증·누수0). 다음 = D-3 INTEGRATE(volcon_sl_floor·slippage_walk·btc_fast_sl).
- 2026-06-23 **D-1c 완료 → D-1 삭제군 종료**: dashboard_autostart 모듈+테스트+bot.py 호출부 삭제. 구 STOCKBOT_V2(9000 pnl_server) 웹서버 autostart 전용 deprecated(권위=V3 9101 별도기동, crypto_dashboard.json export 는 crypto_dashboard_state.py 별개라 안 깨짐). default OFF dead. pytest 5665 EXIT=0. 운영 모듈(order-path 무관)이라 Codex 불요. **D-1 삭제군(D-1a/b/c) 완료** — 다음 = D-2 과차단 재평가(cross_engine_filter·confirmation_candle 진입경로 active 조사 → 삭제 or swing-only).
- 2026-06-23 **D-1b 완료**: mgmt_prompt_compact(IMP-370) 제거 → full 프롬프트 단일화. compact=full 축약본(별도 매매로직 아님)이라 삭제, full 항상 렌더로 history/news 미렌더 버그 해소(project_llm_saturation). context_builder `_mgmt_prompt_compact_enabled`+compact 분기 3곳 삭제·orchestrator news_seen 가드 제거·test_imp370 삭제·news_integration 회귀가드 변경. Codex S2 보완: full 에 "EXACT key names — NOT sl" 경고 이식(missing_new_sl 재발 방지)+import os 제거. pytest 5668 EXIT=0. Codex /codex-review S0/S1=0. 다음 = D-1c(dashboard_autostart).
- 2026-06-23 **D-1a 완료**: dominance 방향가산점 제거(long/short_bonus_for 메서드 2 + btc/eth_long_bonus·altcoin_favored 필드 3 + DOMINANCE_SHORT_BIAS 플래그 — 소비처 0 dead + 방향=setup주도 도리위반. phase 분류=daily_bias 소비 유지) + bayesian_threshold 모듈+테스트 삭제(engine import 0, conviction 시기상조). pytest 5672 EXIT=0(−23 테스트). dead-code 제거(누수 없음). 다음 = D-1b(mgmt_compact, learning_loop=Codex)·D-1c(dashboard_autostart).
