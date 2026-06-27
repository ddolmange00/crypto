# learn/review — 자료조사 · 감사 findings (날짜 누적)

> 미러 스윕 #14 leaf. engine 미러 = `engine/learn/review/` (~10,000 LOC, 25+ 파일). ★★learning_loop — §6: 변경/감사 **무조건 Codex+Quant**, **lookahead=S0**(학습오류→파라미터오염→전엔진오염).
> 권위: 진행/규칙 = `flow/MIRROR_SWEEP.md` / 완료보고서 = `flow/learn/review/plan.md`.
> 검수 = 자급 3렌즈(attribution·shadow·hygiene) + 리드 직접 read + **Codex MCP /codex-quant**(§6 강제, thread 019eec66).

---

## 2026-06-22 — ① 자료조사 (학습루프 / lookahead SOTA, exa)
- ⭐**3대 백테 거짓**(Tessera): survivorship(죽은 표본 소멸)·look-ahead(없던 데이터 사용)·overfitting — 셋 다 수익 *과대*. 단 하나만 있어도 라이브 대비 2배 부풀림.
- **look-ahead 함정**: as-reported vs 개정값, **intraday(신호=종가 → 같은 봉 체결 = 누설)**, 같은 봉 signal+fill. 수정 = 모든 데이터에 *as-of timestamp*(release date).
- **purged WFA**(AlgoXpert IS-WFA-OOS, López de Prado): rolling train→forward + **purge gap**(경계 lookback overlap·state-carryover 누설 차단) + pass/fail 게이트 + catastrophic-veto(kill/leverage). path-dependent(trailing/inventory) 전략은 naïve split 가 낙관편향.
- **PBO/CSCV/Deflated Sharpe**: optimiser 자체를 검정(선택편향 보정). 단 lookahead-leakage 는 별도(WFC 가 안 잡음).
- **CRYPTO 대조**: cohort SSOT = reconstruct_positions(close_ts 윈도우=outcome 확정 후), decision↔outcome 인과창 가드(2s grace), fill-artifact 위생 3축. SOTA 정렬 — 단 명시적 as-of watermark·purge-gap 은 미구현(아이디어).

---

## 2026-06-22 — ③④⑥ 정밀 감사 + 보완 (자급 3렌즈 + Codex MCP §6 강제)

### 결론: **S0 = 0 (lookahead HOLDS, Codex 확인) · S1 = 0 (survivorship/net-R SSOT HOLDS)**. ⭐**보완 3건**(Codex 권고 S2, 전부 learning-loop 하드닝·observe-safe).

### 안전 invariant (코드증명 — 자급 2렌즈 + Codex /codex-quant)
- ⭐**lookahead 0 (S0 최우선)**: ①reconstruct_positions 는 **closed 포지션만**(opener.pair_id None→open_partials 제외), r_multiple 은 진입시점 `initial_entry_price`/`initial_stop_loss` 기준(진입후 SL 이동 미오염), cohort window=close_ts(outcome 확정). ②attribution/calibration decision↔outcome join 은 **인과창 가드** `signed=(open_ts−decision_ts)≥−grace`(2.0s, 구 120s 누설 수정됨), outcome 은 매칭 *후* 만 읽음. ③shadow MFE/MAE=현재 mark running max/min(forward sampling, forming-bar 아님)·horizon close=경과시간. ④data_rollup=archival(live consumer 0)·close_ts==day 완료포지션만. **Codex 검수1 4축 HOLDS.**
- **survivorship 0 (S1)**: external_close=occurrence 보존·net_r 제외 / entry_stale fake-win=occurrence 제외 / fill-artifact 제외 — `apply_fill_artifact_guard(reconstruct_positions)` + `build_learning_positions(apply_fill_guard=True)` 가 전 학습 소비처(self_evolution·Kelly·weekly·engine_health·attribution·calibration) 경유. **Codex 검수2 HOLDS.**
- **net-R SSOT**: cohort 성과=`r_multiple_net`(fee반영). close-row gross 학습누수 0. mistake_ledger 위생=reconstructor 가드 재사용(Kelly/self_evo 동일).
- **observe-only**: review/ 25파일 전부 observe/ledger/proposal(자동 파라미터 변경 0). 유일 auto-apply=self_evolution_scheduler→weapon_weights(default OFF, **ai_native #15 코어**).

### ⭐ 보완 3건 (Codex 권고, 적용)
| # | 보완 | 이유 | 안전 |
|---|---|---|---|
| 1 | ⭐**future_grace 단일 상수화**(`_TS_FUTURE_GRACE_SEC=2.0`, confidence_calibration:join+run 2사이트 + attribution) | 구 120s 누설(측정 lookahead, audit S1)이 한쪽만 미래 편집으로 **재발 drift** 위험 → 단일 상수 참조 | 동일값(2.0) DRY, 행동무변경. anti-lookahead 하드닝 |
| 2 | **data_rollup win=net 기준**(would_net_pnl_pct, 없으면 wp−cost) | 구 gross wp>0 는 비용 후 음수 small-win 을 win 으로 셈(horizon-mode 서 would_tp1 dead→gross win-rate 낙관오염) | archival(live consumer 0)=행동안전. honest net metric |
| 3 | engine_health 주석 정정(get_stats_by_engine="close-row gross"→"reconstructor SSOT 경유하나 gross avg_r") | stale(IMP-305 리팩터). 단 "net-R 와 다름" 경고는 유효(gross avg_r 반환) | 주석만 |
- **Codex 재검수**: 3건 모두 Codex /codex-quant 가 명시 권고(thread 019eec66 검수3). pytest 244 PASS·grace 양 모듈 2.0 동기.

### 기타 (S2/S3 backlog)
- **S1-uncertain (Group C)**: mistake_ledger 위생이 entry_stale/external_close 2축만 — exit-fill artifact(worst_fill_vs_trigger_bps, IMP-337)는 미커버(pack trade dict 미직렬화). record-only advisory 라 결정 무영향, 데이터 축적 후 판정.
- **S2 (Group A/C)**: get_stats_by_engine fill-guard 미적용(표시전용 확인됨, 학습 소비 시 build_learning_positions 전환) · bot_app/commands_leaf.py:127 죽은 `added_ids` 키(queued_ids fallback, 표시전용).
- **S3**: improvement_proposer Phase 라벨 stale(skeleton-first 보드와 드리프트).

### 생성 아이디어
1. **as-of watermark (purged WFA 토대)**: EvolutionUpdate 에 `learned_as_of_ts`(학습입력 max close_ts) stamp → 그 이후 진입에만 적용됨을 감사(embargo 정신). 현재 evidence_digest 는 재학습만 막고 as-of 경계 미기록.
2. **survivorship 노출도 메트릭**: 격리(quarantine+3가드 제외) 비율을 clean_stats 에 `n_excluded_by_guard` 노출 → cohort 가 전체 몇%만 보는지 정량화.
3. **per-engine net-R 부트스트랩 CI**: engine_health 의 mean<floor 단순비교에 epoch_metrics ci_stats(LCB) 재사용 → 소표본 false-suppress 감소.

### 백로그
- as-of watermark·survivorship 노출도·net-R CI (observe-safe, 봇ON 데이터 후) · exit-fill artifact 위생 확장 · #15 ai_native(self_evolution weapon_weights=auto-apply 코어, lookahead 별도 감사 — §6 최중량).
