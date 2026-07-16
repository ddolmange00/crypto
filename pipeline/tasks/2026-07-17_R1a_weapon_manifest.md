---
type: task
status: active
updated: 2026-07-17
component: 03_strategy, 04_scenario, 05_entry
tags: [crypto, flow_v3, R1, weapons, manifest, dispatch-brief, stage2-slice6]
---

# 슬라이스 브리프 — R1a: WeaponManifest 계약 + boot 불변식 8종 (구조확정 1 substrate)

> **자기완결 dispatch 패키지 (Stage 2 슬라이스 6).** 설계 SSOT = `01_flow_V3/03_strategy/plan.md §S9`(항목 1~3·8) — 이 브리프와 충돌 시 plan이 이김. R1 근본 = 전략이 4곳(families·blueprints·trigger registry·watcher invalidation registry)에 발려 있어 blueprint 5/8이 죽은 스미어링 — **콜로케이션의 계약 기반**을 이 슬라이스가 만든다. 물리 이동+discovery는 R1b(다음 슬라이스).

## 목표 (1문장)
전략 1개 = `WeaponManifest` 1개(spec+detectors+blueprint+trigger/invalidation evaluators)라는 계약과 **boot 불변식 8종 검증기**를 만들어, 어떤 전략이든 부품 하나라도 미배선이면 조립 단계에서 fail-closed로 잡히게 한다.

## 구현 계약 (소유 파일) — 2026-07-17 lead 판정 반영(codex 0-A 중단 보고 채택)
- `00_auto_trade/src/auto_trade/strategy/manifest.py` (신규 1파일) — WeaponManifest + validate_weapon/validate_arsenal
- `00_auto_trade/src/auto_trade/scenario/` — `ScenarioBlueprint.declared_trigger_keys`/`declared_invalidation_rules` 정적 선언 필드 추가
- **[확장 승인]** `strategy/detector.py` — `produced_anchor_kinds` 정적 계약 추가 · `strategy/families/*.py` — 12 detector에 **실제 산출 그대로** 선언(행위 변경 절대 금지 — 코드에서 추출한 사실만. 선언-blueprint 요구 불일치가 드러나면 그것이 진짜 finding: RED로 표면화하고 목록 보고, 조용한 "수정" 금지)
- `tests/auto_trade/strategy/test_weapon_manifest.py` (신규)
- ※ organ 개명·물리 이동·defaults 해체·불변식⑦(import-lint) = **R1b 소유, 이번 금지**

## lead 판정 3건 (codex 중단 보고에 대한 결정 — 이대로 진행)
1. trigger/invalidation evaluator 키 = 실코드 계약 `tuple[str, str]`(event, confirmation) 그대로 — 문자열 인코딩 금지.
2. 불변식 ⑥ = `produced_anchor_kinds` 계약으로 구현(위 확장). 선언은 관측된 사실만, detector 거동 불변.
3. 불변식 ⑦ = R1b lint 이관(manifest docstring에 명시).

## 변경 상세

### 1. WeaponManifest (frozen dataclass)
필드: `strategy_id` · `spec`(기존 strategy spec 객체) · `detectors`(tuple) · `blueprint`(ScenarioBlueprint) · `trigger_evaluators: Mapping[str, Callable]` · `invalidation_evaluators: Mapping[str, Callable]`.

### 2. boot 불변식 8종 (`validate_weapon(manifest)` → 위반 시 typed error에 전략id+위반항목, `validate_arsenal(manifests)` → 교차 검증)
①`spec.strategy_id == blueprint.owner_strategy_id`(실필드명은 실코드 확인 후 사용 — 0-A) ②spec↔blueprint 전단사(arsenal 수준: blueprint 1개당 전략 1개) ③detector 전단사(모든 declared detector가 실재+역방향) ④선언 sides 포함 ⑤`blueprint.declared_trigger_keys ⊆ trigger_evaluators.keys()` ⑥anchor 생산가능(spec이 선언한 anchor kind를 detector 산출이 커버 — 실코드 계약으로 판정) ⑦weapon↔weapon import 금지(이번엔 manifest 수준 검증 불가 — R1b lint 소관, docstring으로 이관 명시) ⑧`blueprint.declared_invalidation_rules ⊆ invalidation_evaluators.keys()`(05 watcher._INVALIDATION_EVALUATORS가 trigger와 대칭인 2번째 하드코딩 레지스트리 — `entry/watcher.py` 실코드 대조).

### 3. declared 정적 선언
- ScenarioBlueprint에 `declared_trigger_keys`/`declared_invalidation_rules` 필드(기존 blueprint들이 실제 emit하는 키를 실코드에서 추출해 채움 — 추측 금지, materialize 산출과 대조).
- materialize(또는 해당 산출 지점)에서 `emit ⊆ declared` assert — 선언 밖 트리거 emit = 즉시 오류.

### 4. 파일럿 검증 (이동 없이)
현재 8 전략(families 디렉터리 기준)에 대해 **수기 조립 manifest**를 테스트에서 구성 → validate_arsenal이 **현재 죽은 blueprint(트리거/무효화 evaluator 미배선 5/8)를 실제로 RED로 잡는지** 확인 — 이것이 R1의 회귀 재현 테스트다. 죽은 전략 목록은 추측 말고 `entry/watcher.py`의 두 레지스트리와 blueprint 선언을 대조해 열거·주석.

## TDD 순서 (RED→GREEN)
1. RED: 불변식 위반 픽스처 8종(각 불변식당 최소 1) → typed error.
2. RED: 현 8 전략 수기 manifest → validate_arsenal이 미배선 전략을 정확히 열거(죽은 5/8 재현).
3. GREEN: manifest+검증기 구현. 기존 전략/시나리오/진입 테스트 전통과(계약 필드 추가가 기존 생성자 호출을 깨면 기본값 전략은 금지 — 호출부 전수 갱신).

## 안전 제약 (불변)
- 기존 defaults 조립·runtime 경로 무변경(이번 슬라이스는 계약+검증기+선언 필드만 — 소비 배선은 R1b).
- 실거래·mainnet 신설 0 · V2 무손상 · env 토글 금지 · TODO/pass 금지.

## 완료 조건 (전부 EXIT 0)
```
PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q
PYTHONPYCACHEPREFIX=/tmp/crypto-pycache python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra
```

## 경계
weapons/ 물리 이동·app discovery·defaults 해체·confluence dead 삭제·AnchorKind 개방화(전부 R1b) · execute/infra/risk 코어 · V2 트리.

## 검수 판정 및 보완 라운드 (2026-07-17 lead — 2렌즈 code-reviewer+grok 합치, S0=0)

**핵심 판정: anchor-red 3종(A/B/S)은 죽음이 아니라 불변식 ⑥ 모델 오류.** anchor 출처는 이원 — (a)level-book 구조 레벨(런타임 materializer가 supports/resistances/nodes에서 충족, `materializer.py:69-74`) (b)detector micro-anchor. A/B/S는 (a)로 충족하는 살아있는 전략인데 ⑥이 detector 산출만 보고 영구 RED → R1b boot 배선 시 하드블록 = 매매0 변형. 이대로 R1b 진입 금지.

### 보완 배치 (codex 이 라운드 소유)
1. **F1 ⑥ 이원 정합화 (필수)**: 검증기에서 `blueprint.anchor_contract` 요구 kind 중 **`LevelKind` 값 집합(levels/models.py 실코드 import)에 속하는 것은 level-sourced로 분류해 detector 산출 대조에서 제외**, micro-anchor(AnchorKind) 요구만 `produced_anchor_kinds`와 대조. 테스트 재분류: anchor_contract_red 기대값에서 A/B/S 제거(3종 GREEN — "level-sourced"로 열거 보고), micro-anchor 요구 전략의 위반 픽스처는 유지. kind 문자열이 LevelKind·AnchorKind 양쪽에 있으면 그 사실을 테스트로 고정하고 보수적으로(=detector 대조 유지) 판정.
2. **F2 BlueprintDeclarationError 포획**: `materialize_scenario`의 except에 추가 — 선언 drift = 심볼 1건 typed REJECT(사유 포함), 루프 크래시 금지. 테스트: 선언 밖 emit blueprint 픽스처 → REJECT 반환.
3. **F3 동어반복 테스트 교체**: `test_blueprint_declarations_match_factual_materialized_keys`를 실 materialize 실행 대조로 — 최소 A/B/S 3종은 opinion+level_book fixture로 materialize→assert_declared_emissions 실행(기존 scenario 테스트 fixture 재사용).
4. **F4**: malformed-anchor 게이트와 계약충족 검사 독립 평가(가려짐 제거).
5. **F5(defer, R1b)**: declared⊆emit 역방향 + 다분기 규약 — R1b 브리프에 이관. **grok S1 stub 우회도 R1b 구조 봉합**(discovery가 manifest evaluators를 production registry SSOT로 직접 사용 = defaults 해체) — R1b 필수 계약으로 명시.
