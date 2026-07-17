---
type: session-result
status: active
updated: 2026-07-18
component: 03_strategy, 04_scenario
tags: [crypto, flow_v3, stage2, slice18, H2a, RF1, band-fade, harvest]
---

# 세션 결과 — Stage 2 슬라이스 18: H2a RF1_band_fade_scalp (로스터 10 ACTIVE)

> 브리프 = `pipeline/tasks/2026-07-18_H2a_RF1_band_fade.md` · 근거 = H2 gap 정정(슬라이스17 1da3341: RF1만 gap ∅ TRUE)
> **역할 배분 v2 첫 완주 슬라이스**: 구현=opus coder · 자체검수=opus quant-reviewer · 독립검수=grok · 지휘/판정=Fable.

## [수정 내용]
- `weapons/RF1_band_fade_scalp/`: 2 subtype 독립 detector(KeltnerRSI band re-entry[EMA20±2×ATR14·RSI50-cross] + VWAP±2σ reversion[ADX<20·σ-floor 0.15%·climax 2×·legacy 반전패턴]) + band-fade blueprint(mean 우선→nearest LevelBook fallback→fail-closed) + evaluators + ACTIVE manifest. BOTH sides·closed-bar·L4 prior-window 규율.
- organ 추가(`pattern_primitives.py`): `wilder_rsi`(L4 byte-parity)·`vwap_sigma_band`·`directional_reversal_pattern`(legacy reversal_candle.py 8패턴 이식 — hammer/pin/engulfing/star 양방향).
- coder load-bearing 판정 3건 승인: 단일-leg 기하(브리프 발화조건 우선)·mean→구조 fallback(Keltner mean 여지 희박 실측)·동시발화 fail-closed.

## [검수] 2렌즈(quant=opus + grok 독립) — **S0=0 · lookahead 없음(prior-window 삼중 확인) · 수식 parity EXACT(RSI/EMA/ATR/VWAP-σ 손계산) · L4 회귀 없음 · 4방향 부호 정확**
| 판정 | 내용 | 조치 |
|---|---|---|
| 봉합(grok S1) | VWAP 반전캔들이 legacy 패턴집합 왜곡(hammer 누락·단순 색봉 과다발화) | legacy 8패턴 organ 이식 — parity 테스트 잠금(bear-색 hammer fire·inside 비-veto·단순 색봉 non-fire) |
| 봉합(grok S2) | VWAP short 경계 `>` vs legacy `≥` | `≥` 일치 + excursion 가드 제거(경계 fire 수학 보장) |
| 봉합(quant S2) | M5 죽은 분기(producer 0·요구선언 없는 소비 latent) | 제거 — 재도입=producer+CandleRequirement 세트로만 |
| 렌즈 갈림 판정 | 동시발화 REJECT: grok S1(신호낭비) vs quant S3(기하상 거의 상호배타·드문 안전낭비) | **quant 채택** — AnchorKind 분리는 과설계, BindingTelemetry로 페이퍼 실측 후 재판정 |
| 유지 판정 | 윈도우 정책 prior(trigger-제외) = legacy(trigger 포함)와 발화집합 다름 | anti-lookahead 보수 방향 — 유지, 페이퍼 실측이 판정 |
| 이관 | RR 바닥 부재 = 04 G2 공유 open item(downstream cost_edge 게이트 존재 — 배선 확인 필요) | **G2 gross-RR 바닥 슬라이스**(전 blueprint 공유) |
| 정정 | coder "DEFER" 라벨 → 실효는 REJECT(defer=False) | 기록 정정 |

## [검증] tests/auto_trade **707 passed** EXIT=0(슬라이스 전 685) · compileall OK · safety PASS · **10 ACTIVE**(L2만 DISABLED).
## [이관] G2 RR 바닥(04 공유) · migration_manifest RF1 상태 reconcile · L4→organ RSI 리팩터 · blueprint M5 tolerance 정리.
