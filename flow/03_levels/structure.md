---
type: design
status: active
updated: 2026-07-04
component: levels
tags: [crypto, levels, sr, fibonacci, stop, tp, restructure]
---

# 03_levels — 구조도

> 손절·익절·지지저항·피보나치·전고저의 **단일 계산 SSOT**. 10-컴포넌트 재편(마스터맵 = `pipeline/tasks/2026-07-04_flow_10component_restructure.md`)의 03번. 이 파일 = 이 컴포넌트의 최종 형태 권위(plan=계획, research=근거).

## 1. 역할 (답하는 유일 질문)
"이 가격 좌표(지지·저항·손절·익절·되돌림·전고저)는 얼마인가?" — **순수 계산만.** 방향 판단·진입 결정은 하지 않는다(그건 04_strategy·05_scenario·07_entry). 모든 컴포넌트가 레벨을 여기서만 가져간다.

## 2. 입출력 계약
- 입력: 캔들(TF별), mark_price, ATR — 상류 = 02_observe_symbol.
- 출력: 레벨 좌표 (SR zone, fib 레벨, swing high/low, stop_floor, TP target).
- 생산자→소비자: `sr_levels.select_style_sr()` → `zone_scenario`(05)·`executor`(07)·`position_monitor`(09)가 소비. 각 소비처는 로컬 재계산 금지, 이 SSOT 참조.

## 3. 결정 기준
- SR: 2단 클러스터 + 역할분류(`sr_levels.py`). squeeze fee_floor 0.16% (⚠️ 재편 후 style별 분기 대상 — 현재 style-blind).
- 손절: `stop_floor` 전역 0.35% + 구조 SL(`structural_stop`).
- 익절: `tp_policy` (grade × style).
- 피보/전고저: `fibonacci.py`, `key_levels` swing.

## 4. 하위 모듈 (최종 형태)
- SR 계산 — sr_levels · key_levels · confluence · zone_score
- 피보나치 — fibonacci
- 손절 계산 — stop_floor · structural_stop · sl_basis_registry
- 익절 계산 — tp_policy · exit_depth

## 5. 현재 구현 파일 매핑 (조사 근거 = engine 427 귀속, 10개)
| 파일 | 역할 | 태그 |
|---|---|---|
| `engine/observe/analysis/sr_levels.py` | SR 빌더 SSOT | |
| `engine/observe/analysis/key_levels.py` | swing 감지 | [중복] `_detect_swings` ↔ sr_levels `_raw_swing_levels` |
| `engine/observe/analysis/fibonacci.py` | 피보나치 SSOT | 소비처(fib_pullback·leg2·sr_levels aux) 전부 `detect_fib_levels`/`FibonacciLevels` 참조. elliott 0.382/0.618 = 파동이론 상수(정당한 다른 방식, 통합 대상 아님) |
| `engine/observe/analysis/confluence.py` · `zone_score.py` | 겹침/강도 | |
| `engine/observe/analysis/exit_depth.py` | TP vs 구조깊이 | [걸침 09_manage] |
| `engine/risk/risk/stop_floor.py` | 손절 바닥 | [걸침 08_risk 폴더 거주] |
| `engine/risk/risk/tp_policy.py` | 익절 정책 | [걸침 08_risk 폴더 거주] |
| `engine/execute/execution/structural_stop.py` | 구조 SL | |
| `engine/decide/signal/sl_basis_registry.py` | SL 기준 레지스트리 | |

## 6. 개편 방향
- **개편 1단계 핵심 = SSOT 수렴.** 현재 손절 로직 24파일·익절 17파일·전고저 8곳에 중복 재구현 → 이 10개로 수렴하고 소비처 전부 참조로 리팩터.
- ✅ 중복 제거: `key_levels._detect_swings` ↔ `sr_levels._raw_swing_levels` 통합(1-a/1-b, indicators 위임).
- ✅ **1-e SR·피보 참조 일원화(2026-07-05)**: SR 참조는 이미 SSOT 통일(B1). 피보 소비처 전수 → 유일 결함 = `sr_levels._raw_aux_levels` 가 `fib.golden_pocket_low()`(property 오호출)로 TypeError→`except:pass` 삼켜 fib 계열이 SR aux 에 **영영 미기여**하던 silent 결함 봉합(property 접근으로 교정 + 회귀 lock `test_raw_aux_levels_emits_fib_family`). ⚠️ **거동 변경**: fib golden pocket 이 SR 후보 풀에 신규 유입 → SR zone/nearest/squeeze 좌표 이동 가능. 섀도우(paper/binance_virtual)에서 no_sr·squeeze·진입건수 관찰 대상(git 가역).
- style별 분기: squeeze fee_floor·min_sl_distance를 style-blind(전 style 단일 상수) → style별(단타/스윙)로 — 진입 0건(scalp squeeze) 근본 대응. **(1-e 잔여, 2단계 진입경로 style분리와 연동)**

## 7. 연결
- 상류: 02_observe_symbol (캔들·지표)
- 하류: 05_scenario · 07_entry · 09_manage (좌표 소비)
- **latent_coupling 주의(PRINCIPLES §3-J)**: `stop_floor`/`tp_policy`가 물리적으로 `risk/risk/`에 거주 → 08_risk와 소유 경계를 문서로 명확히(계산=levels, 리스크 게이트=risk).
