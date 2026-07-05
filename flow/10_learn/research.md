---
type: research
status: active
updated: 2026-07-05
component: learn
tags: [crypto, learn, research]
---

# 10_learn — 자료조사·근거

> 성적표·학습·성과 되먹임의 설계 근거(lookahead·survivorship·overfitting 방지 SOTA + 실코드 감사). 실코드·문헌·백테 근거 누적.

## 학습루프 SOTA (lookahead / survivorship / overfitting)
- ⭐**3대 백테 거짓**(Tessera): survivorship(죽은 표본 소멸)·look-ahead(없던 데이터 사용)·overfitting — 셋 다 수익 *과대*. 단 하나만 있어도 라이브 대비 2배 부풀림.
- **look-ahead 함정**: as-reported vs 개정값, intraday(신호=종가 → 같은 봉 체결=누설), 같은 봉 signal+fill. 수정 = 모든 데이터에 *as-of timestamp*(release date).
- **purged WFA**(López de Prado): rolling train→forward + purge gap(경계 lookback overlap·state-carryover 누수 차단) + pass/fail 게이트 + catastrophic-veto. path-dependent 전략은 naïve split이 낙관편향.
- **PBO/CSCV/Deflated Sharpe**: optimiser 자체를 검정(선택편향 보정). 단 lookahead-leakage는 별도(WFC가 안 잡음).
- **PPO alpha weighting**(2509.01393): LLM-생성 alpha 가중을 PPO로 동적최적, weight ∈[-1,1] bounded. "signals formed strictly *prior to* return realization, avoiding look-ahead bias."
- ⭐**Agentic Trading**(2605.19337): look-ahead in text — news timestamp=발행시각이지 가용시각 아님 → ingestion-lag/**embargo** 강제. search-based overfitting(MCTS/ToT 다중검정) → walk-forward·plan freeze before OOS.
- **FinPos**(2510.27251): CVaR 기반 단일거래 노출 상한. **FineFT**(2512.23773): OOD 탐지(VAE)→conservative policy.

## cohort net-R SSOT 근거 (실코드 감사, S0/S1=0)
- **cohort SSOT** = `reconstruct_positions(trades, venue)` → CleanPosition. **closed만**(opener.pair_id None→open_partials 제외, P&L 미확정). `r_multiple_net` = (net pnl)/(initial_risk), **진입시점 initial_entry/initial_sl 기준**(진입후 SL 이동 미오염). `build_learning_positions(apply_fill_guard=True)` = 학습 cohort SSOT(전 소비처 경유).
- **survivorship 격리 3축**(`apply_fill_artifact_guard`): ①entry_stale_fake_win(가짜 0분 TP1)=occurrence 전량제외 ②external_close_estimate(추정 외부청산)=occurrence 보존·net_r 제외 ③is_fill_artifact(|worst_fill_vs_trigger_bps|>임계)=제외.
- **인과창 lookahead 가드**: decision↔outcome join `signed = open_ts − decision_ts`, `−_TS_FUTURE_GRACE_SEC(2.0) ≤ signed ≤ ts_lookback` — 체결後 로깅된 decision을 미래 매칭(측정 lookahead)하는 것 차단. outcome(net_r)은 매칭 *후*만 읽음. (구 120s=2분後 매칭 누설 audit S1 수정됨.)
- **shadow forward sampling**: 가상신호 MFE/MAE = 매 refresh 현재 mark running max/min(forming-bar/미래 candle 아님). horizon close=경과시간. would_pnl_pct(gross)·would_net_pnl_pct(−roundtrip cost) 둘 다 기록. ledger-only(submit=0).

## self_evolution / weapon_weight 학습 근거
- `run_evolution_from_trades` → reconstruct_positions(CLOSED net-R) → clean_stats_by_cell → engine별 LCB(z=1.645) → **LCB>0만 upweight** + shrinkage(k=20) + Δcap 0.05 + clamp[0.3, 1.7]. IMP-307 evidence-digest watermark(동일 closed-trade 재학습 skip). → weapon_weights.json 영속(scheduler=non-dry 시).
- **S1(Codex 적발)**: weapon_weight는 rolling cohort의 실현 net-R(shrunk LCB)에 *in-sample 적합*. OOS holdout/purged WFA 부재 → 일반화 검증 불가(noise-fitting vs signal 구분 불가) + self-confirming(상향엔진이 더 거래→다음 cohort 지배). strict lookahead S0는 아님(학습입력=close_ts<적용시점). 데이터 위생(snooping) 위반=S1.
- 기존 완화(불충분): shrinkage·LCB·Δcap·bounded·watermark = 편향의 *크기·속도*만 제한, *방향*(self-confirming 선택)은 미해소.

## WFA 게이트 알고리즘 근거 (WFA_GATE_DESIGN v2 — Codex 2패스 반영)
- 학습 대상 = 엔진별 net-R expectancy의 단조변환(weight = clamp(1 + gain·shrunk(LCB_relcentered))). → OOS 검증 질문 = "train fold에서 추정한 엔진별 net-R edge가 OOS fold에서도 지속되나?" counterfactual 선택 replay 없이 측정 가능(후보집합 과거로그 불필요).
- **event-interval purged split**: t_cut = close_ts (1−OOS_FRAC) 분위수; embargo=24h; train={cdt≤t_cut}, oos={odt>oos_start AND cdt>t_cut}. inverted-interval(cdt<odt=손상) drop.
- **방향일치(하드)**: train_deltas vs oos_deltas(동일 산식 min_cell_override=MIN_OOS 재적용), `sign(oos_delta)==sign(train_delta)`만 keep(relative-centering에서 delta=상대순위라 avg≤0 비대칭 검증은 정당 하향 오veto → 방향일치로 교체).
- **fail-closed**: 빈 fold/증거부족 → mutation skip. watermark digest = 실제 mutation 시에만 저장(gate veto 미오염, deadlock 방지). `persisted: bool`로 delta=0 오기록 방지.
- **env 튜너블(문헌 prior 기본값, 데이터 튜닝은 제일 마지막)**: OOS_FRAC=0.30 · MIN_OOS=10 · EMBARGO_HOURS=24 · z=1.645(in-sample LCB와 동일 SSOT). WFA on/off 토글 없음(구식 snooping 경로 재노출 금지; OOS_FRAC=0=무mutation=안전정지지 구식복귀 아님).

## 개편 근거 (성과→전략 되먹임 — 피드백2)
- 현재 `data_rollup`은 스타일 축 rollup만 — by_strategy·승격 코호트 차원 부재(0-A 확인: `data_rollup.py`에 `by_strategy`/`promoted_at` 집계 grep 0건). 원천 `promoted_at`은 브로커·position_monitor·style_manager·triple_barrier에서 영속되나 집계 없음.
- ⚠️ **귀속 오염 선행조건**: TrendInitiation roster 반쪽 등록·전략B default-OFF 3종 → 이 상류 드리프트 위에서 by_strategy 귀속이 돌면 성적표가 *틀린 신호*를 준다(latent_coupling, structure §7).

## 미해결·후속 (백로그 — observe-safe, 봇ON 데이터 후)
- as-of watermark(EvolutionUpdate `learned_as_of_ts` stamp → 그 이후 진입에만 적용됨을 감사, embargo 정신) — WFA 게이트에 반영됨.
- survivorship 노출도 메트릭(`n_excluded_by_guard` 노출 → cohort가 전체 몇%만 보는지 정량화).
- per-engine net-R 부트스트랩 CI(engine_health mean<floor 단순비교에 epoch_metrics ci_stats LCB 재사용 → 소표본 false-suppress 감소).
- exit-fill artifact 위생 확장(mistake_ledger가 entry_stale/external_close 2축만 — worst_fill_vs_trigger_bps IMP-337 미커버).
- CVaR 노출 상한(ADD/HEDGE, FinPos) · OOD 동적 shrinkage(FineFT) — 대부분 LLM order-path(09_manage) 걸침, codex_required.

## 2026-07-05 — 외부 SOTA 교차검증: 검증 규율 보강 (전면 감사 자료조사 트랙)

- **미검증 백테 주장 붕괴 실증(우리 WFA/OOS 규율의 외부 근거)**: LLM 트레이딩 실증 19편 중 time-consistent split 2편·거래비용 명시 1편·독립재현 0편, cutoff 이후 재평가 시 Sharpe 51~62% 붕괴(Profit Mirage), 다른 윈도우+비용 반영 시 부호 반전(FinMem +23%→−22%) — in-sample 수치를 load-bearing 하게 쓰지 않는 우리 규율(WFA 게이트·purged split·design-first-data-last)이 정확히 이 실패모드의 방어. 출처 = 09_manage/research.md 2026-07-05 절(동일 트랙, 중복 수록 안 함).
- **EV prior 검증 경로(F2 종속 — plan.md 참조)**: 백테가 라이브 결정 spine 미실행 상태에서 `win_prior` 를 백테로 검증 불가 — ① P4 백테 패리티 후 백테 검증 or ② "라이브 cohort 로만" 계약 명시 중 **명시 선택** 필요. 외부 합의(백테-라이브 패리티 표준)는 infra/backtest/research.md 2026-07-05 절.
- **LLM 컨텍스트 시점정합**: 기존 Agentic Trading embargo 서술(위 §학습루프 SOTA) 재확인 + Oracle Fallacy(회고 memory 가 미래 정보 포함) 구체 실증 추가 — `/deep-review learning-loop` 검수 항목으로 승격(S0 후보, 09 공동).
