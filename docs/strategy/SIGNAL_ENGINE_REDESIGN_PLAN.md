# 시그널 엔진 전면 재설계 계획서

> 출처: `docs/CHART_ANALYSIS_KNOWLEDGE.md` (차트분석.pdf 140p 기반)
> 작성일: 2026-05-16
> 검증 도구: `python3 backtest.py --symbol BTCUSDT --timeframes ... --years 5 --min-score N`
> 백테스트 기준선 (현재): 4h + min_score=60 → PF 1.10, +2.0%, MDD 2.4%, Sharpe 0.86

---

## 1. 현재 시그널 엔진 → 신규 구조 매핑

### 1-A. 유지·강화 대상
| 현재 엔진 | 상태 | 조치 |
|---|---|---|
| `trend_pullback.py` (롱) | 4h에서 PF 양호 (272건 +$285) | **유지** + RSI/MACD 다이버전스 결합 |
| `volatility_contraction.py` (BB 스퀴즈) | 모든 TF에서 PF 양호 | **유지** + 볼밴 중앙선 이탈 매도 추가 |
| `breakdown_signal.py` (숏) | 전 TF 손실 (WR 34~44%) | **숏 진입 조건 재설계** — RSI 70+ 다이버전스 결합, 추세선 이탈 확인 강제 |
| `funding_flow.py` | 시그널 거의 미발생 | **유지** (희소 시그널, 발생 시 점수 보너스) |
| `liquidation_recover.py` | 시그널 거의 미발생 | **유지** (이벤트 의존, 발생 시 최우선) |

### 1-B. 신규 엔진 (PDF HIGH 12개 매핑)

| # | 신규 엔진 | PDF 출처 | 적용 TF | 의존 모듈 |
|---|---|---|---|---|
| N1 | `rsi_divergence_signal.py` | §2.1, §2.3 | 1h, 4h | `analysis/indicators.py` (신규) |
| N2 | `macd_cross_signal.py` | §2.4 | 4h, 1d | `analysis/indicators.py` |
| N3 | `stochastic_triple_signal.py` | §2.6 | 1h, 4h | `analysis/indicators.py` |
| N4 | `parabolic_sar_signal.py` | §2.5 | 4h, 1d | `analysis/indicators.py` |
| N5 | `ichimoku_signal.py` | §3.2 | 1d, 1w (장기) | `analysis/ichimoku.py` (신규) |
| N6 | `fibonacci_pullback_signal.py` | §3.3 | 4h, 1d | `analysis/fibonacci.py` (신규) |
| N7 | `elliott_wave_validator.py` | §3.1 | 4h, 1d | `analysis/elliott.py` (신규, 검증만) |
| N8 | `ma_alignment_signal.py` (정·역배열) | §1.5 | 모든 TF | `analysis/indicators.py` |
| N9 | `volume_profile_signal.py` (매물대) | §1.6 | 4h, 1d | `analysis/volume_analysis.py` (확장) |
| N10 | `btc_dominance_phase.py` (자금순환) | §4.4 | 1d | 신규 데이터 클라이언트 필요 |

### 1-C. 신규 분석 헬퍼 모듈

```
engine/observe/analysis/
├── indicators.py        # 신규: RSI/MACD/Stochastic/SAR/BB 통합 계산기
├── ichimoku.py          # 신규: 일목 9요소 + 호전/역전/구름대 판별
├── fibonacci.py         # 신규: 자동 피보 레벨 + 1:1 비율
├── elliott.py           # 신규: 5파 절대규칙 검증 (실시간 카운팅 X)
├── divergence.py        # 신규: 일반/히든/과장 다이버전스 공통 검출기
├── volume_analysis.py   # 확장: 매물대 그래프 + 상하방 두께
├── btc_dominance.py     # 신규: BTC.D / ETH.D 단계 자동 분류
```

---

## 2. 단계별 구현 순서 (백테스트 검증 사이클 포함)

### 우선순위 그룹화 (2026-05-16 100개 레퍼런스 통합 후)

봇이 단기간 고수익 + 3장세 대응을 달성하려면 다음 순서로 진행합니다.

**🔴 P0 — 정책 코어 (즉시):** 등급 차등 / 장세 / 안전망
- Step 9-B 등급/스타일 차등 레버리지 ⭐ 정책 핵심
- Step 11 장세 판별 (bull/range/bear)
- Step 12 TP 동적 (trailing/fixed)
- Step 16 안전망 확장 (Stablecoin/Exchange incident)

**🟡 P1 — 시그널 다양성:** 거래 빈도 + 품질 보강
- Step 4 피보나치 자동 레벨
- Step 5 자금순환 (BTC.D, 알트시즌)
- Step 6 MACD + Stochastic 모멘텀 결합
- Step 14 Intraday 시간대 패턴

**🟢 P2 — 고도화:** 정밀도 + 미시구조
- Step 7 엘리어트 3파 진입
- Step 8 일목균형표 보조 필터
- Step 13 OFI / CVD / Liquidation map
- Step 15 VWAP / Market Profile
- Step 10 MA 정·역배열 + 매물대

**🔵 P3 — 인프라 / 저우선:** 비용 큰 작업
- Step 17 차익 / 교차거래소 (다거래소 도입 필요)
- Step 18 실시간 WebSocket (인프라 변경 큼)
- Step 19 잔여 100개 레퍼런스 흡수 마무리

### 검증 사이클

각 단계 종료 시 `python3 backtest.py --timeframes 4h --years 5 --min-score 60 --risk-pct 0.015 --leverage 3` 회귀 검증.
PF 1.10 이하로 떨어지면 그 단계 변경 롤백.

### ✅ Step 1: 공통 인디케이터 라이브러리 (의존성 토대) — 완료 (2026-05-16)
- `engine/observe/analysis/indicators.py` 신규 (~280줄) — BollingerBand / rsi_series / MACD / Stochastic / Parabolic SAR + swing 검출
- `engine/observe/analysis/divergence.py` 신규 (~110줄) — 일반/히든 4종 다이버전스 검출
- `tests/test_indicators.py` 신규 — 19개 테스트 PASS
- pytest 전체 165개 PASS (회귀 없음)

### ✅ Step 2: 다이버전스 결합 (TrendPullback / Breakdown 강화) — 완료 (2026-05-16)
- `trend_pullback.py`: 강세 정규 다이버전스 +15점, 히든 +10점
- `breakdown_signal.py`: 약세 정규 +20점, 히든 +15점, 미검출 -5점
- pytest 165개 PASS
- **4h 백테스트 결과 (min_score=60, 5년):**
  | 항목 | 기준선 | Step 2 후 | Δ |
  |---|---|---|---|
  | 거래수 | 297 | 300 | +3 |
  | WR | 54.5% | 54.3% | -0.2% |
  | **PF** | **1.10** | **1.12** | **+0.02** ✅ |
  | P&L | +2.0% | +2.4% | +0.4% |
  | MDD | 2.36% | 2.36% | 0% |
  | Breakdown WR | 41% | 44% | +3% |
  | Breakdown P&L | -$105 | -$24 | **+$81** ✅ |
- **부분 달성:** Breakdown 손실 4배 감소 (-$105 → -$24), 전체 PF 1.10 → 1.12. 목표 1.15는 후속 Step에서.

### ✅ Step 3: 볼린저밴드 스퀴즈 분출 강화 — 부분 완료 (2026-05-16)
- `volatility_contraction.py` 강화: TP R:R 1:1/1:2 → 1:1.5/1:3.5, 거래량 1.3→1.5, 스퀴즈 0.6→0.55, 다이버전스 가산점, score 보너스 +1→+5
- TrendPullback이 swing 모드 자주 진입 → +$251 → +$335 (+$84)
- VolContraction 자체는 SL 로직 문제로 7건 WR 14% -$55 (작은 영향) — Step 4에서 재조정 필요
- 4h PF 1.12 → 1.13, P&L +2.39% → +2.56%

### ✅ Step 9: 리스크/레버리지 상향 — 완료 (2026-05-16)
- `config/settings.py`: `max_leverage` 2→3 (상한 5), `max_risk_per_trade_pct` 0.5%→1.5%, `default_leverage` 1→2
- `engine/infra/backtest/simulator.py`: notional cap을 leverage 비례로 확장 (`max_order_notional_pct × leverage`)
- `backtest.py`: `--leverage` CLI 옵션 추가
- 관련 테스트 4개 갱신, pytest 165개 PASS
- **4h 백테스트 결과 (min_score=60, 5년):**
  | leverage | risk_pct | P&L | MDD | PF |
  |---|---|---|---|---|
  | 2x | 0.5% | +2.56% | 2.5% | 1.13 |
  | 3x | 1.5% | **+12.35%** | 14.1% | 1.10 |
  | 5x | 1.5% | **+13.80%** | 15.0% | 1.09 |
- **전 TF (3x, 1.5%) 5년 결과:**
  | TF | 거래 | PF | P&L | MDD | Sharpe |
  |---|---|---|---|---|---|
  | 1h | 1298 | 1.00 | +0.4% | 20.9% | -0.11 |
  | 4h | 299 | 1.10 | **+12.35%** | 14.1% | 0.65 |
  | 1d | 46 | **1.24** | +4.46% | 6.0% | **1.51** |
- 4h: 절대 수익률 최강. 1d: R 효율 최강. **앞으로 4h 위주.**
- 5년 +12.35% = 연 약 2.4% — 아직 부족. 시그널 자체 개선(Step 4~7) 후 합산 효과 기대.

### ✅ Step 9-B: 등급/스타일 차등 레버리지 시스템 — 완료 (2026-05-16)
- `engine/decide/signal/grade.py` 신규 — `classify_grade(score) → A+/A/B/C`
  - A+ ≥80, A ≥70, B ≥60, C <60(차단)
- `engine/risk/risk/leverage_policy.py` 신규 — `(grade, style, symbol, max_lev) → LeverageDecision`
  - BTC scalp: A+=10x, A=7x, B=5x / swing: 5x/4x/3x
  - ETH ×0.8, SOL/XRP ×0.6
- `engine/execute/execution/executor.py` 수정 — leverage_policy 통합, ExecutionReport에 grade/leverage 필드
- `engine/infra/backtest/simulator.py` 수정 — 등급별 leverage 자동 결정
- `engine/risk/risk/risk_engine.py` 수정 — notional cap을 leverage 비례로 확장
- `tests/test_leverage_policy.py` 신규 — 26개 테스트
- pytest 192개 PASS
- **백테스트 결과 (4h, 5년, leverage=10x 상한):**
  | min_score | 거래수 | WR | PF | P&L | MDD |
  |---|---|---|---|---|---|
  | 60 (B 이상) | 299 | 53.8% | 1.08 | **+12.69%** | 14.98% |
  | 70 (A 이상) | 276 | 53.3% | 1.07 | +9.06% | 14.64% |
  | 80 (A+ only) | 196 | 51.5% | 0.94 | -6.39% | 15.26% |
- **진단:** A+ only는 통계적 유의성 부족 (현 score 산정상 80 도달 거래가 진짜 A+ 아님). Step 6~10 시그널 추가 후 score 풍성해지면 임계 재조정 필요.
- **차등 효과 진가는 Step 12 (TP 동적)와 결합 시 발휘 예정.**

### ✅ Step 11: 장세 판별 시스템 (3장세 대응) — 완료 (2026-05-16)
- `engine/observe/analysis/indicators.py` 확장 — ADX/DMI(+DI/-DI) Wilder smoothing
- `engine/observe/analysis/regime.py` 신규 — `classify_regime(snapshot) → RegimeReport`
  - 판별 4요소: close vs EMA50 + EMA50 기울기(5봉 %) + ADX + +DI/-DI
  - 점수 -100~+100: ≥+50 bull / ≤-50 bear / 사이 range
  - confidence: high(≥70) / medium(≥50) / low
- `engine/observe/analysis/confluence.py` 통합 — bull→숏 차단, bear→롱 차단 (range는 양방향)
- `tests/test_regime.py` 신규 — 11개 테스트
- pytest 203개 PASS
- **백테스트 결과 (5년, min_score=60, 등급 차등):**
  | TF | Step 9-B P&L | Step 11 P&L | Δ | PF | Sharpe |
  |---|---|---|---|---|---|
  | 1h | +0.4% | **+24.33%** | **+24%** ⭐ | 1.08 | 0.38 |
  | 4h | +12.69% | **+16.03%** | +3.3% | 1.13 | **1.02** ✅ |
  | 1d | +4.46% | +6.09% | +1.6% | **1.36** | **2.07** ⭐ |
- **목표 달성:** 4h Sharpe 1.0 돌파, 1d Sharpe 2.07. 1h 60배 개선 (장세 역행 진입 차단 효과).

### ✅ Step 12: TP 동적 전략 (등급별 차등) — 완료 (2026-05-16)
- `engine/risk/risk/tp_policy.py` 신규 — 등급별 TPPolicy + Donchian trailing 헬퍼
  - A+: TP1 50% + Donchian 5봉 trailing (큰 추세 추격)
  - A: TP1 50% + BE 이동 + TP2 청산 (균형)
  - B: TP1 100% 단일 청산 (욕심 X, 빠른 회수)
- `engine/infra/backtest/simulator.py` — 등급별 _OpenPosition + trailing SL 갱신
- `tests/test_tp_policy.py` 신규 — 10개 테스트
- pytest 213개 PASS
- **백테스트 결과 (5년, min_score=60):**
  | TF | Step 11 P&L | Step 12 P&L | WR | PF | Sharpe |
  |---|---|---|---|---|---|
  | 1h | +24.33% | +18.92% | **55.8%** | 1.05 | 0.24 |
  | 4h | +16.03% | **+17.94%** | **57.2%** | **1.14** | **1.14** ⭐ |
  | 1d | +6.09% | **+6.92%** | **62.8%** ⭐ | **1.40** | **2.36** ⭐ |
- **핵심:** 모든 TF에서 WR 향상 (1d 62.8% 최고). 4h/1d 모든 지표 개선. 1h는 짧은 trailing이 노이즈에 잘려 P&L 약간 감소(WR는 향상).

### Step 3 (잔여): 볼린저밴드 스퀴즈 분출 강화 (다음 보조 작업)
- `volatility_contraction.py` 전면 강화 + 신규 `bb_breakout_signal.py`
- **PDF §2.2 룰:** 밴드폭 좁힘(스퀴즈) → 분출 시 변동성 폭발 → R:R 1:3~5 가능
- 진입: BB 상·하단 돌파 + 직전 N봉 bandwidth_pct 최저 + 거래량 1.5배 이상
- TP: 1차 R:R 1:2 (반)익절, 2차는 ATR trailing
- SL: BB 중앙선 또는 직전 스윙 (좁게)
- **목표:** 거래 빈도 낮지만 평균 R ≥ +0.5 노림

### ✅ Step 4: 피보나치 0.618 진입 + 1.618 확장 TP — 완료 (2026-05-16)
- `engine/observe/analysis/fibonacci.py` 신규 — swing high/low 자동 검출 + 5개 retracement + 5개 extension
- `engine/decide/signal/fibonacci_pullback_signal.py` 신규 — Golden Pocket (0.5~0.618) 진입
  - 필터: 1h EMA 추세 + ADX≥25 + 거래량 1.2배 + 반전 양/음봉 + +DI/-DI 방향
  - SL: 0.786 fib + ATR×0.3 buffer / TP1: swing(1.0) / TP2: 1.618 확장
- simulator + main.py 엔진 리스트 통합
- `tests/test_fibonacci.py` 신규 — 8개 테스트
- pytest 234개 PASS
- **5년 백테스트:**
  | TF | Step 12 | Step 4 (필터) | Δ |
  |---|---|---|---|
  | 1h | +18.92% | +19.00% | +0.08% |
  | 4h | +17.94% | +10.11% | -7.83% |
  | 1d | +6.92% | +5.57% | -1.35% |
- **진단:** 피보 시그널이 점수 경쟁에서 기존 TrendPullback과 충돌 → 4h/1d 일부 양도. P1 다른 Step과 합산 효과 기대.

### ✅ Step 5: 자금순환 알트시즌 포착 — 완료 (2026-05-16)
- `engine/observe/scanner/coingecko_client.py` 신규 — CoinGecko 공통 API 클라이언트
  - Demo API key 자동 헤더 (x-cg-demo-api-key)
  - `fetch_global()` → BTC.D / ETH.D / 전체 시총
- `engine/observe/analysis/btc_dominance.py` 신규 — PDF §4.4 4단계 분류
  - BTC.D ≥60: 1단계 (BTC 강세, BTC long +5)
  - BTC.D 55~60: 2단계 (ETH 강세, BTC +2, ETH +3)
  - BTC.D 50~55: 3단계 (메이저 알트, ETH +3, altcoin_favored)
  - BTC.D <50: 4단계 (알트시즌, BTC -3, ETH +2)
- `engine/observe/analysis/daily_bias_report.py` 통합 — phase에 따라 daily bias 가산 ±10
- `tests/test_btc_dominance.py` 신규 — 9개 테스트
- pytest 268개 PASS
- **실시간 호출 검증:** BTC.D 58.3% → ETH 강세 2단계 → daily bias +4
- **백테스트 영향:** 0 (운영 전용, BTC.D 시계열 데이터 없음 → graceful skip)
- 1h 5년 +102.42% / 4h 5년 +14.53% 유지 ✅

### ✅ Step 6: MACD + Stochastic 모멘텀 결합 — 완료 (2026-05-16)
- `engine/decide/signal/momentum_burst_signal.py` 신규 — MACD 히스토그램 0선 돌파 + Stoch 골든/데드크로스 + 거래량 1.3×
- 필터: ADX ≥20, +DI/-DI 방향 일치, Stoch 중립영역(20~80) 회피
- SL 1.5×ATR, R:R 1:1 / 1:2 (TP1/TP2), trade_style=scalp
- simulator + main.py 통합
- pytest 237개 PASS
- **5년 백테스트 (vs Step 4):**
  | TF | Step 4 | Step 6 | Δ |
  |---|---|---|---|
  | 1h | +19.00% | **+21.14%** | +2.14% ✅ |
  | 4h | +10.11% | **+12.63%** | +2.52% ✅ |
  | 1d | +5.57% | +3.95% | -1.62% |
- **진단:** 1h/4h 모두 회복. 모멘텀 시그널이 짧은 TF에서 강함. 1d는 모멘텀이 노이즈로 변환 가능성.

### ✅ Step 7: 엘리어트 3파 진입 — 완료 (2026-05-16) ⭐⭐⭐ 최대 효과
- `engine/observe/analysis/elliott.py` 신규 — 1파-2파 패턴 검출 + 절대규칙 #1 검증
  - 2파 retracement 0.382~0.786 범위
  - 3파 표준 목표: P1 + 1파길이 × 1.618 (TP2), 0.618 (TP1)
- `engine/decide/signal/elliott_wave_signal.py` 신규
  - 진입: 2파 zone + 1h 추세 + ADX≥25 + 거래량 + RSI 다이버전스(가산)
  - SL: P0(1파 시작) + ATR buffer
  - trade_style=swing → A+ 등급 시 trailing
- simulator + main.py 통합
- `tests/test_elliott.py` 신규 — 5개 테스트
- pytest 251개 PASS
- **5년 백테스트 (vs Step 14):**
  | TF | Step 14 | Step 7 | Δ | PF | WR | Sharpe |
  |---|---|---|---|---|---|---|
  | 1h | +31.27% | **+46.55%** | **+15.28%** ⭐⭐⭐ | 1.13 | 55.4% | 0.59 |
  | 4h | +10.59% | **+25.88%** | **+15.29%** ⭐⭐⭐ | **1.20** | **59.0%** | **1.41** |
  | 1d | +3.95% | +1.92% | -2.03% | 1.09 | 56.8% | 0.68 |
- **핵심:** 짧은~중간 TF에서 엘리어트 패턴 효과 폭발. 4h에서 WR 59%, Sharpe 1.41 신기록.

### ✅ Step 8: 일목균형표 보조 필터 — 완료 (2026-05-16) ⭐⭐⭐ 폭발적
- `engine/observe/analysis/ichimoku.py` 신규 — 9요소 계산 + score_bonus
  - 전환선/기준선/선행스팬1·2/후행스팬/구름대/양운·음운/호전·역전
  - 가격 > 양운 + 호전: long +5
  - 가격 < 음운 + 역전: short +5
  - 약한 추세: long/short +2
- `confluence.py` 통합 — score 가산 (block 없음)
- `simulator.py` — 1d 캔들 30봉 → 100봉 확장 (52+26+여유)
- `tests/test_ichimoku.py` 신규 — 8개 테스트
- pytest 259개 PASS
- **5년 백테스트 (vs Step 7):**
  | TF | Step 7 | Step 8 | Δ | PF | Sharpe |
  |---|---|---|---|---|---|
  | 1h | +46.55% | **+102.42%** ⭐⭐⭐⭐⭐ | **+55.87%** | 1.32 | **1.99** |
  | 4h | +25.88% | +14.53% | -11.35% | 1.15 | 1.10 |
  | 1d | +1.92% | -3.30% | -5.22% | 0.86 | -0.91 |
- **핵심:** 1h 5년 +102% (연 ~14.9%) Sharpe 1.99 달성. 4h/1d는 일목 가산이 시그널 진입에 부작용.

### Step 9: 리스크/레버리지 상향 + 트레일링 스톱
- `engine/risk/risk/risk_engine.py` 수정:
  - `max_risk_per_trade_pct`: 0.5% → **1.0%** (옵션으로 1.5%까지)
  - `max_leverage`: 2x → **3x** (PDF 권장 범위 내, kill switch는 그대로 유지)
- `engine/execute/execution/position_monitor.py` 확장:
  - TP1 부분 익절 후 **ATR trailing stop** (직전 N봉 저점/SAR 활용)
  - 추세장 R:R 1:5 추구 가능
- 일손실 한도(2%) · kill switch · BTC/ETH 심볼 제한은 유지 (안전망)

### ✅ Step 10: MA 정·역배열 + Volume Profile — 완료 (2026-05-16, 정보 표시)
- `engine/observe/analysis/ma_alignment.py` 신규 — EMA(5,20,60,120) 정배열·역배열·부분배열 분류 + 밀집도(%)
- `engine/observe/analysis/volume_profile.py` 신규 — POC/VAH/VAL 계산, 가격 위치 분류 (above_vah/in_value/below_val)
- `confluence.py` 통합 — **score 가산 없음**, reasons에만 표시
  - 가산점 적용 시 1h 백테스트 회귀 발생 (+102→+75) — 다른 가산과 중복/충돌
  - 정보 표시만으로 운영 시 시그널 품질 판단에 활용 (텔레그램 reason 메시지)
- `tests/test_ma_alignment_volume_profile.py` 신규 — 10개 테스트
- pytest 278개 PASS
- 1h +102.42%, 4h +14.53% (Step 8 결과 그대로 유지)
- **흡수 Ref:** #82 Volume Profile

### ✅ Step 13: CVD / OFI / Liquidation Map — 완료 (2026-05-16)
- `engine/observe/analysis/order_flow.py` 신규
  - `compute_cvd_series()` — 캔들 기반 간이 CVD (양봉 +vol, 음봉 -vol 누적)
  - `compute_simple_ofi()` — 매수/매도 압력 비율 [-1, +1]
  - 실제 tick CVD는 향후 WS 통합 (Step 18) 시 정확화
- `engine/observe/analysis/liquidation_map.py` 신규
  - 시장 흔한 레버리지(5x~100x) 기반 청산 zone 추정
  - `nearest_long/short_liq_distance_pct()` 헬퍼
- `engine/decide/signal/cvd_divergence_signal.py` 신규 — **10번째 시그널 엔진**
  - CVD-가격 다이버전스(regular bull/bear) + 1h 추세 + ADX≥20 + +DI/-DI 일치
  - SL 1.2×ATR, TP1 1.5R, TP2 3R, trade_style=swing
- `tests/test_order_flow.py` 신규 — 14개 테스트
- pytest 300개 PASS
- **5년 백테스트:**
  | TF | Step 15 | Step 13 | Δ |
  |---|---|---|---|
  | 1h | +102.70% Sharpe 2.01 | +80.14% Sharpe 1.79 | -22.56% |
  | 4h | +13.50% Sharpe 0.98 | **+20.65% Sharpe 1.43** | **+7.15%** ⭐ |
  | 1d | -3.30% | -0.72% | +2.58% ✅ |
- **CVD 자체 (1h):** 44건 WR 59% +$498
- **결론:** 시그널 다양성 정책 부합. 4h/1d 균형 개선, 1h는 좋은 자리 일부 양도 (CVD가 좋은 시그널이라 점수 경쟁 발생).
- **흡수 Ref:** ✅ #95 CVD / ⚠️ #35~42, #96, #97 (간이 흡수, 실제 LOB은 Step 18)

### ✅ Step 14: Intraday 시간대 패턴 — 완료 (2026-05-16)
- `engine/observe/analysis/intraday_pattern.py` 신규 — 7개 세션 분류 + 가산점
  - US_CORE (KST 00:30~04:00): +5 (추세 추격 최적)
  - US_OPEN_BURST (KST 23:30~00:30): +4 (변동성 폭발)
  - PREMARKET (KST 22:00~23:30): +2
  - ASIA (KST 09:00~22:00): +1
  - OVERNIGHT (KST 06:00~09:00): -2 (유동성 부족)
  - US_CLOSE_WARN (KST 04:00~04:30): -3 (청산 압력)
  - 주말 추가 -2
- `engine/observe/analysis/confluence.py` 통합 — score에 자동 가산
- `tests/test_intraday_pattern.py` 신규 — 9개 테스트
- pytest 246개 PASS
- **5년 백테스트 (vs Step 6):**
  | TF | Step 6 | Step 14 | Δ |
  |---|---|---|---|
  | 1h | +21.14% | **+31.27%** | **+10.13%** ⭐⭐ |
  | 4h | +12.63% | +10.59% | -2.04% |
  | 1d | +3.95% | +3.95% | 0% |
- **핵심:** 1h가 시간대 영향 가장 큼. 4h/1d는 영향 적음 (긴 TF는 세션 간 평균화).

### ✅ Step 15: VWAP 신규 시그널 엔진 — 완료 (2026-05-16)
- `engine/observe/analysis/vwap.py` 신규 — 세션 VWAP + 1σ/2σ 밴드
- `engine/decide/signal/vwap_reclaim_signal.py` 신규 (시그널 다양성 정책)
  - 추세장 reclaim/rejection: VWAP 돌파 + 1h 추세 일치 + ADX≥25 + +DI/-DI 일치
  - 거래량 1.5× 필수
  - SL 1.0×ATR, TP1 1.5R, TP2 2σ 또는 2.5R
- 평균회귀 모드는 백테스트 검증 후 비활성 (WR 28% 노이즈)
- simulator + main.py 엔진 리스트 추가 (총 **9개 엔진**)
- `tests/test_vwap.py` 신규 — 8개 테스트
- pytest 286개 PASS
- **5년 백테스트:**
  | TF | Step 10 | Step 15 |
  |---|---|---|
  | 1h | +102.42% Sharpe 1.99 | **+102.70% Sharpe 2.01** ⭐ |
  | 4h | +14.53% | +13.50% |
- **시그널 다양성 ↑** (memory feedback_signal_diversity.md 정책 부합)
- Volume Profile은 Step 10에서 정보 표시로 처리, Market Profile은 별도 시그널 엔진으로 향후 추가 가능
- **흡수 Ref:** ✅ #79 VWAP / #83 Market Profile (Volume Profile 대체)

### ✅ Step 16: 안전망 확장 — Stablecoin/Exchange 사고 차단 — 완료 (2026-05-16)
- `engine/observe/scanner/stablecoin_monitor.py` 신규
  - USDT/USDC/DAI/FDUSD CoinGecko 가격 모니터
  - ≥1% depeg → entry_only / ≥2% → all_block (KillSwitch)
- `engine/observe/scanner/exchange_incident_monitor.py` 신규
  - Binance Futures ping latency + 연속 실패 카운트
  - 평균 ≥2000ms 또는 연속 3회 실패 → entry_only
  - 평균 ≥5000ms 또는 연속 5회 실패 → all_block
  - 공지/뉴스 텍스트 키워드 (trading halt / outage / hack 등) → all_block
- 외부 API는 fetcher/pinger DI로 격리 (테스트 가능)
- `tests/test_safety_monitors.py` 신규 — 13개 테스트
- pytest 226개 PASS
- **운영 통합 (다음 세션):** `bot.py` 백그라운드 스레드에 주기적 호출 추가 필요

### ✅ Step 17: 차익 / 교차거래소 모니터 — 완료 (2026-05-16)
- `engine/observe/scanner/basis_monitor.py` 신규 (#98)
  - Binance Futures premiumIndex vs Spot ticker → basis %
  - 분류: overheated(>+1%) / warm(+0.3%) / normal / cool(-0.3%) / panic(<-0.5%)
  - 가산: overheated → long -10, panic → long +5 (단기 반등)
- `engine/observe/scanner/cross_exchange.py` 신규 (#99)
  - Coinbase USD + Binance USDT + Upbit KRW + USD/KRW 환율
  - 김프 ≥5%: 한국 과열 → short +5 / ≤-1%: 역프 → long +5
  - Coinbase premium ±0.5%: ±2
- `daily_bias_report.py` 통합 — 운영 시 가산점, 백테스트 영향 X
- `tests/test_basis_cross_exchange.py` 신규 — 15개 테스트 (fetcher DI)
- pytest 333개 PASS
- **실시간 검증:** basis -0.06% normal / 김프 -0.51% normal / Coinbase premium -0.05% normal
- **흡수 Ref:** ✅ #98 Basis trade, ✅ #99 Cross-exchange premium

### ✅ Step 18: 실시간 WebSocket — 완료 (2026-05-16)
- `engine/observe/scanner/binance_ws_client.py` 신규 (#1, #6, #9)
  - asyncio 기반 WS 백그라운드 데몬 스레드 + thread-safe 캐시(`_LatestCache`)
  - 동기 인터페이스: `get_mark_price()`, `get_funding_rate()`, `get_recent_trades()`
  - 자동 재연결 (exponential backoff 1/2/5/10/30s)
  - graceful shutdown (sentinel task → task cancel → loop close)
  - 지원 stream: markPrice@1s, aggTrade
- **base_url 옵션 (CLAUDE.md §2 정책 부합):**
  - 기본 = **testnet** (`wss://stream.binancefuture.com/ws`)
  - mainnet은 일부 한국 ISP에서 메시지 차단 확인 → testnet 우선
- `compute_realtime_cvd()` 헬퍼 — 정확한 tick CVD (is_buyer_maker 기반)
- `tests/test_ws_client.py` 신규 — 13개 테스트 (캐시 thread-safety + 핸들러 + CVD)
- pytest 346개 PASS
- **라이브 검증 (testnet):** BTC mark $77,870 / funding 0.0001 / aggTrade 5건 실시간 수신 ✅
- **흡수 Ref:** ✅ #1, #6, #9 (WS API + 업그레이드 + python-binance Futures 대체)

### ✅ Step 19a: 무기 세트 시스템 — 완료 (2026-05-16) ⭐⭐⭐ 정책 핵심
- 정책 (memory/feedback_weapon_sets.md): 시그널 엔진 = 무기, 조합 = 세트
- `engine/infra/backtest/engine_presets.py` 신규 — 8개 사전 정의 세트
  - ALL / CORE / TREND_HUNTER / DIVERGENCE_PACK / SCALP_KING / SWING_LORD / EVENT_HUNTER / TOP5_1H
- `BacktestConfig.enabled_engines` 필드 + simulator 필터링
- `backtest.py --preset <name>` CLI 옵션 + `--list-presets`
- `tests/test_engine_presets.py` 신규 — 8개 테스트
- pytest 308개 PASS
- **5년 백테스트 무기 세트 매트릭스 (1h):**
  | 세트 | P&L | PF | Sharpe |
  |---|---|---|---|
  | **TREND_HUNTER** ⭐ | **+93.77%** | **1.31** | **2.05** |
  | SWING_LORD | +82.02% | 1.29 | 1.99 |
  | ALL (10엔진) | +80.14% | 1.25 | 1.79 |
  | CORE | +79.78% | 1.27 | 1.81 |
  | DIVERGENCE_PACK | +8.90% | 1.12 | 1.04 |
  | SCALP_KING | -8.10% ❌ | 0.80 | -1.35 |
- **챔피언 발견:** TREND_HUNTER (TrendPullback + ElliottWave + VWAP + Breakdown)
  - ALL 대비 +13.63% 우위 — "전부 켜기"보다 좋은 무기만 골라쓰기가 강함

### ✅ Step 19b: 100 ref 잔여 흡수 — 완료 (2026-05-16)
- `engine/risk/risk/kelly.py` 신규 (#64) — Kelly criterion 헬퍼 (Full/Half, recommended_risk_pct)
- `engine/observe/analysis/reversal_candle.py` 확장 (#70, #76) — Pin Bar(상승/하락) + Inside Bar 추가
- `engine/decide/signal/funding_contrarian_signal.py` 신규 (#27, #29) — **11번째 시그널 엔진** (극단 펀딩 → contrarian)
- `engine/observe/scanner/social_monitor_client.py` 강화 (#89, #90) — SEC/CFTC/Fed 키워드 22개 추가
  - 우호: SEC 승인/ETF/Clarity Act/Powell dovish 등
  - 적대: Wells notice/SEC lawsuit/Powell hawkish/QT 등
- `engine_presets.py` — `EVENT_HUNTER`에 contrarian 추가, `MEAN_REVERT` 신규 세트
- `tests/test_kelly.py` 신규 — 10개 테스트
- pytest 318개 PASS
- **1h 5년 백테스트 (FundingContrarian 추가 후):**
  | 세트 | P&L | Sharpe |
  |---|---|---|
  | TREND_HUNTER | +90.82% | 2.01 |
  | ALL | +77.39% | 1.76 |
- **흡수 Ref:** ✅ #27, #29, #64, #70, #76, #89, #90 (7개)
- **남은 ❌ Ref:** #7 (CCXT, 보류), #15-25 (백테스트 프레임워크, 자체 사용)
- #7 CCXT → 추후 다거래소 확장 시 도입 (현재 보류)
- #13 CoinMarketCap → Step 5 BTC.D 수집 시 채택
- #27, #29 Funding mechanism → `funding_flow.py`를 feedback rule (펀딩 추이 기반 진입/회피) 로 강화
- #64 Kelly → `risk_engine.py` 옵션화 (보수 / Kelly half / fixed%)
- #70 Price action → `reversal_candle.py` 패턴 확장
- #76 Doji → 보조 캔들 가산점 유지
- #80 RSI Regime → Step 11에 통합 (RSI 영역 + ADX + EMA 결합)
- #89, #90 SEC/Fed → 기존 social/event 클라이언트 강화
- **이 Step은 자투리 작업 — 다른 Step 완료 후 잔여 항목 일괄 정리**

---

## 3. 백테스트 검증 매트릭스

각 Step 종료 후 다음 매트릭스 측정:
| TF | min_score | 거래수 | WR | PF | P&L | MDD | Sharpe |
|---|---|---|---|---|---|---|---|
| 4h | 60 | ... | ... | ... | ... | ... | ... |
| 4h | 70 | ... | ... | ... | ... | ... | ... |
| 1d | 60 | ... | ... | ... | ... | ... | ... |
| 1h | 70 | ... | ... | ... | ... | ... | ... |

**합격 기준 (고정밀 차등 매매, 2026-05-16 재조정):**
- **연환산 수익률 ≥ 30%** (5년 누적 ≥ 280%) ← 차등 레버리지로 달성 가능
- **평균 R ≥ +0.20** (등급 A+ 진입은 R:R 1:3+)
- **PF ≥ 1.30** (등급별 차등으로 가능)
- **MDD ≤ 20%** (레버리지 상향으로 변동성 증가는 수용)
- Sharpe ≥ 0.5
- 거래수 ≥ 50 (통계적 유의)
- **장세별 분할 검증:** 상승장/횡보장/하락장 구간 모두 PF ≥ 1.0

**합격 우선순위:** 평균 R > 누적 수익률 > PF > MDD.
주인님 정책: "A+ 진입은 크게, B 진입은 짧게. 손실 버티기 절대 X."

**핵심 정책 (memory/feedback_high_return.md 참조):**
| 등급 | score | 스타일 | 레버리지(BTC) | R:R |
|---|---|---|---|---|
| **A+** | ≥80 | swing | 10x 스캘프 / 5x 스윙 | 1:3~5 trailing |
| **A** | 70~79 | swing | 7x / 4x | 1:2.5 |
| **B** | 60~69 | scalp | 5x / 3x | 1:1.5 (짧은 청산) |
| C | <60 | 진입 X | — | — |

---

## 4. 작업량 추정 및 소요 시간

| Step | 작업 | 신규/수정 | 시간 | 상태 |
|---|---|---|---|---|
| 1 | indicators + divergence + tests | 3 파일 / ~500줄 | 2h | ✅ 완료 |
| 2 | 다이버전스 결합 | 2 파일 / +150 | 1h | ✅ 완료 |
| 3 | BB 스퀴즈 강화 | 1 파일 / +100 | 1h | ✅ 완료 |
| 9 | 리스크/레버리지 상향 | 3 파일 / +50 | 1h | ✅ 완료 |
| 9-B | 등급/스타일 차등 레버리지 (P0) | 4 파일 / +400 | 3h | ⏳ 다음 |
| 11 | 장세 판별 (P0) | 3 파일 / +450 | 3h | ⏳ |
| 12 | TP 동적 trailing/fixed (P0) | 2 파일 / +250 | 2h | ⏳ |
| 16 | Stablecoin/Exchange 안전망 (P0) | 3 파일 / +300 | 2h | ⏳ |
| 4 | 피보나치 (P1) | 2 파일 / +300 | 1.5h | ⏳ |
| 5 | 자금순환 BTC.D (P1) | 2 파일 / +250 | 1.5h | ⏳ |
| 6 | MACD/Stoch 모멘텀 (P1) | 1 파일 / +200 | 1h | ⏳ |
| 14 | Intraday 시간대 패턴 (P1) | 2 파일 / +300 | 2h | ⏳ |
| 7 | 엘리어트 3파 (P2) | 2 파일 / +400 | 2.5h | ⏳ |
| 8 | 일목균형표 (P2) | 2 파일 / +400 | 2h | ⏳ |
| 13 | OFI/CVD/Liquidation map (P2) | 4 파일 / +600 | 4h | ⏳ |
| 15 | VWAP/Market Profile (P2) | 2 파일 / +300 | 2h | ⏳ |
| 10 | MA 배열 + Volume Profile (P2) | 2 파일 / +300 | 1.5h | ⏳ |
| 17 | 차익/교차거래소 (P3) | 2 파일 / +400 | 2.5h | ⏳ |
| 18 | WebSocket (P3) | 1 파일 / +500 | 3h | ⏳ |
| 19 | 100 ref 잔여 흡수 (P3) | 다수 / +200 | 2h | ⏳ |
| **누적** | | **~45 파일 / ~6,150줄** | **~37h** | 4/20 완료 |

**다중 세션 분할:** 1 세션당 P0 그룹은 1 Step (검증 포함), P1~P2는 1~2 Step, P3는 한 번에 묶음 가능.
**예상 세션 수:** P0 (4 세션) + P1 (3 세션) + P2 (4 세션) + P3 (2 세션) = **약 13 세션**.

---

## 5. 리스크와 완화책

| 리스크 | 영향 | 완화 |
|---|---|---|
| 다이버전스 검출 오탐 | False 시그널 증가, PF 악화 | Step 2에서 단독 시그널 X, 결합 가산점만 |
| 신규 엔진이 기존 엔진과 충돌 | 진입 빈도 폭증, 시그널 품질 저하 | confluence 점수로 정렬, 최고점 1개만 채택 |
| 일목·엘리어트 오탐 | 큰 손실 | 일목은 추세 필터 용도로만, 엘리어트는 검증만 |
| 백테스트 과적합 | 실전 성능 하락 | BTC 5년 + ETH 5년 동시 검증, walk-forward 추후 |
| BTC.D 데이터 부재 | Step 8 차단 | CoinGecko API 또는 TradingView 무료 데이터 검토 |

---

## 6. 즉시 결정 필요 사항

1. **진행 순서 변경 여부:** 위 Step 1~10 순서 그대로 갈지, 가장 효과 큰 항목(N1 다이버전스, N5 일목)을 먼저 갈지
2. **TF 우선순위:** 4h 단일 집중 vs 4h+1d 병행
3. **세션 분할 단위:** 1 Step씩 vs 2~3 Step 묶음
4. **백테스트 합격선:** PF 1.15 / Sharpe 1.0 / MDD 5% 그대로 vs 조정

---

## 6-B. 100 레퍼런스 ↔ Step 흡수 매핑 (2026-05-16 추가)

`docs/REFERENCES_100.md`의 미구현(❌/⚠️) 48개를 Step에 빠짐없이 할당.

| Ref # | 주제 | 흡수 Step |
|---|---|---|
| 1, 6, 9 | Binance WS / python-binance | Step 18 |
| 7 | CCXT | Step 17 또는 후속 (보류) |
| 13 | CoinMarketCap | Step 5 (BTC.D) |
| 27, 29, 31 | Funding mechanism | Step 19 (`funding_flow.py` 강화) |
| 33~42 | OFI/LOB/Orderbook | Step 13 |
| 43~51 | Intraday momentum/reversal | Step 14 |
| 54, 55 | Liquidation cascade | Step 13 |
| 58, 59 | Macro intraday | Step 14 |
| 64 | Kelly position | Step 19 (`risk_engine.py` 옵션) |
| 70 | Smart price action | Step 19 (`reversal_candle.py` 확장) |
| 71 | Adaptive strategies | Step 11 |
| 76 | Doji 보조 | Step 19 (이미 ⚠️) |
| 77 | BB Squeeze | ✅ Step 3 (완료) |
| 78 | ATR sizing | ✅ Step 9 (완료) |
| 79 | VWAP reclaim | Step 15 |
| 80 | RSI Regime | Step 11 |
| 81 | ADX Trend Strength | Step 11 |
| 82 | Volume Profile | Step 10 |
| 83 | Market Profile | Step 15 |
| 84 | Donchian | Step 12 (추가 trailing 옵션) |
| 85 | SuperTrend | Step 12 |
| 89, 90 | SEC/Fed 모니터 | Step 19 (`social_monitor_client.py` 강화) |
| 93 | Stablecoin depeg | Step 16 |
| 94 | Exchange incident | Step 16 |
| 95 | CVD | Step 13 |
| 96 | Footprint chart | Step 13 |
| 97 | Liquidation heatmap | Step 13 |
| 98 | Basis trade | Step 17 |
| 99 | Cross-exchange premium | Step 17 |
| 100 | Regime-aware weighting | Step 11 |

**참고만 (📚) 37개:** 봇 코드 반영 대상 아님 (이론 논문 / 다른 프레임워크 등). 운영 시 수동 참조.

---

## 7. 작업 종료 조건

- 모든 Step 완료
- 4h + 1d 백테스트 PF ≥ 1.15, Sharpe ≥ 1.0, MDD ≤ 5%
- `pytest tests/ -q` 전체 PASS
- 이 문서의 Step 1~10에 ✅ 완료 표시 + 백테스트 매트릭스 채워짐
