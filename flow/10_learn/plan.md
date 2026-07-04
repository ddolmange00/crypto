---
type: design
status: active
updated: 2026-07-04
component: learn
tags: [crypto, learn, plan]
---

# 10_learn — 작업 계획

> `structure.md` = 최종 형태 권위. 이 파일 = 거기 도달하는 작업 계획(날짜 누적).

## 개편 슬라이스
1. **봉합 선행(귀속 오염 방지 — 개편 착수 전 필수)** — ①TrendInitiation roster 반쪽 등록 봉합(신호엔진 roster 드리프트) ②전략B default-OFF 3종 정리. 이 상류 무결성이 없으면 by_strategy 귀속이 오염(§7 latent_coupling).
2. **성과→전략 되먹임 루프 신설(피드백2)** — `data_rollup`에 **by_strategy net-R** + **승격 코호트별(pre/post promotion)** 차원 추가. 원천(`promoted_at`)은 브로커·position_monitor·style_manager·triple_barrier에서 영속되나 집계 부재 → 집계 신설 후 04_strategy 레시피 파라미터로 되먹임.
3. **WFA 게이트 재가동(대표님 sign-off 대기)** — `self_evolution.py:_walk_forward_gate` 구현 완료·interim 비활성(`CRYPTO_SELF_EVOLUTION_SCHEDULER_ENABLED=0`). 봇 ON 후 in-sample PF vs OOS PF 격차 측정은 제일 마지막(설계결정엔 미사용).

## 완료 이력 (미러 스윕 #14·#15 — 2026-06-22)
- **review/ 감사완료**: S0(lookahead)=0 · S1(survivorship/net-R)=0. 자급 3렌즈(attribution+cohort / shadow+calibration+rollup / hygiene+proposer+review) + 리드 직접 read + Codex /codex-quant(thread 019eec66) 독립확인.
  - 보완 3건(learning-loop 하드닝, 전부 observe-safe): ①`_TS_FUTURE_GRACE_SEC=2.0` 단일 상수화(구 120s 측정-lookahead 재발 drift 차단) ②`data_rollup` win=net 기준(gross small-win 낙관오염 제거) ③`engine_health` 주석 정정(get_stats_by_engine=gross avg_r). pytest 244 PASS.
- **ai_native/ 감사완료**: S0(lookahead+order-path)=0. self_evo=CLOSED net-R·watermark·bounded. LLM order-path=이중게이트·carve-out 미도달·no-retreat·HOLD fallback. Codex(thread 019eec88) 독립확인.
  - ⭐S1 적발(Codex, 자급 2렌즈 맹점): weapon_weight 자동학습 ARMED(.env override) + OOS/WFA 부재 = in-sample snooping. 대표님 결정=**하이브리드**(즉시 비활성 → WFA 게이트 → sign-off 후 재가동).
- **WFA 게이트 구현완료**: `_walk_forward_gate`(purged walk-forward, event-interval purge + embargo + train-only commit + OOS 방향일치 + learned_as_of_ts). Codex /codex-quant 2패스(thread 019eed8e·재검수)로 S0×2+S1 수정 후 sign-off yes. pytest 5638 PASS(신규 `test_self_evolution_wfa_gate.py` 10 + 회귀). ③ 재가동은 대표님 sign-off 후.

## 흡수 이력 (구 flow distill — 2026-07-04 재편)
- `learn/review/plan.md`·`research.md` — cohort net-R SSOT·survivorship 격리 3축·인과창 lookahead 가드·shadow forward sampling·감사 findings(S0/S1=0 + 보완 3건).
- `learn/ai_native/plan.md`·`research.md`(학습 부분) — self_evolution 3-loop·weapon_weight 학습·S1(ARMED·OOS 부재)·SOTA(FinPos CVaR·PPO bounded·embargo lookahead). ⚠️ LLM order-path 부분(orchestrator·action_executor 등)은 09_manage로 distill(본 컴포넌트는 학습만).
- `learn/ai_native/WFA_GATE_DESIGN.md` — weapon_weight WFA/OOS 게이트 v2 권위 알고리즘(event-interval purge·train-only·OOS 방향일치·env 튜너블·fail-closed).
