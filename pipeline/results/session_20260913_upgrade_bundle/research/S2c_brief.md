# S2c — 계획 rung 이 왕복 비용을 갚게 한다: LadderPolicy 를 materializer 에 주입 (astra 구현 브리프)

> **APPROVED-BY-대표님 2026-09-14.** 브리핑·질문 없이 즉시 실행. 커밋 금지. worktree `C:/pt/wt_s2`(detached @ S2b 착륙 커밋). Answer in Korean. Read ONLY the files listed. Minimal diff.

## 사실 (S2b 판정 1 확정)
- `scenario/geometry_primitives/ladder.py:197 add_rung_band` 는 **구조만** 판정(depth 0.5 · half_width 0.12 · boundary_margin 0.15 of entry→invalidation 갭). 비용 판정은 06 ADD 레인 `risk/management.py:365-375`(`rung_improvement <= limits.round_trip_cost_fraction × adverse_entry` → `add_rung_reward_under_fee_floor`)이 소유.
- U13 구조 스탑 이후 갭이 ~0.3% 인 시나리오에서 기본 rung 개선폭 ≈ 0.38×갭 ≈ 0.11% < 왕복 비용 0.12% → **PULLBACK_ADD/BOTH 무기의 계획 rung 이 운영에서 항상 06 에서 거부** = 대표님 "2차매수" 가 실제로는 발화 불가.
- 비용 값의 SSOT = `app/fees.py resolve_round_trip_cost_fraction`(bootstrap.py:59, 1311 에서 해석 → `RiskLimits.round_trip_cost_fraction` 과 동일 값). materializer 는 정책 객체를 kwarg 로 받는 seam 이 이미 있다: `scenario/materializer.py:501 materialize_scenario(..., target_policy, structure_policy, stop_policy, strategy_state)` ← `app/scan.py:884-918 ScanPipeline.__init__(target_policy, structure_policy)` → `:1836-1842` 호출. `apply_structural_stop`(stop_policy 로 후보 스탑을 후처리)이 **같은 형태의 선례**다.

## 할 것
1. `ladder.py`: `@dataclass(frozen=True) class LadderPolicy: min_rung_improvement_fraction: float`(= 왕복 비용 분수 × 안전계수; 안전계수 1.5 `# unverified initial` 는 policy 생성 쪽에 두고 여기엔 최종 분수만) + `DEFAULT_LADDER_POLICY = LadderPolicy(0.0)`(= 현행 동작 byte-identical) + `apply_ladder_economics(candidate, policy) -> candidate`: LEG1 의 형제 `LegRole.ADD` 레그가 있으면 06 과 **같은 산식**으로 개선폭을 잰다(`economic_reference = min(entry_band.low, ...)` LONG / `max(...)` SHORT 대비 rung 의 **불리한 끝**(LONG = band.high, SHORT = band.low)); `improvement < policy.min_rung_improvement_fraction × reference` 이면 rung 을 **필요 개선폭 + half_width 만큼 더 깊게** 재배치하되 `boundary_margin_frac` 청산을 지키고, 그래도 안 서면 ADD 레그를 제거하고 `AllocationPlan` 을 단일 레그 폴백 형태(기존 `ladder_legs_and_allocation` 의 fallback 과 같은 reason 문자열 계약)로 바꾼다 — **정직 강등**, 조용한 유지 금지. 반환 후보의 `input_digest`/geometry digest 계약이 레그 변경을 반영하는지 확인(materializer 가 스탑 후처리 뒤 digest 를 어떻게 다루는지 그대로 따른다).
2. `materializer.py`: `materialize_scenario(..., ladder_policy: LadderPolicy = DEFAULT_LADDER_POLICY)` 추가, `apply_structural_stop` 뒤·`assert_declared_emissions` 앞(또는 그 계약이 요구하는 위치)에서 `apply_ladder_economics` 호출. `second_entry == "NONE"` 후보는 건드리지 않는다.
3. `app/scan.py`: `ScanPipeline.__init__(..., ladder_policy=DEFAULT_LADDER_POLICY)` + isinstance 검증 + `:1836` 호출에 전달(target/structure_policy 와 같은 모양). `app/bootstrap.py`: ScanPipeline 조립 지점에서 `LadderPolicy(min_rung_improvement_fraction=resolve_round_trip_cost_fraction(...) * 1.5)`(안전계수 `# unverified initial`) 주입 — 비용 해석은 :1311 의 기존 호출 결과를 **재사용**(두 번 해석하지 않는다).
4. 테스트 2개(기존 파일): `tests/auto_trade/scenario/test_materializer.py` — (a) 갭 0.3%·비용 0.12% 에서 rung 이 비용 하한 이상으로 깊어지거나 boundary_margin 침범 시 단일 레그로 정직 강등 (b) policy 0.0 이면 byte-identical. `tests/auto_trade/app/test_composition.py` 또는 scan 테스트 — ScanPipeline 이 ladder_policy 를 materializer 에 전달(뮤테이션: 전달 끊으면 red).
5. 실행 1회: `C:/Users/ddolm/orca/crypto/.venv-win/Scripts/python.exe -m pytest -o addopts= -q -p no:cacheprovider tests/auto_trade/scenario/test_materializer.py tests/auto_trade/scenario/test_structural_stop_gate.py tests/auto_trade/app/test_composition.py tests/auto_trade/manage/test_adds.py --basetemp=C:/pt/wt_s2/.pt3` + `scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/app/scan.py 00_auto_trade/src/auto_trade/app/bootstrap.py`.

## 산출
`pipeline/results/session_20260913_upgrade_bundle/research/S2c_report.md`: `[산식(06 과 동일함을 file:line 으로)] [변경 파일:함수] [강등 조건] [테스트 명령 + 요약 줄 원문] [safety 출력] [남은 위험]`.

## 금지
`risk/` 사전 게이트 변경·06 산식과 다른 산식·새 전역/env·무기 blueprint 수정·새 파일(보고서 1개 예외)·07 실행·킬스위치·테스트 양산·전체 스위트.
