# CRYPTOBOT Pine Script — TradingView 시각화

봇의 11개 시그널 엔진 중 외부 데이터(Funding/CVD tick/Liquidation/BTC.D) 의존 4개를 제외한 **7개 엔진을 단일 Pine Script v6 인디케이터로 구현**.

무료 TradingView 1슬롯에 모두 들어갑니다.

## 설치 (1분)

1. TradingView 차트 열기 (https://www.tradingview.com/chart/)
2. 하단 **Pine Editor** 클릭
3. **새 인디케이터** → 기본 코드 모두 지움
4. [CRYPTOBOT_signals.pine](CRYPTOBOT_signals.pine) 전문 복사 → 붙여넣기
5. 우상단 **저장** → 이름 "CRYPTOBOT Signals"
6. **차트에 추가** 버튼 클릭

끝. 차트에 즉시 시그널이 표시됩니다.

## 권장 사용 환경

| 항목 | 권장 |
|---|---|
| 심볼 | `BINANCE:BTCUSDT.P` (perp) 또는 `BINANCE:BTCUSDT` (spot) |
| 시간봉 | **1h** 또는 **4h** (봇 백테스트 검증 TF) |
| 차트 종류 | 캔들 |

## 입력 옵션 (인디케이터 설정)

| 그룹 | 옵션 | 기본값 | 설명 |
|---|---|---|---|
| 엔진 활성화 | 7개 엔진 체크박스 | 전부 ON | 보고 싶은 엔진만 켜기 (무기 세트 흉내) |
| 공통 필터 | 최소 ADX | 20 | 횡보장 차단 |
| 공통 필터 | 거래량 평균 배수 | 1.2 | 죽은 거래량 시그널 제외 |
| 리스크/TP | SL = ATR × N | 1.5 | 손절 거리 |
| 리스크/TP | TP1 = R:R 1:N | 1.5 | 첫 익절 |
| 리스크/TP | TP2 = R:R 1:N | 3.0 | 큰 추세 익절 |
| 리스크/TP | SL/TP 라인 길이 | 40 | 진입 후 N봉 표시 |
| 시각화 | 5가지 표시 토글 | — | 라벨/박스/배경/EMA/BB 등 |

## 권장 시간봉

| TF | 추천도 | 봇 백테스트 (5년) |
|---|---|---|
| **1h** | ⭐⭐⭐ 최고 | TREND_HUNTER +93% Sharpe 2.05 |
| **4h** | ⭐⭐⭐ 균형 | TREND_HUNTER +20% Sharpe 1.51 |
| 1d | ⭐⭐ 안정 | 거래 적음 |
| 15m / 30m | ⭐ 노이즈 많음 | PF 0.83 |
| 5m 이하 | ❌ 비추 | 5년 -24% |

(대시보드 상단 다중 TF 추세는 차트 TF와 무관하게 항상 15m/1h/4h/1d 표시)

## 무기 세트 빠른 선택 (Preset 드롭다운)

인디케이터 설정 최상단 **🎯 무기 세트** → 드롭다운 선택만으로 자동:

| Preset | 활성 엔진 | 봇 백테스트 |
|---|---|---|
| **CUSTOM** | 아래 개별 체크박스 사용 | — |
| **ALL** | 전부 7개 | +77% (1h) |
| **TREND_HUNTER** ⭐ | TrendPullback + Breakdown + ElliottWave + VWAP | **+93% (1h)** 챔피언 |
| **SWING_LORD** | TrendPullback + ElliottWave + Fibonacci | +82% (1h) |
| **SCALP_KING** | VolatilityContraction + MomentumBurst + VWAP | -8% (1h) ❌ |
| **DIVERGENCE_PACK** | Fibonacci + MomentumBurst | +8% (1h) |
| **CORE** | TrendPullback + Breakdown | +79% (1h) |

CUSTOM 선택 시 아래 7개 개별 토글이 활성화됩니다.

## 표시되는 시각 요소 (기본값은 깔끔하게 설정됨)

**기본 ON (필수 정보만):**
| 요소 | 의미 |
|---|---|
| △ 초록 (캔들 아래) | LONG 진입 시그널 |
| ▽ 빨강 (캔들 위) | SHORT 진입 시그널 |
| 라벨 약어 | TR / BR / BB / FIB / MOM / EL / VW (엔진 종류) |
| 파란 가로선 (8봉) | 진입가 |
| 빨강 점선 (8봉) | SL (손절) |
| 초록 점선 (8봉, 얇음) | TP1 (R:R 1:1.5) |
| 초록 점선 (8봉) | TP2 (R:R 1:3) |
| 노란 EMA50 | 추세선 |

**기본 OFF (지저분 방지, 필요 시 켜기):**
| 요소 | 의미 |
|---|---|
| 빨강/초록 박스 | 위험 / 익절 영역 (진입 8봉간) |
| 배경 연초록/빨강/회색 | 장세 BULL / BEAR / RANGE |
| EMA20 (주황) | 빠른 추세선 |
| BB (파랑) | 볼린저밴드 상하단 |
| VWAP (시안) | 거래량 가중 평균가 |
| 일목구름 | 일목균형표 SpanA/B |

**연속 시그널 방지:**
- 같은 엔진은 **5봉** 안에 재발화하지 않음 (cooldown)
- 동일 엔진 연속 라벨 누적 방지로 차트가 훨씬 깔끔

라벨 약어 매핑:
- **TR** = TrendPullback / **BR** = Breakdown
- **BB** = BB Squeeze / Breakdown
- **FIB** = Fibonacci Golden Pocket
- **MOM** = MomentumBurst
- **EL** = ElliottWave
- **VW** = VWAP Reclaim/Rejection

라벨 형태: `▲ TR L\n81,961.99` (롱 / 숏 / 진입가 함께 표시)

## 📊 시장 흐름 대시보드 (오른쪽 상단)

차트 우상단에 시장 종합 상태 테이블이 자동 표시됩니다.

| 행 | 의미 |
|---|---|
| **종합 판정** | "롱 강세" / "롱 우세" / "중립" / "숏 우세" / "숏 강세" |
| 종합 점수 | -14 ~ +14 합산 점수 |
| 장세 (현 TF) | 현재 시간봉 기준 BULL / RANGE / BEAR |
| 15m 추세 | 15분봉 EMA20 vs EMA50 |
| 1h 추세 | 1시간봉 추세 |
| 4h 추세 | 4시간봉 추세 |
| 1d 추세 | 일봉 추세 |
| ADX + DI | 추세 강도 + 방향 |
| NDX 4h | 나스닥 100 추세 + 등락률 |
| RSI(14) | 과매수/과매도 상태 |

**색상 코딩:** 초록 = bull / 빨강 = bear / 회색 = range·중립

**종합 점수 산식 (±14 만점):**
- 15m: ±1 / 1h: ±2 / 4h: ±3 / 1d: ±3 (총 ±9)
- 현 TF 장세: ±2
- ADX +DI/-DI: ±1
- NDX (선택): ±2

**판정:**
- ≥+6: 롱 강세 (모든 TF 일치) / ≥+3: 롱 우세
- ≤-6: 숏 강세 / ≤-3: 숏 우세
- -2 ~ +2: 중립 (관망 권장)

**옵션:**
- 대시보드 위치 (top_right / top_left / bottom_right 등)
- NDX 포함 여부 (해외 지수 데이터 안 보이면 OFF)

## 💡 TF별 추천 세트 메모 (좌하단 작은 표)

차트 한 구석에 봇 백테스트 기반 TF별 추천 세트가 자동 표시됩니다.

| TF | 추천 세트 | 백테스트 결과 |
|---|---|---|
| 5m | 비추 ❌ | 5년 -24% |
| 15m / 30m | 노이즈 ⚠️ | -3 ~ -10% |
| **1h** | **TREND_HUNTER** ⭐ | **+93% Sharpe 2.05** |
| **4h** | **TREND_HUNTER** ⭐ | **+20% Sharpe 1.51** |
| 1d | CORE (제한적) | +5% 거래 45건 |
| 1w | 장기 참고 | 거래 희소 |

**현재 차트 TF는 노란색으로 자동 강조됩니다.** 차트를 5m으로 바꾸면 "5m 비추" 행이, 1h로 바꾸면 "1h TREND_HUNTER" 행이 강조.

**옵션:**
- 메모 위치 (bottom_left / bottom_right / top_left 등 — 대시보드와 겹치지 않게)
- 표시 ON/OFF (`showTfHint`)

## 포함된 7개 엔진

| # | 엔진 | 진입 컨셉 |
|---|---|---|
| 1 | **TrendPullback** | 1h 추세 + 15m EMA20 눌림 (롱) |
| 2 | **Breakdown** | 1h 하락 + 15m EMA20 이탈 (숏) |
| 3 | **VolatilityContraction** | BB squeeze + 분출 + 거래량 폭증 (양방향) |
| 4 | **FibonacciPullback** | 0.5~0.618 골든 포켓 + ADX≥25 (양방향) |
| 5 | **MomentumBurst** | MACD 0선 돌파 + Stoch 골든크로스 + 거래량 1.3배 (양방향) |
| 6 | **ElliottWave (간이)** | 최근 N봉 1-2파 패턴 검출 (양방향) |
| 7 | **VWAPReclaim** | VWAP 돌파 + 추세 일치 (양방향) |

봇과의 차이:
- 봇 11개 중 7개 (Funding/CVD/Liquidation/BTC.D 의존은 제외)
- 봇은 한 봉당 점수 1위만 채택 → Pine은 우선순위 폴백으로 1개 선택
- 봇의 등급 차등 레버리지 / 무기 세트 자동 선택은 Pine으로는 시각화 안 됨

## 알람 (선택)

무료 TradingView도 알람 만들 수 있습니다 (Webhook은 유료, 사운드/푸시는 무료):

1. 우상단 **시계 모양 아이콘 (알람)** 클릭
2. 조건: "CRYPTOBOT Signals" → "CRYPTOBOT LONG" 또는 "CRYPTOBOT SHORT"
3. 알림 방식: 푸시 / 사운드 / 이메일 등 선택
4. 저장

시그널 발생 시 모바일 푸시로 받음.

## 한계 (봇 대비)

| 항목 | 봇 | Pine Script |
|---|---|---|
| 시그널 엔진 | 11개 | 7개 |
| 외부 데이터(BTC.D, 김프, basis, funding tick, 청산) | ✅ | ❌ |
| 등급 차등 레버리지 (A+/A/B → 10x/7x/5x) | ✅ | ❌ |
| TP 동적 trailing (A+ Donchian) | ✅ | 단순 fixed만 |
| 자동 진입·청산 | ✅ | ❌ (수동) |
| 무기 세트 자동 선택 | ✅ (--preset CLI) | 입력 옵션 수동 토글 |
| 검수된 백테스트 | ✅ (TREND_HUNTER 5년 +90%) | 별도 검증 필요 |

## 봇 ↔ Pine Script 이중 유지보수

봇의 시그널 룰이 바뀌면 Pine Script도 따로 수정 필요. 변경 시:
- `engine/decide/signal/*.py` 룰 수정 → 백테스트 회귀 검증
- 같은 룰을 [CRYPTOBOT_signals.pine](CRYPTOBOT_signals.pine) 해당 섹션에 반영
- TradingView Pine Editor에서 저장 → 차트 새로고침

## 관련 봇 모듈

| Pine Script 엔진 | 봇 원본 모듈 |
|---|---|
| TrendPullback | `engine/decide/signal/trend_pullback.py` |
| Breakdown | `engine/decide/signal/breakdown_signal.py` |
| VolatilityContraction | `engine/decide/signal/volatility_contraction.py` |
| FibonacciPullback | `engine/decide/signal/fibonacci_pullback_signal.py` |
| MomentumBurst | `engine/decide/signal/momentum_burst_signal.py` |
| ElliottWave | `engine/decide/signal/elliott_wave_signal.py` |
| VWAPReclaim | `engine/decide/signal/vwap_reclaim_signal.py` |

봇 룰 변경 시 위 파일과 Pine Script 동기화 필요.
