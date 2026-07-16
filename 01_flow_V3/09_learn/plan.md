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

## 3-part 설계 반영 (2026-07-17 — 부트스트랩 졸업 판정 소유, lead 실코드 재검증)

> 핵심 판정: events/ledger/PIT/trials/acceptance 5파일 = KEEP+FIX(계약 정확, 배선·강제 부재). plan §1의 attribution/effective_n/folds/… = 통째 미생성(신설 자리). `EventEnvelope`에 regime/side/liquidity/style **없음**(lead 확인 — 셀 축은 PIT join으로 파생). **★설계 확정 2건(lead 채택):** ①**졸업 ≠ AcceptanceSpec 캠페인** — 졸업=게이트를 켠다(arm, 연속·셀별·holdout 미접촉), 캠페인=게이트의 숫자를 정한다(promote, 1회·one-use holdout·DSR/PBO). 합치면 select-the-winner 백도어 = anti-overfit 붕괴. ②**CalibrationStore keyed by CellKey** — 04 finding(scenario_id per-instance digest 매칭 불가)의 근본 해법: lookup 키=CellKey(재사용 축), EdgeEstimate=payload.

### L4b cell ledger + bootstrap graduation (구조확정 3 — 최중검수)
- [ ] PIT wire: `attribution.py` 셀 라벨링(regime·side·liquidity·event_state)을 `decision_at` 기준 `latest_available`로만 resolve. `__init__.py`에 point_in_time·trials export(현재 미export — lead 확인). 배선 후 `/deep-review learning-loop` 필수.
- [ ] `CellKey(strategy_id, regime, side, style, liquidity_state)` + `CellObservation`(net_R=**reconstructor 산출**·correlation_cluster·quality_flag). 졸업 키=strategy×regime×side×style(base_R이 스타일별이라 style 필수), liquidity=보고 축, 희소=계층 shrinkage.
- [ ] `effective_n.py`: n_eff = temporal-AC + correlation-cluster/concurrent 감쇠. **cluster 소스 = 06 correlation map 단일 재사용**(이원화 금지). RED: raw fill 수 ≠ n_eff.
- [ ] `calibration.py`: `ê=μ0+(raw−μ0)·n_eff/(n_eff+k)`, μ0=0, k=A2 후보{50,100,200}(하드코딩 금지·env). LCB=eligibility 전용(size 계수 아님). `calibration_band{A,B,C}` + **단조 A≥B≥C assert**(위반=boot fail — 06 R4-d 쌍).
- [ ] `GraduationState` BOOTSTRAP/ARMED_TIERED/DEMOTED (AcceptanceDisposition 3상태 재사용). RED: insufficient → **BOOTSTRAP(INCONCLUSIVE), 절대 DEMOTE 아님**(base-rate first). armed+롤링 LCB≤0 → DEMOTE. **arm은 T 이후 진입에만**(사후 재사이징 0 — lookahead 방어).
- [ ] durable 전이 원장(append-only + code/data/config digest — silent re-arm 차단).
- [ ] `CalibrationStore.lookup(CellKey, now) → EdgeEstimate|None` — EdgeEstimate에 style+graduated+calibration_band 추가(06 R4-a), `expires_at` 재사용=재졸업 강제. 미조회/미졸업 → bootstrap 경로.
- [ ] `BindingTelemetry`: 06 constraint_bindings+arming_state 셀별 집계 — "이 셀 매매 0의 원인"을 edge 부족 vs depth 부족 vs 미졸업으로 분해(V2 매매0 원인불명의 직접 처방).

### acceptance 결함 봉합 (findings 3·4·5)
- [ ] insufficient 단락(INCONCLUSIVE) → rejected 평가 **앞**(n_eff=5∧LCB≤0 → INCONCLUSIVE, REJECT 아님).
- [ ] `expected_shortfall_r >= 0` 강제(es=-999 ACCEPT 봉합) · isfinite int 우회 제거(bool 함정 포함).

### 확장 (채택)
- [ ] 강등 셀 = RESTRICT(삭제 아님 — survivorship 방지) · 졸업 만료/regime drift 재검토(expires_at) · 전이 ancestry digest chain.

### 미확인
k·졸업 임계·band threshold = Stage 2 실측(캠페인 n_eff=200은 캠페인용 — 셀 졸업 임계는 더 작아야 부트스트랩 작동). 2차진입 blended-R 셀 귀속 = reconstructor 완성 후 검증.
