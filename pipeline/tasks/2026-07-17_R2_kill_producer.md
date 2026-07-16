---
type: task
status: active
updated: 2026-07-17
component: 10_infra, 06_risk
tags: [crypto, flow_v3, R2, kill, producer, dispatch-brief, stage2-slice3]
---

# 슬라이스 브리프 — R2 완결부 ①: kill 생산자 (.trip 호출부 + recovery 브리지)

> **자기완결 dispatch 패키지 (Stage 2 슬라이스 3).** 설계 SSOT = `01_flow_V3/10_infra/plan.md §I3c-b` (이 브리프와 충돌 시 plan이 이김).
> 선행 완료: 슬라이스 2(커밋 6819fd5) = `infra/kill.py` AuthorityVersionStore + effect_store.claim 4축 CAS + recovery.decide_recovery(kill_entries=...) 입력.

## 목표 (1문장)
kill 조건을 감지해 `AuthorityVersionStore.trip()`을 실제로 부르는 **생산 경로**(policy + producer + recovery 브리지 + 사유-한정 clear)를 만들어 R2("소비자만 있고 생산자 0")를 substrate 수준에서 완결한다.

## 구현 계약 (소유 파일)
- `00_auto_trade/src/auto_trade/infra/kill.py` — store 원시연산 2개 + KillFacts/KillPolicy/KillProducer + recovery 브리지 (기존 클래스·시그니처 불변, 추가만)
- `00_auto_trade/src/auto_trade/infra/effect_store.py` — `effect_outbox.claimed_at` 컬럼(claim 시 `context.now` ISO 기록) + `count_claims_since(cutoff: datetime) -> int` (**claim CAS 판정 로직은 불변**)
- `tests/auto_trade/infra/test_authority_kill.py` (확장) · `tests/auto_trade/risk/` (06 소비자 계약 integration test 1개)

## 변경 상세

### 1. store 원시연산 (BEGIN IMMEDIATE 원자, 기존 trip/clear 패턴 준수)
- `trip_if_clear(reason) -> AuthorityVersionSnapshot`: 현재 `kill_entries=False`일 때만 trip(epoch+1). 이미 killed면 **아무것도 안 바꾸고** 현 스냅샷 반환 (auto 생산자 병합 의미론 — V2 `_apply_freq_kill`: 기존 kill 덮어쓰기/강등/사유 세탁 금지).
- `clear_if_reason(prefix) -> bool`: killed & `kill_reason.startswith(prefix)`일 때만 clear. 타 사유면 False (V2 `reset_kill_if_reason(match_prefix=True)` — auto-disarm이 수동/타 사유 kill을 소거하는 사고 방지). 기존 `clear()`의 uninitialized/unavailable 가드 의미 유지.
- 행 부재 시 fail-closed 의미 유지(trip_if_clear는 trip과 동일하게 insert-killed, clear_if_reason은 False).

### 2. KillPolicy (pure, 결정론)
`KillFacts` frozen dataclass: `daily_pnl: float`, `equity: float`, `drawdown_fraction: float`, `claims_in_window: int`, `now: datetime(aware 필수)`.
조건 (사유 prefix 소유 — plan §I3c-b 표가 SSOT):
- `daily_loss:<UTC YYYY-MM-DD>` — `daily_pnl <= -(equity * limits.max_daily_loss_fraction)`. 해제 = reason의 일자 ≠ now UTC 일자일 때 자동 clear_if_reason("daily_loss:").
- `drawdown:` — `drawdown_fraction >= limits.max_drawdown_fraction`. **자동 해제 없음**(운영자 clear만).
- `entry_rate:` — `claims_in_window >= freq_count`. 해제 = `claims_in_window == 0`일 때 자동.
- 임계 SSOT = `auto_trade.risk.models.RiskLimits`의 기존 필드(max_daily_loss_fraction·max_drawdown_fraction) — **새 임계 필드 신설 금지, 값 하드코딩 금지.** freq 다이얼(window_minutes=10, count=5 — V2 CRYPTO_FREQ_KILL 기본값)은 `KillPolicyTuning` frozen dataclass 기본값으로(env 배선은 후속 app 조립 소관).
- equity ≤ 0 또는 NaN/비유한 입력 = fail-closed(trip 사유 `authority_facts_invalid:`) — div0/NaN 검증 필수.

### 3. KillProducer
`evaluate_and_apply(store, facts, limits, tuning) -> AuthorityVersionSnapshot`:
- trip 조건 true → `trip_if_clear(사유)` (첫 true 조건 1개만 — 결정론적 우선순위: daily_loss → drawdown → entry_rate).
- killed & 현 reason이 자기 prefix & 그 조건의 자동해제 충족 → `clear_if_reason(prefix)`.
- `manual:` prefix는 policy가 절대 건드리지 않음. 운영자 경로 = 기존 `trip("manual:...")` / `clear()` 직접 사용(신규 코드 불필요).

### 4. recovery 브리지
`apply_recovery_kill(decision: RecoveryDecision, store) -> None`:
- `decision.state is FAILED` 또는 `ESCALATE in decision.actions` → `trip_if_clear(f"recovery:{decision.state.value}")`.
- `decision.state is READY` → `clear_if_reason("recovery:")`.
- 그 외 상태 = no-op. (app tick 배선은 Stage 3 — 이 함수까지가 이번 소유.)

### 5. 06 소비자 계약 integration test (tests/auto_trade/risk/)
store.trip → `PortfolioRiskSnapshot(kill_entries=store.read().kill_entries, kill_epoch=store.read().kill_epoch, ...)` → `evaluate_entry_intent` deny에 `kill_entries` 포함 + (clear 상태에서 발급된 approval의 kill_epoch가 trip 후 store epoch와 불일치함) 확인.

## TDD 순서 (RED → GREEN — RED 먼저 커밋 없이 실행해 실패 확인)
1. `test_trip_if_clear_preserves_existing_kill` — manual kill 활성 중 trip_if_clear → reason/epoch 불변.
2. `test_clear_if_reason_does_not_clear_other_reasons` — `entry_rate:` clear 시도가 `manual:` kill 불소거.
3. `test_daily_loss_trips_and_releases_next_utc_day` — 당일 유지·익일 자동해제.
4. `test_drawdown_kill_has_no_auto_release`.
5. `test_entry_rate_trips_at_threshold_and_releases_on_drain` (+ `count_claims_since` — claim된 effect만, 윈도우 밖 제외).
6. `test_recovery_failed_trips_and_ready_clears_only_own_reason`.
7. `test_invalid_facts_fail_closed` (equity 0/NaN).
8. 06 integration: `test_engine_kill_denial_originates_from_authority_store`.

## 안전 제약 (불변 — 절대)
- **kill 우회 금지(정책3)** · 읽기실패 fail-closed 유지 · claim CAS 로직(슬라이스 2) 무변경 · 기존 trip/clear/read 시그니처 무변경.
- 실거래·mainnet 신설 0 · V2 라이브(`trade/`·`bot_app/`) 무손상 · 시크릿 로그 0.
- env `*_ENABLED` 토글 신설 금지 · TODO/FIXME/pass 잔존 금지.

## 완료 조건 (검증 명령 — 전부 EXIT 0)
```
PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q
python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra
```

## 경계 (건드리지 않는 것)
observe/strategy/scenario/entry/manage 코어 · claim CAS 판정 · PortfolioRiskSnapshot reducer(다음 슬라이스) · app 조립 · V2 트리.
