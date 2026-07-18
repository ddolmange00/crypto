---
type: session_result
date: 2026-07-18
slice: stage3-35 (I-3c 설계 패스)
component: 00_app, 06_risk, 07_execute
tags: [crypto, flow_v3, stage3, I-3c, design-pass, dedup, feasibility]
---

# Stage 3 슬라이스 35 — I-3c 설계 패스: 1급 판정 4건

## [실측 요지] (researcher — 전부 file:line 확정)
- V3에 중복 진입 가드 **부재**(RiskLimits count 필드 0·06=총량 캡만 — heat 포화까지 같은 심볼 ~6+ stack 산술 가능). V2 duplicate_position_guard(:84-109 같은 symbol 미청산 차단·:158-199 leg2 carve-out)의 등가물 없음. 설계 주석 3곳이 I-3c 판정으로 명시 이관.
- ExecutionFeasibility(scenario/feasibility.py:34-51, 17필드) 생산자 0건. bookTicker·depth 둘 다 REST allowlist 기존(표면 추가 불필요). 통계량 4필드(fill_probability·adverse_selection_r·cancel_risk·gap_through_r)는 산출 규약 자체 미설계.
- INTENT_EMITTED 재유도 = **비결정론**(TriggerEvidence·frame_id·regime 미저장 — payload_digest 재현 불가). effect_outbox 계약(READY/CLAIMED CAS) 기성.
- 기존 event_id 스킴 = protective 전용 feeless("protective-trigger-v1" 축). record_execution digest-collision이 유일성 강제.

## [lead 판정 4건]
| # | 판정 | 근거 |
|---|---|---|
| 1 | **셋업 dedup = 06 deny 신설 `symbol_position_exists`**: 같은 심볼 미청산 open position 또는 active ENTRY reservation 존재 시 신규 **ENTRY** deny(**ADD는 carve-out** — scale-in 허용, V2 leg2 선례 동형). deny=BindingTelemetry 자동 기록(구조확정 5) | store 레벨 setup key=정의 발명(정당한 2번째 셋업 과차단 위험) 기각. V2 검증 계약 직접 이식=0-A. 차단 권한 소유 층=06. intent 증폭 자체(시나리오 누적·deny 노이즈)는 TTL 상한+active_scenarios 관측성으로 수용 — 셋업-레벨 store dedup은 페이퍼 관찰 후 재판정 |
| 2 | **feasibility 부트스트랩 생산자**: spread_r=bookTicker 실계산·capacity/impact=depth 실계산(REST 페처 가산 — I-1a transport 재사용), 통계량 4필드=보수 상수 다이얼(cost_tail 방향 보수=높게 — graduated 셀만 소비하므로 부트스트랩 매매 0 무위험. 문헌/보수 하한 근거 주석·페이퍼 실측 후 shrinkage 교정) | usable 게이트 실동작 최소 생산자. depth 표면 기존 |
| 3 | **intent seam = durable intent outbox**: scenario_store에 intents 테이블(intent_id PK·EntryIntent 직렬화·READY/CONSUMED) — INTENT CAS 커밋과 **같은 트랜잭션** 원자 기록, 오케스트레이터가 READY 소비 | (b)evidence 저장 확장=스키마 비대+재구성 복잡(비결정론 근본이 snapshot 산물) 기각. effect_outbox 패턴 미러 |
| 4 | **fee event_id = "entry-fill-v1" 신규 모델버전 축**(\|client_order_id\|status) — feeless "protective-trigger-v1"과 id 공간 자연 구분(digest-collision 계약 준수). X6 MARKET 단일 fill 전제 | X7 partial 반복 스킴=WS(I-1b) 배선 시 판정 이관 |

**구현 분할**: 슬라이스 36 = **I-3c-1**(판정 1·2·3 — 06 deny·feasibility 생산자·intent outbox) → 슬라이스 37 = **I-3c-2**(오케스트레이터: outbox→prepare→claim→X6 fill→fee event→record→protection).

## [남은 위험 요소 / 이관]
- X7 event_id 스킴(I-1b)·셋업-레벨 store dedup 재판정(페이퍼)·통계량 필드 실측 교정(페이퍼)·feasibility depth 페처의 호출 예산 합산.
