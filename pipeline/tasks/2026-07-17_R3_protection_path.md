---
type: task
status: active
updated: 2026-07-17
component: 07_execute, 10_infra
tags: [crypto, flow_v3, R3, protection, X5b, X5c, dispatch-brief, stage2-slice4]
---

# 슬라이스 브리프 — R3: 보호주문 경로 (X5b) + 보호 레인 (X5c)

> **자기완결 dispatch 패키지 (Stage 2 슬라이스 4).** 설계 SSOT = `01_flow_V3/07_execute/plan.md` §X5b·§X5c (충돌 시 plan이 이김).
> 선행: 슬라이스 2(claim 4축 CAS, 6819fd5) · 슬라이스 3(kill 생산자, 02533b9).

## 목표 (1문장)
보호/축소 주문을 실제로 만들 수 있게 하고(X5b: ManagementApproval + 보호빌더 + STOP OrderKind + ProtectionEvent 생산자), claim이 보호주문을 진입 전용 denial로 죽이지 못하게(X5c: action-aware 레인) 하여 구조확정 2(리스크-감소 보호경로, kill 불차단)를 코드로 실현한다.

## 근본원인 (lead 실코드 확인)
- `execute/models.py:233` — `build_approved_order`가 PROTECT/REDUCE를 ValueError 거부("position-bound management approval is required" — 그 관리승인 모델이 없음).
- `execute/models.py:274,307` — `reduce_only=False` 하드코딩 → reduce_only 주문 구성 불가.
- `ProtectionEvent`(lifecycle.py:151) 소비자는 완비(apply_protection_event:295, debt:214-215, engine deny:83) — **생산자 0**.
- 결과: 첫 체결 → protection_debt = cumulative_filled > 0 → 모든 후속 진입 영구 거부 + 포지션 SL 없이 방치.
- `infra/effect_store._durable_denial_reason:566-` — action 무관 4축 denial → kill trip 중 보호주문도 DENIED = 구조확정 2 위반(latent — 보호경로 생기는 순간 S0급).

## 구현 계약 (소유 파일)
- `00_auto_trade/src/auto_trade/execute/models.py` — OrderKind 확장 + ManagementApproval + 보호/축소 빌더 (기존 진입 빌더·검증 계약 불변)
- `00_auto_trade/src/auto_trade/execute/protection.py` (신규 1파일 허용) — ProtectionEvent 생산 오케스트레이션(순수 함수)
- `00_auto_trade/src/auto_trade/infra/effect_store.py` — claim action-aware denial (X5c). **진입 경로의 4축 CAS 판정은 불변**
- `tests/auto_trade/execute/` + `tests/auto_trade/infra/` 해당 테스트

## 변경 상세

### X5b-1 OrderKind + ManagementApproval
- `OrderKind`에 `STOP_MARKET`, `TAKE_PROFIT_MARKET` 추가.
- `ManagementApproval` frozen dataclass 신설(08 발원, 06 미경유 — 리스크-감소 전용): `management_approval_id`, `position_ref`(scenario_id·leg_id·symbol·side), `action(REDUCE|PROTECT만 허용)`, `quantity`(REDUCE) 또는 `close_position: bool`(PROTECT 전량), `stop_price`/`take_profit_price`(PROTECT), `issued_at`/`expires_at`. __post_init__: aware datetime·finite·positive·action 화이트리스트·**리스크-증가 action 거부**.
- 진입용 `RiskApproval`과 완전 분리 — 서로 대체 불가(타입으로 강제).

### X5b-2 보호/축소 빌더
- `build_protective_order(management_approval, projection, *, client_order_id) -> ApprovedOrder` — `reduce_only=True`, `quantity = projection.cumulative_filled_quantity` **같은 float 복사**(반올림·재계산 금지 — debt exact 0의 근거), side = 포지션 반대방향 청산 의미론(ApprovedOrder.side는 주문 방향 — 보호주문은 포지션 side의 반대), stop 방향 부호 검증(long 보호 SL < 진입가 방향 등은 08 소관이므로 여기선 finite·양수만).
- `build_reduce_order(...)` — `reduce_only=True`, quantity ≤ projection.cumulative_filled_quantity 검증.
- 기존 `build_approved_order`(진입·ADD)는 무변경 — `models.py:181-182`(리스크-증가 reduce_only 금지) 유지.
- ApprovedOrder 재사용(계획 판정 "dataclass 유지") — approval_id 슬롯 = management_approval_id, reservation_id/intent 슬롯 = position_ref 유도 값(라벨 오염 금지: `mgmt:` prefix로 명시). payload_digest는 보호 필드 포함 재계산.

### X5b-3 ProtectionEvent 생산자 (`execute/protection.py`)
- `plan_protection(projection, management_approval, *, client_order_id) -> ApprovedOrder | None` — 진입 projection이 FILLED/PARTIAL(cumulative>protected)일 때 STOP_MARKET 보호주문 산출, debt 0이면 None.
- `protection_ack_event(projection, *, source_sequence) -> ProtectionEvent` — 보호주문 ack 시 `protected_quantity = projection.cumulative_filled_quantity`(same-float) emit.
- partial 재arm: 추가 fill로 cumulative 증가 → plan_protection이 새 보호주문(갱신 qty) 산출.
- 순수 함수만 — 스케줄링/데드맨 타이머/supervisor 배선은 이 슬라이스 밖.

### X5c claim action-aware 레인
- `effect_store.claim` 내 `_durable_denial_reason`: `order.action ∈ {PROTECT, REDUCE}`이면 kill_entries/kill_epoch/portfolio_version/bracket_version/health_version denial **전부 스킵**(진입전용화). expiry(now)와 상태(READY)·payload 무결성 검사는 유지.
- 진입/ADD 경로 판정은 byte-동일 유지.

## 안전 제약 (불변 — 절대)
- 진입 4축 CAS(슬라이스 2)·kill 생산자(슬라이스 3)·`models.py:181-182` 리스크-증가 reduce_only 금지 무변경.
- 실거래·mainnet 신설 0 · V2(`trade/`·`bot_app/`) 무손상 · env 토글 신설 금지 · TODO/pass 금지.
- 보호주문은 reduce_only=True 불변 — reduce_only=False인 PROTECT/REDUCE 구성 경로가 생기면 안 됨(빌더·__post_init__ 이중 방어).

## TDD 순서 (RED → GREEN — RED 실패 확인 후 구현)
1. RED `test_protect_claim_passes_during_kill_trip` — kill trip 중 PROTECT claim 통과(현재 DENIED = 버그 재현) / 같은 조건 진입 claim DENIED.
2. RED `test_first_fill_protection_cycle_unblocks_entries` — 진입 체결→plan_protection→ack→ProtectionEvent→debt exact 0→후속 진입 engine deny에 protection_debt 없음(현 영구거부 반증).
3. RED `test_partial_fill_rearms_protection` — 추가 fill 후 새 보호주문·debt 재수렴 0.
4. RED `test_protective_builder_enforces_reduce_only_and_same_float_quantity`.
5. RED `test_management_approval_rejects_risk_increasing_action`.
6. RED `test_entry_builder_still_rejects_protect_reduce` (기존 계약 회귀 고정).
7. GREEN 구현 → 회귀 전통과.

## 완료 조건 (검증 명령 — 전부 EXIT 0)
```
PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q
PYTHONPYCACHEPREFIX=/tmp/crypto-pycache python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra
```

## 경계 (건드리지 않는 것)
X4b stop/TP 체결 시뮬 · X2b venue 양자화 · (scenario_id,leg_id) 동시성 CAS · 데드맨 타이머 supervisor 배선 · 08 manage 정책(stop 산출 로직) · observe/strategy/scenario/entry 코어 · V2 트리.
