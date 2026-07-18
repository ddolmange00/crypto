---
type: session_result
date: 2026-07-18
slice: stage3-37 (I-3c-2)
component: 00_app, 06_risk, 07_execute, 10_infra
tags: [crypto, flow_v3, stage3, I-3c-2, orchestrator, X9, kill]
---

# Stage 3 슬라이스 37 — I-3c-2: 실행 오케스트레이터 (X9 완성)

## [원인/목표]
X9 마지막 조각 — READY intent→prepare→claim→X6 fill→entry-fill-v1 event→record→protection 원자 배치→CONSUMED. V3 첫 완전 주문 체인.

## [수정 내용]
- `app/entry_execution.py` 신설: `EntryExecutionPipeline.run_once` 8단계 체인 — durable-state-first resume(payload_digest의 approved_at 임베드로 re-prepare 불가 → outbox_state 분기), fee-carrying event(entry-fill-v1|coid|status·delta fee·taker), 보호주문 crash-safe 배치, per-intent 격리·미consume 재시도. taker_fee_rate 등 = 필수 주입(하드코딩 0).
- 이관 의무 이행: impact_tail_mult NaN 동일클래스 가드·outbox reaper(reap_intents)·zero-fill RELEASE_PENDING(기존 전이 재사용).
- 검수 보완 7건: ①per-intent portfolio 재조회(같은 틱 이중 LEG1 봉합) ②reap_expired_reservations 배선 ③CLAIMED 고아 leak 봉합(claim-expiry) ④**kill 후 resume fill 차단**(정책 3 우선 — lead 판정) ⑤record CLAIMED 강제 ⑥claim deny BindingTelemetry ⑦DEFERRED/protection 크래시 테스트+문서 정직화.

## [검증 결과]
2렌즈(grok 독립+quant opus): **S0=0** — fill/fee/RR 산술 양방향 손계산·kill claim 소유 성립·crash 멱등(committed 상태) 성립·fee 왕복 무손실·zero-fill 회계 0 닫힘. 보완 포함 최종 수치 = 커밋 메시지.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | **틱 고정 portfolio → 같은 틱 두 LEG1 이중 체결**(filled=2 재현 — dedup 무력화) | grok S1 | accepted | 보완 ① 재조회 |
| 2 | reap_expired_reservations 미호출(문서만 — DEFERRED 크래시 잔여 heat 점유) | 양 렌즈 수렴 | accepted | 보완 ② |
| 3 | **CLAIMED 고아 영구 leak**(다운타임>TTL → intent reap·RESERVED 회수 경로 없음) | quant 신규 | accepted | 보완 ③ claim-expiry |
| 4 | **kill 후 resume fill**(claim=1회 authorization vs 정책 3) | grok=설계 정합 vs quant=uncertain escalate | **lead: 정책 3 우선** — resume fill=T2 book 새 시뮬(in-flight 아님)·kill 재확인 후 포기+회수 | 보완 ④ |
| 5 | record_execution CLAIMED 미강제(스토어 잠재) | grok S2 | **accepted → latent 이관(lead 옵션 b)** — 파이프라인 제어 흐름이 CLAIMED-before-fill 보장·유일 실효 커버리지=도달 불가 경로·정합 비용=스코프 밖 픽스처 28+ 재구조화. 두 번째 record 호출자 등장 시 재판정 의무 | 기록 |
| 6 | claim deny의 telemetry 부재(outbox reason만) | grok S2 | accepted(구조확정 5 일관 — deny 전량 09) | 보완 ⑥ |
| 7 | DEFERRED 분기·fill→protection 크래시 창 미테스트·"atomic" 과장 | 양 렌즈 S3 | accepted | 보완 ⑦ |
| 8 | outbox None 레이스·FILLED 재fill·protection 이중 배치·zero-fill leak·fee 왜곡·kill 신규 진입 우회 | 양 렌즈 REFUTE 시도 | **REJECTED(전부 방어 성립)** | — |
| 9 | invalidation 방향 미재검(upstream 신뢰) | quant latent | 기록 | scenario/thesis 소유 — 방어심화 후속 |

**S0 잔존: 없음**(양 렌즈 일치).

## [남은 위험 요소 / 이관 — I-4·페이퍼]
- I-4: EntryExecutionPipeline composition 배선(LoopPolicy)·VenueBracket concrete adapter·effect-outbox 고아 READY reaper·ApprovalContext vestigial 인자 정리·record_execution CLAIMED 가드 재판정(#5)·resume-abandon BindingTelemetry(cell_key 전달 소보완).
- 페이퍼: feasibility 통계량 실측 교정·depth 콜 예산(intent당 2)·X7 partial 배선 시 zero-fill back-out 재판정.
