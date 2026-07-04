---
type: design
status: active
updated: 2026-07-04
component: observe_market
tags: [crypto, observe, market, regime, macro, phase, soft-prior, restructure]
---

# 01_observe_market — 구조도

> 시장·매크로 국면이 지금 무엇인가를 답하는 **순수 관측층**(심볼-무관 상위 맥락). 10-컴포넌트 재편(마스터맵 = `pipeline/tasks/2026-07-04_flow_10component_restructure.md`)의 01번. 이 파일 = 이 컴포넌트의 최종 형태 권위(plan=계획, research=근거).

## 1. 역할 (답하는 유일 질문)
"지금 시장·매크로 국면이 무엇인가?" — **순수 관측만.** 매크로(NDX/SPX/VIX/DXY)·뉴스·이벤트(FOMC)·BTC 앵커·레짐(추세/횡보/변동성)·trend-phase(초입/끝물)를 읽어 **국면 라벨 + 소프트 prior**를 낸다. 방향을 *생성하거나 막지 않는다*(도리#1 — 방향=setup 주도, regime/macro=soft prior). 심볼별 데이터는 하지 않는다(그건 02_observe_symbol).

## 2. 입출력 계약
- 입력: yfinance 지수(NDX/SPX/VIX/DXY/10Y), 뉴스 피드, 이벤트 캘린더(FOMC/FRED/어닝), BTC multi-TF 캔들, 심볼 1d/1h/4h 캔들(레짐·phase 계산용).
- 출력: 국면 라벨(`bull/range/bear`, `accumulation/markup/distribution/markdown/capitulation/bottoming`) + 소프트 prior(macro risk regime, daily_bias verdict, session permission, btc_anchor beta/rho, trend_phase bias∈[-1,1]).
- 생산자→소비자: `macro_regime_provider.get_macro_regime()`(SSOT) → risk/gate soft prior 소비. `daily_bias_report` → 표시·소프트 prior. `trend_phase.classify_trend_phase()` → 05_scenario 승격 routing + 09_manage 사이징. 소비처는 **방향 hard-veto 금지**(도리#1) — size/선별/prior만.

## 3. 결정 기준
- **국면 라벨 = 소프트 prior, 방향 veto 아님**(도리#1 불변식 — regime.py dead 방향-veto 프로퍼티는 F-clean 제거됨).
- 레짐: `regime_classifier.classify_trend_range`(ADX+Hurst+VR+ER 4축) → trend/range verdict + allow/block/neutral.
- trend-phase: `High ADX + Low Hurst = 추세소진` 시그니처로 초입(ADX↑Hurst↑) vs 끝물(ADX↑Hurst↓) 구분(신규 계산 0, 기존 dict read 합성).
- macro: `macro_regime_provider` 단일 SSOT(scanner/signal 직접 compute_macro_bias 금지).
- 이벤트: FOMC/CPI 하드코딩 + FRED — Tradeability HARD 게이트(stand_down 창).

## 4. 하위 모듈 (최종 형태)
- 매크로 국면 — macro_regime_provider(SSOT) · macro_bias · us_market_client
- 이벤트 게이트 — event_calendar · session_risk_schedule
- 레짐 분류 — regime_classifier · regime(bull/range/bear) · regime_cell · regime_policy
- trend-phase 합성 — trend_phase(초입/끝물 국면 state)
- BTC 앵커 — btc_multitf_state(alt Score G6 소프트 prior)
- 종합 바이어스 — daily_bias_report(LONG/SHORT_FAVORED/NEUTRAL/STAND_DOWN)
- 뉴스·유니버스 — news_feed · universe_builder(24h vol + extreme funding 필터)

## 5. 현재 구현 파일 매핑 (조사 근거 = engine 40 귀속, 중추 12개)
| 파일 | 역할 | 태그 |
|---|---|---|
| `engine/macro_regime_provider.py` | macro risk regime 산출/캐시 SSOT (IMP-362) | |
| `engine/macro_bias.py` | 매크로 바이어스 계산 (yfinance 통합) | |
| `engine/event_calendar.py` | FOMC/CPI + Finnhub 어닝 이벤트 게이트 | |
| `engine/observe/regime/regime_classifier.py` | ADX+Hurst+VR+ER 4축 trend-range + allow/block/neutral | ⚠️ review_priority 인접(risk/gate 소비) |
| `engine/observe/regime/regime.py` | bull/range/bear RegimeReport (표시 reasons 전용) | |
| `engine/observe/regime/regime_cell.py` | 1h up_chop/down_trend 학습 셀 라벨 | |
| `engine/observe/regime/regime_policy.py` | on/neutral/off grade 임계 parity | |
| `engine/observe/regime/trend_phase.py` | 연속 TrendPhase state (초입/끝물 소진 탐지) | [소비 걸침 05_scenario·09_manage] |
| `engine/observe/analysis/daily_bias_report.py` | LONG/SHORT_FAVORED/NEUTRAL/STAND_DOWN 종합 | |
| `engine/observe/analysis/session_risk_schedule.py` | KST 세션 ALLOWED/CAUTIOUS/BLOCKED | |
| `engine/observe/analysis/btc_multitf_state.py` | BTC multi-TF 앵커 (계산만, unwired → alt G6 배선 대상) | [걸침 02_observe_symbol 소비] |
| `engine/observe/scanner/us_market_client.py` | yfinance NDX/SPX/VIX/DXY/10Y | [걸침 02 scanner 폴더 거주] |
| `engine/observe/scanner/news_feed.py` | 뉴스 수집 (진입게이트 아님 — 소프트 prior) | [걸침 02 scanner 폴더 거주] |
| `engine/observe/scanner/universe_builder.py` | build_universe(tier) 24h vol + extreme funding 필터 | [걸침 02 scanner 폴더 거주] |

## 6. 개편 방향
- **regime SSOT 단일화**: macro는 `macro_regime_provider` 단일 진입만 소비(scanner/signal 직접 compute 금지). 3개 'regime' 어휘(regime.py bull/range/bear · regime_cell 학습셀 · regime_classifier momentum verdict)는 직교 — 통합 아님, 소비 경로 명확화.
- **폴리마켓 = 매크로 국면에만**: FOMC 확률 등 매크로 이벤트 prior로만 배선(심볼 레벨 진입 신호로 좁히지 말 것 — 마스터맵 §2).
- **BTC 앵커 배선**(MARKET_ANALYSIS_OBSERVE_REDESIGN §6): btc_multitf_state 계산값을 alt Score의 G6 소프트 prior로 배선(현재 unwired, 데이터 이미 있음·비용 무).
- **trend-phase 소진축**: `classify_trend_range` 4축이 trend/range만 내고 exhaustion 미구분 → trend_phase 합성층이 High-ADX+Low-Hurst 소진 명시 탐지(S1 완료, MARKET_PHASE_READING_REDESIGN observe_market 부분).

## 7. 연결
- 상류: 02_observe_symbol (레짐·phase 계산용 심볼 캔들) · 외부 세계(yfinance/뉴스/이벤트)
- 하류: 04_strategy(국면→전략 preset routing) · 05_scenario(phase→setup 승격) · 08_risk(macro regime soft prior) · 09_manage(trend_phase 사이징)
- **latent_coupling 주의(PRINCIPLES §3-J)**: ①`btc_multitf_state.py`가 `observe/analysis/`에 거주하나 산출(BTC 앵커)은 매크로 국면 → 배선 시 02_observe_symbol의 per-symbol 소비와 소유 경계 명시(계산=market, 심볼별 β 적용=symbol). ②`us_market_client/news_feed/universe_builder`가 물리적으로 `observe/scanner/`(02 폴더)에 거주 → 소유=01_observe_market, 거주=02. 미래 파일 이동 시 import 경로 파장. ③regime_classifier가 risk/gate에 소비되므로(review_priority) 소프트 prior→hard-veto 재도입은 도리#1 회귀 = S0 함정, 문서로 봉쇄.
