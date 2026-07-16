---
type: implementation-plan
status: active
updated: 2026-07-16
component: 09_learn
code_target: 00_auto_trade/src/auto_trade/learn/
---

# 09_learn 세부 구현계획

## 1. 파일 구조

```text
00_auto_trade/src/auto_trade/learn/
  __init__.py
  events.py          canonical immutable event envelope/payload refs
  ledger.py          append/correction/dedup/read protocol
  reconstruct.py     order/fill/position/accounting replay
  point_in_time.py   available-at feature joins and time capsules
  attribution.py     multidimensional cells and quality flags
  metrics.py         net-R/PF/payoff/DD/ES/turnover/fill/capacity
  effective_n.py     temporal/cluster/overlap effective sample size
  trials.py          hypothesis, trial ancestry, holdout access ledger
  acceptance.py      frozen AcceptanceSpec and disposition
  folds.py           nested purged WFA/embargo
  multiple_tests.py  DSR/PBO/BH-FDR
  bootstrap.py       stationary/block bootstrap
  stress.py          cost/fill/capacity/regime stress
  promotion.py       allowlisted numeric prior artifact
  llm_review.py      bounded offline proposal/review schemas
  reports.py         immutable report manifests and exports
  ports.py           stores/data/version activation protocols
```

## 2. TDD 순서

### L1 event envelope/ledger

- timezone clocks and available ordering.
- deterministic event/payload ids, duplicate idempotency.
- correction chain instead of mutation.
- secret field rejection.

### L2 reconstruction

- partial/late/duplicate/out-of-order fill exactly once.
- fees/funding/realized PnL and quantity reconciliation.
- initial strategy R immutable, blended execution R separate.
- external/inferred/stale artifact flags.

### L3 point-in-time attribution

- future available feature deliberate leakage test.
- frame/decision/scenario/strategy/position joins.
- regime×side×liquidity×event×fill-quality cells.
- inclusion/exclusion conservation report.

### L4 metrics/n_eff

- net-R/PF/payoff/DD/ES/duration/turnover/fill/shortfall/capacity.
- overlapping positions, partial fills, correlated cluster n_eff.
- raw and pooled estimates with bootstrap LCB/UCB.

### L5 trial/AcceptanceSpec

- pre-registration and immutable spec digest.
- all candidate/retry/LLM proposal trial count.
- trial ancestry and data/code/config digest.
- final holdout one-use access transaction.

### L6 folds/lookahead

- nested purged WFA with holding/label horizon purge.
- embargo and KST final-close/funding boundaries.
- fold train/tune/test disjointness property tests.
- backfill/correction point-in-time parity.

### L7 DSR/PBO/FDR/bootstrap

- published toy examples/formula fixtures.
- correlated trial effective count.
- CSCV/PBO selection degradation.
- BH q-values and block bootstrap deterministic seeds/sensitivity.

### L8 stress/capacity

- fee/funding/spread/impact/latency multipliers.
- missed/partial/passive cleanup fill distributions.
- capacity curve and participation constraints.
- core regime×side worst-cell report.

### L9 promotion

- only allowlisted numeric parameter/strategy inclusion changes.
- hard cap/endpoint/order path mutation rejects.
- evidence/spec/version/expiry binding.
- no direct runtime write; 10 activation protocol only.

### L10 LLM/report/replay

- schema-bounded hypothesis/summary only.
- raw/parsed/clamp/version persistence.
- full report manifest reproduction.
- no broker/risk hard-policy imports architecture test.

## 3. 기존 파일 수정·삭제

1. `trade/learn/trade_logger.py`, `trade_journal.py`: canonical event adapter로 이동.
2. `position_reconstructor.py`: V3 order/fill event projector로 교체.
3. `data_rollup.py`, `archive_jsonl.py`: authoritative storage가 아닌 export/retention projection으로 변경.
4. `attribution.py`, `feature_ic.py`, `engine_health.py`: point-in-time multidimensional cell 계약으로 교체.
5. `trials_ledger.py`, `ci_stats.py`: all-trial/frozen-spec/holdout/n_eff 계약 추가.
6. `self_evolution.py`, scheduler, `threshold_auto_apply.py`, engine/weapon weight stores: 직접 적용 경로 삭제,
   promotion artifact producer로 통합.
7. AI Native reviewers: 주문/parameter write 제거, offline typed proposal만 유지.
8. legacy gross-R/hand join consumer는 reconstructor parity 이후 삭제.

삭제 조건: historical migration checksum, reconstruction/rollup parity, trial ledger import, holdout seal,
lookahead review, 10 activation integration, 대표님 cutover 승인 후다.

## 4. 상태

- [x] legacy learning assets/Goal contradiction 1차 감사
- [x] DSR/PBO/FDR/block-bootstrap 조사
- [x] point-in-time/trial/AcceptanceSpec 계약
- [x] L1 canonical event envelope/in-memory append-only ledger (4 clocks + Goal 공통
  decision/order/version references를 event identity에 결합, source-sequence alias 및 동일 event-id 내용 변조
  충돌 거부, `X-MBX-APIKEY`/Authorization 포함 secret alias 거부;
  durable adapter는 10과 통합 잔여)
- [ ] L2 reconstruction
- [~] L3 point-in-time attribution (`available_at` latest-value hard boundary 구현; multidimensional attribution 잔여)
- [ ] L4 metrics/n_eff
- [~] L5 trial/AcceptanceSpec (frozen spec digest, deterministic disposition, append-only trial,
  final holdout one-use 구현; durable ledger와 campaign ancestry/cluster count 잔여)
- [ ] L6 folds/lookahead
- [ ] L7 DSR/PBO/FDR/bootstrap
- [ ] L8 stress/capacity
- [ ] L9 promotion
- [ ] L10 LLM/report/replay
- [ ] legacy migration/delete

## 5. 검증

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/learn
PYTHONPATH=00_auto_trade/src python3 -m pytest -q \
  tests/auto_trade/learn tests/auto_trade/execute tests/auto_trade/manage
python3 -m compileall -q 00_auto_trade/src/auto_trade
rg -n 'submit_order|Broker|fapi\.binance\.com|api\.binance\.com' \
  00_auto_trade/src/auto_trade/learn
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/learn
```
