"""Market data scanners.

StaticMarketDataClient  — deterministic, no-network (smoke tests / Phase 0)
LiveMarketDataClient    — real Binance + yfinance + news data (Phase 1+)
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Iterable, List, Optional, Tuple


def _resolve_market_regime() -> str:
    """IMP-075 (12차 — M1): macro risk_regime → "on"/"neutral"/"off" (threshold cell).

    IMP-362 (2026-06-05): regime SSOT 통합. 과거 이 함수는 ``compute_macro_bias()``
    를 **직접** 호출했고(IMP-361 에서 dict-access 버그 정정), preset selector 도
    같은 함수를 별도 캐시로 호출 → 두 경로가 같은 scan 안에서 regime 이 갈릴 수 있었다
    (SSOT 부재). 이제 둘 다 ``engine.macro_regime_provider`` 단일 SSOT 만 소비한다.

    provider 가 플래그(CRYPTO_MACRO_REGIME_RESOLVE_ENABLED, default ON)·TTL 캐시·
    "neutral" 안전 폴백을 모두 책임진다. 여기서는 소문자 ``threshold_regime`` 만 읽는다.
    """
    try:
        from trade.observe.macro_regime_provider import get_macro_regime
        return get_macro_regime().threshold_regime
    except (NameError, AttributeError, ImportError, TypeError, KeyError):
        # 코드버그(provider 모듈 rename/이동→ImportError, .threshold_regime 계약
        # 드리프트→AttributeError 등)는 graceful 마스킹 금지 — 즉시 표면화(0-A).
        # 데이터/네트워크/parse 실패는 provider 가 내부에서 흡수해 neutral 스냅샷을
        # 반환하므로(macro_regime_provider.get_macro_regime), 이 except 가 잡을 수
        # 있는 것은 코드버그뿐이다. 과거 simulator timedelta NameError 가
        # 'US indices unavailable' 로 위장돼 regime 이 조용히 degrade 한 것과 동형.
        raise
    except Exception:  # noqa: BLE001 — 예기치 못한 런타임 이상만 방어적 neutral
        return "neutral"


def _compute_vol_state_obj(candles):
    """AB-0026 D1: candles_1h → VolState 객체. 실패/부족 시 unknown(factor 중립)."""
    try:
        from trade.observe.analysis.vol_state import compute_vol_state
        return compute_vol_state(candles)
    except Exception:  # noqa: BLE001
        from trade.observe.analysis.vol_state import VolState, UNKNOWN
        return VolState(UNKNOWN, 0.0, 50.0, False, 0)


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


class StaticMarketDataClient:
    """Deterministic, no-network scanner used until Phase 1."""

    BASE_PRICES = {
        "BTCUSDT": 65_000.0,
        "ETHUSDT": 3_200.0,
    }

    def get_snapshot(self, symbol: str) -> MarketSnapshot:
        symbol = symbol.upper()
        base_price = self.BASE_PRICES.get(symbol, 100.0)
        now = datetime.now(timezone.utc).replace(second=0, microsecond=0)
        candles_1h = self._make_trend_candles(now, base_price, count=60, minutes=60)
        candles_15m = self._make_pullback_candles(now, base_price, count=40, minutes=15)
        mark_price = candles_15m[-1].close
        return MarketSnapshot(
            symbol=symbol,
            mark_price=mark_price,
            funding_rate=0.0001,
            candles_15m=candles_15m,
            candles_1h=candles_1h,
            open_interest_change_pct=1.2,
            long_short_ratio=1.05,
            top_long_short_ratio=1.08,   # A5 stub: 군중≈스마트머니(괴리 미미한 결정적 값)
            taker_buy_sell_ratio=0.92,   # A5 stub: 약한 매도우세
            liquidation_usdt=0.0,
            basis_pct=0.02,
            orderbook=self._make_balanced_orderbook(symbol, mark_price),
            us_indices={
                "nasdaq_change_pct": 0.35,
                "sp500_change_pct": 0.25,
                "vix_change_pct": -1.5,
                "dollar_index_change_pct": -0.05,
                "ten_year_yield_change_bps": -1.0,
            },
        )

    def scan(self, symbols: Iterable[str]) -> List[MarketSnapshot]:
        return [self.get_snapshot(symbol) for symbol in symbols]

    def _make_trend_candles(
        self,
        now: datetime,
        base_price: float,
        count: int,
        minutes: int,
    ) -> List[Candle]:
        start = base_price * 0.96
        step = (base_price * 0.06) / count
        candles: List[Candle] = []
        for index in range(count):
            close = start + step * index
            open_price = close * 0.999
            candles.append(
                Candle(
                    timestamp=now - timedelta(minutes=minutes * (count - index)),
                    open=open_price,
                    high=close * 1.002,
                    low=open_price * 0.998,
                    close=close,
                    volume=1000 + index,
                )
            )
        return candles

    def _make_pullback_candles(
        self,
        now: datetime,
        base_price: float,
        count: int,
        minutes: int,
    ) -> List[Candle]:
        candles: List[Candle] = []
        for index in range(count):
            if index < count - 4:
                close = base_price * (0.992 + index * 0.0004)
            elif index == count - 4:
                close = base_price * 1.002
            elif index == count - 3:
                close = base_price * 0.998
            elif index == count - 2:
                close = base_price * 0.997
            else:
                close = base_price * 1.003
            open_price = close * 0.999
            candles.append(
                Candle(
                    timestamp=now - timedelta(minutes=minutes * (count - index)),
                    open=open_price,
                    high=close * 1.0015,
                    low=open_price * 0.997,
                    close=close,
                    volume=500 + index,
                )
            )
        return candles

    def _make_balanced_orderbook(self, symbol: str, mark_price: float) -> dict:
        spread = mark_price * 0.0001
        return {
            "ticker": symbol,
            "ask_prices": [mark_price + spread * (level + 1) for level in range(5)],
            "bid_prices": [mark_price - spread * (level + 1) for level in range(5)],
            "ask_volumes": [100, 90, 85, 80, 75],
            "bid_volumes": [115, 100, 92, 85, 80],
        }


def _drop_forming_bar_enabled() -> bool:
    """IMP-250: 라이브 스냅샷에서 forming(미완료) 마지막 봉 드롭 여부.

    Binance /fapi/v1/klines 는 진행 중(미마감) 봉을 마지막 원소로 포함한다. 엔진은
    candles[-1] 을 final 로 취급하므로 라이브에서 trigger 가 intrabar repaint 된다
    (가짜 신호 → 잘못된 유형 학습). ON 이면 마지막 forming 봉을 드롭해 엔진이 closed
    봉으로만 평가하도록 한다. correctness fix → default ON. 롤백: CRYPTO_DROP_FORMING_BAR=0.

    주의: entry_price 는 closed 봉 종가가 되고 실행은 MARKET(현재가)이라 앵커 오차가
    bar age × 변동성만큼 생기나, entry_distance_floor 의 fee-aware 최소거리로 완화된다.
    백테/StaticMarketDataClient 는 본 경로를 타지 않으므로 영향 없음.
    """
    import os as _os_ff
    return _os_ff.getenv("CRYPTO_DROP_FORMING_BAR", "1").strip().lower() not in (
        "0",
        "false",
        "no",
        "off",
        "",
    )


class LiveMarketDataClient:
    """Real-data scanner combining Binance Futures + US indices + event calendars.

    Requires:
        pip install yfinance            # US indices + earnings calendar
        pip install feedparser          # optional: Nitter RSS for social monitoring

    Optional env vars:
        FRED_API_KEY          — FRED economic data (release surprises)
        NEWS_API_KEY          — NewsAPI headlines
        CRYPTOPANIC_API_KEY   — CryptoPanic crypto news
        NITTER_BASE_URL       — Custom Nitter instance URL
    """

    # Candle counts to request per timeframe
    _CANDLE_LIMITS = {
        "15m": 100,
        "1h": 100,
        "4h": 100,
        "1d": 60,
    }

    def __init__(self, scan_interval_seconds: int = 0) -> None:
        """
        Parameters
        ----------
        scan_interval_seconds:
            실제 스캔 주기(초). 0이면 SCAN_INTERVAL_SECONDS 환경변수에서 읽음.
            캔들 캐시 TTL과 마이크로스트럭처 캐시 TTL이 이 값 기준으로 설정됨.
        """
        from trade.observe.scanner.binance_live_client import BinanceLiveClient
        from trade.observe.scanner.us_market_client import USMarketClient
        from trade.observe.scanner.event_calendar_client import EventCalendarClient
        from trade.observe.scanner.earnings_calendar_client import EarningsCalendarClient
        from trade.observe.scanner.social_monitor_client import SocialMonitorClient
        from trade.observe.scanner.fear_greed_client import FearGreedClient
        from trade.observe.microstructure_signal import MicrostructureSignal  # IMP-055

        import os as _os_md
        _scan_interval = scan_interval_seconds or int(_os_md.getenv("SCAN_INTERVAL_SECONDS", "30"))
        # 캔들 캐시: scan 주기의 절반 (최소 15초) — 매 스캔마다 신선한 데이터 보장
        _candle_cache = max(15, _scan_interval // 2)
        # 마이크로스트럭처 캐시: scan 주기와 동일 — OBI/TFI 매 스캔 갱신
        _micro_cache = max(15, _scan_interval)
        self._binance = BinanceLiveClient(cache_ttl_seconds=_candle_cache)
        self._us_market = USMarketClient(cache_ttl_seconds=300)
        self._events = EventCalendarClient(cache_ttl_seconds=900)
        self._earnings = EarningsCalendarClient(cache_ttl_seconds=3600)
        self._social = SocialMonitorClient(cache_ttl_seconds=300)
        self._fear_greed = FearGreedClient(cache_ttl_seconds=3600)
        # IMP-055: 마이크로스트럭처 캐시 = scan 주기 (OBI/TFI 매 스캔 신선도 유지)
        self._micro = MicrostructureSignal(client=self._binance, cache_ttl_seconds=_micro_cache)

    def _closed_candles(self, symbol: str, interval: str, limit: int):
        """IMP-250: forming(미완료) 마지막 봉을 제거하고 closed 봉만 limit 개 반환.

        limit+1 개 fetch 후 마지막(forming) 봉을 드롭 → 엔진이 기대하는 봉 수(limit)를
        보존(Elliott _MIN_BARS_15M=100 등 len 가드가 깨지지 않게). flag OFF 시 기존 동작.
        """
        if not _drop_forming_bar_enabled():
            return self._binance.get_candles(symbol, interval, limit=limit)
        raw = self._binance.get_candles(symbol, interval, limit=limit + 1)
        if len(raw) <= 1:
            return raw
        return raw[:-1]

    def get_snapshot(self, symbol: str) -> MarketSnapshot:
        symbol = symbol.upper()

        candles_15m = self._closed_candles(symbol, "15m", 100)
        candles_1h = self._closed_candles(symbol, "1h", 100)
        candles_4h = self._closed_candles(symbol, "4h", 100)
        candles_1d = self._closed_candles(symbol, "1d", 60)

        # IMP-060 (2026-05-23): native low-TF series for scalp/day engines.
        # Toggleable to avoid extra API calls in restricted environments.
        import os as _os_ltf
        _low_tf_enabled = _os_ltf.getenv(
            "CRYPTO_LOW_TF_CANDLES_ENABLED", "1"
        ).strip() not in ("0", "false", "no", "off")
        if _low_tf_enabled:
            candles_1m = self._closed_candles(symbol, "1m", 120)
            candles_3m = self._closed_candles(symbol, "3m", 120)
            candles_5m = self._closed_candles(symbol, "5m", 120)
        else:
            candles_1m = []
            candles_3m = []
            candles_5m = []

        # Phase 1 (2026-06-13, 재설계): 상위TF 구조 캔들(30m/1w/1mo). BTC 다중TF 컨텍스트
        # 코어 + 알트 구조맵 공급. additive — 소비자 default-empty 라 행동변화 0.
        # rollback=CRYPTO_HTF_CANDLES_ENABLED=0 → empty(byte-identical 기존 동작).
        _htf_enabled = _os_ltf.getenv(
            "CRYPTO_HTF_CANDLES_ENABLED", "1"
        ).strip() not in ("0", "false", "no", "off")
        candles_30m = []
        candles_1w = []
        candles_1mo = []
        if _htf_enabled:
            # fail-soft (Codex S2): malformed kline payload(_parse_kline)가 스냅샷/스캔 흐름을
            # 깨지 않게 흡수 — 실패 시 해당 TF 빈 리스트(소비자 default-empty 와 동일).
            try:
                candles_30m = self._closed_candles(symbol, "30m", 100)
                candles_1w = self._closed_candles(symbol, "1w", 60)
                candles_1mo = self._closed_candles(symbol, "1M", 36)
            except Exception:  # noqa: BLE001 — 상위TF 적재 실패는 스냅샷 흐름 무영향
                pass

        mark_price = self._binance.get_mark_price(symbol)
        funding_rate = self._binance.get_funding_rate(symbol)
        # E7 (2026-06-06): perp-spot basis — premiumIndex(markPrice+indexPrice) 재사용,
        # 추가 fetch 0. 휴면이던 basis_dislocation 이벤트리스크 + BasisExtremeFade 엔진 공급.
        # 데이터 배관 완성(정합성) → default ON, rollback=CRYPTO_BASIS_WIRING_ENABLED=0.
        _basis_on = _os_ltf.getenv(
            "CRYPTO_BASIS_WIRING_ENABLED", "1"
        ).strip() not in ("0", "false", "no", "off")
        basis_pct = self._binance.get_basis_pct(symbol) if _basis_on else None
        oi_change_pct = self._binance.get_open_interest_change_pct(symbol, period="1h")
        long_short_ratio = self._binance.get_long_short_ratio(symbol)
        # LSR self-relative percentile (observe, 2026-06-11): 절대 2.5/0.4 임계가 심볼/레짐 blind →
        # 군중 baseline(BTC≈1.7~SOL≈3.4) 차이를 '극단'으로 오분류(8,032 과발화). 자기분포 percentile 을
        # 함께 적재해 enforce 전 cohort 측정 가능화. signal 의 live 발화는 여전히 절대 임계(행동 무변경).
        # rollback=CRYPTO_LSR_PERCENTILE_ENABLED=0 → None(byte-identical 기존동작).
        _lsr_pct_on = _os_ltf.getenv(
            "CRYPTO_LSR_PERCENTILE_ENABLED", "1"
        ).strip() not in ("0", "false", "no", "off")
        long_short_ratio_pct = (
            self._binance.get_long_short_ratio_percentile(symbol, long_short_ratio)
            if (_lsr_pct_on and long_short_ratio is not None) else None
        )
        # 슬라이스 E-3 (2026-06-20): funding self-relative percentile(설계 §6, 검증 observe → default ON·
        # 무토글 [[feedback_verified_features_default_on]]). 공개 무키 GET(/fapi/v1/fundingRate) — fail-soft None.
        funding_pct = (
            self._binance.get_funding_rate_percentile(symbol, funding_rate)
            if funding_rate is not None else None
        )
        # A5 (2026-06-07): top-trader LSR(스마트머니) + taker flow. 공개 무키 엔드포인트.
        # 검증된 순수 추가 데이터(snapshot 필드, 소비자 없어도 attribution 오염 0) →
        # 정책상 default ON([[feedback_verified_features_default_on]]). basis_pct 배선과 동형.
        # baseline(z-score history)을 지금부터 누적 → 소비자 준비 시 즉시 가용.
        # rollback=CRYPTO_A5_POSITIONING_ENABLED=0(얽힘 의심 시만 OFF).
        _a5_on = _os_ltf.getenv(
            "CRYPTO_A5_POSITIONING_ENABLED", "1"
        ).strip() not in ("0", "false", "no", "off")
        top_long_short_ratio = (
            self._binance.get_top_trader_long_short_ratio(symbol) if _a5_on else None
        )
        taker_buy_sell_ratio = (
            self._binance.get_taker_buy_sell_ratio(symbol) if _a5_on else None
        )
        orderbook = self._binance.get_orderbook(symbol)

        # Fallback mark_price to last candle close if API fails
        if mark_price is None and candles_15m:
            mark_price = candles_15m[-1].close
        if mark_price is None:
            mark_price = 0.0

        us_indices = self._us_market.get_live_snapshot()
        macro_events = tuple(self._events.get_macro_events(lookahead_hours=4))
        earnings_events = tuple(self._earnings.get_earnings_events(lookahead_days=3))
        social_events = tuple(self._social.get_social_events(lookback_hours=2))
        fear_greed_index = self._fear_greed.get_index()

        # IMP-055: 마이크로스트럭처 집계 (graceful degradation — 실패 시 None)
        import os as _os
        _micro_enabled = _os.getenv("CRYPTO_MICROSTRUCTURE_ENABLED", "1").strip() not in ("0", "false", "no", "off")
        microstructure: Optional[dict] = None
        if _micro_enabled:
            try:
                microstructure = self._micro.fetch_all(symbol)
            except Exception:  # noqa: BLE001
                pass

        # IMP-062 (2026-05-23): liquidation_usdt 실연결.
        # Binance 공개 API는 forceOrders 미제공 → microstructure heuristic
        # (wick + OI drop + volume spike) 결과를 USDT 추정값으로 매핑.
        # 부호 정책 (alt_gate._derive_liquidation_signal 참조):
        #   양수 = long 청산 (cascade_direction="long_liquidation")
        #   음수 = short 청산 (cascade_direction="short_liquidation")
        # 추정 공식: last_5m_candle.volume × close × strength.
        # 정확값 아님 — heuristic 기반. 정확한 청산량은 인증 forceOrders WebSocket 필요.
        liquidation_usdt: float = 0.0
        _liq_enabled = _os.getenv(
            "CRYPTO_LIQUIDATION_ESTIMATE_ENABLED", "1"
        ).strip() not in ("0", "false", "no", "off")
        if _liq_enabled and microstructure:
            _liq_block = microstructure.get("liquidations") or {}
            if _liq_block.get("detected") and candles_5m:
                _last5 = candles_5m[-1]
                _strength = float(_liq_block.get("strength", 0.0) or 0.0)
                _magnitude = max(0.0, _last5.volume * _last5.close * _strength)
                _direction = _liq_block.get("cascade_direction", "")
                if _direction == "long_liquidation":
                    liquidation_usdt = _magnitude
                elif _direction == "short_liquidation":
                    liquidation_usdt = -_magnitude
                # else: cascade_direction unknown → keep 0.0

        _vol_state_obj = _compute_vol_state_obj(candles_1h)  # AB-0026/0028 D1: vol_state + vol_of_vol

        # 뉴스 통합 N1: 기본 시스템으로 news_feed 캐시에서 심볼별 최근 뉴스 → snapshot.news(as_dict tuple). record/LLM-context
        # 전용(news_sentiment float 는 미설정 → events.py 진입 리스크게이트 도먼트 유지).
        _news_tuple: Tuple[dict, ...] = ()
        if _os.getenv("CRYPTO_NEWS_FEED_ENABLED", "1").strip().lower() in ("1", "true", "yes", "on"):
            try:
                from trade.observe.scanner import news_feed as _nf
                try:
                    _nf_limit = int(_os.getenv("CRYPTO_NEWS_FEED_LIMIT", "8"))
                except (TypeError, ValueError):
                    _nf_limit = 8
                try:
                    _nf_ttl = float(_os.getenv("CRYPTO_NEWS_FEED_TTL_SEC", "180"))
                except (TypeError, ValueError):
                    _nf_ttl = 180.0
                _items = _nf.get_recent_news_cached([symbol], limit=max(1, _nf_limit), ttl_sec=_nf_ttl)
                _news_tuple = tuple(n.as_dict() for n in _items)
            except Exception:  # noqa: BLE001 — 뉴스 fetch 실패는 흡수(스냅샷 흐름 무영향)
                _news_tuple = ()

        return MarketSnapshot(
            symbol=symbol,
            mark_price=mark_price,
            funding_rate=funding_rate or 0.0,
            candles_15m=candles_15m,
            candles_1h=candles_1h,
            candles_4h=candles_4h,
            candles_1d=candles_1d,
            candles_1m=candles_1m,
            candles_3m=candles_3m,
            candles_5m=candles_5m,
            candles_30m=candles_30m,
            candles_1w=candles_1w,
            candles_1mo=candles_1mo,
            open_interest_change_pct=oi_change_pct,
            long_short_ratio=long_short_ratio,
            long_short_ratio_pct=long_short_ratio_pct,
            funding_pct=funding_pct,
            top_long_short_ratio=top_long_short_ratio,
            taker_buy_sell_ratio=taker_buy_sell_ratio,
            liquidation_usdt=liquidation_usdt,
            basis_pct=basis_pct,
            orderbook=orderbook,
            us_indices=us_indices,
            macro_events=macro_events,
            earnings_events=earnings_events,
            social_events=social_events,
            fear_greed_index=fear_greed_index,
            microstructure=microstructure,
            regime=_resolve_market_regime(),
            vol_state=_vol_state_obj.state,
            vol_of_vol_high=_vol_state_obj.vol_of_vol_high,
            news=_news_tuple,
        )

    def scan(self, symbols: Iterable[str]) -> List[MarketSnapshot]:
        # IMP-063 (2026-05-23): per-symbol I/O bound (binance + yfinance +
        # news/social) → ThreadPoolExecutor 병렬 수집으로 wall-clock 단축.
        # 토글: CRYPTO_SCAN_PARALLEL_ENABLED (default ON).
        # Workers : CRYPTO_SCAN_PARALLEL_WORKERS (default 4).
        syms = list(symbols)
        import os as _os_sp
        _parallel_on = _os_sp.getenv(
            "CRYPTO_SCAN_PARALLEL_ENABLED", "1"
        ).strip().lower() in ("1", "true", "yes", "on")
        if not _parallel_on or len(syms) <= 1:
            return [self.get_snapshot(s) for s in syms]
        try:
            _workers = max(1, int(_os_sp.getenv("CRYPTO_SCAN_PARALLEL_WORKERS", "4")))
        except (TypeError, ValueError):
            _workers = 4
        _workers = min(_workers, len(syms))
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=_workers, thread_name_prefix="scan") as pool:
            # pool.map preserves input order — needed by downstream callers.
            return list(pool.map(self.get_snapshot, syms))
