---
type: implementation-plan
status: active
updated: 2026-07-26
component: 06_risk
code_target: 00_auto_trade/src/auto_trade/risk/
---

# 06_risk 세부 구현계획

## 1. 파일 구조

```text
00_auto_trade/src/auto_trade/risk/
  __init__.py
  models.py          RiskLimits, PositionRisk, RiskReservation, RiskApproval/Decision
  units.py           stop_frac/risk_cash/notional/qty finite math
  edge_policy.py     LCB-based risk fraction policy, hard cap
  heat.py            open+pending+partial aggregate and cluster heat
  correlation.py     PSD validation/projection, cold-start policy
  liquidation.py     venue bracket protocol and margin-mode geometry
  reservations.py    CAS/event-sourced reservation ledger
  gates.py           kill/loss/universe/health/duplicate policy
  engine.py          deterministic min-combine evaluator
  ports.py           venue metadata and durable store protocols
```

## 2. TDD 순서

### R1 schemas/units

- finite/positive/unit tests.
- exact example: entry=100, stop=98, equity=10k, 1% → risk=100/notional=5k/qty=50.
- long/short side-correct stop.
- approval has intent digest, portfolio/reservation/bracket version.

### R2 EdgeRiskPolicy/min-combine

- stale/nonpositive LCB deny.
- grade 필드 없이 size 결정.
- edge/feasibility/depth/margin/trade/heat/cluster/bracket 각 binding case.
- 어떤 multiplier 뒤에도 hard ceiling 초과 불가.

### R3 heat/reservations

- open+pending+partial+new 합산.
- stop 없음=UNKNOWN deny.
- reservation id dedup.
- partial consumption/release/unknown reconcile replay.

### R4 correlation

- PSD matrix validation/projection.
- 여러 rho .70~.79 cluster가 pair threshold 아래여도 cap 반영.
- unknown/cold start fail-closed.
- side가 반대인 hedge의 별도 stress policy.

### R5 liquidation/margin

- official bracket fixture adapter.
- cross/isolated, long/short, maintenance amount.
- leverage가 커질수록 buffer 감소.
- blended add와 partial fill 재계산.
- MMR/entry/SL/side/qty 하나라도 missing이면 risk increase deny.

### R6 hard gate matrix

- kill, daily loss, drawdown, universe, duplicate, health.
- approval 이후 kill trip 경합: monotonic kill epoch 불일치 시 submit 0.
- new/add/protection/reduce action별 allow table.
- protective reduce-only carve-out이 risk increase로 위장되지 않음.

### R7 integration/concurrency

- EntryIntent→RiskApproval immutable binding.
- concurrent same intent reservation exactly once.
- one-use approval consumer 2개 중 정확히 하나만 consume, kill epoch 재검.
- portfolio/bracket update 뒤 stale approval 거부.
- 07은 approval 없이는 risk-increasing submit 불가.

### R8 stress/property/replay

- random finite boundary matrix.
- gap-through/impact/funding cost stress.
- crash/replay reservation parity.
- core6 long/short/bracket fixtures.

## 3. 기존 파일 수정·삭제

> **역사 이관 기준(비활성):** 아래 `trade/`·구 config 경로는 V3 설계 당시 migration source다. V2 코드는
> `5dbc104`로 purge됐으며 현재 수정·삭제 대상이 아니다. 현행 대상은 `00_auto_trade/src/auto_trade/risk/`와
> app/effect 소비 경계다.

1. `trade/risk/risk_engine.py`: kill/loss persistence를 adapter로 추출한 뒤 신규 engine으로 교체.
2. `trade/risk/liquidation_gate.py`: fail-open helper 폐기, required input typed model로 대체.
3. `trade/risk/correlation_guard.py`, `rolling_correlation.py`: PSD cluster model로 교체.
4. `trade/entry/executor.py`: `_position_size`, leverage, grade size, ladder cap 계산 삭제.
5. `trade/execute/risk_submit.py`: V3 RiskApproval 검증 adapter로 축소.
6. `config/settings.py`: effective composed cap validation 추가 후 V3 cutover 때 중복 sizing env 제거.
7. 기존 tests는 V3 property/integration test로 치환하되 cutover 전 회귀 기준으로 보존.

위 역사 조건은 cutover·purge로 종료됐다. 현행 잔여는 §4와 M7 consumer 계약만 소유하며 env OFF rollback
경로는 만들지 않는다.

## 4. 구현 상태

- [x] Goal 모순·legacy 위험 감사
- [x] 공식 margin/Kelly 자료조사
- [x] 단위·권한·reservation 계약
- [x] R1 schemas/units
- [x] R2 EdgeRiskPolicy/min-combine core (grade-free, edge/capacity/heat/margin/bracket min)
- [~] R3 heat/reservations — 잔여로 적힌 fill-linked consume/release 원장·DB migration도 착지 완료
  (`effect_store.py:1391-1542,4598` + migration 테스트 4종, 2026-08-01 실물감사). **실제 잔여 = partial consumption 생산자뿐**(PARTIALLY_CONSUMED 세팅 0건)
- [~] R4 correlation — cluster 예산 1차선·미등록 fail-closed·hedge 별도 처리 실재; 잔여: PSD 검증/투영·rolling ρ 행렬·cold-start(`risk/correlation.py` 부재)
- [~] R5 liquidation/margin — blended add 재계산도 착지 완료(`risk/management.py` + `test_management_intent.py:775,803` — 문구 stale, 2026-08-01 실물감사). 잔여: multi-tier 재선택·venue parity
- [x] R6 hard gate matrix — kill/daily/drawdown/universe/duplicate/health 6축(`engine.py:114-180`) + action별 allow table + protective 위장 방지 + 테스트 8종 (실물감사 2026-08-01)
- [x] R7 integration/concurrency — 잔여로 적힌 관리 adapter 통합 실배선 완료(`effect_store.py:2028 prepare_management`·`risk/management.py`·`app/manage_execution.py` + 테스트 4종, 실물감사 2026-08-01)
- [~] R8 stress/property/replay — crash/replay parity·core6 fixture·funding stress 실재; property-based 무작위 행렬만 부재
- [-] legacy migration/delete — V2 `5dbc104` purge로 종료; Phase 5는 stale 문서 참조 정리만 소유

## 5. 검증

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade/risk
PYTHONPATH=00_auto_trade/src python3 -m pytest -q \
  tests/auto_trade/entry tests/auto_trade/risk tests/auto_trade/execute
python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/entry
```

## 검수 결과 반영 (3채널 REFUTE — 그록·safety-auditor·quant-reviewer, 2026-07-16)

> 커밋 9ef201d 순수코어 대상 모델-독립 적대검수. lead 실코드 재대조 완료. **배선 전 필수 해소.** 공통 패턴 = 소비자 게이트는 정교, **생산자·계약 강제가 통째로 빠짐**.

- [x] **S1 kill 생산자 부재 → 해소 2026-07-17(Stage2 슬라이스3)** — 생산자 = `10_infra §I3c-b` KillPolicy/KillProducer 구현 완료. 06 소비자 계약 = `tests/auto_trade/risk/test_authority_kill_integration.py`로 고정(store.trip→snapshot→engine deny `kill_entries`+stale context claim CAS DENIED). 06 engine 불변 유지. 증거 = `pipeline/results/session_20260717_stage2_slice3_kill_producer.md`
- [x] **S1 edge_risk_slope 사이징 붕괴 → 해소 2026-07-17(Stage2 slice10 R4)** — slope를 폐기하고 research-grounded `style_base_r × tier_mult[style][band]` 정책으로 교체. C-tier도 양수 배수로 진입 유지.
- [x] **S2 units SSOT 우회 → 해소 2026-07-17(Stage2 slice10 R4′)** — engine 수량·위험 환산을 `quantity_from_risk`/`risk_from_quantity` 경유로 통일하고 exact notional binding 회귀를 고정.
- [x] **S2 heat 이원화 → 해소 2026-07-17(Stage2 slice10 R4′)** — 06 `project_heat`의 cash `HeatBudget`을 arbiter에 주입하고 미등록 cluster를 fail-closed.
- [ ] **S2 symbol_notional/venue bracket — 부분 해소 2026-07-17(Stage2 slice10 R4′)** — 동일 심볼 포지션+활성 reservation을 symbol/venue 잔여 cap에서 차감. **VenueBracket multi-tier parity는 R5 잔여**.
- [x] **S3 dead leverage check → 해소 2026-07-17(Stage2 slice10 R4′)** — floating-point tolerance를 명시하고 중복 산술을 제거.

## 3-part 설계 반영 (2026-07-17 — 기존구현 검토+보완+설계, lead 실코드 재검증)

> 핵심 판정: **min-combine 골격(engine.py:172-194)은 티어를 이미 수용** — 교체는 3점(edge_policy·부트스트랩 분기·EdgeEstimate 계약)뿐. heat.project_heat(unknown-stop fail-closed)=모범 유지. **진짜 빠진 큰 것 = 08→06 management 경로 + reduce-only carve-out(구조확정 2 미구현).**

### R4 티어 사이징 (edge_risk_slope 폐기 → style×band 티어 + 부트스트랩)

> lead 채택: 배율 입력 = `StrategyOpinion.grade` 문자열이 아니라 **09가 산출한 `EdgeEstimate.calibration_band`(shrunk-EV 밴드)** — Goal("grade로 확대 금지")과 research(tier_mult)의 충돌을 해소(단조성이 밴드 정의에 내장). 수치는 research §R4 후보 범위만 — Stage 2 실측 전 하드코딩 금지.

- [x] **R4-a 계약 확장**: `EdgeEstimate`에 `style`+`graduated`+`calibration_band` 추가, 구조/경제 선택성 분리, `RiskLimits`를 style×band 계약으로 교체.
- [x] **R4-b edge_policy 교체**: bootstrap=`style_base_r×1.0`, graduated=`style_base_r×tier_mult[band]`, max-trade hard cap 유지.
- [x] **R4-c 부트스트랩 게이트 배선**: 경제 LCB와 edge capacity를 graduated-only로 한정하고 approval에 `arming_state` 기록.
- [x] **R4-d 단조성 assert**: `A≥B≥C` 및 양수 배수를 configuration load에서 fail-closed.
- [x] **R4-e 티어↔청산 교차 property test**: 모든 활성 style×band에 `safe_leverage≥1` 승인 셀 고정.

### R4' units/heat 이원화 해소 (S2)

- [x] engine 인라인 산술 → `units.quantity_from_risk`/`risk_from_quantity` 경유(guard 및 exact binding 복구).
- [x] arbiter `marginal_heat[0,1]` 폐기 → 06 `project_heat` cash `HeatBudget` 단일소스 주입.
- [x] symbol/venue cap에서 동일 심볼 포지션+활성 reservation 누적 차감 · dead leverage check tolerance 적용.

### R4'' management 경로 신설 (구조확정 2 — grep 0, lead 확인)

- [x] `evaluate_management_intent` 신설 (42g 2026-07-19): `risk/management.py` — entry min-combine 골격을 `risk/sizing.py`로 추출 공유(entry bit-불변, 2렌즈 교차 확정) + blended 재평가 5불변식: ①단일 레버리지(add=position.leverage 상속·pin, 이질 IM 합산 false-allow 봉합) ②worst-fill 기준가(밴드 손실측 극단) ③밴드 전체 stop 클리어런스 ④blended risk가 per-trade R 소유(기존 open risk 차감 — 트레일로 risk 줄면 add 예산 자연 해제=Turtle 시퀀싱 회계) ⑤context↔portfolio 정합 게이트(팬텀 fail-closed). digest SSOT=manage/intent.py canonical 단일화. 2렌즈(grok+quant) S1 5 봉합·S0=0. 소비 배선=08 42h.
- [x] reduce-only carve-out: kill/protection_debt 중에도 보호 reduce-only는 항상 승인 — 07 X5c action-aware claim(effect_store: PROTECT/REDUCE는 kill 검사 전면 skip)으로 이미 충족(42f flatten 포함), 06 경유 불필요(리스크-감소=08→07 보호경로, 구조확정 2).

### M7 LLM proposal consumer 계약 (2026-07-26)

M7은 06에 새 판단권자나 별도 주문경로를 만들지 않는다. `manage/llm.py` proposal은 08의 결정론적 plan에
대한 bounded opinion이며, clamp가 끝난 **최종 ManagePlan**만 기존 라우팅으로 들어온다.

- [ ] 노출 증가(`ADD_PARTIAL`)는 기존 `ManageIntent → evaluate_management_intent → 07 prepare/claim`을
  통과하며 open+pending aggregate, kill epoch, liquidation, heat, position-version을 재검한다.
- [ ] `TIGHTEN_STOP/PARTIAL_EXIT/FULL_EXIT`은 기존 protective/reduce lane을 사용한다. risk-reducing이라는
  이유로 identity·실잔량·version·protection debt 검증을 생략하지 않는다.
- [ ] provider/model/prompt 필드는 06 승인조건이 아니라 audit provenance다. timeout·malformed·stale는
  deterministic baseline과 동일한 approval/intent digest를 만든다.
- [ ] 06 `allowed/deny/no_inputs`와 reason, proposal/decision/intent/approval id를 반환 전에 durable event로
  남긴다. 현재 ADD 최초 deny의 logger-only return을 없애 검열된 분모를 복원한다.
- [ ] 테스트: LLM ADD의 06 우회 0, kill 재점화·stale version deny, malformed parity, risk-reduce identity
  검증, durable deny/no-input coverage. 타깃=`tests/auto_trade/risk/test_management.py`,
  `tests/auto_trade/app/test_manage_add_execution.py`, `tests/auto_trade/manage/test_llm_clamp.py`.

### 부트스트랩 telemetry (채택-lite)

- [ ] `constraint_bindings`(engine.py:197-201 기계산)를 셀별 집계로 09 환류 — "edge 부족 vs depth 부족 vs 미졸업" 구분. `arming_state ∈ {bootstrap, armed_gated, armed_tiered}` 기록.

### 미확인 (Stage 2 실측)
티어 수치 전부(후보 범위만) · calibration_band 단조성 실측 · liquidation multi-tier(VenueBracket 단일 tier → 배열, R5 잔여).

### R4 구현 판정 4건 (2026-07-17 lead — codex STOP 승인, 이 계약으로 구현)
1. **부트스트랩 생산 계약**: 09 lookup은 미졸업 셀에도 **typed EdgeEstimate 반환**(Optional 폐지·n_eff=0 허용 — edge.py 제약 완화). 경제 LCB deny와 edge_capacity min-combine 후보는 **graduated=True에서만** 적용(부트스트랩=구조 요건만, 구조확정 3).
2. **style 권한 바인딩**: `EntryIntent`의 digest-bound 4축 CellKey와 `EdgeEstimate.cell_key`를 06이 exact equality로 검증하고, stale intent digest도 별도 deny한다. **full CellKey resolve는 E5c(Stage2 slice13)에서 완료**.
3. **tier_mult[style][band] 채택**: scalp base_R 0.5%·C/B/A=0.6/1.0/1.3 · day/swing base_R 1.0%·C/B/A=0.7/1.0/1.4 (research 하단 후보 — paper-measurement 다이얼 명시). position/event style은 활성 계약 생길 때까지 기본표 제외. **C-티어 skip 금지**(구조확정 5 — C도 진입, 배수만 축소).
4. **HeatBudget 06 소유**: `project_heat`가 `HeatBudget(portfolio_remaining_cash, cluster_remaining_cash)` 산출 → arbiter 주입(marginal_heat[0,1] 폐기). 미등록 cluster = fail-closed. cluster 안전선 불변.
