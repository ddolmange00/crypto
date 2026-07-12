"""시그널 무기 세트 (Presets) — memory/feedback_weapon_sets.md 정책 구현.

각 세트 = 시그널 엔진 조합. 백테스트 시 활성 엔진 제한 → 세트 효과 측정.

새 엔진 추가 시:
1. ALL 세트에 자동 포함 (`*` 의미)
2. 적절한 카테고리 세트에 추가
3. 신규 카테고리가 필요하면 여기 추가
"""

from __future__ import annotations

# 엔진 ID = 클래스 이름 (simulator의 _engine_id와 동일)
ENGINE_TREND_PULLBACK = "TrendPullbackSignalEngine"
ENGINE_BREAKDOWN = "BreakdownSignalEngine"
ENGINE_VOLATILITY = "VolatilityContractionSignalEngine"
ENGINE_LIQUIDATION = "LiquidationRecoverSignalEngine"
ENGINE_FUNDING = "FundingFlowSignalEngine"
ENGINE_FIBONACCI = "FibonacciPullbackSignalEngine"
ENGINE_MOMENTUM = "MomentumBurstSignalEngine"
ENGINE_ELLIOTT = "ElliottWaveSignalEngine"
ENGINE_VWAP = "VWAPReclaimSignalEngine"
ENGINE_CVD = "CVDDivergenceSignalEngine"
ENGINE_FUNDING_CONTRA = "FundingContrarianSignalEngine"
ENGINE_WYCKOFF_SPRING = "WyckoffSpringEngine"
ENGINE_WYCKOFF_UTAD = "WyckoffUTADEngine"
ENGINE_AL_BROOKS_2E = "AlBrooksSecondEntryEngine"
ENGINE_LONG_SHORT_EXTREME = "LongShortRatioExtremeEngine"
ENGINE_CROWDED_SQUEEZE = "CrowdedSqueezeSignalEngine"
ENGINE_DONCHIAN_VOLUME = "DonchianVolumeBreakoutSignalEngine"
ENGINE_SESSION_RANGE = "SessionRangeBreakoutSignalEngine"
ENGINE_HTF_SWING_FAILURE = "HTFSwingFailureEngine"
ENGINE_FEAR_GREED = "FearGreedExtremeEngine"
ENGINE_FVG = "FVGSignalEngine"
# IMP-047: Multi-TF 엔진 (2026-05-23)
ENGINE_SCALP_1M = "Scalp1mSignalEngine"
ENGINE_SCALP_3M = "Scalp3mSignalEngine"
ENGINE_DAY_5M = "Day5mSignalEngine"
ENGINE_DAY_15M = "Day15mSignalEngine"
# 반창고 수술 S2-(b) (2026-06-30): 추세 초입 진입(확정 CHoCH 하락초입=숏/상승초입=롱, 대칭).
ENGINE_TREND_INITIATION = "TrendInitiationSignalEngine"


# AlBrooks 2nd-entry는 메타 wrapper — 모든 명시적 preset에서 자동 활성화.
# (ALL은 None이라 모든 엔진 통과)
# TrendInitiation = 국면-읽기 코어 능력(전략별 무기 아님) → 모든 preset 상시 가동(대표님 "추세 초입 맞는 방향").
_ALWAYS_ON_META = {ENGINE_AL_BROOKS_2E, ENGINE_TREND_INITIATION}


# 사전 정의 세트 (이름 → 엔진 ID 집합)
# None 또는 빈 set이면 ALL (모든 엔진 활성)
PRESETS: dict = {
    "ALL": None,   # 전체

    # 베이스라인 (Step 7 이전 핵심 2개)
    "CORE": {
        ENGINE_TREND_PULLBACK,
        ENGINE_BREAKDOWN,
    },

    # 거짓 이탈 사냥 — Wyckoff Spring(롱) 단독
    # UTAD는 BTC 5y 상승 추세에서 PF<1로 측정되어 별도 라운드까지 제외.
    # (review_round_a_backtest.md §R3 기준)
    "TRAP_HUNTER": {
        ENGINE_WYCKOFF_SPRING,
    },

    # 추세 추격 — 큰 R 노림
    "TREND_HUNTER": {
        ENGINE_TREND_PULLBACK,
        ENGINE_ELLIOTT,
        ENGINE_VWAP,
        ENGINE_BREAKDOWN,
    },

    # 다이버전스 묶음 — 반전 진입
    "DIVERGENCE_PACK": {
        ENGINE_CVD,
        ENGINE_FIBONACCI,
        ENGINE_MOMENTUM,
    },

    # 스캘핑 (짧은 진입)
    "SCALP_KING": {
        ENGINE_VOLATILITY,
        ENGINE_MOMENTUM,
        ENGINE_VWAP,
    },

    # 스윙 (큰 추세)
    "SWING_LORD": {
        ENGINE_TREND_PULLBACK,
        ENGINE_ELLIOTT,
        ENGINE_FIBONACCI,
    },

    # 이벤트 의존 (희소)
    "EVENT_HUNTER": {
        ENGINE_LIQUIDATION,
        ENGINE_FUNDING,
        ENGINE_FUNDING_CONTRA,
    },

    # 평균회귀 / 반전 (Funding Contrarian + CVD Divergence)
    "MEAN_REVERT": {
        ENGINE_FUNDING_CONTRA,
        ENGINE_CVD,
    },

    # 군중 역행 (롱/숏 비율 극단 + 펀딩 극단 + CVD 다이버전스 + 공포탐욕 극단)
    "CONTRARIAN_PACK": {
        ENGINE_LONG_SHORT_EXTREME,
        ENGINE_CROWDED_SQUEEZE,
        ENGINE_FUNDING_CONTRA,
        ENGINE_CVD,
        ENGINE_FEAR_GREED,
    },

    # 회복 패턴 특화 — "한 번 깨진 뒤 반등" 테제
    # WyckoffSpring(지지 이탈 후 회복) + LiquidationRecover(청산 후 반등)
    # AlBrooks는 _ALWAYS_ON_META로 자동 포함 → 두 엔진의 손절 후 2차 진입까지 담당
    "RECOVERY_MASTER": {
        ENGINE_WYCKOFF_SPRING,
        ENGINE_LIQUIDATION,
    },

    # 최강 5종 (1h 5년 백테스트 P&L 상위 5)
    # TrendPullback, ElliottWave, Breakdown, CVD, MomentumBurst
    "TOP5_1H": {
        ENGINE_TREND_PULLBACK,
        ENGINE_ELLIOTT,
        ENGINE_BREAKDOWN,
        ENGINE_CVD,
        ENGINE_MOMENTUM,
    },

    # HTF 돌파 실패 사냥 — 상위 TF 스윙 고/저점 false breakout 반전 진입
    # HTFSwingFailure(4h 반전) + Breakdown(숏 강화) + TrendPullback(롱 강화)
    "HTF_HUNTER": {
        ENGINE_HTF_SWING_FAILURE,
        ENGINE_BREAKDOWN,
        ENGINE_TREND_PULLBACK,
    },

    # HTFSwingFailure 단독 성과 측정용 — AlBrooks 2차 진입만 보조
    "HTF_SOLO": {
        ENGINE_HTF_SWING_FAILURE,
    },

    # ══════════════════════════════════════════════════════
    # R7 조합매트릭스 결과 — ElliottWave 기반 신 챔피언
    # BTCUSDT 1h 5yr 검증: PF=1.58 / WR=57.7% / MDD=2.8% / Sharpe=2.868
    # 구 챔피언 SWING_LORD(PF=1.23 / MDD=8.5%)를 전 지표에서 압도
    # ══════════════════════════════════════════════════════

    # 신 챔피언 — Elliott 파동 + 하락 이탈 숏 시그널
    # Elliott(추세 파동 진입) + Breakdown(하락 추세 숏 강화) 이중 커버리지
    "ELLIOTT_LORD": {
        ENGINE_ELLIOTT,
        ENGINE_BREAKDOWN,
    },

    # 신 챔피언 후보 2 — Elliott + 모멘텀 버스트 (3yr PF=1.84, 5yr PF=1.53)
    # 단기 추세 돌파 구간에서 Elliott 파동과 모멘텀이 동시 발화
    "ELLIOTT_BURST": {
        ENGINE_ELLIOTT,
        ENGINE_MOMENTUM,
    },

    # ══════════════════════════════════════════════════════
    # R8 3-엔진 탐색 결과 — 현재 최강 프리셋
    # BTCUSDT 1h 5yr: PF=1.61 / WR=58.1% / MDD=2.8% / Sharpe=2.961
    # Elliott+Breakdown(2-엔진) 대비 PF+0.03, Sharpe+0.09 향상
    # ══════════════════════════════════════════════════════

    # 현재 최강 3-엔진 조합
    # MomentumBurst가 Elliott/Breakdown에 추가 신호를 공급 (유일하게 추가 가치 창출)
    "TRIPLE_CROWN": {
        ENGINE_ELLIOTT,
        ENGINE_MOMENTUM,
        ENGINE_BREAKDOWN,
    },

    # ══════════════════════════════════════════════════════
    # IMP-034 ETH combo matrix 결과 — ETH 전용 챔피언
    # ETHUSDT 1h 5yr 검증 (2026-05-17):
    #   PF=1.36 / WR=50.9% / MDD=3.8% / Sharpe=1.659 / 316 trades / +24.02% PnL
    # ETH 81/120 통과 조합 중 거래 빈도(316)·MDD(3.8%)·절대수익(+24%) 압도적
    # BTC용 TRIPLE_CROWN 적용 시 ETH는 PF=1.29 미달 → 코인별 전용 챔피언 필요
    # ══════════════════════════════════════════════════════

    # ETH 챔피언 — Elliott 파동 + Wyckoff Spring 매집 후 반등
    # 두 엔진 모두 ETH에서 발화 빈도·품질 양호 (Elliott=ETH 핵심, Wyckoff=ETH 변동성 적합)
    "ETH_CROWN": {
        ENGINE_ELLIOTT,
        ENGINE_WYCKOFF_SPRING,
    },

    # ══════════════════════════════════════════════════════
    # IMP-034 SOL combo matrix + Walk-Forward 검증 — SOL 전용 챔피언
    #
    # 1차 후보 (VWAP+CVD): 5yr PF=1.45 1위였으나 Walk-Forward Bucket A
    #   Sharpe=-0.076 (Bear 구간 edge 0). 총괄 조건 #4 미통과 → 폐기.
    #
    # 재탐색 (대안 7후보 Walk-Forward, 2026-05-18):
    #   Bucket A 통과 4후보 중 SOL_10 (TrendPullback+Wyckoff) 종합 최강:
    #   - 3-bucket Sharpe: 0.80 / 3.07 / 1.31 (모두 양수)
    #   - 5yr: PF=1.31 / MDD=6.7% / 거래 481 / +31% PnL
    #   - CVD 미포함 → IMP-005 한계 영향 없음
    #
    # 대표 결정 (c55c32a7, 2026-05-18): A 채택 — SOL_10 적용 + 안전장치
    #   - .env 활성화 + 포지션 cap 50% 시작 (BTC/ETH 대비)
    #   - paper monitoring 첫 점검: 2026-05-25 (7일)
    #   - 30일 점검: 2026-06-17
    #   - 안전장치 2: Sharpe<1.0 / 7일 누적<-3% → 자동 종료
    # ══════════════════════════════════════════════════════

    # SOL 챔피언 — TrendPullback 추세 진입 + Wyckoff Spring 매집 반등
    # Bear/Recovery/Bull 모든 구간 양수 Sharpe 검증. SOL Bear 구간 진짜 alpha=TrendPullback.
    "SOL_CROWN": {
        ENGINE_TREND_PULLBACK,
        ENGINE_WYCKOFF_SPRING,
    },

    # SOL 1차 후보 보존 — Walk-Forward 미통과로 운영 X, 추후 IMP-005 WS CVD 개선 후 재검증용
    "SOL_CROWN_AGGRESSIVE": {
        ENGINE_VWAP,
        ENGINE_CVD,
    },

    # IMP-B2: 보조 엔진 부스터 집합 (2026-05-23)
    # 독립 진입 X — 챔피언 신호 발화 시 동일 방향 확인 시 score 가산용.
    # bot.py / simulator.py 에서 auxiliary_booster.compute_auxiliary_boost() 와 연동.
    "BOOSTER_SET": {
        ENGINE_WYCKOFF_SPRING,  # Wyckoff Spring — 거짓 이탈 후 반등 방향 확인
        ENGINE_VWAP,            # VWAP Reclaim — 주요 레벨 기준 방향 확인
        ENGINE_ELLIOTT,         # Elliott 3파 — 큰 추세 방향 확인
        ENGINE_MOMENTUM,        # MomentumBurst — 거래량 폭발 방향 확인
    },

    # IMP-047: Multi-TF 전용 프리셋 (2026-05-23)
    # 백테스트 primary_tf=15m 에서 candles_15m 슬롯을 그대로 사용.
    # 실 운영은 CRYPTO_MULTI_TF_ENABLED=1 + 각 엔진 ON/OFF 토글로 제어.

    # 1m/3m 스캘핑 조합 — EMA cross + BB 역추세 (높은 빈도, 짧은 hold)
    "SCALP_MTF": {
        ENGINE_SCALP_1M,
        ENGINE_SCALP_3M,
    },

    # 5m/15m 데이트레이딩 조합 — Supertrend + HTF 정렬 (중빈도, 더 큰 R)
    "DAY_MTF": {
        ENGINE_DAY_5M,
        ENGINE_DAY_15M,
    },

    # 4개 Multi-TF 전체 조합 (confluence 탐색용)
    "ALL_MTF": {
        ENGINE_SCALP_1M,
        ENGINE_SCALP_3M,
        ENGINE_DAY_5M,
        ENGINE_DAY_15M,
    },

    # ══════════════════════════════════════════════════════
    # Phase 1 (2026-05-24): SCALP_CROWN — 단타봇 전용 최적 무기 세트
    #
    # 설계 원칙:
    #   - 빠른 TF(1m/3m/5m) 신호를 우선 — 봉 완성 즉시 발화
    #   - 15m HTF 정렬(Day15m)으로 방향성 필터 추가 — 추세 반하는 단타 차단
    #   - Breakdown 엔진으로 숏 커버리지 유지 — 1h 하락추세 + 15m 이탈 확인
    #   - 느린 엔진(Elliott, Wyckoff, Fibonacci 등) 전부 제외 — latency 최소화
    #
    # 기대 효과:
    #   - 진입 지연: 30초 REST 폴링 → Phase 3 WS 연결 후 0~2초
    #   - 신호 빈도: TRIPLE_CROWN 대비 2~3배 (1m/3m 발화 포함)
    #   - TP 거리: btc.scalp.on 셀 atr_sl_mult=1.20 / atr_tp1_mult=1.30 (YAML)
    # ══════════════════════════════════════════════════════
    "SCALP_CROWN": {
        ENGINE_SCALP_1M,    # 1m EMA(9/21) cross + Stoch %K + volume
        ENGINE_SCALP_3M,    # 3m BB(20,2σ) 역추세 + RSI 극단
        ENGINE_DAY_5M,      # 5m Supertrend flip + volume
        ENGINE_DAY_15M,     # 15m 1h HTF 정렬 + EMA20 풀백 — 방향 필터
        ENGINE_BREAKDOWN,   # 숏 전용: 1h 하락추세 + 15m 데드캣 이탈
    },

    # IMP-090 (2026-05-24): 숏 전용 챔피언 후보 (백테스트 검증 대기).
    # 운영 데이터: 신호 발생 long 2843 vs short 475 = 6:1 long bias 발견 (IMP-110).
    # 양방향 균형 위해 숏 엔진만 활성화한 preset. BTC/ETH 1y walk-forward 검증 후
    # preset_per_symbol 매핑에 적용 결정.
    "SHORT_CHAMPION": {
        ENGINE_BREAKDOWN,         # 1h 하락추세 + 15m 데드캣 이탈
        ENGINE_WYCKOFF_UTAD,      # Upthrust After Distribution (top 패턴)
        ENGINE_HTF_SWING_FAILURE, # HTF swing high 실패
        ENGINE_CVD,               # CVD divergence (매도 압력)
        ENGINE_FUNDING_CONTRA,    # 극단 펀딩 contrarian
    },

    # Task#17 (2026-06-08): Breakdown 단일엔진 — funding 게이트 A/B 격리용
    # (CRYPTO_BREAKDOWN_FUNDING_MODE = current/doc_intent/off 비교). 다른 엔진 섞지 않음.
    "BREAKDOWN_SOLO": {
        ENGINE_BREAKDOWN,
    },

    # Phase 4 candidate lab — default-off unless
    # CRYPTO_CROWDED_SQUEEZE_ENABLED=1. Built for backtest/shadow evaluation
    # while Phase 3 evidence accumulates.
    "SQUEEZE_LAB": {
        ENGINE_CROWDED_SQUEEZE,
        ENGINE_LONG_SHORT_EXTREME,
        ENGINE_FUNDING_CONTRA,
    },

    # Phase 4 candidate lab — candle-only breakout candidate that can be
    # backtested with the current simulator. Default-off unless
    # CRYPTO_DONCHIAN_VOLUME_ENABLED=1.
    "BREAKOUT_LAB": {
        ENGINE_DONCHIAN_VOLUME,
        ENGINE_SESSION_RANGE,
        ENGINE_VOLATILITY,
        ENGINE_MOMENTUM,
    },

    # Session range breakout candidate lab — default-off unless
    # CRYPTO_SESSION_RANGE_BREAKOUT_ENABLED=1.
    "SESSION_RANGE_LAB": {
        ENGINE_SESSION_RANGE,
        ENGINE_DONCHIAN_VOLUME,
    },
}


def resolve_preset(name: str):
    """preset 이름 → 활성 엔진 집합 (None은 전체 허용)."""
    key = name.upper()
    if key not in PRESETS:
        raise ValueError(f"Unknown preset '{name}'. Available: {sorted(PRESETS.keys())}")
    return PRESETS[key]


# 메타 엔진 — preset 필터링을 우회해서 항상 활성 (simulator가 사용)
ALWAYS_ON_META = _ALWAYS_ON_META


def list_presets() -> list:
    """사전 정의 세트 이름 목록."""
    return sorted(PRESETS.keys())
