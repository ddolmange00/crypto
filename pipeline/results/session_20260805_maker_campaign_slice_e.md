# maker 캠페인 슬라이스 E 착지 — passive 진입 경로 production 완결 (2026-08-05)

> 세션 = cef3f21a(bg). 설계 SSOT = [MAKER_WIRING_DESIGN.md](../../01_flow_V3/07_execute/MAKER_WIRING_DESIGN.md).
> 커밋 = `bc841b3f`(E-0 사전수정) · `7ddfcbca`(E-1 resolver) · `5a47566a`(E-2 collector) ·
> `33b98f68`(E-3/4/5 소비자 완결) · `8a7666d3`(E-6 흡수) · `bf19b080`(E-7 REFUTE 봉합).
> 전체 pytest 100% / EXIT=0. 검수 = grok + deep-review(order-path) + safety/QA 2렌즈 +
> 로컬 non-Claude(`qwen2.5:3b`) — 결과는 §4. 전체-suite 격리 결함 보완 = `1d98099e`.

## 1. 무엇이 완결됐나

A(테이프 생산자)·B(X7 incremental reducer)·C1(durable projection)·D(선언 관통) 네 기판의
**첫 production 소비자**가 배선됐다 — "구현됐지만 caller 0인 기판" 클래스의 원천 해소(§3-O).

```
04 선언(AGGRESSIVE_REQUIRED 기본 = 현행 byte-identical)
 → 05 resolver(entry/execution_policy.py — pure, 전략 ID 무관)
 → 06 승인(LIMIT/GTX + passive reservation TTL + execution_route digest)
 → 07 claim 직후 accept(수렴형 2-txn) → collector(passive_tape lane, 10s) tape 전진
 → drive(누적→delta 기록·maker fee 명시·STOP generation·reservation C2)
 → terminal(fill=full 보호+TP / expired=taker fallback 1회 / cancel=원자 방면·잔여 정산)
```

**라이브 거동 변화 = 0**: 무기 로스터 전체가 `AGGRESSIVE_REQUIRED` 기본이라 PASSIVE 발화는
0이다. PASSIVE 승격은 별도 판정(잔여 작업 §5).

## 2. 깨지는 기존 계약 15개 전수 재검 (설계서 §끝 → 착지 증거)

| # | 계약 | 처리 | 증거(잠금) |
|---|---|---|---|
| 1 | entry `MARKET` 하드코딩 | entry_service 단일 분기 — passive ENTRY 만 LIMIT/GTX | `7ddfcbca` + lifecycle accept 테스트 |
| 2 | 5초 reservation expiry | passive = 예산+30s grace(engine 분기, 기본 경로 식 불변) | `test_passive_plan_binds_reservation_expiry` |
| 3 | partial 즉시 `CONSUMED` | working passive = `PARTIALLY_CONSUMED` + 잔여 3축(cap SUM=COALESCE) | `test_tape_partial_..._partially_consumes` |
| 4 | PARTIAL/FILLED 즉시 intent consume | working 은 RESTING(미소비) + 미정산 reservation 보존집합 | `test_passive_claim_accepts_..._preserves_intent` |
| 5 | 고정 protection ID | STOP generation `protect:<coid>:g<seq>` — 신주 arm→구주 은퇴 | `test_second_partial_supersedes_...` |
| 6 | 반복 PARTIAL event id 충돌 | passive 4필드+cursor 스킴(`entry-passive-v1\|coid\|status\|seq\|a<cursor>`) | 동 테스트(2회 partial 기록) |
| 7 | `source_sequence=1` 고정 | passive lane seq = last+1 (X6 은 불변) | 동 테스트 |
| 8 | post-intent invalidation/expiry producer 0 | drive 의 mark-감시 취소 + reverify + collector deadline expiry | `test_invalidation_while_resting_...`·expired 2종 |
| 9 | `resume_entry_or_abandon` NEW/PARTIAL hard-raise | 신설 3 API(reverify read-only·abandon 원자·settle 잔여) — 기존 계약 무변경 | kill 前/後 테스트·restart parity |
| 10 | maker fee 미주입 | pipeline `maker_fee_rate` + delta fee 명시(폴백 taker 과금 차단) | maker fee 검산 테스트 |
| 11 | `PublicTrade` aggressor/aggregate 부재 | `PublicAggregateTrade` 소비(A 기판) | collector·reducer 테스트 |
| 12 | X7 호출 간 누적 상태 부재 | `PassiveTapeState` durable 왕복(C1 기판) | restart parity·cursor 테스트 |
| 13 | fallback route 미digest | `ApprovedOrder.execution_route` 조건부 digest 편입(기본 TAKER=키 부재) | `test_execution_route_is_digest_material_...` |
| 14 | `BAND_DRIFTED`=retry hold ≠ resting accept | 인지 — hold 는 유지, 진짜 resting 은 별도 축(accept)으로 신설 | 구조(혼동 원천 제거) |
| 15 | `CANCEL_RESTING`(manage)=물리 취소 아님 | 물리 maker 취소 = `cancel_passive_order` 신설. manage 의 CANCEL_RESTING 은 planned-ADD 무효화로 존치(ADD maker 는 설계 §① fresh MARKET 유지 — 스코프 밖) | store 테스트 |

## 3. 판정 기록 (설계 이연·흡수)

- **배치 `simulate_passive_fill` 흡수 = 삭제**(`8a7666d3`): production caller 0 · 입력
  `PublicTrade` 생산자 0 · incremental 이 3축(side-aware·누적·집계 순서) 상위호환.
  공유-헬퍼 계약 5종은 incremental 테스트로 이식. §7-9② 이중 경로 금지.
- **`passive_join_offset_ticks` 이연**: PRICE_FILTER/tickSize 소스가 리포에 없어 근거 없는
  다이얼이 된다 — join = best-quote(밴드 클램프)로 시작, tick 소스 확보 시 재검토.
- **E-0 사전수정**(`bc841b3f`): D 가 Enum 위에 `@dataclass(frozen=True)` 를 얹어 멤버 3종이
  상호-동등(실측). resolver 분기 전에 원천 제거 + 전수 스캔(인스턴스 1) + 잠금.
- **다이얼 4키 등록**: `execution.passive_{max_wait_seconds(기본 120)·min_spread_bps(기본 0,
  무발동)·poll_interval_seconds(기본 10)·cancellation_credit_ratio(기본 0)}` — 기본값
  consumer 소유, env 토글 0.
- **worker lane `passive_tape`**(critical): 상시 등록, collector 미주입 조립 = no-op,
  평시(working maker 0) = sqlite 1회 조회.

## 4. 다채널 REFUTE 결과

### ③ grok (모델-독립) — S0=0 · 불변식 10개 중 6개 "could not break"

| finding | 등급 | 3분류 | 근거·처리 |
|---|---|---|---|
| terminal 경합 시 residual 전액 CONSUMED → 잔여 폴백 증발 | S2 | **accepted→fixed** | live `working=1`이 아닌 passive plan 존재로 residual 회계. 경합 테스트 잠금(`bf19b080`) |
| conflict 동결 시 residual 영구 점유 | S2 | **deferred** | 추정 방면은 UNKNOWN_DATA fail-closed 계약 위반. 다만 명시적 operator 해소 API/CLI가 아직 없어 §5에 정직하게 잔류 |
| interim partial 의 TP 부재 | S2 | rejected(정책 선택) | 설계 §③ 이 허용한 두 정책 중 "최종 FILLED 후만"을 명시 채택(코드·커밋 문서화) — interim TP 는 잔여 체결마다 수량이 낡는 generation churn |
| partial page + clock skew 로 조기 EXPIRED | S2 | uncertain(유계) | collector 시계 = exchange-보정 `_wall_now`(clock lane 60s 보정) — 오차는 잔여 offset 초 단위 유계, expiry 후에도 fallback 재검증이 안전망. 문서 lock |
| residual qty-비율 ≠ heat 기하 항등식 | S2 | uncertain(유계) | limit 이 reference 를 넘는 폭 = 반스프레드 급(스탑 거리 대비 미미), 초과분은 `max_fill_risk_drift` 가 상한. 정확해(residual=R−실측 position risk)는 mark 결합이라 더 나쁨. 문서 lock |
| `mark_passive_coverage_conflict` CAS 실패 무시 | S3 | **accepted→fixed** | CAS miss를 conflict 성공으로 기록하지 않고 별도 log/counter로 분리(`bf19b080`) |
| kill epoch 바인딩의 공격성(trip→clear 후 취소) | S3 | rejected(정책 동형) | X6 resume 의 `kill_epoch_changed` 와 동일 계약(정책 3 — epoch 전진 = 창 내 entry-kill 발화 증거) |

### ② deep-review (order-path)

`wf_45d36999-bcb` 종료. raw 출력의 반복 finding은 독립 근본원인으로
클러스터링한 후 실코드·테스트로 3분류했다. **accepted S0=0, 보완 후 S1=0**.

| 근본 finding | 처분·봉합 |
|---|---|
| partial 체결 후 coverage conflict branch가 STOP arm 전 return | **fixed** — durable delta 전부에 generation STOP 먼저 무장 |
| acceptance μs를 Binance `startTime` ms로 floor하여 acceptance 이전 aggregate 혼입 | **fixed** — ms ceil 변환 경계 테스트 |
| terminal/record TOCTOU·terminal intent reap·partial fallback 잔여 cap 고착 | **fixed** — reservation-state SSOT + terminal residual/outbox 원자 종결 + thin-book 폴백 잠금 |
| durable coverage watermark 후퇴 | **fixed** — reducer 이벤트 시각과 durable coverage 최댓값 분리 |
| 8s tick < 10s REST timeout·주문×3 GET 무제한·executor overlap false-success | **fixed** — 15s tick, per-GET deadline, round-robin, non-overlap, overlap failure 전파 |
| 알려진 passive limit의 fill-risk drift를 claim 전 미검사 | **fixed** — 06에서 `passive_limit_risk_drift_exceeded` deny |
| STOP이 approved stop을 가로지름·interim TP 필수·ADD passive 누락 | **rejected** — 기하/ERIC 실코드 반증, interim TP는 채택된 정책, ADD는 명시 스코프 밖 |

### 보완분 재검수·검증

- safety 렌즈: S0=0, S1=0, 새 accepted finding=0.
- QA 렌즈: thin-book partial fallback cap 고착과 overlap false-success 2건을 추가 적발 →
  RED→GREEN 봉합 후 accepted regression=0.
- 로컬 non-Claude: `deepseek-r1:7b`는 4,096 context 초과로 실패, 외부 전송 없이
  `qwen2.5:3b` 단일 파일 재검수. 구체 finding 0; 즉시 CAS retry 일반론은 stale 재시도 위험으로 rejected.
- 직접 검증: maker 관련 9파일 **235 tests PASS**, 전체 `python3 -m pytest -q`
  **100% / EXIT=0**, `py_compile` PASS, `safety_invariant_check.py` PASS, `git diff --check` PASS.

## 5. 잔여 작업 (E 착지 후 별도 판정)

- **PASSIVE_PREFERRED 무기 승격**: 로스터 전체가 기본값(taker)이라 현재 passive 발화 0.
  touch/fade/retest 류 무기(예: RF1 band fade)의 선언 승격은 페이퍼 성적 판정과 함께 별도
  슬라이스로(설계 §④ 선택 기준). 승격 전까지 라이브 거동 불변.
- **coverage conflict 운영 해소(S2) → 후속 완결(2026-08-05)**: 수동 DB 편집 없이
  immutable RECOVER/ABANDON request를 적재하고, raw aggregate reducer 재검증·effect fence·
  known-fill STOP·terminal 정산·감사 outcome까지 수렴하는 API/CLI가 착지했다. 영구 불능
  RECOVER는 감사형 cancel 후 ABANDON으로 전환 가능하다. 추정 복구는 여전히 금지다.
  [후속 증거](session_20260805_passive_conflict_resolution.md)
- **ms 관측 해상도(S2 fidelity)**: Binance aggregate 시각은 ms 단위라 acceptance와 같은
  ms 안의 선후는 증명할 수 없다. ceil 조회는 <1ms 체결을 과소추정하는 안전 방향이며,
  성과 fidelity 한계로 기록한다.
- **기타 known-latent**: `book_frame_id=depth:<symbol>` 프레임 비고유,
  aggregate id +1 연속성 공식 보증 미확인(현행 fail-closed), PASSIVE_PREFERRED 무기 승격 미수행.
