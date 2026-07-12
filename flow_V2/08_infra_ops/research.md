---
type: research
status: complete
updated: 2026-07-12
campaign: trade-rebuild Wave 5
component: 08_infra_ops
basis: [whitepaper/08_infra_ops.md, flow_V2/README.md, flow_V2/04_entry/result.md, flow_V2/06_manage/result.md, pipeline/results/session_20260712_w4_review_batches.md]
---

# Wave 5 — 08_infra_ops 내부 지형 전수 조사 (researcher, 2026-07-12)

> 목적: `engine/execute/execution/`→`trade/execute/` · `engine/infra/`→`trade/infra/` 이주(안전코어 byte-identical) + **engine/ 트리 소멸**의 완전 지도. 전부 실측 grep/read. 안전 판정은 후보이며 sign-off 아님(독립검증 = deep-review+indie, review_stack.md).

## §1. execute 인벤토리 — engine/execute/execution/ 45파일, 11,883 LOC

### 1-a. 브로커·주문 코어 (안전코어 밀집)

| 파일 | LOC | 역할 (docstring 실측) |
|---|---|---|
| base.py | 467 | Broker Protocol(:366)·OrderRequest(:87)·OrderResult(:173)·Position(:182)·**set_stop_loss no-retreat SSOT(:306)**. import = stdlib-only(:3-11) — 이주 기저 |
| binance_virtual.py | 3,139 | testnet 전용 브로커. mainnet URL 거부(:121-122·:745-746), submit(:1661), coid 멱등+lost-response 정산(:1694-1778), 보호주문(:2097)·재무장(:2514) |
| paper_broker.py | 1,049 | 섀도우 브로커(디스크=유일 SSOT). IMP-353 락/영속·IMP-367 원자 persist·**c5f94dd 프로세스 마커 가드(:79-90)**·resting 시뮬(:596-670) |
| risk_submit.py | 101 | Executor 밖 발주의 risk 게이트 경유 강제 — `submit_order_with_risk_gate`(:78, evaluate_order :94→submit :101). IMP-364 heat mark 공급(:23-57) |
| event_reduce_executor.py | 155 | 이벤트 전 포지션 축소 실행(P7 의존역전). risk_engine None 폴백은 should_block_exit만(:76-86 carve-out — 프로덕션은 주입 경로 :62-66) |
| exit_accounting.py | 93 | 청산 close 원장 기록 SSOT(R4-1). 소비 = event_reduce_executor:94·ai_native action_executor |
| external_close_accounting.py | 247 | ghost-drop(외부/native 청산) 회계 — userTrades SSOT 순수 헬퍼(:1-24), env 토글(:35-43) |
| order_query.py | 190 | 주문 상태 조회 정규화(순수, IMP-223B S1) — coid-reconcile·lifecycle 공유 |
| price_metrics.py | 56 | 가격 bps 공식 SSOT(IMP-326) — trade_logger·position_monitor·binance_virtual 소비 |
| price_divergence.py | 331 | testnet↔mainnet 가격 괴리 관측(H1) |
| cost_model.py | 56 | 거래비용 SSOT(IMP-321) |
| slippage_model.py | 331 | 동적 슬리피지 모델(IMP-032) — paper fill·executor 소비 |
| r_multiples.py | 107 | dual-R 좌표계 단일 출처(IMP-297) — trade/manage 7파일+ai_native 소비(역의존) |
| exit_profile.py | 187 | 진입유형별 청산 파라미터 프로파일(순수) — trade/manage 4파일 소비(역의존) |
| trigger_price.py | 98 | TP/SL 트리거 기준가 해석+sanity |
| position_state.py | 63 | 청산 상태(RUNNER/EXHAUSTION) 구 SSOT — **런타임 소비 0 실측**(419사이트 중 tests/test_position_state.py 1건뿐). M-B classify_state(trade/manage)로 대체 → **via-negativa 후보** |

### 1-b. ladder/maker 군 (leg2 lifecycle)

| 파일 | LOC | 역할 |
|---|---|---|
| maker_order_registry.py | 674 | leg2/maker 주문 registry(disk-backed, unhealthy quarantine) |
| pending_maker_submit.py | 136 | reserve→submit→registry 전이(:44-133). **lost-ack 창 = :103-108**(§5-1) |
| pending_maker_lifecycle.py | 351 | 체결/취소 1-pass. **daemon default ON**(:44-46 getenv 기본 "1"; bot.py:676-691 "구 'default OFF' stale" 명시 — 백서 §1-2 표의 OFF는 stale, loops.py:1054 docstring도 stale) |
| pending_maker_finalizer.py | 186 | 체결 finalize 판정(순수) |
| pending_maker_cancel.py | 78 | 취소 트리거 판정(순수) + F9-b 재검증 취소(:pending_maker_lifecycle.py:251·290) |
| ladder_plan.py | 236 | 분할진입 plan 생성(순수) — leg_risk_budget·leg2_placement·ladder_weights·blended_avg_rr_gate 합성 |
| ladder_weights.py | 134 | 구조 기반 leg1:leg2 비중(순수) |
| leg_risk_budget.py | 130 | 레그 합산 risk 사전배분 SSOT |
| leg2_placement.py | 280 | leg2 배치 전략(순수) |
| maker_entry.py | 140 | post-only 진입 순수 토대(IMP-223A′) |

### 1-c. fire-시점 게이트 위성 (zone fire 보조 — 04 잔여 "역의존 소유권" 대상)

| 파일 | LOC | 런타임 소비자(실측) |
|---|---|---|
| zone_entry_quality.py | 166 | trade/strategy/scenario/pipeline.py |
| setup_quality_gate.py | 121 | executor + 신호엔진 다수 테스트 픽스처 |
| regime_side_gate.py | 138 | executor·zone_entry_quality·trade/entry/win_prior·decide/thesis/thesis_builder |
| reversal_entry_gate.py | 137 | loops·executor |
| support_resistance_gate.py | 259 | loops·executor·trade/strategy/engines/support_dip_long·decide/engine_profile·observe/regime/trend_phase(**역의존 광범**) |
| blended_avg_rr_gate.py | 112 | **engine/risk/risk/liquidation_gate.py(F9-a)**·zone_scenario·ladder_plan·thesis_builder — risk층 역의존 |
| entry_distance_floor.py | 209 | scan_helpers·trade/levels/stops(간접)·tests |
| entry_reprice.py | 221 | scan·executor (IMP-372 stale 체결가 reprice) |
| entry_pipeline.py | 48 | executor·scenario/pipeline |
| low_vol_entry_gate.py | 180 | **런타임 소비 0 실측**(사이트 = 자기 내부 cost_model import + tests 2건) — orphan 후보, 슬라이스에서 재검(IMP-357 R9 live 딱지와 모순 — unverified) |
| over_extension_gate.py | 349 | engine/decide/signal/order_flow_state.py 1건(default OFF 무기) |
| pullback_queue.py | 302 | scan_helpers·executor (atomic+fcntl 영속) |
| btc_fast_sl.py | 146 | trade/manage/position_monitor(관리 성격 — trade/manage 목적지 후보) |
| style_regime_size.py | 76 | executor |
| trend_phase_size.py | 78 | executor |
| tier1_dispatcher.py | 303 | trade/strategy/engines/tier1_liquidation_reentry + decide wrapper(11줄) |

### 1-d. 레거시 wrapper (M-A 문맥)

- `scenario_queue.py`(11)·`scenario_fire.py`(11) = Wave 2 이주분 re-export wrapper(각 :1 "Legacy import wrapper — re-export trade.strategy.scenario.*"). 소비 = **테스트 5파일만**(test_scenario_contract_boundary·test_scenario_fire·test_scenario_queue·test_bot_scenario_pass·test_scenario_cohort) → 테스트 재배선 + 삭제 슬라이스.
- **M-A/M-B로 이미 삭제된 shim**: manage 이주(Wave 3) 때 execute shim 16종 + `engine/manage/` 트리 소멸(flow_V2/06_manage/result.md:15). 삭제 pin = tests/test_p4_manage_contract.py:75-84(`engine.execute.execution.position_monitor` 등 import 불가 확인 — 이 테스트의 문자열 참조는 삭제-pin이지 실 import 아님).

## §2. infra 인벤토리 — engine/infra/ 42파일, 12,100 LOC

| 패키지 | 파일(LOC) | 역할·소비자 요지 |
|---|---|---|
| **common/** | atomic_io(47)·env(42)·__init__(4) | 횡단 기저 SSOT. atomic_io 소비 = **risk/kill_switch·live_drawdown_monitor(안전코어)** + execute pullback_queue + state 2 + decide/grade + observe 1 + trade/learn 4 + trade/strategy 3. env 소비 ≈ 25사이트(decide 4·execute 2·observe 3·trade 12·tests) — **최우선 이주 기저** |
| **state/** | singleton_guard(280)·position_state(127)·regime_state(80)·exposure_state(74)·session_state(68)·cooldown_state(90)·__init__(20) | singleton_guard = flock 싱글톤(:18-21 unlink 금지 설계, bot.py 소비). position_state = 재시작 SL/TP 메타(bot·scan_helpers·scan 소비). regime_state = macro_regime_provider·regime_cell 소비. exposure/session/cooldown = __init__ 경유 소비(사이트 희소) |
| **notify/** | telegram(425)·telegram_bot(255)·__init__(5) | Notifier(out)+CommandBot(in). 소비 = bot.py·main.py·tests 2파일뿐(그 외 전부 DI 주입 — import 재배선 부담 최소). `_redact` 토큰 마스킹(telegram_bot.py:136 등)·html.escape 다수. **경계: 이번 Wave 5 = 이주만. 메시지 포맷/문구는 무수정** — "텔레그램 알림 포맷/UI 정비+오해문구 sweep"은 마감순서 ③ 별도 배정(PROGRESS 2026-07-12, 0aad3ad 선봉합 문구 포함 일절 미터치) |
| **ws/** | fast_path_runner(571)·binance_ws_client(411)·user_data_stream(267)·event_dispatcher(274)·candle_buffer(80)·__init__(44) | 소비 = bot.py 3 + trade/strategy tier1 2 + execution tier1_dispatcher. **user_data_stream mainnet fail-CLOSED 가드 = :54-58**(계좌 스트림 mainnet 금지 자기완결) — byte-identical 보존 대상 |
| **backtest/** | simulator(1,990)·enriched_data_loader(417)·engine_presets(347)·param_optimizer(320)·data_loader(256)·metrics(151)·report(158)·replay(62)·fomc_schedule(71)·us_indices_loader(55)·__init__(6) | 소비 = backtest.py CLI + scripts/research ~14파일 + config/settings(engine_presets) + scan(engine_presets·preset) + trade/learn/shadow_preset_runtime + tests ~15파일. **경계: F2_backtest_parity(거동 개편)는 별도 트랙**(flow_V2/README 표) — 이번엔 물리 이주만 |
| **ops/** | crypto_dashboard_state(3,081)·crypto_env_governance(564)·crypto_dashboard_algorithms(187)·crypto_dashboard_fetch(135)·crypto_entry_plugins(63)·crypto_dashboard_env(26)·__init__(2) | dashboard_state = display-only export(bot_app/background_admin 소비). env_governance = read-only 감사(scripts 소비, 런타임 미배선). entry_plugins = scan_helpers·range_bundle 소비. **경계: 대시보드 크립토 전용 분리는 마감순서 ④ 별도** — 이번엔 이주만 |
| **policy/** | shadow_policy_lab(523)·tier_policy_resolver(248)·gate_opportunity_cost(137)·paired_challenger(135)·__init__(2) | tier_policy_resolver 소비 = scan_helpers·scan·executor·position_monitor·pyramiding·alt_gate·action_executor(광범). shadow_policy_lab = commands_leaf·trade/learn 2 |

## §3. 안전코어 판정표 — byte-identical 대상 (file:line 전수)

| 불변식 | 위치 (실측) | 판정 |
|---|---|---|
| **mainnet 실거래 3중 게이트** | ① client 생성자: `binance_virtual.py:121-122` (`ALLOWED_BINANCE_VIRTUAL_BASE_URLS` 밖 → RuntimeError "Refusing…") ② broker 생성자: `:745-746`(동일 raise) ③ Settings 검증: `config/settings.py:349-353`(+allowlist 정의 `:16`, env 로드 `:556`) | **byte-identical**. ③은 config/라 이주 무관 |
| **submit_order 단일 발주 seam** | 진입 raw emission = `binance_virtual.py:1698`(`self._client.new_order` — submit 경로 유일) · executor 진입 호출 1곳(trade/entry/executor.py:1030 leg2 포함 상류) · Executor 밖 발주 = risk_submit.py:78-101(evaluate_order :94 선행) · event_reduce fallback carve-out = event_reduce_executor.py:76-86 | **byte-identical**(브로커·risk_submit·event_reduce 3파일) |
| SL no-retreat ratchet | `base.py:306-350` `Position.set_stop_loss`(per-position RLock, allow_retreat 호출자 0 :319-320) | **byte-identical**(base.py) |
| paper 마커 가드 | `paper_broker.py:79-90`(CRYPTO_BOT_PROCESS≠1 → warning+in-memory only) · 스탬프 bot.py:332/main.py:329 | **byte-identical** |
| WS 계좌 스트림 mainnet 금지 | `user_data_stream.py:54-58` fail-CLOSED | **byte-identical** |
| flock 싱글톤 | `singleton_guard.py`(전문 280) | **byte-identical** |
| kill_switch fail-CLOSED | engine/risk/risk/kill_switch.py — **05_risk 소관**. 단 `engine.infra.common.atomic_io` import 1건 보유 | 경계 명시(§7-c) |

⚠️ **byte-identical 정의 재확정 필요(lead 판정)**: engine/ 소멸이 목적이라 이주 파일의 `engine.*` import 라인은 `trade.*`로 바뀔 수밖에 없다(Wave 3 E2는 engine/ 잔존 전제라 순수 byte 가능했음). 권고 = **"import 블록 제외 AST-identical + import diff만 허용"**으로 계약 명문화하고 골든 대조(AST/byte)로 pin — 07_learn L-B 선례(26모듈 AST-identical) 재사용.

## §4. 실사고 봉합 자국 전수 (이주 시 유실 금지 목록)

| # | 봉합 | file:line | 요지 |
|---|---|---|---|
| 1 | IMP-353 paper 영속·락 | paper_broker.py:53-64(락 토글)·:193-229(_position_guard RLock + _save_lock)·:244-271(preflight+RMW 직렬화)·:756·:778-870(atomic save)·:873-922(load) | scan↔monitor write-write race + 디스크=유일 SSOT |
| 2 | IMP-367 TP1 원자 persist | paper_broker.py:338-351 | 부분익절 qty/flag/SL→BE 같은 lock·save 원자(no-retreat) |
| 3 | c5f94dd 마커 가드 | paper_broker.py:79-90 + bot.py:332·main.py:329 + pin tests/test_paper_broker.py:153-173·conftest.py:268-271 | 유령 BTC 사건(2026-07-12) 근본 봉합 — 비런타임 프로세스 write 차단. binance_virtual 로컬 저장은 게이트 제외 판정(거래소=SSOT) |
| 4 | coid 멱등 + lost-response 정산 | binance_virtual.py:1676(coid)·:1694-1725·:1727-1778(_reconcile_lost_response, **MARKET 전용** — LIMIT 제외 사유 주석 :1705-1709) | 응답유실 double-fill 차단(미러스윕 #11 S1 Fix B) |
| 5 | inflight cash-resync race | binance_virtual.py:1661-1673(Gap2 — _inflight_order_count try/finally) | resync 이중가산 차단 |
| 6 | fill 회계 단일 guard 스냅샷 | binance_virtual.py:1802-1813(codex S1) | _build_fill+apply 사이 ghost-drop 끼임 차단 |
| 7 | reduce-only 가드군 | binance_virtual.py:2033-2039(IMP-363 universe 밖 청산 면제)·:2040-2041(leverage cap 진입만)·:2780대(BUY 숏청산 current None return)·:2843-2854(codex S1 — reduce_only SELL 로컬 포지션 부재 fail-closed 대칭 가드)·:1889(IMP-327 orphan STOP) | 포지션 갇힘 방지 + ghost SHORT 창조 방지 |
| 8 | 보호주문 발주·재무장 | place_protective_orders :2097(sl- :2150 / tp- :2176) · disaster dsl- :2358 · **boot 재무장 :2514-2676**(GAP-A tighter 선발주→구취소, dsl 제외 :2586, TP 부재 시만 :2644) · 호출 :1174(_reconcile_with_exchange 성공 경로) · env `CRYPTO_BOOT_PROTECTION_REARM_ENABLED` :88·:692 | GAP-A/B 봉합(2026-07-07) |
| 9 | ghost-drop 회계 | external_close_accounting.py 전문(+env :35-43) · position_monitor.py:348-390(수집)·:1618-1622(loop 후 일괄)·:1852(userTrades grace env)·binance_virtual.py:2945(drop-grace 180s) | 누락 카운팅 복원(risk_engine+trade_logger) |
| 10 | **오늘(W4 배치C) pair_open_ts_max** | position_monitor.py:1935·:1956·:2032-2078 · trade_logger.py:773-837 · pin tests/test_trade_logger.py:572-633 | ghost 지연회계의 LIFO 오페어링 차단(offset-aware) — **오페어링만 봉합, 크래시 창은 잔존(§5-2)** |
| 11 | F9-a/b leg2 재검증 | liquidation_gate.py:148-173(env, F9-a는 무플래그 상시) · paper_broker.py:626-650(체결 전 blended 재검증→거부+취소) · pending_maker_lifecycle.py:251·290 · loops.py:1177 | 평단 이동 청산버퍼 위반 차단 |
| 12 | paper resting R-1/R-2 | paper_broker.py:259(R-1 영속 주석)·:596-607(P4 penetration fill)·:610-625(orphan-block: parent 부재/반대방향 체결거부+취소)·:665-670(filled 캡) | 재시작 귀속·증거금 예약·고아 차단 |
| 13 | lifecycle 즉시체결 WORKING 유지 | pending_maker_submit.py:122-127(Codex S2 — terminal 저장 시 귀속 누락) | ledger 귀속 보존 |
| 14 | IMP-101 fail-CLOSED 편입 | bot_app/scan.py:466-476(코드버그 re-raise=스캔 abort, I/O만 graceful) | orphan 위 신규진입 stacking 차단 |

## §5. W3 crash-window 5건 현황 (flow_V2/04_entry/result.md → Wave 5 흡수 배정)

| # | finding | 현재 코드 상태 (2026-07-12 실측) | 판정 |
|---|---|---|---|
| 1 | **leg2-lost-ack-orphan** | **그대로 잔존.** pending_maker_submit.py:103-108 — submit_fn 예외 시 `registry.remove()`(차단 영구화 방지)인데, 예외가 "응답유실·거래소 실접수"면 live LIMIT이 registry에서 이탈 → 폴링(lifecycle) 대상 밖 orphan resting. binance_virtual.py:1705-1709 주석이 이 창을 명시(LIMIT은 lost-response 정산 의도적 제외 — NEW를 REJECTED로 내리면 오히려 orphan). 완화 실재: deterministic coid dedup(-4116) + 체결 시 포지션化 → reconcile/adopter backstop | 잔존 — Wave 5 봉합 대상(submit 예외 시 get_order 조회 후 remove 판정, MARKET 정산 불변식 :1740-1744 준용) |
| 2 | **ghost-close-accounting-crash-window** | **부분 완화(오페어링만).** 수집(:390)→루프 후 일괄 회계(:1618-1622) 사이 + ghost-drop(포지션 디스크 제거)→record_trade_result/_log_exit(:1893-1957) 사이 크래시 = 손실 카운팅·학습 기록 영구 유실(dedup registry도 인메모리 :272-276). W4 배치C = pair_open_ts_max 오페어링 차단(69181dd)만 | 크래시 창 잔존 — Wave 5(회계 pending 영속 or drop 전 회계 원자화) |
| 3 | **timestop-partial-nonatomic-restart** | **대부분 봉합, 마이크로 창 잔존.** `time_stop_partial_done` W2 F1로 정식 필드+영속(base.py:234, paper :810/:952, binance_virtual :889/:1147/:1222) + mutation 직후 best-effort 재영속(position_monitor.py:1282-1286) + pin(test_position_monitor.py:318-343). 잔여 = 부분청산 체결~flag 재영속 사이 크래시 | S3 축소 잔존 — 브로커 원자 persist 이주 슬라이스에서 동반 봉합 후보 |
| 4 | **adoption-TOCTOU** | **그대로 잔존.** scan.py:434-443이 `broker._positions`를 **락 없이** 순회·mutation(adopt_orphan_positions → position_adopter.py:180-215 직접 필드 대입) — monitor(5s)·reconcile ghost-drop(del)과 동시 변형 race. 완화: SL 자체는 set_stop_loss per-position RLock+no-retreat(:203-204) | 잔존 — Wave 5(broker `_position_guard` 스냅샷/원자화) |
| 5 | **slless-position-skips-maxloss** | **그대로 잔존(W4에서 S3 재분류·defer).** position_monitor.py:396-402 `stop_loss is None → continue`가 MAX_LOSS_R 백스톱(:408-426)·전 관리보다 선행 = SL-less 포지션은 전 백스톱 스킵. 완화 실재(W4 defer 근거): adopter 통상 1사이클 내 SL 부여 + orphan 잔존 시 신규진입 차단(scan.py:436-451). 잔여 = 비유니버스 심볼·candle 부족 defer 케이스 | 잔존(S3) — Wave 5에서 MAX_LOSS_R을 no-SL 분기 앞으로 올리는 최소 수술 후보 |

## §6. engine/ 소멸 전수 스캔 — Wave 5 3컴포넌트 이주 후 잔여

Wave 5 배정: `engine/observe/`(86파일) · `engine/risk/`(18파일) · `engine/execute/execution/`(45)+`engine/infra/`(42). **그 후 engine/에 남는 것:**

| 잔여 트리 | 파일/LOC | 내용 | 권고 목적지 | 난도 |
|---|---|---|---|---|
| engine/decide/** | 34파일 5,564 | 조립층: engine_profile(1,525)·alt_gate(708)·signal_quality(338)·alt_score(337)·thesis/thesis_builder(322)·score_funnel(246)·scenario_classifier(221)·tier_entry_filter(217)·regime_preset_selector(188)·multi_tf_confluence(177)·entry_evidence(158)·thesis/thesis_type(150)·grade/engine_params_store(146)·alt_relative_strength(142)·order_flow_state(131)·auxiliary_booster(109)·engine_consensus(84)+**wrapper 12종**(7~41줄) | thesis_builder/thesis_type/score_funnel → **trade/entry** · engine_profile/alt_gate/multi_tf_confluence/entry_evidence/signal_quality 등 신호종합 → **trade/strategy** · wrapper 12종 = 재배선+삭제 | 중상(소비 광범: bot_app 3파일·simulator·attribution) |
| engine/execute/entry/** | 11파일 672 | 플러그인 registry/facade — 소비: scan_helpers·infra/ops/crypto_entry_plugins·trade/strategy/scenario/fire·tests(50사이트/15파일) | **trade/strategy**(단, trade/strategy/registry.py 기존재 — 이원화 판정 필수) | 중 |
| engine/learn/ai_native/** | 15파일 6,728 | AI Native 관리 LLM(orchestrator 1,130·action_executor 1,076·llm_client 632·entry_parameter_policy 595·llm_reviewer 564…) — Wave 4 의도적 미이주. 외부 소비 = bot.py·loops·scan_helpers·scan·commands_state(132사이트/40파일) | **trade/learn/ai_native/**(일괄 — LLM 체인 자기완결성 우선) | 중상(LLM 경로 = review_priority) |
| engine/*.py 톱레벨 | 7파일 2,258 | llm_advisor(744)·microstructure_signal(561)·event_calendar(382)·macro_bias(301)·macro_regime_provider(247 — regime SSOT)·time_utils(22 — 소비 광범)·__init__(1) | time_utils → **trade/infra/common** · macro_regime_provider/macro_bias/event_calendar/microstructure_signal → **trade/observe**(01과 조율) · llm_advisor → ai_native 동반 | 하~중 |
| 패키지 __init__ | 3파일 | 빈 껍데기 | 삭제 | 하 |

**판정: "engine/ 소멸"은 08 단독으로 불가.** 잔여 ≈ 67파일 / ~15,200 LOC → **W5-tail 슬라이스 1~2개 필수**(decide+entry 재배치 / ai_native+톱레벨).

## §7. 소비자 지도 · 테스트 지도 · 이주 순서 제약

### 7-a. prefix grep 총량

| prefix | 총 사이트 | 분포 |
|---|---|---|
| `engine.execute.execution.*` | **419** | 내부 ≈35 · bot/main/bot_app ≈30 · trade/* ≈60(manage 최다) · engine 타층 ≈15 · tests ≈275(≈120파일) |
| `engine.infra.*` | **236** | backtest ≈93 · ops ≈55 · common ≈40 · policy ≈25 · ws ≈20 · state ≈20 · notify ≈8 |
| `engine.decide.*` | ≈230 | bot_app 13 · execute 위성 12 · trade 12 · tests 대다수 |
| `engine.learn.ai_native.*`+`engine.llm_advisor` | 132/40파일 | 자기내부+tests 위주 |
| `engine.execute.entry.*` | 50/15파일 | scan_helpers·plugins·scenario/fire·tests |

최다 소비 단일 모듈 = `base.py`(≈125사이트) → **base 이주가 전체 재배선의 임계 경로**.

### 7-b. 테스트 지도 (핵심 pin)

- 안전코어: test_binance_virtual_broker · test_coid_idempotency_reconcile · test_imp_a2_limit_and_native_protection(재무장 pin) · test_reduce_only_sell_ghost_short_guard · test_runtime_reconcile_ghost · test_runtime_reconcile_orphan_adopt · test_cash_resync · test_positions_lock_race · test_sl_mutation_lock · test_paper_broker(마커 가드) · test_imp367_tp1_atomic_persist · test_paper_resting_limit(F9-b) · test_paper_resting_persistence · test_imp100_position_reconcile · test_singleton_guard_and_orphan_closer.
- lifecycle/ladder: test_pending_maker_{submit,cancel,lifecycle,finalizer} · test_ladder_{execute,plan,weights} · test_leg2_placement · test_leg_risk_budget · test_maker_order_registry · test_resting_margin_reservation.
- infra: test_crypto_dashboard_state(24사이트) · test_crypto_env_governance · test_telegram_bot_ui · test_telegram_notifier · test_user_data_stream · test_binance_ws_client · test_event_dispatcher · test_s1_ws_forming_candle_gate · test_backtest_*(9파일) · test_state_and_replay · test_tier_policy_resolver · test_shadow_policy_lab · test_gate_opportunity_cost · test_paired_challenger.
- 삭제-pin 선례: test_p4_manage_contract.py:75-84 — execute/infra 소멸 시 동형 pin 추가 권장.

### 7-c. 이주 순서 제약

1. **`trade/infra/common/`(atomic_io·env) 최우선** — kill_switch(05 byte-identical 대상)가 atomic_io import → common 선행 시 kill_switch diff가 import 1줄로 최소화.
2. **execute base.py(stdlib-only) 선행** → 순수 위성 → registry/lifecycle → 브로커 2종.
3. **08↔05 교차(인터리브)**: risk_submit→risk_engine / risk_engine→execute.base+maker_order_registry / liquidation_gate→blended_avg_rr_gate. 순서 = (a) execute base+maker_order_registry+blended_avg_rr_gate → (b) 05_risk 트리 → (c) 브로커 슬라이스.
4. **execution 내 decide 역의존**(zone_entry_quality→score_funnel 등 5모듈): decide는 tail — **일시적 trade/execute→engine.decide import 허용, tail 슬라이스에 명시 등록**.
5. scenario wrapper 2종: 테스트 5파일 재배선 후 삭제(독립).
6. observe(01) 접점: trend_phase→support_resistance_gate 역의존, regime_cell/macro_regime_provider→infra.state.regime_state — 01 이주 전 infra/state 선행 권장.

## 이주 슬라이스 제안 초안

| # | 슬라이스 | 내용 | 봇 재기동 |
|---|---|---|---|
| X-0 | 계약 확정 | byte-identical 재정의(import-only diff+AST 골든 대조) + via-negativa 판정 2건(position_state·low_vol_entry_gate 재검) | 불요 |
| X-1 | trade/infra/common + state | atomic_io·env·singleton_guard·state 5종 + 전 소비처 재배선 + 구경로 삭제 | **재기동 ①** |
| X-2 | trade/execute 1차(순수) | base + 위성 게이트 16종 + ladder/maker 순수군 + wrapper 2종 삭제 | 재기동 ② |
| X-3 | (05_risk 트리 — 05 계획과 인터리브) | risk_engine·kill_switch 등 → trade/risk | 재기동 ③ |
| X-4 | trade/execute 2차(안전코어 브로커) | paper_broker·binance_virtual·risk_submit·event_reduce_executor·회계 2종·registry/lifecycle + **W3 잔존 4건(§5-1·2·4·5) 봉합 동반** | **재기동 ④**(핵심 — 오픈포지션 0+boot audit) |
| X-5 | trade/infra 나머지 | ws·notify(포맷 무수정)·ops(대시보드 무개편)·policy·backtest(F2 무개편) | 재기동 ⑤ |
| X-6 | W5-tail | decide(+execute/entry 이원화 판정)·ai_native+llm_advisor·톱레벨 4모듈 → engine/ rmdir + 삭제-pin | 재기동 ⑥(최종) |

## 부록: 백서 정오표 후보

1. 백서 §1-2 `pending-maker-lifecycle` "OFF" = stale — 실측 default ON(pending_maker_lifecycle.py:44-46, bot.py:678). loops.py:1054 docstring도 stale.
2. 백서 §1-5 줄번호 드리프트(+10 시프트): submit :1661·emission :1698·재무장 :2514·호출 :1174·reconcile :1071·user-stream :1291·reconcile_runtime :1326.
3. 백서 §1-5 executor 경로 = 구경로 — Wave 3 E2로 trade/entry/executor.py(:1030).

---
- Role: Researcher · Decision: INFO_ONLY · Files changed: none · Tests run: none(lead 위임)
- 부재 주장: ①position_state 런타임 소비 0(scope: engine.execute.execution 419사이트 전수) ②low_vol_entry_gate 동일(tests 2건만 — IMP-357 live 딱지와 모순, **unverified 슬라이스 재검 필수**).
