"""Market data value types (leaf module — 순환참조 방지).

``Candle`` / ``MarketSnapshot`` 는 관측 파이프라인 전역이 소비하는 순수 데이터 타입이다.
과거 이 둘은 ``market_data.py`` 에 정의됐는데, 같은 파일이 오케스트레이터
``LiveMarketDataClient`` 도 담아 하위 클라이언트(binance_live_client·microstructure_signal)를
lazy-import 했다 → 타입을 가져오는 하위 모듈과 그 하위를 되가져오는 오케스트레이터가
순환(circular import)을 이뤘다. 타입만 이 leaf 로 분리해 근본 해소한다.

이 모듈은 **상위 의존 0** (dataclasses/datetime/typing 표준만). market_data 는 여기서
re-export 하므로 ``from trade.observe.scanner.market_data import Candle, MarketSnapshot``
기존 소비처는 그대로 유효하다(하위호환).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import List, Optional, Tuple


@dataclass(frozen=True)
class Candle:
    timestamp: datetime
    open: float
    high: float
    low: float
    close: float
    volume: float


@dataclass(frozen=True)
class MarketSnapshot:
    symbol: str
    mark_price: float
    funding_rate: float
    candles_15m: List[Candle]
    candles_1h: List[Candle]
    candles_4h: List[Candle] = ()
    candles_1d: List[Candle] = ()
    # IMP-060 (2026-05-23): Low-TF native series for scalp/day engines.
    # Default empty so backtest simulator + static client stay backward-compat;
    # LiveMarketDataClient populates these when CRYPTO_LOW_TF_CANDLES_ENABLED=1.
    candles_1m: List[Candle] = ()
    candles_3m: List[Candle] = ()
    candles_5m: List[Candle] = ()
    # Phase 1 (2026-06-13, 매매시스템 재설계): BTC/알트 다중TF 구조맵용 상위TF 캔들.
    # 30m(중간 구조) + 1w(주봉) + 1mo(월봉, interval="1M"). additive·default empty →
    # backtest/static client·기존 소비자 backward-compat. LiveMarketDataClient 가
    # CRYPTO_HTF_CANDLES_ENABLED=1(default) 시 적재. 1M 은 FAPI 직접 지원(실측 2026-06-13).
    candles_30m: List[Candle] = ()
    candles_1w: List[Candle] = ()
    candles_1mo: List[Candle] = ()
    open_interest_change_pct: Optional[float] = None
    long_short_ratio: Optional[float] = None
    # LSR self-relative percentile(0~100, observe): 절대 2.5/0.4 임계가 심볼/레짐 blind 라
    # ETH median·SOL p10 을 '극단'으로 오분류(8,032 과발화). 자기분포 percentile 동반 적재 →
    # enforce 전 cohort 로 high-pct(진짜 극단) vs low-pct(baseline) net-R 비교. 미설정 None.
    long_short_ratio_pct: Optional[float] = None
    # 슬라이스 E-3 (2026-06-20): funding self-relative percentile(0~100). 절대임계(EXTREME) baseline-blind
    # 교정(설계 §6, LSR %ile 동형). market_state_score G4 가 percentile 우선(없으면 절대 funding_rate). 미설정 None.
    funding_pct: Optional[float] = None
    # A5 (2026-06-07): 상위트레이더 포지션 LSR(스마트머니) + taker 능동 매수/매도(CVD proxy).
    # 군중(long_short_ratio)↔스마트머니(top) 괴리 = crowded-positioning fade 신호. 미설정 None.
    top_long_short_ratio: Optional[float] = None
    taker_buy_sell_ratio: Optional[float] = None
    liquidation_usdt: Optional[float] = None
    basis_pct: Optional[float] = None
    news_sentiment: Optional[float] = None
    event_flags: Tuple[str, ...] = ()
    orderbook: Optional[dict] = None
    us_indices: Optional[dict] = None
    macro_events: Tuple[dict, ...] = ()
    earnings_events: Tuple[dict, ...] = ()
    speech_events: Tuple[dict, ...] = ()
    social_events: Tuple[dict, ...] = ()
    fear_greed_index: Optional[int] = None
    microstructure: Optional[dict] = None  # IMP-055: MicrostructureSignal.fetch_all() 결과
    # IMP-075 (12차 검수 — M1): 신호엔진이 regime-aware resolver 호출 가능하도록
    # snapshot 시점의 시장 regime("on"/"neutral"/"off") 노출. bot.py 스캔 루프에서
    # macro_bias.risk_regime 결과 주입. signal engine 들이 _resolve_th(..., regime)
    # 인자로 사용 → YAML 18 cell 중 on/off 셀까지 entry 조건 분기.
    regime: str = "neutral"
    # AB-0026 / IMP-377 D1: per-symbol ATR 변동성 상태(calm/normal/elevated/panic/unknown).
    # macro regime(글로벌 risk)에 직교. signal 엔진이 _resolve_th(..., vol_state=) 로 ATR
    # geometry 동적화(키스톤). scanner 가 candles_1h 에서 compute_vol_state 로 주입.
    vol_state: str = "unknown"
    # AB-0028 D1후속: vol-of-vol 高(ATR% 분산 상위 = 레짐전이/fakeout 구간). vol_of_vol_gate 가
    # breakout/momentum 신규진입 동결("거래 안 함도 엣지", 100/100 손절 방지)에 소비.
    vol_of_vol_high: bool = False
    # IMP-274 (2026-05-31): universe-wide 상대강도/섹터강도 (A 엔진 입력).
    # bot.py 스캔 루프가 전 심볼 집합에서 1회 산출해 per-symbol 주입
    # (engine.observe.analysis.relative_strength). 단일 종목 evaluate 로는 못 구하는
    # 횡단 지표라 snapshot 에 실어 보낸다. None = 미산출(RS 미활성/데이터부족).
    relative_strength: Optional[object] = None   # RelativeStrengthInfo
    sector_strength: Optional[object] = None      # SectorStrengthInfo
    # Phase 3 (2026-06-13 재설계): 통합 BTC 다중TF 컨텍스트 앵커(BtcMultiTFState). 스캔당 BTC
    # 스냅샷에서 1회 산출 → 전 심볼 snapshot 에 동일 주입(RS 패턴). 알트=BTC 베타 → 방향 *맥락*.
    # None = 미산출. ⚠️ 소프트 프라이어(가중치) 전용 — verdict/하드게이트 아님(소비자 계약).
    btc_multitf_state: Optional[object] = None    # BtcMultiTFState
    # 반창고 수술 S1 (2026-06-30, MARKET_PHASE_READING_REDESIGN §3-1): per-symbol 연속 추세국면
    # (TrendPhaseState — accumulation/markup/distribution/markdown_early/markdown_mid/capitulation/
    # bottoming). 스캔 루프가 candles 부품 합성(regime_classifier+trend_reversal+approach_character)으로
    # per-symbol 주입. ⚠️ phase_bias 는 -1..+1 *소프트* 방향신호(하드게이트 아님, 도리#1 정합 B-1):
    # 소비처(S2)가 dip-long 억제·flip 승격·capitulation 2-state 에 사용. None = 미산출/데이터부족.
    trend_phase: Optional[object] = None          # TrendPhaseState
    # 뉴스 통합 N1 (WORK_news_trading_integration): news_feed.get_recent_news() 결과(as_dict).
    # append-only default () → StaticMarketDataClient/backtest simulator byte-identical.
    # CRYPTO_NEWS_FEED_ENABLED=1 일 때만 LiveMarketDataClient 가 채움. news_sentiment(float)는
    # 절대 채우지 않음(events.py 도먼트 리스크게이트 비활성 유지 — 본 필드는 record/LLM-context 전용).
    news: Tuple[dict, ...] = ()
