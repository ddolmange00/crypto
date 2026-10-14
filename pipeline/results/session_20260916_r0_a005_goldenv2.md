# Session 2026-09-16 — R0 A-005 승인 + T-GOLDEN-V2 READY (대표님 지시)

> 지시: A-005 승인. F1 chronology spec 확정 (close 확정 signal → 차봉
> open 최초 체결, signal봉 high/low 신규 stop/target/exit 사용 금지,
> ATR 등 reference는 decision 이전 확정 정보만; 전략/파라미터/threshold
> 변경 승인 아님). DAG 따라 T-GOLDEN-V2만 actionable로. 기존 golden은
> immutable provenance 보존·overwrite/delete 금지. v2는 신규 artifact로,
> 변경 이유를 F1 erratum에 연결. regression green 전 A-003/A-001 승인·
> Phase2 실행 금지.

## 1. 적용 (R0 API 경유, 이벤트 기록)

- A-005 **APPROVED** (대표님). Spec 원문을 note에 verbatim 고정 +
  `spec_sha256` 병기 (향후 기계 대조용).
- T-GOLDEN-V2: BLOCKED → **QUEUED** (A-005 게이트 통과). dispatch는
  **미실행** (지시는 actionable 전환까지) — 다음 지시 시 manual packet.
- T-GOLDEN-V2 note에 추가: 변경 이유(F1 erratum + C-T-FIX-001 + spec
  해시) + old golden baseline (sha256/bytes, 실측).
- `GOLDEN_V2_BASELINE` 이벤트: old golden 해시·바이트·spec 해시·
  new-file-only 정책.
- R6 current_task 오기입(T-GOLDEN-V2는 EXT 소유) 1건 발견·즉시 정정
  (None). R6/R1/R0 next_action 갱신 + 가드 명시.

## 2. 상태

- `next.ready` = **[T-GOLDEN-V2]** 유일. blocked 5건 (A-003×2,
  A-001 ON_HOLD, D3, A-002). pending A-002/A-003, on_hold A-001.
- A-001 ON_HOLD 유지, golden v2·regression 전 A-003/A-001·Phase2 금지
  가드 유효.

## 3. 검증

- 코드 변경 없음 (데이터·승인만). R0 suite는 직전 81 passed 유지 —
  최종 1회 재실행으로 확인 (아래).
- tracked 변경 0.
