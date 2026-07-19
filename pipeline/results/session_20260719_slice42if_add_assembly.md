# Session 2026-07-19 — 슬라이스 42i-f: ADD 전제 조립 (P5 생산자 + 이중 ADD 잠금)

> 커밋: `c55d8bd` · 검증: `tests/auto_trade` **1847 passed (EXIT=0)** · 검수: 자체 2-lens(safety+quant
> REFUTE) + grok 모델-독립 — 전 채널 **S0=0**, S1 전부 봉합

## [원인/목적]
P5 ADD(조건부 2차진입) 전제가 미배선 — Situation enum·priority 정책·06 관문(42g)·07/10
하부구조는 완비였으나 **생산자 0**(PLANNED_LADDER_READY·PYRAMID_PROOF_READY 발화 코드 없음,
OpenPositionContext 생산자 0, build_add_intent 호출자 0). Goal §4.3 add 5조건이 종이 계약.

## [lead 판정 4건] (착수 게이트에서 확정)
1. **blended R 분모 = 원-R 고정** — MF4 명문·Turtle R-사다리 계보. 학습측 blended net-R은
   의도된 별도 단위(양쪽 docstring lock + 테스트).
2. **ADD identity**: 소비 부기=planned_add_leg_id / 물리 주문·blend 회계·보호주문=parent leg.
3. **05/08 경계**: pre-fill 다중 leg=05 소유, post-fill add=08 ADD 레인. L4 LEG2 blended 재검
   우회는 42i-g 검토 이관.
4. **SECONDARY_SIGNAL_SUPPORTS(#20)=M6 소관** — f 제외.

## [수정 내용]
- `manage/adds.py` 신설: LADDER(미소비 계획 leg + 눌림-재개 dip∧hold∧resume 확인봉 +
  chase-band side-aware 가드) / PYRAMID(favorable_r≥1.0 proof + momentum + 얕은 되돌림
  [0.2,1.0]) — V2 Turtle·rebound 계보를 prior로, 임계=forward-tunable 명시.
- 이중 ADD 잠금 2축: ①소비 SSOT = 주문 전 가용상태(WAITING/APPROACHING/ARMED)만 가용 —
  in-flight·CANCELLED 전부 차단(LegRuntime에 fill-qty 부재로 clean-cancel 재시도는 fail-CLOSED
  보류, 42i-g durable fill 체크 이관) ②digest/intent_id rung-stable(per-tick 필드 제외 — 07
  exactly-once dedup 전제).
- ADD 생산 게이트 일반화: 이 틱 firing facts 중 **priority ≤ P2 존재 시 ADD fact 생산 자체를
  억제**(disqualifier 포함 — 저널/학습 오염 방지, 개별 나열 아님).
- 입력 생산자: OpenPositionContext(LegRuntime SSOT — 지시서의 execution_order_facts 가정은
  실코드 부재 확인 후 정정, §3-A) · count_unknown_orders_for_position durable reader ·
  lifecycle has_unknown_orders 실값화 · fail-open 기본값 제거(required 파라미터).
- 배선: service P5 주입 + _assemble_add_intent + ManageTickPlan.add_intent(제출은 42i-g).

## [검수 → 봉합 이력]
| 채널 | finding | 처리 |
|---|---|---|
| grok S1 | 소비 부기가 FILLED만 봐서 in-flight/부분취소-재개방 창에서 동일 rung 재조립 + digest created_at 포함으로 틱마다 dedup 무효 | 가용상태 한정 + rung-stable digest로 잠금 완성 |
| grok S1 | hard_fact_present가 disqualifier 미포함 — P1 틱에 ADD fact 생산(계약 위반·저널 오염) | ≤P2 일반화 게이트 |
| grok S2 | LADDER chase-band 무가드·stale 확정봉 재터치·fail-open 기본값 | 3건 모두 봉합 |
| grok S3 | retrace 0.2 float 경계·격자 문서(주 억압자=BREAKEVEN_EARNED) | epsilon + 문서 정정 |

## [검증 결과]
`PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade` → **1847 passed, EXIT=0**
(42i-e 기준 1809 → +38).

## [남은 위험 요소 / 후속 배정]
- **PYRAMID 격자 미도달(S2, fail-safe)**: PYRAMID 발화 조건 성립 시 BREAKEVEN_EARNED(P3,
  동일 임계 fav≥1.0)·TREND_ALIVE(P4)가 항상 co-fire해 P5를 억압 → suppressed로만 남음.
  winner hold 유지라 위험 누수 아님. **해소=42i-g/h lattice 정책 판정**(선출 없이도 firing
  P5+무금지면 add_intent 조립 허용 등 옵션) — owner 판정 대상.
- clean-cancel rung 재시도 = 42i-g durable per-rung fill 체크 전제(현재 fail-CLOSED).
- 07 reservation 충돌 dedup 실거동·06 build_open_position_context 실배선 = 42i-g 소관.
- AddConfig prior(1R·retrace band)는 PYRAMID 발화 가능해진 후 09 IC 재튜닝.
