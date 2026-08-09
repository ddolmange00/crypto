---
type: session-result
date: 2026-08-10
scope: durable 시각 스탬프를 주입 시계(knowledge_clock)로 통일 — replay PIT 회복
component: 10_infra(effect_store) · 09_learn(capture_completeness) · 00_app(bootstrap)
review: 2렌즈 REFUTE(lookahead·integrity) + 완전성 비평 → 지적 전건 반영
---

# written_at 논리 시각 통일 — 실행 계약 완주 기록

## 1. 원인

`SqliteEffectStore` 는 `knowledge_clock` 을 주입받아 `visible_at` 을 그것으로 찍는데, **물리적 쓰기
스탬프만 raw `datetime.now(timezone.utc)`** 였다. `_append_effect_transition` 은 `@staticmethod` 라
`self._knowledge_clock` 에 접근조차 못 했다.

`read_effect_transitions` 는 `written_at <= as_of` 로 거른다. 따라서 VirtualClock replay(데이터셋
시간=과거, 벽시계=현재)에서 **전 transition 행이 필터에 배제**되고, `read_execution_traces` 가 조용히
`legacy_unverified` 로 강등됐다 — replay 감사가 결정의 상태 시계를 영원히 증명하지 못했다.

## 2. 수정

| 대상 | 조치 |
|---|---|
| `_append_effect_transition` | `@staticmethod` 해제 → `written_at = self._knowledge_clock()` (+tz 검증). `available_at` floor 유지 |
| `_append_operational_transition` · `_transition_reservation_for_projection` · `_ensure_order_facts` · `_record_execution_capture_receipts` | `@classmethod`/`@staticmethod` 해제 (호출부는 이미 `self.` 라 무변경, 내부 `cls.` → `self.`) |
| effect_store durable 스탬프 전수 | `changed_at`(4) · `committed_at` · funding `written_at` · `prepared_at` → 주입 시계 |
| `capture_completeness` | `committed_at` · `reconciled_at` 기본값 + restart-import 호출부 → 주입 시계 |
| **bootstrap 배선(검수 지적)** | `capture_manifest`(:664) · `exit_review_store`(:696) · `calibration_store`(:804) 에 `knowledge_clock=exchange_clock.now` 주입 |
| **인과 floor 3곳** | `prepared_at ≥ order.approved_at` · `committed_at ≥ expectation.opened_at` · `reconciled_at ≥ receipt.committed_at` |

### floor 가 필요했던 이유 (실측으로 발견)
주입 시계는 거래소 보정(또는 가상)이라 **자기가 기록하는 사건보다 이를 수 있다**. 벽시계일 때는
자명하게 성립하던 인과("사실 행은 승인 이후에 쓰인다")가 깨져 `ValueError` 로 터졌다 — 전체 스위트
10건 실패로 드러났고, `_append_effect_transition` 이 `written_at` 을 `available_at` 으로 floor 하는
것과 **같은 규율**을 세 지점에 적용해 닫았다.

## 3. 검증 (실행 결과만)

| 항목 | 결과 |
|---|---|
| `pytest tests/auto_trade` | **exit 0** (전체) |
| flaky pair 반복 | **0/8** |
| 4개 store 벽시계 하드코딩 | **전부 0건** (생성자 기본값 폴백만 잔존 = 미주입 시 라이브 동작 보존) |
| bootstrap 주입 | 4곳 전수(effect_store · capture_manifest · exit_review · calibration) |
| **뮤테이션 검증** | 별도 워크트리에 HEAD 코드 + 신규 테스트만 올려 실행 → **3건 전부 실패**. 수정 후 전부 통과 = 테스트가 실효적 |

신규 테스트 3건:
- `test_transition_written_at_follows_the_injected_clock_not_the_wall_clock` — raw SQL 로 값 자체를
  `== virtual_now` 로 pin(검수 지적 반영: 벽시계 거리 앵커는 NOW 상수 변경에 취약)
- `test_transitions_are_visible_to_a_virtual_clock_pit_cut`
- `test_execution_trace_is_pit_complete_under_a_virtual_clock` — **목표 결과 그 자체**

## 4. 검수 findings 처리

| severity | 지적 | 처리 |
|---|---|---|
| S0 lookahead | **없음** — floor 체인으로 구조적 확정 | 확인 |
| S2 | `committed_at` 만 옮겨 capture-completeness 매니페스트와 clock domain 파열 | bootstrap:664 배선 + `reconciled_at` floor |
| S2 | 클래스가 effect_store 에서만 닫힘 — 형제 3 store 가 bootstrap 에서 시계 미수령 (**내 capture_completeness 변경이 프로덕션 무동작이었음**) | bootstrap 3곳 배선 |
| S2 | `prepared_at` floor 부재 | 검수 전에 자체 발견·수정(전체 스위트가 잡음) |
| S3 | "라이브 거동 불변" 주장이 틀림 — 프로덕션은 시계를 주입한다 | **아래 정정** |
| S3 | 신규 테스트가 벽시계 거리 앵커 | `== virtual_now` 동일성 단언으로 강화 |
| S3 | 비단조 `written_at` 이 fold 를 강등시킬 수 있음(fail-closed) | 문서 lock — 소비자 0(`read_execution_traces` 프로덕션 호출부 없음), 소비자 배선 시 닫는다 |

### 정정 — "라이브 거동 불변"은 부정확했다
`knowledge_clock` 기본값이 벽시계라 **미주입 경로만** 이전과 동일하다. 프로덕션은
`bootstrap.py:575` 등에서 `exchange_clock.now` 를 주입하므로, 이 변경이 건드린 durable 스탬프는
라이브에서 **실측 거래소 오프셋만큼 이동**한다(허용 밴드 `[-1.0s, +5.0s]`). 첫 clock refresh 이전에는
offset=0.0 이라 이전과 같다.

## 5. 남은 위험

1. **세대 혼합** — 기존 행은 벽시계, 신규 행은 주입 시계로 기록된다. 현재 store 가 실질 비어 있어
   (거래 0건) 혼합 비용이 0인 시점에 착지했다. 이보다 늦었으면 데이터 폐기나 세대 컬럼이 필요했다.
2. **비단조 시계** — `ExchangeClock.now()` 에 단조 가드가 없어 refresh 가 최대 6s 역행할 수 있다.
   `written_at` 체인 단조성이 깨지면 fold 가 `legacy_unverified` 로 강등(fail-closed, 과대주장 아님).
   현재 소비자 0이라 감사 전용.
3. **재발 감사 미구현** — "주입 시계를 가진 store 에 벽시계 하드코딩이 새로 들어오는 것"을 잡는 계약
   테스트가 없다. AST 기반 관용구가 저장소에 이미 있다(`test_loops_architecture.py`).

## 6. 절차 회고

**부분 테스트 통과를 완료 신호로 쓴 것이 실수였다.** `infra` + `learn` 만 돌리고 통과라 판단했으나
app 계층 10건이 깨져 있었고 전체 스위트에서야 드러났다. 뮤테이션 검증까지 했지만 그 범위가
`effect_store` 테스트였던 탓에 못 잡았다. 이 슬라이스 이후 완료 근거는 **전체 스위트 통과만** 쓴다.
