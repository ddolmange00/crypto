---
type: reference
title: "포지션 관리 (리스크·사이징·TP/SL·트레일링) — GitHub 자료 수집"
topic: position_management
collection: github-2026-06-14
updated: 2026-06-14
source: "GitHub WebSearch+WebFetch 수집·검증 (Claude 워크플로)"
tags: [research/github, topic/position_management]
---

# 포지션 관리 (리스크·사이징·TP/SL·트레일링) — GitHub 핫 자료

> **요약**: 우리 봇은 콜백형 포지션 관리(Chandelier ATR 트레일 ratchet-up only, R기반 BE, Half Kelly, 다중 TP+부분익절, R-trigger 추매)와 진입게이트형 리스크(correlation_guard block, max_concurrent/single_symbol cap, vol_target_sizing)를 이미 폭넓게 보유한다 — freqtrade/jesse/iilunin 류의 콜백·다중TP 패턴은 대부분 '이미보유'다. 진짜 훔칠 가치는 ① 포트폴리오층: 차단(block)을 넘어 '리스크 기여도 균등 배분(risk-parity)'과 covariance-aware 다변량 Kelly로 일반화(현재 심볼별 독립 Kelly + correlation은 block만) ② 리스크 분석 메트릭 SSOT: Risk of Ruin·Calmar·Ulcer·CVaR/CDaR가 engine/ 어디에도 없음(우리는 PF/MDD/Sharpe까지만) — quantstats/PyPortfolioOpt 공식 차용으로 학습루프 net-R cohort 검증 언어 확장. 마틴게일 그리드 DCA(passivbot)는 duplicate_position_guard·물타기금지 철학과 정면 충돌 → 무관(개념 일부만).

## ⭐ 먼저 볼 것
- **robertmartin8/PyPortfolioOpt** — covariance shrinkage(Ledoit-Wolf/OAS)로 '엔진간 상관추정 0건' 갭 안정화 + HRP 비중배분(correlation_guard를 block→allocate로 한 층 위로). 가볍고 읽기 쉬워 공식 차용 적합.
- **ranaroussi/quantstats** — Risk of Ruin·Calmar·Ulcer·CVaR가 engine/ 전무(grep 확인). kelly_sizing(Half Kelly) 검증 + reconstructor net-R cohort 메트릭 SSOT로 공식 대조 차용(lookahead 무관, 안전).
- **thk3421-models/KellyPortfolio** — 현재 kelly_sizing.py는 심볼별 독립(공분산 항 0). 상관 자산 다변량 Kelly 공식 = 상관-인지 사이징 확장 근거(codex_required position_sizing, 공식 대조 필수).
- **freqtrade/freqtrade-strategies** — PSAR 트레일/ATR R:R 콜백 구체 구현. 우리 chandelier(ATR)는 있으나 PSAR-trail 변종은 부재 → pre_tp_profit_trail '추세-생존 트레일' 비교검토용 코드 패턴.

## 📦 자료 목록

### 1. [freqtrade/freqtrade](https://github.com/freqtrade/freqtrade) — 51k ✅
- **분류**: crypto-trading-bot
- **한줄**: 오픈소스 파이썬 크립토 트레이딩 봇(스팟+선물). 우리 봇과 가장 유사한 아키텍처로 포지션 관리 콜백 패턴의 사실상 표준.
- **핵심 기법**: custom_stoploss 콜백(현재가 대비 % 반환, 상향만 이동), trailing_stop / trailing_stop_positive_offset, minimal_roi 시간감쇠 익절, custom_exit / custom_stake_amount(동적 사이징), adjust_trade_position(DCA/부분청산), dry-run + 백테스트 회귀
- **우리 프로젝트**: **이미보유** → `engine/execute/execution/chandelier_stop.py · breakeven_r.py · partial_exit.py · pyramiding_engine.py · executor.py`
  - custom_stoploss(상향만 이동)=update_position_sl_ratchet, trailing=apply_chandelier_trailing, adjust_trade_position(부분청산/추매)=partial_exit+pyramiding_engine, custom_stake(동적 사이징)=kelly_sizing+vol_target_sizing 로 이미 1:1 대응. dry-run=binance_virtual/paper. 콜백 분리 패턴 자체는 보유. · 우리 engine/execute/execution + position_monitor + adaptive_exit 와 1:1 대응되는 콜백 모델. 특히 custom_stoploss(상향만 이동 규칙)와 adjust_trade_position 은 우리 trailing/BE-R/ladder(IMP-284)·TP 동적화 설계의 직접 레퍼런스. 실거래 코드 차용 아닌 '포지션 관리 콜백 분리' 패턴 참고용.

### 2. [freqtrade/freqtrade-strategies](https://github.com/freqtrade/freqtrade-strategies) — 5.2k ✅
- **분류**: strategy-examples
- **한줄**: Freqtrade 공식 예제 전략 모음. custom_stoploss / 트레일링 구현 코드 샘플 제공.
- **핵심 기법**: CustomStoplossWithPSAR(Parabolic SAR 기반 트레일링 SL), ATR 기반 risk-on-reward SL/TP 콜백 패턴, minimal_roi + stoploss 조합 예제
- **우리 프로젝트**: **부분보유** → `engine/execute/execution/chandelier_stop.py(ATR trail) · pre_tp_profit_trail.py · pre_tp_trail_defer.py`
  - ATR 기반 트레일·추세생존 트레일은 보유하나 PSAR(Parabolic SAR) 기반 트레일 변종은 engine/ grep 무(parabolic/psar 매치 없음) → PSAR-trail 콜백 코드 패턴만 신규 검토가치. · PSAR 트레일링·ATR R:R 콜백의 구체 구현 코드. 우리 adaptive_time_stop / pre_tp_profit_trail 의 '추세-생존 트레일' 로직 비교 검토에 유용. 단 README 백테 수치는 2018 구버전 예시라 성과는 참고 불가(코드 패턴만).

### 3. [dcajasn/Riskfolio-Lib](https://github.com/dcajasn/Riskfolio-Lib) — 4.3k ✅
- **분류**: portfolio-optimization
- **한줄**: CVXPY 기반 포트폴리오 최적화 라이브러리. 26개 볼록 리스크 측도 + Kelly(로그평균) + 리스크패리티 + 최대낙폭 제약.
- **핵심 기법**: Kelly criterion (logarithmic mean-risk objective), Risk Parity / Relaxed RP / Hierarchical Risk Parity(HRP) / HERC, CVaR·CDaR(Conditional Drawdown at Risk)·Maximum Drawdown·Ulcer Index 리스크 측도, 리스크 기여도 분해(asset/factor), Black-Litterman / NCO / worst-case MV
- **우리 프로젝트**: **적용가능** → `없음(engine/ 내 risk_parity·risk_contribution·cdar·cvar grep 0건; correlation_guard.py는 block만)`
  - 리스크 기여도 분해·CDaR/MDD 제약·리스크패리티 배분은 우리에 없는 '포트폴리오 allocation' 층 — 다만 CVXPY 무거워 통째 도입 X, 공식·개념만(portfolio_allocation=codex_required). · 우리 correlation_guard + duplicate_position_guard + 동시진입 cap 을 '리스크 기여도/패리티' 관점으로 일반화할 때의 레퍼런스. CDaR/MDD 제약과 리스크 기여도 분해는 다심볼(BTC/ETH/알트) 동시보유 배분(portfolio_allocation, codex_required 영역) 설계 근거. 무거운 의존성(CVXPY)이라 통째 도입보다 공식·개념 차용.

### 4. [robertmartin8/PyPortfolioOpt](https://github.com/robertmartin8/PyPortfolioOpt) — 5.8k ✅
- **분류**: portfolio-optimization
- **한줄**: 효율적 프런티어 + HRP + Black-Litterman + CVaR/CDaR 최적화 파이썬 라이브러리. 실무 친화적·문서 우수.
- **핵심 기법**: Mean-CVaR / Mean-semivariance 최적화, Hierarchical Risk Parity(클러스터링 기반), L2 정규화(제로비중 완화·과집중 방지), 공분산 shrinkage(Ledoit-Wolf, OAS), discrete allocation(실제 수량 환산) + 비중 상한 제약
- **우리 프로젝트**: **적용가능** → `없음(HRP·shrinkage·CVaR 부재; rolling_correlation.py는 Pearson ρ 추정까지만)`
  - covariance shrinkage(Ledoit-Wolf/OAS)는 '엔진간 상관추정 0건/불안정' 갭의 직접 처방, HRP는 correlation_guard(block)을 비중배분(allocate)으로 일반화. 가벼워 공식 차용 1순위. · Riskfolio보다 가볍고 읽기 쉬워 다심볼 비중 상한(CRYPTO_MAX_SINGLE_SYMBOL_PCT)·상관 기반 배분 로직의 일반화 참고에 적합. covariance shrinkage 는 우리 상관추정(메모상 '엔진간 상관추정 0건' 갭)의 추정 안정화 기법으로 직접 후보. alpha combination(IC√N) 프레임워크와도 연결.

### 5. [ranaroussi/quantstats](https://github.com/ranaroussi/quantstats) — 7.3k ✅
- **분류**: risk-analytics
- **한줄**: 포트폴리오 성과·리스크 메트릭 분석 라이브러리. Kelly·Risk of Ruin·MaxDD·Calmar·CVaR 등 한 번에 산출.
- **핵심 기법**: Kelly Criterion + Risk of Ruin(파산확률), Maximum Drawdown / Drawdown period 분석 / Ulcer Index, Sharpe·Sortino·Calmar·Information ratio, VaR / CVaR(Expected Shortfall) / tail ratio, profit factor·win rate·payoff ratio·Monte Carlo
- **우리 프로젝트**: **부분보유** → `engine/infra/backtest/metrics.py(PF/MDD/Sharpe/win_rate/expectancy/payoff 보유) — risk_of_ruin·calmar·ulcer·cvar는 engine/ grep 0건`
  - 백테 4지표(PF/MDD/Sharpe/P&L)는 있으나 Risk of Ruin·Calmar·Ulcer·CVaR/tail은 engine/ 어디에도 없음(aibrain/research 노트에만 등장) → kelly 검증+net-R cohort 메트릭 확장의 공식 SSOT 후보(안전). · 우리 learning loop / reconstructor net-R cohort 분석에 직결되는 메트릭 SSOT 후보. 특히 Kelly·Risk of Ruin·Calmar·MaxDD 는 kelly_sizing(Half Kelly) 검증 + 백테 4지표(PF/MDD/Sharpe/P&L) 와 같은 언어. 메트릭 정의 대조용(공식 검증, lookahead 무관)으로 안전.

### 6. [jesse-ai/jesse](https://github.com/jesse-ai/jesse) — 8k ✅
- **분류**: crypto-trading-framework
- **한줄**: 파이썬 크립토 알고 트레이딩 프레임워크(스팟+선물). 사이징·SL·TP 헬퍼를 전략 API로 노출.
- **핵심 기법**: size_to_qty()(달러/자본% → 수량 환산), self.stop_loss / self.take_profit 다중 타겟 선언, 부분 체결(partial fills) + 다심볼·다타임프레임 리스크 관리, 리스크 기반 진입 사이징 헬퍼
- **우리 프로젝트**: **이미보유** → `engine/execute/execution/executor.py(qty 산출) · base.py(take_profit_1/2 다중TP) · ladder_plan.py`
  - size_to_qty(자본%→수량)=executor _position_size, 다중 TP 선언=TradeSignal.take_profit_1/2+partial_exit, 부분체결=pending_maker lifecycle, 다심볼/다TF 리스크관리 보유. 디커플 설계는 참고가치이나 기능은 보유. · size_to_qty(자본% → 수량) 와 다중 TP 선언 API 는 우리 executor 의 qty 산출 + TP1/TP2 + ladder 진입 구조의 깔끔한 레퍼런스. freqtrade보다 전략-코드 분리가 명료해 '시그널/사이징/청산' 디커플 설계(메모상 파이프라인 3단계 모듈화) 참고 가치.

### 7. [enarjord/passivbot](https://github.com/enarjord/passivbot) — 2k ✅
- **분류**: perpetual-futures-bot
- **한줄**: 퍼페추얼 선물 전용 그리드 마켓메이커 봇(Python+Rust). wallet exposure 한도·언스턱(낙폭통제) 메커니즘.
- **핵심 기법**: wallet exposure limit(계좌 노출 상한 = 포지션 사이징 cap), recursive/martingale grid DCA(평단 끌어오기), unstucking 메커니즘(피크대비 N% 이하 방어 + 소액손실 실현), trailing entries/closes(리트레이스먼트 % 트리거), Forager(상대거래량·변동성 기반 종목 선택)
- **우리 프로젝트**: **부분보유** → `engine/risk/risk/kill_switch.py · risk_engine.py(max_single_symbol_pct:528,594 / max_concurrent:292) · live_drawdown_monitor.py · drawdown_damper.py`
  - wallet exposure 한도=max_single_symbol_pct+concurrent cap, 낙폭바닥 사수=kill_switch/일손실한도+drawdown_damper 로 개념 보유. ⚠️ 마틴게일 그리드 DCA는 duplicate_position_guard·물타기금지와 충돌 → 그 부분은 무관(차용 금지). · 선물 특화 리스크 통제의 실전 예시. unstucking(피크대비 낙폭 바닥 사수)은 우리 kill_switch/일손실 한도 + 파산선 사수 철학과 직접 대응. ⚠️ 마틴게일 그리드 DCA 는 우리 duplicate_position_guard(동일심볼 차단)·물타기 금지 철학과 상충 → 차용 금지, 'wallet exposure 한도'와 낙폭 바닥 개념만 참고.

### 8. [convexfi/riskparity.py](https://github.com/convexfi/riskparity.py) — 320 ✅
- **분류**: risk-parity
- **한줄**: 리스크 패리티 포트폴리오 고속 솔버(Python+C++). 각 자산 리스크 기여 균등화 알고리즘 모음.
- **핵심 기법**: Spinu(2013) 볼록 정식화(유일해 보장), Cyclical coordinate descent 방법, Successive Convex Approximation(Feng & Palomar 2015, 비볼록 일반화), 리스크 기여도 budgeting(균등/지정)
- **우리 프로젝트**: **적용가능** → `없음(risk_parity·risk_contribution budgeting engine/ grep 0건)`
  - correlation_guard가 '차단' 단계라면 이건 '각 포지션 총리스크 균등기여 배분' 한 층 위 — 다심볼 동시보유 allocation 알고리즘은 우리에 부재. 논문 정합성 높아 enforce 전 개념검증용. · 다심볼 동시보유 시 '각 포지션이 총 리스크에 균등 기여' 배분 알고리즘. 우리 correlation_guard 가 '차단(block)' 단계라면, 이건 '비중 조절(allocate)' 단계로 한 층 위. 별 수는 낮지만 학술 정합성 높음(논문 기반). enforce 전 개념 검증용.

### 9. [thk3421-models/KellyPortfolio](https://github.com/thk3421-models/KellyPortfolio) — 96 ✅
- **분류**: position-sizing
- **한줄**: 상관 자산 다수에 대한 Kelly 최적 비중 계산기. full/fractional Kelly + 비중 상한 제약.
- **핵심 기법**: 기대 로그부 최대화(공분산 기반 다자산 Kelly), Fractional Kelly(1/5~1/2, '1/4 Kelly = 수익 −20%·분산 −80%' 트레이드오프), max position 제약 + long-only/무레버리지 옵션, cvxopt 볼록최적화 + implied returns 역산
- **우리 프로젝트**: **부분보유** → `engine/risk/risk/kelly_sizing.py(Half Kelly fraction 0.5 + 5% cap 보유; 단 covariance/multivariate 항 grep 0건=심볼별 독립)`
  - Half/Fractional Kelly·max cap은 보유하나 '상관 자산 다수 공분산 기반 다변량 Kelly'는 부재 — 심볼별 독립 Kelly를 상관-인지로 확장하는 직접 근거(IC√N·상관중복 함정 연결, codex_required 공식대조 필수). · 우리 kelly_sizing.py(Half Kelly = fraction 0.5, max 5% cap)의 직접 비교 레퍼런스. 특히 '상관 자산 다수'에 대한 다변량 Kelly 는 현재 우리가 심볼별 독립 Kelly 인 것을 상관-인지로 확장할 때 근거(메모상 IC√N·상관중복 함정과 연결). codex_required(position_sizing) 영역이라 공식 대조 필수.

### 10. [iilunin/crypto-bot](https://github.com/iilunin/crypto-bot) — 248 ✅
- **분류**: crypto-trading-bot
- **한줄**: Binance 봇 — 스마트 진입 + 트레일링 SL + 다중 익절 타겟 + OCO. 포지션 관리 기능에 집중.
- **핵심 기법**: 트레일링 스탑로스(고정/트레일, 타겟 도달 후 SL 재조정), 다중 TP 익절 타겟(무제한 exit points, 각 타겟 이익 최대화), OCO(One-Cancels-the-Other) 주문, 스마트 진입
- **우리 프로젝트**: **이미보유** → `engine/execute/execution/partial_exit.py · breakeven_r.py · binance_virtual.py(reduce_only)`
  - 다중 TP+타겟도달 후 SL 재조정(=BE/이익보존)=partial_exit+breakeven_r, OCO/reduce-only 회계=binance_virtual·paper_broker reduce_only 경로로 보유. ⚠️ 2022 저빈도 유지보수라 의존 라이브러리 비권장(패턴만). · 다중 TP + 타겟 도달 후 SL 재조정(=BE-R/이익보존) + OCO 의 구현 사례. 우리 TP1/TP2 부분익절 + 승격 시 이익보존(IMP-359) 설계와 직접 대응. ⚠️ 최신 릴리스 2022-04(저빈도 유지보수) → 패턴 참고용, 의존 라이브러리로는 비권장.

### 11. [wilsonfreitas/awesome-quant](https://github.com/wilsonfreitas/awesome-quant) — 27k ✅
- **분류**: awesome-list
- **한줄**: 퀀트 금융 라이브러리·자원 큐레이션 awesome-list. 포트폴리오 최적화·리스크 분석 섹션 다수.
- **핵심 기법**: Portfolio Optimization & Risk 섹션(PyPortfolioOpt·Riskfolio-Lib·empyrical 인덱싱), Trading & Backtesting(vectorbt·backtrader·QSTrader), Technical Indicators(TA-Lib·finta) + Factor Analysis(alphalens)
- **우리 프로젝트**: **검토필요** → `없음(메타 자원 — 라이브러리 인덱스)`
  - empyrical·vectorbt 등 본 수집 미포착 후보의 발굴 허브. 단일 기법 아닌 '다음 탐색 진입점' — 채택 전 개별 라이브러리 직접 검증 필요. · 추가 포지션관리/리스크 라이브러리 발굴의 허브(메타 자원). empyrical·vectorbt 등 본 수집에 안 잡힌 후보를 여기서 직접 확인 후 채택. 단일 기법 아닌 '다음 탐색 진입점'으로 가치.

## 🔗 우리 프로젝트(CRYPTO_PROJECT) 매핑

| # | 자료 | 판정 | 우리 모듈 | 근거 |
|---|---|---|---|---|
| 1 | freqtrade/freqtrade | 이미보유 | `engine/execute/execution/chandelier_stop.py · breakeven_r.py · partial_exit.py · pyramiding_engine.py · executor.py` | custom_stoploss(상향만 이동)=update_position_sl_ratchet, trailing=apply_chandelier_trailing, adjust_trade_position(부분청산/추매)=partial_exit+pyramiding_engine, custom_stake(동적 사이징)=kelly_sizing+vol_target_sizing 로 이미 1:1 대응. dry-run=binance_virtual/paper. 콜백 분리 패턴 자체는 보유. |
| 2 | freqtrade/freqtrade-strategies | 부분보유 | `engine/execute/execution/chandelier_stop.py(ATR trail) · pre_tp_profit_trail.py · pre_tp_trail_defer.py` | ATR 기반 트레일·추세생존 트레일은 보유하나 PSAR(Parabolic SAR) 기반 트레일 변종은 engine/ grep 무(parabolic/psar 매치 없음) → PSAR-trail 콜백 코드 패턴만 신규 검토가치. |
| 3 | dcajasn/Riskfolio-Lib | 적용가능 | `없음(engine/ 내 risk_parity·risk_contribution·cdar·cvar grep 0건; correlation_guard.py는 block만)` | 리스크 기여도 분해·CDaR/MDD 제약·리스크패리티 배분은 우리에 없는 '포트폴리오 allocation' 층 — 다만 CVXPY 무거워 통째 도입 X, 공식·개념만(portfolio_allocation=codex_required). |
| 4 | robertmartin8/PyPortfolioOpt | 적용가능 | `없음(HRP·shrinkage·CVaR 부재; rolling_correlation.py는 Pearson ρ 추정까지만)` | covariance shrinkage(Ledoit-Wolf/OAS)는 '엔진간 상관추정 0건/불안정' 갭의 직접 처방, HRP는 correlation_guard(block)을 비중배분(allocate)으로 일반화. 가벼워 공식 차용 1순위. |
| 5 | ranaroussi/quantstats | 부분보유 | `engine/infra/backtest/metrics.py(PF/MDD/Sharpe/win_rate/expectancy/payoff 보유) — risk_of_ruin·calmar·ulcer·cvar는 engine/ grep 0건` | 백테 4지표(PF/MDD/Sharpe/P&L)는 있으나 Risk of Ruin·Calmar·Ulcer·CVaR/tail은 engine/ 어디에도 없음(aibrain/research 노트에만 등장) → kelly 검증+net-R cohort 메트릭 확장의 공식 SSOT 후보(안전). |
| 6 | jesse-ai/jesse | 이미보유 | `engine/execute/execution/executor.py(qty 산출) · base.py(take_profit_1/2 다중TP) · ladder_plan.py` | size_to_qty(자본%→수량)=executor _position_size, 다중 TP 선언=TradeSignal.take_profit_1/2+partial_exit, 부분체결=pending_maker lifecycle, 다심볼/다TF 리스크관리 보유. 디커플 설계는 참고가치이나 기능은 보유. |
| 7 | enarjord/passivbot | 부분보유 | `engine/risk/risk/kill_switch.py · risk_engine.py(max_single_symbol_pct:528,594 / max_concurrent:292) · live_drawdown_monitor.py · drawdown_damper.py` | wallet exposure 한도=max_single_symbol_pct+concurrent cap, 낙폭바닥 사수=kill_switch/일손실한도+drawdown_damper 로 개념 보유. ⚠️ 마틴게일 그리드 DCA는 duplicate_position_guard·물타기금지와 충돌 → 그 부분은 무관(차용 금지). |
| 8 | convexfi/riskparity.py | 적용가능 | `없음(risk_parity·risk_contribution budgeting engine/ grep 0건)` | correlation_guard가 '차단' 단계라면 이건 '각 포지션 총리스크 균등기여 배분' 한 층 위 — 다심볼 동시보유 allocation 알고리즘은 우리에 부재. 논문 정합성 높아 enforce 전 개념검증용. |
| 9 | thk3421-models/KellyPortfolio | 부분보유 | `engine/risk/risk/kelly_sizing.py(Half Kelly fraction 0.5 + 5% cap 보유; 단 covariance/multivariate 항 grep 0건=심볼별 독립)` | Half/Fractional Kelly·max cap은 보유하나 '상관 자산 다수 공분산 기반 다변량 Kelly'는 부재 — 심볼별 독립 Kelly를 상관-인지로 확장하는 직접 근거(IC√N·상관중복 함정 연결, codex_required 공식대조 필수). |
| 10 | iilunin/crypto-bot | 이미보유 | `engine/execute/execution/partial_exit.py · breakeven_r.py · binance_virtual.py(reduce_only)` | 다중 TP+타겟도달 후 SL 재조정(=BE/이익보존)=partial_exit+breakeven_r, OCO/reduce-only 회계=binance_virtual·paper_broker reduce_only 경로로 보유. ⚠️ 2022 저빈도 유지보수라 의존 라이브러리 비권장(패턴만). |
| 11 | wilsonfreitas/awesome-quant | 검토필요 | `없음(메타 자원 — 라이브러리 인덱스)` | empyrical·vectorbt 등 본 수집 미포착 후보의 발굴 허브. 단일 기법 아닌 '다음 탐색 진입점' — 채택 전 개별 라이브러리 직접 검증 필요. |

## 📝 메모
- **미검증 항목**: 없음 — 12개 수집 자료 중 본 노트 매핑에 등재된 11개 모두 verified=true (제목 ✅). (자료 JSON 12건 중 매핑 JSON은 11건 — `freqtrade-strategies`는 자료·매핑 양쪽 존재, 누락 자료 없음.)
- **진짜 훔칠 가치 ①(포트폴리오층)**: 우리는 correlation_guard가 '차단(block)'까지만 — 리스크 기여도 균등 배분(risk-parity, convexfi/riskparity.py·Riskfolio-Lib)과 covariance-aware 다변량 Kelly(thk3421/KellyPortfolio)로 '비중 조절(allocate)' 한 층 위 일반화가 미보유 영역. 현재 kelly_sizing은 심볼별 독립(공분산 항 grep 0건). portfolio_allocation·position_sizing = codex_required → 공식 대조 필수.
- **진짜 훔칠 가치 ②(리스크 메트릭 SSOT)**: Risk of Ruin·Calmar·Ulcer·CVaR/CDaR가 engine/ 어디에도 없음(grep 0건, aibrain/research 노트에만 등장). 우리는 PF/MDD/Sharpe/win_rate/expectancy/payoff까지만(engine/infra/backtest/metrics.py). quantstats/PyPortfolioOpt 공식 차용으로 learning loop net-R cohort 검증 언어 확장 — lookahead 무관(공식 정의 대조)이라 안전.
- **추정 안정화 처방**: PyPortfolioOpt의 covariance shrinkage(Ledoit-Wolf/OAS)는 메모상 '엔진간 상관추정 0건/불안정' 갭의 직접 후보. alpha combination(IC√N) 프레임워크와도 연결.
- **차용 금지(정책 충돌)**: passivbot의 마틴게일 그리드 DCA(평단 끌어오기)는 우리 duplicate_position_guard(동일심볼 차단)·물타기 금지 철학과 정면 충돌 → 무관·차용 금지. 'wallet exposure 한도'와 'unstucking(피크대비 낙폭 바닥 사수)' 개념만 참고(kill_switch/일손실 한도·drawdown_damper와 대응).
- **신규 검토 코드 패턴**: freqtrade-strategies의 PSAR(Parabolic SAR) 트레일 변종은 우리 chandelier(ATR) 트레일에 미보유(grep parabolic/psar 매치 없음) → pre_tp_profit_trail '추세-생존 트레일' 비교검토용 코드 패턴만.
- **의존 라이브러리 비권장**: iilunin/crypto-bot은 2022-04 저빈도 유지보수, deps로는 비권장(다중 TP+SL 재조정 패턴만). Riskfolio-Lib는 CVXPY 무거워 통째 도입보다 공식·개념 차용.
- **다음 탐색 진입점**: awesome-quant는 단일 기법 아닌 메타 허브 — empyrical·vectorbt 등 본 수집 미포착 후보를 여기서 직접 확인 후 개별 검증·채택.
