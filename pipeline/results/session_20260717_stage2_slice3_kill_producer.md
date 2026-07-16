---
type: session-result
status: active
updated: 2026-07-17
component: 10_infra, 06_risk
tags: [crypto, flow_v3, stage2, slice3, R2, kill, producer]
---

# 세션 결과 — Stage 2 슬라이스 3: R2 kill 생산자 (.trip 호출부 + recovery 브리지)

> 브리프 = `pipeline/tasks/2026-07-17_R2_kill_producer.md` · 설계 SSOT = `01_flow_V3/10_infra/plan.md §I3c-b`
> 선행 = 슬라이스 2(6819fd5, AuthorityVersionStore+claim 4축 CAS). 이 슬라이스로 R2의 생산 경로 substrate 완결.

## [원인]
R2 본질 = kill의 소비자(engine deny·claim CAS)만 있고 **생산자 0** — 아무도 `.trip()`을 부르지 않으면 kill은 장식. 추가로 recovery 브리지 미배선(HALT_NEW가 durable kill로 안 이어짐).

## [수정 내용]

### 1차 구현 (codex 5.6-sol xhigh, TDD RED 11→GREEN)
- `infra/kill.py`: `KillFacts`/`KillPolicyTuning`(window 10m·count 5 = V2 CRYPTO_FREQ_KILL 기본값)/`KillPolicy`(trip_reason·release_prefix — 임계 SSOT = RiskLimits, engine.py:99-102와 부등식 문자 동일)/`KillProducer.evaluate_and_apply`/`apply_recovery_kill` + store 원시연산 `trip_if_clear`(병합 의미론 — V2 `_apply_freq_kill` 이식)·`clear_if_reason`(사유-한정 원자 clear — V2 `reset_kill_if_reason` 이식).
- `infra/effect_store.py`: `effect_outbox.claimed_at`(claim 성공시에만 기록, DENIED 제외) + 동시성-안전 migration + `count_claims_since`(freq 카운트 SSOT = effect store 자체, V2 deque 영속 미이식).
- 사유 체계: `manual:`(운영자만 해제) · `daily_loss:<UTC일>`(익일 자동해제 = prop-firm daily lockout) · `drawdown:`(운영자만 — 자본보전) · `entry_rate:`(윈도우 드레인 자동해제 = V2 freq disarm) · `recovery:`(health 복귀 자동해제) · `authority_facts_invalid:`(fail-closed, 운영자만).
- 06 소비자 계약 integration test: store.trip → snapshot → engine deny `kill_entries` + stale context(kill_entries=False 주장)로도 claim CAS DENIED (`tests/auto_trade/risk/test_authority_kill_integration.py`).

### 검수 1라운드 (3채널 병렬 REFUTE — grok 모델-독립 + safety-auditor + quant-reviewer, lead 실코드 재대조)
**S0 = 0 (3채널 일치).** findings 판정:

| # | 심각도 | finding | 판정 | 조치 |
|---|---|---|---|---|
| 1 | S1 | recovery self-clear 교착 — decide_recovery가 kill 활성 시 READY 반환 불가 → auto-clear 도달 불가(영구 lockup, fail-closed 방향) | accepted (3채널 공통, lead 재확인 recovery.py:46-60) | `apply_recovery_kill`에 `health_ready` 필수 kwarg — READY or (HALT_NEW∧health_ready)에서 해제 |
| 2 | S1 | recovery clear가 metric 조건 마스킹 — clear 직후 다음 틱까지 daily_loss 등 breach 상태로 진입 창 (quant) | accepted | `run_kill_producers` 단일 진입점 신설 — 브리지→metric 재평가 순서를 코드로 강제(같은 호출 내 재trip) |
| 3 | S1 | entry_rate 카운트 fail-open — 파싱불가 claimed_at → julianday NULL → 제외 → undercount → 조기해제(engine에 rate 이중게이트 없음) | accepted | count SQL 보수 계상(`OR julianday IS NULL`) — 파싱불가=윈도우 내 취급(fail-closed) |
| 4 | S2 | migration 동시성 테스트 flake — lead 실측 2~3/20 실패(`database is locked` @ WAL pragma) | accepted (실측) | `_initialize` WAL pragma 3회 bounded retry(최종 raise — 삼키지 않음). 실측 0/25 |
| 5 | S2 | KillFacts drawdown [0,1] 미강제 — PortfolioRiskSnapshot(models.py:246)과 도메인 이원화 | accepted (quant) | `_invalid_field`에 [0,1] 강제 |
| 6 | S2 | freq window 라벨/컷오프 desync 가능 — tuning.window_minutes와 조립부 컷오프 이원화 | accepted (quant) | `claims_in_window` 헬퍼 — 컷오프 유도 단일점 |
| 7 | S3 | clear_if_reason prefix 경계 없음(`"daily"`가 daily_loss 소거) | accepted (grok 실측) | prefix는 `:` 종결 강제(ValueError) |
| 8 | S2 | count에 PROTECT/REDUCE 미필터 | accepted-defer | X5c 보호 레인 슬라이스에서 action 컬럼+필터 (07 plan §X5c에 이미 명시) |
| 9 | S2 | daily_pnl 리셋 경계=UTC 계약 미고정 | accepted-defer | PortfolioSnapshot reducer 슬라이스 계약 조건에 명시 |
| 10 | S2 | multi-producer TOCTOU(동시 evaluate) | accepted-defer | 단일 producer 소유(app tick 1개) — Stage 3 조립 계약 |
| 11 | S3 | daily_loss 연속일 라벨 스테일(kill 유지, 라벨만 옛 일자) | defer | 감사 라벨 한정, fail-closed 유지 |
| 12 | S3 | invalid-facts kill 자가해제 없음 | rejected-as-bug | 의도된 fail-closed(오염 입력 후 신뢰 회복은 운영자 판단) |
| 13 | — | engine 측 entry_rate 이중 게이트 신설 제안 | rejected | 이원화(§7-8③) — durable kill이 설계된 단일 게이트, 카운터 fail-closed로 봉합 |
| 14 | — | julianday 오프셋 혼합 오계산 의혹 | rejected (lead 실측) | KST/UTC 동일시점 동등·microseconds 파싱 OK (probe 실행) |
| 15 | — | claim CAS 약화 의혹 | rejected (3채널 일치) | WHERE state=READY·rowcount 가드 불변, claimed_at은 SET 추가만 |

### 검수 2라운드 (fix delta — grok, 작성자=Claude이므로 비-Claude 채널)
**판정: S0=0 · 1라운드 S1 3/3 봉합 확인** (교착=health_ready+HALT_NEW clear · 마스킹=run_kill_producers 순서 강제 · undercount=보수 계상). foreign kill 소거 경로 실코드상 없음, WAL retry 삼킴 없음(3회 후 raise), 정상 타임스탬프 오계상 없음.
2라운드 잔여(신규 아님, 방향 안전측):
- **S2** clear→재trip 두 Tx 사이 이론적 창 — pre-recovery 승인은 kill_epoch CAS가 차단(grok 실측), daily/dd는 engine 동기 deny 커버, entry_rate만 이론 잔여 → Stage 3 단일 producer+tick 계약으로 이관(#10과 동일 착지)
- **S2 latent** `apply_recovery_kill` 단독 호출 우회 — Stage 3 계약: app은 `run_kill_producers`만 호출(브리지 직접 호출 금지)
- **S3** duck-typed counter 오조립 시 undercount — `claims_in_window` 헬퍼 경유 의무로 완화

## [영향 범위]
`00_auto_trade/src/auto_trade/infra/{kill,effect_store}.py` + `tests/auto_trade/{infra/test_authority_kill,risk/test_authority_kill_integration}.py`. claim CAS 판정·기존 trip/clear/read 시그니처·V2 라이브 무변경. 신규 env 토글 0(다이얼도 이번엔 미노출 — app 조립 시 config 경유).

## [검증 결과]
- `PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade` → **439 passed** EXIT=0 (슬라이스 전 416)
- `compileall` OK · `safety_invariant_check` **PASS**
- migration flake: 수정 전 2~3/20 실패 실측 → 수정 후 **0/25**
- SQLite julianday timezone 정규화 실측 probe 확정(§7-8④)

## [남은 위험 요소 / 이관]
- **R2 잔여 = PortfolioSnapshot 조립**(risk/07 read-model reducer, 00_app Task 4.9) — KillFacts 실조립(equity·daily_pnl·drawdown)과 daily_pnl UTC 경계 계약(#9) 포함. 다음 슬라이스 후보.
- **app tick 배선**(Stage 3): `run_kill_producers` 호출 + 단일 producer 소유(#10) + freq 다이얼 env 노출.
- **X5c**: PROTECT/REDUCE 카운트 제외(#8).
- daily_loss 연속일 라벨 스테일(#11) — S3 기록.
