---
type: session-result
status: active
updated: 2026-07-18
component: 09_learn, 05_entry, 06_risk
tags: [crypto, flow_v3, stage2, slice13, E5c, cellkey, calibration, graduation]
---

# 세션 결과 — Stage 2 슬라이스 13: E5c CellKey 권위 + CalibrationStore 졸업 생산자

> 설계 SSOT = `01_flow_V3/09_learn/plan.md` §L4b + §E5c 구현 판정 4건(lead: CellKey 4축 PK·shrinkage 표준형+보수 다이얼·execution_order_facts PIT 확장·BindingTelemetry 최소 스키마)
> 의미: R4 티어가 신뢰하는 **졸업 생산자(S0 표면)** — learning-loop 최중검수 적용.

## [수정 내용]
- `learn/calibration.py`+`effective_n.py`: durable CalibrationStore — 셀별 PIT net-R 누적(이중 as_of 필터), shrunk=prior+(raw−prior)·n_eff/(n_eff+k)(k=150 research 하단), LCB(z=1.645 다이얼·SE는 n_eff로 인플레=보수), per-cell 졸업(n_eff≥20 AND shrunk_lcb>0 AND 단조 검증 proof — arm 시각 exclusive, 전역 전파 없음), 새 fill=DEMOTED 강등(fail-closed flicker).
- `execution_order_facts` 확장: strategy/regime/style **prepare 시점 사실 고정**(PIT — 사후 재계산 금지) + `read_shadow_fills(as_of)` + BindingTelemetry(승인=exactly-once·deny=사건별).
- CellKey(strategy×regime×side×style) 위조 봉합: intent↔edge 동등성 deny — R4 검수의 style 자기선언 latent 종결.

## [검수] learning-loop 최중 2렌즈(quant 재계산 + grok) — **S0=0 · lookahead 삼중 독립 게이트 확인(lookup/refresh/transition 각각 재계산 reject) · per-cell 격리 유지 · shrinkage/LCB 보수 방향 · 위조 경로 없음**
lead 보완 5건 즉시 적용: ①whole-file byte digest→선언 model_version(주석 편집이 store 벽돌내던 latent) ②비-cap ApprovalConflict deny 영속 기록(구조확정 5 구멍) ③과청산(exit>entry) 셀 유입 차단 ④CellKey regime/style casefold(셀 분열 방지) ⑤z 다이얼 주석.
판정 기록: **demoted(입증 −EV) 셀의 base_r 지속 = 의도**(feedback_run_on_paper — 끄는 건 S0/크래시만) · arm flicker↔refresh cadence = 배선 계약 · funding=명시 0(시뮬 배선 시) · malformed fill batch-abort→quarantine(robustness defer) · n_eff cluster 독립성 = AcceptanceSpec 검증 축.
★운영 배선 미완(refresh↔proof 호출자 0 — 졸업은 배선 전까지 INERT): 배선 슬라이스에서 REFUTE 재실행 필수.

## [검증] tests/auto_trade **634 passed** EXIT=0(슬라이스 전 614) · compileall OK · safety PASS.
