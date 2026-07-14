---
type: session_result
date: 2026-07-14
topic: B-PYR pyramiding + B-PRO promotion
status: complete
---

# session 2026-07-14 — B-PYR / B-PRO

## Priority Snapshot

- **✅ B-PYR:** 실행 로직 라이브 재확인 + 텔레그램 추매 표시를 R-SSOT 로 교정
- **✅ B-PRO:** 승격 로직 라이브 재확인 + DAY/진입태그 표시 정합
- **S0:** 없음 (표시·헬퍼 only · 주문 경로 무변경)
- **➡️ 다음:** B-WOT(⏸️) · Stage-2 · B-TH

## 조사 결론 (0-A)

| ID | 실행 경로 | 잔여 |
|---|---|---|
| **B-PYR** | `evaluate_addon` + monitor/scan 배선 · ADDON default ON · 4조건+conviction | `commands_state` 가 구 `%` 트리거·"스윙 승격 후 활성" **거짓말** |
| **B-PRO** | `check_promotion`+`promote_to_swing` · conviction·타점·secure floor · `entry_trade_style` | 포지션 카드 non-swing 전부 "SCALP" · 진입태그 미표시 |

## Changed files

- `trade/manage/pyramiding_engine.py` — `persona_addon_policy` · `next_addon_r_trigger` · `describe_addon_status`
- `bot_app/commands_state.py` — 추매 줄 R-SSOT · style DAY/진입태그
- `bot_app/scan.py` — ADDON default ON 주석 정정
- `config/settings.py` — `swing_pyramid_*` deprecated 주석
- `tests/test_imp088_pyramiding.py` — 표시 SSOT pin 4건
- docs: ENGINE_DESIGN_INDEX · DESIGN · 06 result

## Tests

```
pytest tests/test_imp088_pyramiding.py tests/test_me_entry_trade_style.py \
  tests/test_style_manager.py tests/test_p8_bot_commands_state_contract.py -q
→ 92 passed
py_compile + safety_invariant_check PASS
```

## Rollback

- 표시만 변경 — 주문/리스크 경로 무변경
- ADDON OFF: `CRYPTO_ADDON_ENABLED=0`
- 승격: conviction=None 주입 제거 또는 θ 조정

## Phase impact

- **B-PYR ✅ · B-PRO ✅**
- P1 residual → B-WOT · Stage-2 · B-TH

## Deferred

- `swing_pyramid_*` 설정 키 완전 삭제(거버넌스 · validation 의존 확인 후)
- 승격 태그 Wave4 학습 재귀속 소비
- Stage-2 불타기/승격 빈도 실측

## Blocked

- 없음
