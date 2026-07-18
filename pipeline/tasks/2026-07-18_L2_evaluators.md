---
type: task
status: active
updated: 2026-07-18
component: 03_strategy, 05_entry
tags: [crypto, flow_v3, stage2, slice25, L2, naked_poc, dispatch-brief]
---

# 슬라이스 브리프 — L2 naked-POC evaluator 2종 + 선터치 재검증 → ACTIVE 승격

> 실측 SSOT = researcher 산출(태스크 로그 — 요지 아래). **fact 생산은 완성**(`levels/naked_poc.py` build_naked_poc_facts → `LevelBook.naked_pocs`, 터치판정·UNKNOWN/EXPIRED fail-close·replay 테스트 완비). 갭 = evaluator 2종(빈 dict)·선터치 재검증·state 플립.

## lead 설계 판정 3건 (준수 — 모순 시 STOP)
1. **선터치 재검증 = snapshot-only**: watcher 계약(TriggerEvaluator=Callable[[LegSpec,Side,SymbolSnapshot],…]) 확장 금지(전 무기 공용 시그니처 — 폭발반경 과대). 탐지 이후 닫힌 M15 봉들의 [low,high]가 POC band와 overlap하면 선터치. 해상도=M15 closed(intrabar 불가시 — 문서화, H1 fact 대비 4× 개선). POC band·기준시각은 blueprint가 leg/invalidation 선언에 실어 evaluator가 읽을 수 있게(기존 계약 안에서 — 표현 불가 시 file:line STOP).
2. **슬라이스 8 유보 판정 해소 — closed-bar 계열로**: trigger `("npoc_reversal_entry_window","mark_remains_inside_closed_reversal_body")` = 기존 `mark_inside_band_evaluator` 의미론(닫힌 reversal body 밴드 + 현재 mark — 전 무기 동일 패턴, 신규 live-mark 제품 표면 아님). 참고 = `entry/trigger.py:110-124`. invalidation `"closed_bar_breaks_reversal_extreme"` = closed M15 close가 reversal 극단 밖 — `entry/invalidation.py:52-71` 패턴·side 대칭.
3. **선터치 = invalidation 사유**(트리거 보류 아님): naked POC magnet 명제는 POC가 먼저 터치되면 소비됨 → 시나리오 무효. L2 invalidation evaluator = (closed bar breaks reversal extreme) OR (closed M15 bar가 탐지 이후 POC band 터치).

## 구현
- `weapons/L2_naked_poc_magnet_scalp/evaluators.py`: 빈 dict → TRIGGER_EVALUATORS/INVALIDATION_EVALUATORS 구현(위 키 — blueprint.py:15-18 선언과 정합). 필요 시 blueprint의 leg/invalidation 선언에 POC band 전달 배선(blueprint.py:38-45·:99-105 disqualifier `session_poc_touched`/`npoc_untouched` 계약 실독).
- `manifest.py`: `StrategyState.ACTIVE` + `disabled_reason` 제거(spec.py:143-146 동시 강제) → validate_arsenal invariant 5·8 통과 = **17 ACTIVE**.
- 터치 판정 수식은 fact 생산자와 동일 규약(`naked_poc.py:177-185` band overlap `bar.low≤band.high and bar.high≥band.low`) 재사용 — 이원화 금지.

## TDD·완료·경계
RED: trigger 참/거짓(mark in/out of reversal body·not_before 창)·invalidation(극단 이탈 발화/비발화·**선터치 케이스**: 탐지 후 M15 봉이 POC band 관통→invalidated·비관통→유지)·side 대칭·ACTIVE 승격 후 validate_arsenal GREEN(로스터 전수 테스트 갱신 17). 완료 = pytest tests/auto_trade EXIT 0·compileall·safety. execute/risk/levels 생산자·타 무기 무접촉. git commit 금지. 0-A STOP = 기존 계약(LegSpec/InvalidationSpec)이 POC band·기준시각을 실을 수 없을 때.
