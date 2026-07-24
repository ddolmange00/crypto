---
type: design
slice: S3 — thesis-state-driven exit (coherent exit)
date: 2026-07-25
status: design (implementation pending)
owner_directive: 대표님 — "어차피 재진입할거면 홀딩하던가. 청산을 정교하게. A가 맞다. 깊이있고 혁신적으로."
---

# S3 — Thesis-State가 청산을 지배한다 (Coherent Exit)

## 0. 문제 (실측)

청산 후 같은방향 재진입(churn)을 청산 **사유**로 분해(learning DB exit_reviews 전체):

| 청산 사유 | 분류 | 재진입율(≤30분 같은방향) |
|---|---|---|
| regime_transition | SOFT | **4/4 = 100%** |
| time_budget_exhausted | SOFT | 8/12 = 67% |
| healthy_pullback | SOFT | 3/5 = 60% |
| no_material_change | SOFT | 8/15 = 53% |
| scenario_expired | SOFT | 4/8 = 50% |
| trend_alive | SOFT | 7/18 = 39% |
| structural_invalidation | HARD | 5/23 = 22% |

**SOFT 청산 후 재진입 = 36건 vs HARD 청산 후 = 6건.** churn의 86%가 **청산 정밀도** 문제.
계좌 수수료 −461(실현손실 −233의 2배) = 이 exit-then-reenter 낭비의 누적.

## 1. 근본 원인

청산이 **상황 라벨**(regime_transition·time_budget·pullback·scenario_expired)에 발화한다. **그러나 이 라벨들은 thesis의 죽음이 아니다** — 시간·국면전환·되돌림은 thesis를 죽이지 않는다. **오직 구조(무효화)·반전·청산·kill 만이 thesis를 죽인다.**

구조적으로: `priority.py` 에서 hard-death 팩트(P0/P1: LIQUIDATION·KILL·STRUCTURAL_INVALIDATION[S1 decisive]·THESIS_DISQUALIFIER)는 soft 시간/국면 팩트(P2/P3)를 **항상 out-rank** 한다. 따라서 **soft 상황이 elected 된다는 것은 이미 hard-death 가 없다는 뜻** = thesis 가 구조적으로 살아있다는 뜻이다. 그런데 soft 상황의 base action 이 FULL_EXIT(scenario_expired/time_budget) 또는 PARTIAL_EXIT(regime_transition)라서, **살아있는 thesis 를 청산**한다 → scan 이 같은 걸 재진입 → churn.

현행 완화 게이트는 **"수익 중일 때만"**(`_time_axis_hold_permitted`: favorable_r>0) 홀드한다. 그래서 thesis 살아있어도 **손실 중**이면 시계로 전량청산 → 재진입.

## 2. 원리 (대표님 A)

> **무효화선(structural invalidation)이 진짜 손절선이다. 시간·국면·되돌림은 손절선이 아니다.**

- **Hard death** (S1 결정적 무효화 · 청산임박 · kill · 확인된 반전 REVERSAL_EVIDENCE) → **EXIT** (이것만이 thesis 죽음).
- **Soft situation** (시간 · regime · pullback) → thesis 가 살아있으면 **청산 불가. 트레일(보호)만 조절.** 죽어야 나간다.
- 손실 중이어도 thesis 살아있으면 무효화선까지 홀드. (얕은 손실 홀드 여부는 exit 문제가 아니라 **2차진입(scale-in) 문제** — leg2 setup-validity gate 소관, 본 설계 범위 밖.)

이것이 "어차피 재진입할 거면 홀딩" + "정교한 청산"의 근본 구현이다. 국면별 복잡 정책(LLM governance 이관 대상)이 아니라 **"국면전환은 thesis 를 안 죽이니 청산 안 한다"는 단순 coherence 원리**다.

## 3. 설계 — 아키텍처 예비 seam 재사용

핵심 발견: 아키텍처가 이미 `favor_extends_hold` seam(`ManageHoldContext`, service.py:200-255)을 **예비**해뒀다 — 외부 유리 신호가 있으면 손실이어도 `hold_floor_r`(바운드 [-1,0])까지 홀드. 현재 소비자는 B4 macro 하나. **thesis 살아있음이 macro 보다 강한 "유리 신호"** 이므로 여기에 꽂는다.

### 3.1 thesis_alive 판정 (정밀·정확 — 이미 계산된 팩트 재사용)

```
thesis_alive := (STRUCTURAL_INVALIDATION 미발화)     # S1 decisive: 구조가 결정적으로 안 깨짐
             AND (REVERSAL_EVIDENCE 미발화)            # 확인된 반전 없음
             AND (LIQUIDATION_IMMINENT/KILL 미발화)   # 하드 안전 없음
```
soft 상황이 elected 된 시점엔 위 hard 팩트가 없으므로(out-rank) 사실상 항상 참이나, **명시적으로 계산**해 게이트에 싣는다(관측·미래 안전). 반전(REVERSAL_EVIDENCE)이 co-fire 하면 기존 `same_priority_floor` 클램프가 이미 FULL_EXIT 로 되돌린다 = 죽어가는 thesis 는 나간다.

### 3.2 hold 게이트 확장: "수익 중" → "thesis 살아있음"

`_time_axis_hold_permitted` / `ManageHoldContext` 를 확장:
- 현행: favorable_r>0 → 홀드.
- **S3 추가**: `thesis_alive` 이면 `favor_extends_hold=True`, `hold_floor_r = −1.0` (= 무효화선/1R 손절선, 대표님 A). 손실이어도 무효화선까지 홀드; 그 아래는 기계적 SL/무효화가 청산(별도 레인·불변).
- macro 유리(B4) 와 OR 결합(둘 중 하나면 연장).

적용 대상 = 시간축 flatten(SCENARIO_EXPIRED·TIME_BUDGET_EXHAUSTED). 이 둘의 FULL_EXIT → thesis 살아있으면 TIGHTEN_STOP trail-and-hold.

### 3.3 REGIME_TRANSITION (100% churn — level-triggered nibble)

`REGIME_TRANSITION` base=PARTIAL_EXIT, conviction_action=TIGHTEN_STOP. 완화 게이트(`conviction_permits_alternate`)에 **thesis_alive 를 OR 로 추가** → 국면전환에서 thesis 살아있으면 nibble 대신 trail-and-hold. (국면별 정책 아님 = LLM governance 이관과 무충돌.)

### 3.4 무효화선 = 실제 스톱 정합 (안전)

thesis 살아있어 홀드하는 손실 포지션의 하방은 (a) 기계적 resting SL(별도 레인·무효화선 근처, S1/S2 불변) (b) 다음 틱 결정적 무효화(S1) 가 잡는다. hold_floor_r=−1R 은 seam 이 그 이상 홀드 못 하게 하는 이중 안전. → 무보호 홀드 없음.

## 4. 구현 터치포인트 (실코드)

1. `manage/service.py` — `thesis_alive` 계산(firing facts 기반) + `_time_axis_hold_permitted` 확장 + REGIME_TRANSITION 완화 게이트에 OR.
2. `manage/priority.py` — (필요 시) 완화 게이트 인자 확장. `_TIME_AXIS_HOLD_SITUATIONS` 는 현행 유지.
3. config — `thesis_alive_hold_floor_r`(기본 −1.0, 페이퍼 튜너블) — 얼마나 깊은 손실까지 홀드할지.
4. 테스트 — thesis_alive 시 손실 포지션 시간축/regime 홀드 · 반전 co-fire 시 청산 · hard-death 시 청산 불변.

## 5. 완료 정의 / 검증

- SOFT 청산 후 재진입(36건 클래스)이 **홀드로 전환**됨을 페이퍼로 실측(재진입 gap 분포·수수료).
- hard-death(무효화·청산·kill·반전) 청산은 **불변**(회귀 0).
- 2-lens: 무보호 홀드 없음 · hold_floor 바운드 · 반전 co-fire 클램프 정합.
- 페이퍼 net-EV(churn 수수료 감소 vs 손실 보유시간 증가) 관측.

## 6. 혁신 요지

상황 라벨이 아니라 **thesis 의 구조적 생존**이 청산을 지배한다. 무효화선이 단일 손절 진실이 되고, 시간·국면·되돌림은 청산 권한을 잃고 보호 강도만 조절한다. 이것이 "exit-then-reenter" 낭비를 원천 제거하고 "정교한 청산 = 봇 수준"을 구현하는 축이다.
