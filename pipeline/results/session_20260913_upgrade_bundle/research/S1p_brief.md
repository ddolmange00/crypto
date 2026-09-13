# S1′ — 시나리오에 맞는 포지션관리 정책 (astra 구현 브리프, S1 worktree 이어서)

You are implementing in this worktree (cwd = `C:/pt/wt_s1`, S1 변경이 이미 들어 있음: `manage/service.py`·`priority.py`·`tests/auto_trade/manage/test_service_soft.py` — peak 잠금선 + 잠금 불가 시 PARTIAL_EXIT). Answer in Korean. Read ONLY the files listed. Minimal diff. Do not commit.

## 대표님 규칙 (2026-09-14 확정 — 이것이 정책의 전부다)
1. **익절**: 1차적으로는 **진입 때 설정한 익절 목표까지 기다린다**. 지금처럼 찔끔찔끔 부분익절하지 않는다. 단 **무효화 조건**이 뜨면 상황에 따라 익절(일부/전부).
2. **본절(BE) 스탑**: "충분히 먹을 만큼 올라왔을 때"만 건다. 시간 조건 아님.
3. **불타기**: 추세가 살아 있다고 판단되면 증량(PYRAMID) — 시나리오가 허용한 경우만.
4. **물타기/불타기 정교하게**: 시나리오의 `second_entry` 선언(S2′: NONE/PULLBACK_ADD/PYRAMID_ADD/BOTH)에 맞춰서만. 무효화 뜨면 2차진입 없이 손절.
5. **손절선 타이트 금지**(U13 담당 — 여기선 스탑 기하 불변).
핵심: 각 패밀리·진입별 시나리오 → 그 시나리오에 맞는 관리. 관리 층은 **시나리오가 선언한 charter** 를 읽는다. 전역 다이얼로 뭉개지 않는다.

## 사실 (실측)
- 라이브 BTC short(`scenario-7d9839b8…`): `max_favorable_r 3.081` → `favorable_r 1.604` 로 1.5R 반납. 마지막 원장 `situation=target_zone_reached action=tighten_stop accepted stop=77250.20`(entry 77364.20) — **목표 구역에 도달했는데 계획 TP(`PayoffPlan.targets[0].exit_frac`, A_pullback 은 0.60)를 실현하지 않고 tighten 만 됐다.** 재기동 후 897× `exhaustion_giveback/tighten_stop/no_stop_candidate:floor_no_improvement`.
- 관리 정책표 = `manage/priority.py` 140-180(`_PolicyEntry`: PROFIT_BARRIER_REJECTION→PARTIAL_EXIT, BREAKEVEN_EARNED→TIGHTEN, EXHAUSTION_GIVEBACK→TIGHTEN, TIME_BUDGET_EXHAUSTED→FULL_EXIT …). 소프트 사실 생산 = `manage/soft_facts.py`(BREAKEVEN_EARNED·EXHAUSTION_GIVEBACK·TREND_ALIVE·HEALTHY_PULLBACK·PROFIT_BARRIER_REJECTION). 목표 도달 = `target_zone_reached`(grep `TARGET_ZONE_REACHED` in `manage/`). BE 시간 조건 = `manage/payoff.py:211 min_seconds_before_breakeven=9*60`, proof = `lifecycle._DEFAULT_PROOF_R 0.5`. 부분익절 비율 = `payoff.tp1_scaleout_base 0.5`. 시나리오→관리 인계 = `scenario/models.py:645 ManagementCharterSpec` → `manage/charter.py:359 resolve_management_charter`(출생 1회 불변) → `effective_*` 리졸버.
- 2차진입 생산자 = `manage/adds.py`(PLANNED_LADDER_READY 물타기 · PYRAMID_PROOF_READY 불타기), 무효화 시 `SCALE_IN_INVALIDATED→CANCEL_RESTING`.

## 읽을 파일
`manage/priority.py` 전체 정책표 · `manage/soft_facts.py` 85-125, 188-215 · `manage/payoff.py` 175-300, 860-930, `tp1_scaleout` 1260-1290 · `manage/service.py` (S1 변경 부분 + `_assemble_*`, 2330-2350, 2650-2700) · `manage/charter.py` 1-60, 359-430 · `manage/adds.py` 1-60, `AddConfig` 134- · `manage/lifecycle.py`(proof_r) · `scenario/models.py` 600-660(ExitPolicy·ManagementCharterSpec) · `app/manage_execution.py` 2540-2570, 2900-2930 · 테스트 `tests/auto_trade/manage/test_service_soft.py`, `test_payoff.py`, `test_stop_noise_floor.py`, `test_adds*.py`.

## 할 것 (규칙 → 코드, 최소 변경)
1. **목표 도달 = 계획 TP 실현**: `target_zone_reached` 상황의 선출 액션을 `PARTIAL_EXIT`(exit_frac = 시나리오 `TargetSpec.exit_frac`, 잔여 = 러너) 로. 왜 BTC 사례에서 tighten 만 됐는지 코드 경로로 확정(가설 금지) → 수정. 러너 잔여는 시나리오 `runner_policy`(structure_trail)대로.
2. **목표 전 찔끔 익절 금지**: `PROFIT_BARRIER_REJECTION → PARTIAL_EXIT` 등 목표 전 P3 부분익절을 **무효화·반전 증거 동반 시에만**(disqualifier / structural invalidation / REVERSAL_EVIDENCE 가 같은 틱에 있을 때) 허용, 아니면 HOLD/TIGHTEN. S1 의 반납 국면 절반 실현은 "증명 러너가 peak 대비 cap 이상 반납 = 상황별 익절"이므로 유지하되, **목표 미도달 러너의 반납이 아니라 목표 도달 후 잔여 러너**에만 적용되도록 조건을 좁힐 수 있으면 좁힌다(근거 1줄).
3. **BE 조건**: `min_seconds_before_breakeven`(시간) 을 BE 선출 조건에서 제거하고 R 조건으로 — `breakeven_min_r`(charter 로 시나리오가 선언; 기본 1.0R `# unverified initial`, `PayoffConfig` 에 1개 필드). BREAKEVEN_EARNED 생산자가 `favorable_r ≥ breakeven_min_r` 일 때만 발화.
4. **불타기**: `PYRAMID_PROOF_READY` 가 charter `second_entry ∈ {PYRAMID_ADD, BOTH}` 이고 `TREND_ALIVE` 동반일 때만; `PLANNED_LADDER_READY` 는 `{PULLBACK_ADD, BOTH}` 일 때만; 무효화 증거 있으면 둘 다 침묵(S2′ 와 같은 seam — S2′ 가 먼저 착륙하면 그것을 읽고, 아니면 charter 필드 1개로 두고 보고에 명시).
5. **시나리오→관리 인계**: 위 선언(`second_entry`, `breakeven_min_r`, TP exit_frac)이 `ManagementCharterSpec` → `resolve_management_charter` 를 통해 출생 시 고정되도록. 전역 book 값은 charter 없을 때의 폴백만.

## 테스트 (딱 이만큼, 1회)
기존 파일에 케이스 추가: ① 목표 도달 → PARTIAL_EXIT(exit_frac) ② 목표 전 PROFIT_BARRIER_REJECTION 단독 → HOLD/TIGHTEN, 무효화 동반 → PARTIAL ③ BE 는 시간 무관 R≥breakeven_min_r ④ second_entry=NONE 이면 두 ADD 생산자 침묵. 명령: `C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q tests/auto_trade/manage/test_service_soft.py tests/auto_trade/manage/test_payoff.py tests/auto_trade/manage/test_stop_noise_floor.py tests/auto_trade/manage/test_adds*.py tests/auto_trade/manage/test_priority*.py --basetemp=C:/pt/wt_s1/.pt` + `scripts/diagnostics/safety_invariant_check.py --paths <변경 파일>`.

## 산출
`pipeline/results/session_20260913_upgrade_bundle/research/S1p_report.md`: `[BTC 사례 원인(코드 경로)] [규칙 1~5 → 변경 파일:함수] [테스트 명령 + 요약 줄 원문] [safety_invariant_check 출력] [남은 위험]`. 커밋 금지.

## 금지
새 파일·새 액션 enum·스탑 기하/노이즈 floor 값·07 실행·킬스위치·`risk/` 변경·전역/env 다이얼·테스트 양산·전체 스위트.
