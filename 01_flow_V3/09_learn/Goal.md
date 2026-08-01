---
type: design
status: active
updated: 2026-07-16
component: 09_learn
tags: [crypto, flow_v3, goal, learn, validation, anti-overfit]
authority: final-form Goal
code_target: 00_auto_trade/src/auto_trade/learn/
---

# 09_learn - Goal

## 0. 한 줄

**04-08의 결정·주문·체결·관리를 시점 정직한 불변 사건 원장으로 보존하고, 모든 시도와 비용을 포함한
검증으로만 숫자 parameter prior를 교체하는 유일한 학습층.**

학습은 실시간 주문 권한이 없고, mainnet/live/real 거래는 어떤 통계 결과로도 승인할 수 없다.

## 1. 두 plane

### Evidence plane

```text
Decision/Scenario/Thesis/Approval/Order/Fill/Manage events
                     |
             append-only RawEventLedger
                     |
      causal joins / position reconstruction / hygiene
                     |
        immutable Feature/Outcome/Attribution tables
```

### Experiment plane

```text
Hypothesis + frozen AcceptanceSpec + TrialLedger
                     |
       nested purged walk-forward / replay / shadow
                     |
 DSR + PBO + FDR + block bootstrap + stress/capacity
                     |
   ACCEPT_NUMERIC_PRIOR | REJECT | INCONCLUSIVE
```

실험 결과는 allowlisted 숫자 설정 후보만 만든다. 전략 코드, pipeline, risk hard cap, endpoint, kill, mainnet
제약을 자동 변경하지 않는다.

## 2. 사건 계약

모든 사건은 다음 공통 envelope를 가진다.

```text
event_id, event_type, schema_version
event_time, observed_at, ingested_at, available_at
frame_id, decision_id, scenario_id, thesis_id, strategy_id
position_id, approval_id, reservation_id, client_order_id, venue_order_id
source, source_sequence, payload_digest, prior_event_id
code_version, policy_version, model_version, config_digest
```

- `available_at` 이후에만 feature로 사용할 수 있다.
- correction은 과거 row 수정이 아니라 superseding event다.
- raw event 삭제·승패 재분류·누락 보정으로 성과를 미화하지 않는다.
- secret, credential, signature, raw private header는 schema 수준에서 거부한다.

## 3. position reconstruction과 R

단일 reconstructor가 fill delta, fee, funding, realized/unrealized PnL, position quantity, initial/blended geometry를
재생한다.

```text
net_pnl = gross_realized_pnl - fees - funding - modeled/realized execution costs
strategy_R = net_pnl / initial_strategy_risk_cash
execution_R = net_pnl / current_blended_risk_basis
```

gross R과 net R을 섞지 않는다. external close, stale entry, inferred close, unmatched fill은 품질 flag로 격리하고
분모에서 조용히 제외하지 않는다. inclusion/exclusion count와 PnL 합을 reconciliation report에 남긴다.

## 4. 귀속 cell

기본 key는 다음이다.

```text
strategy_id x blueprint/scenario x manage_situation/action
x regime x side x liquidity_state x event_state x fill_quality
```

grade/confluence는 설명 feature일 뿐 독립 경제 edge로 간주하지 않는다. 셀이 희소하면
trade -> strategy -> family -> regime의 계층 shrinkage를 사용하고 raw cell과 pooled estimate를 함께 보고한다.
각 estimate는 n_raw, n_eff, 기간, regime coverage, mean/median net_R, LCB/UCB, payoff, PF, turnover, fill rate,
capacity와 provenance를 가진다.

## 5. TrialLedger와 anti-overfit

실험 전에 기록한다.

- hypothesis id와 경제적 근거
- 변경 가능한 parameter와 고정 parameter
- 데이터 universe/기간/as-of cutoff
- objective와 frozen AcceptanceSpec
- purge horizon 근거, embargo, fold schedule
- candidate/trial 수와 유사 trial cluster
- random seed, code/data/config digest
- untouched final holdout id와 사용 예산

실패 trial도 삭제하지 않는다. 명시 grid뿐 아니라 사람이 본 대안, LLM 제안, 재실행도 trial count에 포함한다.

## 6. 검증 절차

1. schema/hygiene/reconstruction parity
2. nested purged walk-forward: inner tuning, outer unbiased evaluation
3. overlapping label/holding horizon 이상 purge + embargo
4. untouched final holdout은 후보 선택 완료 후 1회 사용, 실패 후 재튜닝하면 새 연구 campaign
5. DSR로 multiple testing·non-normality 보정
6. PBO/CSCV로 in-sample winner의 OOS 열화 측정
7. BH-FDR로 cell/factor 다중가설 보정
8. stationary/block bootstrap으로 autocorrelation과 cross-asset 동시성을 보존한 CI
9. fee/funding/spread/impact/latency/fill/capacity stress
10. regime×side별 보고와 worst-cell/tail review

bootstrap은 데이터 양을 늘리지 않는다. n_eff와 실제 기간/독립 event 수가 부족하면 INCONCLUSIVE다.

## 7. frozen AcceptanceSpec

campaign 시작 전에 exact 값과 방향을 고정한다. Stage-1 기본 계약은 다음을 모두 요구한다.

- `net_R_LCB > 0`, `PF_LCB > 1`
- DSR probability >= 0.95, PBO <= 0.20, BH q <= 0.05
- minimum n_eff와 minimum calendar/regime coverage 충족
- max drawdown/expected shortfall/drawdown duration이 06 hard ceiling 안
- payoff, turnover, fill rate, implementation shortfall, capacity 보고
- base cost와 stressed cost 모두 통과
- core regime×side cell에 치명적 음의 LCB 없음; 미관측 deployment cell은 tradeability 제한
- baseline 대비 개선이 outer folds와 untouched holdout에서 같은 방향

위 값은 초기 보수적 AcceptanceSpec prior다. campaign 중 바꾸면 기존 trial은 해당 spec의 결과로 남기고 새
campaign id를 발급한다. 어떤 통과도 수익 보장이나 mainnet 승격을 뜻하지 않는다.

## 8. parameter promotion

```text
PROPOSED -> REPLAY_VALIDATED -> SHADOW_CANDIDATE
         -> TESTNET_ELIGIBLE -> NUMERIC_PRIOR_ACCEPTED
```

- public mainnet market-data replay/shadow와 Binance testnet만 허용한다.
- strategy ON/OFF와 numeric threshold/weight/cost model만 allowlist.
- risk hard cap, endpoint allowlist, architecture, order path는 immutable.
- promotion artifact는 parameter name, old/new, bounds, evidence ids, AcceptanceSpec result, effective_at,
  expiry/review date를 갖는다.
- runtime 자동 적용은 10의 explicit version activation transaction을 거치며 silent mutation은 없다.

## 9. LLM review

LLM은 evidence bundle을 요약하고 hypothesis/오류 후보를 제안할 수 있다. 통계 계산, label, acceptance,
parameter activation 권한은 없다. prompt/raw/parsed/version을 보존하고 같은 evidence로 replay 가능해야 한다.

## 10. lookahead S0 방어

1. event/observed/ingest/available clock 분리
2. feature는 decision `available_at` cutoff로 point-in-time join
3. label horizon과 holding overlap purge
4. final-close KST 배정과 funding settlement 시점 고정
5. initial entry/stop/thesis는 immutable, 사후 blended 값으로 덮지 않음
6. shadow markout은 running mark만 사용, 미래 high/low 사용 금지
7. correction/backfill은 원 decision 당시 available 여부를 보존
8. trial/holdout access append-only audit

## 11. 불변식

1. lookahead와 future leakage 0.
2. raw evidence 수정·은폐 삭제 0.
3. 모든 trial과 holdout access 기록.
4. net 성과에 fee/funding/execution cost 포함.
5. venue/model/version 혼합 시 명시적 stratification.
6. sparse cell을 확정 edge로 승격하지 않음.
7. LLM/learning의 주문·hard guard 변경 권한 0.
8. mainnet/live execution promotion 0.
9. secret 로그 0.
10. 전략별 별도 학습 order path 0.

## 12. 완성 조건

> 2026-08-01 실물 동기화 감사: 09는 문서가 오히려 **낙관 대비 정확**한 층 — 미체크 다수가 진짜 미구현이다(plan §1 선언 9파일 미생성: reconstruct·metrics·folds·multiple_tests·bootstrap·stress·promotion·llm_review·reports). 증거: `pipeline/results/session_20260801_flowv3_checkbox_realsync.md`

- [x] immutable event envelope/ledger와 correction chain — `learn/events.py`(4 clocks·secret 거부)·`ledger.py:62,178`(InMemory+Sqlite WAL) + `test_events_ledger.py`
- [~] deterministic position reconstructor/accounting reconciliation — 회계 정합·fee 이중계상 방지·funding 실재; 잔여: 전용 `reconstruct.py`·품질 flag 4종·reconciliation report
- [~] point-in-time feature/outcome attribution — attribution·PIT 필터·PIT kill join 실재; 잔여: `point_in_time.py` 호출부 0(미배선)·다차원 셀
- [x] trial/holdout ledger와 frozen AcceptanceSpec — ✅2026-08-01 완결: `SqliteTrialLedger` durable(재시작 후 spent 유지 회귀 잠금) + acceptance 3결함(int-isfinite 우회·ES 하한·insufficient 단락) 동시 봉합
- [~] nested purged WFA, DSR/PBO/FDR, block bootstrap — 셀 졸업용 walk-forward만 실재; DSR/PBO/BH-q **계산기 부재**(acceptance는 값 소비만)·folds/multiple_tests/bootstrap 미생성
- [~] regime×side×liquidity×event×fill-quality reporting — CellKey 4축+liquidity lookup 실재; `event_state`·`fill_quality` 축 코드 0건(5축 미완)
- [~] cost/capacity/fill stress and n_eff — `effective_n.py` 보수적 min 실재+테스트; `stress.py`·capacity curve 부재
- [~] numeric parameter proposal/promotion schema — record-only 승인큐(`graduation_proposals.py`) 실재; 5단계 promotion 상태기계·artifact·10 activation 부재
- [ ] LLM review bounded/replayable — `llm_review.py` 미생성
- [x] deliberate lookahead/hygiene/property tests — 의도적 누설·secret 위생·시계 역전·격리·PIT 경계 테스트 전부 실재(`test_acceptance_trials_pit.py:90` 외 5파일)

