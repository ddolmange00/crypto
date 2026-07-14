---
type: session_result
date: 2026-07-14
topic: Track C (C-ZS1/C-Q/C-EXP/C-UI2) + fee_edge size-soft
status: complete
---

# session 2026-07-14 — 시나리오 경로 + 진입 size-soft

## Priority Snapshot

- **✅ C-Q** 큐 SSOT 정직 (큐 파일 존재 시 empty→빈 도면)
- **✅ C-ZS1** 측정 배선 (zs_ok / zs_block_reason)
- **✅ C-UI2** 포지션 카드 enter1/2·계획평단 · manage21 catalog Track B 정합
- **✅ C-EXP** export_stale 알림 훅 (일상 freshness=봇 ON)
- **✅ fee_edge size-soft** 기본 ON (쓰레기/geometry HARD 유지)
- **S0:** 없음 · safety_invariant PASS
- **➡️** paper 봇 ON 후: zs 성공률 실측 · export age · 포지션 1건 육안

## Changed files

| 파일 | 내용 |
|---|---|
| `trade/strategy/engine_profile.py` | zone observe `block_reason` + zs_ok/zs_block_reason |
| `trade/learn/entry_decision_codec.py` | APPEND zs_ok, zs_block_reason |
| `trade/infra/ops/crypto_dashboard_state.py` | C-Q merge · plan_source · catalog · brief · export alert |
| `dashboard/templates/index.html` | 포지션 카드 도면 필드 |
| `trade/entry/gate_policy.py` | fee_edge soft size_mult 스칼라 (ON/OFF 토글 없음) |
| `trade/entry/executor.py` | fee_edge 단일 경로: garbage HARD · marginal size soft |
| tests | observe_panel C-Q/C-ZS1 · fee_edge 단일 경로 |

## 후속 (같은 날)

`CRYPTO_FEE_EDGE_SIZE_SOFT` 이중 경로 **코드 삭제**. marginal size-soft = 유일 거동.
가역 = git. 사이즈 배율 튜닝만 `CRYPTO_FEE_EDGE_SOFT_SIZE_MULT`(default 0.5).

## Tests

```
pytest tests/test_observe_panel.py tests/test_fee_edge_gate.py tests/test_gate_policy.py -q
→ EXIT=0
safety_invariant_check PASS
```

## Phase impact

- ENGINE Track C 행 갱신
- 진입 철학: fee_edge marginal = 사이즈 축소 (차단 아님)
- EV triple hard / SEQ hard 는 미변경 (다음 soft 후보)

## Deferred

- C-ZS1 실측 성공률↑ (게이트 완화 아님 — 측정 후 병목)
- C-UI2 육안 1포지션
- C-EXP 일상 봇 ON
- is_negative_ev / SEQ size-soft
- B-TH θ cohort
