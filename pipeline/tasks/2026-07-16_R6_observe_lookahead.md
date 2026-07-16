---
type: task
status: active
updated: 2026-07-16
component: 01_observe
tags: [crypto, flow_v3, R6, s0, lookahead, dispatch-brief]
---

# 슬라이스 브리프 — R6 observe 미래 필드 lookahead 봉인 (S0)

> **상태: dispatch 대기 (대표님 승인 후 실행).** 이 파일은 자기완결 dispatch 패키지 — 실행 채널은 이 대화 맥락이 없다.
> 근거: `pipeline/results/session_20260716_codex_4th_channel_review.md` R6 (codex 발견, lead CONFIRMED).

## 목표 (1문장)
observe 스냅샷이 **미완성/미래/미평가 필드를 `HEALTHY`로 통과**시키는 lookahead 구멍을 봉인해, `data_health=HEALTHY`이면 어떤 필드도 시간적으로 앞서지 않음을 보장한다.

## 근본원인 (lead 실코드 CONFIRMED)
- `observe/builder.py:35-42`: `watermark = min(captured_at, *required_times)` — `required_times`는 `requirement.required=True` 필드의 event_time만 수집.
- `observe/builder.py:43-46`: **candles는** `close_time <= watermark`로 gate.
- `observe/builder.py:94`: **fields는** `fields=copied_fields` 그대로 — **watermark/무결성 gate 전무.**
- `observe/health.py:58-90`: `assess_fields`가 `requirements`만 순회 → requirement에 없는 present 필드는 **미평가** → `required_failure=False` → `HEALTHY`.
- **결과**: `requirements=()` (또는 불완전) + `mark.event_time=captured_at+1h` → `DataHealth=HEALTHY`, 미래 mark가 snapshot.fields에 잔존 → LevelBook/detector가 미래값 소비. (production `FieldRequirement` 생성자 미배선이라 현재 잠재, 배선 시 발현.)
- **왜 3채널이 놓쳤나**: quant/Grok은 candle 닫힘만 확인, field 우회 미검.

## 설계 결정 (대표님 확인 — 코더에게 넘기기 전 lead가 확정)
1. **미래 필드**(event_time > captured_at) 처리: **fail-closed(UNUSABLE) 권장.** 관측 시점 이후 이벤트는 무결성 위반(미래 관측 불가) → 조용히 버리지 말고 명시 차단.
2. **watermark보다 fresh하나 captured_at 이하인 필드**(coherence): field는 point-in-time 관측이라 candle처럼 truncate하면 의미가 깨진다 → **truncate 대신 present 필드 전수 평가**(미평가 0)로 quality 판정, 앞선 것은 health 반영. (candle=시계열 절단, field=전수 평가로 분리.)

## 구현 계약
**소유 파일** (그 외 금지): `observe/builder.py` · `observe/health.py` · `tests/auto_trade/observe/`

**변경:**
1. **builder 무결성 guard**: 모든 field에 대해 `event_time is not None`이면 `event_time <= captured_at` 검증. 위반 = fail-closed(health `UNUSABLE` + 위반 field 기록).
2. **health 전수 평가**: `assess_fields`가 requirements뿐 아니라 **present fields 전체**를 평가 — requirement 없는 present 필드도 quality 판정, 미평가/미래면 health 반영.
3. **field-use registry**: 선언된 필드만 present 허용(unknown field = fail-closed) — 스키마 정합.

**계약 강화**: `SymbolSnapshot` 불변식 — `data_health.state==HEALTHY` ⇒ 모든 field `event_time <= watermark`.

## 안전 제약
- 관측층이라 실거래·kill·주문 무관. **단 lookahead=S0**(학습·백테 오염) → 조용한 통과 금지, fail-closed 우선.
- 기존 candle gate(정상)는 건드리지 않는다.

## TDD 순서 (RED → GREEN)
- RED `test_future_field_rejected`: `requirements=()`, `fields={mark: event_time=captured_at+1h}` → 현재 `HEALTHY`(버그 재현) → 기대 `UNUSABLE`(또는 field 제외+비-HEALTHY).
- RED `test_unrequired_present_field_assessed`: requirement 없는 present 필드가 평가되어 health에 반영되는지.
- RED `test_unknown_field_fails_closed`: 미선언 필드 present 시 fail-closed.
- GREEN: 위 3 변경.
- 회귀: 기존 `tests/auto_trade/observe` 전통과.

## 완료 조건 (검증 명령)
```
python3 -m pytest tests/auto_trade/observe -q      # 신규 RED GREEN + 기존 회귀 0
python3 -m compileall -q 00_auto_trade/src/auto_trade/observe
```
+ TODO/pass 잔존 0 · lead가 `HEALTHY ⇒ 모든 field event_time<=watermark` 불변식 실코드 확인.

## 검수 (S0 — writer ≠ reviewer, ≥2 모델계열)
작성 = **Claude opus coder**(coherence 의미 추론 강). → 검수 = **codex + Grok**(비-Claude, 모델-독립) + `safety-auditor`. S0라 REFUTE 2렌즈 + lead 실코드 재대조. codex가 R6 발견자이므로 검수에 최적(자기 발견 봉합 확인).

## 경계 (건드리지 않는 것)
risk·execute·strategy·scenario 코어 · candle gate 로직 · production `FieldRequirement` 배선(별도).
