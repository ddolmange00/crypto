# IMP-091 롱-숏 score normalization — Owner 결정 Brief (2026-06-07)

> 주인님 Phase2 보류("regime별 데이터 수집") → 데이터 확보 완료. behavioral 진입변경이라 owner
> 재결정용. 결론: **"무작정 숏 더 켜기"는 X, "score 정확성 교정 + regime-gate(숏을 risk-OFF 위주)"는 데이터로 정당.**

## 1. 문제 (코드-레벨 근본)
`engine/observe/analysis/confluence.py` score 가 **구조적 롱-편향**: line 172/246/339 `score는 롱 기준`.
숏 엔진(`breakdown_signal.py:145`)이 그 롱-편향 score 를 base 로 쓰고 `analysis.score ≥ 60` 요구 →
**숏이 롱 점수 바를 넘어야 발화.** = 현 long-bias(IMP-110: Day15m 75% 롱)의 코드 원인.

## 2. 데이터 (lookahead-clean, commit 69c65b4 보정 후)
`backtest.py --dynamic-regime` per-regime×side (SHORT_CHAMPION BTC 1h 5yr):
| regime | side | n | PF | meanR | 판정 |
|---|---|---|---|---|---|
| **risk-OFF**(약세) | **short** | 36 | **2.16** | +0.477 | **강한 edge** |
| risk-ON(강세) | short | 462 | 0.78→0.86 | −0.105 | 손실 |
| risk-ON | long | 134 | 1.40 | +0.226 | edge |
| neutral | short | 122 | 1.02 | +0.031 | ~breakeven |

→ **숏은 regime-conditional: risk-OFF 강함 / risk-ON 손실.** 현 long-bias 는 5yr 가 risk-ON(상승)
지배라 숏이 **올바르게 억제**된 결과(part earned). "숏=나쁨" 단순대응은 틀림.

## 3. IMP-091 의 두 얼굴 — (a)만 유효
- (a) **score 정확성 교정**: confluence.score 를 방향대칭(long/short 각 산출). conviction/sizing
  왜곡(방향무관 결함) 제거. **유효 — 데이터 무관 correctness.**
- (b) "숏 더 발화": 데이터가 의심(risk-ON 숏 손실). 단독 적용 시 −EV 위험.
→ **권장 = (a) + regime-gate**: 정확한 양방향 score 를 산출하되, **숏 발화는 regime_engine_gate
(AB-0031, 이미 observe)가 risk-ON 에서 억제**하게 맡김. 즉 "숏을 risk-OFF 위주로" 데이터가 결정.

## 4. 구현안 (owner 승인 시)
- **변경**: confluence.py score 를 side 별 산출(`score_long`/`score_short`). breakdown 등 숏 엔진이
  `score_short` 소비. **롤백 플래그** `CRYPTO_SCORE_NORMALIZE_ENABLED`(observe→enforce).
- **격리**: 이 변경만(IMP-090-B SHORT_CHAMPION 배선과 **동시 금지** — 둘 다 숏 행동 → 귀속 불가).
  observe 로 켜서 숏 발화율·long/short 균형 변화 관측 후 enforce.
- **codex_required**(signal/quant): /codex-quant(score 공식 대칭성) + /codex-safety. S0/S1=0 게이트.
- **검증**: pytest 회귀 0. 백테(lookahead-clean) long/short × regime PF 재측정. paper observe 로
  regime_engine_gate 가 risk-ON 숏을 실제 억제하는지 확인.
- **위험**: score 대칭화가 롱 발화도 바꿀 수 있음(롱 score 도 재산출) → 롱 회귀 관측 필수.

## 5. 결정 요청
**option A (권장)**: IMP-091 (a)+regime-gate observe 로 진행 — score 정확성 교정 + 숏은 regime 이 결정.
**option B**: 보류 유지 — 추가 라이브 regime cohort(체결 누적) 후 재검토.
**option C**: 롱 강화로 피벗 — risk-ON 에서 edge 있는 롱 측 품질/사이징 개선 우선.

> 관련: [IDEA_AUDIT_IMPL_PLAN](IDEA_AUDIT_IMPL_PLAN_2026-06-07.md) Phase2 · [feedback_short_edge_unproven] 메모리.
