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

- [ ] **S1 kill 생산자 부재 (정책3 공백)** (`risk/engine.py:92`+`execute/approval.py:108` 소비만, 생산자 grep 0) — `kill_entries`/`kill_epoch`의 trip·디스크영속·부팅load·recovery결합 전무. V2 `trade/risk/kill_switch.py` 572줄 미이식. `HALT_NEW`도 미결합(`infra/recovery.py:40-96`). → durable kill store + trip API + 부팅 load + 모든 risk-증가 prepare/claim 전 강제 + `HALT_NEW` 동일 kill/epoch 소스 결합. (그록 S0→safety S1 재판정) ★최우선
- [ ] **S1 edge_risk_slope=0.01 사이징 붕괴 (공격형 철학 정면충돌)** (`risk/edge_policy.py:9-12`, `models.py:46`) — net 0.15R 좋은전략도 risk_fraction=0.01%($1)→최소주문 미달로 시장밖. `max_trade_risk 0.02`는 net_lcb≥2.0에서만=죽은정책. slope=1/E[R²]=0.01은 sd(R)≈10R 함의(문헌 20~67배). → **값 임의생성 금지**, 조사+shrinkage로 확정(등급/스타일 차등 레버 티어). DEFER=설계결정. (quant S1-1)
- [ ] **S2 units SSOT 우회 (이원화)** (`risk/units.py:61-75` export되나 호출 0, `engine.py:173,202-203` 인라인 재구현) — 값 현재 일치하나 편집 순간 drift, `0<risk_fraction<1` guard 우회. → engine을 units 경유 통일 or 헬퍼 삭제(원칙3). (quant S2-9)
- [ ] **S2 heat 이원화** (`scenario/arbiter.py:31,149-159` marginal_heat[0,1] 외부공급 vs `risk/engine.py:107,156-171` cash heat) — arbiter가 다른 예산으로 admit → risk가 다른 예산으로 sizing, 미결합. 이원화=데이터소스 분기(§7-8③). → 소스 하나로. (quant S2-12)
- [ ] **S2 symbol_notional/venue bracket 명명오해** (`risk/engine.py:179-180`, `models.py:311-318`) — per-order cap을 per-symbol/position cap처럼 명명, MMR 단일티어 정합성 미검사(청산버퍼 과소평가 위험). → 명명 정정 or 실제 누적 반영 + bracket 티어 일관성 assert. (safety S2-5/S2-6)
- [ ] **S3 dead leverage check** (`risk/engine.py:208`) — 구조상 도달불가(거짓보증), `margin_basis:204` 중복 re-min. → tolerance or `min()`. (safety S3-1/quant S3-2)
