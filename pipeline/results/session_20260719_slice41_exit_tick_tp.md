---
type: session_result
date: 2026-07-19
slice: 41 (exit tick + TP)
component: 00_app, 07_execute, 08_manage, 10_infra
tags: [crypto, flow_v3, exit-tick, take-profit, calibration, bias]
---

# 슬라이스 41 — exit tick + TP 보호주문 (닫힘 사이클 완성·손실-only 편향 봉합)

## [원인/목표]
I-5 관측: exit tick 미배선 → 포지션이 안 닫혀 calibration 유입 0(Stage 4 전제 결손). researcher 추가 발견(load-bearing): 라이브 lane이 stop만 arm → SL-only 닫힘이면 **손실 표본만 학습에 유입**되는 방향 편향 → lead 판정: exit tick+TP 생산 통합 스코프.

## [lead 판정]
41 = exit tick + TP bracket 통합(편향 봉합 필수) · TP=payoff targets[0] 전량 청산(부분청산/runner=41b manage 판정 이관) · manage loop critical·5s · candle TF=M3 · scenario reap open-position 보호 포함 · SituationFact/resolve 전체(41b)=이관.

## [수정 내용]
- `app/exit_execution.py` 신설: open positions→보호 bracket 재구성(durable facts)→M3 closed candle(PublicCandle·watermark 검증)→X4b `simulate_protective_triggers`→출력 통째 한 batch record→원장 net_r settle→calibration 자동 유입.
- `entry_execution._place_protection` = STOP+**TP** bracket(TP=targets[0].band.reference·gain-side skip·STOP ack 최후=debt 단일 barrier)·6번째 exit loop(critical)·scenario reap 보호.
- 검수 보완 5건: ①**open 판정 근본 수정**(shadow_account_positions 기준 — 닫힌 포지션의 scenario 영구 보존·debt 부활·phantom TP·sticky intent 일괄 소거) ②multi-leg activation any() 수정(활성 leg만 시뮬) ③**multi-bar 순회**(latest-only가 손실 봉 스킵=optimistic 편향 — watermark 순차 적용) ④open-gap TP-first 분별(라벨 정확성) ⑤SHORT e2e·수치 핀·테스트.

## [검증 결과]
2렌즈(grok 독립+quant opus): **S0=0** — net_r 산술 양방향 손계산 정확·fee co-inject 무이중화·TP clamp·lookahead 무누출·batch 원자성·kill 보호레인(청산은 kill 불차단 — 구조확정 2) 전부 확인. TP 체결 net_r>0·SL net_r<0 e2e 증명. 보완 포함 최종 수치 = 커밋 메시지.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | **청산이 entry-side 투영 미반영** → scenario 영구 보존(reap 무력)·debt 부활·phantom TP arm·sticky intent | grok S1×2·quant F1/F2 **근본 수렴** | accepted | 보완 ① open=positions 기준 |
| 2 | multi-leg activation any() — 무장된 STOP까지 통째 스킵(resume 창) | grok S1(재현) | accepted | 보완 ② |
| 3 | latest-candle only — 다운타임 시 손실 봉 스킵=**optimistic net-R 편향** | 양 렌즈 수렴 | accepted(학습 위생 우선) | 보완 ③ |
| 4 | 양쪽-트리거 봉 open-gap 미분별(가공 손실 라벨) | quant F4 | accepted(방향은 보수 — 라벨 정확화) | 보완 ④ |
| 5 | SHORT e2e·수치 핀 부재 | quant F5·grok | accepted | 보완 ⑤ |
| 6 | net_r/fee/clamp/lookahead/batch/kill/calibration 배선 | 양 렌즈 REFUTE 시도 | **전부 성립** | — |

**S0 잔존: 없음.**

## [남은 위험 요소 / 이관]
- 41b(manage 판정 전체 — SituationFact classifier·resolve·partial exit·runner·06 R4''·07 X5b 관리 레인)·conviction 엔진·MF6 매트릭스.
- protection_expiry 분기 latent·과거-만료 승인 어댑터 관용(기왕 기록).
- 페이퍼: TP targets[0] 전량 청산의 payoff 특성·M3 트리거 해상도.
