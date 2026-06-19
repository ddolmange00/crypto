---
type: reference
title: "차트분석 (기술적 지표·캔들·패턴인식) — GitHub 자료 수집"
topic: chart_analysis
collection: github-2026-06-14
updated: 2026-06-14
source: "GitHub WebSearch+WebFetch 수집·검증 (Claude 워크플로)"
tags: [research/github, topic/chart_analysis]
---

# 차트분석 (기술적 지표·캔들·패턴인식) — GitHub 핫 자료

> **요약**: 우리는 차트패턴(H&S/삼각/wedge/cup/double/breakout)·피보·key_levels·confluence_zone·12종 캔들패턴·BB/RSI/MACD/SAR/Stoch/ADX/Keltner 지표를 이미 순수 Python으로 폭넓게 보유한다(`engine/decide/signal/chart_patterns/*`, `engine/observe/analysis/*`). 그래서 대부분 라이브러리는 '신규 기능'이 아니라 우리 구현의 정확성 검증 oracle(TA-Lib·pandas-ta-classic·bukosabino/ta)로 훔칠 가치가 있다. 진짜 새 아이디어 3가지: (1) PIP·directional-change 기반 swing/패턴 정의(neurotrader)로 우리 fractal pivot의 lookahead·휩쏘 한계 보완, (2) talipp의 증분(O(1)) 지표로 다심볼·다TF batch 재계산 비용 절감, (3) 가격 디노이징(Savitzky-Golay/Kalman/wavelet, white07S/PatternPy 벤치)으로 크립토 15m/1h 노이즈에서 가짜 패턴 검출 감소.

## ⭐ 먼저 볼 것
- **neurotrader888/TechnicalAnalysisAutomation** — PIP·directional-change·rolling-window H&S 기법이 우리 fractal pivot swing 정의의 lookahead 안전성·휩쏘 한계를 직접 보완하는 1순위 레퍼런스(BTCUSDT 샘플로 즉시 대조 가능).
- **nardew/talipp** — 우리에게 부재한 O(1) 증분 지표 모델. 다심볼·다TF(1m~4h) batch 재계산 비용 절감의 유일한 진짜 새 가치.
- **TA-Lib/ta-lib-python** — 61 CDL 캔들패턴·150+ 지표를 가진 산업 표준. 직접 의존 추가가 아니라 우리 순수 Python 구현의 parity 검증 oracle로 활용.

## 📦 자료 목록

### 1. [neurotrader888/TechnicalAnalysisAutomation](https://github.com/neurotrader888/TechnicalAnalysisAutomation) — ~560 ✅
- **분류**: strategy-collection
- **한줄**: 규칙 기반(quantitative) 차트 패턴 자동검출 교육 레포 — PIP, rolling-window 헤드앤숄더, 트렌드라인 자동화, harmonic, directional change를 BTCUSDT 데이터로 구현.
- **핵심 기법**: Perceptually Important Points(PIP) 기반 패턴 추출, Rolling-window Head&Shoulders 검출(미래누설 없는 인덱싱), 트렌드라인 자동 피팅(상·하단 동시 최적화), Directional Change(임계 기반 swing 분할), Harmonic patterns / Fibonacci retracement ratio, Flags & Pennants, multi-point S/R 검출
- **우리 프로젝트**: **부분보유** → `engine/decide/signal/chart_patterns/head_shoulders.py, engine/observe/analysis/indicators.py(find_swing_highs/lows), engine/observe/analysis/fibonacci.py`
  - H&S·트렌드라인(triangle.py 최소제곱)·피보는 보유하나 swing 정의가 fractal pivot(find_swing_highs 양쪽 3봉 비교)뿐 — PIP·directional-change·harmonic은 grep 0건. 새 swing 정의 차용 가치. · 우리 봇 chart_patterns·analysis 검출 로직을 강화할 직접 레퍼런스. 특히 PIP·directional-change·rolling-window 기법은 우리가 쓰는 pivot/fractal 방식 대비 lookahead 안전성(0-A/lookahead 게이트)과 swing 정의를 개선할 수 있음. BTCUSDT 샘플 데이터로 바로 대조 가능.

### 2. [TA-Lib/ta-lib-python](https://github.com/TA-Lib/ta-lib-python) — ~12k ✅
- **분류**: indicator-lib
- **한줄**: 산업 표준 TA 라이브러리(C코어 Cython 바인딩). 150+ 지표 + 61개 캔들스틱 패턴(CDL 함수), Function/Abstract/Streaming API.
- **핵심 기법**: 61개 CDL 캔들패턴(CDLENGULFING/CDLHAMMER/CDLDOJI 등) 정수 강도 반환, 150+ 지표: overlap/momentum/volume/volatility/cycle, Streaming API(최신값만 증분 계산), numpy/pandas/polars Series 입력 지원, Hilbert Transform 사이클 지표
- **우리 프로젝트**: **부분보유** → `engine/observe/analysis/reversal_candle.py(12종), engine/observe/analysis/indicators.py`
  - 우리 reversal_candle.py는 해머/도지/엔걸핑/스타 등 12종만 보유, 61 CDL 대비 부분. grep talib=코드 0건(PHASE_STATUS.md 문서만) → parity oracle로 차용 가치(직접 의존 추가 아님). · 우리 캔들/지표 계산 정확성 oracle로 활용 가능. 직접 의존 추가보다는, 우리 순수 Python 구현값을 TA-Lib와 수치 대조(parity test)해 캔들패턴 검출 버그를 잡는 검증축으로 권장. 61 CDL 패턴은 reversal_candle.py 확장 후보.

### 3. [xgboosted/pandas-ta-classic](https://github.com/xgboosted/pandas-ta-classic) — ~360 ✅
- **분류**: indicator-lib
- **한줄**: 중단된 pandas-ta의 활발한 후속 포크. 192 지표 + 62 캔들패턴(252 unique), .ta DataFrame accessor, 2026-05 릴리스.
- **핵심 기법**: cdl_pattern(name='all'|'engulfing') 62개 캔들패턴(전부 순수 Python, TA-Lib 미사용), 34개 핵심지표 TA-Lib 가속 + talib=False 네이티브 폴백, df.ta accessor + chain() 지표 연쇄, TA-Lib을 테스트 oracle로 사용한 수치 parity 검증, rolling 5 minor Python 버전 지원 CI/CD
- **우리 프로젝트**: **부분보유** → `engine/observe/analysis/indicators.py, engine/observe/analysis/technical.py, engine/observe/analysis/ichimoku.py, engine/observe/analysis/vwap.py`
  - ichimoku/vwap/keltner(indicators.py keltner_channel)/donchian 다수 자체 구현 보유. 62 캔들패턴 순수 Python은 우리 12종 대비 확장 후보 + 수식 대조 소스로 가치. · 원조 pandas-ta가 동결된 반면 이건 2026-05까지 유지보수됨(활발). 우리가 직접 구현한 ichimoku/vwap/keltner/donchian 지표를 이 라이브러리와 대조하거나, 신규 지표 추가 시 검증된 공식 소스로 참조. 캔들패턴 62종 순수 Python 구현은 의존성 없이 차용·검증하기 좋음.

### 4. [nardew/talipp](https://github.com/nardew/talipp) — ~530 ✅
- **분류**: indicator-lib
- **한줄**: 증분(incremental/streaming) TA 라이브러리 — 신규 캔들당 O(1) 갱신. 60+ 지표, 지표 체이닝, 2025-09 업데이트.
- **핵심 기법**: O(1) 증분 갱신(append/update-last/remove) — 50k값 200ms vs 배치 6800ms, Indicator chaining(지표의 지표, 변경 자동 전파), EMA/SMA/TEMA/Ichimoku, BB/ATR/Keltner, RSI/MACD/Stoch, OBV/Klinger 60+, update-last로 미확정 캔들 실시간 반영
- **우리 프로젝트**: **적용가능** → `없음`
  - grep incremental/streaming/update-last=지표 라이브러리 0건(weighted_aggregator/vwap.py는 무관 매칭). 우리는 매 스냅샷 candles 전체 batch 재계산 → 다심볼·다TF(1m~4h) 확장 시 O(1) 증분 모델이 진짜 새 가치. · 라이브 봇(bot.py polling, 매 스캔 전 지표 재계산) 성능·정합성에 직접 유용. 현재 우리는 매 스냅샷마다 candles 전체로 지표를 batch 재계산하는데, talipp의 증분 모델은 다심볼·다TF(1m/3m/5m/15m/1h/4h) 확장 시 CPU 절감 + update-last로 미확정 봉 처리 일관성 확보. 채택 전 우리 lookahead 규칙과 update-last 의미 대조 필요.

### 5. [white07S/TradingPatternScanner](https://github.com/white07S/TradingPatternScanner) — ~290 ✅
- **분류**: library
- **한줄**: 디노이징 4종으로 H&S·wedge·triangle·double·channel·S/R 검출(Pandas/Numpy only). 정확도 벤치 포함.
- **핵심 기법**: Wavelet denoising(84.5% acc, 최고)·Savitzky-Golay(78.5%)·Kalman filter(73.5%)·basic rolling window, peak/trough 추출 후 패턴 매칭, Higher-high/Lower-low, channel up/down, 트렌드라인 형성, 순수 vectorized Pandas+Numpy(외부 의존 최소)
- **우리 프로젝트**: **적용가능** → `없음`
  - grep savgol/kalman/wavelet/denois=0건. 우리 chart_patterns는 raw pivot 기반 — 가격 디노이징 전처리(필터별 검출정확도 벤치 포함)는 크립토 15m/1h 휩쏘 가짜패턴 감소 아이디어로 신규. · 우리 chart_patterns 모듈은 raw pivot 기반인데, 이 레포의 가격 디노이징(Savitzky-Golay/Kalman/wavelet) 전처리는 노이즈 많은 크립토 15m/1h에서 가짜 패턴(휩쏘) 검출을 줄이는 아이디어. 각 필터의 패턴별 검출정확도 벤치가 명시돼 어느 전처리를 쓸지 판단 근거가 됨. 단 2023 릴리스(0.0.1)로 최근 활동은 제한적 — 기법 참고용.

### 6. [je-suis-tm/quant-trading](https://github.com/je-suis-tm/quant-trading) — ~10k ✅
- **분류**: strategy-collection
- **한줄**: 문서화 잘 된 퀀트 전략·패턴인식 모음(Python). Heikin-Ashi·MACD·RSI·Bollinger·Parabolic SAR·Awesome Oscillator·Pair Trading 등 시각 프리뷰 포함.
- **핵심 기법**: RSI/Bollinger Bands pattern recognition(임계 돌파 시그널), Heikin-Ashi 캔들 변환, Shooting Star 캔들 패턴, Parabolic SAR, Dual Thrust, London Breakout(opening range), Pair Trading(Engle-Granger 공적분 통계차익), MACD/Awesome Oscillator, Monte Carlo, VIX 계산
- **우리 프로젝트**: **부분보유** → `engine/decide/signal/session_range_breakout_signal.py, engine/decide/signal/breakdown_signal.py, engine/observe/analysis/divergence.py`
  - session breakout·MACD/RSI/BB 시그널은 보유. grep heikin/dual-thrust=0건 → Heikin-Ashi 변환·Dual Thrust는 추가 시그널 아이디어 소스(전략 학습용, 페어트레이딩 공적분은 단일심볼 봇 범위 밖). · 우리 trend_pullback·breakdown·multi_tf 엔진 옆에 둘 추가 시그널 아이디어 소스(특히 Heikin-Ashi 변환·Dual Thrust·session breakout — 우리 session_range_breakout_signal.py와 비교). 학술 출처(공적분 등) 인용과 시각 프리뷰가 있어 전략 설계 학습용으로 가치 높음. docstring은 부실 — 코드 직접 독해 필요.

### 7. [ednunezg/pytrendline](https://github.com/ednunezg/pytrendline) — ~130 ✅
- **분류**: library
- **한줄**: 지지/저항 트렌드라인 자동 검출 라이브러리 — pivot 기반 exhaustive 탐색 + 스코어링 + 중복 클러스터링.
- **핵심 기법**: local max/min(peak/trough) pivot 검출, O(N^3) exhaustive 라인 탐색(min_points·error tolerance·breakout 검증), 스코어링: (캔들레인지/평균오차)×포인트수 지수가중(길이·정확도 보상), slope·last-price 2D 클러스터링으로 중복 트렌드라인 병합, ignore_breakouts·first/last/all-must-be-pivot 등 튜닝 파라미터
- **우리 프로젝트**: **부분보유** → `engine/observe/analysis/key_levels.py, engine/decide/signal/chart_patterns/triangle.py, engine/observe/analysis/confluence_zone_map.py`
  - key_levels(pdh/pwl/swing/round)·triangle 트렌드라인·confluence_zone_map(family-density 클러스터+병합) 보유. 스코어링(길이×정확도)·exhaustive 라인탐색은 우리 best-zone 선택 정교화 후보(O(N^3) 성능 주의). · 우리 engine/observe/analysis/key_levels.py 와 chart_patterns/triangle.py(트렌드라인 기반 삼각수렴)의 S/R·트렌드라인 산출을 정교화할 직접 후보. 특히 스코어링 함수(길이×정확도)와 중복 병합 클러스터링은 우리가 다수 후보선 중 best zone을 고르는 confluence_zone_map.py 로직에 차용 가능. O(N^3)이라 윈도우 길이 제한 필요(성능).

### 8. [keithorange/PatternPy](https://github.com/keithorange/PatternPy) — ~460 ✅
- **분류**: library
- **한줄**: 고속 벡터화 차트패턴 인식 패키지 — H&S·triangle·wedge·double·channel·trendline S/R·HH/LL을 OHLCV DataFrame에 컬럼으로 부착.
- **핵심 기법**: Pandas/Numpy 벡터화 패턴 검출(rolling 윈도우 추정), Head&Shoulders(+inverse), Ascending/Descending Triangle, Wedge, Multiple Tops&Bottoms, Channel Up/Down, Double Top/Bottom, Higher-High/Lower-Low 구조 라벨링, 결과를 입력 df에 패턴명/NaN 컬럼으로 append
- **우리 프로젝트**: **이미보유** → `engine/decide/signal/chart_patterns/{head_shoulders,triangle,wedge_cup,double_pattern,breakout_patterns}.py`
  - H&S/triangle/wedge/double/channel/HH-LL 패턴 세트가 우리 chart_patterns/ 7파일과 1:1 대응. 교차검증(같은 데이터 디버그)엔 유용하나 신규 기능은 없음. · 우리 chart_patterns 패키지와 1:1 대응하는 패턴 세트라 검출 결과 교차검증(같은 데이터에 둘 다 돌려 불일치 패턴 디버그)에 유용. 벡터화 컬럼-부착 API는 우리 _build_decision_context 에서 패턴 라벨을 진입 ctx에 싣는 방식과 유사 — 통합 패턴. 단 알고리즘 세부·튜닝 임계가 README에 미공개라 코드 직접 독해 필요(0-A: 임계 추정 금지).

### 9. [wilsonfreitas/awesome-quant](https://github.com/wilsonfreitas/awesome-quant) — ~27k ✅
- **분류**: awesome-list
- **한줄**: 퀀트 금융 라이브러리·리소스 대표 큐레이션 리스트(다언어). TA 섹션에 finta/Tulipy/talipp/TA-Lib/ta/bta-lib/TuneTA 등 정리.
- **핵심 기법**: Technical Indicators 섹션: pandas_talib·finta·Tulipy·talipp·streaming_indicators·TA-Lib·ta·bta-lib·TuneTA, TuneTA: distance correlation로 타깃(익일수익률 등) 대비 지표 자동최적화, talipp/streaming_indicators: 스트리밍 증분 계산, mplfinance: 금융 차트 시각화
- **우리 프로젝트**: **검토필요** → `engine/decide/signal/engine_params_store.py, engine/infra/backtest/param_optimizer.py, engine/decide/signal/self_evolution(self_evolution 계열)`
  - 인덱스 리스트 자체는 무관하나, 링크된 TuneTA(distance-correlation 지표 최적화)는 우리 param_optimizer.py(grid+walk-forward holdout)·engine_params_store와 철학 인접 — lookahead/백테↔테스트넷 분리 주의해 참고 후보로 검토 가치. · 신규 지표·검증 도구를 찾을 때 1차 인덱스로 활용. 특히 TuneTA(지표 파라미터를 타깃수익률 distance-correlation로 최적화)는 우리 engine_params_store.py·self_evolution 파라미터 튜닝과 철학이 맞음 — 단 백테↔테스트넷 분리 규율과 lookahead 주의해 참고만. 26.8k stars로 신뢰도 높은 진입점.

### 10. [bukosabino/ta](https://github.com/bukosabino/ta) — ~5k ✅
- **분류**: indicator-lib
- **한줄**: 순수 Pandas/Numpy(무 TA-Lib) TA 라이브러리. 43개 지표 5카테고리, feature engineering 친화.
- **핵심 기법**: Trend 15종(MACD/ADX/Ichimoku/SMA·EMA·WMA), Momentum 11종(RSI/Stoch/Williams%R), Volume 9종(MFI/OBV/Chaikin Money Flow), Volatility 5종(BB/ATR/Keltner), Daily/Cumulative Return feature, 무 TA-Lib 설치 의존(순수 Python, ML 피처용)
- **우리 프로젝트**: **부분보유** → `engine/observe/analysis/indicators.py, engine/observe/analysis/technical.py, engine/observe/analysis/volume_analysis.py, engine/observe/analysis/vwap.py`
  - MFI/OBV/CMF/Keltner/ATR/ADX 등 자체 순수 Python 구현 보유(TA-Lib 무의존=우리 환경과 동일 철학). 검증된 공식 대조로 부호·윈도우 오류 잡는 parity 소스로 가치. · TA-Lib 설치(C빌드) 없이 순수 Python으로 돌아가는 게 우리 환경(테스트·CI 단순)과 맞음. 우리가 직접 구현한 MFI/Chaikin Money Flow/Keltner 등을 이 검증된 공식과 대조해 부호·윈도우 오류를 잡는 데 유용. ML 피처 엔지니어링 지향이라 향후 conviction/eligibility 학습 피처 확장 시 참고.

## 🔗 우리 프로젝트(CRYPTO_PROJECT) 매핑

| # | 자료 | 판정 | 우리 모듈 | 근거 |
|---|---|---|---|---|
| 1 | neurotrader888/TechnicalAnalysisAutomation | 부분보유 | `engine/decide/signal/chart_patterns/head_shoulders.py, engine/observe/analysis/indicators.py(find_swing_highs/lows), engine/observe/analysis/fibonacci.py` | H&S·트렌드라인(triangle.py 최소제곱)·피보는 보유하나 swing 정의가 fractal pivot(find_swing_highs 양쪽 3봉 비교)뿐 — PIP·directional-change·harmonic은 grep 0건. 새 swing 정의 차용 가치. |
| 2 | TA-Lib/ta-lib-python | 부분보유 | `engine/observe/analysis/reversal_candle.py(12종), engine/observe/analysis/indicators.py` | 우리 reversal_candle.py는 해머/도지/엔걸핑/스타 등 12종만 보유, 61 CDL 대비 부분. grep talib=코드 0건(PHASE_STATUS.md 문서만) → parity oracle로 차용 가치(직접 의존 추가 아님). |
| 3 | xgboosted/pandas-ta-classic | 부분보유 | `engine/observe/analysis/indicators.py, engine/observe/analysis/technical.py, engine/observe/analysis/ichimoku.py, engine/observe/analysis/vwap.py` | ichimoku/vwap/keltner(indicators.py keltner_channel)/donchian 다수 자체 구현 보유. 62 캔들패턴 순수 Python은 우리 12종 대비 확장 후보 + 수식 대조 소스로 가치. |
| 4 | nardew/talipp | 적용가능 | `없음` | grep incremental/streaming/update-last=지표 라이브러리 0건(weighted_aggregator/vwap.py는 무관 매칭). 우리는 매 스냅샷 candles 전체 batch 재계산 → 다심볼·다TF(1m~4h) 확장 시 O(1) 증분 모델이 진짜 새 가치. |
| 5 | white07S/TradingPatternScanner | 적용가능 | `없음` | grep savgol/kalman/wavelet/denois=0건. 우리 chart_patterns는 raw pivot 기반 — 가격 디노이징 전처리(필터별 검출정확도 벤치 포함)는 크립토 15m/1h 휩쏘 가짜패턴 감소 아이디어로 신규. |
| 6 | je-suis-tm/quant-trading | 부분보유 | `engine/decide/signal/session_range_breakout_signal.py, engine/decide/signal/breakdown_signal.py, engine/observe/analysis/divergence.py` | session breakout·MACD/RSI/BB 시그널은 보유. grep heikin/dual-thrust=0건 → Heikin-Ashi 변환·Dual Thrust는 추가 시그널 아이디어 소스(전략 학습용, 페어트레이딩 공적분은 단일심볼 봇 범위 밖). |
| 7 | ednunezg/pytrendline | 부분보유 | `engine/observe/analysis/key_levels.py, engine/decide/signal/chart_patterns/triangle.py, engine/observe/analysis/confluence_zone_map.py` | key_levels(pdh/pwl/swing/round)·triangle 트렌드라인·confluence_zone_map(family-density 클러스터+병합) 보유. 스코어링(길이×정확도)·exhaustive 라인탐색은 우리 best-zone 선택 정교화 후보(O(N^3) 성능 주의). |
| 8 | keithorange/PatternPy | 이미보유 | `engine/decide/signal/chart_patterns/{head_shoulders,triangle,wedge_cup,double_pattern,breakout_patterns}.py` | H&S/triangle/wedge/double/channel/HH-LL 패턴 세트가 우리 chart_patterns/ 7파일과 1:1 대응. 교차검증(같은 데이터 디버그)엔 유용하나 신규 기능은 없음. |
| 9 | wilsonfreitas/awesome-quant | 검토필요 | `engine/decide/signal/engine_params_store.py, engine/infra/backtest/param_optimizer.py, engine/decide/signal/self_evolution(self_evolution 계열)` | 인덱스 리스트 자체는 무관하나, 링크된 TuneTA(distance-correlation 지표 최적화)는 우리 param_optimizer.py(grid+walk-forward holdout)·engine_params_store와 철학 인접 — lookahead/백테↔테스트넷 분리 주의해 참고 후보로 검토 가치. |
| 10 | bukosabino/ta | 부분보유 | `engine/observe/analysis/indicators.py, engine/observe/analysis/technical.py, engine/observe/analysis/volume_analysis.py, engine/observe/analysis/vwap.py` | MFI/OBV/CMF/Keltner/ATR/ADX 등 자체 순수 Python 구현 보유(TA-Lib 무의존=우리 환경과 동일 철학). 검증된 공식 대조로 부호·윈도우 오류 잡는 parity 소스로 가치. |

## 📝 메모
- 자료 10건 전부 verified=true(미검증 항목 없음).
- 판정 분포: 이미보유 1(PatternPy) · 부분보유 6(neurotrader·TA-Lib·pandas-ta-classic·quant-trading·pytrendline·bukosabino/ta) · 적용가능 2(talipp·TradingPatternScanner) · 검토필요 1(awesome-quant).
- **진짜 새 가치 후보(적용가능)**: talipp(O(1) 증분 지표 → 다심볼·다TF batch 재계산 절감)와 white07S/TradingPatternScanner(가격 디노이징 전처리로 휩쏘 가짜패턴 감소) 둘 다 우리 코드에 부재(grep 0건)한 신규 기법.
- **주의(0-A)**: neurotrader의 PIP·talipp의 update-last·PatternPy/pytrendline의 임계는 README 미공개 항목이 있어 코드 직접 독해 후 채택 — 임계 추정 금지. talipp 채택 전 update-last 의미를 우리 lookahead 규칙과 대조 필요. awesome-quant의 TuneTA·white07S 디노이징은 lookahead/백테↔테스트넷 분리 규율 준수 하에서만 참고.
- **검증 oracle 묶음**: TA-Lib·pandas-ta-classic·bukosabino/ta는 직접 의존 추가가 아니라 우리 순수 Python 지표·캔들 구현의 수치 parity 대조(부호·윈도우 오류 검출)용으로 활용 권장.
