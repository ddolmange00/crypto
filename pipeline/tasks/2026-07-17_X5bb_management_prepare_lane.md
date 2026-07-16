---
type: task
status: active
updated: 2026-07-17
component: 07_execute, 10_infra
tags: [crypto, flow_v3, R3, X5b-b, prepare, management-lane, dispatch-brief, stage2-slice5]
---

# 슬라이스 브리프 — X5b-b: 관리 prepare 레인 (R3 배선 완결부)

> **자기완결 dispatch 패키지 (Stage 2 슬라이스 5).** 선행 = 슬라이스 4(X5b/X5c substrate, 커밋 22b64cc).
> 근거 = 슬라이스 4의 3채널 공통 finding(#8·#9, `pipeline/results/session_20260717_stage2_slice4_protection_path.md`): **prepare가 action 무관하게 RiskReservation+cap 합산을 요구** → ①보호주문이 리스크 예산 만석일 때 DENIED(구조확정 2가 prepare에서 좌초 — 배선 시 S1) ②`reservation_id=f"{position}:reservation"` 충돌로 SL+TP 브래킷·재arm이 ApprovalConflict.

## 목표 (1문장)
PROTECT/REDUCE 주문이 **RiskReservation 없이·cap을 소비하지 않고** prepare→claim을 통과하는 관리 레인을 만들고, 관리 주문 식별을 충돌 없게(브래킷·재arm) 재정의한다.

## 구현 계약 (소유 파일)
- `00_auto_trade/src/auto_trade/infra/effect_store.py` — prepare action-aware 레인 + claim의 reservation JOIN 완화(관리 effect)
- `00_auto_trade/src/auto_trade/execute/models.py` — `_build_management_order` 식별 유도만(다른 계약 불변)
- `tests/auto_trade/infra/test_protection_claim.py`(확장) + 필요한 관련 테스트

## 변경 상세

### 1. prepare 관리 레인 (effect_store)
- `prepare_management(order: ApprovedOrder) -> EffectOutcome` 신설 **또는** prepare 내 action 분기 — 채택 기준: 진입 prepare 계약(reservation 필수·cap 원자 검사)이 **byte-수준 불변**이어야 함. 분기가 진입 경로에 조건 하나라도 얹으면 신설 함수로.
- 관리 레인: `action ∈ {PROTECT, REDUCE}`만 수용(그 외 ValueError). risk_reservations 삽입/검사/JOIN 없음, cap 합산 없음. effect_approvals + effect_outbox 행은 동일하게 생성(멱등 replay·payload conflict 검사 유지 — 같은 approval_id/client_order_id 재호출 = replay 반환).
- `effect_approvals.reservation_id`: 관리 approval은 **NULL** 저장(SQLite: NULL은 FK·UNIQUE 통과). 스키마 변경 없이 기존 `NOT NULL` 제약이 있으므로 — 실제 스키마 확인 후: NOT NULL이면 컬럼 재정의 대신 **관리 전용 sentinel 불가**(FK 위반) → 마이그레이션으로 NOT NULL 해제(신규 테이블 복사 방식은 과함 — `effect_approvals`는 греenfield이므로 CREATE 문 수정 + 기존 DB ALTER 불가 시 재생성 정당화 금지, 테스트 DB는 전부 fresh). **주의: 기존 DB migration은 claimed_at 패턴(PRAGMA 검사) 준수.**
- `claim`: 관리 effect의 SELECT가 risk_reservations JOIN으로 행을 잃지 않게 **LEFT JOIN**으로 완화하되, **진입 effect는 reservation 부재 시 여전히 실패**(LEFT JOIN 후 action별 검증 — durable_reservation_version NULL 허용은 PROTECT/REDUCE만).
- 진입 경로 회귀 0: 기존 prepare/claim 테스트 전통과 + cap 원자 거부 로직 무변경.

### 2. 관리 주문 식별 재정의 (models._build_management_order)
- `intent_id = f"{position_identity}:{action}:{order_kind}"` · `reservation_id`는 관리 주문에서 **무의미해지므로** 동일 파생 문자열 유지하되 unique 필요 없음(FK 미사용) — 단 `effect_outbox.client_order_id UNIQUE`가 재arm 멱등의 실키. 재arm마다 새 client_order_id(호출자 소유 — 슬라이스 4 계약 유지).
- SL+TP 브래킷: 같은 position에 STOP_MARKET+TAKE_PROFIT_MARKET 두 approval — `management_approval_id`가 다르므로(effect_approvals PK) 충돌 없어야 함. 테스트로 고정.

### 3. 테스트 (RED→GREEN)
1. RED `test_management_prepare_requires_no_reservation` — PROTECT prepare(레인) → READY, risk_reservations 행 0.
2. RED `test_management_prepare_consumes_no_risk_cap` — 포트폴리오 cap을 가득 채운 진입 reservation 존재 상태에서 보호 prepare 성공(현재 DENIED 재현).
3. RED `test_bracket_stop_and_tp_prepare_without_collision` — 같은 position SL+TP 두 approval 모두 READY.
4. RED `test_rearm_sequence_prepares_unique_effects` — 재arm 2회(다른 client_order_id) 모두 READY.
5. RED `test_management_lane_rejects_entry_actions` — ENTRY/ADD를 관리 레인에 넣으면 ValueError.
6. 회귀: 진입 prepare가 reservation 없이 호출되면 기존과 동일 실패 + 전 스위트 통과.
7. E2E: kill trip 중 관리 레인 prepare→claim CLAIMED (합성 reservation 없이 — 슬라이스 4 테스트의 synthetic fixture 대체).

## 안전 제약 (불변 — 절대)
- 진입 prepare/claim 판정 byte-수준 불변(원자 cap 검사·4축 CAS·reservation CAS). 관리 레인은 PROTECT/REDUCE만.
- 실거래·mainnet 신설 0 · V2 무손상 · env 토글 금지 · TODO/pass 금지.

## 완료 조건 (검증 명령 — 전부 EXIT 0)
```
PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q
PYTHONPYCACHEPREFIX=/tmp/crypto-pycache python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra
```

## 경계 (건드리지 않는 것)
데드맨/08 발원·protection_lost·adapter(X4b)·TIGHTEN 경로(빌더 재사용 금지 lock 유지)·claim 4축 CAS·V2 트리.
