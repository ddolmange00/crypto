# Session 2026-07-19 — 슬라이스 42i-g: ADD 실행 닫힌 경로 + ENTRY/ADD 다중-parent 보호

> 커밋: `a172f09` · 검증: `tests/auto_trade` **1859 passed (EXIT=0)** · 검수: 자체 2-lens + grok
> 모델-독립 2회(구현 검수 + probe 실증) — 전 채널 **S0=0**, S1 전부 봉합

## [원인/목적]
42i-f는 add_intent 조립까지만. 실행 배선의 진짜 급소는 **보호 크레딧의 projection별 상한 불변식**
— ADD 체결 수량은 ADD projection에만 크레딧 가능한데 reader가 단일 parent 가정이라, naive 배선
시 보호 재무장이 매 틱 크래시(구현 에이전트가 착수 전 정지하고 설계 확인 요청 — 올바른 판단).
debt 공식(`SUM over ENTRY+ADD projections`)이 이미 다중-parent를 예정 → **예정된 계약의 완성**으로
lead 승인.

## [수정 내용]
- **다중-parent 보호 reader 완결**: read_open_protective_positions 위치-기준 집계, exit 재구성
  =자기 parent projection, batch completeness 위치-기준 OCO. entry-only byte-identical lock.
- **ADD 실행 경로**: _execute_add — build_open_position_context(durable) → evaluate_management_
  intent(R4'' 5불변식) → build_add_approved_order(ENTRY와 공용 builder 추출) → prepare/claim
  (kill-gate) → shadow fill(blend·version+1·peak) → ADD-projection 크레딧 → durable rung 소비.
- **증강 레인**(lead 판정): P5 발화(선출/억압 무관)∧선출∈{HOLD,TIGHTEN_STOP}∧≤P2 부재 →
  보호 directive와 add_intent 동시 조립(Turtle 계보). PARTIAL/FULL 틱 add 계약 거부.
- **L4 LEG2 판정**: 휴면 latent(producer 0·별도 isolated position) — 수정 불필요, 05 producer
  배선 시 blend 의도면 evaluate_management_intent 경유 강제 lock(adds.py 주석).

## [검수 → 봉합 이력]
| 채널 | finding | 처리 |
|---|---|---|
| 자체 safety S1 | 평단↓ ADD 위 tighten이 stale fill-side 재검에 raise → 조용한 실패(구 stop 잔존) | validate_protective_side 스킵(상류 mark 검증 유지) + lock |
| grok S1 | fill→arm 크래시: debt 영구 고착·포트 risk freeze("다음 틱 재구동" 주석 probe로 반증) | REARM=durable ENTRY+ADD projection 조인으로 orphan 크레딧 완결 + F6 credit-completeness |
| grok S1 | arm→mark 크래시: 동일 rung 이중 ADD(probe 2중 체결 실증) | 소비 SSOT=durable per-rung fill(execution_order_facts.planned_add_leg_id append-only·비원자 mark 삭제·clean-cancel 정밀 재개방) |
| grok S2×3 | _arm_stop 방어선·_stop_price 첫 leg·protected_quantity default | 전부 봉합 |
| grok 반증 실패(안전 확인) | 물리 보호 공백·이중 청산·entry-only 회귀·PARTIAL 틱 add 누수 | 유지 |

## [검증 결과]
`PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade` → **1859 passed, EXIT=0**
(42i-f 1847 → +12). 크래시 회귀 3종(orphan 회복·durable 소비·tighten-above-fill) + keystone
e2e(post-ADD 전량 close·net-R blended·no-retreat) 잠금.

## [남은 위험 / 후속]
- **42j**: F3-stale(tighten+add 동일틱 정밀 순서) 쌍별 정제 · CANCEL_RESTING 매트릭스.
- **42i-h**: kill_exit 축(건의사항.md 2026-07-19-01 대표님 승인 대기 — 승인 전 dormant) +
  REVERSAL/ADVERSE detector(문헌 조사 착지 완료 — research.md §42i-h).
- grok 델타 재확인(batch-2 수정분) 백그라운드 — findings 시 후속 커밋.
