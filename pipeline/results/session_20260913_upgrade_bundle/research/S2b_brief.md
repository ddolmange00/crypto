# S2b — 2차진입 rung 이 수수료 하한에 막히는가 + charter 저장 누락 (astra 판정·최소 수정 브리프)

> **APPROVED-BY-대표님 2026-09-14.** 브리핑·질문 없이 즉시 실행. 커밋 금지.

You are implementing in worktree `C:/pt/wt_s2` (detached at the S2′ landing commit). Answer in Korean. Read ONLY the files listed. Minimal diff.

## 판정 1 — 계획 rung 이 운영에서 도달 가능한가 (T2 실측 의심)
- `risk/management.py:365-375` 사전 게이트: `rung_improvement = |economic_reference − adverse_entry|` 가 `limits.round_trip_cost_fraction × adverse_entry`(수수료 0.10% + 지연 2×0.01% ≈ 0.12%) 이하이면 `add_rung_reward_under_fee_floor`.
- U13 구조 스탑 이후 스탑 폭이 ~0.3% 인 시나리오에서 `LadderConfig` 기본 rung(depth 0.5·half_width 0.12·boundary_margin 0.15)의 개선폭은 갭의 0.38 ≈ 0.11% → **하한 이하** (테스트 픽스처 실측: 갭 192 에서 개선 ~73).
- 할 것: `scenario/geometry_primitives/ladder.py` `add_rung_band` 가 스탑 폭(entry→invalidation 갭)만 보고 rung 을 두는지 확인하고, **rung 개선폭이 비용 하한을 갚도록** depth 를 유도한다 — 예: 필요 개선폭 = `round_trip_cost_fraction × entry × safety(1.5, # unverified initial)`; 그 깊이가 `boundary_margin` 을 침범하면 rung 불성립 → 기존 단일 레그 폴백(정직 강등). 비용 값은 blueprint 가 모르므로 **materializer 가 이미 갖고 있는 비용 계약**(04 feasibility 의 `round_trip_cost`/`app.fees` 해석값)을 `LadderConfig` 에 주입하는 기존 seam 을 찾아 쓴다(새 전역 금지). 없으면 보고에 "seam 없음 — 06 사전 게이트가 유일 판정" 이라고 쓰고 코드 변경 없이 판정만 남긴다.
- 테스트 1개(기존 `tests/auto_trade/scenario/test_ladder*.py` 또는 `test_materializer.py`): 스탑 0.3% 후보에서 rung 이 (a) 비용 하한 이상으로 서거나 (b) 정직하게 단일 레그로 떨어진다.

## 판정 2 — S1′ charter 필드가 출생 저장에 실리는가 (S2′ 보고 잔여)
- S2′ 보고: "S1′ 의 `breakeven_min_r`·`tp1_target`·`runner_policy` 를 charter 저장기가 직접 저장하지 않는다" — 재기동 후 복원된 포지션이 S1′ 정책(계획 TP 실현·BE R 조건)을 잃으면 "시나리오에 맞는 관리"가 재기동마다 끊긴다.
- 읽을 곳: `manage/charter.py:359 resolve_management_charter` + charter 를 durable 로 쓰는/읽는 곳(`grep -n "charter" 00_auto_trade/src/auto_trade/infra/effect_store.py app/manage_execution.py` 에서 marker/serialize 지점만). 저장 payload 에 세 값이 없으면 추가(**기존 행은 값 없음 → 기존 book 폴백**, digest/idempotent 계약 유지 — `manage/journal.py` 의 abstain_reasons 처리와 같은 방식). 테스트 1개: 저장→복원 왕복이 세 값을 보존.

## 산출
`pipeline/results/session_20260913_upgrade_bundle/research/S2b_report.md`: `[판정1: 도달 가능/불가 + 산식 근거] [수정 파일:함수 또는 "변경 없음"] [판정2: 저장 여부 + 수정] [테스트 명령 + 요약 줄 원문] [safety_invariant_check 출력(변경 파일이 risk/·app/*_execution.py 면)] [남은 위험]`.

## 금지
새 파일(보고서 1개 예외)·`risk/` 사전 게이트 완화·07 실행·킬스위치·스탑 기하·전역/env 다이얼·테스트 양산·전체 스위트.
