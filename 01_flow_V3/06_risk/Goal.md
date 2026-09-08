---
type: design
status: active
updated: 2026-07-16
component: 06_risk
tags: [crypto, flow_v3, goal, risk, final_form]
authority: final-form Goal
code_target: 00_auto_trade/src/auto_trade/risk/
reference_live: trade/risk/** · trade/entry/executor.py · trade/execute/risk_submit.py
---

# 06_risk — Goal

## 0. 한 줄

**모든 risk-increasing 의도의 유일한 승인자. 양의 순비용 edge를 가능한 크게 활용하되, 모든 배수 적용 뒤
계좌·포트폴리오·유동성·청산·증거금 불변 상한의 최소값으로만 승인한다.**

수익이나 고수익은 보장할 수 없다. 공격성은 보장 문구가 아니라 검증된 edge와 capacity를 낭비하지 않는
결정 규칙으로 구현한다.

## 1. 유일 경로

```text
05 EntryIntent / 08 ManagementIntent
                  │
                  ▼
      06 deterministic risk evaluation
        ├─ DENY(reason codes)
        └─ RiskApproval(intent digest bound, expires)
                         │
                         ▼
                  07 ApprovedOrder only
```

- 06은 alpha·grade·시나리오 좌표를 만들지 않는다.
- 06만 qty, notional, risk_cash, leverage, reservation amount를 확정한다.
- 07은 유효한 `RiskApproval` 없이 risk-increasing 주문을 받을 수 없다.
- 보호·감축 주문도 명시적 06 정책을 거친다. 단, kill 상황의 이미 존재하는 포지션에 대한 정적
  protective reduce-only는 진입 제한과 분리해 항상 위험축소 방향으로 처리한다.

## 2. 입력 계약

### 2.1 `EntryIntent`

05의 scenario/leg geometry, allocation fraction, idempotency identity. 수량·레버리지는 없다.

### 2.2 `EdgeEstimate`

`strategy_id, scenario_id, regime, side, liquidity_state, n_eff, net_r_mean, net_r_lcb,
cost_r, funding_r, capacity_notional, calibrated_at, expires_at, provenance`.

필수 게이트: `net_r_lcb > 0`, fresh, scenario/side 일치. grade와 conviction은 승인량의 직접 입력이 아니다.

### 2.3 `ExecutionFeasibility`

spread, impact, adverse selection, fill probability, participation, gap-through, cancel risk, latency,
capacity의 최신 추정. stale/degraded/unusable이면 신규 risk 0.

### 2.4 `PortfolioRiskSnapshot`

```text
equity, available_balance, daily_pnl, drawdown,
positions(mark, qty, side, entry, finite side-correct SL, leverage, margin mode),
pending/resting/partial reservations,
correlation matrix + cluster mapping + observation quality,
symbol filters, live leverage brackets/MMR, kill state,
snapshot watermark and version
```

open position에 finite side-correct SL이 없거나 correlation/MMR/mark가 불명확하면 risk increase를
fail-closed한다. reduce-only 보호·감축은 허용한다.

## 3. 수학과 단위

모든 가격은 quote currency/coin, 수량은 base coin, notional/risk/margin은 quote currency다.

```text
entry_price  = approved executable reference price
stop_distance_quote = abs(entry_price - stop_price)
stop_frac    = stop_distance_quote / entry_price

risk_cash_target = equity * risk_fraction
notional_from_risk = risk_cash_target / stop_frac
qty_from_risk      = risk_cash_target / stop_distance_quote

actual_notional = qty * entry_price
actual_risk_cash = qty * stop_distance_quote
initial_margin = actual_notional / leverage
```

`SL 거리`라는 무단위 표현을 쓰지 않는다. `risk_R`도 현금·비율과 혼용하지 않는다.

## 4. 공격적 배정

### 4.1 eligibility

다음 중 하나면 FLAT/DENY다.

1. `net_r_lcb <= 0` 또는 edge stale/표본 계약 미달.
2. feasibility stale/degraded, capacity 0, fill probability 0.
3. scenario/intent digest 불일치 또는 intent 만료.
4. data/exchange health가 신규진입 불가 상태.
5. kill, 일손실, drawdown, universe, duplicate 정책 위반.

### 4.2 size authority

목표 risk fraction은 검증된 edge LCB를 입력으로 하는 명시적 `EdgeRiskPolicy`가 산출한다. 정책은
`0 <= risk_fraction <= max_trade_risk_fraction`을 항상 만족하며 grade로 확대하지 않는다. 실측 전 Stage 1
기본값은 보수적 이론 prior이고 Stage 2 locked AcceptanceSpec 결과만 숫자를 바꿀 수 있다.

최종 허용량:

```text
allowed_notional = min(
  notional_from_risk,
  edge.capacity_notional,
  feasibility.capacity_notional,
  participation_depth_capacity,
  remaining_trade_risk_capacity / stop_frac,
  remaining_portfolio_heat_capacity / stop_frac,
  remaining_cluster_capacity / stop_frac,
  remaining_margin_cash * liquidation_safe_leverage,
  symbol_notional_cap,
  venue_bracket_notional_cap,
)
```

어떤 multiplier·Kelly·regime·symbol 정책도 이 min 이후 값을 키울 수 없다. minNotional 미달을 맞추기 위해
수량을 올리지 않고 DENY한다.

## 5. 포트폴리오 위험

### 5.1 heat

- 각 open/pending/partial leg의 `risk_cash`를 포함한다.
- SL 없음·NaN·side 반대 SL은 heat 0이 아니라 `UNKNOWN`이며 신규 risk를 차단한다.
- 같은 reservation을 중복 계상하지 않도록 immutable reservation id로 deduplicate한다.

### 5.2 상관·crowding (S07 구현 — R4 §2-c)

- pairwise rho 임계 하나로 끝내지 않는다.
- rolling correlation matrix는 PSD로 정규화하고 동일방향 cluster marginal risk를 계산한다.
  → **구현**: `risk/joint_allocation.estimate_covariance` (동기 손익 → Ledoit-Wolf 수축 →
  고유값 clipping PSD 투영), 평시/급변 두 창을 `conservative_covariance` 로 보수 채택.
- cold start/unknown pair는 신규 risk에 보수적으로 처리한다.
  → **구현**: 미측정 쌍의 상관은 지어내지 않고 `marginal_risk_charge` 에서 ρ=1(보수 방향)로,
  추정 자체가 부재하면 배분은 독립 문제로 강등하고 그 **사유를 estimate.source 에 싣는다**.
- binary rho deny는 2차 안전선이며 cluster risk budget이 1차다.
- **동시 기회는 개별 Kelly 의 합이 아니다**: `max_r μᵀr − ½rᵀMr` (M = Σ̂ + μμᵀ) 을 비음수·자본·
  깊이 제약 아래 푼다. 동일 ρ 5기회는 독립 가정 대비 `1/(1+4ρ)` 로 수축한다(ρ=0.8 → 0.2381,
  `tests/auto_trade/risk/test_joint_allocation.py`).
- **미측정 ≠ 측정된 음의 엣지**(R4 §15.4): 미졸업 셀은 μ 최적화 대상이 아니라 탐색 열(`explore`)로
  자기 청구를 유지한다 — LCB 로 최적화하면 미측정 셀이 전멸한다. 그 열의 **정보가치 기반 크기**는
  R4 §2-d(S15) 소관이며 S07 은 "지우지 않는다"까지다.
- **폐기(S07)**: 구 3심볼 사전 선별(BTC 앵커 + RS 1위/최하)과 고정 2R/2R/3R 방향 예산. 둘 다
  사이즈를 줄이지 않는 **멤버십 판정**이었고 R4 §2-c 항목 5 가 조건부 분포 입력형 배분으로
  대체했다. 옛 규칙은 리플레이 A/B 비교 기준
  `risk.joint_allocation.LegacyMembershipPolicy` 로만 남는다(라이브 조립은 생성하지 않는다).
- **승인 결속**: 승인·예약은 `allocation_version` + `distribution_digest` 를 싣는다. 예약 cap
  재적용은 그 배분으로 스코프되고(교차 배분 최솟값 ratchet 제거 — 신 배분은 구 예약을 이미
  incumbent 로 계산했다), 부분체결 뒤 배분이 교체됐으면 잔여는 자동 승인되지 않는다
  (`entry_fill_reallocation_required`).

### 5.3 reservations

- leg1 승인과 전체 ladder reservation 생성은 한 transaction이다.
- pending/resting 주문도 margin·heat·capacity를 소비한다.
- leg2/add는 fresh blended entry, remaining qty, SL, leverage bracket, MMR로 재평가한다.
- partial fill은 filled portion과 residual reservation으로 원자 분할한다.
- terminal cancel/reject/expiry/reconcile evidence만 release한다.

## 6. leverage와 청산

- leverage는 공격성 점수가 아니라 허용 notional을 사용 가능한 margin 안에서 담는 수단이다.
- symbol의 최신 venue leverage bracket과 MMR/maintenance amount를 사용한다. 정적 심볼 MMR 상수는
  offline fallback fixture일 뿐 운영 권위가 아니다.
- cross/isolated, one-way/hedge mode를 구분한다.
- 청산가는 mark price 기준으로 계산하고, 구조 SL이 liquidation보다 충분히 먼저 작동하도록 gap/fee/MMR
  buffer를 둔다.
- blended add/partial fill 뒤 매번 liquidation geometry를 다시 계산한다.
- 필요한 입력 하나라도 unknown/nonfinite이면 risk increase DENY.

## 7. 결정 계약

```text
RiskDecision = DENY | APPROVE

RiskApproval:
  approval_id, intent_id, intent_payload_digest,
  portfolio_snapshot_version, kill_epoch, reservation_id,
  symbol, side, leg_id,
  approved_entry_price, stop_price,
  quantity, notional, risk_cash, leverage, initial_margin,
  constraint_bindings[], issued_at, expires_at, policy_version
```

- approval은 intent payload, portfolio snapshot version, monotonic kill epoch에 묶인다.
- 07 제출 직전 TTL·digest·reservation 상태·kill epoch를 one-use transaction으로 확인하고 consume한 뒤
  adapter를 호출한다. evaluate와 submit 사이 kill이 trip되면 epoch 불일치로 제출 0이다.
- 같은 approval id의 다른 payload는 hard collision이다.
- 승인 후 snapshot/version이 변해 exposure가 증가했으면 재승인한다.

## 8. 하드 정책

1. mainnet 주문 endpoint/code/flag 없음. public mainnet data는 read-only shadow 입력만 허용.
2. kill·일손실·drawdown·per-trade·aggregate heat·margin·leverage·liquidation 상한은 non-optional.
3. effective risk는 모든 multiplier 이후 검증한다.
4. `base=5% × scale=10`, total margin `>100%` 같은 합성 config는 validation 단계에서 실패한다.
5. 음의/0 LCB 거래는 Kelly on/off와 무관하게 DENY.
6. risk-reducing order를 신규진입 제한 때문에 가두지 않는다.
7. 06 approval 없이 07 risk-increasing submit 0.

## 9. 완료 조건

> 2026-08-01 실물 동기화 감사 — 증거 상세: `pipeline/results/session_20260801_flowv3_checkbox_realsync.md`

- [x] immutable context/reservation/decision/approval schema — `risk/models.py:350-618` + `test_units_models.py`
- [x] 단위·finite·side-correct geometry property tests — `risk/units.py` + `test_units_models.py:26-98`
- [x] EdgeRiskPolicy와 after-all-multipliers hard ceiling — `edge_policy.py`·`engine.py:234-275`·`sizing.py:385-401`(양자화 후 최종) + 테스트
- [~] open/pending/partial/blended aggregate heat — open+pending+blended 실재; **partial은 상태만 있고 생산자 0**(`PARTIALLY_CONSUMED` 세팅 지점 0건, `effect_store.py:4598` 자인)
- [x] unknown stop/correlation/MMR fail-closed — `engine.py:170-183` 3축 deny + `test_engine.py:564,737,602`
- [~] PSD cluster marginal risk — **S07 구현**: `risk/joint_allocation.py`(Ledoit-Wolf 수축 + Jacobi
  고유값 clipping PSD 투영 + 제약 하 공동 배분 + `marginal_risk_charge` 로 04 arbiter 순차 차감
  결합). **남은 것 = 측정된 cluster 맵**: `app/bootstrap.py:323` 은 여전히 전 심볼 단일 상수
  `crypto-majors` 이므로 cluster heat 는 사실상 포트 전체 캡이다(Σ̂ 는 심볼쌍 축에서 실측한다)
- [~] venue bracket-aware liquidation model — maintenance_amount 포함 isolated 탐색 실재(`liquidation.py:61-98`); multi-tier 배열/재선택 부재(단일 tier 스칼라)
- [x] atomic reservation ledger + replay/CAS — `effect_store.py:1755` 3레코드 원자 prepare + `test_effect_store.py`(6+ 테스트)
- [x] kill/daily loss/drawdown/reduce-only policy matrix — `engine.py:166-176` + reduce-only carve-out(`effect_store.py:5584-5629`) + 테스트
- [x] EntryIntent→RiskApproval→07 ApprovedOrder architecture test — `test_architecture.py:7`·`test_service_architecture.py:40,49`·`test_loops_architecture.py:59,71`
- [~] shadow/replay stress — gap/impact/partial/late-fill/concurrent/crash 전 축 테스트 실재; property-based(hypothesis) 무작위 행렬만 부재
