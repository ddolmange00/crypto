---
type: task
status: active
updated: 2026-07-16
component: 06_risk, 07_execute
tags: [crypto, flow_v3, R7, R2, s0, kill, toctou, dispatch-brief]
---

# 슬라이스 브리프 — R2+R7 kill 시스템 (durable store + claim 재검증, S0/정책3)

> **상태: dispatch 대기 (대표님 승인 후 실행).** 자기완결 dispatch 패키지.
> **이 슬라이스는 R2를 subsume한다** — R7(TOCTOU)은 durable kill store 없이는 못 고친다. 완료 시 §5 R2·R7 동시 해소.
> 근거: `pipeline/results/session_20260716_codex_4th_channel_review.md` R7 + R2.

## 목표 (1문장)
kill 상태를 **디스크 영속 store로 생산**하고(R2), **claim 트랜잭션이 그 store를 원자적으로 재read해 CAS**(R7)하도록 만들어, prepare~claim 사이 kill trip이 진입을 확실히 차단하게 한다.

## 근본원인 (lead 실코드 CONFIRMED)
- **R2**: `kill_entries`/`kill_epoch`는 소비만 존재(`risk/engine.py:92`, `execute/approval.py:108-111`). trip·디스크 영속·부팅 load 생산자 **0**. `manage/models.py:15`는 enum만. → durable kill store 부재.
- **R7**: claim 트랜잭션(`effect_store.py:324-390`)은 `reservation_version`을 **durable 재read**(`:361` `durable_reservation_version`)하지만, kill/portfolio/bracket/health는 `_denial_reason(order, context)`(`:366` → `approval.py:105-119`)로 **전달받은 `context`를 신뢰** — 트랜잭션 안에서 durable 재read 안 함. **패턴은 이미 있고 kill 계열만 누락.**
- **결과**: prepare 때 `kill=False`로 잡힌 context를 claim이 그대로 쓰면, 그 사이 kill trip이 반영 안 됨(TOCTOU).

## 설계 결정 (대표님 확인)
1. **kill store 형태**: 디스크 영속(`kill_entries: bool` + monotonic `kill_epoch: int`), 부팅 load, `trip(reason)`/`clear`/`read` API. **V2 `trade/risk/kill_switch.py`(572줄) = 참조 소스**(freq-kill 조건 등) — 이식하되 V3 계약(env `*_ENABLED` 토글 금지, 항상-ON 장기)으로 재작성. 읽기 실패 = **fail-closed(진입 차단)**.
2. **claim 재검증**: `effect_store` claim의 `BEGIN IMMEDIATE` 트랜잭션 안에서 durable `kill_epoch`/`portfolio_version`/`bracket_version`/`health_version`을 직접 read → order 값과 CAS 비교(reservation과 동일 패턴 확장). `context` kill 신뢰 제거.
3. **HALT_NEW 결합**: `infra/recovery.py`의 `decide_recovery()` `HALT_NEW`를 동일 kill 소스로 연결(codex S1 봉합) — market stale/account unknown이 진입 차단으로 실제 이어지게.
4. **★ 4축 승격 (2026-07-17 10_infra 3-part 검토, §3-K 클래스 일반화)**: kill뿐 아니라 **portfolio/bracket/health version도 durable producer 전무**(`approval.py:36-39` context에만 존재 — lead 확인) = 동종 TOCTOU. → kill store를 **`AuthorityVersionStore`**(4축 단일행 durable)로 설계, claim이 한 번의 durable read로 4축 전부 CAS. effect_store와 같은 DB(또는 ATTACH)로 트랜잭션 원자 참여. 상세 슬라이스 = `01_flow_V3/10_infra/plan.md §I3c`.

## 구현 계약
**소유 파일**: 신규 `infra/kill.py`(durable store) · `infra/effect_store.py`(claim 재read) · `execute/approval.py`(`_denial_reason` durable) · `app/`(boot load) · `infra/recovery.py`(HALT_NEW 결합) · `tests/auto_trade/{infra,execute}/`

**변경:**
1. `DurableKillStore`: 영속(sqlite/파일), `kill_entries`+`kill_epoch`, `trip/clear/read`, 부팅 load, 읽기 실패 fail-closed.
2. claim 트랜잭션: durable kill/portfolio/bracket/health를 트랜잭션 내 read → order와 CAS, kill 활성 or epoch 진행 시 `DENIED`.
3. `HALT_NEW` → kill trip 배선.

## 안전 제약 (불변식 — 절대)
- **kill 우회 금지(정책3).** 읽기 실패 = fail-closed. kill 활성 시 예외 없이 진입 차단.
- **실거래·mainnet 신설 0** · **주문 단일경로(entry→risk→execute) 유지** · 시크릿 로그 0.
- (프로젝트 PreToolUse hook이 mainnet/LIVE/order 신설을 hard-deny — 우회 시도 금지.)

## TDD 순서 (RED → GREEN)
- RED `test_kill_trips_between_prepare_and_claim`: prepare 후 kill trip → claim `DENIED`(현재 통과=버그 재현).
- RED `test_kill_epoch_advance_denies_stale_order`.
- RED `test_boot_loads_persisted_kill`: 재시작 후 영속 kill 복원.
- RED `test_kill_store_unreadable_fails_closed`.
- RED `test_halt_new_blocks_entry`.
- GREEN: 위 구현.
- 회귀: `tests/auto_trade` 전통과.

## 완료 조건 (검증 명령)
```
python3 -m pytest tests/auto_trade -q               # 신규 RED GREEN + 회귀 0
python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra
```
+ kill 트립 시 진입 0 재현 · TODO/pass 0.

## 검수 (S0 + 정책3 — order-path 최중검수)
작성 = **Codex 5.6-sol xhigh**(durable store+CAS 구현 무거움). → 검수 = **Claude `safety-auditor` + `quant-reviewer`(REFUTE) + Grok**(비-codex, 모델-독립). S0+정책3이라 ≥2 모델계열 REFUTE + lead 실코드 재대조. `review_stack.md` order-path 최중 적용.

## 경계 (건드리지 않는 것)
observe·strategy·scenario 코어 · reservation durable 재read 로직(정상, 패턴만 차용).

## 주의
R2를 포함하는 슬라이스다 — 완료 시 §5 **R2·R7 동시 해소**로 board 갱신. 크기가 크면 (a) durable store+producer, (b) claim CAS+recovery로 2 서브슬라이스 분할 가능(단 (b)는 (a) 완료 후).
