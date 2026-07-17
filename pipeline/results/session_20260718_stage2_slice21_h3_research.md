---
type: session_result
date: 2026-07-18
slice: stage2-21 (H3 조사·분할 판정)
component: 03_strategy
tags: [crypto, flow_v3, stage2, H3, research, A5, A6, BM2, BM3, BM7]
---

# Stage 2 슬라이스 21 사전 조사 — H3 MTF 모멘텀 5전략 legacy 실측 + 분할 판정

## [원인]
plan §S10-4의 "H3 gap ∅" 주장을 researcher(opus)가 실측 반증 — A5만 깨끗, 나머지는 organ/TF/가치 갭 존재(H2 "gap ∅" 반증과 동일 패턴).

## [실측 요지] (전체 file:line 표 = researcher 산출, 태스크 로그 보존)
| 전략 | legacy 엔진 | field | organ 갭 | TF 갭 | sides |
|---|---|---|---|---|---|
| A5_htf_day_pullback | `multi_tf/day_15m_signal.py` (1h EMA20/50 bias + 15m EMA20 pullback + prev.high/low 돌파) | ∅ | 없음(EMA·ATR ✓) | 없음(M15/H1) | BOTH |
| BM2_vol_contraction | `volatility_contraction.py` (BB20 2σ width 스퀴즈 0.55×avg20 + 밴드 돌파 + 1h EMA 정렬 + RSI 78/22 + vol 1.5×avg20) | ∅ | **BB width/스퀴즈 organ 신설**(L4 로컬 _bollinger는 단일시점) | 없음 | BOTH |
| BM3_day5m_transition | `multi_tf/day_5m_signal.py` (SuperTrend 10/3.0 flip + HTF 정렬 + chop 게이트 + vol 1.2×prev10) | ∅ | **SuperTrend organ 부재** | **M5 최초 선언**+producer 확인(15m silent fallback 금지) | BOTH |
| A6_breakdown_short | `breakdown_signal.py` (funding 게이트+1h/4h/1d 다중 TF+데드캣+RSI+orderly) | funding_rate(RF4 선례 有) | analyze_volume·short_setup_quality·find_divergence 3종 | **H4·D1 최초 선언** | SHORT |
| BM7_1m_momentum | `scalp_1m_signal.py`+`scalp_1m_alma_signal.py` | ∅ | Stoch·ALMA 부재 | M1 최초 | BOTH |

## [lead 판정]
1. **H3 분할**: H3a=A5+BM2(슬라이스 21 구현) → H3b=BM3 → H3c=A6(별도 설계 패스 — funding 게이트 독트린 역방향 `breakdown_signal.py:56-59` 복제/교정 판정 포함).
2. **BM7 이식 보류**: 두 엔진 모두 V2 라이브 페이퍼 **실측** −EV(−2.19R/−1.12R)·"수리불가" 주석·default OFF cull(2026-07-13). 실측 기반 kill = "오프라인으로 죽이지마" 도리의 예외. 알고리즘 보완 근거 없이 V3 이식은 도리("업그레이드=확인된 문제+근거") 위반. **대표님 확인 사안으로 보고**(로스터 목록에 남은 근거 재확인).
3. **거래량 baseline 이원화 방지**: legacy prev-N mean(현재봉 제외, `_common.py:55-65`) vs V3 `median_volume`(median·전체창) — 신규 무기는 legacy 수식을 organ으로 추가하되 기존 소비자 무변경(구현 브리프에 명시).
4. V3 EMA fail-closed(len<period raise)는 legacy 시드-degraded보다 우월 — parity 백테 시 수치 차이 원인으로만 기록.

## [남은 위험 요소]
- H3b M5·H3c H4/D1·(보류) M1 = manifest 최초 선언 시 producer 공급이 Stage 3 배선에서 확정되어야 함(현 선언 실측 = M3/M15/H1만).
- A6 orderly 게이트(approach_character)·threshold_resolver YAML 의존은 V3 재표현 필요.
