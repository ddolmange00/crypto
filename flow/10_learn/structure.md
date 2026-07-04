---
type: design
status: active
updated: 2026-07-04
component: learn
tags: [crypto, learn, review, attribution, cohort, rollup, self-evolution, wfa, restructure]
---

# 10_learn — 구조도

> 성적표·학습·성과 되먹임의 **단일 집계·귀속 SSOT**. 10-컴포넌트 재편(마스터맵 = `pipeline/tasks/2026-07-04_flow_10component_restructure.md`)의 10번(마지막). 이 파일 = 이 컴포넌트의 최종 형태 권위(plan=계획, research=근거).

## 1. 역할 (답하는 유일 질문)
"방금 끝난 매매들이 **어떤 전략·스타일·승격 코호트에서 얼마의 net-R을 냈고, 무엇을 갱신해야 하는가?"** — 청산 결과를 충실히 수집·귀속·집계해 **국면 레시피 파라미터로 되먹인다.** 결정·진입은 하지 않는다(그건 04·05·07·08·09). 학습은 항상 **결정시점 이후 데이터를 소비하지 않는다(lookahead=S0, 불가침)** — 학습 오류는 파라미터 오염을 거쳐 전 엔진으로 번진다.

## 2. 입출력 계약
- 입력: 청산 완료 포지션(trade_logger BUY-SELL pair) + 진입 시점 결정 메타(decision_id·style·strategy 태그·promoted_at) + shadow 가상신호 로그. 상류 = 09_manage(청산 실행)·07_entry(결정 로깅)·08_risk(사이징 원천).
- 출력: ①cohort net-R 성적표(스타일별·**전략별(by_strategy)**·**승격 코호트별**) ②엔진별 귀속(attribution) ③weapon_weight 갱신(WFA 게이트 통과분만) ④파라미터/임계 제안(advisory) ⑤일일 rollup archival.
- 생산자→소비자: `position_reconstructor.reconstruct_positions()`(net-R SSOT) → `data_rollup`·`attribution`·`self_evolution`·`engine_health`·Kelly가 소비. **로컬 재계산 금지** — cohort 성과는 항상 `build_learning_positions(apply_fill_guard=True)` 경유. 되먹임: weapon_weight → 04_strategy·05_scenario 후보 boost, 임계 제안 → 07_entry/08_risk(human gate).

## 3. 결정 기준
- **net-R SSOT**: cohort 성과 = `r_multiple_net`(fee 반영, 진입시점 `initial_entry`/`initial_stop_loss` 기준). close-row gross 학습 누수 금지.
- **survivorship 격리 3축**(`apply_fill_artifact_guard`): entry_stale_fake_win=전량제외 / external_close_estimate=occurrence 보존·net_r 제외 / fill-artifact(|worst_fill_vs_trigger_bps|>임계)=제외.
- **lookahead 인과창 가드**: decision↔outcome join = `−_TS_FUTURE_GRACE_SEC(2.0) ≤ (open_ts − decision_ts) ≤ ts_lookback`. outcome은 매칭 *후*만 읽음.
- **weapon_weight 자동학습 = WFA 게이트**(§6 최중검수): purged walk-forward(event-interval purge + embargo 24h) + train-only commit + OOS 방향일치 + `learned_as_of_ts` stamp. 게이트 실패 = mutation skip(fail-closed). 재가동은 **대표님 sign-off 후**.
- **auto-apply 경계**: Loop A(weapon_weight, bounded)=완전자동(WFA 게이트 통과 시). Loop B(파라미터)=backtest+WFA 후. Loop C(LLM 소견)=human gate.

## 4. 하위 모듈 (최종 형태)
- cohort net-R SSOT — position_reconstructor · trade_logger · trade_journal · epoch_metrics · ledger_venue
- 귀속·캘리브레이션 — attribution · confidence_calibration · feature_ic · engine_health · growth_metrics · ci_stats
- shadow 가상추적 — shadow_runner · shadow_preset_runtime · maker_shadow · mfe_path_observer · reversal_bypass_shadow
- 데이터 라이프사이클 — data_rollup(**by_strategy·승격 코호트 차원 추가 = 개편 핵심**) · archive_jsonl · critical_data_backup · trade_log_reader
- 위생·리뷰·제안 — mistake_ledger · improvement_proposer · small_alt_promotion · daily_self_review · weekly_review · response_log · llm_trade_reviewer
- 자가발전(WFA 게이트) — self_evolution · weapon_weights_store · weighted_aggregator · self_evolution_scheduler · threshold_advisor · threshold_auto_apply
- 실험 큐·운영 — policy_experiment_queue · backtest_queue · paired_challenger[걸침 infra/policy] · boot_audit_hook · orphan_closer · a5_positioning_observe · entry_decision_codec · version_log

## 5. 현재 구현 파일 매핑 (조사 근거 = engine 46 귀속)
> LLM 동적관리 order-path(orchestrator·action_executor·llm_client·llm_reviewer·context_builder·schemas)는 물리적으로 `learn/ai_native/`에 거주하나 **주 소속 = 09_manage**(LLM→주문 실행 경로) → [걸침 09_manage]로 표기, 본 컴포넌트는 학습 부분만 소유.

| 파일 | 역할 | 태그 |
|---|---|---|
| `engine/learn/review/position_reconstructor.py` | net-R cohort SSOT (survivorship 격리 3축) | ★ 학습 진입점 |
| `engine/learn/review/trade_logger.py` | BUY-SELL pair/pnl SSOT | |
| `engine/learn/review/trade_journal.py` | JSONL 이벤트 저널 | |
| `engine/learn/review/epoch_metrics.py` | build_id epoch 귀속(시간순) | |
| `engine/learn/review/ledger_venue.py` | venue별 ledger | |
| `engine/learn/review/attribution.py` | 엔진별 성과 귀속(EXACT decision_id + 인과창 fuzzy) | ★ 귀속 |
| `engine/learn/review/confidence_calibration.py` | conviction 예측↔outcome 캘리브레이션 | |
| `engine/learn/review/feature_ic.py` | feature IC 측정 | |
| `engine/learn/review/engine_health.py` | 엔진 health(mean<floor suppress) | ⚠️ get_stats_by_engine=gross avg_r(주석) |
| `engine/learn/review/growth_metrics.py` · `ci_stats.py` | 성장지표 · 부트스트랩 CI(LCB) | |
| `engine/learn/review/shadow_runner.py` · `shadow_preset_runtime.py` · `maker_shadow.py` | 가상신호 MFE/MAE(ledger-only) | |
| `engine/learn/review/mfe_path_observer.py` · `reversal_bypass_shadow.py` | MFE 경로 observe · 우회 shadow | |
| `engine/learn/review/data_rollup.py` | 일일 rollup 집계(archival) | ⭐ **by_strategy·승격 코호트 차원 부재 = 개편 대상** |
| `engine/learn/review/archive_jsonl.py` · `critical_data_backup.py` · `trade_log_reader.py` | 아카이브 · 백업 · 로그 리더 | |
| `engine/learn/review/mistake_ledger.py` | 실수 ledger(fill-artifact 위생=reconstructor 가드 재사용) | |
| `engine/learn/review/improvement_proposer.py` · `small_alt_promotion.py` | 제안 · 승격(observe-only) | |
| `engine/learn/review/daily_self_review.py` · `weekly_review.py` | 자가리뷰(read-only) | |
| `engine/learn/review/response_log.py` · `llm_trade_reviewer.py` | LLM 응답 로그 · 매매 리뷰 | |
| `engine/learn/review/self_evolution_scheduler.py` | auto-apply 스케줄러 경계(default OFF interim) | |
| `engine/learn/review/policy_experiment_queue.py` · `backtest_queue.py` | 정책 실험 큐 · 백테 큐 | |
| `engine/learn/review/boot_audit_hook.py` · `orphan_closer.py` · `a5_positioning_observe.py` · `entry_decision_codec.py` · `version_log.py` | 부팅 감사 · orphan 청산 · 포지셔닝 observe · 결정 코덱 · 버전 로그 | |
| `engine/learn/ai_native/self_evolution.py` | ★ weapon_weight 학습(net-R→Δ, WFA 게이트, watermark) | ★★ §6 최중검수 |
| `engine/learn/ai_native/weapon_weights_store.py` | weight 영속+적용(learned_as_of_ts stamp) | |
| `engine/learn/ai_native/weighted_aggregator.py` | weapon×tier 점수 boost(cap 2.0) | |
| `engine/learn/ai_native/threshold_advisor.py` | 게이트 임계 제안(advisory) | |
| `engine/learn/ai_native/threshold_auto_apply.py` | 임계 .env 자동수정(코드 present·runtime dead) | [shim성 dead] |
| `engine/learn/ai_native/entry_parameter_policy.py` | LLM 진입 SL/TP 조정(bounded·W3 dead-link) | [걸침 07_entry] |
| `engine/learn/ai_native/quant_collector.py` · `event_collector.py` · `scenario_analyzer.py` · `signal_score_cache.py` · `snapshot_builders.py` · `trigger_scorer.py` · `dynamic_universe.py` | 수집·분석(학습 입력 컨텍스트 빌더) | 일부 [걸침 09_manage] LLM 관리 컨텍스트 |
| `engine/infra/policy/paired_challenger.py` | 챌린저 A/B(현/도전 파라미터 병렬) | [걸침 infra/policy 폴더 거주] |
| `engine/learn/ai_native/orchestrator.py` · `action_executor.py` · `llm_client.py` · `llm_reviewer.py` · `context_builder.py` · `schemas.py` | LLM 동적관리 order-path | [걸침 09_manage] 주 소속=관리 실행 |

## 6. 개편 방향
- **개편 핵심 = 성과→전략 되먹임 루프 신설(피드백2).** 현재 `data_rollup`은 스타일 축 rollup만 — **by_strategy 차원 부재**. 원천 데이터(`promoted_at`는 브로커·position_monitor·style_manager·triple_barrier에서 영속되나 집계 부재). 개편: S5 rollup에 **①전략별(by_strategy) net-R ②승격 코호트별(pre/post promotion)** 차원 추가 → 04_strategy 레시피 파라미터 갱신으로 되먹임.
- ⚠️ **봉합 선행(귀속 오염 방지, 개편 착수 전 필수)**: ①**TrendInitiation roster 반쪽 등록**(신호엔진 roster 드리프트) ②**전략B default-OFF 3종**. 이 상류 드리프트 위에서 by_strategy 귀속이 돌면 성적표 자체가 오염(§7 latent_coupling).
- WFA 게이트(`self_evolution.py:_walk_forward_gate`)는 구현 완료·interim 비활성 — **재가동은 대표님 sign-off 후**(WFA_GATE_DESIGN §7 ⑦).
- 백로그(observe-safe, 봇ON 후): as-of watermark(purged WFA 경계 감사)·survivorship 노출도 메트릭(`n_excluded_by_guard`)·per-engine net-R 부트스트랩 CI(engine_health mean<floor에 ci_stats LCB 재사용)·exit-fill artifact 위생 확장(mistake_ledger).

## 7. 연결
- 상류: 09_manage(청산 결과) · 07_entry(decision 로깅·style/strategy 태그) · 08_risk(사이징 원천).
- 하류(되먹임): 04_strategy(레시피 파라미터·weapon_weight boost) · 05_scenario(후보 boost) · 07_entry/08_risk(임계 제안, human gate).
- **latent_coupling 주의(PRINCIPLES §3-J)**:
  - **성과 귀속이 신호엔진 roster 드리프트 위에서 돌면 귀속 오염** — TrendInitiation이 roster에 반쪽만 등록되면, 그 엔진의 net-R이 by_strategy 성적표에서 누락·오귀속되어 **성적표 신뢰성이 상류(04_strategy roster·config/strategies.py 등록 무결성)에 결합**된다. 성적표가 신호를 못 받는 게 아니라 *틀린 신호*를 준다.
  - **승격 코호트도 진입 style 태그 ↔ 실제 보유 style 불일치 시 오염** — 09_manage에서 단타↔스윙 양방향 전환이 일어나면 진입 시점 style 태그와 청산 시점 실제 보유 style이 어긋난다. 승격 코호트 rollup이 진입 태그로만 분류하면 전환된 포지션이 오분류되어 **승격 효과 측정이 관리층(09) 전환 로직의 태그 관통 무결성에 결합**된다.
  - 물리 거주 걸침: `paired_challenger`(infra/policy) · LLM order-path 6파일(learn/ai_native이나 09_manage 소유) — 소유 경계를 문서로 명확히(학습 집계·귀속=learn, LLM→주문 실행=manage).
