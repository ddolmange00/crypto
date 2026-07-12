---
type: research
status: complete
updated: 2026-07-12
campaign: trade-rebuild Wave 5
component: risk
basis: [whitepaper/05_risk.md, flow_V2/README.md, .claude/rules/review_stack.md §2]
caveat: 전 라인앵커 = 2026-07-12 워킹트리 실측(git status 상 kill_switch.py 등 미커밋 수정 존재 — HEAD 대비 diff 미확인)
---

# Wave 5 — 05_risk 조사 (안전코어 내부 지형 전수)

> 목적: `engine/risk/risk/` → `trade/risk/` **byte-identical 이주**의 완전 지도.
> byte-identical 의 실무 정의(Wave 2 안전코어 관례): **판정 로직·상수·fail-방향 diff 0. 유일 허용 개서 = intra-package import 경로 문자열**(risk_engine→kill_switch 등 4건, §6-2). `trade/risk/` = 현재 부재(신규 생성 대상).
> 백서 SSOT = `whitepaper/05_risk.md`(라인앵커는 2026-07-10 스냅샷이라 drift — §4-끝 정오표).

## §1. 모듈 전수 인벤토리 (engine/risk/ 하위 18파일, 총 ~3,887 LOC)

| 파일 | LOC | 역할 | 주요 export |
|---|---|---|---|
| `engine/risk/__init__.py` | 0(빈 파일) | 패키지 마커 | — |
| `engine/risk/risk/__init__.py` | 1 | 패키지 docstring | — |
| `engine/risk/risk/risk_engine.py` | 917 | **단일 chokepoint** — 발주 직전 게이트 A1~A8/B1~B9/C1~C13 전수 누적(`allowed = not reasons` :605) | `RiskEngine`(`.evaluate_order` :326, `.assert_allowed` :625, `.enable_persistence` :186, `.record_trade_result` :282, `.get_risk_context_update` :313), `RiskContext` :43, `RiskDecision` :156, `RiskRejected` :162, `compute_used_margin` :52, `pending_resting_margin` :79 |
| `engine/risk/risk/kill_switch.py` | 573 | 킬스위치 — 2모드+freq-kill+디스크 영속+fail-CLOSED 비대칭+백테 스레드-로컬 격리 | `KillMode` :90, `is_kill_active` :277, `get_kill_info` :286, `get_kill_mode` :303, `should_block_entry` :314, `should_block_exit` :336, `protective_exit_carveout_enabled` :341, `format_kill_status` :356, `set_kill` :373, `reset_kill` :393, `reset_kill_if_reason` :397, `prune_freq_kill` :433, `check_freq_kill` :493, `KillSwitch`(in-memory shim) :553, `isolated_state_paths` :59, 모듈전역 `_KILL_PATH`/`_FREQ_PATH` :37-38 |
| `engine/risk/risk/liquidation_gate.py` | 215 | P1 청산버퍼 하드게이트(순수함수, Binance 격리마진 닫힌형 :7-12) | `estimate_isolated_liquidation_price` :25, `check_sl_liquidation_buffer` :70, `leg2_rearm_revalidation_enabled` :147(F9-b 플래그), `check_blended_addon_liquidation_buffer` :157(F9-a/b 공용 SSOT) |
| `engine/risk/risk/correlation_guard.py` | 213 | B7 고상관 동방향 진입 차단(정적 매트릭스 :33-67 + 동적 rolling 우선 :117-125) | `is_correlation_guard_enabled` :79, `get_block_threshold` :84, `get_correlation` :97, `is_correlated_entry_blocked` :129 |
| `engine/risk/risk/rolling_correlation.py` | 182 | IMP-068 30일 rolling Pearson ρ 캐시(프로세스 전역, TTL 1h) | `is_dynamic_enabled` :38, `update_closes` :74, `compute_correlation` :132, `clear` :167 |
| `engine/risk/risk/duplicate_position_guard.py` | 109 | 동일 심볼 미청산 포지션 중복 진입 차단(evaluate_order 밖 — executor 상류에서 호출) | `is_duplicate_guard_enabled` :26, `is_duplicate_entry` :84 |
| `engine/risk/risk/drawdown_damper.py` | 152 | IMP-066 연속손실 사이즈 감쇠 스케줄 + P3-⑤ equity DD taper(둘은 소비부 min 결합 :87-89) | `get_size_multiplier` :68, `get_dd_factor` :119, `dd_taper_enabled` :93, `DEFAULT_SCHEDULE` :28 |
| `engine/risk/risk/live_drawdown_monitor.py` | 328 | IMP-C2 equity peak 추적 → DD10% 경고/15% `set_kill(entry_only)` 콜백. peak 디스크 영속+sanity 가드 | `LiveDrawdownMonitor` :124(`record_equity` :196, `current_dd_pct` :258), `DrawdownState` :108, `register_active_monitor` :299, `get_current_dd_pct` :306, `is_enabled` :58, `get_kill_threshold` :90 |
| `engine/risk/risk/regime_limits.py` | 143 | D8 regime risk-OFF 한도 tighten-only(loosen 4중 게이트로 구조 봉쇄 :6-8) | `resolve_concurrent_cap`, `resolve_single_symbol_pct`, `dynamic_limits_enabled` :40 |
| `engine/risk/risk/direction_block.py` | 53 | 방향성 차단 vs 비방향 안전차단 SSOT(reversal bear-bypass 는 ①만 면제, ② 절대 면제 금지) | `has_safety_block` :20, `is_directional_block_long` :45 |
| `engine/risk/risk/entry_danger_guard.py` | 63 | WS 스캘프 급성-위험(STAND_DOWN/session BLOCKED) 진입 차단 | `is_ws_scalp_event_guard_enabled` :31, `entry_danger_block_reason` :41 |
| `engine/risk/risk/event_position_reducer.py` | 258 | IMP-049 FOMC/CPI 전 포지션 축소 *결정*(실행은 P7 IoC 역전으로 execute 층 주입) | `EventPositionReducer`, `ReduceResult` |
| `engine/risk/risk/news_sentiment_gate.py` | 339 | 재난-안전 전용 뉴스 게이트(hack/delist/halt만, enable 토글 없음 :18) | `classify_headline`, `should_block_entry`, `register_event`, `ingest_social_events`, `get_default_gate` |
| `engine/risk/risk/regime_engine_gate.py` | 146 | AB-0031 엔진분류×ADX×vol_state 부적합 진입 억제(순수 판정) | `evaluate_regime_fit`, `RegimeFitDecision`, `regime_engine_gate_enabled`, `_TREND_ENGINES`/`_MR_ENGINES` :36-50 |
| `engine/risk/risk/vol_target_sizing.py` | 120 | D5 vol_state 이산 리스크예산 배수(downside-only live, clamp [0.40,1.25] :47) | `vol_target_sizing_enabled` :50, factor resolve 계열 |
| `engine/risk/risk/adaptive_grade.py` | 76 | ⚠️ **DEAD 자기선언** :3-6 — runtime 소비자 0(shim+테스트만). "Stage-2 재평가 or 제거 대상" | `compute_grade_cutoff` :25, `is_grade_allowed` :72, `GRADE_ORDER` :22 |

**이미 이주 완료분(재이주 금지 — 소비자로만 취급):**
- `kelly_sizing` → `trade/entry/kelly_sizing.py`(Wave 3 E1/E6 재설계 — CLAUDE.md 모듈표·`flow_V2/04_entry/result.md`).
- `seq_quality` → `trade/entry/seq_quality.py`(구 `engine/risk/risk/seq_quality.py` 본체 소멸 — CLAUDE.md 모듈표).
- `fee_edge_gate` → **삭제됨**(EV 축 `trade/entry/entry_quality_score.cost_r` 로 흡수 — `tests/test_fee_edge_gate.py:3` 주석 실측).
- Wave 1 levels 이주분 재확인: `stop_floor*.py`/`tp_policy*.py` 독립 파일 = **glob 0건**(전수 glob). 로직 흡수처 = `trade/levels/stops.py`(stop_floor)·`trade/levels/targets.py`(tp_policy)·`trade/levels/basis.py`(sl_basis 'floor' 스탬퍼) — grep `stop_floor|tp_policy` 히트가 trade/levels 3파일+tests(`test_stop_floor.py`·`test_tp_policy.py`)에만 존재.
- `threshold_resolver` → `trade/entry/threshold_resolver.py`(risk_engine 이 lazy 소비 :437·:467 — 하향 의존이라 이주 후 정방향).

## §2. 안전코어 판정표 ([A] byte-identical 필수 / [B] byte-identical 이주 + 후속 판정 여지)

flow_V2/README §이행 도리: "안전코어 = kill_switch(fail-CLOSED/OPEN 비대칭)·broker mainnet 3중 게이트·`evaluate_order` 단일 초크포인트·SL no-retreat ratchet 은 byte-identical 이주만". W5 05_risk 성격 자체가 "[틀·안전코어] byte-identical" 이므로 **전 파일 판정 로직 diff 0**이 기본이고, 아래 [B] 표기는 "이주 후 별도 슬라이스에서 개선/제거 판정 가능"의 뜻이다.

| 파일 | 판정 | 근거 1줄 (백서 05 조항) |
|---|---|---|
| kill_switch.py | **[A] 안전코어** | §1-4 fail-CLOSED(진입)/fail-OPEN(청산) 비대칭 + IMP-291 TOCTOU 락 + 배치A 병합 의미론 — README 명시 코어 |
| risk_engine.py | **[A] 안전코어** | §1-0 "모든 자동 진입이 통과해야 하는 단일 chokepoint"(evaluate_order) + §1-3 reduce_only 면제 체계 |
| liquidation_gate.py | **[A] 안전코어(chokepoint 위임 헬퍼)** | §1-5 C12/C13 하드게이트 — evaluate_order 가 직접 dispatch(risk_engine.py:20 import)·fail-closed 방어겹 3종은 계약 일부 |
| duplicate_position_guard.py | **[A에 준함]** | §1-6 중복 차단(정책 계열) — 단 호출부는 executor 상류(trade/entry/executor.py:45)지 evaluate_order 아님(백서 §1-6 정정 조항과 일치 실측) |
| correlation_guard.py + rolling_correlation.py | **[A에 준함]** | §1-2 B7 진입 차단 게이트(evaluate_order :466 lazy 소비) — 차단 방향 로직·미등록=무차단 계약 보존 |
| live_drawdown_monitor.py | **[A에 준함]** | §1-8 "계정 DD kill 의 chokepoint" — set_kill 을 세우는 경로 + peak sanity 가드(허위 kill 방지) |
| drawdown_damper.py | [B] | §1-7 사이징 감쇠(항상 ≤1.0) — 안전 방향 단조성 보존 필수, 로직은 순수 |
| regime_limits.py | [B] | §1-2 D8 tighten-only 지배 불변식(:6-8) 보존 필수 |
| direction_block.py | [B] | 비방향 안전블록 절대 면제 금지 SSOT — reversal 3엔진이 직접 소비(전략 게이트 성격, 05 vs 03 소속 재판정 여지) |
| entry_danger_guard.py | [B] | WS 경로 급성위험 차단 — default ON 안전 게이트 |
| event_position_reducer.py | [B] | 이벤트 선제 축소 *결정*층 — P7 의존역전 계약(risk→execution import 0) 테스트로 고정 |
| news_sentiment_gate.py | [B] | 재난-안전 게이트(kill_switch 동급 서술이나 README 코어 목록 밖) + classify_headline 은 뉴스분류 SSOT 겸직(observe 소비) |
| regime_engine_gate.py | [B] | 품질 게이트(fail-open, 차단 실행은 caller) — 방향 미사용 |
| vol_target_sizing.py | [B] | 사이징 배수(downside-only) — clamp·size-up 옵트인 구조 보존 |
| adaptive_grade.py | [B — **via-negativa 1순위**] | DEAD 자기선언(:3-6, 소비자 = decide shim + 테스트 2파일뿐) — 이주 대신 삭제 판정 후보(판정은 plan.md) |

## §3. 소비자 지도 (import 사이트 전수 — 워킹트리 grep 실측)

### 3-1. kill_switch (최다 소비 — 비테스트 14파일/21사이트, 테스트 11파일)

비테스트:
| 소비자 | 라인 | 소비 심볼 |
|---|---|---|
| `engine/risk/risk/risk_engine.py` | :13 | KillSwitch·should_block_entry/exit·carveout·format (intra-package — 이주 시 동반 개서) |
| `bot.py` | :769 | set_kill(live_dd kill 콜백) |
| `bot_app/scan.py` | :99, :157 | prune_freq_kill·should_block_entry |
| `bot_app/loops.py` | :458, :632, :949, :1062, :1831 | should_block_entry×3·prune_freq_kill·is_kill_active+get_kill_info |
| `bot_app/status.py` | :121 | is_kill_active·format_kill_status |
| `bot_app/commands_leaf.py` | :257, :266, :272 | set_kill·is_kill_active·format·reset_kill (/kill·/killall·/killoff) |
| `engine/execute/execution/paper_broker.py` | :566 | should_block_entry(resting fill 보류 — 정책3 동일 조건) |
| `engine/execute/execution/event_reduce_executor.py` | :76 | should_block_exit |
| `engine/observe/scanner/stablecoin_monitor.py` | :155 | set_kill(depeg auto_trigger) |
| `engine/observe/scanner/exchange_incident_monitor.py` | :297, :332 | set_kill / get_kill_info·is_kill_active·reset_kill_if_reason(IMP-291 auto-recover) |
| `engine/learn/ai_native/action_executor.py` | :287 | (kill 차단 확인) |
| `engine/infra/backtest/simulator.py` | :83 | **모듈 자체 import**(`isolated_state_paths` 사용 :280) |
| `trade/manage/position_monitor.py` | :42 | should_block_exit·protective_exit_carveout_enabled (**모듈-레벨 import** — 이미 이주된 trade/ 가 상향 참조) |
| `trade/strategy/scenario/pipeline.py` | :372 | check_freq_kill |

테스트: `tests/conftest.py:7`(+autouse `_isolate_kill_switch` :10-21), `test_kill_switch.py:13-14`, `test_imp361_365_risk_hardening.py:17-18`, `test_f3_all_block_protective_sl.py:14-15`, `test_backtest_ev_risk_gate.py:148·169`, `test_position_monitor.py:15`, `test_safety_monitors.py:12·307·348·360`, `test_command_smoke_2026_05_18.py:78`, `test_imp_a1_fast_path_runner.py:651`, `test_risk_engine.py:3`(KillSwitch shim), `test_paper_resting_limit.py:178`(**문자열 monkeypatch** `"engine.risk.risk.kill_switch.should_block_entry"`).

### 3-2. risk_engine (비테스트 8파일)
`trade/entry/executor.py:56`(import; evaluate_order 호출 :979 · compute_used_margin/pending_resting_margin 사이징 소비 :60-61·:2425-2427) · `engine/execute/execution/risk_submit.py:12`(evaluate_order :94 — 관리 루프 불타기/승격 재통과 경로) · `engine/execute/execution/tier1_dispatcher.py:32`(RiskContext) · `bot_app/scan.py:191·910` · `bot_app/scan_helpers.py:584` · `bot.py:361`(생성+enable_persistence :448) · `main.py:23`(+enable_persistence :195) · `engine/infra/backtest/simulator.py:64`. 테스트 = ~37파일(§6-1).

### 3-3. 나머지 모듈
| 모듈 | 비테스트 소비자 |
|---|---|
| liquidation_gate | risk_engine:20 · `engine/execute/execution/paper_broker.py:42`(F9-b) · `bot_app/loops.py:1183` · `trade/levels/sources/liquidation.py:26`(SSOT 재사용 명시 :6) |
| correlation_guard | risk_engine:466(lazy) |
| rolling_correlation | correlation_guard:119(lazy) · `bot_app/scan.py:392`(update_closes push) |
| duplicate_position_guard | `trade/entry/executor.py:45` |
| drawdown_damper | `trade/entry/executor.py:2172·2177` |
| live_drawdown_monitor | `bot.py:741-794`(스레드+콜백+register) · `trade/entry/executor.py:2178`(get_current_dd_pct) · conftest.py:50 |
| direction_block | `engine/decide/signal/direction_block.py:5`(**re-export shim**) · `trade/strategy/engines/wyckoff_spring_signal.py:98` · `support_dip_long_signal.py:139` · `liquidation_recover.py:107` |
| entry_danger_guard | `bot_app/loops.py:441·618` |
| event_position_reducer | `engine/execute/execution/event_reduce_executor.py:14·36` · `bot_app/loops.py:1717` |
| news_sentiment_gate | `bot_app/scan_helpers.py:361·434` · `engine/observe/scanner/news_classifier.py:22` · `news_force_refresh.py:191` |
| regime_engine_gate | `trade/entry/executor.py:1519` · `engine/decide/signal/regime_engine_gate.py:5`(shim) |
| vol_target_sizing | `trade/entry/executor.py:2186` |
| adaptive_grade | `engine/decide/signal/adaptive_grade.py:5`(shim)뿐 — runtime 소비 0 |
| regime_limits | risk_engine:30(try-import, 실패 시 identity 폴백 :34-39) |

**경로(Settings)만 소비 — 모듈 이주 무영향:** `scripts/ops/cryptobot_healthcheck.py:66` · `trade/learn/critical_data_backup.py:42-43` · `trade/learn/daily_self_review.py:59` (kill_switch_path/freq_kill_path). 상태파일 경로 SSOT = `config/settings.py:175-180`(kill_switch/freq_kill/risk_state/live_dd_peak — 전부 `rt_state_dir` 하위, 이주와 무관하게 불변).

## §4. 실사고 봉합 자국 전수 (유실 금지 목록)

### kill_switch.py
| 자국 | file:line | 요지 |
|---|---|---|
| 경로 SSOT | :34-38 | dirname×3 깊이 하드코딩이 engine/data/ 오기록한 사고(2026-06-21 ×4 수정) → Settings.<X>_path 수렴. **str 유지 = conftest str(tmp) patch 전제** |
| **W4 L-F(커밋 5528736)** 스레드-로컬 경로 격리 | :40-84 | 구 전역 스왑 → 라이브 스레드 blind window(latent S2). `isolated_state_paths` = 요청 스레드만 override, 미설정 스레드 byte-identical. **불변식(:64-67): 백테/연구 스레드 전용·run 내 스레드 스폰 금지**(override 비상속 → 실경로 write 누수) |
| **W4 배치A(커밋 928c0a9)** freq 인메모리 thread-local | :105-144 | L-F 가 경로만 격리 → `_TRADE_FREQ`/`_FREQ_LOADED` 전역 공유로 백테 시뮬 체결이 라이브 freq-kill 카운트 오염(+_FREQ_LOADED 고착 blind 변종) → `_FREQ_STATE` thread-local resolver. 판정 함수 diff 0 |
| IMP-291 TOCTOU | :146-149(_KILL_LOCK RLock) + :397-426(reset_kill_if_reason) | auto-recover read→check→reset 원자화 — fresh kill 보호. `match_prefix=True` 확장(배치A) = freq disarm 도 동일 원자 경로 |
| **배치A S1 ks-freq-disarm-races(a)** | :447-463(prune) + :517-530(check_freq_kill 내) | 무락 get_kill_info→set_kill(False) → `_KILL_LOCK` 하 원자 prefix compare-and-clear. lock 순서 = _FREQ_LOCK→_KILL_LOCK(역순 경로 없음 :456) |
| **배치A S1 (b) freq-kill 병합 의미론** | :466-490(_apply_freq_kill) | 구 set_kill 무조건 덮어쓰기 → all_block 강등·reason 세탁·30분 자동소멸 변질 체인 차단. 기존 active 킬 있으면 신규 freq 킬 안 세움 |
| IMP-361 [S0] fail-CLOSED | :244-253(_kill_fail_closed_enabled) + :256-274(_load_kill_data missing↔corrupt 구분) + :314-333 | 파일 존재+파싱실패 → 진입 차단. 청산은 is_kill_active 경유 fail-OPEN(:277-283 주석 명시) |
| F3 보호SL carve-out | :341-353 | ALL_BLOCK 에도 protective SL 만 발화(default ON, =0 blanket 롤백) |
| atomic write SSOT | :30, :184, :387 | atomic_write_json(R1-4) — set_kill/freq persist 원자성 |

### risk_engine.py
| 자국 | file:line | 요지 |
|---|---|---|
| IMP-365 [S1] 손실상태 영속 | :173-184, :186-237 | daily_pnl/연속손실 risk_state.json 영속·venue 불일치 carry 방지(:215)·KST 기준(Codex F2 :219·:274) |
| Codex G1/H1 corrupt fail-closed + self-healing | :208-213, :231-237, :300-311, :380-383 | 손상 → `_risk_state_corrupt` 진입차단(B1), save 실패도 corrupt 유지 — valid 재기록 성공 시에만 해제 |
| Codex F3 RMW 직렬화 + process-unique tmp | :178-180(_state_lock), :253-257 | 동시 close lost-update·tmp race 차단 |
| rollover gap lazy 리셋 | :263-280, :390-391 | 자정 후 무체결 flat 데드락(전일 한도 영구 차단) 봉합 — 읽기 경로에서도 KST 일경계 리셋 |
| NaN pnl 무시 | :284-289 | NaN 1건이 누산기 영구 NaN 화(브레이크 침묵 무력화) 차단 |
| Codex F1/G2 worst-case 병합 | :384-395 | caller context 누락/stale 에도 내부 SSOT 와 min/max 병합 — loss gate 우회 차단 |
| IMP-362/363 reduce_only 면제 | :345-353(symbol), :359-366(equity) | 포지션 갇힘 방지 — 비방향 안전 사유만 면제 |
| deep-review 2차 NaN class | :367-376(equity/qty), :724-727·:814-817(mark), :758-760·:847-849(SL) | NaN 이 모든 캡 비교를 False 로 관통하던 구멍 — qty finite 는 **무조건**(면제 없음) |
| F3 carve-out 소비 | :335-344 | protective_sl_exit 표식 reduce_only 만 ALL_BLOCK 통과 |
| IMP-050/IMP-364 heat fail-closed | :491-547 | side-aware 보수 mark 결합(long max/short min :510-518)·mark 불명 → 차단(:522-527)·SL None → 기여 0(:528-530) |
| 증거금 예산(2026-07-10 count캡 폐기 대체) | :549-575 + settings.py:302·:310 | compute_used_margin SSOT 공유(executor size-down :2425 와 이원화 방지) |
| **R-2(커밋 9131d33) resting 예약 + F1 자기-이중계상 제거** | :79-153(pending_resting_margin, exclude_coid :100-105) + :558-564 | resting leg2/maker 증거금 예약 가산(보수 방향만)·평가 주문 자신 coid 제외 |
| IMP-308 S1-2 절대 notional 캡 | :630-666 | add-on/직접 submit 우회 봉합 — enum 혼동 금지 주석(:653-654 OrderSide↔PositionSide 직접 비교 금지) |
| F9-a blended add-on 청산버퍼 | :668-706, :795-796, :884-885 | 평단 이동으로 청산가가 SL 안쪽 당겨지는 add-on 차단(보수 min-판정) |
| D8 tighten-only 폴백 | :28-40 | import 실패 → identity(정적값) — 게이트 자체가 죽어도 완화 방향 없음 |
| 가드 내부 예외 명시 기록 | :458-459, :485-489 | tier_cap/correlation_guard 내부 실패를 silent 아닌 reasons 로 기록 |
| one-way mode 차단 | :582-588, :595-601 | 같은 심볼 반대방향 진입 차단(§c 헷지 보류와 정합) |
| funnel 계측 fail-soft | :606-622 | 전수 사유 누적 계측 — 텔레메트리 실패 절대 무영향(except pass :621) |
| IMP-039 symbol_risk_multiplier | :765-771, :853-860 | 심볼별 risk cap 배수 |

### liquidation_gate.py
P1 공식 1차출처 재현검증 :7-12 · long 1x=None/short 1x 실존 :35-36·:50-61 · fail-closed 방어겹 3종(non_finite_stop_loss :99-101 상류와 이중 / non_finite_params :102-106 validate 비경유 주입 방어 / computation_failed :141-142) · **미적용(None) vs fail-closed 경계의 명문화** :88-93 · F9-b 플래그 :147-154 · blended 보수 SL 선택(long min/short max) :180·:208 · fail-open 사유 명시(:181-183 오차단 방지 — 확실한 위반에만 차단).

### 기타
- live_drawdown_monitor: peak 디스크 영속(:33-55) + **stale peak sanity 가드**(:98-105, :168-184 — demo 잔고 리셋과 stale peak 충돌 → 기동 직후 허위 entry_only kill 방지, lead 판정 2026-07-07) + dd_pct **fraction 단위 계약**(:112-117, :261-263 — ×100 오독 경고) + 콜백 lock 밖 실행(:228-231 deadlock 회피) + active-monitor registry 브리지(:291-315).
- drawdown_damper: streak×dd_taper **min 결합**(:87-89 곱 금지 = 이중감쇠 방지, lead 판정) · 항상 ≤1.0.
- regime_limits: loosen 4중 게이트 + 과타이트닝 바닥(:27-30) + garbage→neutral(:52-56 — 버그값으로 unrequested 타이트닝 방지).
- vol_target_sizing: inverse-ATR 이중계산 회피(step function :5-10) · size-up default OFF(Q1 우회 무력화 :58-66).
- conftest 위생 자국: `_isolate_kill_switch`(:10-21) · `_isolate_maker_order_registry`(:24-40 — pending_resting_margin 이 라이브 resting 을 흡수하는 비결정성 차단) · `_isolate_live_dd_active_monitor`(:43-52 — stale monitor dd 오염 차단).

### 백서 05 라인앵커 정오표(스냅샷 drift — R-2/L-F/배치A 삽입으로 하향 이동)
| 백서 앵커 | 실측(워킹트리) |
|---|---|
| evaluate_order `:249-538` | **:326-623** |
| `allowed = not reasons :520` | :605 |
| _check_abs_notional_cap `:545` | :630 |
| _evaluate_entry `:623` / _evaluate_short_entry `:713` | :708 / :798 |
| exit evaluators `:802/:818` | :887 / :903 |
| kill_switch KillMode `:42` | :90 |
| should_block_entry `:220` / exit `:242` / carveout `:247` | :314 / :336 / :341 |
| set_kill `:279` / reset_kill_if_reason `:303` / prune `:325` / check_freq_kill `:355` | :373 / :397 / :433 / :493 |
| executor 호출 `executor.py:1016/1034` | `trade/entry/executor.py:979/:997`(Wave 3 이주 반영) |

## §5. kill_switch 이주 특수성 — 깨질 참조 총량

1. **`_KILL_PATH`/`_FREQ_PATH` 모듈전역 monkeypatch(속성 patch — 모듈 경로 바뀌면 import 문만 고치면 됨):**
   `tests/conftest.py:19-21`(autouse, +`_FREQ_LOADED`) · `test_kill_switch.py:34-39` · `test_imp361_365_risk_hardening.py:24` · `test_f3_all_block_protective_sl.py:24` · `test_position_monitor.py:871` · `test_backtest_ev_risk_gate.py:169-170`(+docstring :9·:146).
2. **문자열 경로 monkeypatch(도구가 못 잡는 hard 문자열):** `tests/test_paper_resting_limit.py:178` — `monkeypatch.setattr("engine.risk.risk.kill_switch.should_block_entry", ...)`.
3. **importlib 문자열:** `tests/test_p3_thesis_risk_contract.py:29·31·33` — `importlib.import_module("engine.risk.risk.{direction_block,regime_engine_gate,adaptive_grade}")`.
4. **소스텍스트/경로 핀(파일을 문자열로 읽는 계약 테스트 — 이주 시 반드시 동반 갱신):**
   - `tests/test_p7_event_reduce_inversion_contract.py:18`(AST parse 경로 `engine/risk/risk/event_position_reducer.py`) + `:32`(리터럴 `"from engine.risk.risk.event_position_reducer import ReduceResult"` in src).
   - `tests/test_exit_reason_taxonomy_pin.py:35`(경로 문자열 `"engine/risk/risk/event_position_reducer.py"`).
5. **`isolated_state_paths` 소비자:** `engine/infra/backtest/simulator.py:83(import)·:280-284(사용)` 단 1곳 + pin 테스트 `test_kill_switch.py:376-395`. 스레드-로컬 계약(:64-67 — 라이브 스레드 진입 금지·run 내 스레드 스폰 금지)은 이주 후에도 주석째 보존.
6. **grep `engine.risk.risk.kill_switch` 전수:** 비테스트 14파일/21사이트 + 테스트 11파일(§3-1 표) = **깨질 참조 총량 ≈ 25파일**. conftest 의 str-경로 전제(:36-37 주석 "str 유지: conftest 가 str(tmp) 로 patch")도 보존.
7. `format_kill_status`/`get_kill_info` 는 텔레그램 명령·status 표면(commands_leaf·status.py)까지 닿음 — 이주 시 봇 재기동 필요(런타임 참조).

## §6. 테스트 지도 + 이주 순서 제약

### 6-1. 테스트 지도(engine.risk 참조 테스트 ≈ 45파일)
- **kill_switch 전용:** `test_kill_switch.py`(26 tests — 배치A pin 5종 :274-395 포함: freq disarm 원자성×2·병합×2·격리 스레드 무접촉×1) · `test_imp361_365_risk_hardening.py`(fail-closed·영속·venue) · `test_f3_all_block_protective_sl.py` · `test_backtest_ev_risk_gate.py`(백테 kill 미간섭 pin) · `test_safety_monitors.py`(incident/depeg→set_kill·auto-recover).
- **risk_engine 직접:** `test_risk_engine.py`(게이트 전수) · `test_risk_rollover_gap.py` · `test_total_margin_budget.py` · `test_resting_margin_reservation.py`(R-2/F1) · `test_abs_notional_cap.py` · `test_cap_binding_pin.py` · `test_multi_symbol_position_risk.py`(B7+RiskEngine) · `test_r4_5_symbol_risk_mult_sizing.py` · `test_imp372_entry_reprice.py` · `test_imp357_low_vol_entry_gate.py` · `test_style_ssot_p2.py` · `test_seq_health_candle_derive.py:131` · `test_stop_floor.py:223` · `test_fee_edge_gate.py:146` · `test_gate_policy.py:170` · `test_ladder_execute/plan` · `test_maker_order_registry.py:233` · `test_maker_shadow.py:237` · `test_mixing_consumer.py` · executor 계열(test_executor·entry_pipeline·exit_integration·event_size_multiplier) · LLM 계열(test_llm_executor_integration·llm_exit_sanity_integration·imp203_action_executor·imp290_fill_grace) · `test_tier1_dispatcher.py` · `test_hybrid_divergence_monitor.py` · `test_imp064a_signal_attribution.py` · `test_exit_accounting_r41.py:118` · `test_command_smoke_2026_05_18.py`.
- **모듈별 전용:** `test_liquidation_gate.py` · `test_levels_new_sources.py:16` · `test_duplicate_position_guard.py` · `test_imp066_drawdown_damper.py` · `test_imp_c2_live_drawdown_monitor.py` · `test_d8_regime_limits.py` · `test_vol_target_sizing.py` · `test_entry_danger_guard.py`(+test_imp_a1:650) · `test_imp_c3_news_sentiment_gate.py` · `test_news_classifier.py` · `test_imp068_rolling_correlation.py` · `test_event_position_reducer.py` · 계약 핀 3종(`test_p3_thesis_risk_contract` · `test_p7_event_reduce_inversion_contract` · `test_exit_reason_taxonomy_pin`).

### 6-2. risk 가 의존하는 것(이주 순서 상 위험 지점)
| 의존 | 위치 | Wave 5 내 순서 함의 |
|---|---|---|
| `engine.execute.execution.base`(OrderRequest·OrderSide·Position·PositionSide) | risk_engine.py:12 | **08_infra 와 교차** — risk 를 08보다 먼저 이주하면 이 import 는 임시로 engine/ 상향 참조 유지, 08 이주 슬라이스에서 재지향(2회 터치 명시) |
| `engine.execute.execution.maker_order_registry`(lazy) | risk_engine.py:117 | 상동(lazy 라 안전) |
| `engine.execute.execution.blended_avg_rr_gate.blended_avg_entry`(lazy) | liquidation_gate.py:191 | 상동 |
| `engine.decide.signal.score_funnel.record_funnel`(lazy, fail-soft) | risk_engine.py:611 | engine/decide 소멸 계획과 교차 — 목적지 미정, 08/최종 sweep 에서 재지향 |
| `engine.observe.market_context.tier`(lazy) | risk_engine.py:438 | 01_observation Wave 5 와 교차 |
| `engine.observe.analysis.{indicators,technical}` | regime_engine_gate.py:29-30 | 01 과 교차 |
| `engine.observe.analysis.session_risk_schedule`(lazy) | entry_danger_guard.py:37 | 01 과 교차 |
| `engine.infra.common.atomic_io` | kill_switch.py:30·live_drawdown_monitor.py:28 | 08_infra 대상 — 상동 |
| `engine.time_utils` | kill_switch.py:31·risk_engine.py:24 | 최상위 유틸 — 최종 처분 미정 |
| `config.settings.Settings` | kill_switch.py:32·risk_engine.py:11 | 불변(이주 무관) |
| `trade.entry.threshold_resolver`(lazy) | risk_engine.py:437·467 | 이미 trade/ — 이주 후 정방향 |
| intra-package 4건 | risk_engine→kill_switch(:13)·liquidation_gate(:20)·regime_limits(:30)·correlation_guard(:466) + correlation_guard→rolling_correlation(:119) | byte-identical 이주의 유일 허용 개서 |

### 6-3. risk 를 의존하는 미이주 모듈(이주 시 재지향 대상)
- **08_infra 대기:** paper_broker(:42·:566) · risk_submit(:12) · tier1_dispatcher(:32) · event_reduce_executor(:14·:76) · simulator(:64·:83).
- **01_observation 대기:** stablecoin_monitor(:155) · exchange_incident_monitor(:297·:332) · news_classifier(:22) · news_force_refresh(:191).
- **잔류층(bot 계열 — engine 소멸 후에도 존치):** bot.py·main.py·bot_app/{scan,scan_helpers,loops,status,commands_leaf}.
- **engine/decide shim 3종:** direction_block·adaptive_grade·regime_engine_gate(전부 re-export 래퍼 — 재지향이 아니라 **소멸+소비자 직참조 전환** 판정 권고, 소비자 실측: shim 경유 runtime 소비 = adaptive_grade 0건).
- **이미 이주된 trade/ 의 상향 참조(이주로 정방향화):** trade/entry/executor.py(6개 모듈) · trade/manage/position_monitor.py(:42) · trade/strategy/scenario/pipeline.py(:372) · trade/strategy/engines 3파일(direction_block) · trade/levels/sources/liquidation.py(:26).
- engine/learn/ai_native/action_executor.py(:287) — Wave 4 잔류분(engine/learn/ai_native 는 07_learn 이주 범위 밖) 확인 필요.

## 이주 슬라이스 제안 초안 (판정은 plan.md — 여기는 researcher 제안)

- **R5-0 (선행 판정, 코드 0):** ①adaptive_grade = 이주 vs 삭제(via-negativa — DEAD 자기선언·runtime 소비 0 실측) ②engine/decide shim 3종 = 소멸+직참조 전환 ③direction_block/regime_engine_gate 의 최종 소속(risk vs strategy — 이번 Wave 는 trade/risk/ 로 일괄 이주하고 재배치는 후속) ④`engine.execute.execution.base` 상향 참조의 2회-터치 허용 명시.
- **R5-1 (안전코어 4파일 byte-identical):** kill_switch·risk_engine·liquidation_gate·regime_limits(risk_engine try-import 짝) → `trade/risk/`. intra-package import 4건만 개서. 동반: 소비자 25+8파일 재지향, conftest·모듈전역 monkeypatch 6파일, 문자열 monkeypatch 1건(test_paper_resting_limit:178), simulator isolated_state_paths import(:83). 검증 = pytest 전체 + `grep -r "engine.risk.risk" → 0` + kill_switch 판정함수 diff 0(배치A pin 5종 GREEN).
- **R5-2 (가드·모니터 잔여 12파일):** correlation_guard+rolling_correlation(쌍) · duplicate_position_guard · drawdown_damper+live_drawdown_monitor(쌍) · vol_target_sizing · direction_block · entry_danger_guard · event_position_reducer(+**소스텍스트 핀 2파일 갱신**: test_p7:18·:32, test_exit_reason_taxonomy_pin:35) · news_sentiment_gate · regime_engine_gate (+adaptive_grade 판정 집행). 동반: engine/decide shim 3종 처분.
- **R5-3 (마감):** engine/risk/ 빈 트리 삭제 · 백서 05 정오표(§4-끝) 반영 여부 판정 · flow/08_risk 문서 tombstone · 봇 재기동(런타임 kill 참조 갱신).
- **순서 근거:** 코어(R5-1)를 한 슬라이스로 묶는 이유 = risk_engine↔kill_switch↔liquidation_gate 가 모듈-레벨 상호 import(분리 이주 시 이중 거주 발생 — 도리 B 위반). 01/08 과의 교차 의존은 전부 lazy 이거나 base(타입)뿐이라 05 선행 이주 가능.

**잔여 미확인(inspected scope 명시):** ①워킹트리 M 상태(kill_switch.py 등)의 HEAD 대비 diff — Bash 부재로 git diff 미실행(본 문서 = 워킹트리 실측) ②engine/learn/ai_native/action_executor 의 Wave 배정 ③`engine.time_utils`·`score_funnel` 의 최종 목적지 ④.md 문서류(whitepaper·flow)의 경로 문자열 참조는 코드 외라 본 전수에서 제외.
