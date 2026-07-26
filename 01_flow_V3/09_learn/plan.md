---
type: implementation-plan
status: active
updated: 2026-07-26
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

### Phase 2 선행 P2-D0 — 승격용 Evidence Capture 계약 (2026-07-26)

현재 결정 저널·PIT event ledger·attribution 기반은 배선됐지만 materialized decision 중심이다. scan의
abstain/defer/reject/error 분모, detector 원값/threshold margin, 06 초기 deny, macro/flow provenance,
suppressed evidence, M7 trace가 없어 현재 누적분은 결정론적 manager 진단용이지 promotion-grade 튜닝 원장이 아니다.

- [ ] **ScanDispositionRecord:** `app/scan.py`의 `frame×strategy×side`마다
  `candidate/abstain/defer/reject/error`, typed reason, confidence/disqualifier, evidence refs, input/config/code
  digest, event/available clocks를 append-only 저장한다. materialized scenario만 저장하는 검열을 없앤다.
- [ ] **DecisionContextSnapshot:** `manage/journal.py`·`infra/decision_journal.py`에 raw flow reads와 sample
  count/baseline, missing/stale reason, factor fired/not_fired/unevaluable, HTF·momentum, conviction contribution,
  event window/revision, lifecycle before/after, candidate/elected/suppressed와 policy/config digest를 보존한다.
- [ ] **Risk/Execution trace:** 06 allowed/deny/no-input부터 intent/approval/effect/client-order/fill/protection까지
  id를 닫고 baseline/applied multiplier, approved/actual qty, fee·funding·slippage·book identity를 저장한다.
- [ ] **CounterfactualOutcome:** suppressed candidate, reversal expiry, `kill_exit.would_flatten`, deterministic-vs-LLM
  plan을 actual future data와 사후 조인한다. 이 결과는 learning plane 전용이며 당일 decision/risk로 import 금지다.
- [ ] **CaptureCompletenessManifest:** tick/worker/store별 expected/written/conflict/error count와 gap interval을
  남겨 fail-soft sink의 silent missing-not-at-random을 검출한다.
- [ ] 운영용 flow/snapshot raw retention과 별도로 compact derived evidence·multi-horizon mark series·trial ancestry를
  전체 실험 기간 보존한다. `learn/trials.py`의 holdout access ledger도 durable하게 만든다.
- [ ] `learn/attribution.py` replay를 codec/digest 확인에서 저장 context로 classifier/resolver/clamp를 다시 실행하는
  semantic replay로 확장한다. 동일 입력 byte-stable decision, PIT 위반 0, 필수 join closure를 gate로 둔다.
- [ ] 테스트 파일=`tests/auto_trade/app/test_scan_disposition_journal.py`,
  `tests/auto_trade/manage/test_decision_context_snapshot.py`, `tests/auto_trade/learn/test_semantic_replay.py`,
  `test_capture_completeness.py`, `test_counterfactual_outcomes.py`.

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

> **역사 이관 기준(비활성):** 아래 `trade/` 파일명은 V3 설계 당시 migration source다. V2 코드는
> `5dbc104`로 purge됐으며 현재 수정·삭제 대상이 아니다. 현행 대상은 `00_auto_trade/src/auto_trade/learn/`
> 및 §P2-D0의 app/manage/infra journal 경계다.

1. `trade/learn/trade_logger.py`, `trade_journal.py`: canonical event adapter로 이동.
2. `position_reconstructor.py`: V3 order/fill event projector로 교체.
3. `data_rollup.py`, `archive_jsonl.py`: authoritative storage가 아닌 export/retention projection으로 변경.
4. `attribution.py`, `feature_ic.py`, `engine_health.py`: point-in-time multidimensional cell 계약으로 교체.
5. `trials_ledger.py`, `ci_stats.py`: all-trial/frozen-spec/holdout/n_eff 계약 추가.
6. `self_evolution.py`, scheduler, `threshold_auto_apply.py`, engine/weapon weight stores: 직접 적용 경로 삭제,
   promotion artifact producer로 통합.
7. AI Native reviewers: 주문/parameter write 제거, offline typed proposal만 유지.
8. legacy gross-R/hand join consumer는 reconstructor parity 이후 삭제.

위 역사 migration/cutover 조건은 종료됐다. reconstruction·durable trial·holdout·lookahead·10 activation의
실질 잔여는 §4와 P2-D0에서 계속 추적한다.

## 4. 상태

- [ ] P2-D0 승격용 evidence capture와 data-quality gate — **Phase 2 최우선**. 기존 누적분을 삭제·변조하지 않고
  diagnostic/provisional로 라벨링하며, gate 통과 시각 이후를 promotion-grade baseline으로 기록한다.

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
- [-] legacy migration/delete — V2 `5dbc104` purge로 종료; Phase 5는 stale 문서 참조 정리만 소유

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

### L4b cell ledger + bootstrap graduation (구조확정 3 — 최중검수) — ✅ E5c 구현 2026-07-18 (슬라이스13 89fb55f: CalibrationStore·CellKey 4축·PIT 이중필터·per-cell 졸업 proof·BindingTelemetry. 검수 S0=0·lookahead 삼중게이트 확인. ★운영 배선(refresh↔proof cadence)은 Stage 3 — 배선 시 REFUTE 재실행 lock. 증거 = session_20260718_stage2_slice13)
- [ ] PIT wire: `attribution.py` 셀 라벨링(regime·side·liquidity·event_state)을 `decision_at` 기준 `latest_available`로만 resolve. `__init__.py`에 point_in_time·trials export(현재 미export — lead 확인). 배선 후 `/deep-review learning-loop` 필수.
- [x] `CellKey(strategy_id, regime, side, style)` + durable complete-position observation(net_R=shadow reconstructor 산출·correlation_cluster). 졸업 PK=strategy×regime×side×style(base_R이 스타일별이라 style 필수). liquidity·event는 Stage 4 AcceptanceSpec 검증/보고 축이며 졸업 PK에서 제외. `quality_flag`·계층 shrinkage는 후속 L4 전체 귀속 범위. (E5c, 2026-07-17)
- [x] `effective_n.py`: n_eff = positive lag-1 temporal-AC와 correlation-cluster/concurrent overlap의 보수적 min 감쇠. **cluster 소스 = 06 reservation correlation map 단일 재사용**. campaign estimator/block length 동결은 Stage 4 AcceptanceSpec 소관. RED: raw completed-position 수 ≠ n_eff. (E5c)
- [x] `calibration.py`: `ê=μ0+(raw−μ0)·n_eff/(n_eff+k)`, μ0=0, k=150(잠정 — k는 자유상수가 아니라 Bühlmann `k=s²/τ²`이며 `derive_shrinkage_k`로 원장 실측 후 교체 대상, C3 2026-07-26). **`minimum_cell_n_eff=100`**(구 minimum_n_eff=20은 t≈0.75로 판정력 0 — Harvey-Liu-Zhu t>3 요구식 반영해 C3에서 상향·개명; 캠페인 평면은 `acceptance.minimum_campaign_n_eff=200`으로 이름 분리 — 두 평면 교차 소비 0 실측). shrunk-EV A/B/C lower cuts=0.20/0.10/0.00은 잠정 절대컷(문헌 부재 — PSR/DSR 유의성 재정의 예정)이고 A>B>C를 boot fail-closed한다. LCB=eligibility 전용(size 계수 아님). (E5c·C3)
- [x] `GraduationState` BOOTSTRAP/ARMED_TIERED/DEMOTED. insufficient/무증거 → typed BOOTSTRAP(n_eff=0), armed 이후 LCB≤0 또는 상충 proof → DEMOTED. **arm/demote 전이는 T 이후 진입에만 반영**한다. (E5c)
- [x] durable 전이 원장(append-only + code/data/config digest, proof data_as_of binding, same-timestamp conflict 거부, explicit newer proof 없는 silent re-arm 차단). (E5c)
- [x] `CalibrationStore.lookup(CellKey, now) → EdgeEstimate`를 05 EntryPreparationService 단일 생산경로에 배선. 졸업 셀=실측 n_eff+shrunk band, 미조회/미졸업=typed `graduated=False,n_eff=0` bootstrap. (E5c)
- [x] `BindingTelemetry`: approve는 effect prepare와 같은 SQLite transaction에 exactly-once append, deny는 반환 전 durable append. cell_key·constraint_bindings/reasons·arming_state·observed_at을 보존한다. (E5c)

### acceptance 결함 봉합 (findings 3·4·5)
- [ ] insufficient 단락(INCONCLUSIVE) → rejected 평가 **앞**(n_eff=5∧LCB≤0 → INCONCLUSIVE, REJECT 아님).
- [ ] `expected_shortfall_r >= 0` 강제(es=-999 ACCEPT 봉합) · isfinite int 우회 제거(bool 함정 포함).

### 확장 (채택)
- [ ] 강등 셀 = RESTRICT(삭제 아님 — survivorship 방지) · 졸업 만료/regime drift 재검토(expires_at) · 전이 ancestry digest chain.

### 미확인
k·졸업 임계·band threshold = Stage 2 실측(캠페인 n_eff=200은 캠페인용 — 셀 졸업 임계는 더 작아야 부트스트랩 작동). 2차진입 blended-R 셀 귀속 = reconstructor 완성 후 검증.

## E5c 구현 판정 4건 (2026-07-17 lead — codex STOP 해소, 이 계약으로 구현)
1. **CellKey PK = strategy_id×regime×side×style 4축**(구조확정 3 "전략×regime×side" + R4 style 권위 편입). liquidity·event 세분은 Stage 4 AcceptanceSpec 검증·보고 축이지 졸업 PK 아님(PLAN Phase 5 셀과 구분 — 해당 문구 이 판정이 override).
2. **shrinkage/임계 수치**: 09 research 후보 범위 우선 추출. 부재 시 표준 credibility 형 `shrunk = prior + (raw − prior)·n/(n+k)`(PRINCIPLES §7-8② 명문) 채택, k·minimum_n_eff·A/B/C 밴드 경계 = **보수 하단 + 다이얼 명시**(임의 발명 금지 — 단조성이 밴드 정의에 내장되도록 경계는 shrunk-EV 단조 컷).
3. **durable binding**: `execution_order_facts`에 strategy_id·regime·style(+기존 side) **prepare 시점 사실 고정**(PIT — regime은 주문 시점 관측값, 사후 재계산 금지) → fill join = client_order_id. `read_shadow_fills(as_of=...)` PIT 파라미터 신설(미래 fill 제외).
4. **BindingTelemetry 최소 스키마 신설**(구조확정 5 deny 영속): cell_key·decision(approve/deny)·reasons·arming_state·observed_at — durable append. 확장(09 전체 원장)은 별도 슬라이스.

## L4c immutable birth attribution + ledger recovery (2026-07-24 대표님 승인)

> **상위 문제:** 포지션 성과의 귀속 셀은 최초 진입 당시 이미 고정됐는데, 현
> `CalibrationStore.refresh_from_shadow_fills`가 ENTRY·ADD·REDUCE·PROTECT 각 주문의 로컬 CellKey가
> 전부 같아야 한다고 요구한다. 포지션 유지 중 regime이 바뀐 정상 ADD/관리 fill이 있으면 완결된 표본 전체가
> 조용히 제외되어 학습 데이터가 하방/상방 어느 쪽으로도 선택 편향될 수 있다.
>
> **일반 계약:** calibration의 `CellKey`와 `correlation_cluster`는 position의 가장 이른 ENTRY fill에
> 결합된 immutable birth fact만 사용한다. 이후 ADD/REDUCE/PROTECT의 시점별 regime·binding fact는 감사용으로
> 그대로 보존하되 birth cell을 다시 라벨링하지 않는다. ENTRY birth fact가 없거나 복수 ENTRY birth fact가
> 서로 충돌하면 fail-closed로 제외한다. 완결 수량·net-R·비용·PIT(`observed_at <= as_of`) 검사는 기존 단일
> 계산경로를 그대로 사용한다.

### 구현 순서 (TDD)

- [x] **RED 1 — regime drift:** ENTRY=`transition`, ADD/exit=`trend`인 완결 position이 ENTRY birth cell에
  정확히 1회 귀속되고 net-R/비용은 전체 lifecycle로 계산되는 회귀 테스트.
- [x] **RED 2 — birth integrity:** ENTRY fill 자체의 CellKey/cluster가 없거나 같은 position의 ENTRY facts가
  충돌하면 표본 0; 이후 fill의 CellKey 누락·regime 변화만으로는 완결 표본을 버리지 않는 테스트.
- [x] `00_auto_trade/src/auto_trade/learn/calibration.py`의 셀/cluster 선택을 최초 ENTRY birth fact 전용
  helper로 교체. `execution_order_facts`나 fill ledger를 사후 UPDATE하지 않고 immutable source를 읽는다.
- [x] 현재 `runtime.sqlite3`의 immutable fill ledger를 같은 fold로 재실행해 누락 표본을 idempotent 복구.
  `position_id` PK와 기존 conflict/digest 규율을 유지하고, 실행 전 DB 백업·후보 목록·전후 count/net-R 합계를
  증거로 남긴다.
- [x] 과거 backup DB는 current ledger와 position/event provenance가 완전히 닫힌 표본만 별도 판정한다.
  파일 전체 병합이나 중복/출처 불명 표본의 추정 복구는 금지한다.
- [x] graduation candidate/proposal 생산은 record-only 유지. monotonicity/transitions/apply/전략·관리·사이징
  코드는 변경하지 않는다.
- [x] 검증: learn 타깃 → calibration app/E2E → `tests/auto_trade` 전체 → compileall → safety invariant →
  learning-loop lookahead/approval-boundary REFUTE. 결과는 `pipeline/results/session_*`에 저장하고 같은 증거로
  중앙 PLAN/CHECKLIST를 동기화한다. **결과:** [2026-07-24 증거](../../pipeline/results/session_20260724_learning_birth_attribution_recovery.md)
  — 125/125 provenance 폐쇄, 3208 passed, S0=0. `/deep-review`는 weekly limit로 미실행임을 증거에 명시했다.
