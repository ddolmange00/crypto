---
type: session_result
date: 2026-07-14
topic: track_a_d2_sfire_k_of_n_deprecate
agent: grok
---

# Session — A-D2 S-fire K-of-N 폐기 판정

## Priority Snapshot
- **✅ A-D2 완료** — 하드 경로 **폐기** (물질화 거부)
- **승계:** `mixing.consensus_size_mult` (이미 라이브)
- **S0:** 없음 · 주문경로 신설 0

## 판정 (한 줄)
하드 S-fire K-of-N 발화 경로는 **만들지 않는다**. 합의는 연속 사이즈 배수로만.

## 근거
1. 라이브 33전략 전부 `k_of_n=None` (쓸 선언 없음)
2. research B-1: 하드 K 게이트는 N_eff breadth 삭감 → IR 캡
3. 단일 주문경로 — 전략 전용 발화기 금지
4. W2-S5가 이미 `consensus_size_mult` 로 합의 의도 물질화

## Changed files
| 파일 | 내용 |
|---|---|
| `trade/strategy/strategies.py` | FireCond 폐기 문서 · validate 거부 · `S_FIRE_DISPOSITION` |
| `tests/test_s_fire_a_d2.py` | pin (선언 금지 · disposition · mixing 승계) |
| `trade/strategy/DESIGN.md` | 잔여 게이트 표 갱신 |
| flow_V2 ENGINE/SKELETON/result | A-D2 ✅ |

## Tests (교차)
```
pytest tests/test_s_fire_a_d2.py
  + test_strategy_registry
  + test_scenario_strategy_opinion_a_d1
  + test_backtest_scenario_path
  + test_paper_resting_persistence
  + confirm/a_c2/ownlevel/queue/cohort/b1/fire/pipeline
  + test_zone_scenario
→ EXIT=0
safety_invariant_check PASS
```

## Rollback
- `git checkout trade/strategy/strategies.py trade/strategy/DESIGN.md`
- 삭제 `tests/test_s_fire_a_d2.py`
- 주문/.env 무변경 (선언 검증 강화만)

## Next
A-E1 (manage 상속) · B-SW/B-BE
EOF
