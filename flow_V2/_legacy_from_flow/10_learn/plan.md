---
type: design
status: active
updated: 2026-07-05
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
- ✅ **L3-b 학습 venue=paper 고정 (2026-07-06, 커밋 `b077637`)** — EV p_win(`win_prior`)·Kelly W(`trade_logger.get_pnl_r_history_by_signal`)가 `resolve_active_venue()`=런타임 binance_virtual(가짜SL testnet net-R, IMP-352)에서 학습하던 것을 신설 `ledger_venue.resolve_learning_venue()`(default **paper** 유효성과·env `CRYPTO_LEARNING_VENUE`·필터OFF=None)로 전환. 런타임/리포팅(dashboard·status)은 resolve_active_venue 유지. **2-lens 최중검수 ⭐T1 적발·봉합**: 라이브 Kelly=인스턴스 메서드(`trade_logger.py:1449`) 미전환→EV/Kelly 이원화 상존 → 인스턴스도 전환+가드테스트(런타임bv→학습paper 확증). S0=0, pytest 6011. ⚠️즉효 낮음(paper trend 표본 극빈→Kelly/EV 폴백, 데이터 축적하며 활성=Stage-2 정합). **⬜ T5 follow-up: 학습경로 venue 전수 통일** — self_evolution(weapon_weights)·data_rollup·attribution 등도 resolve_learning_venue로(현재 resolve_active_venue 유지=부분이원화, self_evo dry-run OFF라 무해; dry-run ON 켜기 전 선결).

## 흡수 이력 (구 flow distill — 2026-07-04 재편)
- `learn/review/plan.md`·`research.md` — cohort net-R SSOT·survivorship 격리 3축·인과창 lookahead 가드·shadow forward sampling·감사 findings(S0/S1=0 + 보완 3건).
- `learn/ai_native/plan.md`·`research.md`(학습 부분) — self_evolution 3-loop·weapon_weight 학습·S1(ARMED·OOS 부재)·SOTA(FinPos CVaR·PPO bounded·embargo lookahead). ⚠️ LLM order-path 부분(orchestrator·action_executor 등)은 09_manage로 distill(본 컴포넌트는 학습만).
- `learn/ai_native/WFA_GATE_DESIGN.md` — weapon_weight WFA/OOS 게이트 v2 권위 알고리즘(event-interval purge·train-only·OOS 방향일치·env 튜너블·fail-closed).

## 최종 아키텍처 정렬 (2026-07-05 전면 감사 — SYSTEM_FLOW_MAP Part B~D)

- **판정: 유지.** S5 by_strategy rollup = P3-2(전략 risk budget·성과→전략 되먹임의 데이터 선행). 봉합 선행(roster 드리프트) 우선순위 불변.
- **EV prior 검증 경로 확정(F2 종속 — 2026-07-05 판정)**: 백테가 EV 게이트(is_negative_ev)·risk_engine 미경유(해당 호출 grep 0건 실증 — grade/사이징 일부는 라이브 함수 공유) → **② "prior 검증은 메인넷-가격 페이퍼 라이브 cohort 로만" 계약을 현행 채택**(성능=메인넷-가격 페이퍼 도리와 정합). P4 최소 패리티 완성 시 ①(백테 검증)로 승격 — 그 전까지 백테 수치로 EV 파라미터 결정 금지(SYSTEM_FLOW_MAP 스파인 C 판정과 동일).
- **문서 교정 반영**: engine_params 는 죽은 store 아님 — `threshold_resolver.py` R10-4 가 `engine_params_store.get_override` 실소비(env/전략 override 부재 시 폴백, 비활성/미존재 시 None — 실코드 확인). 구 "삭제 or 배선 결정" backlog 는 "배선됨(R10-4)"으로 종결. WFA sign-off 대기 상태만 유지.
- **LLM lookahead 검수(09 공동)**: Profit Mirage 류 memorization·시점정합 교훈 → 우리 LLM 컨텍스트·회고 memory 의 시점정합을 `/deep-review learning-loop` 로 검수(S0 후보).
- **모델 티어**: rollup 스키마 설계 = Fable~Opus · 집계 구현 = Opus · 문서 교정 = Sonnet.
