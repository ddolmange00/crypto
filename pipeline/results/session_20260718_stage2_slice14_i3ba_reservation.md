---
type: session-result
status: active
updated: 2026-07-18
component: 10_infra
tags: [crypto, flow_v3, stage2, slice14, I3b, reservation, reaper]
---

# 세션 결과 — Stage 2 슬라이스 14: I3b-a reservation lifecycle (prepare-crash 매매0 봉합)

> 설계 SSOT = `01_flow_V3/10_infra/plan.md` §I3b-a 부분 판정(lead: adapter-독립 부분만 — 수렴 의미론·zero-fill RELEASED·requery 권위는 X9 명시 이관)
> 과정: codex 0-A STOP(수렴 계약 미정의 — 정확) → I3b-a 분할 판정 → codex 부분 구현+자체 검수 S1 2건 발견 STOP → lead 승인 → **OpenAI capacity 장애로 Claude coder(T2) 전환 마감**(팀 표 대체 채널 실증).

## [수정 내용]
- `risk_reservations.expires_at` persistence(PRAGMA migration — 기존 NULL=만료 없음) · 만료 reaper(RESERVED∧만료∧미claim→RELEASED, exclusive 경계 — **prepare-crash cap 영구 점유 = 설계된 매매0 경로 봉합**) · DENIED effect=같은 Tx 원자 RELEASED · FILLED terminal→CONSUMED · zero-fill terminal→RELEASE_PENDING(cap 보수 점유 — RELEASED는 X9 settlement horizon 확정 후) · 관리 NULL-reservation 무접촉.
- codex 자체 검수 S1 2건 승인 보완: ①기존 durable 행 멱등 수렴(DENIED→RELEASED·FILLED→CONSUMED·zero-fill→RELEASE_PENDING — 재실행 diff 0) ②reaper-RELEASED reservation에 fill 유입 시 트랜잭션 전체 rollback(`ReleasedReservationConflict` — cap 진실성>진행).

## [검수] codex 2렌즈(작성 중 — S1 2건 자체 발견) + grok 모델-독립 — **S0=0 · cap 진실성 유지(이중 반환/소비/조기 반환 실경로 없음) · reaper 과잉 수확 없음 · CLAIMED 비수확·exclusive 경계 확인**
잔여(보수 방향 — X9/배선 이관): partial-fill terminal의 PARTIALLY_CONSUMED 미생산(과점유=보수) · DENIED 해제 RESERVED-only CAS latent · migration FILLED 규칙 cum 미검(호출 경로상 무해) · naive expires_at 1건이 reaper Tx 중단(오염 시 회수 정지 = 반-과잉수확 방향) · coder uncertain(FILLED+RELEASE_PENDING 조합 — X9 재확인).

## [검증] tests/auto_trade **651 passed** EXIT=0(슬라이스 전 634) · compileall OK · safety PASS.
