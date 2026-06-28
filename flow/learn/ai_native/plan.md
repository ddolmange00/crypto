# learn/ai_native — AI Native 자가발전·LLM 동적관리 (완료보고서 · 엔진 대표 소개)

> 미러 스윕 #15 leaf 완료(2026-06-22). engine 미러 = `engine/learn/ai_native/` (8,547 LOC, 20 파일). ★★최중량 learning_loop + LLM→order path.
> 자료조사·감사 = [research.md](research.md). 설계 = `SELF_EVOLUTION_ARCHITECTURE.md`(3-loop)·`IMP-200_AI_NATIVE_CORE.md`.
> **상태: ✅ 감사완료 — S0(lookahead+order-path)=0. ⭐S1 1건(weapon_weight 자동학습 ARMED·OOS 부재)=대표님 결정 chip. 보완=doc-drift 정정.**

---

## 1. 목적

**자가발전(self-evolution) 학습 + LLM 동적 포지션관리**의 AI Native 층. 두 책임:
1. **자가발전(3-loop)**: A.선택(weapon_weight 자동, 일일) · B.파라미터(engine_params, 반자동) · C.소견(LLM advisory, human gate). "엉터리 수치로 만든 엔진이 며칠~몇 주 뒤 정교해지는" 시스템(SELF_EVOLUTION_ARCHITECTURE).
2. **LLM 동적관리**: orchestrator→LLM 제안→sanitize→action_executor 가 청산/추매/SL변경을 *risk-gate 경유* 실행.

**불변(§6·order-path)**: 학습 lookahead 절대금지(전엔진 오염 S0). LLM 액션 전부 submit_order_with_risk_gate+kill 이중게이트. SL no-retreat. bounded weights.

---

## 2. 구조도 (20 파일)

```
engine/learn/ai_native/
├── [자가발전 — auto-apply 학습]
│   ├── self_evolution.py (768)        ★ weapon_weight 학습(net-R→Δ, bounded, watermark) — ARMED(.env)
│   ├── weapon_weights_store.py (222)  weight 영속+적용(default ON, json 없으면 no-op)
│   ├── weighted_aggregator.py (211)   weapon×tier 점수 boost(cap 2.0)
│   ├── threshold_auto_apply.py (293)  임계 .env 자동수정(코드 present·runtime dead)
│   ├── threshold_advisor.py (269)     LLM 게이트 임계 제안(advisory)
│   └── entry_parameter_policy.py (594) LLM 진입 SL/TP 조정(IMP-239, bounded·dead-link W3)
├── [LLM 동적관리 — order path]
│   ├── orchestrator.py (1130)         LLM 제안/적용·stale-price 게이트·news 주입
│   ├── action_executor.py (1040)      ★ LLM 액션→submit_order_with_risk_gate(kill 이중게이트·SL no-retreat)
│   ├── llm_client.py (632)            provider 라우팅(Gemini/ollama)·secret·GBNF schema
│   ├── llm_reviewer.py (564)          sanitize·consensus·HOLD fallback
│   ├── context_builder.py (333)       프롬프트·param-key 계약·parse(unknown→HOLD)
│   └── schemas.py (153)               ACTIONS enum·PositionSnapshot
└── [수집·분석]
    ├── scenario_analyzer.py·dynamic_universe.py·trigger_scorer.py·event_collector.py
    ├── signal_score_cache.py·snapshot_builders.py·quant_collector.py
```

---

## 3. 핵심 알고리즘

### 3.1 자가발전 weapon_weight (self_evolution.py — 3-loop A)
`run_evolution_from_trades` → reconstruct_positions(CLOSED net-R) → clean_stats_by_cell → engine별 LCB(z=1.645) → **LCB>0 만 upweight** + shrinkage(k=20) + Δcap 0.05 + clamp[0.3, 1.7]. IMP-307 evidence-digest watermark(동일 closed-trade 재학습 skip). → `weapon_weights.json` 영속(scheduler=non-dry 시). 소비=bot_scan candidate boost.

### 3.2 LLM 액션→주문 (action_executor.py — order path)
LLM 제안 → sanitize(enum·param-key·HOLD fallback) → `_kill_blocks`(ADD/HEDGE→should_block_entry / PARTIAL/FULL→should_block_exit) → `_submit_order`→`_call_broker`→**submit_order_with_risk_gate**(risk_engine 재검=이중게이트) → broker(testnet). TIGHTEN_SL/TRAIL=set_stop_loss no-retreat 삼중가드. protective_sl_exit 미set(carve-out 미도달).

### 3.3 안전 분업 (자동 vs human gate)
Loop A(선택, bounded)=완전자동. Loop B(파라미터)=backtest+walk-forward 후. Loop C(소견)=주간문서→대표님 승인. **고위험 변경=human gate.**

---

## 4. 완료사항 (2026-06-22)

- [x] ① 자료조사 — exa LLM-agent/online학습 SOTA(FinPos CVaR·PPO bounded·FineFT OOD·embargo lookahead) → research.md.
- [x] ② 구조매핑 — 20파일 기능군(본 §2).
- [x] ③ 정밀감사 — 자급 2렌즈(self_evo auto-apply / LLM order-path) + 리드 직접 read(.env·scheduler.json·weapon_weights_store).
- [x] ④ 검수 — **Codex MCP(§6 강제, thread 019eec88)**: lookahead S0 HOLDS·order-path S0 HOLDS + ⭐S1 적발(weapon_weight ARMED·OOS 부재).
- [x] ⑤ 보완 — bot_app/scan.py:690 "default OFF" 오해소지 주석 정정(실 ARMED 상태 명시). S1=task chip(대표님 결정).
- [x] ⑥ 재검수 — Codex 가 .env 실증(scheduler=1·override·실행흔적). pytest 영향 0(주석만).
- [x] ⑦ 완료보고서(본 문서) + research.md + MIRROR_SWEEP §3 #15.

---

## 5. 감사보고서 (S0~S3 · 2렌즈 + Codex §6)

**결론: S0(lookahead+order-path) = 0.** self_evo=CLOSED net-R·watermark·bounded. LLM order-path=이중게이트·carve-out 미도달·no-retreat·HOLD fallback·news no-lookahead. (Codex 독립확인.)

### ⭐ S1 (신규, Codex 적발 — 자급 2렌즈 맹점 보완)
**weapon_weight 자동학습 ARMED + OOS/walk-forward 부재.** 자급렌즈 "scheduler default OFF=safe" 오판 → Codex 가 `.env:61 SCHEDULER=1`(override·실행흔적) 실증. 현재 no-op(N<50)이나 표본누적 시 in-sample weight 자동적용(snooping, 데이터위생 위반). strict lookahead S0 아님·bounded 완화. → **task chip(task_75d46311): 대표님 결정(즉시비활성 / WFA게이트 / 수용).** Codex: effectful 전 WFA 필수권고. **= 대표님 "독립성이 가치" 재실증(.env override 맹점).**

### Codex MCP §6 강제검수 (thread 019eec88)
검수1 self_evo lookahead/snooping HOLDS(①②), auto-apply ③④=BROKEN-as-stated(.env ARMED)→S1. 검수2 order-path S0 HOLDS. 검수3 S2 2건=by-design/runtime무영향. **S0 residual no. Stage2 scheduler effectful 전 walk-forward 필수.**

### 보완 + 백로그
- 보완: bot_app/scan.py:690 주석 정정(false-safety 제거).
- 백로그(chip/codex_required): weapon_weight WFA/OOS 게이트(대표님 결정) · CVaR 노출상한(ADD/HEDGE) · OOD 동적 shrinkage · action-proxy 은퇴 · entry_param W3 dead-link.

> **learn 계층 2/2 완료** — 다음 infra 7 leaf(common/state/policy/ops/notify/ws/backtest, 경량).

## ⬆️ 업그레이드 계획 — graded-entry-lifecycle §c 헷지 + LLM ADD 규율 (2026-06-28)
> 방향=**기존 action_executor 업그레이드**(분리 신설 아님). deep-spec §c. 위 backlog "CVaR 노출상한(ADD/HEDGE)·OOD 동적 shrinkage"와 동일 방향 — lifecycle 로 구체화.
- `action_executor.py:842 HEDGE_SMALL` — §c 결정적 트리거 보강: 이벤트-스코프(event_calendar)·partial HR 0.3~0.5·funding 게이트·**unwind 트리거 필수**(없는 헷지 금지=손실2배 차단)·무효화 시 CUT.
- `action_executor.py:663 ADD_PARTIAL`(LLM 물타기, 현 수익게이트 없음) — §b 규율 캡 추가: 테제생존·총위험≤예산·총qty≤2× (현 `is_addon_enabled`=ADDON dormant 와 연동, manage pkg 평행). = backlog "CVaR ADD/HEDGE 상한" 구체화.
- **dormant 체크:** ADDON(=manage pkg에서 규율통합)·GEMINI_SHADOW/UNIVERSE_LLM/DRY_RUN=LLM 인프라 opt-in(정당, lifecycle 무관).
- **안전:** ADD/HEDGE=entry-like → /codex-safety + 2-lens REFUTE. **상태:** ⬜ P4(hedge·LLM ADD 규율).
