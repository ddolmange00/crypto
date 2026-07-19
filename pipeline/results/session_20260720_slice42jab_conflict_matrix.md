# Session 2026-07-20 — 슬라이스 42j-a+b: MF6 충돌 매트릭스 전수 잠금 + CANCEL_RESTING 축

> 커밋: `4598041` · 검증: `tests/auto_trade` **2182 passed (EXIT=0)** · 검수: 자체 2-lens(S0·S1=0)
> + grok 모델-독립(S1 1건 probe 재현 → 봉합) — 전 채널 S0=0

## [원인/목적]
MF6("20년차 트레이더" — 예시→클래스 승격): 관리 액션 충돌의 해소 규칙을 개별 사례가 아니라
**전수 매트릭스로 잠금**. 42i 캠페인에서 개별 정의된 9쌍 외 미정의 12쌍 중 a+b 소관 처리.

## [수정 내용]
- **42j-a**: 22상황 231쌍 전수 property-test(`test_conflict_matrix.py`) — feasible 169 / 구조
  제외 62(각각 실코드 근거). EXPECTED_POLICY 독립 하드코딩 ↔ _POLICY 대조 + 전 쌍 resolver
  실행 대조(선출·suppressed·순서독립). carve-out 2쌍 lead 판정: **TP1∩BE graft**(잔량 re-arm에
  BE 후보 접목 — more-protective만·no-retreat·1틱 지연 제거) · **LADDER∩PYRAMID = LADDER 우선**
  (알파벳 우연을 정책으로 명문화). Goal §3 라벨 괴리 2건 정정.
- **42j-b**: `SCALE_IN_INVALIDATED`(#22, P2 CANCEL_RESTING) **companion 레인** — thesis-사망
  4트리거 co-fire 시 planned rung을 scenario-store CAS 은퇴(물리 취소 아님). 트리거가 항상 상위
  exit를 co-fire하므로 main-elect 불가(생산자 불변식 + main assembler fail-closed 이중 방어).
  비트리거 P2=가역 일시정지 층위 분리(의도 정책 명문화 + 잠금).

## [검수 → 봉합]
| 채널 | finding | 처리 |
|---|---|---|
| grok S1 | LADDER∩PYRAMID "구조 배타" 제외 거짓(probe 재현 — straddling 밴드+고 favorable_r 동시 발화) | feasible 재분류(169/62), carve-out이 유일 잠금 명문화 |
| grok S2 | CANCELLED rung 은퇴 불가(ValueError→no-op→재발화) | lifecycle CANCELLED→INVALIDATED 허용(watcher blast radius 0 실확인)+잠금 |
| grok S2 | 비트리거 P2 비대칭 | lead 정책 판정: 층위 분리=의도(영구 은퇴 vs 가역 정지) — 문서+행위 잠금 |
| grok S2 | app graft 통합 테스트 공백 | LONG 3케이스+no-retreat 양방향 잠금 |
| grok S3×2 | private import·fee-aware 과장 | 공개 승격·문구 클래스 일괄 정정 |

## [검증 결과]
2176(batch-1) → **2182 passed, EXIT=0** (42i 완료 기준 1909 → 42j-a+b +273).

## [남은 위험 / 후속]
- **42j-c**: F3-stale(tighten geometry 밴드 침범 틱 조립 억제 판정) + add-후-EXHAUSTION blended
  peak 규칙 + partial∩invalidation(Goal §4.4 vs P0/P1 flatten 우선관계 명문화).
- **42j-d**: kill 조합 셀(DEBT∩KILL·DEGRADED∩KILL) — 설계 지금, 활성=처분표 승인 후.
- EVENT_WINDOW·SECONDARY = 생산자 부재로 매트릭스 정책-only 행(후속 슬라이스 포인터).
- 05 LEG2 producer 배선 시 CANCELLED add 레그 실재 — 이번 전이 허용이 그때 활성(현재 dormant).
