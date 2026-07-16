---
type: session-result
status: active
updated: 2026-07-17
component: 07_execute, 10_infra
tags: [crypto, flow_v3, stage2, slice5, R3, X5b-b, prepare, management-lane]
---

# 세션 결과 — Stage 2 슬라이스 5: X5b-b 관리 prepare 레인 (R3 배선 완결부)

> 브리프 = `pipeline/tasks/2026-07-17_X5bb_management_prepare_lane.md` · 봉합 대상 = 슬라이스 4 #8(#cap 좌초)·#9(id 충돌)

## [원인]
prepare가 action 무관하게 RiskReservation+cap 합산 요구 → ①보호주문이 리스크 예산 만석에서 DENIED(구조확정 2가 prepare에서 좌초) ②`reservation_id` 유도에 action/kind 부재 → SL+TP 브래킷·재arm ApprovalConflict.

## [수정 내용]

### 1차 구현 (codex 5.6-sol xhigh, TDD RED 9→GREEN)
- `prepare_management(order)` 신설: PROTECT/REDUCE만 수용, **RiskReservation 없음·cap 불소비**, effect_approvals(reservation_id=NULL)+outbox+자체 projection 원자 생성, 멱등 replay(진입↔관리 교차 위조는 `reservation_id is not None` 분기로 conflict).
- 스키마: `effect_approvals.reservation_id` NOT NULL 해제(nullable UNIQUE — SQLite 다중 NULL 허용·FK NULL 통과).
- claim: risk_reservations LEFT JOIN + **ENTRY/ADD NULL-guard**(reservation 부재 → ApprovalConflict — 진입 엄격성 보존, 삭제 테스트로 고정).
- 관리 식별: `intent_id`에 order_kind 포함(`:protect:stop_market` vs `:protect:take_profit_market`) → 브래킷 충돌 해소.
- **진입 prepare 판정 SHA-256 동일 증명**(codex) + `test_entry_prepare_still_requires_reservation`.

### 검수 (2렌즈 — grok 모델-독립 + safety-auditor REFUTE, lead 재대조. 수식 표면 부재로 quant 생략)
**S0 = 0 (양 채널 일치).** 진입 회귀(LEFT JOIN 약화)·레인 오용(ENTRY 주입/교차 위조)·SQLite NULL 의미론 전부 반증(rejected). **#8 관리 레인 봉합·#9 봉합.**

| # | 심각도 | finding | 판정 | 조치 |
|---|---|---|---|---|
| 1 | S1(grok)/S2(safety) | 구스키마(NOT NULL) DB에서 prepare_management IntegrityError → SL 미배치 | accepted(잠재 — greenfield라 실노출 0) | **rebuild migration**(PRAGMA notnull 감지→copy-swap, claimed_at 패턴) |
| 2 | S2 | prepare()가 여전히 PROTECT+합성 reservation 수용(이중 경로) | accepted | **prepare action 가드**(ENTRY/ADD만 — 단일 경로) |
| 3 | S2 latent ★ | 보호주문 자체 projection이 protection_debt 합산 오염 — X4b에서 STOP fill 기록 시 debt 날조(진입 차단) (양 채널) | accepted-defer | **X4b/reducer 배선 계약**: reduce/protect projection은 debt 합산 제외(action 구분 필수) |
| 4 | S3 latent | 브래킷 레그별 distinct management_approval_id는 호출자 계약(코드 미강제, fail-closed) | accepted-defer | 08 manage producer 슬라이스 문서 계약 |
| 5 | S3 latent | I3b reaper가 NULL reservation approval을 가정 없이 처리해야 | accepted-defer | I3b 슬라이스 노트 |
| 6 | S3 | claim NULL-guard가 action-keyed(digest 결합으로 등가) | rejected | digest가 action을 봉인 — 등가 |

### 2라운드 (fix delta — grok)
**판정: S0=0 · 보완 2건 봉합 확인**(prepare 가드 — 진입 판정 본체 불변 · rebuild migration — claimed_at 이후 같은 트랜잭션·outbox 비터치). 잔존 S2/S3 3건 즉시 보강: FK OFF 명시 pin · migration 데이터 보존 테스트(legacy 행 보존 assert) · INSERT SELECT 컬럼 명시(순서 의존 제거). 최종 467 passed.

## [영향 범위]
`infra/effect_store.py`(prepare_management·LEFT JOIN·스키마·가드·migration) · `execute/models.py`(관리 intent_id에 kind) · `tests/auto_trade/infra/test_protection_claim.py`. 진입 prepare/claim 판정 불변(SHA 증명+가드는 도달불가 경로 신설 거부만). V2 무손상.

## [검증 결과]
- `pytest tests/auto_trade` → **467 passed** EXIT=0 (슬라이스 전 455 → codex 465 → 보완 후 467)
- `compileall` OK · `safety_invariant_check` PASS
- cap 만석 상태에서 보호 prepare 성공(실측 테스트) · kill trip 중 관리 레인 prepare→claim CLAIMED(합성 reservation 제거)

## [남은 위험 요소 / 이관]
- **★ X4b 배선 계약**(#3): reduce/protect projection의 debt 합산 제외 — reducer/X4b 슬라이스 필수 게이트.
- #4 브래킷 id 계약(08)·#5 reaper NULL-guard(I3b).
- R3 잔여 최신화: substrate+prepare 레인 완결 → 남은 것 = 데드맨·protection_lost·adapter(X4b)·TIGHTEN 분리·08 발원 배선.
