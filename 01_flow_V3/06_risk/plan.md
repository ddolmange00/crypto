---
type: implementation-plan
status: active
updated: 2026-07-16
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

1. `trade/risk/risk_engine.py`: kill/loss persistence를 adapter로 추출한 뒤 신규 engine으로 교체.
2. `trade/risk/liquidation_gate.py`: fail-open helper 폐기, required input typed model로 대체.
3. `trade/risk/correlation_guard.py`, `rolling_correlation.py`: PSD cluster model로 교체.
4. `trade/entry/executor.py`: `_position_size`, leverage, grade size, ladder cap 계산 삭제.
5. `trade/execute/risk_submit.py`: V3 RiskApproval 검증 adapter로 축소.
6. `config/settings.py`: effective composed cap validation 추가 후 V3 cutover 때 중복 sizing env 제거.
7. 기존 tests는 V3 property/integration test로 치환하되 cutover 전 회귀 기준으로 보존.

삭제 조건: 모든 production caller가 V3 approval 경로로 이동, open/pending state migration, replay parity,
mainnet safety scan, 대표님 cutover 승인. env OFF rollback 경로는 만들지 않는다.

## 4. 구현 상태

- [x] Goal 모순·legacy 위험 감사
- [x] 공식 margin/Kelly 자료조사
- [x] 단위·권한·reservation 계약
- [x] R1 schemas/units
- [x] R2 EdgeRiskPolicy/min-combine core (grade-free, edge/capacity/heat/margin/bracket min)
- [~] R3 heat/reservations (projection/unknown-stop, allocation_frac, shared group cap,
  SQLite transaction 안에서 group + portfolio risk + correlation-cluster risk + aggregate margin
  동시 초과를 모두 원자 거부, same-intent active reservation 중복 거부, 07 approval durable CAS 완료;
  fill-linked consume/release ledger와 기존 DB schema migration 잔여)
- [ ] R4 correlation
- [~] R5 liquidation/margin (versioned single isolated bracket에서 maintenance amount를 포함한
  planned-stop MM+buffer leverage 탐색 구현; multi-tier 재선택, 실제 venue liquidation parity, blended add 잔여)
- [ ] R6 hard gate matrix
- [~] R7 integration/concurrency (approval source digest/version + concurrent one-use consume,
  typed 05→06→07 atomic prepare service 완료; claim/fill/position-management adapter 통합 잔여)
- [ ] R8 stress/property/replay
- [ ] legacy migration/delete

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
- [ ] **S1 edge_risk_slope=0.01 사이징 붕괴 (공격형 철학 정면충돌)** (`risk/edge_policy.py:9-12`, `models.py:46`) — net 0.15R 좋은전략도 risk_fraction=0.01%($1)→최소주문 미달로 시장밖. `max_trade_risk 0.02`는 net_lcb≥2.0에서만=죽은정책. slope=1/E[R²]=0.01은 sd(R)≈10R 함의(문헌 20~67배). → **값 임의생성 금지**, 조사+shrinkage로 확정(등급/스타일 차등 레버 티어). DEFER=설계결정. (quant S1-1)
- [ ] **S2 units SSOT 우회 (이원화)** (`risk/units.py:61-75` export되나 호출 0, `engine.py:173,202-203` 인라인 재구현) — 값 현재 일치하나 편집 순간 drift, `0<risk_fraction<1` guard 우회. → engine을 units 경유 통일 or 헬퍼 삭제(원칙3). (quant S2-9)
- [ ] **S2 heat 이원화** (`scenario/arbiter.py:31,149-159` marginal_heat[0,1] 외부공급 vs `risk/engine.py:107,156-171` cash heat) — arbiter가 다른 예산으로 admit → risk가 다른 예산으로 sizing, 미결합. 이원화=데이터소스 분기(§7-8③). → 소스 하나로. (quant S2-12)
- [ ] **S2 symbol_notional/venue bracket 명명오해** (`risk/engine.py:179-180`, `models.py:311-318`) — per-order cap을 per-symbol/position cap처럼 명명, MMR 단일티어 정합성 미검사(청산버퍼 과소평가 위험). → 명명 정정 or 실제 누적 반영 + bracket 티어 일관성 assert. (safety S2-5/S2-6)
- [ ] **S3 dead leverage check** (`risk/engine.py:208`) — 구조상 도달불가(거짓보증), `margin_basis:204` 중복 re-min. → tolerance or `min()`. (safety S3-1/quant S3-2)

## 3-part 설계 반영 (2026-07-17 — 기존구현 검토+보완+설계, lead 실코드 재검증)

> 핵심 판정: **min-combine 골격(engine.py:172-194)은 티어를 이미 수용** — 교체는 3점(edge_policy·부트스트랩 분기·EdgeEstimate 계약)뿐. heat.project_heat(unknown-stop fail-closed)=모범 유지. **진짜 빠진 큰 것 = 08→06 management 경로 + reduce-only carve-out(구조확정 2 미구현).**

### R4 티어 사이징 (edge_risk_slope 폐기 → style×band 티어 + 부트스트랩)

> lead 채택: 배율 입력 = `StrategyOpinion.grade` 문자열이 아니라 **09가 산출한 `EdgeEstimate.calibration_band`(shrunk-EV 밴드)** — Goal("grade로 확대 금지")과 research(tier_mult)의 충돌을 해소(단조성이 밴드 정의에 내장). 수치는 research §R4 후보 범위만 — Stage 2 실측 전 하드코딩 금지.

- [ ] **R4-a 계약 확장**: `EdgeEstimate`에 `style`+`graduated`+`calibration_band` 추가(09 소유 산출, 06 소비만 — style·graduated 현재 grep 0, lead 확인). `edge.selectable`(edge.py:92)을 `fresh_and_matched`(구조)와 `economically_selectable`(net_lcb>0)로 분리. `RiskLimits`에 `style_base_r`/`tier_mult` Mapping 추가, `edge_risk_slope` 삭제(models.py:46).
- [ ] **R4-b edge_policy 교체**(edge_policy.py:6-12 전면): graduated=False → `style_base_r×1.0`·LCB bypass·arming_state="bootstrap" / graduated=True → `style_base_r×tier_mult[band]`·LCB eligibility ON. `max_trade_risk_fraction` 하드천장 불변.
- [ ] **R4-c 부트스트랩 게이트 배선**: `engine.py:74-78`의 경제 LCB deny(`edge_not_selectable_after_current_cost` — lead 확인)를 `if graduated`로 한정. 부트스트랩 경로 = 구조 요건(freshness·scenario·capacity·kill·heat)만. approval에 arming_state 기록(부트스트랩 계기판).
- [ ] **R4-d 단조성 assert**: tier_mult 로드 시 A≥B≥C 검증, 위반=boot fail-closed(비단조=자본배분 역전).
- [ ] **R4-e 티어↔청산 교차 property test**: 모든 style×band에서 safe_leverage≥1 셀 존재(죽은 티어 방지 — 티어 %R↑→notional↑→safe_leverage↓ 피드백).

### R4' units/heat 이원화 해소 (S2)

- [ ] engine.py:173,202-203 인라인 산술 → `units.quantity_from_risk`/`risk_from_quantity` 경유(guard 복구, units.py:61-70 미사용 해소).
- [ ] arbiter marginal_heat[0,1] 폐기 → `heat.project_heat` cash-heat 단일소스 주입(§7-8③).
- [ ] engine.py:179 symbol_notional 실누적(동일 심볼 기존 포지션 차감) or 명명 정정 · :208 dead check tolerance.

### R4'' management 경로 신설 (구조확정 2 — grep 0, lead 확인)

- [ ] `evaluate_management_intent`(불타기/add) 신설 — entry와 동일 min-combine·reservation, 단 blended entry/잔여 qty/bracket 재평가. `execute/models.py:234` position-bound 관리승인 계약 충족.
- [ ] reduce-only carve-out: kill/protection_debt 중에도 보호 reduce-only는 항상 승인(07 §X5c와 쌍).

### 부트스트랩 telemetry (채택-lite)

- [ ] `constraint_bindings`(engine.py:197-201 기계산)를 셀별 집계로 09 환류 — "edge 부족 vs depth 부족 vs 미졸업" 구분. `arming_state ∈ {bootstrap, armed_gated, armed_tiered}` 기록.

### 미확인 (Stage 2 실측)
티어 수치 전부(후보 범위만) · calibration_band 단조성 실측 · liquidation multi-tier(VenueBracket 단일 tier → 배열, R5 잔여).
