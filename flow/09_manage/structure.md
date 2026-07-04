---
type: design
status: active
updated: 2026-07-04
component: manage
tags: [crypto, manage, position, pyramid, scale-in, promote, exit, lifecycle, restructure]
---

# 09_manage — 구조도

> 진입 후 보유~청산까지 **포지션 생애주기 관리**(승격·축소·불타기·손절익절 실행). 10-컴포넌트 재편(마스터맵 = `pipeline/tasks/2026-07-04_flow_10component_restructure.md`)의 09번. 이 파일 = 이 컴포넌트의 최종 형태 권위(plan=계획, research=근거). 상세 = plan.md·research.md 로 distill.

## 1. 역할 (답하는 유일 질문)
"이 오픈 포지션을 지금 어떻게 관리하는가(키울까·줄일까·컷할까·이익 확보할까)?" — 진입≠관리 유연 전환. `position_monitor.check_and_act` 가 매 틱 엄격 우선순위로 출구/관리 액션 판정. **출구·추가 = 항상 reduce_only(청산) 또는 risk_gate 경유(증액), 직접 broker 금지. SL = no-retreat ratchet(절대 안 넓힘).** 관리가 평범한 진입을 수익전환하는 알파엔진("포지션 관리의 神").

## 2. 입출력 계약
- 입력: 오픈 `Position`(trade_style·structural_*·scenario_type carry·MFE/MAE) + 심볼 상태(mark·closed-bar·CVD·rvol). 상류 = 07_entry(진입 시 populate) · 02_observe_symbol(틱).
- 출력: 관리 액션 — CUT(테제 무효화) / SCALE-IN(계획 평단) / 불타기(pyramid) / 승격(SCALP→SWING) / 축소 / TP·SL·트레일·BE. 증액 액션은 08_risk 재통과, 청산은 reduce_only.
- 생산자→소비자:
  - `position_monitor.check_and_act()`(engine/manage/manage/position_monitor.py, 1904줄) = 출구머신 SSOT. 청산/추매 전부 `submit_order_with_risk_gate`(position_monitor.py:1420/1715/1838) 경유.
  - LLM 동적관리: `orchestrator`→sanitize→`action_executor`(engine/learn/ai_native/) 가 관리액션을 risk-gate 경유 실행.

## 3. 결정 기준 (출구 우선순위 — check_and_act)
1. MAX_LOSS_R backstop(절대 −2.5R, protective_sl=True) — should_block_exit 위.
2. ALL_BLOCK protective SL carve-out(SL-breach) — 파산선 사수.
3. triple-barrier/adaptive 타임스톱 · vol_state max-hold.
4. TP 하향(tp_downward, observe default, SL geometry 가드) · would_manage_route(observe).
5. SL hit(HARD/TRAIL/BE) → _close_full.
6. dynamic TP2 reanchor · TP2 · TIME_STOP.
7. TP1 partial(SL→BE atomic).
8. SCALP→SWING 승격 · 불타기 · Chandelier 트레일.
- **핵심 결정 규율(대표님)**: 불타기=**되돌림 트리거**(1% 이익방향 아님) · 승격 손절=익절분 방어+구조(본절 당김 아님) · 축소=즉시 · 단타↔스윙 양방향 전환.

## 4. 하위 모듈 (최종 형태)
- 출구머신 — position_monitor(check_and_act + _close_full + ghost-drop 회계)
- SL/트레일/BE — chandelier_stop · breakeven_r · stop_tighten_guard · style_manager(SCALP→SWING 승격)
- TP — dynamic_tp_reanchor · tp_downward · partial_exit · pre_tp_profit_trail · pre_tp_giveback · pre_tp_trail_defer
- 타임/배리어 — triple_barrier · adaptive_time_stop
- 분류·라우팅·입양 — persona_classifier · exit_route_prior · pyramiding_engine(불타기) · reverse_exit · position_adopter
- 상태 — position_state[걸침 execute 거주]
- LLM 동적관리 — action_executor · orchestrator [걸침 10_learn ai_native 거주, 관리액션 부분]

## 5. 현재 구현 파일 매핑 (조사 근거 = engine 59 귀속)
| 파일 | 역할 | 태그 |
|---|---|---|
| `engine/manage/manage/position_monitor.py` | check_and_act 출구머신(1904줄) + _close_full + ghost-drop 회계 | ★ |
| `engine/manage/manage/style_manager.py` | SCALP→SWING 승격(SL 넓힘 lock 거부) | ★ 승격 성적표 latent |
| `engine/manage/manage/pyramiding_engine.py` | 불타기(anti-martingale Σrisk heat 캡) | ★ evaluate_addon |
| `engine/manage/manage/chandelier_stop.py` | ATR×mult 트레일(set_stop_loss ratchet) | |
| `engine/manage/manage/breakeven_r.py` | R-multiple BE 이동(fee-aware) | |
| `engine/manage/manage/stop_tighten_guard.py` | 조기 SL 타이트닝 게이트 | |
| `engine/manage/manage/tp_downward.py` | EXHAUSTION TP 하향(SL geometry 가드) | default observe |
| `engine/manage/manage/dynamic_tp_reanchor.py` | TP2 바깥 ratchet(BE 확보 후) | |
| `engine/manage/manage/partial_exit.py` | TP1 부분익절(SL→BE atomic) | |
| `engine/manage/manage/pre_tp_profit_trail.py` · `pre_tp_giveback.py` · `pre_tp_trail_defer.py` | pre-TP 트레일/되돌림 | |
| `engine/manage/manage/triple_barrier.py` | 상단/하단/시간 배리어 | |
| `engine/manage/manage/adaptive_time_stop.py` | 엔진별 타임스톱(RUNNER 연장) | |
| `engine/manage/manage/persona_classifier.py` · `exit_route_prior.py` | persona·출구 라우팅 | observe |
| `engine/manage/manage/reverse_exit.py` | 반대신호 청산(reduce_only+gate) | |
| `engine/manage/manage/position_adopter.py` | 거래소 고아 포지션 입양(SL 부여) | |
| `engine/manage/monitor/preset_safety.py` | 전략-건강 STOP 권고모니터 | 권고전용·봇 미배선 |
| `engine/execute/execution/position_state.py` | classify_runner_state 등 상태 | [걸침 09_manage 소속, execute 거주] |
| `engine/learn/ai_native/action_executor.py` | LLM 액션→risk-gate 실행(HEDGE_SMALL·ADD_PARTIAL) | [걸침 10_learn 거주, 관리부분] |
| `engine/learn/ai_native/orchestrator.py` | LLM 제안·stale-price 게이트·news 주입 | [걸침 10_learn 거주] |
| `config/settings.py:215 swing_pyramid_pullback_pct` | 불타기 되돌림 트리거 비율(%) | ⚠️[dead — engine 소비처 0, 개편 대상] |

## 6. 개편 방향
- **불타기 되돌림 트리거(죽은 swing_pyramid_pullback_pct 되살리기).** `config/settings.py:215 swing_pyramid_pullback_pct`(default 0.5%)는 engine 에 소비처 0(grep 확인 = dead). 대표님 규율 = 불타기는 **1% 이익방향이 아니라 되돌림(pullback) 트리거** — 이익 중 되돌림 온 지점에서 추가(평단 개선). `pyramiding_engine.evaluate_addon`(현 수익측 R-트리거·동방향 시그널 재발화)에 되돌림 트리거 배선 + 이 죽은 config 소비. 마틴게일 아님(테제 생존 + Σrisk 캡 + SL 평단상향 no-retreat 유지).
- **2차진입 duplicate guard carve-out.** `duplicate_position_guard.is_duplicate_entry`(engine/risk/risk/, per-symbol any-dir 중복차단)가 계획된 사전-scale-in(enter2 resting leg2)·불타기 add-on 을 차단하지 않도록 carve-out. 단 carve-out 은 *사전계획 leg / anti-martingale add-on 한정*(반응적 물타기 영구금지). 08_risk 소유 파일이므로 계약은 08_risk 와 조율.
- **승격 성적표.** SCALP→SWING 승격 시 style 전환을 **명시 기록**(진입 태그 보존 + 보유 스타일 별도) — §7 latent 봉합. 승격 손절 = 익절분 방어선 + 구조(본절 당김 금지, IMP-359 교훈).
- **⑤ A→A' 라우팅(설계 SSOT 흡수)**: 출구 target=시나리오 구조 target / 출구 SL=구조 무효화선 / 무효화=scenario_type별(retest-fail/지지상실/reclaim-fail). 신규 출구수학 0 = 소비/라우팅 층. S3(TP)·S4(무효화청산)·S5(구조SL) enforce 완료(대표님 GPT+Codex 게이트), 활성=mode 플래그.
- **손실측 규율 scale-in(§b)**: 반응적 물타기 신설이 아니라 사전계획 resting leg2(P2)로만(anti-martingale). 테제 무효화 시 eager leg2-cancel sweep(마틴게일 창 제거).
- **헷지(§c) = 보류**(one-way venue blocker + 진입 우선). HEDGE_SMALL 도 one-way 서 의미 깨짐 — 매매 안정화 후 스타일 업그레이드 때 재고.

## 7. 연결
- 상류: 07_entry(진입 populate) · 02_observe_symbol(틱) · 03_levels(구조 SL/TP 좌표 소비) · 05_scenario(scenario_type·structural_* carry).
- 하류: 08_risk(증액 액션 재통과) · Execution(reduce_only 청산 / add-on 발주) · 10_learn(청산 결과→성적표).
- 되먹임: 10_learn(스타일별·승격 코호트 성적표), LLM 동적관리(ai_native).
- **latent_coupling 주의(PRINCIPLES §3-J)**: **스타일 승격 시 style 전환을 명시 기록하지 않으면 성적표 오염(진입 태그 ≠ 보유 스타일).** `style_manager.py:269`가 `position.trade_style = TradeStyle.SWING` 으로 in-place 덮어쓴다 — 진입 시점 스타일(SCALP)이 소실되면 10_learn 성적표가 "SWING 진입"으로 오귀속(실제는 SCALP 진입→승격). 진입 태그 보존 + 보유 스타일 별도 필드로 by_style·승격 코호트 성적표 무결성 확보(개편 6 승격 성적표). + 08_risk 방향: 불타기/승격 사이즈증가가 risk 재통과(청산가 이동 검증) — 08_risk structure.md §7 참조.
