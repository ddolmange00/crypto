# Session 2026-07-19 — 슬라이스 42i-d: soft fact 5종 + REGIME_TRANSITION 라이브 점화

> 커밋: `13b4798` · 검증: `tests/auto_trade` **1781 passed (EXIT=0)** · 검수: 2-lens(quant/safety REFUTE) + grok 모델-독립, 전 채널 **S0=0**
> 같은 세션 선행 작업: V2 미커밋 스트림 정리·커밋 4건(`aca22a2`·`6fee37b`·`1ab1d03`·`10e9915`), 워크트리 3개 정리, 고아 테스트 제거.

## [원인/목적]
08 manage 판정 스파인의 soft 레인 착지 — Goal §3 21개 동시 상황 중 payoff/context 연속 판독 5종
(BREAKEVEN_EARNED · EXHAUSTION_GIVEBACK · TREND_ALIVE · HEALTHY_PULLBACK · REGIME_TRANSITION)의
생산자·배선. hard 7종(42h)과 달리 트리거가 연속 R·soft-conviction 증거·regime 변화.

## [수정 내용]
- `manage/soft_facts.py` 신설(순수 분류기): 결측=침묵(abstain) · P3/P4 전용(우선순위 격자에서
  hard P0/P1/P2에 항상 종속) · TREND/PULLBACK은 `trend_align_min` 단일 임계 `>=`/`<` 상호배타 ·
  입력은 상류 side-정규화(42i-a 가격기반 R, 42i-c 4그룹 evidence) 소비.
- `manage/service.py`: soft 배선 + NO_MATERIAL_CHANGE 플레이스홀더 drop(실 hard fact는 불가침) +
  **lifecycle `trend_aligned`를 soft와 동일 momentum 소스에서 파생**(proven runner EXHAUSTION 오낙인 제거).
- `app/manage_execution.py` + `infra/effect_store.py`: **birth_regime을 진입 시점
  `entry_facts.regime` JOIN으로 배선**(진입 CellKey.regime과 동일 taxonomy — 신규 스탬프/마이그레이션
  없이 REGIME_TRANSITION 라이브 점화, legacy NULL→abstain).

## [검수 → 봉합 이력] (3채널 findings 전부 처리)
| 채널 | finding | 처리 |
|---|---|---|
| 2-lens 공통 S2 | lifecycle `trend_aligned=None` 고정 → TREND_ALIVE 발화 틱에 EXHAUSTION 낙인(서사 모순, 42i-e~h ADD 배선 전 잠복 결합) | momentum-유도 파생으로 봉합 + lock 테스트 |
| safety S2 | service.py 42h 시점 stale docstring | 갱신 |
| grok S1 | giveback 경계 `>=` vs lifecycle `<=` — giveback==cap에서 정반대 판정 | strict `>` 정합 + 경계 테스트 |
| grok S1 | peak 결측 시 TREND/PULLBACK fail-open(`is not True`) | `is False` fail-closed + 테스트 |
| grok S1 | BE∩EXHAUSTION 동시발화 알파벳 타이브레이크가 더 느슨한 stop 선택(probe: BE 100.0 vs trail 107.5) | 두 geometry 산출 후 side-aware 보호 우선 선택(정책 명시) + grok repro lock |
| grok S2 | `birth_regime=None` 하드코딩 → REGIME_TRANSITION 런타임 영구 침묵(기능 공백) | entry_facts JOIN 배선으로 점화 + 영속/발화/침묵/legacy 테스트 |
| batch-2 잔여 S2 | REGIME∩TP1 동시발화 시 tp1_consumed 미적립 → 다음 틱 이중 partial(멱등 위반) | suppressed_situations 포함 적립으로 봉합 + 재발화 0회 lock |
| 2-lens S3 | lock 테스트 `>=P2`가 계약("P3/P4 only")보다 느슨 | `>=P3`로 강화 |

## [영향 범위]
V3 `00_auto_trade`(manage/service/app/effect_store) + `tests/auto_trade`만. 실거래·킬스위치·CAS/멱등·
lookahead 경로 무접촉(3채널 공통 확인). V2 라이브 코드 무접촉.

## [검증 결과]
`PYTHONPATH=00_auto_trade/src python3 -m pytest -q tests/auto_trade` → **1781 passed, EXIT=0**
(42i-c 기준 1740 → +41: 슬라이스 테스트 33 + 검수 봉합 lock 8).

## [남은 위험 요소 / 후속 배정]
- **BE∩EXH 외 동순위 충돌 전수는 42j(MF6 매트릭스) 소관** — 이번엔 실측된 2쌍(BE∩EXH, REGIME∩TP1)만 정책화.
- **TREND_ALIVE 발화 하한(fav>0)이 lifecycle proof(0.5R)보다 낮음** — P4 HOLD라 현재 무해. 42i-h 정책
  판정 시 명시 처리(grok S2, §3-J 기록).
- **M9는 suppressed_situations를 반드시 소비해야 함** — 귀인 라벨 분포가 선출 라벨로 쏠리는 구조
  (STRUCTURAL∩DISQUALIFIER 동시발화 포함). M9 배선 시 재확인.
- **진입 대다수가 UNKNOWN regime이면 REGIME_TRANSITION 실효 빈도 낮음** — 페이퍼 관측 대상.
- **42i-e 선행 확정 사항(이번 세션 실코드 대조)**: `scenario_store.active_scenarios()`가
  `expires_at<=now`를 제외해, reap 보호된 라이브 포지션 시나리오가 만료 후 manage join에서 소실
  (thesis 라벨·invalidation 스펙 접근 불가 — reap_expired docstring의 보호 의도와 모순). 42i-e에서 봉합.
