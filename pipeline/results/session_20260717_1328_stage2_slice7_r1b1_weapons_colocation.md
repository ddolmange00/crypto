---
type: session_result
status: complete
date: 2026-07-17
component: 03_strategy, 04_scenario, 05_entry, 00_app
historical_task_in_git: 2026-07-17_R1b1_weapons_colocation.md
tags: [flow_v3, stage2, slice7, R1b-1, weapons, discovery]
---

# Stage 2 slice 7 — R1b-1 weapons colocation

## 결과

- 8개 전략을 `00_auto_trade/src/auto_trade/weapons/<strategy_id>/`로 이동하고 각 패키지를
  `manifest.py`, `detectors.py`, `blueprint.py`, `evaluators.py`, `__init__.py` 5개 파일로 고정했다.
- production `assemble_weapons()`는 package discovery 결과만 받아 ACTIVE 3종에
  `validate_arsenal()`을 적용하고, `WeaponAssembly`의 5개 생산물을 조립한다.
- DISABLED 5종은 `StrategyState.DISABLED_MAINTENANCE`와
  `disabled_reason="evaluator 미구현 — R1b-2"`를 보존하되 blueprint/detector/evaluator production
  조립에서 제외한다.
- `InvalidationEvaluatorRegistry`를 신설하고 `watch_leg()`에 trigger/invalidation registry를 모두
  명시 주입했다. 전역 `_INVALIDATION_EVALUATORS`는 삭제했다.
- `BootPort.set_weapon_ids()`를 추가했다. `RuntimeController`는 임의 ID 집합이 아니라 검증된
  `WeaponAssembly`만 받고 `assembly.weapon_ids`를 reconcile 전에 주입한다.
- `strategy/defaults.py`, `scenario/defaults.py`, 구 `strategy/families/`, 구
  `scenario/blueprints/` Python source를 제거하고 모든 defaults 소비 테스트를 discovery fixture로
  이관했다.
- `OpinionGrade`, `confluence_score`, `evidence_breadth_eff`, `grade`와 관련 dead 계산을 삭제하고
  `group_scores`, `disposition`은 유지했다.
- `strategy/families/common.py`는 `strategy/primitives.py`로, blueprint 공유 organ은
  `scenario/geometry_primitives/`로 이동했다.

## TDD 증거

RED를 먼저 확인한 계약:

1. `auto_trade.app.composition`/`auto_trade.weapons` 부재, `RuntimeController(..., weapon_ids)` 구형
   계약, 전역 invalidation evaluator, confluence dead 필드가 새 계약 테스트를 실패시켰다.
2. 상대경로 cross-weapon fixture는 기존 lint가 탐지하지 못해 실패했다.
3. `from auto_trade.weapons import weapon_b`, `from .. import weapon_b`, nested module fixture는 기존
   lint가 3개 위반을 누락해 실패했다.
4. `RuntimeController(..., weapons=WeaponAssembly)` RED는
   `TypeError: __init__() got an unexpected keyword argument 'weapons'`였다.
5. partial manifest production assembly RED는 `assemble_weapons((manifest,))`가 예외 없이 성공해
   `Failed: DID NOT RAISE <class 'TypeError'>`였다.

GREEN 후 전체 `tests/auto_trade` 회귀가 통과했다.

## 검수

- 역할 1 — contract audit(read-only): task/plan/실식별자/소비 경로를 대조했고 신규 설계 충돌 0건.
- 역할 2 — contract adversarial review(read-only): assembly provenance S1, import-lint 우회 S2,
  `__pycache__` layout 오인 S2를 제기했다.
- 역할 3 — safety adversarial review(read-only): 임의/부분 weapon ID가 boot로 유입 가능한 S1을
  독립 재현했고 mainnet/risk/execute 변경은 없다고 판정했다.
- accepted finding은 모두 RED 재현 또는 회귀 테스트로 보완했다. 최종 S0는 0건이다.
- 로컬 `/indie-review` backend는 `Connection error`로 실행 불가했다. 외부 provider로 우회하지 않았다.
- 이 세션에서는 `/deep-review` 전용 실행 도구를 사용할 수 없어 위 두 독립 read-only REFUTE 검수로
  대체했다.

## 최종 검증 — 2026-07-17 KST

### 1. tests

Command:

```bash
PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q
```

EXIT `0`, exact output:

```text
/Users/ljm/Library/Python/3.9/lib/python/site-packages/urllib3/__init__.py:35: NotOpenSSLWarning: urllib3 v2 only supports OpenSSL 1.1.1+, currently the 'ssl' module is compiled with 'LibreSSL 2.8.3'. See: https://github.com/urllib3/urllib3/issues/3020
  warnings.warn(
........................................................................ [ 14%]
........................................................................ [ 28%]
........................................................................ [ 42%]
........................................................................ [ 57%]
........................................................................ [ 71%]
........................................................................ [ 85%]
........................................................................ [100%]
```

### 2. compileall

Command:

```bash
PYTHONPYCACHEPREFIX=/tmp/crypto-pycache python3 -m compileall -q 00_auto_trade/src/auto_trade
```

EXIT `0`, stdout/stderr 없음.

### 3. safety invariants

Command:

```bash
python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra
```

EXIT `0`, exact output:

```text
safety invariant check: PASS
```

추가 정적 확인: scoped `git diff --check` EXIT 0, 구 defaults/import/symbol은 production source에서
0건이며 테스트의 absence assertion 문자열만 남았다.

## 경계

- R1b-2의 죽은 5종 evaluator 구현, AnchorKind 개방화, TrendlineGeometry 이동은 수행하지 않았다.
- `00_auto_trade/src/auto_trade/risk`, `execute`, `infra`는 수정하지 않았다.
- V2 경로, mainnet/live runtime, env 토글은 건드리지 않았다.
- git commit은 생성하지 않았다.
