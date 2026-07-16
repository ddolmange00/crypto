---
type: session-result
status: active
updated: 2026-07-17
component: 07_execute, 10_infra
tags: [crypto, flow_v3, stage2, slice4, R3, protection, X5b, X5c]
---

# 세션 결과 — Stage 2 슬라이스 4: R3 보호주문 경로 (X5b + X5c)

> 브리프 = `pipeline/tasks/2026-07-17_R3_protection_path.md` · 설계 SSOT = `01_flow_V3/07_execute/plan.md §X5b·§X5c`
> 선행 = 슬라이스 2(claim 4축 CAS)·3(kill 생산자). 구조확정 2(리스크-감소 보호경로·kill 불차단)의 코드 실현.

## [원인]
보호/축소 주문이 구성 자체 불가: `models.py:233` PROTECT/REDUCE ValueError + `reduce_only=False` 하드코딩 + ProtectionEvent 생산자 0 → 첫 체결 즉시 protection_debt로 **모든 후속 진입 영구 거부** + 포지션 SL 없이 방치. claim도 action 무관 4축 denial → kill 중 보호 탈출 차단(불변식 위반 latent).

## [수정 내용]

### 1차 구현 (codex 5.6-sol xhigh, TDD RED→GREEN)
- **X5b**: `OrderKind.STOP_MARKET/TAKE_PROFIT_MARKET` + `PositionRef`/`ManagementApproval`(REDUCE/PROTECT 전용 — 리스크-증가 action 거부, 필드 조합 매트릭스 강제) + `build_protective_order`/`build_reduce_order`(reduce_only=True·`mgmt:` prefix 식별) + `execute/protection.py`(plan_protection·protection_ack_event — 순수 함수).
- **debt exact 0 계약**: 보호 qty = projection.cumulative_filled_quantity **same-float**(중간 연산 0, `.hex()` 대조 테스트) → protection_debt = x−x = +0.0 정확.
- **진입 digest byte-보존**: `_payload_fields`가 신규 2필드(take_profit_price·close_position)를 REDUCE/PROTECT에만 포함 — 기존 ENTRY/ADD digest 불변(legacy 필드 독립 열거 pin 테스트).
- **X5c**: `_durable_denial_reason`에 2줄 — PROTECT/REDUCE는 kill/epoch/portfolio/bracket/health(+reservation version/state) denial 스킵. expiry·READY 상태·payload digest·ownership fencing은 유지.
- lead 선수정 1건: `observed_at=fromtimestamp(source_sequence)` 의미 왜곡 → 파라미터화.

### 검수 1라운드 (3채널 병렬 REFUTE — grok + safety-auditor + quant-reviewer, lead 실코드 재대조)
**S0 = 0 (3채널 일치).** 역방향 오용(보호 레인으로 리스크-증가) 가설 = **반증**: claim이 저장 payload_digest를 재검증(lead 확인 effect_store claim `approval payload conflict`)하고 action이 digest에 결합 + PROTECT/REDUCE⇒reduce_only=True 구조 강제 — ENTRY로 prepare된 effect에 PROTECT 라벨 위조 불가.

| # | 심각도 | finding | 판정 | 조치 |
|---|---|---|---|---|
| 1 | S2(grok S1) | 빌더 밖 MARKET PROTECT 직접 구성 + X5c 통과 | accepted | PROTECT⇒보호형 kind·REDUCE⇒MARKET/LIMIT 모델 불변식 |
| 2 | S2 | REDUCE quantity==filled = 전량청산인데 "불가" 주장 (quant) | accepted | `>=` 거부(전량청산=PROTECT 소관) |
| 3 | S3 | 보호 재arm claim이 entry_rate kill 카운트 산입 (safety — 슬라이스3 상호작용) | accepted | claimed_at을 ENTRY/ADD에만 기록 |
| 4 | S2 latent | wrong-side stop/TP 무검증 (quant) | accepted | 손실측/이익측 방향 가드(_build_management_order) |
| 5 | S2 latent | TP-only PROTECT ack가 stop-debt 청산 + interleaved fill 과대계상 (quant+safety) | accepted | **ack를 계획 시점 보호주문에 구조 결합** — protected_quantity=protective_order.quantity(same-float 유지), PROTECT+stop 필수 → fill 갭은 debt>0 잔존→재arm 사이클이 수거 |
| 6 | S3 | bool 타입홀(quantity=True→1.0) (quant) | accepted | 수치 필드 bool/비수치 거부 |
| 7 | S1(grok)→rejected | X5c가 reservation denial까지 스킵 | rejected (safety 렌즈와 lead 판정 일치) | 보호 발화 우선(불변식) — 관리 reservation은 placeholder이며 관리 prepare 레인 정리 시 소멸. SQL 변조 행위자는 위협모델 밖 |
| 8 | S2 latent ★ | **prepare 미-action-aware** — 보호주문이 진입 cap 합산을 통과해야 하고 cap 만석이면 DENIED = 구조확정 2가 prepare에서 좌초 (3채널 공통) | accepted-defer | **X5b-b 관리 prepare 레인 슬라이스**(reservation-free·cap 불소비) — 배선 전 필수, 배선 시 S1 승격 |
| 9 | S2 latent ★ | **reservation_id/intent_id 충돌** — action·price-type·revision 없는 유도 → SL+TP 브래킷/재arm이 ApprovalConflict (safety) | accepted-defer | #8과 동일 슬라이스(레인이 id 체계 재정의) |
| 10 | S2 | terminal-with-residual-fill 미보호(PARTIAL→CANCELED 후 잔여 fill에 보호 arm 불가) (quant 최대 갭) | accepted-defer | 데드맨/08 배선 슬라이스 — plan_protection 상태 게이트 확장 + PROTECTIVE_ONLY 에스컬레이션 |
| 11 | S2 | 보호주문 취소 감지 불가(protected 단조 → 취소된 stop이 보호로 위장) (quant) | accepted-defer | protection_lost producer — X4b/adapter 슬라이스 |
| 12 | S2 | ack venue-증명 신뢰 경계·projection↔position_ref 정합 (grok+quant) | accepted-defer | adapter/reducer 슬라이스 계약 |
| 13 | S1 uncertain | X5c 안전성이 venue adapter의 reduce_only 존중에 의존 + Binance closePosition은 quantity 미지정 의미론 (safety) | accepted-defer | X4b shadow adapter 필수 계약으로 명시 |

### 검수 2라운드 (fix delta — grok, 작성자=Claude이므로 비-Claude 채널)
**판정: S0=0 · 1라운드 채택 7건 전부 봉합 확인**(ack plan-qty 결합·TP-only 비청산·MARKET PROTECT 차단·wrong-side stop·reduce 전량 거부·보호 claim freq 비산입·bool 타입홀·observed_at 분리).
2라운드 신규 잔여 **S2 latent 1건 (정곡)**: 방향 가드의 피벗이 avg_fill이라 **이익측 보호 stop 과차단** — LONG 트레일/본절+ stop은 정당하게 avg_fill 위에 옴. 현 빌더는 초기 arm(체결 시점 손실측 stop) 전용이라 즉시 무해하나, **08 tighten-only 배선 슬라이스는 이 빌더를 그대로 재사용 금지** — PROTECT-초기 vs TIGHTEN 경로 분리 또는 피벗을 mark+no-retreat로 재정의(grok 권고). §3-J 문서 lock.

## [영향 범위]
`execute/models.py`(+~370) · `execute/protection.py`(신규) · `infra/effect_store.py`(claim 2줄+claimed_at 조건) · 테스트 3파일. 진입 빌더·risk engine·claim 4축 CAS(진입)·V2 라이브 무변경. env 토글 0.

## [검증 결과]
- `pytest tests/auto_trade` → **455 passed** EXIT=0 (슬라이스 전 439 → codex 448 → 보완 후 455)
- `compileall` OK · `safety_invariant_check` **PASS**
- debt exact 0: `.hex()` bit-동일 대조 · IEEE-754 x−x=+0.0 (quant 재계산 확인)

## [남은 위험 요소 / 이관]
- **★ X5b-b 관리 prepare 레인**(#8·#9) — R3 배선 전 필수(3채널 공통, 배선 시 S1). reservation-free·cap 불소비·id 체계 재정의.
- **데드맨 타이머 + terminal 잔여 fill 보호**(#10) — 08/supervisor 배선 슬라이스.
- **protection_lost producer**(#11)·**adapter 계약**(#12·#13: reduce_only 존중·closePosition qty 미지정·planned-projection 전달) — X4b 슬라이스.
- R3 상태: **substrate 완결**(빌더·레인·생산자 순수부·계약 테스트) — 배선(prepare 레인·08 발원·adapter)은 위 후속 슬라이스.
