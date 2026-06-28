# execute/execution — 발주·브로커 실행 계층 (완료보고서 · 엔진 대표 소개)

> 미러 스윕 #11 leaf 완료(2026-06-22). engine 미러 = `engine/execute/execution/` (66 파일, 13,439 LOC = 캠페인 최대).
> 자료조사·감사 findings = [research.md](research.md). ★★review_priority — broker = 실거래누수 1순위.
> **상태: ✅ 감사완료 — S0=0·S1=0(감사시점). 보완=event_reduce ALL_BLOCK fix 1건(Codex SAFE). 신규 S1 1건(coid 멱등)=별도 슬라이스.**

---

## 1. 목적

**생각·게이트를 통과한 주문을 실제 broker(testnet/paper)에 발주하는 실행 계층.** `Observe→Scenario→Thesis→RiskGate→[Execution]→Manage` 의 발주단. 핵심 = ①broker 어댑터(testnet 실발주·paper 회계) ②executor 주문 오케스트레이션(사이징 체인·진입 게이트·ladder leg2·pending-maker lifecycle) ③진입게이트 다발(품질·거리·구조·레짐).

**불변(코드가드)**: mainnet 실주문 **절대차단**(3중 게이트), 전 발주 경로 RiskEngine/kill-switch 상류 경유, reduce_only 청산 보존, 방향 hard-veto 0(도리#1).

---

## 2. 구조도 (66 파일 — 기능군)

```
engine/execute/execution/
├── [broker 어댑터 — 실거래누수 1순위]
│   ├── binance_virtual.py (2749)  ★ testnet 실발주(allowlist 3중게이트·STOP·partial fill·precision)
│   ├── paper_broker.py (620)      페이퍼 롱/숏 회계(realized 부호·평단·부분청산)
│   └── base.py (370)              OrderRequest/Position/protective_sl_exit 계약
├── [주문 오케스트레이션]
│   ├── executor.py (2045)         ★ execute_signal·_compute_combined_mult·_position_size·게이트·ladder
│   ├── risk_submit.py (67)        submit_order_with_risk_gate(evaluate_order→broker, 단일 게이트 chokepoint)
│   └── event_reduce_executor.py (133)  이벤트前 reduce_only 축소 실행(None-branch ALL_BLOCK fix 적용)
├── [pending-maker lifecycle (IMP-284 leg2)]
│   ├── maker_order_registry.py (674)  멱등 reserve/finalize(applied_executed_qty SSOT)
│   ├── pending_maker_{submit,lifecycle,finalizer,cancel}.py  발주·폴링·귀속·취소
│   ├── ladder_{plan,weights}.py · leg2_placement.py · leg_risk_budget.py  분할진입 plan(default OFF)
│   └── order_query.py · position_adopter(shim)
├── [진입 게이트 다발]
│   ├── LIVE enforce: support_resistance_gate·reversal_entry_gate(KEEP)·setup_quality_gate·entry_distance_floor·structural_stop·entry_reprice·trigger_price
│   ├── OBSERVE: over_extension_gate·low_vol_entry_gate·price_divergence·pullback_queue·zone_entry_quality(방향record)
│   ├── 품질점수만: regime_side_gate(veto 제거)
│   └── DORMANT: btc_fast_sl(D-3 INTEGRATE 예정)·gate_policy(legacy) [cross_engine_filter·confirmation_candle = R9 D-2 삭제(dead 게이트)]
├── [회계·모델]
│   ├── external_close_accounting·exit_accounting·r_multiples  청산 원장·R-multiple
│   └── slippage_model(326)·cost_model(56)  슬리피지·비용(tier×session, walk-aware default OFF)
└── [11-LOC re-export shim ×18]  position_monitor·breakeven_r·chandelier_stop 등 → manage/ 재export
```

---

## 3. 핵심 알고리즘

### 3.1 발주 단일 chokepoint (risk_submit.py:60-67)
`submit_order_with_risk_gate(broker, risk_engine, req, mark)` = `evaluate_order(req)` → `decision.allowed` 면만 `broker.submit_order`. **engine 전 발주가 이 게이트 또는 executor.py:949 직전 evaluate_order 경유** — 유일 예외 = event_reduce None-branch(이번 fix 로 ALL_BLOCK 차단 추가).

### 3.2 mainnet 차단 3중 게이트 (binance_virtual.py)
allowlist `("https://demo-fapi.binance.com",)` → ①settings.validate ②broker __init__ :674-675 ③client __init__ :111-112 전부 `raise RuntimeError`. `_base_url` init 1회 set 후 불변. → 실주문/서명은 testnet 만, mainnet `fapi.binance.com` 은 공개 GET 마켓데이터(정책 허용)뿐.

### 3.3 사이징 체인 (executor.py:1858 _compute_combined_mult → :1985 _position_size)
8-factor 곱 → clamp(default OFF) → `risk_budget = equity·max_risk_per_trade_pct·sm·sym_mult` → `qty=min(risk예산/risk_unit, notional cap, abs cap)` → floor 1e-8. sm≤0=no-size skip, NaN/Inf→1.0. RiskEngine per-trade cap 이 최종 백스톱.

### 3.4 ladder leg2 / pending-maker (IMP-284, default OFF)
leg1 MARKET + leg2 post-only LIMIT(구조 지지선). maker_registry 멱등 reserve→finalize(D=E−A), SL 터치 시 leg2 즉시취소(고아 차단). leg_risk_budget Σrisk=budget. **default OFF**(`CRYPTO_LADDER_EXECUTE_ENABLED=0`).

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa order-execution SOTA(post-only·coid 멱등·partial fill·재연결) → research.md.
- [x] ② 구조매핑 — 66파일 기능군 분류(본 §2).
- [x] ③ 정밀감사 — 자급 3렌즈(safety-reviewer×2 broker/executor + researcher gates/paper) + 리드 직접 read(binance_virtual mainnet·executor 발주·event_reduce).
- [x] ④ 검수 — Codex MCP(thread 019eebf0): event_reduce fix SAFE·broker S0 HOLDS·**coid S1 확정**.
- [x] ⑤⑥ 보완 — event_reduce None-branch ALL_BLOCK fix(Codex SAFE) + DIRECTION_LOGIC_REDESIGN reversal status 드리프트 정정. pytest 150+ PASS(execution/broker/event_reduce/pending_maker).
- [x] ⑦ 완료보고서(본 문서) + research.md + MIRROR_SWEEP §3 #11 갱신.

---

## 5. 감사보고서 (S0~S3 · 3렌즈 + Codex MCP)

**결론: S0 = 0 · S1 = 0(감사시점).** mainnet 누수 0(3중게이트)·킬우회 0(유일 raw=event_reduce, fix 적용)·방향veto 0·회계부호 정확·SL부호 정확·precision 보수.

### ⭐ 신규 확정 S1 (검수 중 발견 → 별도 슬라이스)
**coid 멱등 double-fill**: market entry uuid coid(executor.py:906→binance_virtual.py:1575) + `_request` 1회 재시도 + timeout-after-match→REJECTED + scenario_queue retry(:596,605) → **중복체결**. Codex 검수3 yes(idempotent replay 보장 없음). 수정안=deterministic coid(decision_id+symbol+side+leg)+timeout reconcile, codex_required 별도 커밋. 선결=scenario_queue retry 의 decision_id 수명 확인.

### ✅ 보완 적용
**event_reduce None-branch ALL_BLOCK 일관화**(event_reduce_executor.py:67-86): `should_block_exit()` 추가로 risk_engine 미주입(paper/test) 경로도 ALL_BLOCK 차단 — production evaluate_order 와 동등. Codex SAFE 확인(동작변화=차단+1, 발주확대0). [[project_flow_engine_mirror_sweep]] #9 적발 S2 해소.

### Codex MCP 독립검수 (thread 019eebf0)
event_reduce fix SAFE·commit 가능. broker S0 HOLDS(mainnet 3중차단·event_reduce 유일 raw). ⭐coid S1 확정(별도 커밋). 독립 2차모델이 **감사 시점 clean 으로 본 coid 를 실 double-fill 경로로 승격** = 대표님 "독립성 가치" 재실증.

### 기타 (S2/S3 backlog)
duplicate-guard fail-direction 비대칭 · lost-response window(coid 수정안과 동시해소) · disaster-STOP min_notional · action round() 무해 · regime_side size_mult 미배선(안전 무해).

### 백로그 (우선순위)
1. ⭐⭐**coid 멱등 S1** 별도 codex_required 슬라이스.
2. blended-RR ④-F(#10 ENTRY_ORDER_REDESIGN §7).
3. duplicate-guard fail-direction 통일 · slippage walk-aware · post-only reason.

> **커버리지 정직**: 66파일 중 안전핵심(broker/executor/event_reduce/paper/주요 게이트)은 깊이 감사. 11-LOC re-export shim ×18 + 일부 보조 helper 는 구조매핑 수준(코드결함 표면 작음). 추가 깊이는 follow-up 가능.

## ⬆️ 업그레이드 계획 — graded-entry-lifecycle §a 사이징 + §b scale-in 녹이기 (2026-06-28)
> 방향=**기존 executor/ladder 업그레이드 + 잔존 dormant 녹이기**(분리 신설 아님). deep-spec §a·§b.

**기존을 어떻게 업그레이드:**
1. `executor.py _compute_combined_mult`(8-factor 곱) — grade_factor 를 §a 연속 곡선으로, kelly_factor 에
   confidence_frac(소표본 eighth/quarter) 합류. 기존 곱 구조·clamp(`_resolve_combined_mult_clamp`) 유지=확장만.
2. `executor.py _apply_setup_quality_gate`(cond_sat×100 vs cond_min×100) + `_run_initial_entry_gates` — §a 분위수
   등급과 정합(cond_sat 스케일 vs grade cutoff 스케일 미스매치=0-fill 원인 일부) 재조정. -EV 만 hard.
3. `ladder_plan.py`(2-leg 구조좌표 plan)·`leg_risk_budget.py`(Σrisk 고정)·`leg2_placement.py` — §b scale-in 실발주.

**🔌 떠돌이 dormant 녹이기(이 pkg — 그냥 켜기 아닌 규율과 함께 통합):**
- **`CRYPTO_LADDER_EXECUTE_ENABLED`=0** → §b 규율(구조좌표·decreasing 테이퍼·blended-RR 게이트·B4 avg-SL≥noise)
  과 함께 **live 통합**(P2). 규율 없이 그냥 켜면 마틴게일 위험이라 못 켰던 것 — 이제 규율 설계됨.
- **`CRYPTO_MAKER_ENTRY_ENABLED`/`CRYPTO_LIMIT_ORDER_ENABLED`/`CRYPTO_PENDING_MAKER_LIFECYCLE_ENABLED`=0** →
  scout/scale-in fee 경제(maker 체결=fee drag↓, §a scout 사이즈 -EV 경계 완화에 직결) 검토 후 통합 or 명시 보류근거.
- 이미-판정(정당 OFF): event_reduce ALL_BLOCK(안전)·coid 멱등(별도 슬라이스).

**안전:** broker/order-path=실거래누수 1순위 → P2 구현 슬라이스마다 /codex-safety + 2-lens REFUTE. 마틴게일 차단
(총위험≤초기예산·테제무효화 시 추가차단·총qty≤2×) 회귀가드 필수.
**상태:** ⬜ 계획(P2). ladder/maker dormant 는 규율 통합 시 동반 졸업(떠돌이 종결).
