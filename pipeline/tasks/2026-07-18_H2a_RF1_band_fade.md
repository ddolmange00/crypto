---
type: task
status: active
updated: 2026-07-18
component: 03_strategy, 04_scenario
tags: [crypto, flow_v3, stage2, S10, H2a, RF1, harvest, dispatch-brief]
---

# 슬라이스 브리프 — H2a: RF1_band_fade_scalp (순수 캔들 band-fade)

> 근거 = `pipeline/results/session_20260718_stage2_h2_gap_correction.md`(researcher 실측: RF1 gap ∅ TRUE, 순수 캔들). 설계 = plan §S10 item 3 정정.
> **템플릿 = `weapons/L4_scalp3m_mr_scalp/`** — band mean-reversion 무기. anchor kind·콜로케이션·detector 구조를 그대로 미러(신규 AnchorKind 금지 — L4의 BOLLINGER_ENVELOPE·REJECTION_BODY·PRIOR_STOP 재사용).

## 목표
`weapons/RF1_band_fade_scalp/`(manifest/detectors/blueprint/evaluators) 신설 — 2 subtype 독립 detector(H1 판정5 패턴), BOTH sides, closed-bar, style=scalp. 공통 band/RSI/VWAP-σ 수학은 shared organ으로 추출(무기 밖 — `strategy/pattern_primitives.py` 또는 새 organ 모듈; L4가 로컬 재구현한 _bollinger/_wilder_rsi를 organ으로 흡수하면 이상적이나 L4 거동 변경은 금지 → organ에 신규 추가만, L4 후속 리팩터는 이관 노트).

## 0-A 선행 검증 (구현 전 필수)
1. V3 `SymbolSnapshot`에 **5m 캔들** 존재 여부 확인(observe/models.py). 없으면 KeltnerRSI detector는 15m만(legacy도 5m→15m fallback이라 무손실).
2. `wilder_atr`/`wilder_adx`(pattern_primitives.py:223,242)·`ema`(primitives.py:83) 재사용 가능 확인. RSI는 organ에 없음 → L4 `_wilder_rsi`(detectors.py:46) 수식을 organ으로 추출(byte-parity).

## Detector 1 — KeltnerRSI band re-entry (`trade/strategy/engines/keltner_rsi_signal.py:109-186` 실코드 근거)
- 캔들: 5m 우선→15m fallback. min_bars = max(20,14,14)+5 = 25.
- Keltner(period=20 EMA, atr_period=14, multiplier=2.0). RSI(14).
- **long**: prev_close < kc.lower ∧ curr_close ≥ kc.lower ∧ rsi_prev ≤ 50 ∧ rsi_curr > 50 ∧ rsi_curr < 70.
- **short**: prev_close > kc.upper ∧ curr_close ≤ kc.upper ∧ rsi_prev ≥ 50 ∧ rsi_curr < 50 ∧ rsi_curr > 30.
- 모든 값 확정봉(마지막 완성 캔들이 curr) — lookahead 금지.

## Detector 2 — VWAP ±2σ band reversion (`trade/strategy/engines/vwap_band_reversion_signal.py:78-152` 실코드 근거)
- 캔들: 15m, min 30. **range 게이트 ADX(14) < 20**. non-panic(vol_state≠panic — V3 regime에서 유도, 없으면 이 게이트는 MarketConditionSet 기반으로 매핑하거나 생략+STOP보고).
- rolling VWAP(candles) ± 2σ. **σ-floor: band_half ≥ 0.0015×vwap**(0.15%). 
- **climax volume**: last_vol ≥ 2.0 × 20-bar avg volume.
- **directional reversal candle**(doji/inside 제외) 방향 확인.
- below_2σ ∧ reversal(long) → **long** / above_2σ ∧ reversal(short) → **short**.

## Blueprint (04 — SL/TP 소유, L4 미러)
- entry = band re-entry 레벨(Keltner: 재진입 종가 밴드 / VWAP: ±2σ 레벨) micro-anchor.
- invalidation = 밴드 너머 버퍼(Keltner: ATR14×1.0 / VWAP: ±2σ ± 0.5×ATR14) — PRIOR_STOP anchor.
- target = mean 우선(Keltner mid / VWAP), 그 다음 nearest LevelBook 구조. RR 바닥·geometry fail-closed(04 계약).
- trigger(E-TC): scalp — blueprint가 timeframe/patience 소유(detector TF 계승, retest-limit 기본). not_before = detection watermark 계승(L3/B-S 대칭).

## 로스터
`strategy/spec.py` 로스터에 RF1_band_fade_scalp ACTIVE 추가(full chain validate_arsenal 통과 시). detector→blueprint→evaluators 완비 못 하면 DISABLED+사유.

## TDD (RED→GREEN)
subtype별 fire/no-fire 경계(밴드 재진입·RSI 50-cross·σ-floor·climax vol·reversal candle) + long/short 대칭 + blueprint geometry 유효/무효 + evaluator trigger/invalidation + validate_arsenal에 신규 무기 discovered·GREEN.

## 안전 제약
실거래·mainnet·env 토글·kill 신설 0 · execute/infra store·risk engine 판정·trade/·bot_app/ 무접촉 · L4 기존 거동 무변경(organ 추가만) · TODO/pass 금지.

## 완료 (전부 EXIT 0)
```
PYTHONPATH=00_auto_trade/src python3 -m pytest tests/auto_trade -q
PYTHONPYCACHEPREFIX=/tmp/crypto-pycache python3 -m compileall -q 00_auto_trade/src/auto_trade
python3 scripts/diagnostics/safety_invariant_check.py --paths 00_auto_trade/src/auto_trade/risk 00_auto_trade/src/auto_trade/execute 00_auto_trade/src/auto_trade/infra
```

## 0-A STOP
5m 캔들 부재·vol_state 매핑 불가·organ 추출이 L4 거동을 바꿔야만 가능 등 미정의 계약 발견 시 file:line STOP.
