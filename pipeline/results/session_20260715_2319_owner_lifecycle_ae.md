---
type: session_result
date: 2026-07-15
topic: OWNER_TRADING_LIFECYCLE Phase A~E
status: done
---

# Session — OWNER Trading Lifecycle Phase A~E

## Work goal
`flow_V2/03_strategy_scenario/OWNER_TRADING_LIFECYCLE.md` PHASE A~E 전량 구현 + 알고리즘 정교화 + 봇 재가동.

## Priority Snapshot
- **✅ 완료:** A1~A3, B1~B4, C1, D1~D3, E1~E2 코드 + 테스트 + bot restart
- **⚠️ 잔여(고도화):** 지정가 resting 실배선, 비가격 무효 조건 런타임 확대, 전략ID 전용 builder 화이트리스트 추가 정합
- **➡️ 다음:** paper 관측으로 band fill / exhaustion block / ELC swing 면제 실측

## Changed files
| 파일 | 역할 |
|---|---|
| `trade/manage/early_loss_cut.py` | A1 style-aware min_hold (swing 면제, day 60m) |
| `trade/manage/position_monitor.py` | A1 trade_style 전달 · D playbook journal · D3 pyramid arm |
| `trade/strategy/scenario/exhaustion_gate.py` | **NEW** A2 소진 순방향 chase hard gate |
| `trade/strategy/scenario/entry_band.py` | **NEW** B1 EntryBand · B2 WAIT/FORCE · B3 plan_rr · B4 family 폭 |
| `trade/strategy/scenario/invalidation.py` | **NEW** C1 InvalidationSpec |
| `trade/manage/manage_playbook.py` | **NEW** D1–D2 ManageContext + playbook |
| `trade/strategy/scenario/types.py` | band/invalidation 필드 |
| `trade/strategy/scenario/zone_scenario.py` | assemble band+invalidation |
| `trade/strategy/scenario/queue.py` | B2 band fire · journal 필드 |
| `trade/strategy/scenario/pipeline.py` | A2 enqueue gate |
| `trade/strategy/scenario/observe_schema.py` | E 스키마 키 |
| `trade/learn/attribution.py` | E2 strategy/scenario/band quality |
| `dashboard/templates/index.html` | E1 band·무효·sid 표시 |
| `tests/test_owner_lifecycle_phases.py` | **NEW** A~E 계약 테스트 |
| `OWNER_TRADING_LIFECYCLE.md` | 갭 표 갱신 |

## Summary
오너 매매 생애주기 계약을 코드에 1차 완주 배선.

1. **A1** 스윙 EARLY_LOSS_CUT 비적용, day 60분, scalp 10분 유지
2. **A2** exhaustion + same-dir chase → enqueue block (sweep/MR 반전 허용)
3. **A3** scale_in/enter2 기존 유지 + 대시보드 enter1/2·engine·sid
4. **B** EntryBand + WAIT_BETTER/FORCE_AT_EDGE + family 차등 폭 + worst-case plan_rr 기록
5. **C** InvalidationSpec 객체화·시나리오 부착
6. **D** manage playbook (무효/목표가/불타기 arm) + evaluate_addon 연동
7. **E** dashboard band 표시 + attribution scenario/band quality
8. **봇 재가동** screen `cryptobot` PID 신규, PaperBroker, universe 10심볼, kill_switch inactive

## Tests run and result
```
pytest tests/test_owner_lifecycle_phases.py tests/test_early_loss_cut.py tests/test_observe_schema_a_f1.py → PASS
pytest tests/test_scenario_breakout_retest_a_c2.py tests/test_impulse_scenario.py tests/test_scenario_manage_inherit_a_e1.py → PASS
safety_invariant_check.py (changed paths) → PASS
py_compile → PASS
```

## Bot restart evidence
- screen: `20424.cryptobot`
- mode: PaperBroker (메인넷-가격 paper)
- universe: 10 symbols extended
- kill_switch: active=false
- boot: singleton lock PID=20427, risk state restore OK

## Phase impact
- OWNER lifecycle Track: A~E **implemented (code+tests)**
- PROGRESS 큰 주제: 시나리오 공장 운영 정합 진전 (슬라이스 디테일은 flow_V2)

## Ideas found (applied or next)
| 아이디어 | disposition |
|---|---|
| Family 차등 band half-width (impulse narrow / sweep wide) | Applied now (B4) |
| worst-case plan_rr 기록 | Applied now (B3 observe) |
| Playbook pyramid arm → rebound 완화 | Applied now (D3) |
| 지정가 resting LIMIT 로 band WAIT 체결 | Deferred (entry queue 고도화) |
| 비가격 Invalidation 조건 런타임 | Deferred |
| Kelly × band fill quality 사이징 | Deferred Stage-2 |

## Applied now
- Phase A~E 전량 1차 구현
- 봇 재가동

## Loop 2 (2026-07-15 ~23:23) — 잔여 갭 폐쇄
- **C2** `strategy_builder_map.py` — strategy_id → preferred/allowed builder family, assemble 게이트
- **C3** `leg_reap.py` — invalidation 시 pending leg2 reap 메타 + queue 배선
- **B3** fire `consensus_size_mult` soft: worst plan_rr + band fill quality
- **D1** manage_playbook levels_from_snapshot SSOT 소비
- 테스트 추가 (c2/c3) · pytest PASS · safety PASS
- 봇 재가동 screen `23637.cryptobot` PID 23640 · paper · aggressive

## Deferred to phase
- Resting limit band fill
- Builder whitelist C2 추가 정합
- Stage-2 수치 튜닝

## Blocked items requiring 대표님 decision
- 없음

## Loop 3 (2026-07-15 ~23:26)
- Non-price invalidation (regime_collapse / counter_flip) in queue evaluate
- TTL 70% urgency FORCE while WAIT_BETTER (in-band)
- Dashboard E1: entry_band, invalidation, scenario_id, FORCE in plan/brief
- Playbook: archetype pyramid thresholds + EXTEND_TARGET on strong trend
- plan_rr_at_full_fill_worst on ZoneScenario
- pytest owner lifecycle PASS · safety PASS
- Bot restart screen 26340 cryptobot PID 26343 paper aggressive

## Loop 4 (2026-07-15 ~23:29)
- **Root cause fix**: live queue had entry_band1=None (stale pre-lifecycle records)
- `lifecycle_ensure.py`: backfill band/invalidation/enter2 on enqueue + every evaluate pass
- ownlevel builder now emits band+invalidation
- C3: leg_reap → registry STATUS_CANCEL_REQUESTED for ladder_leg2
- Live queue backfilled 3/3 symbols with band+inv
- Bot restart PID 28508 paper execute=True

## Loop 5 (2026-07-15 ~23:33)
- E2 scenario_id: TradeSignal→OrderRequest→Position (paper+binance_virtual)
- entry_decision_codec APPEND zs_band* / zs_scenario_id; engine_profile emit
- Queue: ADX≥28 urgency 40% TTL; mid-band accelerate; transition band_action journal
- lifecycle tests 26 PASS · safety PASS · bot PID 31787 paper execute=True · queue 3 with band+inv

## Loop 6 (2026-07-15 ~23:35)
- C2: strategy_builder_map 33/33 (unmapped=0)
- NEAR_EDGE_FORCE: band outside but ≤0.35 ATR from worst → ENTER
- armed_limit_price: WAIT arm best; fire prefers better fill
- tests 29 PASS · safety PASS · bot restart

## Loop 7 (2026-07-15 ~23:40)
- **Root fix 0-fill**: fire TP reanchor that deep-EV destroys plan → keep frozen TP
- fire_block: skipped no longer increments persistent abort count
- fire_block cooldown halved (min 5m)
- ETH cooldown cleared
- tests zone_scenario+lifecycle PASS · safety PASS · bot restart

## Loop 8 (2026-07-15 ~23:45)
- SOL already filled earlier (proof path works); 0-fill was reanchor→eqs_poor loop
- reanchor_rejected payload + journal fire_coords_reanchor_rejected
- room_soft_size → fire size *0.85 (still fire)
- thesis: plan_rr_worst>=1.2 soft-pass shallow live deep-EV when room_soft
- replace resets fire_block_count
- cooldown cleared · bot restart

## Loop 9 (2026-07-15 ~23:50) — retest_reclaim band 가속 (정체 근본 봉합)
### Root cause
- SOL/BTC `confirm_mode=retest_reclaim` 은 candle reclaim 만으로 ENTER
- EntryBand WAIT/FORCE/딥유리 로직은 **MR 경로에만** 존재 → 가격이 band 안·best 아래여도 무기한 APPROACH
- 라이브: SOL mark≈77.86 < band.best≈78.13 (딥 유리) 인데 미체결

### Applied
1. **`try_band_leg1_fire` SSOT** (`entry_band.py`) — DEEP_FAVORABLE / urgency / mid / NEAR_EDGE / ROOM_TOO_THIN
2. **`_next_state_retest_reclaim`** — candle 실패 후에도 band 가속 ENTER; scale_in leg2 대기(A3); InvalidationSpec
3. **MR APPROACH** — 동일 helper 로 중복 제거
4. **fire size** — DEEP_FAVORABLE ×1.06 · URGENCY/NEAR_EDGE ×0.92
5. tests: deep_fav / room_thin / retest leg2 wait · lifecycle 34 PASS · safety PASS

### Live proof (재기동 후)
- screen `42527.cryptobot` PID **42530** · paper execute=True · cash≈4936
- **SOLUSDT ENTER_1 `band_action=DEEP_FAVORABLE` filled @78.11** (qty≈31.6, SL 77.14, TP 79.98)
- **UNIUSDT** 유지 (scale-in 평단≈3.625, qty≈681) · manage route breakout_retest
- kill_switch inactive · boot audit OK

### Ideas (100yr AI trader) — this loop
| idea | disposition |
|---|---|
| retest + band hybrid (candle OR deep/force) | **Applied** |
| DEEP_FAVORABLE better-fill + size boost | **Applied** |
| ROOM_TOO_THIN near SL no fire | **Applied** |
| retest path scale_in leg2 wait | **Applied** |
| resting LIMIT true arm when WAIT only | keep using armed_limit + ladder (already works UNI leg2) |
| vol-adaptive half-width Stage-2 | not numeric-tune-now |

## Loop 10 (2026-07-15 ~23:55) — A3 scale_in ladder + playbook 실행
### Root cause
- SOL scalp + `leg_policy=scale_in` 인데 ladder 자격이 day/swing only → **전량 leg1 단발** (A3 위반)
- playbook 이 journal+pyramid arm 만 — TIGHTEN/TRAIL/FULL 미소비

### Applied
1. `is_ladder_eligible(..., leg_policy=)` — scale_in 이면 style 무관 2-leg
2. `build_ladder_plan` — scenario `setup_conditions.enter2` 를 leg2 가격 우선
3. `fire.build_scenario_signal` — enter2 를 setup_conditions 로 carry
4. playbook → `_playbook_tighten/trail/force_trail/full_exit` + SL ratchet · trail defer 해제
5. tests ladder+lifecycle PASS · safety PASS

### Bot restart (evidence)
- screen `46416.cryptobot` PID **46419** · paper · execute=True
- 포지션 2: SOLUSDT + UNIUSDT manage route 정상
- boot audit OK · kill_switch inactive
- ladder smoke: SOL-like scale_in scalp → leg1@78.11 + leg2@77.911 eligible

## Loop 11 (2026-07-15 ~23:58) — ENTER_2 scale-in 실경로
### Root cause
- SOL ENTER_1 + enter2 대기 중인데 MARKET leg2 가 `duplicate_position` 에 막힘 (queue 주석 실확인)
- UNI re-fire leg1 은 정상 차단(이미 포지션)

### Applied
1. `is_intentional_scale_in_add` — 동방향 leg2 허용
2. executor duplicate 가드 carve-out + journal `scale_in_leg2_allowed`
3. fire leg2: `is_leg2` setup + size ≈ w2 (≤0.5)
4. playbook PARTIAL_TP → tp1_ratio 상향 · EXTEND_TARGET → TP 바깥 ratchet
5. tests PASS · safety PASS

### Bot restart (loop11)
- screen `49038.cryptobot` PID **49041** · paper · execute=True
- POS SOL+UNI live manage · kill inactive · boot audit OK

## Loop 12 (2026-07-15 ~23:59) — leg2 근접 + residual LIMIT
### Root cause
- SOL ENTER_1 scale_in · enter2=77.91 · mark≈78.14 · exact touch 만 대기 + scalp 창 30분
- ladder 없이 전량 leg1 시 resting leg2 0

### Applied
1. `_enter2_should_fire` — 0.85·ATR 근접 ENTER_2
2. scale_in leg2 window min **90m**
3. residual `_maybe_submit_residual_scale_in_leg2` after full leg1
4. tests PASS · safety PASS

### Bot restart + live proof (loop12)
- screen `53789.cryptobot` PID **53792** · paper · execute=True
- **SOLUSDT scale-in 실측**: leg2 fire @78.01 filled → ladder leg2 LIMIT @77.911550 resting filled
- 평단≈78.019 qty≈31.67 · SL 77.14 · TP 79.98
- kill inactive · daily_pnl 복원 OK

## Loop 13 (2026-07-16 ~00:05) — ELC 논지 파괴 + leg2 이중 체결
### Root cause
1. SOL scale_in **10분 EARLY_LOSS_CUT** (peak 0.07R) — scalp ELC 가 시나리오 구조 논지 파괴
2. ENTER_2 발주 시 **full ladder(leg1+leg2) 재실행** → market leg2 + ladder 이중

### Applied
1. `should_early_loss_cut(scenario_id, leg_policy)` — scale_in/scenario → **day 60분 바닥**
2. executor: `is_leg2` 신호 → ladder EXECUTE 스킵
3. residual leg2 arm: leg1 only
4. tests PASS · safety PASS

### Bot restart (loop13)
- screen `56335.cryptobot` PID **56338** · paper · execute=True
- SOLUSDT live manage (paper: scenario_id+scale_in 메타 유지)
- ELC scenario 10m predicate → False
- kill inactive

## Loop 14 (2026-07-16 ~00:08) — E1 대시보드 + 공격적 접근/BE
### Applied
1. `build_live_queue_panel` — entry_band·invalidation·plan_rr·sid·band_action export (E1)
2. scale_in scenario BE trigger ≤0.55R (평단 개선 후 이익 잠금)
3. `_approach_k(rec)` — day/swing·plan_rr≥2 더 이른 APPROACH
4. WAIT_BETTER urgency: high plan_rr → 35~55% TTL FORCE
5. tests PASS · safety PASS
