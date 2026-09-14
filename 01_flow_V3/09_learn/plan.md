---
type: implementation-plan
status: active
updated: 2026-07-26
component: 09_learn
code_target: 00_auto_trade/src/auto_trade/research/learn/
---

# 09_learn 세부 구현계획

## 1. 파일 구조

```text
00_auto_trade/src/auto_trade/research/learn/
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

- [x] **ScanDispositionRecord:** `learn/scan_disposition.py:145,326,708`(5값 disposition·run 압축·3 guard·arsenal_digest) +
  `app/scan.py:600,914-1134` 생산·bootstrap 배선 + 테스트 3종 (실물감사 2026-08-01 — P2-D0 첫 항 완성인데 미체크였음)
- [~] **DecisionContextSnapshot:** **DC1 flow+lattice context + schema-v3 full replay 구현(2026-08-09).** `manage/journal.py`·
  `infra/decision_journal.py`가 exact flow reads의 sample count/baseline·missing reason·PIT availability,
  flow 3요인의 fired/not_fired/unevaluable, 전체 firing facts와 elected/suppressed closure, conviction group
  contribution, policy/runtime-config digest를 기존 decision parent와 1:1 child로 원자 저장한다. 기존 parent
  JSON/digest와 09 event link는 바꾸지 않으며 legacy parent에 context를 사후 backfill하지 않는다.
  **추가 진척(2026-08-09):** 전 manage producer가 원 계산 seam에서 exact 3상태 배치와
  producer/version/input digest를 생산한다. resolved config와 전체 실행 packet, manage+transitive helper+replay engine
  code cohort를 저장하고, 저장 입력만으로 classifier→resolver→playbook을 재실행해 typed trace와 최종 plan을
  byte 수준으로 교차검증한다. `replay.decision_audit`가 SQLite를 read-only/as-of로 읽는 운영 감사 경로다.
  **잔여:** journal parent 밖 no-effect occurrence envelope, dormant LLM proposal을 실제 적용할 경우의 공용 applicator,
  HTF·event-window 원천 revision의 capture-content 결속.
- [~] **Risk/Execution trace:** 06 allowed/deny/no-input→intent/approval/reservation/effect/client-order/fill/protection의
  실제 provenance와 prepare availability를 보존하고, manage reduce/protect는 원 `manage-*` decision id로 연결했다.
  ALLOWED 뒤 reservation contention도 별도 typed disposition으로 남기며, calibration outcome의 source fill ids와
  execution fills를 교차검증한다. append-only state transition/physical visibility와 revision-aware fill economics,
  fee·exact funding·slippage·book digest를 PIT reader에 배선했고 exit review는 fill economics+decision content+mark+
  kill episode 전체 source set과 review code/config를 결속한다. **잔여:** 부분청산 뒤 exact multi-parent protection
  expected topology(현행은 검증 불가를 `LEGACY_UNVERIFIED`), legacy trace audit.
- [~] **CounterfactualOutcome:** `kill_exit.would_flatten`을 immediate-root-book 기준의 exact book/fee/slippage
  economics와 source/code/config digest로 append-only 저장하고 exit-review source set에 결속한다. 이 결과는 learning
  plane 전용이며 당일 decision/risk로 import하지 않는다. **잔여:** suppressed candidate·reversal expiry와 실제
  deterministic-vs-LLM proposal outcome producer.
- [~] **CaptureCompletenessManifest:** scan disposition·manage decision/context·ENTRY/ADD risk의 source transaction에
  receipt를 원자 기록하고, 별 manifest가 expectation-first expected/written/duplicate/conflict/error·settle/gap interval을
  PIT commit clock으로 판정한다. restart reconcile은 전 페이지를 drain하며 effect-before-risk crash도 GAP으로 남긴다.
  effect/fill/funding/outcome/exit-review/counterfactual plane까지 expectation+source-WAL receipt를 확대했고 physical
  visibility 뒤에만 COMPLETE가 보인다. join adapter는 caller가 고른 attempt가 아니라 manifest의 전체 as-of cut을
  읽는다. **잔여:** attempt의 expected/source digest를 join root content digest와 전 edge에서 완전 결속,
  disk-full·backup/restore·cross-WAL out-of-order 전체 recovery matrix.
- [ ] 운영용 flow/snapshot raw retention과 별도로 compact derived evidence·multi-horizon mark series·trial ancestry를
  전체 실험 기간 보존한다. `learn/trials.py`의 holdout access ledger도 durable하게 만든다.
- [x] `learn/semantic_replay.py`가 exact producer/version manifest와 저장된 resolved packet으로 전 classifier→resolver→
  playbook을 재실행하고 producer trace/flow factors/resolver inputs/firing lattice/plan/output을 교차검증한다. code cohort
  불일치·불완전 manifest·typed trace 위조는 fail-closed이며 dormant LLM clamp는 operational 결정을 가장하지 않는
  `ADVISORY_SIDECAR`로만 재검증한다. `replay.decision_audit` read-only CLI까지 배선했다.
- [ ] 테스트 파일=`tests/auto_trade/app/test_scan_disposition_journal.py`,
  `tests/auto_trade/position/test_decision_context_snapshot.py`, `tests/auto_trade/research/learn/test_semantic_replay.py`,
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

#### 2026-09-11 연구 보강 구현 계약 (S13/S14)

- [x] 기존 체결 원장에서 종결 수량·진입비용 배분·펀딩 완전성을 대사해 현금 기준 종결손익을 기록한다. BlendedR/EntryR 나눗셈은 새 포획률로 생산하지 않는다.
- [x] `exit_review` → 일일 복기·capture audit·Desk에 metric version/basis/coverage/reason 또는 명시적 legacy/미측정 계약을 전달했다. 과거 payload는 유지하고 검증되지 않은 legacy 비율을 새 지표와 합치거나 결측을 재산출하지 않는다.
- [x] 일일 복기에 한 read transaction의 현재 현금·체결·펀딩·잔량 대사를 연결했다. 소급청산 funding 역보정도 반영한다. 과거 account-day equity와 현재 누적 상태를 혼동하지 않으며 정렬된 mark가 없는 equity는 미확인으로 남긴다.
- [ ] 실제 수량·실행 가능 book·비용이 결속된 보유 중 현금 경로의 peak/coverage 생산은 S12 이후 S13/S14 잔여. terminal-only 관측은 현금 포획률 완성이 아니다.
- 검증: learn610, 최종 소비자172, 전체 엔진7435 passed/1 skipped. 임시 DB 테스트와 현재 원장 mode=ro 대사 일치. [실행·독립 검수](../../pipeline/results/session_20260911_algorithm_improvements.md).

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
> `5dbc104`로 purge됐으며 현재 수정·삭제 대상이 아니다. 현행 대상은 `00_auto_trade/src/auto_trade/research/learn/`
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
  충돌 거부, `X-MBX-APIKEY`/Authorization 포함 secret alias 거부.
  괄호 잔여였던 durable adapter도 착지 완료 — `ledger.py:178 SqliteEventLedger` + `bootstrap.py:564` 배선, 실물감사 2026-08-01)
- [~] L2 reconstruction — 회계·funding·수량 정합 실재(`attribution.py:86,146`·effect_store shadow 원장); 잔여: 전용 reconstructor·품질 flag 4종·parity report (실물감사 2026-08-01)
- [~] L3 point-in-time attribution — attribution/markout/regret+exit_review 내구화까지 착지(표기보다 진척, 실물감사 2026-08-01); 잔여: 다차원 셀(liquidity/event/fill-quality)·`latest_available` 미배선
- [~] L4 metrics/n_eff — `effective_n.py:84` + `test_effective_n.py` 실재; 잔여: `metrics.py` 통합 계산기·pooled LCB/UCB (실물감사 2026-08-01)
- [~] L5 trial/AcceptanceSpec — durable ledger 착지 완료(2026-08-01 `SqliteTrialLedger` + restart 회귀);
  **실제 잔여 = campaign ancestry/유사 trial cluster count뿐**
- [ ] L6 folds/lookahead
- [ ] L7 DSR/PBO/FDR/bootstrap
- [ ] L8 stress/capacity
- [ ] L9 promotion
- [ ] L10 LLM/report/replay
- [-] legacy migration/delete — V2 `5dbc104` purge로 종료; Phase 5는 stale 문서 참조 정리만 소유

## 5. 검증

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/research/learn
PYTHONPATH=00_auto_trade/src python3 -m pytest -q \
  tests/auto_trade/research/learn tests/auto_trade/execution tests/auto_trade/position
python3 -m compileall -q 00_auto_trade/src/auto_trade
rg -n 'submit_order|Broker|fapi\.binance\.com|api\.binance\.com' \
  00_auto_trade/src/auto_trade/research/learn
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/research/learn
```

## 검수 결과 반영 (3채널 REFUTE — 그록·safety-auditor·quant-reviewer, 2026-07-16)

> 커밋 9ef201d 순수코어 대상 모델-독립 적대검수. lead 실코드 재대조 완료. **학습루프=최중검수(§5)** — 배선 시 `/deep-review learning-loop`+`/indie-review` 교차 필수.
> lookahead 렌즈: PIT 계약 자체(`point_in_time.py:41` `available_at<=decision_at`)는 **정확**(quant `rejected`). 문제는 미배선.

- [~] **S0-uncertain PIT 미배선** — 부분 봉합(2026-08-01): `learn/__init__.py` export 완료(point_in_time·trials 계약 전부). 셀 라벨링은 L4c birth-fact 경로가 대체 구현(immutable 귀속)이라, `latest_available` 게이트 결합은 L3 다차원 슬라이스에서 + `/deep-review learning-loop` 재검수. (quant S0-uncertain)
- [x] **S2 holdout 단일접근 가드 프로세스메모리** — ✅봉합(2026-08-01): `SqliteTrialLedger`(WAL·BEGIN IMMEDIATE·append-only) 신설, 재시작 후에도 spent 유지 회귀 잠금(`test_acceptance_trials_pit.py::test_sqlite_trial_ledger_holdout_access_survives_restart`). (quant S2-10)
- [x] **S2 insufficient인데 REJECT 확정** — ✅봉합(2026-08-01): insufficient 단락이 REJECT보다 선행(실패 지표는 context reason으로 동반) + 회귀 테스트. (quant S2-11)
- [x] **S3 isfinite 우회** — ✅봉합(2026-08-01): 필드 타입 3분법(bool 필드=bool 강제 / int 필드=int 강제 / 수치 필드=bool 거부+isfinite). (quant S3-4)
- [x] **S1 음수 Expected Shortfall이 ACCEPT** — ✅봉합(2026-08-01): `expected_shortfall_r >= 0` 생성 시점 강제(-999 = ValueError) + 회귀 테스트. (codex 4번째 채널)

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

### acceptance 결함 봉합 (findings 3·4·5) — ✅2026-08-01 전부 봉합(위 검수 반영 절과 동일 건)
- [x] insufficient 단락(INCONCLUSIVE) → rejected 평가 **앞**(n_eff=5∧LCB≤0 → INCONCLUSIVE, REJECT 아님).
- [x] `expected_shortfall_r >= 0` 강제(es=-999 ACCEPT 봉합) · isfinite int 우회 제거(bool 함정 포함).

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
- [x] `00_auto_trade/src/auto_trade/research/learn/calibration.py`의 셀/cluster 선택을 최초 ENTRY birth fact 전용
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

## 2026-09-11 연구 후속 — 보유 중 현금 경로

- [x] 기존 manage 관측 book·수량·체결/비용/펀딩 경제 기준을 한 원장 조회에 결속하고,
  raw 관측·기대 표본·누락·개정을 저장한다. 추가 관측 REST 없이 보호 실행 후 기록한다.
- [x] 기존 청산 시뮬레이터의 실행 가능 가격으로 현금 경로와 terminal 포함 peak를 계산한다.
  늦은 펀딩·소급 청산·ADD/부분축소·receipt 이전 경제 상태 혼용을 검증한다.
- [x] 실제 exit-review 생산·보강 append와 소비자에 연결한다. 역사 복기를 덮지 않고,
  sampled book coverage와 전체 시장 경로를 구분한다. 결측은 포획률로 채우지 않는다.
- 검증: manage→원장→복기 통합, depth 부족·중복·재시작·PIT·역사 payload 보존. 운영 DB는 변경하지 않는다.
- 결과: 엔진7669 passed/1 skipped + 소비자177 passed, 659파일 검증 중 변경0.
  가용성은 모든 기대 UTC slot과 모든 저장 관측 시도의 정합성을 요구한다. 실패를 나중 성공으로
  덮지 않으며, 새 읽기가 없는 구간은 unavailable이다. [증거](../../pipeline/results/session_20260911_algorithm_continuation.md).


<a id="dx08-learn"></a>
## 2026-09-11 DX08 캠페인 귀속·보정·복기

중앙 DX08/S14를 소유한다. DOCX §9/§12/§14의 '값이 커 보임'과 실제 이후 성과를 분리한다.
**Files:** `00_auto_trade/src/auto_trade/research/learn/attribution.py:468/825`, `learn/calibration.py`,
`learn/effective_n.py`, `learn/paired_block.py`, `learn/trials.py`, `learn/exit_review.py`,
`learn/excursion_stats.py`, `scripts/analysis/daily_self_review.py`, `dashboard/crypto_reader.py`.
`learn.trials.Campaign`은 연구 정체성으로 보존하며 거래의 `trade_campaign_id`를 별도 필드로 연결한다.

**Consumes:** DX04 실제 fill/cash/layer 관계, DX02/03 당시 근거·가설·horizon, DX05/06 결정과 거절,
DX08 replay의 독립 OOS outcomes와 coverage. **Produces:** 캠페인/레이어/패밀리별 attribution과 calibration
artifact, 기존 Desk/일일복기의 trace. 미래 outcome은 predictor input에 합치지 않는다.

### 귀속·분모 계약

**09-13 실행 판단 연결 보완(진행):** `learn/join_closure.py`의 기존 risk join은 원 intent/decision/approval을,
관리 join은 `ManageDecisionRecord.decision_id`를 사용한다. 새 캠페인 REDUCE의 실제 결정은
`campaign_management_decisions_v1`에 있으므로 일반 선출 기록으로 위장하지 않는다. 기존 order facts의
`CampaignDispatchRef(campaign_id, campaign_revision, decision_id, origin_revision, origin_decision_id)`와
PIT `ExecutionTraceV1`을 통해 해당 봉인 행을 연결한다. ADD의 원 06 결정 ID는 보존하고 캠페인 참조는
그 옆의 승인 근거로 검증한다. 미봉인·미래·다른 parent/action/ref, 중복 효과는 GAP/CONFLICT이며 과거
source clock을 현재 receipt로 바꾸지 않는다. 원본 ADD 재개의 origin도 같은 관계에서 추적한다.
기존 join/attribution/exit-review 소비자와 일일복기 경로를 조사한 뒤 배선하며 helper 단독을 운영 연결로
표시하지 않는다. source→fill→보호→outcome, read-only 반복/시점 경계, 실제 SQLite 통합 반례로 검증한다.

- 기존 `aggregate_realized_economics`와 `attribute_position`을 유지하고 신규
  `aggregate_trade_campaign_economics(position_attributions, layer_allocations, *, campaign, fills, as_of)`를 attribution.py에 추가했다.
  입력은 해당 campaign의 검증된 position IDs만; 산출은 실제 pnl/fee/funding/slippage·초기위험합·잔여 노출·coverage다.
  09-13 귀속 **73 passed**, 기존 daily JSON/한글 요약 연결 **76 passed**. 전날 증가 위험의 생애 분모,
  늦은 funding의 현재/과거 cutoff, 실제 두 campaign 부모의 현금 분리를 검증했다.
  producer funding/order coverage 및 fill별 배분 metadata는 후속이며 완결 승률 표본을 창작하지 않는다.
  [구현·출력·해시](../../pipeline/results/session_20260911_desk_exposure_execution_bundle/manage_campaign_execution/a5_implementation.md).
- `campaign_net_R = sum(actual_net_pnl_cash) / sum(initial_risk_cash)`로 같은 실제 위험 단위를 사용한다.
  layer별 R의 합/단순평균으로 대체하지 않는다. 초기위험 0/미확인에는 None+이유를 준다.
  실제 수수료/펀딩이 이미 net pnl에 포함된 경우 다시 빼지 않는다.
  여기 분모는 캠페인의 실제 증가 fill별 초기위험을 고유 fill ID로 한 번씩 합친 deployed risk다.
  부분청산에 배분한 위험과 open 잔여 위험을 다시 총 초기위험에 가산하지 않는다.
  전체 캠페인 realized-to-date R(분모=누적 deployed)과 닫힌 slice R(분모=실제 allocated risk)을 별도 표기하고,
  미실현 MTM을 realized numerator에 섞지 않는다. 원 레이어 진입가 기준 가상 성과는 analytical 필드에만 둔다.
- 같은 setup의 LEG1/LEG2/ADD·부분체결은 독립 승률 표본으로 세지 않는다. campaign/layer/position/trade fill
  분모를 모두 표시하고, open/failed-birth/cancelled/partial/censored campaign도 원장에 남긴다.
- open campaign의 MTM과 closed realized를 분리한다. 기존 cash capture·peak·MFE·fees·funding 잔차 대사를 유지한다.
  본 DOCX 추가 기능의 성과를 기존7일 arm에 소급 귀속하지 않는다.

### 검증·보정 순서

- [ ] 1. 계좌 현금↔position↔layer↔campaign 네 합계와 cross-position contamination oracle을 만든다.
- [ ] 2. scenario kind는 중첩 가능하므로 calibration label을 먼저 등록한다. 같은 symbol/horizon의
  mutually-exclusive outcome 분류(정의된 구조 지속/전환/범위/미판정) 또는 각 사건별 binary 목표 중
  하나를 선택해 label_version으로 봉인한다. 중첩 weight를 multiclass 확률로 바로 평가하지 않는다.
- [ ] 3. train/calibration/test 시간창·horizon·purge gap·holdout을 기존 trial 원장에 먼저 등록한다.
  isotonic/logistic 보정 후보를 동일 OOS로 비교하고, 부족한 표본은 INCONCLUSIVE로 보고한다.
  test 결과로 calibrator/임계를 반복 선택하지 않는다.
- [ ] 4. calibration artifact가 생긴 경우에만 probability label/Brier/reliability를 제공한다.
  그 전에는 evidence strength·transition lag·재현성·안정성과 weighted scenario value를 표시한다.
- [ ] 5. scenario/regime/family/side/style별 expectancy·PF·평균R·churn·target error·layer contribution·
  add-after-loss frequency·campaign max loss·margin breach를 실제 단위/표본수와 함께 낸다.
- [ ] 6. 오류/드리프트/기여 변화로 개선 후보를 만들고 기존 S14 승격 규칙·S15 정책버전과 연결한다.
  LLM 제안은 설명/초안이며 독립 주문·무검증 파라미터 변경 권한이 없다.

```python
# 신규 tests/auto_trade/research/learn/test_trade_campaign_attribution.py의 닫힌식 반례.
net_cash = 12.0 - 6.0
initial_risk_cash = 10.0 + 30.0
assert net_cash / initial_risk_cash == 0.15
assert net_cash / initial_risk_cash != (12.0 / 10.0 + -6.0 / 30.0)
```

```powershell
.venv/Scripts/python.exe -m pytest -q tests/auto_trade/research/learn tests/auto_trade/storage/test_cash_path_store.py tests/auto_trade/app/test_manage_cash_path.py tests/test_daily_self_review.py tests/test_desk_interpretation.py
```
Expected: cash/qty/denominator identity 일치, label/available_at 미래 오염 반례 차단. 수익 개선이 나오지 않은
검증 도구 완성을 성능 개선으로 표현하지 않는다.
