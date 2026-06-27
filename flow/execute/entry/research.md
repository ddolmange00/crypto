# execute/entry — 자료조사 · 생성적 아이디어 · 감사 findings (날짜 누적)

> 미러 스윕 #10 leaf. engine 미러 = `engine/execute/entry/` (11 파일, 648 LOC). ★review_priority(order-path 인접).
> 권위: 진행/규칙 = `flow/MIRROR_SWEEP.md` / 완료보고서 = `flow/execute/entry/plan.md` / ④ 설계 SSOT = `flow/decide/scenario/ENTRY_ORDER_REDESIGN.md`.
> 검색 스택(Bash 직접): exa(mcporter)·gh·curl. 검색결과=가설→실코드 대조(0-A). 검수 = 자급 1렌즈 + **Codex MCP**(살아있음).

---

## 2026-06-22 — ① 자료조사 (scale-in / 진입실행 SOTA, exa)

### A. Scaling-in (legging-in) — 분할진입 (exa: Pomegra, NexusFi, QuantStrategy)
- **정의**: 풀포지션을 사전정의 가격대 **tranche 분할**(3~4개 적정, 과다=decision fatigue). 기술레벨(S/R·MA·라운드넘버) 앵커. 첫 tranche=probe(소량), 확인 시 추가.
- **효과**: ①평단 개선 ②early-commitment risk↓(첫 진입 mistiming 비용 분산) ③thesis 검증 시간 확보.
- ⭐**constant-maximum-loss 원칙**(NexusFi): "tranche 추가마다 stop 타이트닝 → *총위험* budget 이하 유지 → averaging-down blowup 방지." = 프로젝트 `leg_risk_budget.py` **Σrisk=budget 불변식과 정확히 동일**(SOTA 가 기존 토대 검증).
- **risk-reduced scaling**: 첫 tranche(최고위험·최소확인) 최소 → 후속(저위험·다중확인) 최대. = ladder_weights 구조기반 가중과 동형.
- ⚠️**구분(중요)**: SOTA 주류 = "add to *winners*"(확인 후 *위로* 추가). 대표님 leg2 = "지지선 풀백에 *아래로* 추가"(지지=롱 setup). **둘 다 valid 하나 leg2 는 SL 이 leg2 *아래*(롱)일 때만 scale-in(아니면 물타기)**. 프로젝트 setup 철학(지지롱/저항숏)에 정합.
- **partial-fill 함정**(Pomegra): leg2 일부만 체결되면 "따라가지 말고 작은 포지션 수용." → leg2 미체결 시 leg1-only 관리(대표님 "1차 잘 가면 single 관리"와 일치).

→ **대표님 blended-평단 RR 아이디어는 scale-in 문헌에 강하게 grounding**. novel = "블렌딩 평단 RR 로 *게이트를 통과*"(SOTA 는 평단개선은 말하나 진입 게이트 기준을 평단으로 바꾸는 건 프로젝트 고유 fill≈0 치료). 설계 = `ENTRY_ORDER_REDESIGN.md §7`.

---

## 2026-06-22 — ③④ 정밀 감사 (자급 researcher 1렌즈 + 리드 직접 read + Codex MCP)

### 결론: **S0 = 0 · S1 = 0**. facade = 주문 안 내는 *후보 정규화기*. 코드변경 = __init__ docstring clarity 1건(비행동·non-order-path) + ④ blended-RR 설계(ENTRY_ORDER_REDESIGN §7).

### facade 역할·구조 (확정)
`engine/execute/entry/` = scan 엔진을 `MarketContext→SignalResult→EntryScenario→EntryDecision→EntryPlan` 계약으로 **정규화만** 하는 data-only facade. broker/risk/submit 미접촉(test_entry_system_facade.py:343 가드). 진입 *결정·좌표·발주*는 전부 downstream.

**LIVE 경로(단일 직렬, dual-impl 아님 — Codex HOLDS 확인)**:
```
evaluate_entry_plans(bot_app/scan_helpers.py:653) → plan.signal 후보 → max() → build_entry_decision(engine_profile.py:1417)
→ maybe_enqueue_scenario → scenario_queue → fire(build_scenario_signal, 좌표 재산출) → executor.execute_signal(full gate)
```
bot_app/scan.py:1325-1335 가 legacy 즉시 execute_signal 폐기·`continue` → **중복주문 경로 없음**.

### 감사 findings
| sev | finding | 판정 | 처리 |
|---|---|---|---|
| S2 | ⭐**facade EntryEngine 게이트 DORMANT**: production=`for_executor_handoff()`(min=0·news=1.01·trigger=False, pipeline.py:44) → `_block_reason`/`_risk_pct`(entry_engine.py:55,75) pass-through(정상입력). 진짜 게이트 downstream. | accepted(looks-active-but-dead 트랩) | **clarity docstring 추가**(__init__.py, 미래감사자 오인방지) |
| S2 | **facade `entry_plan` 미소비(dead data)**: `_attach_plan_to_signal`(pipeline.py:23)가 붙인 plan 은 라이브 미도달(enqueue=carry 스칼라만·fire=자체 plan 재부착). 무해(좌표 미사용=오염0). | accepted | docstring 명시 + blended-RR 은 facade 아닌 scenario 경로 hook(§아래) |
| S2 | **DEAD code**: `system_registry.py`(127 LOC, test/introspection only)·`signal_registry.evaluate_trade_signals`·EntryEngine 비-handoff 게이트. | accepted | docstring "introspection-only" 권장. 삭제는 env_governance stage-라벨 의존 확인 후(defer) |
| S3 | namespace 충돌: facade `EntryScenario`/`EntryDecision` ↔ decide/scenario `ZoneScenario`/`EntryDecision` 동명이체 | accepted | 주석 권장 |
| — | dual-impl 중복주문·실거래누수·frozen-mutation·좌표 flip | **rejected**(전부 코드근거) | `replace()` 신인스턴스·좌표 그대로 복사·단일 직렬경로 |

### Codex MCP 독립검수 (thread 019eebc5, xhigh)
- **검수1 facade = HOLDS**: for_executor_handoff 중립화·단일 직렬·broker 미import 확인. (S2: import 가드가 substring 기반 약함 → 행동기반 테스트 권장.)
- **검수2 blended-RR 설계 = S1 5건 보강(채택, 실코드 확인)**: ①⭐**leg분할 사이징 미배선**(leg_risk_budget=`engine/execute/execution/`, ladder 전용 default OFF·ZoneScenario 미포함; scenario fire 는 leg별 full-budget execute_signal) → **F2 단독=leg1 2배위험, F2+F3 원자 필수** ②leg1-only 손절 실재(scenario_queue.py:433 ENTER_1 SL touch) ③duplicate carve-out 좁게(scenario_id+leg2+leg1fill+side/symbol+working부재+잔여clamp) ④학습 오염차단(planned_blended vs actual_leg1 별도기록, net-R=실체결) ⑤born_pct 유지(blended=RR계산값 한정). → 설계 §7.5/7.6 에 반영. **S0=no, F1 자율-safe=yes, F2/F3 codex_required=yes**.

### 생성 아이디어
1. **facade dead surface clarity**(이번 적용): __init__ docstring 에 "candidate-normalizer, not decision/order path" 명시 → tp_policy(risk leaf)·system_registry 류 looks-active-but-dead 트랩 예방.
2. **blended-RR hook = scenario 경로**(핵심): facade 에 얹으면 dead data(이중구현). 정본=scenario enqueue/fire. → `ENTRY_ORDER_REDESIGN.md §7`.
3. **facade import 가드 행동기반화**(Codex): substring assert(test:331) → broker.place_order mock 미호출 검증으로 견고화. (defer, 테스트 보강)

### 백로그
- ④-F1 `compute_blended_rr` 순수 helper(자율가능) → F2+F3 원자(order-path, Codex+대표님) → F4(데이터) → F0(검증 마지막).
- facade dead code 삭제(system_registry/evaluate_trade_signals) = env_governance stage-라벨 의존 확인 후 별도 정리 슬라이스.
- import 가드 행동기반 테스트.
