# learn/ai_native — 자료조사 · 감사 findings (날짜 누적)

> 미러 스윕 #15 leaf. engine 미러 = `engine/learn/ai_native/` (8,547 LOC, 20 파일). ★★최중량 learning_loop — §6: 무조건 Codex+Quant, lookahead=S0. + LLM→order path.
> 권위: 진행 = `flow/MIRROR_SWEEP.md` / 완료보고서 = `flow/learn/ai_native/plan.md` / 설계 = `pipeline/improvements/SELF_EVOLUTION_ARCHITECTURE.md`·`IMP-200_AI_NATIVE_CORE.md`.
> 검수 = 자급 2렌즈(self_evo auto-apply / LLM order-path) + 리드 직접 read + **Codex MCP(§6 강제, thread 019eec88)**.

---

## 2026-06-22 — ① 자료조사 (LLM 트레이딩 에이전트 + online 학습 SOTA, exa)
- **FinPos**(arXiv 2510.27251): multi-timescale reward(daily PnL + long-horizon), **CVaR 기반 단일거래 노출 상한**(capital safety). position-aware dual-agent.
- **PPO alpha weighting**(2509.01393): LLM-생성 alpha 가중을 PPO 로 동적최적, weight ∈[-1,1] **bounded**. ⭐"signals formed strictly *prior to* return realization, avoiding look-ahead bias."
- **FineFT ensemble**(2512.23773): OOD 탐지(VAE)→OOD 시 conservative policy, risk-aware routing(capability boundary).
- ⭐**Agentic Trading**(2605.19337): **look-ahead in text** — news timestamp=발행시각이지 가용시각 아님 → ingestion-lag/**embargo** 강제. 개정 disclosure=leakage(López de Prado). **search-based overfitting**(MCTS/ToT 다중검정)→walk-forward·plan freeze before OOS.
- **CRYPTO 대조**: weapon_weight=bounded(floor0.3/ceil1.7)·LLM 액션 GBNF enum·news=already-published(no lookahead). 단 **OOS holdout/purged WFA 부재**(SOTA 권고) = S1(아래).

---

## 2026-06-22 — ③④ 정밀 감사 + 보완 (자급 2렌즈 + Codex MCP §6 강제)

### 결론: **S0 = 0 (lookahead + order-path 둘 다 clean, Codex 확인)**. ⭐**S1 = 1(신규, Codex 적발)**: weapon_weight 자동학습 ARMED·OOS 부재 → task chip + 대표님 결정. 보완 = doc-drift 정정.

### 안전 invariant (코드증명 — 자급 2렌즈 + Codex)
- **self_evolution lookahead 0 (S0)**: 학습입력=CLOSED 포지션 `r_multiple_net`(reconstructor, risk=진입시점 initial_entry/initial_sl 불변). data snooping=IMP-307 evidence-digest watermark(동일 closed-trade 재학습 skip)+LCB>0 만 upweight+shrinkage k=20+Δcap 0.05+bounded. **Codex 검수1 ①② HOLDS.**
- ⭐**LLM→order path S0 0**: ADD/PARTIAL/FULL_EXIT/HEDGE 전부 `submit_order_with_risk_gate` 경유(broker 직접 0). kill 이중게이트(action_executor should_block_entry/exit + risk_engine 재검). **protective_sl_exit carve-out LLM 미도달**(LLM OrderRequest 미set→ALL_BLOCK 차단). reduce_only 정확. SL no-retreat(set_stop_loss 삼중가드). HOLD fallback robust(GBNF enum·dual-fail→HOLD). news=already-published recent(no lookahead). secret 미로깅. **Codex 검수2 HOLDS.**
- **bounded weights**: floor0.3/ceil1.7·Δcap·LCB·shrinkage·aggregator boost cap 2.0. net-R SSOT(avg_net_r).

### ⭐ S1 (신규 확정, Codex thread 019eec88 — 자급 2렌즈 맹점 보완)
**weapon_weight 자동학습 ARMED + OOS/walk-forward 부재 = in-sample snooping**:
- 자급렌즈 결론 "scheduler default OFF→no-op=safe" = **틀림**(0-A 검증): `.env:61 SELF_EVOLUTION_SCHEDULER_ENABLED=1` + bot.py override=True 로드 → **ARMED**. `data/self_evolution_scheduler.json`=2026-06-22 실행. consumer default ON. 현재 no-op 인 *유일* 이유=`weapon_weights.json` 미생성(N<50, weaponΔ=0).
- **표본 누적 시 자동 effectful** → 전체 rolling closed cohort 매일 weight 산출+같은 weight 미래선택 = OOS holdout/purged WFA 없는 **in-sample 적합**(self-confirming, 데이터위생 도리 위반). strict lookahead S0 는 아님(Codex).
- 완화: bounded+gradual+downweight-bias+watermark+testnet → catastrophic 아님. **Codex: effectful 전 WFA 게이트 필수권고.**
- **처리**: ①bot_scan.py:690 "default OFF" 오해소지 주석 정정(이 커밋) ②**task chip(task_75d46311)** — 대표님 결정 3옵션(즉시 비활성 / WFA·OOS 게이트 구현 / bounded 가드 수용).

### 기타 (S2/S3)
- **S2(by-design, Codex 확인)**: LLM FULL_EXIT risk-gate reject 시 silent 아님(broker_meta.reason+journal), ALL_BLOCK 서 LLM 청산 차단은 의도(보호 carve-out=정적SL/MAX_LOSS_R 전용). `run_evolution` action-proxy(하드코딩 엔진명·결과무관)=non-test 호출부 0(현 runtime 무영향).
- **S3**: threshold_auto_apply=코드 present·runtime 호출부 0(dead). entry_parameter_policy=enqueue후 fire 가 zone 좌표 재생성→adjusted SL/TP dead-link(W3 설계결정, circular lookahead 아님). management-mutation kill coupling(carve-out 플래그 piggyback, 무해 cosmetic).

### 생성 아이디어 (SOTA)
1. ⭐**purged walk-forward / learned_as_of_ts**(=S1 수정안): self_evolution apply 에 학습 cutoff < 적용시작 강제(hook 존재 EVOLVE_MIN_TS/LOOKBACK_DAYS). effectful 전 필수.
2. **CVaR/portfolio 노출 상한**(FinPos): ADD/HEDGE 가 per-action ratio 만 — correlation_guard heat 재사용해 aggregate net-delta CVaR 사전체크(LLM 상관집중 피라미딩 차단).
3. **OOD-conservative routing**(FineFT): regime/표본분산 따라 shrinkage k 동적(소표본·고분산=강한 neutral 수축) + OOD regime 서 conservative weight.

### S1 처리 (2026-06-22 — 대표님 결정=하이브리드, 구현완료)
- **결정**: 즉시 비활성 → WFA 게이트 → sign-off 후 재가동(하이브리드).
- **① interim 비활성**: `.env:61 SELF_EVOLUTION_SCHEDULER_ENABLED=0` (producer OFF, 데이터 위생 사전보호).
- **② WFA 게이트 구현**: `self_evolution.py:_walk_forward_gate` — purged walk-forward(event-interval purge)
  + train-only commit + **OOS 방향일치**(동일 산식 재적용, relative-mode 정확) + learned_as_of_ts stamp.
  설계=`WFA_GATE_DESIGN.md`. **Codex /codex-quant 2패스(thread 019eed8e): 설계 조건부yes→S0×2+S1 수정→구현
  sign-off yes.** pytest 5638 passed(신규 `test_self_evolution_wfa_gate.py` 10 + learner 4 갱신).
- **③ 재가동 대기**: `SCHEDULER_ENABLED=1` 은 **대표님 sign-off 후**(설계 §7 ⑦). 봇 ON 후 in-sample vs OOS PF
  격차 측정은 제일 마지막(설계결정엔 미사용 — design-first-data-last).

### 백로그
- ~~S1: weapon_weight WFA/OOS 게이트~~ ✅ 구현완료(sign-off 후 재가동) · CVaR 노출상한 · OOD shrinkage · action-proxy 경로 은퇴(net-R 통합). 나머지 codex_required/Stage2.
