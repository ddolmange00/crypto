---
type: session_result
date: 2026-07-19
slice: stage3-39 (I-4b + S0 봉합 통합)
component: 00_app, 07_execute, 10_infra
tags: [crypto, flow_v3, stage3, I-4b, run-forever, codex, kill-toctou, S0]
---

# Stage 3 슬라이스 39 — I-4b 조립·엔트리포인트 + codex/grok S0 봉합 통합

## [원인/목표]
I-4b(V3 실행 가능 프로세스화) + codex 재투입 첫 교차검수가 발견한 X9 체인 S0 4건·S1 2건 + grok 통합 검수의 boot S0 1건·S1 2건.

## [수정 내용]
**I-4b**: `app/{bootstrap,ticks,boot,worker_group,__main__}.py` — 전 concrete 조립·5 CadencedLoop(scan/watch/entry/kill/calibration)·`run_forever`·kill tick 단일 진입점(브리지→metric 계약·health 동일 객체)·bracket_version publish·fee co-injection 실경로·rate_budget cooldown 신호·critical→kill trip seam. 클러스터 all-in-one 보수 기본(최대상관=최타이트 캡 — lead 승인).
**codex S0 봉합 6건**: ①kill TOCTOU — claim CAS 검증 epoch을 outbox에 임베드·fill 트랜잭션 **내부** durable 재독·불일치=KillReTripConflict 롤백(trip→clear도 epoch 단조로 포착) ②X6 timestamp laundering — depth received_time을 book.as_of로 정직 스탬프(재라벨 금지·None fail-closed) ③X7 as_of 가드 ④partial fill 정직 기록(PARTIALLY_FILLED+실수량·실fee — 예약 CONSUMED 원자·codex의 PARTIALLY_CONSUMED 제안은 이중계상이라 교정) ⑤무보호 포지션 복구(debt intent TTL 보존) ⑥protection backdate 금지(이벤트 시각=now·주문 시각=fill-instant 고정으로 digest 안정).
**grok 봉합 3건**: ⑦**boot fresh 오판 S0** — `is_uninitialized()`(행 부재 전용 판별) 신설·unreadable/corrupt=clear 금지(durable kill 보존 — 정책 3) ⑧NULL kill_epoch=raise(직접 record 우회 차단 — 40 테스트를 claim-first 프로덕션 충실 경로로 마이그레이션) ⑨KillReTripConflict 같은 tick 즉시 회수.
**quant doc-lock 2건**: feasibility as_of=now 사유·protective expires_at 미래 adapter 관용 요구.

## [검증 결과]
- **4채널 검수**: grok(통합 — 봉합 6건 실효 REFUTED 표+boot S0 발견)·quant(S0=0 — 비-mock 실트랜잭션 검증·epoch 산술·partial 항등 손계산)·**codex(재투입 — 2렌즈 공유 맹점 S0 4건 적중)**·Claude 자체. coder의 codex 주장 0-A 교정 2건(partial CONSUMED·feasibility as_of)은 quant가 독립 검증으로 지지.
- `1341 passed`·compileall·safety PASS.

## [검수 findings 최종 판정]
- codex S0 4건+S1 2건 = 전부 봉합·회귀 테스트 잠금(quant가 봉합 실효 재검증).
- grok boot S0 = 봉합(행-부재 전용 fresh·`AuthorityStoreUnavailable` 구분).
- 잔여 S2/S3(전부 이관 기록): reducer-lock kill cadence 지연·protection debt intent 과보존 상한 없음·binance_virtual/EffectEndpoint 잔재 문서 drift·laddering 시 PARTIALLY_CONSUMED 재검토·LEG2 귀속 V2-동치 한계(PositionRisk 귀속 필드=후속)·feasibility received_at 미탑재.

**S0 잔존: 없음**(4채널 합산).

## [남은 위험 요소 / 이관]
- **I-5(다음)**: 섀도우 한 바퀴 스모크+X10 crash/fault — reconcile 실로직(I5 10-step)·proof 실행기·08 manage tick은 그 이후.
- 페이퍼: bracket/fee/cluster/rate 다이얼 실측·partial fill 학습 유입 관찰.
- X8 잔재(binance_virtual/EffectEndpoint) 정리 슬라이스.
