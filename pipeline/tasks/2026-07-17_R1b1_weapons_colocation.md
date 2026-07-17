---
type: task
status: active
updated: 2026-07-17
component: 03_strategy, 04_scenario, 05_entry, 00_app
tags: [crypto, flow_v3, R1, R1b, weapons, colocation, discovery, dispatch-brief, stage2-slice7]
---

# 슬라이스 브리프 — R1b-1: weapons/ 콜로케이션 + discovery + defaults 해체 (구조확정 1 본체)

> **자기완결 dispatch 패키지 (Stage 2 슬라이스 7).** 설계 SSOT = `01_flow_V3/03_strategy/plan.md §S9` 항목 1·4·5·7·8 + `01_flow_V3/00_app/plan.md` Task 4.6(discovery — 교차확정) + 슬라이스 6 이관 계약(`pipeline/results/session_20260717_stage2_slice6_weapon_manifest.md` §이관).
> 선행 = R1a(WeaponManifest+validate_arsenal, 커밋 d863b17). **R1b-2(별도) = 죽은 5종 evaluator 실구현(전략별 조사 필요)·AnchorKind 개방화·TrendlineGeometry 이동.**

## 목표 (1문장)
8 전략을 `weapons/<strategy_id>/` 1폴더(=`WEAPON: WeaponManifest` 1 export)로 물리 콜로케이션하고, discovery가 그 manifest들에서 **production registry를 직접 조립**(defaults 3종 해체 = R1a 검수 F6 stub-우회 구조 봉합)하며, ACTIVE 로스터에 대해 boot fail-closed를 실배선한다.

## 핵심 계약 (R1a 검수에서 확정된 것 — 위반 금지)
1. **manifest = production registry SSOT**: discovery 조립 후 trigger/invalidation evaluator·blueprint·detector의 유일한 출처는 weapons manifest다. `entry/watcher.py`의 하드코딩 `_INVALIDATION_EVALUATORS`·trigger registry, `strategy/defaults.py`·`scenario/defaults.py`의 수기 조립 = **해체**(구식 삭제, 되돌림=git revert — env 토글·병행 경로 금지).
2. **죽은 5종(B_breakout_day·S_sweep_reversal_swing·L1_fvg_reclaim_day·L3_trendline_bounce_day·L2_naked_poc_magnet_scalp) = 로스터 `state=DISABLED`**(사유="evaluator 미구현 — R1b-2") — on/off는 전략층 로스터만 허용(env 정책). boot 검증은 ACTIVE 집합(`A_pullback_swing`·scalp3m·momentum_burst 3종)에 validate_arsenal — 하나라도 위반 = 기동 실패(typed). DISABLED는 조립에서 제외하되 manifest 존재·위반 사유는 보고 가능해야 함.
3. **불변식 ⑦ import-lint**: weapon 폴더 간 직접 import 금지 — 정적 테스트(AST/문자열 스캔)로 강제.
4. **organ 정리(§S9-1)**: `families/common.py`→`strategy/primitives.py` 개명(참조 전수 갱신 — §6 일괄). blueprint 공유 헬퍼(`_single_leg`·`_opinion_anchor`)는 scenario organ 유지.
5. **confluence dead 삭제(§S9-7)**: confluence_score·evidence_breadth_eff·grade·OpinionGrade + 관련 dead 함수 삭제(실코드 소비자 grep 후 — 살아있는 소비자가 있으면 중단·보고). group_scores·disposition은 유지.

## 물리 배치
`00_auto_trade/src/auto_trade/weapons/<strategy_id>/` (유효 패키지명 — 실제 id가 패키지명 불가 문자면 정규화 규칙 명시) 각각: `manifest.py`(WEAPON export)·`detectors.py`·`blueprint.py`·`evaluators.py`(trigger+invalidation — 살아있는 3종만 실함수, 죽은 5종은 R1b-2까지 부재가 정상). discovery = `weapons/` 패키지 스캔(importlib — 파일시스템 글롭보다 패키지 iter 권장, 실구현 판단 위임).

## TDD (RED→GREEN)
1. RED: discovery가 3 ACTIVE 전략을 조립하고 validate_arsenal GREEN + 죽은 5종 DISABLED 열거.
2. RED: DISABLED 전략을 ACTIVE로 승격한 픽스처 → boot fail-closed(typed error에 전략·위반).
3. RED: weapon 간 import 심은 픽스처 → lint 테스트 FAIL.
4. RED: 해체된 defaults 심볼 참조 잔존 0 (grep 테스트 or import 실패 확인).
5. GREEN: 이동+조립+해체. **기존 전체 테스트 통과**(defaults를 쓰던 테스트는 discovery 경유로 전수 갱신 — 반쪽 금지 §6).

## 안전 제약 (불변)
실거래·mainnet 신설 0 · V2 무손상 · env 토글 신설 금지(로스터 state만) · TODO/pass 금지 · execute/infra/risk 코어 무접촉(레지스트리 소비 지점 재배선 제외).

## 완료 조건 (전부 EXIT 0)
```
PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q
PYTHONPYCACHEPREFIX=/tmp/crypto-pycache python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra
```

## 경계
죽은 5종 evaluator 실구현(R1b-2 — 전략 의미론 조사 필요, 이번에 어설프게 채우기 금지) · AnchorKind 개방화·TrendlineGeometry(R1b-2) · F5 다분기 규약(R1b-2) · app 전체 조립(00 Task 4.6 외 부분) · V2 트리.

## lead 판정 4건 (codex STOP 보고 승인 — 2026-07-17, 이 계약으로 재개)
1. **DISABLED 스키마**: 기존 `DISABLED_MAINTENANCE` 재사용 + `StrategySpec.disabled_reason: str` 필드 추가(ACTIVE면 빈 문자열/None 규약은 실코드 판단). 신규 enum 값 금지.
2. **파일명 = `evaluators.py`**(trigger+invalidation 통합) — plan §S9-4는 불변식 ⑧ 발견 이전 문구, 갱신 완료.
3. **typed `InvalidationEvaluatorRegistry` 신설** + `watch_leg()` 시그니처에 명시 주입(전역 하드코딩 `_INVALIDATION_EVALUATORS` 삭제). `WeaponAssembly`는 5개 생산물(StrategyRegistry·BlueprintRegistry·detector mapping·TriggerEvaluatorRegistry·InvalidationEvaluatorRegistry) 명시 보유.
4. **`BootPort`에 weapon ID 집합 주입 API 추가** + RuntimeController가 reconcile 전 주입(00 plan :470 착지). API 형상은 기존 BootPort 스타일 준수.

## 검수 판정 및 보완 라운드 (2026-07-17 lead — 2렌즈 grok+code-reviewer, S0=0 · 이관 무손실 8/8 삼중 확정(grok 구본대조+lead rename-diff 0라인))

### 보완 배치 (codex 이 라운드 소유 — F1~F6)
1. **F1 discovery fail-closed (code-reviewer S2-1 정곡)**: `discover_weapon_manifests`가 weapons/ 하위 **디렉터리 실물 목록**과 발견된 manifest 집합을 대조 — 미발견 디렉터리(비-identifier명·__init__ 부재 등)가 하나라도 있으면 typed error(부분 누락 = boot 실패). "weapons/는 weapon 패키지만" 제약을 코드로 강제.
2. **F2 import-lint 동적 우회 봉합**: lint 테스트에 ast.Call 스캔(importlib.import_module/__import__ 인자에 "auto_trade.weapons." 문자열) + weapon 소스 내 타-weapon 경로 문자열 리터럴 검출 추가.
3. **F3 active_weapon_ids 분리 (grok+code-reviewer S2-4)**: `WeaponAssembly`에 `active_weapon_ids` 필드 추가(기존 `weapon_ids`=전 로스터 inventory 의미 docstring 명시) — 미래 Boot가 tradeable set을 inventory로 오인하는 latent를 타입/이름으로 봉합. BootPort 주입은 inventory 유지(reconcile은 DISABLED 전략의 기존 포지션도 인지해야 함 — 의도).
4. **F4 거짓위안 테스트 제거 (code-reviewer S3-1)**: `test_production_assembly_rejects_partial_manifest_argument` 삭제(Python 시그니처 TypeError를 provenance 검증으로 오인시키는 false comfort).
5. **F5 invalidation non-bool 엄격 복원 (grok S3)**: evaluator 비-bool 반환 시 DEFER 흡수 제거 → raise(구 거동 — 조용한 미무효화 방지). 미등록 rule의 KeyError→DEFER는 유지(boot ⑧이 등록을 보장하는 방어층).
6. **F6 fixture 의도 주석 (code-reviewer S3-2)**: weapon_fixtures가 production 조립과 다름(DISABLED 포함 — dormant 로직 테스트 유지 목적)을 docstring 명시.

### defer 판정 (배선 슬라이스 필수 계약으로 이관)
- **S2-5 전-DISABLED boot 불능**: lead 판정 = **분리한다**(보호/관리 boot는 진입 arsenal과 독립 — 구조확정 2 정신). 착지 = Stage 3 boot 시퀀스 슬라이스(지금 assemble_weapons 변경은 소비자 없는 형태 변경).
- **S2-3 provenance 재검증 + S2-6 registry 실소비**: 배선 슬라이스 필수 계약 — controller가 validate 재실행 + assembly registry가 실제 watch_leg/scan에 주입되는 회귀 테스트 필수화.
