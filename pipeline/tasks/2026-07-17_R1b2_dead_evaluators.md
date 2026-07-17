---
type: task
status: active
updated: 2026-07-17
component: 03_strategy, 05_entry
tags: [crypto, flow_v3, R1, R1b2, evaluators, dispatch-brief, stage2-slice8]
---

# 슬라이스 브리프 — R1b-2: 죽은 5종 trigger/invalidation evaluator 실구현 (R1 완결)

> **자기완결 dispatch 패키지 (Stage 2 슬라이스 8).** 선행 = R1a(d863b17)·R1b-1(d4dcf9b — weapons/ 콜로케이션·discovery·boot fail-closed).
> R1의 본 목적: blueprint 5/8이 trigger/invalidation evaluator 미배선으로 죽어 있던 것 — 이제 **evaluator를 실제로 구현해 5 전략을 ACTIVE로 승격**한다.

## 목표 (1문장)
`B_breakout_day`·`S_sweep_reversal_swing`·`L1_fvg_reclaim_day`·`L3_trendline_bounce_day`·`L2_naked_poc_magnet_scalp`의 `evaluators.py`에 각 blueprint의 `declared_trigger_keys`/`declared_invalidation_rules`가 요구하는 evaluator를 **해당 blueprint의 설계 의미론 그대로** 구현하고, 로스터 ACTIVE 승격 + validate_arsenal GREEN으로 R1을 완결한다.

## 조사 선행 (구현 도리 2 — 각 전략의 트리거 의미론 SSOT)
각 전략의 트리거/무효화 의미론은 **추측 금지** — 다음 1차 출처에서 추출:
1. 해당 weapon의 `blueprint.py` — declared 키와 materialize가 만드는 trigger 조건(event·confirmation)·invalidation boundary 의미.
2. 살아있는 3종의 `evaluators.py`(A_pullback·L4_scalp3m·BM1_momentum) — evaluator 함수 계약(입력 프레임·closed-bar 규율·반환 bool)의 패턴.
3. Stage 0 하베스트 설계: `pipeline/results/session_20260716_*`(L1 fvg·L3 trendline·L2 naked_poc·BM1) + `01_flow_V3/03_strategy/plan.md` §S9·Phase 3 체크리스트(PLAN.md — "breakout Blueprint가 exact anchor의 방향별 실제 돌파를 재검증", "L3 next-index retest", "L2 POC-bin touch lifecycle", 각 원자 이관 항목의 의미론).
4. `entry/watcher.py`의 evaluator 호출 계약(입력·타이밍·closed-bar).

## 구현 계약
- 소유: `00_auto_trade/src/auto_trade/weapons/{B_breakout_day,S_sweep_reversal_swing,L1_fvg_reclaim_day,L3_trendline_bounce_day,L2_naked_poc_magnet_scalp}/evaluators.py`+`manifest.py`(evaluator 배선)+각 weapon `__init__` 필요분, `strategy/spec.py` 로스터 state(5종 ACTIVE 승격 — disabled_reason 제거), 신규 테스트 `tests/auto_trade/weapons/` 또는 기존 테스트 확장.
- **closed-bar 규율**: 모든 evaluator는 확정 봉 기준(lookahead 금지 — R6 불변). 살아있는 3종 패턴 준수.
- **long/short 대칭**: 각 evaluator는 side-대칭 검증 테스트 필수.
- 어설픈 구현 금지: 설계 의미론이 1차 출처에서 확정 안 되는 전략은 **그 전략만 DISABLED로 남기고 STOP-보고**(전부 또는 일부 승격 가능 — 억지 5/5 금지).
- evaluator당 테스트: trigger 참/거짓 경계(돌파 재검증·retest 터치·POC 접촉 등 해당 의미론의 경계 케이스) + invalidation 발화/비발화 + side 대칭.

## 안전 제약 (불변)
실거래·mainnet 신설 0 · V2 무손상 · env 토글 금지 · blueprint/detector 로직 무변경(evaluator만 신규) · execute/infra/risk 무접촉 · TODO/pass 금지.

## 완료 조건 (전부 EXIT 0)
```
PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q
PYTHONPYCACHEPREFIX=/tmp/crypto-pycache python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths \
  00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra
```
+ 승격된 전략이 validate_arsenal GREEN + discovery 조립에 포함.

## 경계
AnchorKind 개방화·TrendlineGeometry 이동·F5 다분기 규약(별도) · S10 로스터 24 하베스트 · 배선 계약(provenance·registry 실소비 — 배선 슬라이스) · V2 트리.
