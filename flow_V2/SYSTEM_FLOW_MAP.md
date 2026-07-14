# CRYPTO_PROJECT — 시스템 설계·운영 맵 (SSOT)

> **위치 이전(2026-07-14):** 본 파일 SSOT 경로 = `flow_V2/SYSTEM_FLOW_MAP.md` (구 `flow/SYSTEM_FLOW_MAP.md`).
> 구 `flow/01~10`·`infra` = `flow_V2/_legacy_from_flow/`. 활성 엔진 plan = `flow_V2/01~08`.


> **역할 3겹**: ① 라이브 운영맵(봇이 실제로 어떻게 작동하나) ② **전면 감사 결과**(2026-07-05, /goal-lock 4렌즈 병렬 감사) ③ **최종 목표 아키텍처 + 로드맵**(어디로 가나, 모델 3-티어 분배 포함).
> 작성 = 실코드 직접 검증(0-A, 추측 금지). 코드 바뀌면 해당 절 갱신. 컴포넌트별 상세 = `flow_V2/<NN_*>/` (+ 구본 `flow_V2/_legacy_from_flow/`). 엔진 작업 큐 = `flow_V2/ENGINE_DESIGN_INDEX.md` §8.
> **spine 단일 축 = flow/ 10컴포넌트**(README.md). PHASE_STATUS의 구 5컴포넌트 표는 이 축으로 승계 대상(로드맵 P0-3) — 이원 넘버링은 본판에서 폐기 판정.
> 이전판(2026-06-29)의 stale 서술 3건(grade C=0 차단 · engine_params "죽은 no-op" · EV 개편 미반영)은 실코드 재검증으로 **교정 완료**(Part B-5).

---

## Part A — 런타임 골격 (실측 2026-07-05)

### A-1. 스레드 구조 (bot.py `main()` → bot_app/loops.py, 데몬 12+2종)

| 스레드 | 진입함수 | 주기 | 역할 |
|---|---|---|---|
| scan-loop | `loops.py:845 _scan_loop` | 30s | 진입 탐색 + **scenario watcher fire**(단독) |
| position-monitor | `loops.py:1041 _monitor_loop` | 5s | 보유 포지션 관리(`check_and_act`) |
| reconcile-bg | `loops.py:872` | 90s | positionRisk fast-fetch 재조정 |
| safety-monitor | `loops.py:1553` | 10s tick | 거래소 사고·depeg → kill_switch |
| data-rollup | `loops.py:822` | KST 일경계 | 학습 집계+prune |
| ws-kline-consumer / WS fast-path | `loops.py:321` / `fast_path_runner.py`→`loops.py:571` | 이벤트 | **enqueue-only** (즉시발주 없음) |
| 기타 | heartbeat(1h)·freq-kill-prune(60s)·dashboard(10s)·morning-bias·pending-maker(OFF)·self-evo(OFF)·live-dd(OFF) | — | — |

공유 상태 = `bot_app/state.py` BotState 싱글톤 + 3락(`_state_lock`·`_scan_execution_lock`·`_last_snapshots_lock`). 단일 프로세스 = `bot.py:329` flock 강제.

### A-2. 주문 단일경로 (실증 — 우회/병렬 주문경로 없음)

```
[01·02 Observe]  LiveMarketDataClient → MarketSnapshot + context (REST 30s + WS fast-path)
[03 Levels]      sr_levels/zone_score → SR·피보·swing 좌표 SSOT (1-e 일원화 완료)
[04 Strategy]    전략 레지스트리(config/strategies.py) — 발화귀속 strategy_id·fire_mode E/S/R 태깅
[05 Scenario]    18+ 신호엔진 → build_entry_decision(engine_profile.py:1320)
                 → maybe_enqueue_scenario(pipeline.py:730) → build_zone_scenario(zone_scenario.py:58)
                 → 큐 영속(enqueue_scenario:292 → _save:266 → data/state/scenario_queue.json)
[06 Reactive]    WS 급변 경로 — REST scan 과 동일 build_entry_decision 으로 합류(enqueue-only)
   │ (watcher: scan 스레드 _maybe_scenario_pass — WATCH→APPROACH→ENTER 좌표 도달 시 fire)
[07 Entry]       build_scenario_signal(scenario_fire.py:69) → executor.execute_signal(executor.py:222)
                 → thesis_builder(D2 EV·D3 regime soft·무효화) → classify_grade(단일 score 관문)
                 → 사이징 _compute_combined_mult(8-factor: ev·seq·kelly·damper·grade·lves·confluence·vol)
                 → OrderRequest 조립(executor.py:933 — ⭐seam 급소#1)
[08 RiskGate]    risk_engine.evaluate_order(executor.py:982) — kill·심볼·daily_loss·corr·heat(projected-total)
                 ·concurrent·per-trade cap·청산버퍼·leverage → RiskDecision(reasons 전수 누적 + funnel 계측)
[Broker]         submit_order(executor.py:1000 — 유일 발주 지점) → binance_virtual(testnet)/paper. mainnet raise
[09 Manage]      PositionMonitor.check_and_act(position_monitor.py:241) — TP/SL·thesis 무효화 청산(S4)
                 ·구조 SL backstop(S5)·trail·partial + LLM 제안(action_executor 결정론 가드)
[10 Learn]       trade_logger → reconstruct(net-R SSOT) → attribution·weapon_weights(라이브 적용)·data_rollup
                 (학습·성과분석 venue = **paper 고정** `resolve_learning_venue`, L3-b/T5 — 가짜SL testnet 학습배제)
```

**EV 축 (2026-07 개편)**: enqueue(`zone_scenario.py:355`)와 fire(`thesis_builder.py:246`)가 **동일 `is_negative_ev` SSOT** — RR 하드컷은 EV(승률×RR) 축으로 재표현(656d091·0aa8f3d). 승률 prior shrinkage(`win_prior.py`)는 **enqueue·fire·seq 3점 배선 완료**(P2, 38f543e) — `resolve_entry_p_win`이 engine_health(**학습 venue=paper 고정**, L3-b/T5)에서 shrunk_p_win 주입. ⚠️**추세형 EV 차단은 알고리즘 미완성으로 임시 un-gate**(대표님 판정, `win_prior` env default 만): **추세 스캘핑 보완 완료(2026-07-06 커밋 `ff48618`~`846b010`)** — L1 HTF 정렬 게이트(Scalp1m/Alma/Day5m)·L2 scalp TP resolver SSOT·L3-a MTFConfluence 추세등재·L3-b+T5 학습 venue=paper. **다음=Stage-2 실측(봇 paper 가동)→문헌값(PRIOR_TREND 0.40·k150/70) 복귀=EV 추세 차단 재도입**. 상세=`pipeline/results/session_20260706_*` · 07/10 plan.md.

### A-3. 상태 영속·복구 (재시작 계약)

| 복구됨 (디스크) | 유실 (in-memory) |
|---|---|
| scenario_queue·cooldown·pullback_queue / kill_switch(fail-CLOSED)+freq_kill / risk_state(daily_pnl KST) / position_state 메타 / 포지션(paper=디스크 SSOT·binance_virtual=거래소 reconcile+디스크 메타) / maker registry | `_last_snapshots`(첫 스캔 전 WS enqueue 불가) / 엔진 내부 상태(second_entry stop-out·HTF 쿨다운) / DD peak / event dedup / monitor 글리치 카운터 |

startup=recovery 동일경로(crash-only 성격)는 사실상 구현됨. **✅ 계약 명문화 완료(2026-07-07, P5-3) → 상태별 계약(소유자·영속 위치·복구 규칙·유실 근거)·재무장 계약·uncertain 잔여 = `flow_V2/_legacy_from_flow/infra/state/plan.md §6`**(위 표는 요약, 상세는 위임 — 중복 서술 금지). STOP/TP 재무장 = probe 확정(2026-07-07): 재시작 시 재발주 없음 — 거래소 algo 잔존 의존(PERSISTS_ON_EXCHANGE), 봉합 = boot re-arm(§6.3, GAP-A/B). 갭 = B-2 uncertain(e) 참조.

### A-4. 단계별 현행 갭 (교정판 — 구 G1~G7 승계)

| # | 위치 | 갭 (실코드 검증) | 상태 |
|---|---|---|---|
| G1 | 07 게이트 | ~~score↔cutoff 100% 차단~~ → **P1a 해소**(grade.py:62 scout allow_entry=True, 42 fill 실증). 잔여 = side-neutral 분위수 등급 정밀화 | EV Stage-2 트랙 |
| G2 | 07 사이징 | grade 3-tier 이산 + C=scout 0.25×(차단 아님 — 이전판 "C=0 차단" 서술 폐기). conviction sizing 은 G5 해소 전 OFF 유지 | EV Stage-2 |
| G3 | 09 관리알파 | 불타기=배선완료·플래그 OFF / 물타기(손실측 scale-in)=미구현 / HEDGE=보류([[project_hedge_deferred_oneway_blocker]]) | 기존 트랙 |
| G4 | 05 enqueue | ~~RR 하드컷~~ → EV 축 통일 완료. blended-RR 라이브 소비·ladder 플래그 통합 잔여 | EV Stage-2 |
| G5 | 01 증거품질 | conviction AUC≈0.49 — fill cohort 축적 후 재측정(G1 하류) | Stage-2(데이터) |
| G6 | 10 학습 | ~~engine_params 죽은 no-op~~ → **교정**: threshold_resolver R10-4 가 `engine_params_store.get_override` 실소비(env/전략 override 부재 시). 잔여 = by_strategy rollup 부재(S5) | P3 |
| G7 | 02 공급원 | WS 라이브·clients 구축됨. 잔여 = orderbook-wall family·GEX 소규모 + **rate governor 부재**(신규 발견 F6) | P5 |

---

## Part B — 전면 감사 결과 (2026-07-05, /goal-lock 4렌즈 병렬)

> 렌즈: ①문서층 전수 감사 ②engine 실구현 구조 감사 ③적대 아키텍처 검증(REFUTE) ④외부 SOTA 자료조사(다출처 교차). 방법 = 서브에이전트 4병렬 + lead 실코드 스팟 재검증. 상세 근거는 각 컴포넌트 plan.md·research.md 에 분배.

### B-1. 판정 요약

**S0 = 0건.** mainnet 주문 raise·kill_switch fail-CLOSED(WS 3경로 전부 `should_block_entry` 통과)·심볼제한·주문 단일경로(발주 seam 1개)·flock 단일프로세스 — 안전 코어 클린. **아키텍처 골격(10컴포넌트·단일경로)은 외부 합의와 정합 — 재설계 아닌 "완결"이 정답**(Part C-1).

### B-2. Findings (S1~S3, 실코드 accepted 만 — uncertain 은 별도 표기)

> **F#↔P# 해소 매핑(한눈에)**: **P1**=F1✅ · **P3**=F4(P3-4)·F9(P3-3) · **P4**=F2 · **P5**=F3(P5-1)·F6(P5-2)·F7(P5-5)·F10(P5-4) · **P6**=F5(P6-1)·F8(P6-3)·F11(P6-2). 상태: ✅완료 · 🔶부분 · ⬜대기. 각 P# 상세=D-1 로드맵(항목에 F# 역참조).

| # | 등급 | 해소단계 | 상태 | Finding | 근거 |
|---|---|---|---|---|---|
| F1 | ~~S1~~ | **P1** | ✅ | (구) `1/leverage` 뿐·SL/MMR 무참조 → `liquidation_gate.py` 신설(isolated one-way 닫힌형, 1차출처 워크드예제 검증) + 양 진입 evaluator 배선(차단 = liq_dist < 1.5×sl_dist, env 2키). 부수 봉합: **NaN class fail-closed**(SL·mark·equity·qty·record_trade_result)·lev=1 short 교정·equity 검사 reduce_only 면제(IMP-362). 검수 3채널 S0=0 | pytest 5,961 · (MMR 심볼별 실측=P2 probe✅) |
| F2 | S2 | **P4** | ⬜ | **백테-라이브 패리티 부재** — simulator 는 신호엔진·classify_grade·grade_sizing·leverage_policy 는 라이브 함수 공유하나(simulator.py:1078,1113), **scenario/thesis/EV 게이트(is_negative_ev)/risk_engine/manage 는 미경유**(grep 0건). EV·승률 prior 를 백테로 검증 불가 = prior ①승격의 전제 | 2렌즈 교차+REFUTE |
| F3 | S2 | **P5-1** | ⬜ | **스레드 슈퍼바이저 부재** — scan/monitor 데몬이 루프 scaffolding 예외로 죽으면 조용히 정지(재시작·알림 없음). freq-kill 만 독립 backstop. 트리거=상시 | loops.py 구조 |
| F4 | S2 | **P3-4** | ⬜ | **상관조정 heat 부재** — heat=단순합(projected-total 은 맞음, `risk_engine.py:405-421`), correlation_guard 는 binary BLOCK 만. ρ0.65~0.79 동방향 바스켓 과소측정. +SL=None 포지션 heat 기여 0(:402-404). 트리거=다심볼 확장 전 | 실코드 확정 |
| F5 | S2 | **P6-1** | ⬜ | **broker Protocol 누수** — `base.py:341` Protocol 은 3면인데 loops/scan/monitor 가 Protocol 밖 메서드(resting 계열·`_positions` 등) 직접 호출 + `_mode=="paper"` 문자열 분기. 트리거=다거래소 확장 전 | 실코드 확정 |
| F6 | S2 | **P5-2** | ⬜ | **rate governor 부재** — `binance_live_client.py:683` `_get` 이 429 를 URLError 와 동일 처리(backoff·Retry-After 없음), 4워커 공유 governor 없음. 트리거=심볼 10+ 확장 전 | 실코드 확정 |
| F7 | S2 | **P5-5** | ⬜ | 네트워크 과민 kill 트립 — 핑 3연속 실패(60s)→entry_only. ~3분 블립이 전 진입 차단(자동복구는 있음). 트리거=상시(완화 검토) | exchange_incident_monitor |
| F8 | S2 | **P6-3** | ⬜ | 엔트리락↔브로커락 분리 — executor `_ENTRY_LOCKS` vs monitor `_position_guard` 가 심볼 단위 단일 임계영역 아님. leg2-orphan 방어를 순서 규율로 손수 관리. 트리거=latent(락 기본 ON) | 실코드 확정 |
| F9 | S2 | **P3-3** | ⬜ | **9→8 사이즈증가 재검증 루프 미배선** — 일반 add-on(ADD_PARTIAL·pyramid)은 evaluate_order 통과(P1 게이트 단독-at-mark 보수근사)하나 **blended 평단 청산가 검증 없음** + **ladder leg2 resting 체결은 evaluate_order 미경유**(P1 조사). P3-3=blended 재추정+leg2 훅. 트리거=불타기 ON 전 | 실코드 확정(P1 recon) |
| F10 | S3 | **P5-4** | ⬜ | funnel 상류 사각 — score_funnel 이 후보선정 이전(macro override·shadow filter) 미계측 | score_funnel 범위 |
| F11 | S3 | **P6-2** | ⬜ | 거대함수 — `check_and_act`≈1123줄·`_run_scan_once_impl`≈1227줄·`_execute_signal_locked`≈605줄(**W6 의 505 기록은 drift**) + legacy shim 2. 트리거=opportunistic | 실측 |

**Uncertain → ✅ 전건 probe 확정 (2026-07-07, opus 5기 병렬 + Fable 판정 — 상세 증거 = `pipeline/results/session_20260707_p2_uncertain_probes.md`)**: (a) paper resting LIMIT = **touch-fill 확정**(paper_broker.py:505-508 등호포함·체결가=limit·슬리피지0·전량 — ladder leg2 한정 낙관편향, S2 → P4 fill 정직화) (b) EV funding-drag = **미반영 확정**(entry_ev=순수 p×RR−(1−p)·1R, fee_edge_gate 에도 funding 항 없음 — trade_style별 보유시간 입력 부재가 선결, S3 defer) (c) 멀티-TF lookahead = **없음 확정**(CRYPTO_DROP_FORMING_BAR=1 기본 미완봉 드롭 + 백테 4중 가드 클린. 부수 S2 2건: 백테 scalp 저TF 미공급→15m fallback 비동형·`_TF_MAP` 슬롯 시맨틱 latent → P4 스코프) (d) LLM 시점정합 = **lookahead 없음 확정**(publish-ts 전구간 보존·forward-only 기록·학습 재수집 0. 부수 S2 latent: news_feed point-in-time(as_of) 가드 부재 — 뉴스-aware 백테/replay 착수 시 선제 가드 의무 lock) (e) STOP/TP 재무장 = **HYBRID + PERSISTS_ON_EXCHANGE 확정**(재시작 재발주 없음 — 거래소 algo 잔존 의존. GAP-A ratchet drift S2 · GAP-B 진입시 algo 발주실패 포지션 재시작창 무방비 S1(데모 한정) · 평시 verify/re-arm 부재 → 봉합 = boot reconcile verify/re-arm 슬라이스, P5-3 선행 착수).

### B-3. 설계 기준 10 평가 (적대 렌즈 판정)

| 기준 | 판정 | 한줄 근거 |
|---|---|---|
| 설계 일관성 | **강** | 단일경로 수렴 실증 + EV SSOT 통일. 문서-코드 소폭 drift 만 |
| 장애 복구 | **강** | flock·디스크 영속·reconcile·fire-after-save 멱등. 슈퍼바이저만 부재(F3) |
| 확장성(다전략·다심볼) | 중 | 전략 태그 배선됨. risk budget 층·rate governor 부재(F4·F6) |
| 유지보수성 | 중 | 계층 명확·env SSOT. 거대함수 3(F11)·kernel 역-import(P6-1) |
| 실전 적용 가능성 | 중 | 재시작 견고. 실거래 미검증(정책상 차단 중) |
| 실시간 안정성 | 중 | per-symbol 부분격리·락 기본 ON. 429 backoff 없음(F6) |
| 리스크 관리 완성도 | 중 | projected-heat·cap 다층·Kelly 가드 완비. F1(청산버퍼)·F4 가 구멍 |
| 전략 확장 가능성 | 중 | StrategyOpinion 분리·로스터 실코드 정합. 실권한 배선 진행중(S5~) |
| 성능 병목 | 중 | 30s REST+4워커 — 현 규모 적정. 심볼↑ 시 F6 이 병목 |
| **백테스트 가능성** | **약** | F2 — 유일한 "약" 등급. 검증 스파인 신설 근거 |

### B-4. 문서층 무결성 (문서 감사 렌즈)

- **Dangling SSOT 위임(최우선)**: (발견 당시) 10개 structure.md 전부가 부재 파일을 마스터맵으로 참조 → **✅ P0-1a 교정 완료(2026-07-05, Sonnet — 10파일 전부 `pipeline/board/FLOW_RESTRUCTURE_MAP.md` 로, 잔존 0 검증)**. 부재 설계문서 9종 = **✅ P0-1b 종결(2026-07-05, Fable 판정: 전건 재포인팅·복원 기각)** — 9종 전부 재편 커밋 `e67614a` 의 의도적 distill 삭제로 확인, 원본 앵커 = `git e67614a^:<원경로>`. 유일한 실질 유실(GRADED §d 스타일 차등 설계표)은 09_manage/research.md 에 흡수, 현재형 SSOT 위임(04 3파일) 전부 실체+아카이브 앵커로 교체, 06 정식화 슬라이스에 잔여 상세 흡수 의무 lock(Opus 집행, 12파일).
- **이원 spine**: PHASE_STATUS 5컴포넌트(2026-06-20) ↔ flow 10컴포넌트(2026-07-04)가 다른 분해축 — ② 라벨-실체 불일치(전략 vs 신호엔진)·④ 번호 충돌(05 vs 07)·02/10 은 spine 에 없음. "Stage-1/2" 라벨이 시스템 층위와 컴포넌트 슬라이스 층위에서 다른 의미로 재사용. → **10컴포넌트 축으로 단일화**(P0-3).
- **plan↔structure §6 텍스트 중복** 다수 + infra plan.md 는 계획이 아닌 완료보고서(파일명-내용 불일치) → P0-2(경량).
- 되먹임 루프 2개(성과→전략 / 사이즈증가→재검증)는 문서상 정직하게 "미완+봉합점 명시" — 갭 추적 건전.

### B-5. 이전판 교정 (문서-코드 역전, 재발방지: 발화 전 실코드 재검증)

1. ~~"grade C=0 차단"~~ → `classify_grade` C 는 scout 진입(allow_entry=True, size 0.25×) — grade.py:62 실확인.
2. ~~"engine_params 죽은 no-op"~~ → threshold_resolver R10-4 실소비 확인(위 G6).
3. ~~"heat 가 projected-total 아닌 current 기준"~~ → projected-total 맞음(risk_engine.py:399 `for _sym,_pos in context.open_positions.items()` Σ 전 open position+신규). 진짜 잔여 갭 = 청산가 이동 재검증(F9)·SL-None 0기여·상관 미조정(F4). ✅ **08_risk/structure.md 의 동일 stale 서술(§6·§7 "current+new order 만")도 정정 완료(2026-07-06 — 실코드 재확인)**.

### B-6. 외부 SOTA 대조 결론 (자료조사 렌즈 — 상세·출처 = 각 research.md)

우리 스택(하이브리드 폴링+WS / EV=승률×RR / Bühlmann-동형 shrinkage / Half-Kelly+cap / LLM 제안+결정론 가드)은 **6주제 전반에서 학술·실무 합의와 정합**. 차용 가치 최상 = Nautilus **reconciliation 계약**·**crash-only**(둘 다 우리는 사실상 구현 — 계약 명문화만). event-driven 전면 전환 = 개인 규모 오버엔지니어링(다출처 수렴). LLM 알파 주장 = hype 실증(Profit Mirage·Alpha Illusion — cutoff 이후 Sharpe 51~62% 붕괴) → LLM 은 확장이 아니라 **가드 완결성**.

---

## Part C — 최종 목표 아키텍처

### C-0. 북극성 (재정의 — 대표님 2026-07-05 승인 방향)

목표는 "완벽한 진입·완벽한 익절"이 아니라 **장기 기대수익(EV) 극대화 + 리스크 최소화**다. 조작 가능한 4변수로 분해:
`장기 성장 = f( 기회 빈도(01~06 상류 — 진입 0건이면 성장 0) × EV>0 선별(07) × 정확한 사이징(07/08) × 파산 확률 0(08) × 실현 RR 관리(09 — 조기청산 MFE 유실 방지) × 학습 되먹임 속도(10→04) )`
— 예측 정확도가 아니라 이 **6개 레버**가 시스템이 통제하는 축이다(REFUTE 보정: 빈도·관리 레버 추가 — 진입 0건 사태·early-exit opportunity cost 실사가 반례였음). 롱/숏 대칭 기회포착 = 방향은 setup 주도(지지=롱/저항=숏, 하드 방향 veto 금지 도리 유지).

### C-1. 파이프라인 판정: **01~10 유지** (폐기 기각 — 근거 4)

1. **단계 적절성**: 10컴포넌트가 실런타임 단일경로와 1:1 대응(A-2 실증) — 각 단계가 답하는 질문이 상호배타·누락 없음. 과도하지도(각 폴더 3파일 규율 안착) 부족하지도(관측→좌표→전략→계획/반응→진입→리스크→관리→학습 전 구간 커버) 않음.
2. **순서 정당**: 리스크게이트(08)가 발주 직전, 관리(09)·학습(10)이 하류 — Nautilus RiskEngine 배치와 동형(업계 표준).
3. **이벤트 기반 전면 전환 기각**: 다출처 합의 — 개인 규모(분봉~시간봉·심볼≤15)는 loop 충분. event-driven 의 진짜 이득(백테-라이브 코드 재사용·lookahead 원천차단)은 이벤트버스 없이 **패리티(스파인 C)로 달성 가능**. 전면 재작성 리스크 > 이득.
4. **병렬화**: 이미 12+ 데몬 병렬 + WS fast-path. 추가 병렬화(심볼 확장)는 rate governor(F6)가 선결이지 구조 문제 아님.

**폐기하는 것(via negativa)**: ① PHASE_STATUS 5컴포넌트 이원 spine(10컴포넌트로 단일화) ② "Stage-1/2" 라벨의 컴포넌트 내부 재사용(슬라이스 번호로 대체) ③ 이전판 stale 서술 3건(B-5) ④ legacy shim 2파일(opportunistic) ⑤ ML meta-model 신설·multi-agent LLM 확장·event-bus 전환(전부 현 단계 과설계 판정).

### C-2. 목표 아키텍처 = 4 스파인 (기존 구조 위 "완결" 캠페인)

**스파인 A — 결정(EV) 완결** `01→07`: EV Stage-2 완주(승률 prior shrinkage — k 를 EPV/VHM 로 이론 정박, 연구 정본과 동형 확인) → side-neutral 분위수 등급+scout 정밀화 → 06 reactive 정식화(다근거 게이트+빈도 잠금) → 전략층 실권한(S5 by_strategy → S6 lifecycle → S7 K-of-N). 방향성 신호는 soft tilt, 하드 veto 금지 불변.

**스파인 B — 리스크 완결** `08`: ① F1 청산버퍼-SL-MMR 교차게이트("SL 이 청산가+MMR 안쪽" 하드 게이트 — 레버리지 상향 선결) ② F9 사이즈증가 재검증 루프(09 승격/불타기 → 08 재통과, 청산가 이동 검증) ③ **전략-레벨 risk budget 층**(성과가중이 아닌 리스크예산 배분 — risk budgeting 학술 정합, 스트레스 시 상관→1 한계 인지) ④ F4 상관조정 heat 는 연속감쇠로(binary veto 유지 위에 가산, defer 가능) ⑤ drawdown↑→Kelly fraction↓ 결합(MTZ 1차 근거). Half-Kelly 0.5 유지(quarter 도 이론 정당하나 0.5 = 합리적 중앙값).

**스파인 C — 검증 신설(최대 갭 = 유일한 "약" 등급)** `infra/backtest`: 목표 = **"one path, two clocks"** — 시뮬레이터가 라이브 결정 spine(signal→build_zone_scenario→watcher 상태전이→thesis/EV→risk_engine→combined_mult 사이징)을 **동일 함수로 직접 호출**하고 클록만 교체. 최소 패리티(EV 게이트+risk_engine 통과)부터 증분. fill 모델 정직화: touch-fill 낙관 폐기(penetration delta 요구)·funding drag·maker adverse-selection 보수 마진. **prior 검증 경로 판정(2026-07-05 확정 — 애매 금지)**: 현행 계약 = **② prior 검증은 메인넷-가격 페이퍼 라이브 cohort 로만**(성능=메인넷-가격 페이퍼 도리와 정합). P4 최소 패리티 완성 시 ①(백테 검증)로 승격 — 그 전까지 백테 수치로 EV 파라미터를 결정하지 않는다.

**스파인 D — 운영(가용성·관측) 완결** `infra/ops`: ① 스레드 슈퍼바이저+사망 텔레그램 알림(F3) ② rate governor(429 backoff·Retry-After·weight budget — 심볼 확장 전제조건, F6) ③ reconciliation·crash-only 계약 명문화(현 구현을 Nautilus 계약 형태로 lock — A-3 의 "미확인" 포함) ④ funnel 상류 계측(F10) ⑤ LLM 가드 완결성 — 시점정합 lookahead 검수(uncertain-d, S0 후보) + 결정론 가드(staleness·drift cap·SL-retreat 방지) 유지. LLM 역할 확장 금지.

### C-3. 스테이지-2 목표 대응표

| 요구 | 대응 | 위치 |
|---|---|---|
| 다중 전략 운용 | 레지스트리(있음) + 전략 risk budget(B-③) + by_strategy 성적표(S5) = 성과→전략 되먹임 완결 | 04·08·10 |
| 다중 거래소 | **지금 확장 안 함** — Broker Protocol 계약 승격(resting/persist/reconcile 표면 명시, F5)만 선행. 어댑터는 실거래 전환 결정 후 | 07·infra |
| 실시간/백테 통합 | 스파인 C ("one path, two clocks") | infra/backtest |
| 완전한 리스크 관리 | 스파인 B (F1 선결) | 08 |
| 관측 가능성 | funnel 전구간 + journal/entry_decisions(있음) + 사망 알림 | infra/ops |
| 장애 복구 | 이미 "강" — reconciliation 계약 명문화 + 슈퍼바이저 | infra |
| 전략 검증 자동화 | 백테 패리티 + WFA 재가동(10) + shadow cohort | infra·10 |
| AI/LLM 통합 | proposer+결정론 가드 유지(학술 정합 확인) — 확장 억제, 가드 완결 | 09 |
| 인간 개입 최소화 | 학습 폐회로 완결(10→04) + 승인 게이트는 정책급만. 단 실거래 전환·레버리지 상향은 영구 인간 게이트 | 10 |

### C-4. 재설계가 "아닌" 이유 (냉정 판정 요약)

4렌즈 교차 결론: 실패 지점은 골격이 아니라 **①미봉합 되먹임 루프 2개 ②검증 인프라 부재(F2) ③확장 축마다 걸리는 latent 결함(F1·F4~F6·F9) ④이원 문서 권위**다. 골격 폐기·재작성은 S0=0 인 안전 코어와 실증된 단일경로를 버리고 위 4개를 그대로 이식하는 행위 — 기각. "처음부터 다시 설계"의 올바른 해석 = **북극성 4변수(C-0)로 전 컴포넌트를 재정렬하는 완결 캠페인**(Part D).

---

## Part D — 로드맵 + 모델 3-티어 분배

> **진행 상태 보드**(각 컴포넌트 현 상태·다음 = active) = `pipeline/board/phase/PROGRESS.md`. 완료 로그 = `phase/DONE.md`. 본 Part D = 로드맵(무엇을·어떤 순서로) SSOT.

### D-0. 운영 도리 (구 PHASE_STATUS "작업 방식" 승계 — 2026-07-06 은퇴)

- **2단계 원칙**: Stage 1(이론적 완성 — 뼈대 + 살붙이기, 관찰모드 없이 실경로에 갈아끼움, 데이터로 미완성 방향 틀지 않음) → Stage 2(이론 완성 *후* 봇 데이터로 임계 세부 튜닝). 미완 상태에서 Stage 2로 내려가지 않는다(미완성 설계의 데이터=쓰레기).
- **각 슬라이스 절차**: 자료조사(이중트랙) → 구현계획(flow/<comp>) → 구현(갈아엎기, 0-A) → 검수(2-lens REFUTE + /indie, S0만 차단) → 보완 → 검수. 상세 = [[feedback_standard_work_workflow]] / PRINCIPLES §7-8.
- **불변 제약(코드 가드 4종)** = Part E. 그 외엔 "안전을 위해 관찰/지연/OFF" 하지 않는다 — 검증된 설계는 바로 실경로.

### D-1. 우선순위 로드맵 (의존성 순 — 상세: P0~P3 = 각 컴포넌트 plan.md "최종 아키텍처 정렬" 절 · P4 = infra/backtest/research.md 2026-07-05 절 · P5~P6 = 본 맵 스파인 D·B-2 표가 SSOT)

| P | 캠페인 | 항목 | 트리거/선결 |
|---|---|---|---|
| **P0** | 문서 무결성 | ✅ **완료(2026-07-05)** — ①dangling 교정(마스터맵 10건 Sonnet + 부재 9종 재포인팅 판정·집행 Fable/Opus, §d 흡수 포함) ②infra plan 라벨 정정(Sonnet 7건) ③spine 10컴포넌트 단일화(PHASE_STATUS 승계, lead) ④W6 drift 정정(≈605 실측) | ✅ |
| **P1** | 안전 선결 | **[해소: F1✅]** ✅ **완료(2026-07-05)** — F1 게이트 구현+3차 보완(NaN class·lev1 short·IMP-362 정합), 3채널 검수 S0=0, 상세 = 08 plan | ✅ (레버리지 상향 잠금 해제 조건 충족) |
| **P2** | 현 트랙 완주 | 07 EV Stage-2(k·분위수·seq p_win 배선) ✅(38f543e). **추세 스캘핑 보완 완료(2026-07-06)**: L1 HTF 게이트·L2 scalp TP SSOT(`ff48618`)·L3 EV 추세등재+**학습 venue=paper**(`b077637`)·T5 학습경로 전수통일(`846b010`) — 전 검수 S0=0. ✅ **uncertain probe 5건 전건 확정(2026-07-07** — B-2 uncertain 절·session_20260707 참조, 후속 = P4 fill정직화·P5-3 재무장 봉합·S3 funding defer**)**. prior 파라미터 검증 = 스파인 C(② 라이브 cohort) | 🔶 probe 완료 · **Stage-2 실측 대기**(봇 paper 가동중→표본 축적 후 문헌값 복귀=차단 재도입) |
| **P3** | 되먹임 봉합 | **[해소: F4·F9]** ①OrderRequest seam ✅(2026-07-07 `d636e29` — strategy_id/fire_mode 생성자 주입+leg2 관통, R_research 캡 설계복원) ②S5 by_strategy rollup ✅(2026-07-07 — 태그 학습층 관통·`by_strategy` 축 guarded 코호트·untagged 격리·TrendInitiation 로스터/BREAKOUT 등재+HTF-veto 면제. 전략 소속 배정 = 성적표 데이터 선행 defer) ③**F9** ✅(2026-07-07 `211ed33` — blended 청산버퍼 게이트+resting leg2 예방 재검증, Fable REFUTE 반증실패. **F1✅→F9✅ = ADDON ON 잠금해제**) ④전략 risk budget(②실측 데이터 선결) ⑤DD↑→Kelly fraction↓ 결합(스파인 B-⑤, 08 §a) · **F4**(P3-4 상관조정 heat) | 🔶 ①②③완료 · ④⑤⑥ 잔여 |
| **P4** | 검증 스파인 | ✅ **완주(2026-07-07, F2 해소)** — Slice-1(EV+risk SSOT·kill 격리) · 3a(next-open·penetration fill 정직화) · 3b(TF 필드 시맨틱·저TF 패리티) · Slice-2(`a07d13c` — scenario 좌표 경유 one-path-two-clocks: 순수 SSOT 공유·캔들 클록·p_win 주입 결정론·EV→alt→grade→risk 패리티, use_scenario_path 기본 OFF). **prior 검증 ①승격 = scenario-path 검증 런 후 별도 판정**(스파인 C) · leg2 scenario = Slice-2c 후속 | ✅ |
| **P5** | 운영 스파인 | ✅ **완주(2026-07-07)** — ①슈퍼바이저+사망알림(**F3** `5e31c2b`) ②rate governor(**F6** `330edf7` — 429/418 공유쿨다운·Retry-After) ③reconciliation·crash-only 계약 명문화(`7edc5d1` — `flow_V2/_legacy_from_flow/infra/state/plan.md §6`, uncertain(e) 잔여 lock) ④funnel 상류 6지점(**F10** `fc343fd`) ⑤kill 과민 완화(**F7** `6bac51a` — 5연속+120s AND, 의미론 변화 = ENV_FLAGS_HISTORY) | ✅ |
| **P6** | 구조 위생 | **F8 ✅ 재판정 집행(2026-07-07 `4a2358e`)** — 락 통합 *기각*(조사: L1/L2 분리=SL 무차단 의도설계 IMP-353/367, 통합=S1 재도입·데드락 벡터 현행 0) → 계층 문서화(flow_V2 04_entry / legacy flow 07 SSOT)+leg2-orphan 가드 6개소 구조화로 대체 해소. **F5(Protocol 승격)·F11(거대함수) = 트리거-게이트 defer**(F5=다거래소 확장 결정 시 · F11=해당 함수 터치 시 동반 — opportunistic 원칙 유지) | 🔶 F8 완료 · F5/F11 트리거 대기 |

### D-2. 모델 3-티어 작업 분배 (§7-0 정합 — 비용 우선)

| 티어 | 배정 기준 | 이 로드맵에서 |
|---|---|---|
| **Fable** | 최종 의사결정·시스템 철학·엔진 구조 재설계·리스크 모델 설계·비가역 판단·고위험 적대검수 | P1 게이트 설계 + **P1·P3 REFUTE 상향**(리스크 게이트·사이징 seam = review_priority 고위험, §7-0), P4 패리티 아키텍처 설계, 스파인 A~D 설계 판정, 레버리지·실거래 정책 판단 |
| **Opus** | 중급 설계·시스템 분석·아키텍처 검증·구현·일반 검수(검수 하한)·조사·종합 | P1~P5 구현 전반, 일반 2-lens REFUTE 검수(고위험 P1·P3 는 Fable 상향), uncertain probe 실측, 백테 패리티 구현, 자료조사 |
| **Sonnet** | 단순 리팩토링·파일 정리·문서 생성·코드 매핑·구조 시각화·대량 반복 편집 | P0 dangling 참조 일괄 교정, 문서 정리·시각화, P6 shim 정리, 대량 형식 변환 |

> 검수 하한 = opus 고정(sonnet 검수 금지). 고위험(진입·사이징·리스크·청산) 변경 = 교체 전 오프라인 검증(백테·replay) + 2-lens REFUTE + `/indie-review` 가산(review_stack SSOT).

---

## Part E — 안전 불변식 + 갱신 규칙

**불가침(코드 가드 4종)**: mainnet 주문 영구차단(raise) · kill_switch `should_block_*` 우회금지 · 심볼제한 · 주문 단일경로(전략=의견 생산자). + 진입 SL 필수·per-trade/daily/leverage/청산버퍼 cap·duplicate_guard. 상세 = PHASE_STATUS §불변제약.

**갱신 규칙**: 코드 변경 시 해당 절(A-2/A-4)의 file:line·갭 갱신. 새 발견은 B-2 표에 F# 추가. 감사급 재검증은 로드맵 캠페인 완료 시. 컴포넌트 상세는 각 `flow_V2/<NN_*>/plan.md` — 본 맵은 횡단 SSOT 만 유지. 구 flow 문서는 `_legacy_from_flow/`.
