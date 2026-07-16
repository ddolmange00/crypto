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

## 검수 결과 반영 (3채널 REFUTE — 그록·safety-auditor·quant-reviewer, 2026-07-16)

> 커밋 9ef201d 순수코어 대상 모델-독립 적대검수. lead 실코드 재대조 완료. **학습루프=최중검수(§5)** — 배선 시 `/deep-review learning-loop`+`/indie-review` 교차 필수.
> lookahead 렌즈: PIT 계약 자체(`point_in_time.py:41` `available_at<=decision_at`)는 **정확**(quant `rejected`). 문제는 미배선.

- [ ] **S0-uncertain PIT 미배선 (lookahead 차단 계약 공허)** (`learn/point_in_time.py` 호출부 0, `learn/__init__.py` 미export) — `latest_available` 계약은 정확하나 **아무도 안 부름** = 미래차단 강제 없음. 오늘은 학습 미가동이라 오염 불가 but 보호도 0. → 학습 배선 시 실제 게이트에 결합 + 재검수(최고가치 `/deep-review learning-loop` 타깃). (quant S0-uncertain)
- [ ] **S2 holdout 단일접근 가드 프로세스메모리** (`learn/trials.py:66-71,108-109`) — InMemory dict, 재시작시 리셋 → 홀드아웃 무제한 접근. AcceptanceSpec의 PBO/DSR 의미가 여기 의존. → 영속 원장. (quant S2-10)
- [ ] **S2 insufficient인데 REJECT 확정** (`learn/acceptance.py:149-192`) — n_eff=5도 rejected 먼저 평가 → INCONCLUSIVE 아닌 **REJECT**(신뢰 하한 미달인데 전략 판정 주장). → insufficient 단락(base-rate first, thinking-bayesian). (quant S2-11)
- [ ] **S3 isfinite 우회** (`learn/acceptance.py:121-125`) — `isinstance(value,int)`면 isfinite 스킵, float 필드에 int 전달시 검증 우회. → 타입 정규화. (quant S3-4)
- [ ] **S1 음수 Expected Shortfall이 ACCEPT** (`learn/acceptance.py:99-133,143-196`) — `expected_shortfall_r=-999`가 finite 검사만 통과하고 상한 비교에서 우수한 값처럼 처리 → 다른 지표 통과 시 `ACCEPT` 재현. → ES 부호·하한 계약 강제. (codex 4번째 채널, 2026-07-16)
