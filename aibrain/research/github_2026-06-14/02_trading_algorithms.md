---
type: reference
title: "매매 알고리즘·전략 (퀀트 전략 모음·시그널) — GitHub 자료 수집"
topic: trading_algorithms
collection: github-2026-06-14
updated: 2026-06-14
source: "GitHub WebSearch+WebFetch 수집·검증 (Claude 워크플로)"
tags: [research/github, topic/trading_algorithms]
---

# 매매 알고리즘·전략 (퀀트 전략 모음·시그널) — GitHub 핫 자료

> **요약**: 우리 봇은 이미 TA 지표(MACD/RSI/Stoch/ADX/Bollinger/Keltner/SAR — `engine/observe/analysis/indicators.py`)·40+ 시그널 엔진(`engine/decide/signal/*`)·lookahead 차단 백테스트(`engine/infra/backtest/simulator.py` "zero lookahead-bias")·walk-forward grid 최적화(`param_optimizer.py` + `scripts/walk_forward.py`)·vol-target 리스크 사이징을 보유해, 단순 지표/프레임워크 자료는 대부분 '이미보유'다. 훔칠 가치가 진짜 있는 건 (1) 우리에게 전무한 페어/공적분 z-score 시장중립 전략(je-suis-tm·systematic-trading list — fade 엔진 -EV 문제의 구조적 대안), (2) Momentum Transformer의 online changepoint severity score 발상(우리 `trend_reversal.py`·regime hysteresis 정교화), (3) vectorbt 벡터화 스윕(우리 `analyze_*.py` cohort 측정을 수천 조합 동시화)다. 실거래/mainnet 발주 경로·grid/DCA/market-making 봇은 우리 정책·도메인 밖이라 무관 처리한다.

## ⭐ 먼저 볼 것
- **je-suis-tm/quant-trading** — 페어트레이딩(Engle-Granger 공적분 + z-score) 시장중립 전략이 우리에게 전무 → fade 엔진 -EV 문제의 구조적 대안.
- **kieranjwood/trading-momentum-transformer** — online changepoint severity score 발상이 우리 `trend_reversal.py`·regime hysteresis(dwell/whipsaw) 정교화에 직결되는 학술 토대.
- **polakowo/vectorbt** — Numba 벡터화로 `analyze_*.py` cohort 측정·eligibility_map 빌드·observe 임계 결정을 수천 조합 동시 스윕으로 가속.
- **wangzhe3224/awesome-systematic-trading** — 품질 필터 강한 큐레이션(crypto_focus.md + orderbook analyzer)이 우리 외부도입 게이트 철학과 정합, orderbook microstructure 신호 확장 후보 발굴에 직접 유용.

## 📦 자료 목록

### 1. [je-suis-tm/quant-trading](https://github.com/je-suis-tm/quant-trading) — ~10k ✅
- **분류**: strategy-collection
- **한줄**: 단일 파일 단위로 구현된 ~15개 클래식 퀀트/TA 전략 모음 (MACD·페어트레이딩·Heikin-Ashi·Dual Thrust·SAR·Bollinger·London Breakout 등) — 각 전략이 독립 스크립트.
- **핵심 기법**: MACD 오실레이터 (단/장기 MA 수렴-발산 신호), Pair Trading: Engle-Granger 공적분 + 표준화 잔차 z-score 진입/청산, Heikin-Ashi 캔들 변환 + 모멘텀 룰, Dual Thrust (전일 OHLC 기반 임계 돌파), London Breakout (opening range 돌파), Parabolic SAR (재귀 stop-and-reverse) / Bollinger Bands 패턴인식 / RSI head-shoulder 패턴, Awesome Oscillator divergence/saucer / Monte Carlo / VIX 계산
- **우리 프로젝트**: **부분보유** → `engine/observe/analysis/indicators.py (SAR/MACD/Bollinger), engine/decide/signal/session_range_breakout_signal.py (London Breakout 계열), engine/decide/signal/donchian_volume_breakout_signal.py (돌파)`
  - SAR(parabolic_sar)·MACD·Bollinger·London-style session breakout·Donchian 돌파는 grep로 실재 확인됨(이미보유). 단 Pair Trading의 Engle-Granger 공적분+z-score 시장중립은 grep 'cointegrat|engle.granger|pair.trade|market.neutral' = no match → 그 부분만 적용가능(우리 fade 엔진 -EV 대안). · 우리 trend_pullback/breakdown/multi_tf 엔진과 동일 계열의 신호 로직 레퍼런스. 특히 Dual Thrust(돌파)·SAR(트레일링)·Heikin-Ashi(추세필터)·페어 z-score는 우리 scenario_fire/zone_scenario 진입 로직과 reversal 엔진에 직접 차용 가능. 전략별 독립 파일 구조가 우리 '시그널 다양성 우선/무기세트' 철학과 정합.

### 2. [freqtrade/freqtrade](https://github.com/freqtrade/freqtrade) — ~51k ✅
- **분류**: framework
- **한줄**: Python 크립토 매매 봇 1위 프레임워크 — 전략을 Python 클래스로 작성, 백테스트·hyperopt 파라미터 최적화·FreqAI(적응형 ML)·TA-Lib·Telegram 제어 내장. 30+ 거래소.
- **핵심 기법**: 전략 = Python 클래스 (populate_indicators / entry / exit 시그널 분리), hyperopt: ML 기반 buy/sell 파라미터 grid/베이지안 최적화, FreqAI: adaptive self-training 예측 모델 (시장 변화에 재학습), 백테스트 시뮬레이션 + plot-dataframe 지표 시각화, 동적 whitelist/blacklist / position 관리 / performance status report
- **우리 프로젝트**: **이미보유** → `engine/decide/signal/* (populate_indicators/entry/exit 분리 = base.py·engine_registry.py), engine/infra/backtest/param_optimizer.py (hyperopt 대응), engine/learn/ai_native/self_evolution.py (FreqAI adaptive 대응)`
  - 전략-리스크-실행 분리 아키텍처·grid+walk-forward 파라미터 최적화(param_optimizer.py)·Telegram 제어(bot.py)·적응형 재학습(self_evolution.py) 전부 실재. 라이브 발주 경로는 우리 정책상 testnet/paper 한정이라 미적용. · 51k★ 레퍼런스급. 우리 봇의 전략-리스크-실행 분리 아키텍처를 대조 검증할 표준. FreqAI의 adaptive 재학습은 우리 self_evolution/engine_profile 학습루프 설계 비교 대상. hyperopt 방식은 우리 env 파라미터 튜닝(observe→enforce) 대비 참고. 단 우리는 실거래 차단·testnet 전용이므로 라이브 발주 경로는 미적용.

### 3. [polakowo/vectorbt](https://github.com/polakowo/vectorbt) — ~7.9k ✅
- **분류**: library
- **한줄**: NumPy/Numba 벡터화 백테스트 라이브러리 — 수천 개 파라미터 조합을 행렬에 담아 동시 시뮬레이션. grid search 수 시간 → 수 초.
- **핵심 기법**: 벡터화 백테스트 (다수 파라미터·자산 배열 동시 실행), Indicator factory: 커스텀 지표 + TA-Lib 통합, Signal tooling: 신호 생성·랭킹·분석, 포트폴리오 백테스트 + QuantStats 연동 (PF/Sharpe/MDD), Walk-forward 테스트·robustness 검증 / 파라미터 스윕(예: 10,000 dual-SMA 조합)
- **우리 프로젝트**: **적용가능** → `없음 (현재 scripts/analyze_*.py + engine/infra/backtest/simulator.py 는 단일 경로 시뮬)`
  - 우리 backtest는 event-loop 단일 시뮬(simulator.py)·cohort는 analyze_conditional_ev.py 등 개별 스크립트 — Numba 벡터화 다파라미터 동시 스윕은 부재. eligibility_map 빌드/observe 임계 결정을 수천 조합 동시화하는 가속 도구로 차용 가치 있음. · 우리 cohort 분석(net-R by 조건버킷)·eligibility_map 빌드·observe 임계 결정을 벡터화로 가속할 도구. analyze_*.py 스크립트들이 하는 조건별 EV 측정을 수천 조합 동시 스윕으로 확장 가능. walk-forward/OOS 검증은 우리 in-sample 과적합 게이트(forward cohort) 원칙과 직결.

### 4. [jesse-ai/jesse](https://github.com/jesse-ai/jesse) — ~8k ✅
- **분류**: framework
- **한줄**: 크립토 전용 매매 리서치 프레임워크 — 300+ 지표, 멀티 타임프레임/심볼, look-ahead bias 없는 백테스트, 리스크/포지션사이징 헬퍼 내장.
- **핵심 기법**: look-ahead bias 원천 차단 백테스트 (멀티 TF/심볼 동시 + 미래누설 방지), Strategy 베이스 클래스: should_long()/go_long()/hyperparameters() 메서드 분리, 300+ 지표 라이브러리 / 인터랙티브 차트 + 지표 오버레이, 리스크관리 헬퍼 + utils.size_to_qty() 포지션 사이징, smart ordering (market/limit/stop 자동 선택)
- **우리 프로젝트**: **이미보유** → `engine/infra/backtest/simulator.py (lookahead 원천차단), engine/decide/signal/multi_tf_confluence.py (멀티 TF), engine/risk/risk/kelly_sizing.py·vol_target_sizing.py (size_to_qty 대응)`
  - simulator.py 헤더 'zero lookahead-bias event loop' + L214/256 lookahead fix(S0) 실확인 = look-ahead 차단 설계 이미보유. should_long/go_long식 메서드 분리는 signal/base.py, 사이징 헬퍼는 kelly/vol_target에 존재. · look-ahead bias 차단 설계가 우리 S0(lookahead) 게이트·학습루프 오염 방지와 직결 — 우리 백테/cohort 측정의 미래누설 검증 레퍼런스. 멀티 TF 동시처리는 우리 multi_tf_confluence(1m/3m/5m/15m) 구조 비교. size_to_qty 사이징 헬퍼는 우리 kelly_sizing/combined_mult 대조용. 크립토 전용이라 가장 직접적.

### 5. [kieranjwood/trading-momentum-transformer](https://github.com/kieranjwood/trading-momentum-transformer) — ~630 ✅
- **분류**: paper-impl
- **한줄**: 두 논문(Momentum Transformer arXiv:2112.08534 + Slow Momentum w/ Fast Reversion arXiv:2105.13727) 구현 — attention-LSTM TFT가 모멘텀 전환점을 학습, online changepoint detection으로 모멘텀↔평균회귀 전환.
- **핵심 기법**: Decoder-only Temporal Fusion Transformer (attention-LSTM 하이브리드, Deep Momentum Network 확장), Multi-headed attention으로 모멘텀 turning point 탐지 + 유사 과거 레짐 focus, Online Changepoint Detection (CPD) 모듈: changepoint 위치 + severity score 출력, 직접 포지션 사이징 출력 (Sharpe 등 위험조정 지표로 최적화), 600+ 선물 계약 데이터 (100개 백테스트)
- **우리 프로젝트**: **적용가능** → `없음 (engine/observe/analysis/trend_reversal.py 에 detect_structure_shift 있으나 CPD severity score 부재)`
  - trend_reversal.py:220 detect_structure_shift / :339 classify_trend_reversal 는 룰베이스 라벨만 — online changepoint severity score는 부재(grep changepoint/severity → trend_reversal 미매치). regime hysteresis(dwell/whipsaw) 정교화에 CPD severity 발상이 고가치. ML 풀구현은 무거워 발상만 차용. · 우리 trend_reversal.py(추세전환 분류기)·macro_regime/regime_classifier·hysteresis 설계의 핵심 학술 레퍼런스. CPD severity score 개념은 우리 regime 전환 dwell/whipsaw 완화와 직결. '느린 모멘텀 + 빠른 평균회귀 전환'은 우리 reversal(Spring/LiqRecover) vs trend_pullback 엔진 공존 논리의 이론적 토대. ML 풀구현은 무거우나 changepoint 측정 발상이 고가치.

### 6. [AI4Finance-Foundation/FinRL](https://github.com/AI4Finance-Foundation/FinRL) — ~15k ✅
- **분류**: framework
- **한줄**: 딥 강화학습(DRL) 트레이딩 프레임워크 — PPO/A2C/DDPG/SAC/TD3로 train-test-trade 파이프라인. gym 환경(주식·포트폴리오·크립토) + turbulence 지표 리스크 제어.
- **핵심 기법**: Stable Baselines3 DRL 5종 (A2C/DDPG/PPO/SAC/TD3), gym-style 환경: state(가격+MACD/RSI/BB/turbulence)/action(포지션)/reward 설계, train(과거)→validate→trade(unseen) 워크플로로 과적합 방지, turbulence index 기반 리스크 회피 (고변동 시 청산), Binance/CCXT 크립토 + 포트폴리오 allocation 환경
- **우리 프로젝트**: **부분보유** → `engine/risk/risk/vol_target_sizing.py + engine/risk/risk/kill_switch.py (turbulence index 대응), engine/infra/backtest/param_optimizer.py (train/validate/holdout)`
  - turbulence 기반 고변동 청산은 vol_target_sizing(vol_state panic↓ 예산)·kill_switch로 보유, train→validate→holdout 과적합 방지는 param_optimizer.py에 실재. DRL(PPO/SAC) 학습 자체는 부재(우리는 LLM 관리층)이나 우리 학습루프는 observe→enforce/forward cohort로 동형 — reward design 발상만 부분 적용가능. · 우리 학습루프(attribution/conviction/self_evolution)의 RL 대안 레퍼런스. reward design·train/validate/trade 분리가 우리 observe→enforce·forward cohort 게이트와 동형 — 과적합 방지 원칙 비교. turbulence index는 우리 macro_regime/kill_switch 고변동 차단과 직결. 우리는 LLM 관리층을 쓰지만 RL 상태/보상 설계 발상은 차용 가능. (production은 FinRL-X로 분리됨에 유의)

### 7. [paperswithbacktest/awesome-systematic-trading](https://github.com/paperswithbacktest/awesome-systematic-trading) — ~8.4k ✅
- **분류**: awesome-list
- **한줄**: 체계적 트레이딩 큐레이션 — 97개 라이브러리/프레임워크 + 40+ 전략(추세추종·차익·평균회귀·시장중립)을 자산군(크립토·선물·옵션·FX 포함)별로 분류.
- **핵심 기법**: Event-driven vs Vector-based 백테스트 프레임워크 분류, 크립토 전용 봇 섹션 + 차익거래(crypto arbitrage), 전략 분류: trend following / mean reversion / arbitrage / market-neutral, Analytics 도구: indicators/metrics/optimization/pricing/risk, broker API·data source·ML/시계열 분석 도구
- **우리 프로젝트**: **적용가능** → `없음 (인덱스 자료)`
  - 코드 자체가 아닌 큐레이션 인덱스 — mean-reversion/market-neutral 섹션이 우리 fade 엔진(fear_greed_signal.py·long_short_ratio_signal.py·crowd_fade_signal.py) -EV 문제의 대안 전략 발굴 출발점. 차기 무기세트 확장 후보 인덱스로 가치. · 다음 작업 발굴용 인덱스. 전략을 자산군+유형으로 분류해 우리 무기세트(weapon sets) 확장 후보를 체계적으로 찾는 출발점. 특히 mean-reversion/market-neutral 섹션은 우리 fade 엔진(FearGreed/LSR) -EV 문제 대안 탐색에 유용. 각 항목 fetch로 구체 전략 추출 필요.

### 8. [wilsonfreitas/awesome-quant](https://github.com/wilsonfreitas/awesome-quant) — ~27k ✅
- **분류**: awesome-list
- **한줄**: 퀀트 금융 종합 큐레이션(26.8k★) — 다언어, 백테스트(Zipline/Backtrader/Jesse/Lumibot) 100+·지표(TA-Lib/Finta/Tulipy)·리스크(PyPortfolioOpt/Riskfolio-Lib)·크립토(CCXT) 섹션.
- **핵심 기법**: Trading & Backtesting 100+ 엔트리 (event-driven/vector 양쪽), Technical indicators: TA-Lib/Finta/Tulipy 등, Portfolio Optimization & Risk: PyPortfolioOpt/Riskfolio-Lib (VaR/CVaR/Sharpe), 크립토: CCXT 멀티거래소 / prediction market / DeFi, AI-native 신규 플랫폼(OpenFinClaw/Vibe-Trading) 포함
- **우리 프로젝트**: **부분보유** → `engine/risk/risk/correlation_guard.py·rolling_correlation.py (포트폴리오 리스크 일부)`
  - Riskfolio-Lib/PyPortfolioOpt(VaR/CVaR/Sharpe 최적화)는 부재 — 우리 portfolio risk는 correlation_guard(ρ≥0.80 차단)·heat·concurrent cap 수준의 룰베이스. 광폭 인덱스라 보조 발굴용. correlation_guard 강화 시 PyPortfolioOpt가 직접 후보. · 최상위 트래픽 마스터 인덱스(26.8k★). 우리 correlation_guard/heat/concurrent cap 강화 시 Riskfolio-Lib/PyPortfolioOpt가 직접 후보. 신규 도구 발굴의 최광폭 출발점 — 단 범위가 넓어 전략 구체성은 systematic-trading 리스트가 더 높음. 보조 인덱스로 사용.

### 9. [wangzhe3224/awesome-systematic-trading](https://github.com/wangzhe3224/awesome-systematic-trading) — ~4.3k ✅
- **분류**: awesome-list
- **한줄**: 엄선형 체계적 트레이딩 큐레이션(200+ 항목) — '많이'가 아닌 '코드품질·아키텍처 좋은' 라이브러리만 선별. 크립토 전용 crypto_focus.md + ML/RL 백테스트 섹션 분리.
- **핵심 기법**: 큐레이션 기준: 코드 스타일·아키텍처·테스트 커버리지 (품질 필터), crypto_focus.md 전용 파일 (10+ 크립토 프로젝트), ML/RL focused 백테스트 서브섹션, alpha collections·orderbook analyzer·arbitrage bot 등 전략도구, 라이브 트레이딩 지원 여부 표기
- **우리 프로젝트**: **적용가능** → `없음 (품질필터 인덱스)`
  - 품질 필터 강한 큐레이션 — crypto_focus.md + orderbook analyzer 섹션이 우리 order_flow.py·cvd_imbalance.py·orderbook.py 기반 신호 확장(orderbook microstructure) 후보 발굴에 직접 유용. 우리 외부도입 게이트(production 충실도 우선)와 정합. · 품질 필터가 강해 '장난감 repo' 배제됨 — 우리 외부도입 게이트(production 충실도 우선) 철학과 정합. crypto_focus.md + orderbook analyzer는 우리 taker_flow/CVD/orderbook 기반 신호 확장 후보 발굴에 직접 유용. wilsonfreitas보다 전략·아키텍처 시야가 좁고 깊음.

### 10. [bukosabino/ta](https://github.com/bukosabino/ta) — ~5.1k ✅
- **분류**: indicator-lib
- **한줄**: 순수 pandas 기반 기술적 지표 라이브러리 — 43개 지표를 4범주(추세 15·모멘텀 11·변동성 5·거래량 9)로 구현. TA-Lib C 의존 없이 OHLCV DataFrame만으로 동작.
- **핵심 기법**: 추세 15종: SMA/EMA/WMA / MACD / ADX / Ichimoku / Parabolic SAR, 모멘텀 11종: RSI / Stochastic / Williams %R / ROC / PPO / PVO, 변동성 5종: Bollinger / Keltner / Donchian / ATR / Ulcer Index, 거래량 9종: MFI / OBV / A/D / CMF, pandas DataFrame 네이티브 (Timestamp/OHLCV 컬럼)
- **우리 프로젝트**: **이미보유** → `engine/observe/analysis/indicators.py (SMA/EMA/MACD/RSI/Stoch/ADX/Bollinger/Keltner/SAR), engine/observe/analysis/technical.py·vwap.py·ichimoku.py`
  - 추세/모멘텀/변동성 지표 대부분 indicators.py·technical.py에 순수 python 구현 실재. 우리에게 없는 후보=Donchian(donchian_volume_breakout에 일부)·Ulcer Index·MFI(grep ulcer/mfi → 엔진 부재) → 신호 후보로 일부 적용가능하나 메인 verdict은 검증 레퍼런스(이미보유). · 우리 indicator 계산(EMA/RSI/Stoch/Supertrend/BB/ATR/OBV)의 검증 레퍼런스 — TA-Lib C 바인딩 없이 순수 pandas라 우리 코드와 직접 대조해 지표 구현 정확성(부호·룩백·NaN 처리) 검증 가능. Keltner/Donchian/Ulcer/MFI는 아직 우리 봇에 없는 신호 후보(변동성 채널·자금흐름).

### 11. [botcrypto-io/awesome-crypto-trading-bots](https://github.com/botcrypto-io/awesome-crypto-trading-bots) — ~2.4k ✅
- **분류**: awesome-list
- **한줄**: 100% 크립토 전용 봇/도구 큐레이션 — 30+ 오픈소스 봇(Freqtrade/Hummingbot/Superalgos) + TA 라이브러리·마켓데이터·API·차팅을 type별로 분류.
- **핵심 기법**: 오픈소스 봇 30+ (grid/DCA/market-making/arbitrage 일부 표기), TA 라이브러리·마켓데이터 라이브러리 섹션, API/데이터 프로바이더·차팅 라이브러리, 다언어 (Python/Node/Rust/TS/Java/Julia)
- **우리 프로젝트**: **무관** → `없음`
  - 수록 봇 다수가 grid/DCA/market-making(grep market.mak|grid.trad|dca → engine 부재이며 binance_virtual/liquidation_recover의 우연 매치뿐). 우리 도메인은 방향성 롱/숏 매매 — 레인지 grid/MM/DCA는 별도 무기군이고 각 항목 verified=false라 직접 도입가치 낮음. 인덱스로만 보조. · 크립토 100% 집중이라 우리 도메인과 가장 좁게 일치하는 인덱스. market-making/grid/DCA 봇은 우리에게 없는 전략군 — 향후 무기세트 확장(특히 레인지장 grid) 후보 발굴용. 단 '테스트 안 함' 면책이 있어 각 항목 개별 검증 필수(verified=false 항목 다수 예상).

### 12. [merovinh/best-of-algorithmic-trading](https://github.com/merovinh/best-of-algorithmic-trading) — ~890 ✅
- **분류**: awesome-list
- **한줄**: 주간 자동 갱신 랭킹 리스트 — 110개 프로젝트(총 320K★)를 project-quality score(별·기여자·fork·다운로드·의존)로 점수화해 🥇🥈🥉 메달 부여. 7범주.
- **핵심 기법**: 자동 quality score 랭킹 (GitHub 메트릭 + 패키지 다운로드 합성), 범주: Bots&Frameworks(26)/Libraries&API(30)/TA&Indicators(10)/Books(19) 등, 거래소 API(Binance/Bybit/OKX) + ML 구현 커버, 주간 자동 수집 갱신
- **우리 프로젝트**: **무관** → `없음`
  - 정량 랭킹 메타 인덱스(코드 아님) — 신규 도구 트랙션 1차 필터로만 보조 가치. 우리 코드베이스에 직접 매핑할 전략/모듈 없음. 2023 release로 일부 stale. · 정성 큐레이션이 아닌 정량 랭킹이라 '지금 가장 활발한' 프로젝트를 객관 지표로 빠르게 파악 가능 — 신규 도구 발굴 시 트랙션 1차 필터로 유용. release 타임스탬프(2023)는 오래됐으나 데이터는 주간 갱신. 별수 893★로 리스트 자체 트래픽은 낮지만 집계 가치는 높음.

## 🔗 우리 프로젝트(CRYPTO_PROJECT) 매핑

| # | 자료 | 판정 | 우리 모듈 | 근거 |
|---|---|---|---|---|
| 1 | je-suis-tm/quant-trading | 부분보유 | `engine/observe/analysis/indicators.py (SAR/MACD/Bollinger), engine/decide/signal/session_range_breakout_signal.py (London Breakout 계열), engine/decide/signal/donchian_volume_breakout_signal.py (돌파)` | SAR(parabolic_sar)·MACD·Bollinger·London-style session breakout·Donchian 돌파는 grep로 실재 확인됨(이미보유). 단 Pair Trading의 Engle-Granger 공적분+z-score 시장중립은 grep 'cointegrat\|engle.granger\|pair.trade\|market.neutral' = no match → 그 부분만 적용가능(우리 fade 엔진 -EV 대안). |
| 2 | freqtrade/freqtrade | 이미보유 | `engine/decide/signal/* (populate_indicators/entry/exit 분리 = base.py·engine_registry.py), engine/infra/backtest/param_optimizer.py (hyperopt 대응), engine/learn/ai_native/self_evolution.py (FreqAI adaptive 대응)` | 전략-리스크-실행 분리 아키텍처·grid+walk-forward 파라미터 최적화(param_optimizer.py)·Telegram 제어(bot.py)·적응형 재학습(self_evolution.py) 전부 실재. 라이브 발주 경로는 우리 정책상 testnet/paper 한정이라 미적용. |
| 3 | polakowo/vectorbt | 적용가능 | `없음 (현재 scripts/analyze_*.py + engine/infra/backtest/simulator.py 는 단일 경로 시뮬)` | 우리 backtest는 event-loop 단일 시뮬(simulator.py)·cohort는 analyze_conditional_ev.py 등 개별 스크립트 — Numba 벡터화 다파라미터 동시 스윕은 부재. eligibility_map 빌드/observe 임계 결정을 수천 조합 동시화하는 가속 도구로 차용 가치 있음. |
| 4 | jesse-ai/jesse | 이미보유 | `engine/infra/backtest/simulator.py (lookahead 원천차단), engine/decide/signal/multi_tf_confluence.py (멀티 TF), engine/risk/risk/kelly_sizing.py·vol_target_sizing.py (size_to_qty 대응)` | simulator.py 헤더 'zero lookahead-bias event loop' + L214/256 lookahead fix(S0) 실확인 = look-ahead 차단 설계 이미보유. should_long/go_long식 메서드 분리는 signal/base.py, 사이징 헬퍼는 kelly/vol_target에 존재. |
| 5 | kieranjwood/trading-momentum-transformer | 적용가능 | `없음 (engine/observe/analysis/trend_reversal.py 에 detect_structure_shift 있으나 CPD severity score 부재)` | trend_reversal.py:220 detect_structure_shift / :339 classify_trend_reversal 는 룰베이스 라벨만 — online changepoint severity score는 부재(grep changepoint/severity → trend_reversal 미매치). regime hysteresis(dwell/whipsaw) 정교화에 CPD severity 발상이 고가치. ML 풀구현은 무거워 발상만 차용. |
| 6 | AI4Finance-Foundation/FinRL | 부분보유 | `engine/risk/risk/vol_target_sizing.py + engine/risk/risk/kill_switch.py (turbulence index 대응), engine/infra/backtest/param_optimizer.py (train/validate/holdout)` | turbulence 기반 고변동 청산은 vol_target_sizing(vol_state panic↓ 예산)·kill_switch로 보유, train→validate→holdout 과적합 방지는 param_optimizer.py에 실재. DRL(PPO/SAC) 학습 자체는 부재(우리는 LLM 관리층)이나 우리 학습루프는 observe→enforce/forward cohort로 동형 — reward design 발상만 부분 적용가능. |
| 7 | paperswithbacktest/awesome-systematic-trading | 적용가능 | `없음 (인덱스 자료)` | 코드 자체가 아닌 큐레이션 인덱스 — mean-reversion/market-neutral 섹션이 우리 fade 엔진(fear_greed_signal.py·long_short_ratio_signal.py·crowd_fade_signal.py) -EV 문제의 대안 전략 발굴 출발점. 차기 무기세트 확장 후보 인덱스로 가치. |
| 8 | wilsonfreitas/awesome-quant | 부분보유 | `engine/risk/risk/correlation_guard.py·rolling_correlation.py (포트폴리오 리스크 일부)` | Riskfolio-Lib/PyPortfolioOpt(VaR/CVaR/Sharpe 최적화)는 부재 — 우리 portfolio risk는 correlation_guard(ρ≥0.80 차단)·heat·concurrent cap 수준의 룰베이스. 광폭 인덱스라 보조 발굴용. correlation_guard 강화 시 PyPortfolioOpt가 직접 후보. |
| 9 | wangzhe3224/awesome-systematic-trading | 적용가능 | `없음 (품질필터 인덱스)` | 품질 필터 강한 큐레이션 — crypto_focus.md + orderbook analyzer 섹션이 우리 order_flow.py·cvd_imbalance.py·orderbook.py 기반 신호 확장(orderbook microstructure) 후보 발굴에 직접 유용. 우리 외부도입 게이트(production 충실도 우선)와 정합. |
| 10 | bukosabino/ta | 이미보유 | `engine/observe/analysis/indicators.py (SMA/EMA/MACD/RSI/Stoch/ADX/Bollinger/Keltner/SAR), engine/observe/analysis/technical.py·vwap.py·ichimoku.py` | 추세/모멘텀/변동성 지표 대부분 indicators.py·technical.py에 순수 python 구현 실재. 우리에게 없는 후보=Donchian(donchian_volume_breakout에 일부)·Ulcer Index·MFI(grep ulcer/mfi → 엔진 부재) → 신호 후보로 일부 적용가능하나 메인 verdict은 검증 레퍼런스(이미보유). |
| 11 | botcrypto-io/awesome-crypto-trading-bots | 무관 | `없음` | 수록 봇 다수가 grid/DCA/market-making(grep market.mak\|grid.trad\|dca → engine 부재이며 binance_virtual/liquidation_recover의 우연 매치뿐). 우리 도메인은 방향성 롱/숏 매매 — 레인지 grid/MM/DCA는 별도 무기군이고 각 항목 verified=false라 직접 도입가치 낮음. 인덱스로만 보조. |
| 12 | merovinh/best-of-algorithmic-trading | 무관 | `없음` | 정량 랭킹 메타 인덱스(코드 아님) — 신규 도구 트랙션 1차 필터로만 보조 가치. 우리 코드베이스에 직접 매핑할 전략/모듈 없음. 2023 release로 일부 stale. |

## 📝 메모
- **훔칠 가치 우선순위(top picks):** je-suis-tm/quant-trading(페어 z-score 시장중립=fade -EV 대안) → kieranjwood/trading-momentum-transformer(CPD severity score) → polakowo/vectorbt(벡터화 스윕) → wangzhe3224/awesome-systematic-trading(orderbook microstructure 발굴).
- **이미보유 3건**(freqtrade·jesse·bukosabino/ta)은 신규 도입이 아니라 우리 구현의 **검증 레퍼런스**로 사용 — 특히 bukosabino/ta는 순수 pandas라 지표 부호·룩백·NaN 처리 직접 대조 가능, jesse는 look-ahead bias 차단 설계가 우리 S0 게이트와 직결.
- **정책 경계 주의:** freqtrade·FinRL·botcrypto 리스트의 **라이브/mainnet 발주 경로**와 grid/DCA/market-making 봇은 우리 정책(실거래 차단·방향성 롱/숏 도메인) 밖 → 도입 대상 아님.
- **인덱스 항목 검증 주의:** awesome-list 4종(7·8·9·11)·랭킹 1종(12)은 코드가 아닌 큐레이션 — 구체 전략 추출은 각 항목 fetch 후 실코드 대조 필요. 특히 botcrypto는 '테스트 안 함' 면책이 있어 항목별 verified 재확인 필수.
