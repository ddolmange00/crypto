---
type: result
status: active
updated: 2026-07-16
component: 00_auto_trade
tags: [crypto, flow_v3, review, codex, model-independent, s0]
---

# codex 4번째 채널 재검수 — V3 코어 `9ef201d` (2026-07-16)

> 모델-독립 4채널(Grok + **codex** + safety-auditor + quant-reviewer) 프로토콜의 codex 채널.
> `codex exec -s read-only -m gpt-5.6-sol` (xhigh), 파일 수정 0. lead(Claude) 실코드 재대조 결과 병기.
> **핵심 성과: Grok·Claude가 둘 다 "정상"으로 넘긴 lookahead S0를 codex가 잡음 = 모델-독립성 실증.**

## R1~R5 재판정 (codex)

| ID | codex 판정 | 비고 |
|---|---|---|
| R1 레지스트리 갭 | **TRUE** | 8 blueprint(`scenario/defaults.py:18-29`) vs 4 trigger(`entry/trigger.py:179-195`). 5/8 발화 불가 확정 |
| R2 kill 생산자 부재 | **TRUE** | 소비만(`risk/engine.py:92`·`execute/approval.py:105-111`), trip/영속/boot load 생산자 0 |
| R3 보호주문 구성 불가 | **TRUE (더 직접적)** | builder 거부 `execute/models.py:233-234` + `reduce_only=False` 하드코딩 `:274,307` |
| R4 edge_risk_slope | **코드값 TRUE / "$1" 미입증** | net_lcb×0.01. `$1·최소주문 미달`은 equity·stop·venue filter 의존 → 코드만으론 미확정. **과소 사이징 방향은 맞음, 특정 $1 결론은 과장** |
| R5 미강제 패턴 | **TRUE / geometry 표현 정정** | geometry는 fail-open(매매 허용) 아니라 **fail-hard**(ValueError가 materializer 밖 전파 = availability 결함) `materializer.py:77-82` |

## 새 findings (Grok·Claude 놓침 — 4번째 채널 순가치)

### S0 (lead 검증 = CONFIRMED)
- **R6 미래 필드 lookahead** (`observe/builder.py:35-46,94`, `health.py:58-90`) — **CONFIRMED**. watermark(`min(captured_at, *required_times)`)가 **candle만 close_time으로 게이트, fields는 게이트 안 함**(`fields=copied_fields` 그대로). requirements 비거나 불완전 시 event_time>watermark인 미래 field가 `HEALTHY`로 스냅샷 잔존 → LevelBook·detector가 미래값 소비. **quant/Grok의 "lookahead rejected"는 candle만 확인한 불완전 검증.** 현재 production `FieldRequirement` 생성자 미배선이라 잠재(배선 시 발현).

### S0 (lead 검증 = PLAUSIBLE)
- **R7 kill claim TOCTOU** (`infra/effect_store.py:324-390`, `execute/approval.py:105-120`) — claim이 최신 kill/portfolio를 원자 재확인 안 하고 이전 `ApprovalContext`만 검사. **R2에 생산자만 추가해도 이 race 잔존.** (R2 생산자 존재 전제라 PLAUSIBLE)

### S1 묶음 (상태전이·동시성·복구 — lead 미완전검증, plan 반영 후 개별 확정)
- 동시 watcher 다른 order identity (같은 intent_id, 다른 payload_digest → 다른 reservation) `entry/watcher.py:203-219` — safety S1-2(dup guard) 동시성 확장
- intent 후 invalidation 생산자 소실 (준비된 주문이 무효화 후 진행) `entry/watcher.py:144-165`
- cancel/partial-fill 경합 → illegal transition 예외 `entry/lifecycle.py:109-157`
- outbox/reservation dead-end (crash → CLAIMED 고정, cap 영구 소비) `infra/effect_store.py:60-115`
- **float dust 보호부채 영구 양수** (fill 0.30000…4 − protected 0.3 = 5.5e-17, exact >0 → 진입 영구차단) `execute/lifecycle.py:213-215` — safety S2-1(protection) 정밀 확장
- critical tick 예외 supervisor 미전달 (loop가 문자열 삼킴) `app/loops.py:64-85`
- 음수 Expected Shortfall ACCEPT (es=-999가 finite만 통과) `learn/acceptance.py:99-133`

### S2
- shallow-freeze digest 우회 (facts nested mutable, digest 후 변경) `entry/idempotency.py:63-77`

## Recommendation (codex, lead 채택)
1. cutover 전 S0 2건(R6·R7) + R1~R3 우선 봉합.
2. snapshot builder에 **필수 field-use registry + 모든 field event_time ≤ watermark 검증** 강제(R6 근본).
3. claim 트랜잭션이 durable 최신 kill/portfolio/bracket/health 직접 읽고 CAS(R7 근본).
4. `(scenario_id, leg_id)` revision CAS + intent/effect 생성 단일 트랜잭션.
5. 상태전이 완결(cancel-pending·post-intent invalidation·reservation/outbox) + crash recovery.
6. venue step 정규화 후 protection debt 비교(float dust) + deep-freeze/digest 재검증.
