---
type: design
slice: B1 — structure-confirmed pyramid (승자 키우기 / 불타기)
date: 2026-07-25
status: DESIGN ONLY (구현은 다음 세션 — 대표님: "매우 중요하고 어려운 작업")
owner_directive: 대표님 — "불타기를 잘하려면 진짜 정교해야 해. 끝물에 불타고 스탑 끌어올려서 바로 털리는
  일 없도록 제대로. 이긴 걸 키워야 고수익."
---

# B1 — 구조-확인 불타기 (structure-confirmed pyramid)

## 0. 문제 — 승자 키우기가 죽어있다 (실측)

add_partial 발화 = **7/12687 = 0.06%.** 청산(익절/홀드)은 S1~S3b로 강해졌으나 **이긴 포지션을 키우는
반쪽이 잠들어 있다.** "위/아래 다 발라먹기"의 나머지 반쪽.

## 1. 근본 원인 — PYRAMID이 lattice에서 억제됨 (adds.py:19-28)

`PYRAMID_PROOF_READY`(승자 불타기)는 `favorable_r >= pyramid_proof_r (1.0R)` + 모멘텀 proof + shallow
retrace 에서 발화한다. **그러나 `BREAKEVEN_EARNED`(P3)가 정확히 같은 `be_earn_r (1.0R)`에서 발화**하고
P3 > P5(ADD)라, PYRAMID이 발화할 때마다 BE가 co-fire 해 **항상 out-rank → 리졸버가 BE(스탑 조임)를
선출하고 PYRAMID을 강등.** 조건이 맞아도 불타기가 *실행*되지 않는다. `PLANNED_LADDER_READY`(underwater
pullback rung, favorable_r<=0)만 reachable = 물타기성 ladder지 승자 불타기가 아니다.

## 2. 대표님이 지목한 2대 실패 (설계가 반드시 막아야)

1. **끝물 불타기** — 추세 소진 국면에 추가 진입 → 바로 반전.
2. **스탑 끌어올려 바로 털림** — 불타기 후 blended 스탑을 노이즈 안쪽으로 조여 즉시 손절.

## 3. 설계 — 5개 축

### 3.1 [reachability] 불타기를 실행 가능하게 (BE 억제 해소)

BE(스탑 조임=보호)와 PYRAMID(추가=성장)은 **상충이 아니라 공존**이어야 한다 — 승자의 스탑을 BE로 끌어
"보호"하면서 동시에 확인된 연속에 "한 leg 추가"(codex #1-a "보호 directive + ADD 공존 허용"이 이미 아키텍처
허용). 구현안: TP1∩BE carve-out 패턴처럼 **PYRAMID을 companion add-lane**로 (elected 액션=BE tighten,
add_intent=pyramid leg 동반). elected 단일 액션은 BE(보호)지만 add lane 이 pyramid 를 나란히 조립. →
"보호+성장" 동시. blocking_fact_present(<=P2)면 add 생산 안 됨은 유지(죽어가는 thesis 엔 불타기 금지).

### 3.2 [끝물 필터] 소진 국면 불타기 금지 (대표님 실패①)

현행 PYRAMID 트리거(shallow retrace band `[rebound_retrace_min_r, max_r]`: 신고가 chase 금지 + 추세붕괴
금지)에 **상한 게이트 추가**:
- **favorable_r 상한 밴드**: 초반~중반 추세에만 불탄다(예: `favorable_r ∈ [1.0R, add_max_r]`). +Nr 이상
  = 이미 easy move 끝 = 불타기 금지(끝물).
- **leg-count 상한**: 이미 K회 불탔으면 더 안 함(pyramid 는 감소 사이즈 유한 계단).
- **소진 신호 배제**: EXHAUSTION_GIVEBACK / thesis_momentum 발산(모멘텀이 가격 신고가를 안 따라옴) 시
  금지 — S3b 의 구조 거부(opposing barrier rejection)가 근처면 불타기 금지(반전 신호에 불타지 않는다).
- **구조 여유**: opposing profit barrier 까지 남은 거리 >= 최소(배리어 코앞에서 불타면 바로 stall).

### 3.3 [구조-확인] S3b 엔진 재사용 — 반전이 아니라 *돌파/연속*에 불탄다

S3b: opposing barrier "거부" → 익절(청산). **B1: thesis 방향 구조 "돌파/연속" → 불타기.** 같은 구조 엔진의
반대면. 트리거 = (a) shallow structural pullback 후 resume 확인봉(현행 PYRAMID) **또는** (b) thesis 방향
레벨을 닫힌봉이 돌파(연속 확정). 둘 다 "확인봉" 필수(bare touch/신고가 chase 금지).

### 3.4 [스탑 관리] 불타기 후 스탑은 *구조 뒤*에 — 절대 노이즈 안쪽 아님 (대표님 실패②)

**핵심**: 불탄 leg 의 보호선 = 불타기를 정당화한 **구조의 무효화 지점** — pullback-then-resume 이면 그
pullback 저점(숏은 고점) 뒤, breakout 이면 돌파당한 레벨(reclaim=실패) 뒤. **S2 노이즈 floor(ATR) 여유**를
반드시 얹어 노이즈에 안 털리게. blended 스탑을 현재가로 바짝 끌어올리는 것 금지 — "reclaim = 진짜 실패"
일 때만 나간다. blended 위험은 leg2 blended-RR/liquidation 게이트(evaluate_management_intent R4'')로 상한
(불탄 뒤에도 total 위험이 예산 내). 감소 사이즈(pyramid) 라 blended 손절이 작은 손실.

### 3.5 [사이징·조건부] 마틴게일 아님

감소 계단(1차 > 2차 불타기 > ...), 승자에만(favorable_r 밴드), thesis 살아있고(S3), 셋업 재판정(leg2
setup-validity gate, [[feedback_scale_in_conditional_not_martingale]]). blended 평단 RR 게이트 통과 시만.

## 4. 재사용 자산

S3b 구조 엔진(레벨·닫힌봉 break/bounce) · S3 thesis_alive · S2 노이즈 floor 트레일 · 현행
adds.py(PYRAMID 트리거·add_favorability·retrace band) · leg2 blended-RR/setup-validity 게이트 · codex
opposing_profit_barrier 생산자(codex-m11-ref 에서 살릴 수 있음).

## 5. 실패-모드 방지 매핑 (대표님 2대 실패)

| 실패 | 방지 |
|---|---|
| 끝물 불타기 | §3.2 favorable_r 상한 + leg-count + 소진/발산 배제 + 배리어-근접 금지 |
| 스탑 끌어올려 털림 | §3.4 스탑=구조 무효화 뒤 + S2 노이즈 floor; blended 바짝 조임 금지, reclaim 만 청산 |

## 6. 구현 계획 (다음 세션)

① reachability(BE∩PYRAMID carve-out/companion) → ② 끝물 상한 게이트 → ③ 구조-돌파 트리거(S3b 엔진
반대면) → ④ 불탄 leg 구조-뒤 스탑 + S2 floor + blended 게이트 → ⑤ 감소 사이징 → 단위테스트(끝물 금지·
구조돌파 발화·스탑 여유·blended 상한·대칭)+2렌즈+페이퍼. **정책급(사이징/리스크) = review_priority 필수.**

## 7. 완료 정의

불타기가 (a) 확인된 구조 연속에만 (b) 끝물 아닐 때만 (c) 구조-뒤 스탑으로 발화하고, add_partial 발화율이
의미있게 오르며, 페이퍼로 "불타기가 승자를 키우되 즉시-털림/끝물-반전 손실을 안 늘린다"가 실측될 때.
