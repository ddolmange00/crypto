# execute/entry — 진입 후보 정규화 facade (완료보고서 · 엔진 대표 소개)

> 미러 스윕 #10 leaf 완료(2026-06-22). engine 미러 = `engine/execute/entry/` (11 파일, 648 LOC).
> 자료조사·감사 findings = [research.md](research.md). ④ 진입발주 설계 SSOT = `flow/decide/scenario/ENTRY_ORDER_REDESIGN.md`(blended-RR §7).
> **상태: ✅ 감사완료 — S0/S1=0. 코드변경=__init__ clarity docstring 1건 + ④ blended-RR 설계(대표님 채택).**

---

## 1. 목적

**scan 엔진 → 진입 후보(candidate) 정규화 facade.** 다양한 signal 엔진의 `evaluate(snapshot)→TradeSignal` 출력을 단일 계약(`MarketContext→SignalResult→EntryScenario→EntryDecision→EntryPlan`)으로 정규화해, `plan.signal`(TradeSignal handoff) 리스트를 진입 큐잉 단계로 넘긴다.

⚠️ **이 facade 는 진입을 *결정·발주하지 않는다*** (미러 스윕 #10 감사 확정). 진짜 진입 결정·좌표·리스크게이트·발주는 전부 downstream(scenario enqueue→fire→executor). facade 는 data-only — broker/risk/submit 미접촉.

---

## 2. 구조도 (11 파일 — LIVE/DORMANT/DEAD)

```
engine/execute/entry/
├── __init__.py            LIVE   facade re-export + ⚠️LIVE-PATH SCOPE docstring(#10 추가)
├── pipeline.py            LIVE   evaluate_entry_plans = facade 진입점(단, _attach_plan 의 entry_plan 은 미소비)
├── types.py               LIVE   6 dataclass(MarketContext/SignalResult/EntryScenario/EntryDecision/EntryPlan). EntryPlan=단일entry
├── context.py             LIVE   build_market_context(snapshot→MarketContext, getattr fallback)
├── signal_registry.py     LIVE   build_signal_functions/evaluate_signal_results (단 evaluate_trade_signals=DEAD)
├── scenario_generator.py  LIVE   ScenarioGenerator.generate(signals→EntryScenario, score desc 정렬)
├── adapters.py            LIVE   trade_signal_to_signal_result/signal_engine_to_function(좌표·side 보존)
├── entry_engine.py        LIVE-but-pass-through  EntryEngine. production=for_executor_handoff()→게이트 DORMANT
├── entry_plan.py          LIVE   EntryPlanBuilder.build(decision→EntryPlan, 좌표 그대로 복사)
├── plugins.py             LIVE   EntrySignalPlugin(crypto_entry_plugins→bot_scan)
└── system_registry.py     DEAD   ENTRY_SYSTEM_STAGE_ORDER(test/introspection only, 비-test 소비자 0)
```

---

## 3. 핵심 알고리즘 (LIVE 경로)

### 3.1 facade 파이프라인 (pipeline.py:33 `evaluate_entry_plans`)
```
build_market_context(snapshot)                       # context.py — snapshot→MarketContext(symbol/price/regime/news_risk)
→ build_signal_functions(engines)                    # signal_registry — 엔진을 SignalFunction 클로저로 wrap(adapters)
→ ScenarioGenerator.generate(context)                # 각 함수 평가→SignalResult→EntryScenario, score 내림차순
→ for scenario: EntryEngine.evaluate → EntryPlanBuilder.build   # EntryEngine=for_executor_handoff(게이트 0)
→ [_attach_plan_to_signal] → EntryPipelineResult(plans)         # plan.signal = TradeSignal handoff
```

### 3.2 ⭐ 라이브 진입 경로 (facade 는 후보만, 결정은 downstream)
```
evaluate_entry_plans(bot_app/scan_helpers.py:653) → 후보 → max() → build_entry_decision(engine_profile.py:1417)
→ maybe_enqueue_scenario → scenario_queue(ENTER_1/ENTER_2 상태머신) → fire(build_scenario_signal=좌표 재산출)
→ executor.execute_signal(full gate: kill/duplicate/risk/thesis/seq/fee_edge)
```
- **EntryEngine 게이트 DORMANT**: `for_executor_handoff()`(entry_engine.py:25)가 min_score/conf=0·news=1.01·trigger=False → `_block_reason`/`_risk_pct`(score→0.01/0.0075/0.005) pass-through. risk_pct 실결정 = executor kelly/grade.
- **facade entry_plan = dead data**: enqueue 는 `carry`(스칼라만)·`build_zone_scenario`(좌표 재산출), fire 는 자체 plan 재부착 → facade plan 미도달. 무해(좌표 미사용=오염0).
- **dual-impl 아님**: 신규진입 즉시발주 경로 없음(bot_app/scan.py:1335 `continue`, legacy 폐기). Codex HOLDS 확인.

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa scale-in/legging-in SOTA(평단개선·constant-max-loss=leg_risk_budget 검증·partial-fill) → research.md.
- [x] ② 구조매핑 — 11파일 LIVE/DORMANT/DEAD 분류(본 §2).
- [x] ③ 정밀감사 — researcher 1렌즈 + 리드 직접 read(pipeline·entry_engine·adapters·scenario_generator·__init__) + Codex MCP.
- [x] ④ 검수 — Codex MCP(thread 019eebc5): facade HOLDS·blended-RR 설계 S1 5건 보강.
- [x] ⑤⑥ 보완 — __init__.py LIVE-PATH SCOPE clarity docstring(비행동·non-order-path) + ④ blended-RR 설계 5 S1 반영(ENTRY_ORDER_REDESIGN §7.5/7.6). pytest 96 PASS(entry/scenario/ladder/entry_quality), import OK.
- [x] ⑦ 완료보고서(본 문서) + research.md + MIRROR_SWEEP §3 #10 갱신.

---

## 5. 감사보고서 (S0~S3 · 자급 1렌즈 + Codex MCP)

**결론: S0 = 0 · S1 = 0.** facade = broker/risk/submit 비접촉 data-only 후보 정규화기. 중복주문·실거래누수·lookahead·frozen-mutation·좌표 flip 전부 rejected(코드근거).

### accepted findings (S2/S3 — looks-active-but-dead / style)
- **S2** EntryEngine 게이트 DORMANT(for_executor_handoff) · facade entry_plan 미소비(dead data) · system_registry/evaluate_trade_signals DEAD → **clarity docstring 으로 보완**(삭제는 env_governance stage-라벨 의존 확인 후).
- **S3** namespace 동명이체(facade EntryScenario ↔ ZoneScenario) · 클로저 재생성 미세 오버헤드.

### Codex MCP 독립검수 (thread 019eebc5)
facade 감사결론 HOLDS(S0/S1=0). ⭐blended-RR 설계에서 **S1 5건 적발→설계 반영**: leg분할 미배선(F2+F3 원자 필수)·leg1-only 손절 실재·duplicate carve-out 좁게·학습 오염차단·born_pct 유지. **독립 2차모델이 설계 안전결함을 구현 전에 차단** = 대표님 "독립성 가치" 실증.

### ⭐ 보완·업그레이드 (대표님 채택 — fill≈0 근본치료)
**2-leg 블렌딩 평단 RR 게이트** 설계 = `ENTRY_ORDER_REDESIGN.md §7`. 핵심: RR을 1·2차 블렌딩 평단(w1·e1+w2·e2) 기준 기대 RR 로 게이트 통과 → "완벽한 zone"만 노리는 fill≈0 해소. **정본 hook = scenario 경로**(facade 아님 — facade plan 은 dead-end). 빌드 = ④-F1(순수 helper 자율) → F2+F3 원자(order-path, Codex+대표님) → F4(데이터) → F0(검증 마지막). [[project_blended_avg_rr_gate]]

### 백로그
- ④-F1~F0 (blended-RR 구현, 대부분 codex_required) · facade dead code 정리 슬라이스 · import 가드 행동기반 테스트.
