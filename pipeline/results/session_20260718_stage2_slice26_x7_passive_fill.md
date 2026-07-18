---
type: session_result
date: 2026-07-18
slice: stage2-26 (X7)
component: 07_execute
tags: [crypto, flow_v3, stage2, X7, passive-fill, queue-model]
---

# Stage 2 슬라이스 26 — X7 shadow passive fill (maker 큐 시뮬)

## [원인/목표]
전 무기가 retest-limit 진입 → X7(passive/maker fill 시뮬)이 LIMIT 아키타입 부트스트랩의 명시 전제(plan §X4b 헤더). X6 aggressive shadow 완성 상태에서 §X7 5불릿 계약 구현.

## [수정 내용]
- 신규 `execute/queue_model.py`: `simulate_passive_fill`(순수 함수) + `PassiveFill`/`PassiveOutcome`(FILLED/CANCELED/EXPIRED/RESTING). **X6 이벤트 모델 재사용**(PublicTrade·ShadowBook/ShadowLevel — 신규 이벤트 타입 0·이원화 0).
- 보수 방향 단일: back-of-queue(접수 시점 our 레벨 depth 전체)·cancellation credit 기본 0·strict 초과분만 fill·race 동률=fill 승(포지션 보유=markout 위험 계상)·maker 체결가=자기 limit 고정(gap-through 개선 미계상)·fee 리베이트 불가([0,1) 검증).
- 검수 보완 6건: ①markout=**worst-adverse**(창 내 최불리 print — last-print 유리 왜곡 봉합) ②`as_of` 파라미터로 스트림 소진 시 terminal화(EXPIRED/CANCELED — RESTING 잔류 봉합) ③sequence gap fail-closed ④front/back interval telemetry(plan 불릿 5 — 낙관/보수 경계 양산, 스코어링=보수) ⑤race 보수 정의 docstring(net-R 기준) ⑥경계 테스트(정확 deadline·SHORT favorable·gap·pick-off 재현).

## [영향 범위]
execute 신규 모듈+테스트+`__init__` export. X6(shadow.py)·risk·infra·learn·전략층 무접촉(git 확인·grok MD5 확인).

## [검증 결과]
2렌즈(grok 독립+quant opus): **S0=0·S1=0**. 핵심 큐 산술(strict 초과·초과분만 배분·큐 항등)·fee·seed 결정론·fail-closed 스택·X6 무이원화 전부 반증 실패(통과 — quant 수치 3예제 손계산). 보완 포함 최종 수치 = 커밋 메시지.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | markout=창 내 last-print → pick-off 후 회복 시 역선택 증거 소실(+100bps 유리 왜곡 재현) | grok S2 | **accepted(유리 편향)** | 보완 ① worst-adverse로 교체 |
| 2 | 후속 이벤트 없으면 timeout/cancel이 RESTING 잔류(실패 비용 누락) | grok S2 | accepted | 보완 ② as_of terminal화 |
| 3 | sequence gap 침묵 허용(계약=gapped fail-closed) | grok S2 | accepted | 보완 ③ (X6 동일 갭 공유 — X6 쪽은 이관 노트) |
| 4 | front/back interval telemetry 미구현(plan 불릿 5) | grok S3 | accepted | 보완 ④ |
| 5 | **markout 부호 규약이 X6 slippage와 정반대**(X7 음수=불리 vs X6 양수=불리) — 09 합산 시 역선택→크레딧 뒤집힘 | quant S2 latent | accepted latent → **이관(X9 배선 차단항)** | 09 join 시 단일 부호 규약 정립 |
| 6 | **ShadowBook watermark/coherence 가드 부재** — 배선 시 미래 book 주입=lookahead-class(X6 공유 시스템 갭) | quant S2 latent | accepted latent → **이관(X9 배선 차단항)** | R6 field-watermark 규율을 book 입력에 확장 + /deep-review learning-loop 교차 |
| 7 | ledger fee 단일 rate(maker 미인지 — effect_store) | quant S2 latent | accepted latent → 이관 | X9에서 maker fee flow-through(액션별 rate) |
| 8 | cancellation_credit_ratio = 낙관 다이얼 | quant S3 | 기록 | 기본 0 보수 — 비0 설정은 실증 근거 필수(0-A) |
| 9 | race 동률=fill 승의 보수성 정의 이중성(KPI 기준) | grok S3 | accepted | 보완 ⑤ 정의 문서화(net-R 기준) |
| 10 | 큐 산술·fee·결정론·fail-closed·X6 정합 유리 편향 주장 | 양 렌즈 REFUTE 시도 | **REJECTED** | 전부 반증 실패(보수성 코드 검증) |

**S0 잔존: 없음**(양 렌즈 일치).

## [남은 위험 요소 / 이관 — X9 배선 차단항 3건]
- **(#5) markout↔slippage 부호 단일화**·**(#6) book watermark 가드**(lookahead-class — X6 공유·시스템적)·**(#7) maker fee flow-through** — X9 통합 슬라이스에서 배선 전 해소 필수(quant "blocking-at-wiring" 판정 채택).
- below-best 깊은 배치의 다중 레벨 소진 미모델(보수 방향 — 페이퍼 튜닝)·aggTrade 프린트 granularity는 producer 배선 시 확인(quant uncertain).
