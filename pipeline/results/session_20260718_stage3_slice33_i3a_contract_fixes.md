---
type: session_result
date: 2026-07-18
slice: stage3-33 (I-3a)
component: 00_app, 05_entry, 07_execute, 10_infra
tags: [crypto, flow_v3, stage3, I-3a, fee, digest, freshness, deny]
---

# Stage 3 슬라이스 33 — I-3a: 배선-전 계약 수정 6건

## [원인/목표]
I-3 실측(researcher): 내부 계약 전부 완성·갭=조립 7곳 + 배선-전 해소 의무 6건. I-3 3분할(33 I-3a→34 I-3b store/watch→35 I-3c 오케스트레이션) 중 첫 슬라이스.

## [수정 내용]
① **deny-마스킹 버그 봉합**(researcher 발견 — integrity-abort 경로의 observed_at 누락으로 TypeError가 durable deny 대체 = 구조확정 5 위반): observed_at 전달 + `ReservationCapExceeded(ApprovalConflict)` typed exception(substring 분기 폐기 — cap 4지점 전부 교체) ② **실행비용 부호 단일화**: `PassiveFill.adverse_cost_bps`(양수=불리 — X6 정합, 소비자 0인 시점 정의) ③ **ShadowBook.as_of watermark 가드**(미래 book 주입 raise — lookahead-class 봉합, X6/X7 공용) ④ **maker fee flow-through**: ExecutionEvent fee_quote/liquidity_role(digest 조건부 — None-fee byte-불변)·스키마 2컬럼·`_record_shadow_fill` 시뮬 fee 우선 ⑤ **entry-lane freshness 게이트**: watch_leg에 clock 3종 주입(all-or-none) — stale-but-VALID mark 차단 ⑥ **decision_id에 revision 포함**(재무장 CAS 정합).
경보완 5건: fee_quote=delta 계약 명문(누적 이중계상 footgun)·혼합-fee 항등 테스트(손계산 4조합 잠금)·feeless digest hex 회귀 테스트·defer code 분화(mark_stale/mark_invalid)·as_of 등가 테스트.

## [검증 결과]
2렌즈(grok 독립+quant opus): **S0=0·S1=0** — fee 회계 항등 4조합+부분청산 텔레스코핑 손계산 clean(quant)·deny 분기 순서·digest byte-불변 손증명·revision 정합·adverse 부호 전부 성립. 보완 포함 최종 수치 = 커밋 메시지.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | deny 오분류·digest 파손·회계 항등 붕괴·재무장 캡 충돌 주장 | 양 렌즈 REFUTE 시도 | **REJECTED**(전부 방어/항등 성립) | — |
| 2 | fee_quote delta 계약 미명시(누적 시 이중계상) | grok S2 | accepted | 경보완 ① |
| 3 | 혼합-fee 항등·feeless digest 회귀 테스트 부재 | quant S2 | accepted | 경보완 ②③ |
| 4 | freshness defer 원인 마스킹(전부 mark_stale) | grok S2 후단 | accepted | 경보완 ④ |
| 5 | **fee 정확화 → net_r↑ → 졸업 게이트 낙관 이동** | quant S2 uncertain | accepted-as-정확화 | 버그 아님 — `minimum_net_r_lcb` 임계를 신 fee 기저로 **페이퍼 실측 재검증**(이관) |
| 6 | fee producer 미배선(consumer only — 이원화 잔존) | grok S2 | 의도된 배선 순서 | I-3c에서 X6/X7 fill→event fee 배선 |
| 7 | event_id 스킴(fee-carrying vs feeless 구분/충돌)·monotonic epoch·arming_state 비공백 | 양 렌즈 latent | accepted latent → **이관(I-3c 의무)** | lifecycle docstring 이관 주석 |
| 8 | freshness opt-in 전면 우회 지속 | grok S2 | 의도(호출자 0) | **I-3b watch 루프 브리프에 3종 주입 의무 고정** |
| 9 | as_of 이름 이중성(X7 terminality vs book) | 양 렌즈 S3 | 기록 | 문서 구분 — rename은 후속 |

**S0 잔존: 없음**(양 렌즈 일치).

## [남은 위험 요소 / 이관]
- **I-3b 의무**: watch 루프의 freshness 3종 주입 강제·(scenario,leg) UNIQUE+revision CAS·재무장 시 cap release 순서.
- **I-3c 의무**: fee producer 배선(X6/X7→event)·event_id 스킴 계약·ExecutionFeasibility 생산자 설계(bookTicker/depth REST)·monotonic epoch·arming_state 불변식.
- **페이퍼 실측**: fee 기저 변경 후 `minimum_net_r_lcb` 임계 재검증(#5).
