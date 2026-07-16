---
type: session-result
status: active
updated: 2026-07-17
component: 03_strategy, 04_scenario
tags: [crypto, flow_v3, stage2, slice6, R1, R1a, weapons, manifest]
---

# 세션 결과 — Stage 2 슬라이스 6: R1a WeaponManifest 계약 + boot 불변식 (구조확정 1 substrate)

> 브리프 = `pipeline/tasks/2026-07-17_R1a_weapon_manifest.md` · 설계 SSOT = `01_flow_V3/03_strategy/plan.md §S9` 항목 1~3·8
> R1 근본 = 전략이 4곳(families·blueprints·trigger registry·watcher invalidation registry)에 발려 blueprint 5/8 사망. R1a = 콜로케이션의 계약 기반, R1b = 물리 이동+discovery.

## [원인]
전략 부품의 스미어링 — 어떤 계약도 "전략 1개 = 부품 완비"를 강제하지 않아 trigger/invalidation evaluator 미배선 blueprint 5종이 조용히 죽어 있었음(V2 매매0 재발 경로).

## [수정 내용]

### 구현 (codex 5.6-sol xhigh — 0-A 중단 1회 + lead 판정 3건 반영 재개, TDD RED 29→GREEN)
- **codex 0-A 중단 (모범 사례)**: 브리프의 evaluator 키 타입(str)이 실코드 계약(tuple[event, confirmation])과 충돌 + 불변식 ⑥ 구현 불가(anchor 계약 부재)를 코드 변경 전 보고 → lead 판정: ①tuple 키 채택 ②`produced_anchor_kinds` 정적 계약 확장 승인(선언=사실만, 거동 불변) ③⑦ R1b lint 이관.
- `strategy/manifest.py` 신설: frozen `WeaponManifest`(spec+detectors+blueprint+trigger/invalidation evaluators) + `validate_weapon`/`validate_arsenal`(typed aggregate error — 위반 전략·항목 열거).
- `scenario/blueprint.py`: `declared_trigger_keys`/`declared_invalidation_rules` **ClassVar** 정적 선언(생성자 무변경 — 회귀 0 확인) + 8 blueprint 실 emit 추출 선언. `materializer`: emit⊆declared 검사.
- `strategy/detector.py`+families 12 detector: `produced_anchor_kinds` 사실 선언.
- **회귀 재현 확정**: 죽은 blueprint 5종 = `B_breakout_day`·`S_sweep_reversal_swing`·`L1_fvg_reclaim_day`·`L3_trendline_bounce_day`·`L2_naked_poc_magnet_scalp` — arsenal 테스트가 정확히 이 5종을 RED로 잡음(2렌즈 "전수·정확" 확정, 6번째 없음).

### 검수 (2렌즈 — grok 모델-독립 + code-reviewer REFUTE, lead 재대조. S0=0)
**결정적 발견 (code-reviewer 정곡 + grok 동일 결)**: 최초 구현의 불변식 ⑥이 detector 산출만 보고 anchor 충족을 판정 — 그러나 **런타임 materializer는 level-book(supports/resistances/nodes) ∪ micro-anchor 이원으로 충족**. A/B/S 3전략은 level-book로 충족하는 살아있는 구조 전략인데 ⑥이 영구 RED → R1b boot fail-closed 배선 시 하드블록 = **매매0 변형(V2 병 재발 클래스)**. "anchor 불일치 3종"은 죽음이 아니라 검증기 모델 오류.

| # | 심각도 | finding | 판정 | 조치 |
|---|---|---|---|---|
| F1 | S2(승격성 S1) | 불변식 ⑥ anchor provenance 런타임 불일치 → A/B/S false-RED | accepted ★ | **이원 정합화**: `LevelKind − AnchorKind` 차집합은 level-sourced로 detector 대조 제외, 중복 kind는 보수 판정. A/B/S anchor축 GREEN·죽은 5종 RED 유지 |
| F2 | S1(grok)/S2 | `BlueprintDeclarationError`가 materializer except 미포획 → 선언 drift가 reject 아닌 루프 크래시 | accepted | typed REJECT 변환(사유 포함) + 테스트 |
| F3 | S3 | "factual materialized" 테스트가 동어반복(materialize 미실행) — A/B/S는 어떤 테스트로도 emit 미검증 | accepted | A/B/S 실 materialize→assert_declared_emissions 통합테스트 |
| F4 | S3 | malformed-anchor 시 계약충족 검사 통째 스킵(가려짐) | accepted | 독립 평가 |
| F5 | S3 latent | declared⊆emit 역방향 미검사 + 다분기 규약 | accepted-defer | R1b |
| F6 | S1(grok) | 검증기가 stub evaluator/거짓 선언에 GREEN(배선 실체 미증명) | accepted-defer ★ | **R1b 구조 봉합 필수 계약**: discovery가 manifest evaluators를 production registry SSOT로 직접 사용(defaults 해체) — 그러면 manifest=배선 실체 |
| F7 | S2 | pickle: MappingProxyType 직렬화 불가 | defer(소비자 0) | 직렬화 필요 시점 재검 |

2라운드: F1~F4 보완은 렌즈 처방 그대로의 기계 구현 — 별도 delta 재검수는 R1b 검수가 validate_arsenal를 boot 소비자로 재검증하는 것으로 갈음(명시 결정).

## [영향 범위]
strategy(manifest 신설·detector 계약·families 선언)·scenario(blueprint 선언·materializer 검사)·테스트. **runtime 조립(defaults) 무변경**(ClassVar — 생성자 호출 불변, code-reviewer 확인). execute/infra/risk/V2 무접촉.

## [검증 결과]
- `pytest tests/auto_trade` → **496 passed** EXIT=0 · `compileall` OK · `safety_invariant_check` PASS
- 죽은 5종 RED·A/B/S anchor GREEN·8 blueprint 선언=실 emit(2렌즈 사실성 확인)

## [남은 위험 요소 / 이관 — R1b 필수 계약]
1. **discovery = manifest evaluators가 production registry SSOT**(F6 — defaults 3종 해체와 동시, stub 우회 구조 봉합).
2. 죽은 5종의 evaluator 실구현(R1b에서 blueprint별 trigger/invalidation evaluator 작성 — 이것이 R1의 본 목적).
3. F5 다분기 declared 규약 · weapon↔weapon import-lint(⑦) · AnchorKind 개방화·TrendlineGeometry 이동(S9 항목 6)·confluence dead 삭제(항목 7).
4. 선재 orphan 발견: `tests/test_auto_trade_scenario_families.py`(존재하지 않는 `00_auto_trade/04_scenario` 참조 — 이 세션 산출 아님, 처분 대표님 확인 필요).
