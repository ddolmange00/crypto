---
type: session_result
date: 2026-07-18
slice: stage3-36 (I-3c-1)
component: 06_risk, 04_scenario, 10_infra
tags: [crypto, flow_v3, stage3, I-3c-1, dedup, feasibility, outbox]
---

# Stage 3 슬라이스 36 — I-3c-1: 06 dedup deny·feasibility 생산자·intent outbox

## [원인/목표]
I-3c 설계 판정 1·2·3의 구현(오케스트레이터 I-3c-2의 전제 3건).

## [수정 내용]
- **06 deny `symbol_position_exists`**: V2 duplicate_position_guard 이식 — LEG1이 같은 심볼 open position/foreign reservation 만나면 deny. 보완으로 **LEG2/ADD 면제 조임**(own-setup 귀속: same-group reservation OR 동방향 parent — V2 no_parent_position/opposite_side_open 동치 회복).
- **ExecutionFeasibility 부트스트랩 생산자**: bookTicker/depth REST 페처 + `build_execution_feasibility`(spread=실계산·capacity/impact=depth VWAP walk(표준 산식 — grok 손계산 검증)·통계량 4=보수 상수 다이얼). usable/cost_tail 계약 충족.
- **intent durable outbox**: intents 테이블 — leg CAS와 **같은 BEGIN IMMEDIATE 트랜잭션** 원자 기록(양 렌즈 검증), READY/CONSUMED CAS. 보완으로 conflict 시 payload_digest 대조(불일치=롤백 — crash-replay 계약 회복).
- 보완 5건: 면제 조임·digest 대조·NaN 가드·문서 정확화(fill_probability cost 미포함 주장 좁힘·bootstrap 위험 문구)·테스트 갭 2(side-agnostic deny·group 면제).

## [검증 결과]
2렌즈(grok 독립+quant opus): **S0=0·S1=0** — dedup LEG1 절반 V2 동치·outbox 트랜잭션 원자성·codec digest 재현 보존·VWAP walk 산식·min-combine 순서(deny 선행) 전부 검증. 보완 포함 최종 수치 = 커밋 메시지.

## [검수 findings 판정표]
| # | finding | 렌즈 | 판정 | 처리 |
|---|---|---|---|---|
| 1 | **LEG2/ADD 면제 과광**(역방향·무관 전략 스택 통과 — grok 재현) | grok MAJOR·quant S2 수렴(현재 inert — 전 blueprint LEG1 보유·ADD 미사용·총량 캡 잔존) | accepted | 보완 ① own-setup 귀속+same-side로 조임(V2 동치) |
| 2 | **outbox 같은 id·다른 payload 조용 무시**(CAS 성공 반환 — 계약 거짓) | grok MAJOR·quant는 정상 흐름 기각(revision-bound id)·crash-replay 경로 유효 | accepted(방어심화) | 보완 ② digest 대조·불일치=롤백 |
| 3 | fill_probability가 cost_tail 미연결(문서 과대)·bootstrap 문구 부정확 | grok MINOR·quant S3 | accepted(문서) | 보완 ④ |
| 4 | risk_per_unit NaN 하드 raise 우회 | grok MINOR | accepted | 보완 ③ |
| 5 | 테스트 갭(side-agnostic·group 면제) | quant S3 | accepted | 보완 ⑤ |
| 6 | leg_role 위조 가능성 | 양 렌즈 검토 | **REJECTED(in-path 불가)** — build_entry_intent가 LegSpec.role 바인딩+digest 검증+geometry가 LEG1 강제 | risk 층 자체 검증 부재는 latent 기록 |
| 7 | qty=0 경계·VWAP div0·codec 왜곡·min-combine 마이그레이션 약화·id 충돌 | 양 렌즈 REFUTE 시도 | **REJECTED**(전부 방어 성립 — ENTRY→ADD 이전은 deny 선행으로 도달 불가라 정당) | — |
| 8 | ticker/depth 이중 touch 기준·unreachable 브랜치 | grok/quant MINOR | 기록 | 방향 보수 — 페이퍼 관찰 |

**S0 잔존: 없음**(양 렌즈 일치).

## [남은 위험 요소 / 이관]
- **I-3c-2**: 오케스트레이터(outbox→prepare→claim→X6 fill→entry-fill-v1 event→record→protection)·feasibility 호출부의 risk_per_unit>0 보장·outbox reaper·LEG2 발화가 LEG1 fill에 게이트되는지 상태기 확인(quant uncertain — signal-side).
- 페이퍼: feasibility 통계량 4다이얼 실측 교정·depth 호출 예산 합산.
