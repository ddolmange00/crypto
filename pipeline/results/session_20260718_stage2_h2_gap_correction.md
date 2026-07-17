---
type: session-result
status: active
updated: 2026-07-18
component: 03_strategy, 01_observe
tags: [crypto, flow_v3, stage2, S10, H2, harvest, gap-correction, researcher]
---

# 세션 결과 — S10-H2 필드-fade 하베스트 gap 정정 (researcher 실측)

> 구현=Claude·검수=grok 전환 후 첫 조사(researcher read-only). plan §S10 item 3의 "gap ∅" 주장 검증.

## [핵심 발견] plan "H2 gap ∅"는 split-9 O7 의미에서만 참 · 운영 의미로는 거짓
- V3 observe에 **funding/LSR/taker 코어필드 생산자(O2 REST→Observed 필드) 미구축**(`01_observe/plan.md` O2=[~], observe/ 트리에 funding|long_short|taker grep 0건). `SymbolSnapshot.fields`는 generic `Mapping[str,Observed]`이고 현재 생산·소비되는 유일 필드키 = `"mark"`.
- `StrategyFieldRequirement` typed 계약은 존재하나(`strategy/spec.py:30-48`) **전 무기 field_requirements=() — 소비 무선례**(RF4/RF6/RF3가 첫 사례가 됨, 미검증 `requirements.py` 경로).

## [전략별 gap 판정 (migration_manifest:249-254 legacy 매핑)]
| V3 전략 | legacy engine | gap | 판정 |
|---|---|---|---|
| RF1_band_fade_scalp | KeltnerRSI+VWAPBandReversion | **∅ TRUE** | 순수 캔들 — **지금 구현(H2a)** |
| RF4_funding_fade_scalp | FundingContrarian | narrow | 의미론 READY·O2 funding 생산자 선행(H2b) |
| RF6_lsr_flat_funding_scalp | LongShortRatioFlatFunding | narrow | READY·O2 LSR+funding 선행(H2b) |
| RF3_crowd_fade_scalp | CrowdFade | **NOT ∅** | ①topLongShortPositionRatio allowlist 부재 ②stateful rolling-z baseline observe causal-fact 결정(lookahead 보존=S1) ③LSR/taker 생산자(H2c) |

## [조치] plan §S10 item 3 정정 — H2 → H2a(RF1 지금)/H2b(RF4·RF6 = O2 선행)/H2c(RF3 = 3전제). 
## [공통 primitive 판정] "z-score/band-reversion primitive" V3 부재 → **신규 shared organ 필요**(L4가 _bollinger/_wilder_rsi/_wilder_atr 로컬 중복 재구현 중 — H2a에서 organ 추출로 흡수). RF1 두 엔진 = 순수 캔들(VWAP도 compute_vwap(candles) rolling — 세션 앵커 불필요, 실측 확인).

## [다음] RF1(H2a) 직접 구현: shared band/RSI/VWAP-σ organ + 2 subtype detector(KeltnerRSI·VWAP-band) 무기, BOTH sides, closed-bar. 그 후 H2b는 O2 생산자 슬라이스 선행.
