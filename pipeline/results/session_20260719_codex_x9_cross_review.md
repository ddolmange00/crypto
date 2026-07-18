---
type: session_result
date: 2026-07-19
slice: codex X9 교차검수 (한도 복구 첫 재투입)
component: 00_app, 07_execute, 10_infra
tags: [crypto, flow_v3, codex, S0, kill-toctou, lookahead, partial-fill]
---

# codex X9 교차검수 — S0 4건 confirmed (Grok+Claude 공유 맹점)

## [배경]
codex 한도 복구(대표님 2026-07-18) → 역할 v2.1(독립검수=grok 기본+codex 최고위험 선별). 첫 재투입 = X9 주문 체인(슬라이스 33~38 누적 — 2렌즈 전 슬라이스 S0=0 통과분).

## [S0 confirmed 4건 — 즉시 차단·봉합 의무]
| # | finding | file:line | 봉합 방향(lead) |
|---|---|---|---|
| 1 | **kill TOCTOU**: claim↔fill commit 사이 trip 시 fresh 경로 무재확인(+trip→clear epoch 무검증 — resume도 boolean만) | entry_execution.py:336,344·effect_store.py:1452,1359·kill.py:253,382 | 승인 시점 kill epoch을 order에 임베드 → record_execution 트랜잭션 내 durable epoch 비교·증가 시 abort(원자 결합) |
| 2 | **X6 timestamp laundering**: now 이후 도착 depth를 as_of=now 재라벨 → as_of>accepted_at 가드 상시 우회(미래 호가로 과거 체결 판정) | entry_execution.py:449-456,588·models.py:185·binance_rest.py:443 | depth/quote의 received_time을 as_of로 정직 스탬프·accepted_at=fetch 후 시각(재라벨 금지). feasibility as_of도 동일 |
| 3 | **X7 as_of 이후 trade 소비**(simulator 계약 — 소비자 0이라 런타임 미오염·배선 전 차단) | queue_model.py:146,323,344 | trade.event_time ≤ as_of 가드 추가 |
| 4 | **partial fill 검열**: X6 partial을 REJECTED zero-fill 기록 — 체결분·fee 학습 표본 삭제(낙관 오염) | entry_execution.py:460-465·calibration.py:256 | partial=PARTIALLY_FILLED+실수량·실fee 기록(zero-fill은 진짜 0체결만) |

## [S1 confirmed 2건]
| # | finding | 봉합 방향 |
|---|---|---|
| 5 | fill→protection crash 후 intent TTL 경과 → tick-head reaper가 복구 재료 삭제 → **무보호 포지션 영구**(protection_debt deny가 신규만 차단) | reaper가 FILLED-effect 연계 intent 보존 or protection 재유도를 projection 기반으로(coder 계약 판단) |
| 6 | 늦은 resume이 protection을 과거 fill 시각으로 backdate(만료 stop을 존재했던 것처럼 원장 기록) | protection 이벤트 시각=현재 tick now |

## [S2·기타]
- LEG2 own-setup 귀속=symbol+side뿐(타 전략 동방향 포지션 parent 오인) — **V2 동치 수준이라 S2 하향**(PositionRisk 귀속 필드 확장=후속).
- binance_virtual/EffectEndpoint 잔재 vs 구조확정 4 "삭제 처분" 문서 drift — 정리 후속.
- 검사 후 미발견 확인: fee 텔레스코핑·CAS/digest·min-combine·청산버퍼·mainnet 표면.

## [처리]
S0 4건+S1 2건 봉합 배치 = I-4b 완료 직후 최우선 디스패치(entry_execution 충돌 회피). 봉합 후 grok 재검증 1회.
