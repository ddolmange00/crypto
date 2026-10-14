# Session 2026-09-16 — T-GOLDEN-V2 execution (R0 directive, A-005 basis)

> 범위: T-GOLDEN-V2만 수행. A-005 승인 F1 chronology spec 기준 golden v2 신규 artifact
> 확인·검증. old golden immutable 보존(overwrite/delete 금지). 전략/파라미터/threshold/
> C-E1 freeze/HOLDOUT/OOS/prod 수정 금지. A-003/A-001 자체 승인 금지, Phase2 실행 금지.
> 브랜치: `feature/lab-r6-validation`. 커밋 없음(대표님 OK 대기).

## 1. 승인·지시 근거 (실측)

- A-005 `APPROVED` (representative, 2026-09-16T06:31:43Z, `_coord/approvals.json`):
  F1 chronology spec 4항(next-bar-open fill / signal-bar range 사용 금지 /
  decision 이전 확정정보만 / 전략·파라미터·threshold 변경 아님),
  `spec_sha256=35f97ac9ae72ee5bf01f6153141415568bf6a0cb7fe91c26f3afa3ea1960c3d6`.
- T-GOLDEN-V2 `QUEUED`, owner EXT, approval A-005, acceptance
  `{old_golden_preserved, provenance_recorded}` (`_coord/tasks.json`).
- old→v2 변경 사유 연결: F1 chronology erratum
  (C-T-FIX-001, `session_20260916_lab_infra_erratum_fix.md`) + A-005 승인.

## 2. 수행 (data/ 쓰기 0)

- `data/c1_golden.json` 실측: 23196 bytes, sha256 `142ffec8…01dfb` = task 기준값과
  일치, mtime 01:59(무접촉). overwrite/delete 없음.
- `data/c1_golden_v2.json` 실측: 23773 bytes, sha256 `b3df8e6f…` = C-T-GOLDEN-V2
  청구값과 일치. v2 bars == old bars(동일 150봉 fixture), signals 4건 동일,
  trades 2건이 F1 chronology 적용형(entry 65/133, same-bar 132→132 해소).
- 독립 재생성: old fixture bars를 현 코드(`build_golden`)로 temp(`C:/pt/`)에서만
  재계산 → core 7키(bars/signals/trades/fees/ev/equity/spec) 전부 v2와 일치,
  live frozen-spec fingerprint == v2 pinned spec. data/에 쓰지 않음(기존 v2와
  내용 동등이 확인되어 중복 생성 안 함).
- provenance 연결(v2 내장): `basis=A-005 approved F1 chronology spec`,
  `old_golden_sha256=142ffec8…`, `supersedes_for_execution_parity=c1_golden.json`,
  frozen files_sha + `c-e1-frozen-v1` 고정. 관찰 1건: A-005 spec_sha256 수치 자체는
  provenance에 수치로 미포함(basis 문구로만 연결) — artifact 수정 없이 기록만 남김.

## 3. 검증·회귀

- v2 자체 검증: `parity.verify(fixture, v2)` = `[]` (clean).
- old 드리프트 감지(설계대로): old를 현 엔진과 대조 시 기존 4 problems
  (entry 65 구조/fees/ev/equity) — old가 실행 변경을 감지함을 증명, pre-erratum pin 유지.
- 전체 LAB `strategy_campaign_bt/tests` — **59 passed, 0 failed**
  (`--basetemp=C:/pt/gv2reg`). parity 테스트는 v2 포인터에서 green.
- HOLDOUT/OOS 미실행, manifest/lock 부재 유지. `_coord/` 쓰기 0 (tasks/completions/
  approvals/events 불변 — 증거는 본 문서로만 제출).

## 4. 미승인·미실행 선언

- A-003 PENDING, A-001 ON_HOLD 그대로. 자체 승인 없음. Phase2 실행 없음.
- 다음 결정은 대표님·R0 수순(T-GOLDEN-V2 수용 여부, A-003, A-001)에 속함.
