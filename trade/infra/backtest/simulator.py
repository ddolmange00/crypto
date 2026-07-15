"""Backtest simulator — zero lookahead-bias event loop.

Usage:
    config = BacktestConfig(symbol="BTCUSDT", primary_tf="15m")
    simulator = BacktestSimulator()
    trades = simulator.run(config)

Lookahead 안전성 (검증됨 — #22 Codex /codex-quant + backtester 2렌즈):
- HTF 바는 ``open+tf_duration <= current_ts`` 닫힌 봉만 사용(`_closed_higher_slice`, 2026-06-07 sweep).
- primary 바 i 는 자신의 close 까지만(미래 i+1+ 미참조), enriched(OI/LSR/funding)=at_or_before.
- forming(미완성) 마지막 봉은 `data_loader._drop_forming_tail` 가 제거(IMP-250 라이브 parity, #22).

알려진 *낙관* 모델링 가정 (ground-truth 아님 — 실전은 이보다 보수적, 절대수익 신뢰 금지):
- intrabar SL/TP 우선순위: 캔들 방향 휴리스틱(bullish-long/bearish-short → TP 우선). 한 봉에서
  SL·TP 둘 다 닿으면 보수적 SL-first 가 아니라 방향 추정 → 낙관 편향 가능(#22 Codex S1).
- 체결가: 진입/청산이 신호가·SL/TP 지정가 exact fill(슬리피지·미체결·gap-through open 무시).
- fee: taker 0.04%(BacktestConfig.fee_rate) — 실 Binance VIP0 taker 0.05% 보다 낙관, slippage 0,
  funding net-R 미반영. → **스윙/고TF 상대비교 전용, scalp·절대수익 신뢰 금지**.
- metrics Sharpe=√252 고정 annualization(거래빈도 무관) → TF 간 절대비교 부정확(#22 S1).
- param_optimizer holdout=고정구간 다중평가(deflated-Sharpe/WFE 미적용) → 과적합 보정 backlog.
"""

from __future__ import annotations

import contextlib
import logging
import math
import os
import tempfile
from bisect import bisect_left, bisect_right
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from config.settings import Settings
from trade.infra.backtest.data_loader import load_candles
from trade.infra.backtest.enriched_data_loader import (
    EnrichedPoint,
    EnrichedSeries,
    load_cached_enriched_points,
    period_ms,
)
from trade.infra.backtest.engine_presets import ALWAYS_ON_META
from trade.entry.leverage_policy import resolve_leverage
from trade.levels.targets import (
    TRAIL_DONCHIAN,
    TPPolicy,
    compute_donchian_trail_long,
    compute_donchian_trail_short,
    resolve_tp_policy,
)
from trade.observe.scanner.market_data import Candle, MarketSnapshot
# P4 Slice-1 (라이브 결정 spine parity): EV 게이트 + risk_engine 을 라이브와 동일 SSOT 로 재사용
# (백테 낙관 편향 축소 — 두 게이트 모두 진입을 줄이는 방향만). rr=라이브 compute_rr, EV 판정=
# is_negative_ev, p_win=setup_win_prior(engine_health 디스크 미read → 백테 재현성 보존).
from trade.entry.entry_quality_score import (
    breakeven_win_rate,
    compute_rr,
    cost_r_from_geometry,
    is_negative_ev,
)
from trade.entry.win_prior import setup_win_prior
from trade.risk.risk_engine import RiskContext, RiskEngine
from trade.execute.base import OrderRequest, OrderSide
from trade.infra.common.time_utils import KST as _KST
# P4 Slice-2 (2026-07-07) — scenario 좌표 경유 백테("one path, two clocks"). 라이브 scenario 순수
# 함수(planner/state-machine/fire adapter)를 그대로 import 재사용(라이브 코드 무변경). _next_state·
# _ttl_min 은 module-private 이나 상태전이/TTL SSOT 라 재사용(lead 설계 — 백테가 별도 상태머신을
# 신설하면 이원화). 캔들 클록으로 elapsed/state_elapsed 를 주입해 벽시계 대신 봉 timestamp 만 사용.
from trade.strategy.scenario.zone_scenario import build_zone_scenario
from trade.strategy.scenario.fire import build_scenario_signal
from trade.strategy.scenario.queue import _next_state, _ttl_min
from trade.strategy.scenario.types import (
    ABORT,
    APPROACH_CONFIRM,
    ENTER_1,
    EXPIRED,
    INVALIDATED,
    RUNAWAY,
    WATCH,
)
import trade.risk.kill_switch as _kill_switch_module
import trade.entry.score_funnel as _score_funnel_module
from trade.strategy.engines.al_brooks_second_entry_signal import AlBrooksSecondEntryEngine
from trade.strategy.alt_gate import evaluate_alt_gate
from trade.strategy.engines.breakdown_signal import BreakdownSignalEngine
from trade.strategy.engines.cvd_divergence_signal import CVDDivergenceSignalEngine
from trade.strategy.engines.elliott_wave_signal import ElliottWaveSignalEngine
from trade.strategy.engines.fibonacci_pullback_signal import FibonacciPullbackSignalEngine
from trade.strategy.engines.funding_contrarian_signal import FundingContrarianSignalEngine
from trade.strategy.engines.fvg_signal import FVGSignalEngine
from trade.strategy.engines.long_short_ratio_signal import LongShortRatioExtremeEngine
from trade.strategy.engines.crowded_squeeze_signal import CrowdedSqueezeSignalEngine
from trade.strategy.engines.donchian_volume_breakout_signal import DonchianVolumeBreakoutSignalEngine
from trade.strategy.engines.session_range_breakout_signal import SessionRangeBreakoutSignalEngine
from trade.strategy.engines.funding_flow import FundingFlowSignalEngine
from trade.entry.grade import classify_grade
from trade.entry.trade_style_policy import resolve_trade_style  # TF_STYLE_SR_REDESIGN
from trade.strategy.engines.liquidation_recover import LiquidationRecoverSignalEngine
from trade.strategy.engines.momentum_burst_signal import MomentumBurstSignalEngine
from trade.strategy.engines.trend_pullback import TradeSignal, TrendPullbackSignalEngine
from trade.strategy.engines.volatility_contraction import VolatilityContractionSignalEngine
from trade.strategy.engines.vwap_reclaim_signal import VWAPReclaimSignalEngine
from trade.strategy.engines.wyckoff_spring_signal import WyckoffSpringEngine
from trade.strategy.engines.wyckoff_utad_signal import WyckoffUTADEngine
from trade.strategy.engines.htf_swing_failure_signal import HTFSwingFailureEngine
from trade.strategy.engines.fear_greed_signal import FearGreedExtremeEngine
# IMP-047: Multi-TF 엔진 백테스트 통합 (2026-05-23)
from trade.strategy.engines.multi_tf.scalp_1m_signal import Scalp1mSignalEngine
from trade.strategy.engines.multi_tf.scalp_3m_signal import Scalp3mSignalEngine
from trade.strategy.engines.multi_tf.day_5m_signal import Day5mSignalEngine
from trade.strategy.engines.multi_tf.day_15m_signal import Day15mSignalEngine
# IMP-B2: 보조 엔진 confluence score boosting (2026-05-23)
from trade.strategy.auxiliary_booster import compute_auxiliary_boost

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# P4 Slice-3a (2026-07-07) — fill 정직화(백테 수익 과대평가 축소, 진입/체결을 줄이는 방향만).
# 셋 다 default ON(보수 기본). =0 시 각각 구 낙관 거동으로 rollback.
# ---------------------------------------------------------------------------
def _backtest_next_open_entry_enabled() -> bool:
    """진입 체결가 = 신호 확정 봉 close(구 낙관) 대신 **다음 봉 open**(라이브 next-bar market
    fill parity). default ON. =0 → 구 exact-close 진입."""
    return os.getenv("CRYPTO_BACKTEST_NEXT_OPEN_ENTRY", "1").strip().lower() \
        not in ("0", "false", "no", "off", "")


def _backtest_conservative_fill_enabled() -> bool:
    """TP 체결 판정을 touch(등호포함, 구 낙관) → **penetration**(지정가 관통 요구)으로 보수화.
    SL 은 touch 유지(스톱마켓은 touch 가 현실적 = 더 잘 발화하는 쪽이 보수). default ON. =0 → 구 touch."""
    return os.getenv("CRYPTO_BACKTEST_CONSERVATIVE_FILL", "1").strip().lower() \
        not in ("0", "false", "no", "off", "")


def _backtest_fill_penetration() -> float:
    """TP 지정가 관통 요구 delta(fraction). default 1bp(0.0001) — 보수 최소값(Stage-2 튜닝 대상).
    체결가는 TP 지정가 유지 — delta 는 '체결 여부' 판정에만 적용."""
    raw = os.getenv("CRYPTO_BACKTEST_FILL_PENETRATION_BPS", "1")
    try:
        return max(0.0, float(raw)) / 10_000.0
    except (TypeError, ValueError):
        return 0.0001


def _fee_edge_ceiling_blocks(rr, cost_r) -> bool:
    """W4 L-F #3(backtest-fee-edge-ceiling-not-mirrored): live fee_edge 3단 ceiling 하드게이트 미러.

    live executor._evaluate_fee_edge_ev + _apply_fee_edge_gate 판정 동형:
      · gate OFF(CRYPTO_FEE_EDGE_GATE_ENABLED=0) → no-op(False, 구 거동 보존).
      · breakeven_wr=(1+cost_r)/(rr+1). rr=None(degenerate) → be_wr None → live 와 동일 fail-CLOSED 차단.
      · be_wr ≤ ceiling(0.45) → 통과. > ceiling → classify_fee_edge(legacy=SHADOW=차단 /
        data_gen marginal=EXECUTE=통과) — live 3단 라우팅 그대로.
    cost_r 는 호출부가 EV 게이트와 동일 소스(cost_r_from_geometry)로 주입 = 이원화 방지.
    """
    from trade.entry.gate_policy import (
        classify_fee_edge,
        fee_edge_breakeven_ceiling,
        is_fee_edge_gate_enabled,
        GATE_EXECUTE,
    )
    if not is_fee_edge_gate_enabled():
        return False
    be_wr = breakeven_win_rate(rr, cost_r)
    if be_wr is None:
        return True   # fail-CLOSED (live _evaluate_fee_edge_ev degenerate geometry)
    if be_wr <= fee_edge_breakeven_ceiling():
        return False
    return classify_fee_edge(be_wr).tier != GATE_EXECUTE


# ---------------------------------------------------------------------------
# P4 Slice-3b (2026-07-07) — 라이브 MarketSnapshot 시맨틱 정합.
#
# 구식 _TF_MAP(positional slot)은 primary_tf≠15m 일 때 candles_15m 슬롯에 primary 를,
# candles_1h/4h/1d 슬롯에 *상대적* 상위 TF 를 담아 필드명↔실 TF 가 어긋났다(§3-J latent):
# 예) primary=5m → candles_1h 슬롯에 실제 15m 이 담겨 L1 HTF 게이트 htf_trend_bias(candles_1h)
# 가 엉뚱한 TF 로 판정. 라이브 MarketSnapshot 계약은 **각 candles_* 필드 = 실 TF** 다.
#
# 재편: 각 candles_* 필드에 그 필드의 실 TF 를 담는다.
#  · primary 캔들 → 자기 native 필드(candles_{primary_tf}, 예 primary=1m→candles_1m).
#  · HTF 앵커(_HTF_ANCHORS 중 primary 보다 strict-higher) → candles_15m/1h/4h/1d(실 TF).
#    (15m 포함: 라이브는 candles_15m 상시 적재 — alt_gate/day_15m 가 candles_15m 소비. sub-15m
#     primary 에서 이를 비우면 alt_gate/day_15m 커버리지가 조용히 저하되므로 앵커에 포함.)
#  · 저TF(_LOW_TFS 중 primary 보다 strict-lower) → candles_1m/3m/5m — load_low_tf ON 시에만.
# primary=15m 경로는 앵커=[1h,4h,1d]·저TF 미적재로 구 거동 byte-identical(운영 기본, 회귀 0).
# ---------------------------------------------------------------------------
_TF_TO_FIELD: Dict[str, str] = {
    "1m": "candles_1m",
    "3m": "candles_3m",
    "5m": "candles_5m",
    "15m": "candles_15m",
    "30m": "candles_30m",
    "1h": "candles_1h",
    "4h": "candles_4h",
    "1d": "candles_1d",
    "1w": "candles_1w",
}
# TF 순위(분) — strict-higher/lower 판정용.
_TF_RANK: Dict[str, int] = {
    "1m": 1, "3m": 3, "5m": 5, "15m": 15, "30m": 30,
    "1h": 60, "4h": 240, "1d": 1440, "1w": 10080,
}
# HTF 앵커 — primary 보다 strict-higher 인 것만 native 필드에 실 TF 로 적재(항상).
_HTF_ANCHORS: Tuple[str, ...] = ("15m", "1h", "4h", "1d")
# 저TF native series — primary 보다 strict-lower 인 것만, load_low_tf ON 시 적재.
_LOW_TFS: Tuple[str, ...] = ("1m", "3m", "5m")
# 필드별 슬라이스 봉수(indicator warmup 충분치). primary 필드는 slot_primary(100) 사용.
_FIELD_BARS: Dict[str, int] = {
    "candles_1m": 200, "candles_3m": 200, "candles_5m": 200,
    "candles_15m": 100, "candles_1h": 60, "candles_4h": 60, "candles_1d": 100,
}
_ENRICHED_PERIOD_BY_TF: Dict[str, str] = {
    "1m": "5m",
    "3m": "5m",
    "5m": "5m",
    "15m": "15m",
    "30m": "30m",
    "1h": "1h",
    "4h": "4h",
    "1d": "1d",
    "1w": "1d",
}


def _backtest_load_low_tf(config_value: bool) -> bool:
    """저TF(1m/3m/5m) native 슬롯 적재 여부. default = config.load_low_tf(기본 False → 구 거동
    byte-identical). env CRYPTO_BACKTEST_LOAD_LOW_TF 설정 시 override(CLI 편의). ON 이면 scalp
    엔진(Scalp1m/3m/Day5m)이 15m 폴백 대신 native 저TF 슬롯을 소비(라이브 parity)."""
    raw = os.getenv("CRYPTO_BACKTEST_LOAD_LOW_TF")
    if raw is None:
        return bool(config_value)
    return raw.strip().lower() in ("1", "true", "yes", "on")


def _resolve_context_tfs(primary_tf: str, load_low_tf: bool) -> List[str]:
    """primary 외 적재할 context TF 목록(실 TF). HTF 앵커=strict-higher, 저TF=strict-lower(옵션).

    앵커와 저TF 는 primary 기준 disjoint(strict 비교)라 dedup 불필요 · primary 자신은 제외된다.
    """
    p_rank = _TF_RANK[primary_tf]
    tfs: List[str] = [tf for tf in _HTF_ANCHORS if _TF_RANK[tf] > p_rank]
    if load_low_tf:
        tfs += [tf for tf in _LOW_TFS if _TF_RANK[tf] < p_rank]
    return tfs

# Warmup candles: first N primary bars are skipped to let EMA(50) stabilise
_WARMUP_BARS = 100


def _kst_date_key(ts: datetime) -> str:
    """UTC 캔들 timestamp → KST 거래일 키(YYYY-MM-DD). risk_engine 의 KST 일경계(today_kst,
    _maybe_rollover_locked)와 동일 기준으로 백테 daily_pnl·연속손실을 리셋하기 위함."""
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(_KST).date().isoformat()


@contextlib.contextmanager
def _isolated_runtime_state():
    """백테 실행 동안 라이브 런타임 상태 파일(kill_switch·freq·funnel)을 tmp 로 격리.

    RiskEngine.evaluate_order 는 인스턴스가 아니라 **모듈레벨** should_block_entry()/
    should_block_exit()(kill_switch 상태 경로 디스크 read)와 record_funnel(funnel 디스크 write)을
    호출한다. 격리하지 않으면 백테가 (a)라이브 kill tripped 상태를 읽어 전 진입이 차단되거나(오염)
    (b)라이브 kill/funnel 파일을 생성/누적한다. 실행 동안만 세 경로를 존재하지 않는 tmp 로 치환하고
    종료 시 원복. should_block_entry/exit 로직 자체는 불변 — 우회가 아니라 *상태 소스만* 백테-로컬로.

    W4 L-F (sim-kill-path-global-swap 봉합, deep-review S2 latent_coupling): 과거엔 kill/freq/funnel
    경로를 **모듈 전역**으로 치환해 같은 프로세스의 *다른* 스레드(라이브 monitor/scan)가 그 시간창
    동안 tmp 를 읽어 kill 이 눈멀 수 있었다(latent 벡터). 이제 kill_switch.isolated_state_paths /
    score_funnel.isolated_funnel_path 로 **현재(백테) 스레드만** override 한다 → 라이브 스레드는
    blind window 없이 실 kill 파일을 계속 읽는다. 스레드-로컬 스코프라 중첩/동시 run 도 스레드별로
    독립(전역 스왑 원복 경합 제거) — 구 비재진입 락 불필요. backtest.py --parallel 은 multiprocessing.
    """
    with tempfile.TemporaryDirectory(prefix="bt_runtime_state_") as _tmp:
        _tmpd = Path(_tmp)
        with _kill_switch_module.isolated_state_paths(
            str(_tmpd / "kill_switch.json"),
            str(_tmpd / "freq_kill_deque.json"),
        ), _score_funnel_module.isolated_funnel_path(_tmpd / "funnel_events.jsonl"):
            yield


@dataclass
class BacktestConfig:
    symbol: str
    primary_tf: str
    years: int = 5
    initial_balance: float = 10_000.0
    max_risk_per_trade_pct: float = 0.005  # 0.5% of balance per trade
    max_leverage: int = 2
    fee_rate: float = 0.0004               # 0.04% taker fee each side
    min_score: int = 0                     # minimum analysis_score to enter
    # 무기 세트: 활성화할 엔진 ID 집합 (None = 전체)
    # memory/feedback_weapon_sets.md 정책
    enabled_engines: object = None
    # IMP-014: 미국 세션 진입 전 강제 청산 시뮬레이션
    # 지정된 UTC hour에 미실현 수익(unrealized_pnl > 0) 포지션을 candle.close에 강제 청산
    # 손실 포지션은 trailing SL에 맡김 (변동성 노출 차단 목적)
    force_close_winners_at_utc_hour: object = None
    # IMP-035: 특정 UTC hour 범위에서 신규 진입 차단 (Tuple[int, int] = (start, end), inclusive)
    # 예: (13, 21) → UTC 13~21시 진입 금지 (미국 세션 변동성 노이즈 회피)
    block_entry_utc_hours: object = None
    # IMP-B2: 보조 엔진 confluence score boosting
    # None → 비활성 (default OFF). 채워져 있으면 해당 engine ID 집합을 보조 엔진으로 사용.
    # 챔피언 신호 선택 후, 보조 엔진이 동일 방향 발화 시 analysis_score 가산.
    # 예: resolve_preset("BOOSTER_SET") 반환값을 넘기면 4개 엔진이 부스터로 동작.
    aux_booster_engines: object = None  # Optional[Set[str]] — engine ID 집합
    # IMP-075 (10차 검수 — 결함 7): backtest regime sweep 지원.
    # "on" / "neutral" / "off" — YAML cell 의 on/off 셀까지 백테스트 가능.
    # default neutral 으로 기존 호출자와 하위호환 유지.
    regime: str = "neutral"
    # Phase 4-A: live entry gating parity.
    # True by default so backtest threshold results do not overestimate alt
    # opportunities that live alt_gate would block. Set False only for raw
    # engine research.
    apply_alt_gate: bool = True
    alt_gate_reference_symbol: str = "BTCUSDT"
    # R10-1 (2026-05-30) backtest-live parity: 후보 선택 시 학습 weapon_weight 적용.
    # default False (기존 backtest 동작 보존). Loop B grid / parity 검증 시 True.
    # weapon_weights_override 미지정 시 data/weapon_weights.json 로드.
    apply_weapon_weights: bool = False
    weapon_weights_override: object = None  # Optional[dict[str, float]]
    # task #9 / IMP-237 (2/2) backtest-live regime parity.
    # True → per-bar regime 을 정적 config.regime 대신 daily_bias verdict 에서 동적 산출
    # (live executor 와 동일 SSOT regime_from_bias_verdict). default False = 기존 정적 동작.
    # 입력: BTC 4h/1d 캔들(lookahead-safe) + 과거 US 일지수(yfinance, 키 불필요).
    # btc.d/basis/김프 등 live 네트워크 성분은 daily_bias(fetch_live_market_data=False)로 제외.
    dynamic_regime: bool = False
    regime_reference_symbol: str = "BTCUSDT"
    # P4 Slice-3b (2026-07-07) backtest-live 저TF parity. True → 1m/3m/5m native 캔들을
    # candles_1m/3m/5m 슬롯에 적재(닫힌 봉만, no-lookahead) → scalp 엔진(Scalp1m/3m/Day5m)이
    # 15m 폴백 대신 native 저TF 를 소비(라이브 동형). default False = 구 거동 byte-identical
    # (데이터 로드 비용·기존 백테 재현성 보존). env CRYPTO_BACKTEST_LOAD_LOW_TF 로도 override.
    load_low_tf: bool = False
    # P4 Slice-2 (2026-07-07): 진입 경로 = zone 시나리오 좌표 경유("one path, two clocks").
    # True → best_signal 확정 후 직진입 대신 build_zone_scenario 로 시나리오를 in-memory 큐에 적재하고,
    # 매 봉 캔들 클록으로 _next_state 상태전이(WATCH→APPROACH_CONFIRM→ENTER_1)를 돌려 좌표(enter1)에
    # 도달한 봉에서만 build_scenario_signal→EV/risk 게이트→진입한다(라이브 scenario 경로 parity).
    # default False → 구 Slice-1 직진입 경로 byte-identical(직진입 코드 무변경).
    use_scenario_path: bool = False


@dataclass
class ClosedTrade:
    entry_time: datetime
    exit_time: datetime
    side: str                # "long" | "short"
    entry_price: float
    exit_price: float
    quantity: float
    pnl_usdt: float
    pnl_r: float             # pnl_usdt / initial_risk_usdt
    exit_reason: str         # "sl" | "tp1" | "tp2" | "end_of_data"
    engine_id: str
    analysis_score: int
    regime: str = "neutral"  # 진입 bar 의 regime (dynamic_regime ON 시 per-bar, OFF 시 config.regime).
                             # 백테 per-regime 성과 분해(regime별 숏 edge 측정)용. 기본 neutral.


# ---------------------------------------------------------------------------
# Internal open position state
# ---------------------------------------------------------------------------
@dataclass
class _OpenPosition:
    side: str
    entry_price: float
    stop_loss: float
    take_profit_1: float
    take_profit_2: float
    quantity: float          # total units
    quantity_remaining: float
    tp1_hit: bool
    entry_time: datetime
    engine_id: str
    analysis_score: int
    initial_risk_usdt: float  # quantity * |entry - sl| at open
    grade: str = ""           # A+/A/B (Step 11)
    tp_policy: TPPolicy = None  # 등급별 TP 전략 (Step 12)
    regime: str = "neutral"   # 진입 bar regime (per-regime 성과 분해용 — ClosedTrade 로 전달).


def _engine_id(engine) -> str:
    return type(engine).__name__


def _build_snapshot(
    symbol: str,
    primary_tf: str,
    primary_candles: List[Candle],
    i: int,
    context_tf_data: Dict[str, List[Candle]],
) -> MarketSnapshot:
    """Build a MarketSnapshot at bar i without lookahead bias (live semantic parity).

    primary_candles[:i+1] are available (inclusive of current bar i).
    ``context_tf_data`` maps *real* TF key(예 "1h") → 그 TF 전체 캔들. 각 필드에는 자기 실 TF 를
    담는다: primary 는 native 필드(candles_{primary_tf}), context TF 는 자기 native 필드.

    닫힌-봉 경계(2벌 — 정직 서술):
    - **HTF 앵커**(primary 보다 높은 TF): ``bar.timestamp + tf_delta <= current_ts``(primary 봉 i
      **open** 기준) — pre-existing 보수 semantics 유지(라이브 대비 ≤1봉 보수, 변경 금지).
    - **저TF**(``_LOW_TFS``, primary 보다 낮은 TF): 경계 = primary 봉 i **close**(=open+primary_delta).
      백테 결정 시점은 봉 i close 인데 open 기준이면 저TF 가 최대 1 primary봉 stale — bar i 내부에서
      닫힌 저TF 봉은 결정 시점에 실재 정보이므로 포함이 진짜 라이브 패리티(lookahead 아님, lead
      REFUTE 검증). 미래 봉(bar i close 이후 닫힘)은 여전히 미포함.
    """
    current_bar = primary_candles[i]
    current_ts = current_bar.timestamp
    # 저TF 경계 = primary 봉 i close 시각(open + primary TF duration).
    bar_i_close = current_ts + timedelta(minutes=_TF_RANK[primary_tf])
    p_rank = _TF_RANK[primary_tf]

    # Primary slot: last 100 primary bars up to and including i (native 필드에 배치)
    slot_primary = primary_candles[max(0, i - 99): i + 1]

    def _ctx_slice(tf_key: str, count: int) -> List[Candle]:
        bars = context_tf_data.get(tf_key, [])
        if not bars:
            return []
        # lookahead fix (2026-06-07 lookahead sweep, S0): 봉은 open+tf_duration 에 '닫힌다'.
        # 과거 `b.timestamp < current_ts`(open time)는 current_ts 를 **포함하는 forming 봉**(종가=미래)
        # 을 끼워넣어 백테를 인플레했다. tf_duration 을 바 간격으로 도출해 **닫힌 바만** 포함.
        # cutoff: HTF=bar i open(보수, pre-existing) / 저TF=bar i close(결정시점 패리티 — docstring).
        cutoff = bar_i_close if _TF_RANK[tf_key] < p_rank else current_ts
        if len(bars) >= 2:
            tf_delta = bars[1].timestamp - bars[0].timestamp
            eligible = [b for b in bars if b.timestamp + tf_delta <= cutoff]
        else:
            eligible = [b for b in bars if b.timestamp < cutoff]  # 단일 바 폴백
        return eligible[-count:] if eligible else []

    # 필드별 캔들 배치(각 필드 = 실 TF). primary → native 필드, context TF → native 필드.
    candles_by_field: Dict[str, List[Candle]] = {
        _TF_TO_FIELD[primary_tf]: list(slot_primary),
    }
    for tf_key in context_tf_data:
        field = _TF_TO_FIELD[tf_key]
        candles_by_field[field] = _ctx_slice(tf_key, _FIELD_BARS.get(field, 60))

    _bt_vs = _bt_vol_state_obj(candles_by_field.get("candles_1h", []))  # AB-0026/0028 D1
    return MarketSnapshot(
        symbol=symbol,
        mark_price=current_bar.close,
        funding_rate=0.0,
        candles_15m=candles_by_field.get("candles_15m", []),
        candles_1h=candles_by_field.get("candles_1h", []),
        candles_4h=candles_by_field.get("candles_4h", ()),
        candles_1d=candles_by_field.get("candles_1d", ()),
        candles_1m=candles_by_field.get("candles_1m", ()),
        candles_3m=candles_by_field.get("candles_3m", ()),
        candles_5m=candles_by_field.get("candles_5m", ()),
        candles_30m=candles_by_field.get("candles_30m", ()),
        candles_1w=candles_by_field.get("candles_1w", ()),
        open_interest_change_pct=None,
        long_short_ratio=None,
        liquidation_usdt=None,
        basis_pct=None,
        news_sentiment=None,
        event_flags=(),
        orderbook=None,
        us_indices=None,
        macro_events=(),
        earnings_events=(),
        speech_events=(),
        social_events=(),
        vol_state=_bt_vs.state,                       # AB-0026 D1: live/backtest parity (lookahead-safe slice)
        vol_of_vol_high=_bt_vs.vol_of_vol_high,        # AB-0028
    )


def _bt_vol_state_obj(candles_1h):
    """AB-0026/0028 D1: backtest 1h 슬라이스(과거만) → VolState. 실패/부족 시 unknown."""
    try:
        from trade.observe.analysis.vol_state import compute_vol_state
        return compute_vol_state(list(candles_1h))
    except Exception:  # noqa: BLE001
        from trade.observe.analysis.vol_state import VolState, UNKNOWN
        return VolState(UNKNOWN, 0.0, 50.0, False, 0)


def _find_candle_index_at_or_before(
    candle_timestamps: List[datetime],
    current_ts: datetime,
) -> Optional[int]:
    """Return the last candle index whose timestamp is <= current_ts."""
    idx = bisect_right(candle_timestamps, current_ts) - 1
    return idx if idx >= 0 else None


def _closed_higher_slice(
    candles: List[Candle],
    timestamps: List[datetime],
    current_ts: datetime,
    count: int,
) -> List[Candle]:
    """Last ``count`` higher-TF candles **closed** at or before ``current_ts``.

    lookahead fix (2026-06-07): 바는 open+tf_duration 에 닫힌다. 과거 `bisect_left(ts<current_ts)`
    는 _higher_slice 와 동일하게 **forming HTF 바**(open<current_ts but 미닫힘, 종가=미래)를
    포함했다(주석 'never included' 는 거짓이었음). tf_duration 을 timestamp 간격으로 도출해
    닫힌 바만(open+tf_delta ≤ current_ts). dynamic-regime BTC trend reconstruction 용.
    """
    if not timestamps:
        return []
    if len(timestamps) >= 2:
        tf_delta = timestamps[1] - timestamps[0]
        idx = bisect_right(timestamps, current_ts - tf_delta)  # # bars closed by current_ts
    else:
        idx = bisect_left(timestamps, current_ts)
    if idx <= 0:
        return []
    return candles[max(0, idx - count): idx]


def _build_reference_snapshot(
    symbol: str,
    primary_tf: str,
    primary_candles: List[Candle],
    candle_timestamps: List[datetime],
    current_ts: datetime,
    context_tf_data: Dict[str, List[Candle]],
) -> Optional[MarketSnapshot]:
    """Build a reference-symbol snapshot without looking past current_ts."""
    ref_i = _find_candle_index_at_or_before(candle_timestamps, current_ts)
    if ref_i is None:
        return None
    return _build_snapshot(symbol, primary_tf, primary_candles, ref_i, context_tf_data)


def _apply_enriched_point(
    snapshot: MarketSnapshot,
    point: Optional[EnrichedPoint],
) -> MarketSnapshot:
    if point is None:
        return snapshot
    return replace(
        snapshot,
        funding_rate=(
            float(point.funding_rate)
            if point.funding_rate is not None
            else snapshot.funding_rate
        ),
        open_interest_change_pct=(
            float(point.open_interest_change_pct)
            if point.open_interest_change_pct is not None
            else snapshot.open_interest_change_pct
        ),
        long_short_ratio=(
            float(point.long_short_ratio)
            if point.long_short_ratio is not None
            else snapshot.long_short_ratio
        ),
    )


def _try_close_position(
    pos: _OpenPosition,
    candle: Candle,
    fee_rate: float,
    tp_pen: float = 0.0,
) -> Optional[ClosedTrade]:
    """Evaluate one candle against an open position.

    Returns a ClosedTrade if fully closed, else None (and mutates pos for partial TP1).
    Intra-bar priority:
    - Bearish candle (close < open): SL checked first for longs (short favoured TP first)
    - Bullish candle (close > open): TP checked first for longs (long favoured)

    ``tp_pen`` (P4 Slice-3a): TP 지정가 관통 요구 delta(fraction). >0 이면 touch(등호) 대신
    penetration 을 요구해 TP 체결을 보수화한다(limit 성 체결만). SL 은 touch 유지(=0 미적용).
    """
    is_bullish = candle.close >= candle.open

    if pos.side == "long":
        if is_bullish:
            # TP priority
            return _long_tp_priority(pos, candle, fee_rate, tp_pen)
        else:
            # SL priority
            return _long_sl_priority(pos, candle, fee_rate, tp_pen)
    else:  # short
        if is_bullish:
            # SL priority for shorts on bullish candle
            return _short_sl_priority(pos, candle, fee_rate, tp_pen)
        else:
            # TP priority for shorts on bearish candle
            return _short_tp_priority(pos, candle, fee_rate, tp_pen)


def _make_closed_trade(
    pos: _OpenPosition,
    exit_price: float,
    exit_time: datetime,
    exit_reason: str,
    qty: float,
    fee_rate: float,
) -> ClosedTrade:
    if pos.side == "long":
        raw_pnl = (exit_price - pos.entry_price) * qty
    else:
        raw_pnl = (pos.entry_price - exit_price) * qty

    entry_fee = qty * pos.entry_price * fee_rate
    exit_fee  = qty * exit_price * fee_rate
    pnl_usdt  = raw_pnl - entry_fee - exit_fee

    if pos.initial_risk_usdt > 0:
        pnl_r = pnl_usdt / pos.initial_risk_usdt
    else:
        pnl_r = 0.0

    return ClosedTrade(
        entry_time=pos.entry_time,
        exit_time=exit_time,
        side=pos.side,
        entry_price=pos.entry_price,
        exit_price=exit_price,
        quantity=qty,
        pnl_usdt=pnl_usdt,
        pnl_r=pnl_r,
        exit_reason=exit_reason,
        engine_id=pos.engine_id,
        analysis_score=pos.analysis_score,
        regime=getattr(pos, "regime", "neutral"),
    )


def _handle_long_tp1(pos: _OpenPosition, candle: Candle, fee_rate: float) -> ClosedTrade:
    """Long TP1 hit — 등급별 분기: B는 100% 청산, A/A+는 50% + BE.

    IMP-119 (2026-05-26): BE 이동 시 ``compute_be_offset_raw`` 사용 — runtime
    IMP-118 과 동일 fee/slippage-aware offset 적용. default OFF 일 때 기존
    정확 entry 동작 보존 (offset=0).
    """
    from trade.manage.breakeven_r import compute_be_offset_raw

    policy = pos.tp_policy
    qty_to_close = pos.quantity * (policy.tp1_qty_pct if policy else 0.5)
    pos.tp1_hit = True
    if policy and policy.move_to_be_at_tp1:
        offset = compute_be_offset_raw(
            pos.entry_price, pos.stop_loss, fee_rate=fee_rate
        )
        pos.stop_loss = pos.entry_price + offset  # LONG: +offset (favourable)
    pos.quantity_remaining = pos.quantity - qty_to_close
    if policy and policy.close_at_tp1:
        # B 등급: TP1에서 100% 종료
        pos.quantity_remaining = 0.0
    return _make_closed_trade(pos, pos.take_profit_1, candle.timestamp, "tp1", qty_to_close, fee_rate)


def _handle_short_tp1(pos: _OpenPosition, candle: Candle, fee_rate: float) -> ClosedTrade:
    """Short TP1 hit — 동일 정책 + IMP-119 fee/slippage-aware BE offset."""
    from trade.manage.breakeven_r import compute_be_offset_raw

    policy = pos.tp_policy
    qty_to_close = pos.quantity * (policy.tp1_qty_pct if policy else 0.5)
    pos.tp1_hit = True
    if policy and policy.move_to_be_at_tp1:
        offset = compute_be_offset_raw(
            pos.entry_price, pos.stop_loss, fee_rate=fee_rate
        )
        pos.stop_loss = pos.entry_price - offset  # SHORT: -offset (favourable)
    pos.quantity_remaining = pos.quantity - qty_to_close
    if policy and policy.close_at_tp1:
        pos.quantity_remaining = 0.0
    return _make_closed_trade(pos, pos.take_profit_1, candle.timestamp, "tp1", qty_to_close, fee_rate)


def _long_tp_priority(
    pos: _OpenPosition,
    candle: Candle,
    fee_rate: float,
    tp_pen: float = 0.0,
) -> Optional[ClosedTrade]:
    """Bullish candle: TP checked before SL for long positions.

    P4 Slice-3a: TP 는 지정가 ``×(1+tp_pen)`` 관통을 요구(penetration, 보수). SL 은 touch 유지.
    """
    if not pos.tp1_hit and candle.high >= pos.take_profit_1 * (1.0 + tp_pen):
        return _handle_long_tp1(pos, candle, fee_rate)

    if pos.tp1_hit and candle.high >= pos.take_profit_2 * (1.0 + tp_pen):
        qty = pos.quantity_remaining
        return _make_closed_trade(pos, pos.take_profit_2, candle.timestamp, "tp2", qty, fee_rate)

    if candle.low <= pos.stop_loss:
        qty = pos.quantity_remaining
        return _make_closed_trade(pos, pos.stop_loss, candle.timestamp, "sl", qty, fee_rate)

    return None


def _long_sl_priority(
    pos: _OpenPosition,
    candle: Candle,
    fee_rate: float,
    tp_pen: float = 0.0,
) -> Optional[ClosedTrade]:
    """Bearish candle: SL checked before TP for long positions.

    P4 Slice-3a: SL 은 touch 유지(보수). TP 는 지정가 ``×(1+tp_pen)`` 관통 요구.
    """
    if candle.low <= pos.stop_loss:
        qty = pos.quantity_remaining
        return _make_closed_trade(pos, pos.stop_loss, candle.timestamp, "sl", qty, fee_rate)

    if not pos.tp1_hit and candle.high >= pos.take_profit_1 * (1.0 + tp_pen):
        return _handle_long_tp1(pos, candle, fee_rate)

    if pos.tp1_hit and candle.high >= pos.take_profit_2 * (1.0 + tp_pen):
        qty = pos.quantity_remaining
        return _make_closed_trade(pos, pos.take_profit_2, candle.timestamp, "tp2", qty, fee_rate)

    return None


def _short_tp_priority(
    pos: _OpenPosition,
    candle: Candle,
    fee_rate: float,
    tp_pen: float = 0.0,
) -> Optional[ClosedTrade]:
    """Bearish candle: TP checked before SL for short positions.

    P4 Slice-3a: TP 는 지정가 ``×(1−tp_pen)`` 관통을 요구(short 대칭, 보수). SL 은 touch 유지.
    """
    if not pos.tp1_hit and candle.low <= pos.take_profit_1 * (1.0 - tp_pen):
        return _handle_short_tp1(pos, candle, fee_rate)

    if pos.tp1_hit and candle.low <= pos.take_profit_2 * (1.0 - tp_pen):
        qty = pos.quantity_remaining
        return _make_closed_trade(pos, pos.take_profit_2, candle.timestamp, "tp2", qty, fee_rate)

    if candle.high >= pos.stop_loss:
        qty = pos.quantity_remaining
        return _make_closed_trade(pos, pos.stop_loss, candle.timestamp, "sl", qty, fee_rate)

    return None


def _short_sl_priority(
    pos: _OpenPosition,
    candle: Candle,
    fee_rate: float,
    tp_pen: float = 0.0,
) -> Optional[ClosedTrade]:
    """Bullish candle: SL checked before TP for short positions.

    P4 Slice-3a: SL 은 touch 유지(보수). TP 는 지정가 ``×(1−tp_pen)`` 관통 요구.
    """
    if candle.high >= pos.stop_loss:
        qty = pos.quantity_remaining
        return _make_closed_trade(pos, pos.stop_loss, candle.timestamp, "sl", qty, fee_rate)

    if not pos.tp1_hit and candle.low <= pos.take_profit_1 * (1.0 - tp_pen):
        return _handle_short_tp1(pos, candle, fee_rate)

    if pos.tp1_hit and candle.low <= pos.take_profit_2 * (1.0 - tp_pen):
        qty = pos.quantity_remaining
        return _make_closed_trade(pos, pos.take_profit_2, candle.timestamp, "tp2", qty, fee_rate)

    return None


def _scenario_bar_transition(rec, bar, elapsed_min: float, state_elapsed_min: float, tp_pen: float):
    """P4 Slice-2 — OHLC 봉 → (new_state, abort_reason|None). 스칼라-mark predicate ``_next_state``
    (라이브 상태머신, 무변경)를 mark 투영별로 호출하는 얇은 어댑터(라이브 순수성 유지).

    투영/순서 (lead 설계 — 보수 고정):
      ┌───────────────────────┬──────────────┬──────────────┐
      │ 판정                   │ long mark    │ short mark   │
      ├───────────────────────┼──────────────┼──────────────┤
      │ ① abort.invalidated    │ bar.low      │ bar.high     │  (adverse extreme = SL 방향)
      │ ① abort.runaway        │ bar.high     │ bar.low      │  (opposite extreme = thesis 이탈)
      │ ① abort.expiry         │ elapsed_min (mark 무관)     │
      │ ② touch/전이(ENTER_1)  │ bar.low      │ bar.high     │  (favorable extreme) + penetration
      └───────────────────────┴──────────────┴──────────────┘
    ① **abort 우선**(invalidated > runaway > expiry): 하나라도 발화하면 그 봉은 abort 로 종결하고
       진입을 시도하지 않는다(= 보수). ② abort 없으면 favorable extreme 로 자연 전이(WATCH→APPROACH
       →ENTER_1). ENTER_1 도달은 Slice-3a penetration(``enter1×(1∓tp_pen)`` 관통)을 **추가** 요구 —
       미달이면 APPROACH_CONFIRM 로 보류(미진입, limit 성 체결 정합).
    long 은 adverse(SL)==favorable(enter) 둘 다 ``bar.low`` (short 둘 다 ``bar.high``) → 실제 호출은
       2 투영(겸용 favorable + opposite). 큐 rec 은 항상 WATCH/APPROACH_CONFIRM(ENTER 후 즉시 제거)
       이라 ENTER_2/leg2 상태는 발생하지 않는다.
    라이브 대비 차이 기록(lead S3 — 보수 방향): 라이브는 pass 주기(분)마다 스칼라 mark 를 시간순 평가하나
       백테는 1봉 granularity(봉 극단 투영)라 봉 내 시간순서 미상 → abort 우선 고정(같은 봉 abort+touch
       공존 시 항상 abort 종결 = 진입 기회 일부 상실, 낙관 편향 없음).
    """
    side = str(rec.get("side") or "").lower()
    hi = float(bar.high)
    lo = float(bar.low)
    fav = lo if side == "long" else hi   # invalidated(adverse) == enter(favorable) 동일 극단
    opp = hi if side == "long" else lo   # runaway 극단
    # ① abort: favorable 투영은 invalidated/expiry, opposite 투영은 runaway/expiry 를 노출한다.
    _ns_f, _ar_f = _next_state(rec, fav, elapsed_min, state_elapsed_min)
    if _ar_f == INVALIDATED:
        return ABORT, INVALIDATED
    _ns_o, _ar_o = _next_state(rec, opp, elapsed_min, state_elapsed_min)
    if _ar_o == RUNAWAY:
        return ABORT, RUNAWAY
    if EXPIRED in (_ar_f, _ar_o):
        return ABORT, EXPIRED
    # ② 전이: favorable extreme 결과가 자연 전이. ENTER_1 은 penetration 추가 요구(미달=보류).
    if _ns_f == ENTER_1:
        enter1 = float(rec.get("enter1") or 0.0)
        if enter1 > 0:
            reached = (lo <= enter1 * (1.0 - tp_pen)) if side == "long" \
                else (hi >= enter1 * (1.0 + tp_pen))
            if not reached:
                return APPROACH_CONFIRM, None   # 터치했으나 penetration 미달 → 보류(미진입)
    return _ns_f, _ar_f


class BacktestSimulator:
    """Run all 5 signal engines over historical candle data."""

    def __init__(self) -> None:
        base_engines = [
            TrendPullbackSignalEngine(),
            BreakdownSignalEngine(),
            VolatilityContractionSignalEngine(),
            LiquidationRecoverSignalEngine(),
            FundingFlowSignalEngine(),
            FibonacciPullbackSignalEngine(),
            MomentumBurstSignalEngine(),
            ElliottWaveSignalEngine(),
            VWAPReclaimSignalEngine(),
            CVDDivergenceSignalEngine(),
            FundingContrarianSignalEngine(),
            LongShortRatioExtremeEngine(),
            CrowdedSqueezeSignalEngine(),
            DonchianVolumeBreakoutSignalEngine(),
            SessionRangeBreakoutSignalEngine(),
            WyckoffSpringEngine(),
            WyckoffUTADEngine(),
            HTFSwingFailureEngine(),
            FearGreedExtremeEngine(),
            FVGSignalEngine(),
            # IMP-047: Multi-TF 엔진 (2026-05-23) — candles_15m 슬롯 사용
            Scalp1mSignalEngine(),
            Scalp3mSignalEngine(),
            Day5mSignalEngine(),
            Day15mSignalEngine(),
        ]
        # 메타 wrapper — 다른 모든 엔진을 inner로 사용
        self._second_entry = AlBrooksSecondEntryEngine()
        self._second_entry.attach_inner_engines(base_engines)
        self._engines = base_engines + [self._second_entry]
        self.last_gate_rejections: Dict[str, int] = {}
        self.last_gate_rejection_examples: List[dict] = []
        self.last_enriched_validation: dict = {}
        # P4 Slice-1: 라이브 결정 spine parity 게이트 스킵 카운터(백테 낙관 편향 축소 계측).
        self.last_ev_blocked: int = 0        # EV<0(is_negative_ev) 로 제외된 진입 수
        # W4 L-F #3(backtest-fee-edge-ceiling-not-mirrored): live fee_edge 3단 ceiling(breakeven_wr>
        # ceiling=0.45 하드게이트)을 백테에 미러 — cost_r 주입은 기존이나 ceiling 하드컷은 부재했다.
        self.last_fee_edge_blocked: int = 0  # fee_edge ceiling(breakeven_wr>0.45) 초과로 제외된 진입 수
        self.last_risk_blocked: int = 0      # RiskEngine.evaluate_order deny 로 제외된 진입 수
        self.last_risk_block_reasons: Dict[str, int] = {}  # deny 사유(상위 1개) 집계
        # P4 Slice-3a: 최근 run 의 fill 모델(next-open/penetration 적용 여부) — 리포트 표기용.
        self.last_fill_model: Dict[str, str] = {}
        # P4 Slice-2: scenario 경로 사용 시 큐 funnel 계측(리포트 표기 — silent 제외 금지).
        self.last_scenario_enqueued: int = 0     # build_zone_scenario 로 큐 적재된 시나리오 수
        self.last_scenario_fired: int = 0        # ENTER_1 도달 후 실제 진입 성사 수
        self.last_scenario_aborted: Dict[str, int] = {}  # abort 사유별(invalidated/runaway/expired) 수
        self.last_scenario_grade_blocked: int = 0  # fire 봉 grade.allow_entry=False 차단 수(직진입 차단과 동형)
        self.last_scenario_alt_blocked: int = 0    # fire 봉 alt_gate 차단 수(S2 — 직진입 parity)
        self.last_scenario_fee_edge_blocked: int = 0  # fire 봉 fee_edge ceiling 차단(scenario 전용 — last_fee_edge_blocked 에도 합산)
        # funnel 자기검증(lead probe S2, 2026-07-07): silent 종결 경로 4종 계측 + scenario 전용 EV/risk 미러.
        self.last_scenario_ev_blocked: int = 0        # fire 봉 EV 차단(scenario 전용 — last_ev_blocked 에도 합산)
        self.last_scenario_risk_blocked: int = 0      # fire 봉 risk deny(scenario 전용 — last_risk_blocked 에도 합산)
        self.last_scenario_fire_signal_none: int = 0  # build_scenario_signal None(좌표무결성/min-SL 거부)
        self.last_scenario_fire_size_none: int = 0    # 사이징 불가(sl/risk_per_unit/quantity ≤0)
        self.last_scenario_fire_guard_skip: int = 0   # fire 전제 guard 실패(enter1≤0·포지션 잔존·style 미상)
        self.last_scenario_leftover: int = 0          # 데이터 종료 시 미종결(WATCH/APPROACH) 큐 잔여

    def get_last_gate_rejections(self) -> Dict[str, int]:
        """Return alt_gate rejection counts from the latest run."""
        return dict(self.last_gate_rejections)

    def get_last_ev_blocked(self) -> int:
        """Return count of entries skipped by the EV gate (is_negative_ev) in the latest run."""
        return self.last_ev_blocked

    def get_last_fee_edge_blocked(self) -> int:
        """Return count of entries skipped by the fee_edge ceiling gate in the latest run."""
        return self.last_fee_edge_blocked

    def get_last_risk_blocked(self) -> int:
        """Return count of entries skipped by RiskEngine.evaluate_order in the latest run."""
        return self.last_risk_blocked

    def get_last_spine_gate_stats(self) -> dict:
        """C4(deep-review): 라이브 spine 게이트(EV+risk) 스킵 집계 — backtest.py CLI/report JSON 노출용.

        silent 제외 금지 원칙: 게이트가 진입을 줄이면 리포트에 얼마나/왜 줄었는지 표기한다.
        """
        return {
            "ev_blocked": self.last_ev_blocked,
            "fee_edge_blocked": self.last_fee_edge_blocked,
            "risk_blocked": self.last_risk_blocked,
            "risk_block_reasons": dict(self.last_risk_block_reasons),
            # P4 Slice-3a: fill 모델(진입 next-open / TP penetration) 적용 여부.
            "fill_model": dict(self.last_fill_model),
            # P4 Slice-2: scenario 경로 큐 funnel(use_scenario_path OFF 이면 전부 0/{}).
            "scenario": self.get_last_scenario_stats(),
        }

    def get_last_scenario_stats(self) -> dict:
        """P4 Slice-2: 최근 run 의 scenario 큐 funnel — use_scenario_path 전용, **자기검증 가능**(lead
        probe S2, 2026-07-07). 모든 enqueued 시나리오는 정확히 한 항에 종결 귀속된다 — silent 경로 0:

        불변식: ``enqueued == fired + Σaborted + ev_blocked + fee_edge_blocked + risk_blocked
                 + grade_blocked + alt_blocked + fire_signal_none + fire_size_none + fire_guard_skip
                 + leftover``

        ev_blocked/fee_edge_blocked/risk_blocked 는 **scenario 전용** 카운터(직진입 겸용
        last_ev_blocked/last_fee_edge_blocked/last_risk_blocked 에도 합산 유지 — 전체 리포트 호환).
        OFF 경로는 큐를 쓰지 않으므로 전 항 0/{}.
        """
        return {
            "enqueued": self.last_scenario_enqueued,
            "fired": self.last_scenario_fired,
            "aborted": dict(self.last_scenario_aborted),
            "ev_blocked": self.last_scenario_ev_blocked,
            "fee_edge_blocked": self.last_scenario_fee_edge_blocked,
            "risk_blocked": self.last_scenario_risk_blocked,
            "grade_blocked": self.last_scenario_grade_blocked,
            "alt_blocked": self.last_scenario_alt_blocked,
            "fire_signal_none": self.last_scenario_fire_signal_none,
            "fire_size_none": self.last_scenario_fire_size_none,
            "fire_guard_skip": self.last_scenario_fire_guard_skip,
            "leftover": self.last_scenario_leftover,
        }

    def get_last_enriched_validation(self) -> dict:
        """Return enriched-data coverage metadata from the latest run."""
        return dict(self.last_enriched_validation)

    def _init_enriched_validation(
        self,
        *,
        symbol: str,
        period: str,
        series: EnrichedSeries,
    ) -> None:
        first_ts = series.points[0].timestamp.isoformat() if series.points else None
        last_ts = series.points[-1].timestamp.isoformat() if series.points else None
        self.last_enriched_validation = {
            "schema_version": 1,
            "symbol": symbol.upper(),
            "period": period,
            "source": "data/backtest_enriched",
            "required_fields": [
                "funding_rate",
                "open_interest_change_pct",
                "long_short_ratio",
            ],
            "points_loaded": len(series),
            "first_point_ts": first_ts,
            "last_point_ts": last_ts,
            "bars_total": 0,
            "coverage": {
                "funding_rate": 0,
                "open_interest_change_pct": 0,
                "long_short_ratio": 0,
            },
            "complete_bars": 0,
            "missing_fields": [
                "funding_rate",
                "open_interest_change_pct",
                "long_short_ratio",
            ],
            "usable": False,
        }

    def _record_enriched_coverage(self, point: Optional[EnrichedPoint]) -> None:
        if not self.last_enriched_validation:
            return
        self.last_enriched_validation["bars_total"] += 1
        if point is None:
            return
        coverage = self.last_enriched_validation["coverage"]
        complete = True
        for field in self.last_enriched_validation["required_fields"]:
            value = getattr(point, field, None)
            if value is None:
                complete = False
                continue
            coverage[field] = int(coverage.get(field, 0)) + 1
        if complete:
            self.last_enriched_validation["complete_bars"] += 1
        missing = [
            field
            for field in self.last_enriched_validation["required_fields"]
            if int(coverage.get(field, 0)) <= 0
        ]
        self.last_enriched_validation["missing_fields"] = missing
        self.last_enriched_validation["usable"] = (
            self.last_enriched_validation["complete_bars"] > 0
            and not missing
        )

    def _record_gate_rejection(
        self,
        *,
        symbol: str,
        side: str,
        tier: str,
        reason: str,
        timestamp: datetime,
    ) -> None:
        reason_key = reason or "unknown"
        self.last_gate_rejections[reason_key] = self.last_gate_rejections.get(reason_key, 0) + 1
        if len(self.last_gate_rejection_examples) < 20:
            self.last_gate_rejection_examples.append({
                "symbol": symbol,
                "side": side,
                "tier": tier,
                "reason": reason_key,
                "timestamp": timestamp.isoformat(),
            })

    def _size_risk_open(
        self,
        *,
        signal,
        entry: float,
        sl: float,
        grade: str,
        style: str,
        applied_leverage,
        best_score,
        engine_id: str,
        entry_time,
        balance: float,
        config: "BacktestConfig",
        bar_regime: str,
        risk_engine,
        risk_settings,
        daily_pnl: float,
        consecutive_losses: int,
        fail_reason_out: Optional[List[str]] = None,
    ) -> Optional["_OpenPosition"]:
        """사이징 + risk_engine 게이트 + _OpenPosition 생성 SSOT(직진입/scenario-fire 공용).

        반환 _OpenPosition(진입) 또는 None(사이징 불가/risk deny — 각 지점 continue 등가). risk deny 시
        last_risk_blocked + reasons 집계. 구 직진입 인라인 로직(Slice-1)을 **byte-identical** 추출한
        것이라 use_scenario_path OFF 경로 결과 불변(공용화로 사이징·risk 로직 이원화 제거).

        fail_reason_out(funnel 자기검증, lead probe S2): None 반환 시 사유 태그("sizing"|"risk")를
        append — scenario fire 가 fire_size_none vs risk_blocked 로 귀속. 직진입은 미전달(무영향).
        """
        def _fail(tag: str):
            if fail_reason_out is not None:
                fail_reason_out.append(tag)
            return None

        if sl <= 0:
            return _fail("sizing")
        risk_per_unit = abs(entry - sl)
        if risk_per_unit <= 0:
            return _fail("sizing")
        # E6 사이징 parity(2026-07-12): live _compute_size_mult(단일 Kelly) 미러 — 구 grade tier 폐기.
        # reducers/consensus 는 백테 미모델(구 grade tier 근사와 동수준). p̂=setup_win_prior(prior only —
        # engine_health 디스크 미read, 백테 재현성 계약 유지). scout(R-fire)은 라이브 전용 개념이라 미모델.
        from trade.entry.kelly_sizing import (
            kelly_fraction_from_rr as _kfr, kelly_fraction as _kf,
            kelly_max_pct as _kmax, is_kelly_enabled as _kelly_on,
        )
        _rr_sz = compute_rr(entry, sl, signal.take_profit_1, signal.side)
        _has_tp = signal.take_profit_1 is not None
        _eng_sz = str(getattr(signal, "source_engine", "") or getattr(signal, "engine_name", "") or "")
        if not _kelly_on():
            # Kelly OFF 백오프(CRYPTO_KELLY_ENABLED=0) → flat per-trade(EFF) — live executor.py:2307-2309
            # parity(구 미러는 토글 무시하고 무조건 Kelly 적용 → OFF 코호트 백테서 사이징 분포 이원화).
            _size_pct = config.max_risk_per_trade_pct
        elif _rr_sz is None and not _has_tp:
            # 무TP 좌표 신호(비시나리오) — live rr=None flat 폴백 parity(kelly no-op, 좌표 데이터 부재).
            _size_pct = config.max_risk_per_trade_pct
        elif _rr_sz is None or _rr_sz <= 0:
            # W4 L-F #2(bt-gap-through-flat-entry): TP 좌표는 있으나 **체결가(next-open 갭) 기준** 기하가
            # 퇴화 — reward≤0(compute_rr None) 또는 rr round 0.0(≤0). 구 코드는 여기서 풀 flat 사이즈로
            # 진입해 '보상≤0 기하가 최대 사이즈'인 확정손실 팬텀 트레이드를 백테 PF/WR 에 주입했다. E6 후속
            # (53561df) rr≤0=no-size 원칙 동형 = **미진입 skip**. live 는 reprice 가 SL/TP 를 비율 보존
            # re-anchor 하고 fee_edge fail-CLOSED 라 이 경로 자체가 없음(백테 전용 fail-toward-trade 봉합).
            return _fail("sizing")
        else:
            _size_pct = min(max(_kf() * _kfr(_rr_sz, setup_win_prior(_eng_sz)), 0.0), _kmax())
        quantity = (balance * min(_size_pct, config.max_risk_per_trade_pct)) / risk_per_unit
        # Notional cap = balance × max_order_notional_pct(0.25) × applied_leverage.
        # 등급별 차등: A+ swing(5x) BTC → 125% notional, B scalp(5x) BTC → 125%.
        notional_cap_pct = 0.25 * max(1, applied_leverage)
        max_qty = (balance * notional_cap_pct) / entry
        quantity = min(quantity, max_qty)
        # P4 Slice-1 C2(deep-review): live executor _position_size 의 leverage-독립 절대 notional
        # 선클램프 미러(executor.py — quantity_by_abs=equity×abs_pct/entry). 미러하지 않으면 lev≥3
        # 타이트SL 코호트가 gate _check_abs_notional_cap 에서 전량 deny → live 는 사이징에서 먼저 줄인다.
        _abs_notional_pct = getattr(risk_settings, "max_abs_notional_pct", 0.0) or 0.0
        if _abs_notional_pct > 0:
            quantity = min(quantity, (balance * _abs_notional_pct) / entry)
        if quantity <= 0:
            return _fail("sizing")
        initial_risk_usdt = quantity * risk_per_unit

        # ---- risk_engine 게이트 (라이브 RiskEngine.evaluate_order 동일 SSOT) ----
        # 라이브가 차단할 진입(레버리지·notional·per-trade risk·청산버퍼·일손실·연속손실·SL부호)을
        # 백테도 제외. 백테는 단일 포지션 → open_positions={}. mark=진입가(entry). daily_pnl/연속손실 주입.
        _risk_request = OrderRequest(
            symbol=config.symbol,
            side=OrderSide.BUY if signal.side == "long" else OrderSide.SELL,
            quantity=quantity,
            price=entry,
            leverage=max(1, int(applied_leverage)),
            reduce_only=False,
            stop_loss=sl,
            take_profit=signal.take_profit_1,
            trade_style=style,
            regime=bar_regime,
        )
        _risk_context = RiskContext(
            equity=balance,
            open_positions={},
            mark_prices={config.symbol: entry},
            daily_pnl=daily_pnl,
            consecutive_losses=consecutive_losses,
        )
        _risk_decision = risk_engine.evaluate_order(_risk_request, _risk_context)
        if not _risk_decision.allowed:
            self.last_risk_blocked += 1
            # C3(deep-review): evaluate_order 는 전 차단사유 누적 설계(first-block-wins 아님) —
            # reasons[0] 만 세면 공동발화 사유가 유실. 전수 집계.
            for _reason in _risk_decision.reasons:
                _rk = str(_reason).split(":", 1)[0].strip()[:48] or "risk_unknown"
                self.last_risk_block_reasons[_rk] = (
                    self.last_risk_block_reasons.get(_rk, 0) + 1
                )
            return _fail("risk")

        # 등급 × trade_style 조합 TP 정책 결정 (Step 12). swing trailing: TP2 ceiling 제거(trailing SL 만).
        tp_policy = resolve_tp_policy(grade, style)
        if style == "swing" and tp_policy.trail_mode == TRAIL_DONCHIAN:
            effective_tp2 = math.inf if signal.side == "long" else -math.inf
        elif signal.take_profit_2 is None:
            # tp2 산출 불가(fire seam Optional) = TP2 천장 없음 — 라이브 소비처의 `is not None` 가드와 동일 의미
            effective_tp2 = math.inf if signal.side == "long" else -math.inf
        else:
            effective_tp2 = signal.take_profit_2

        return _OpenPosition(
            side=signal.side,
            entry_price=entry,
            stop_loss=sl,
            take_profit_1=signal.take_profit_1,
            take_profit_2=effective_tp2,
            quantity=quantity,
            quantity_remaining=quantity,
            tp1_hit=False,
            entry_time=entry_time,
            engine_id=engine_id,
            analysis_score=best_score,
            initial_risk_usdt=initial_risk_usdt,
            grade=grade,
            tp_policy=tp_policy,
            regime=bar_regime,
        )

    def _scenario_maybe_enqueue(self, queue: List[dict], snapshot, signal, bar_ts) -> None:
        """P4 Slice-2 — best_signal 로 zone 시나리오(build_zone_scenario) 생성 후 큐 적재(라이브 planner
        재사용). 단일-시나리오 불변상 이 지점 큐는 비어있다(호출 전 pending guard 통과). build_zone_scenario
        가 None(zone 부재/좌표무효/-EV) 이면 미적재(라이브 maybe_enqueue parity).

        p_win 주입(S1, lead REFUTE 2026-07-07): planner 내부 -EV 게이트의 resolve_entry_p_win 은 라이브
        engine_health **디스크 read**(백테 재현성/시간누설 계약 위반) → setup_win_prior(직진입 EV 게이트·
        _scenario_fire 와 동일 결정론 소스)를 주입해 차단. 라이브 경로(p_win 미주입=None)는 불변.

        라이브 대비 차이 기록(lead S3 — 코드 변경 아님, 관대 방향): 라이브 enqueue_scenario 의
        zone-cooldown(terminal-ABORT 후 동일 zone 재적재 쿨다운)·suppress/replace 병합은 미미러 —
        abort 직후 다음 신호 봉에 같은 zone 이 즉시 재적재될 수 있다(Slice-2c 검토)."""
        _engine_name = str(getattr(signal, "engine_name", "") or "")
        # B1: 조용한 scalp 폴백 금지 — 라이브 maybe_enqueue resolve_scenario_trade_style fail-closed 정합
        try:
            from trade.strategy.scenario.policy import resolve_scenario_trade_style
            _ts = resolve_scenario_trade_style(
                trade_style=getattr(signal, "trade_style", None),
                signal=signal,
                strategy_id=getattr(signal, "strategy_id", None),
            )
        except Exception:  # noqa: BLE001
            _ts = None
        if _ts is None:
            return  # style_unknown — 큐 미적재 (가짜 scalp 진입 금지)
        try:
            scn = build_zone_scenario(
                snapshot,
                str(getattr(signal, "side", "") or "").lower(),
                _engine_name,
                decision_id=str(getattr(signal, "decision_id", "") or ""),
                trade_style=_ts,
                # ⚠️ archetype parity gap(2-lens REFUTE S2, 2026-07-15): live 는 _assemble_scenario 가
                #   scenario_type-aware prior(추세 아키타입=trend 0.505)로 해소하나, 백테는 재현성(engine_health
                #   디스크 read 회피)상 여기서 engine-only prior 를 선주입 → scenario_type 미상(build 내부서
                #   결정, chicken-egg). 결과: 백테가 아키타입 EV 를 live 보다 관대 평가(방향 benign — live 가
                #   더 엄격). write-측 archetype 버킷팅 슬라이스와 함께 봉합 예정(paper 학습 도리상 비차단).
                p_win=setup_win_prior(_engine_name),
            )
        except Exception as exc:  # noqa: BLE001 — planner 실패는 백테 중단 금지(라이브 maybe_enqueue parity)
            logger.debug("scenario enqueue planner failed: %s", exc)
            return
        if scn is None:
            return
        rec = scn.as_dict()
        # 라이브 enqueue parity: ttl_min 은 style-aware(build_zone_scenario 는 0.0 으로 남김 → _ttl_min 로
        # 보충, enqueue_scenario 와 동일). 캔들 클록 앵커(datetime) 추가 — _next_state 는 이 키를 안 읽고
        # elapsed 인자를 소비하므로 rec 오염 없음.
        rec["ttl_min"] = rec.get("ttl_min") or _ttl_min(rec.get("trade_style"))
        rec["state"] = WATCH
        rec["_enqueue_bar_ts"] = bar_ts
        rec["_last_transition_bar_ts"] = bar_ts
        rec["enqueue_ts"] = bar_ts.isoformat()
        rec["last_transition_ts"] = bar_ts.isoformat()
        queue.append(rec)
        self.last_scenario_enqueued += 1

    def _scenario_fire(
        self, rec: dict, enter1: float, entry_time, bar_regime: str, balance: float,
        config: "BacktestConfig", risk_engine, risk_settings, daily_pnl: float,
        consecutive_losses: int, snapshot=None, btc_snapshot=None,
    ) -> Optional["_OpenPosition"]:
        """P4 Slice-2 — ENTER_1 도달 봉의 진입 성사. build_scenario_signal(leg1, mark=enter1) →
        Slice-1 EV 게이트 + alt_gate + risk 게이트를 그 fire 봉에서 적용(EV 1회 — build_thesis 미호출,
        이중 게이트 금지). 체결가 = enter1(limit 정합, next-open 아님). 반환 _OpenPosition|None.

        snapshot/btc_snapshot(S2, lead REFUTE 2026-07-07): config.apply_alt_gate 시 호출부(Step 1c)가
        fire 봉 기준으로 빌드해 전달 — 직진입과 동일 SSOT evaluate_alt_gate 를 EV 다음(직진입 동일 순서)에
        적용. None(alt_gate OFF)이면 skip.

        funnel 자기검증(lead probe S2): 모든 None 반환 경로는 전용 카운터에 귀속(silent 종결 금지) —
        fire_signal_none / ev / alt / grade / guard(style 미상) / size / risk(get_last_scenario_stats 불변식)."""
        fire_signal = build_scenario_signal(rec, "leg1", enter1)
        if fire_signal is None:
            # B1: style_unknown 은 build_scenario_signal 이 None 반환(조용 scalp 금지).
            # funnel 버킷 분리 — style 미상 = fire_guard_skip · 좌표/min-SL = fire_signal_none.
            try:
                from trade.strategy.scenario.policy import resolve_scenario_trade_style
                _sty = resolve_scenario_trade_style(
                    trade_style=rec.get("trade_style"),
                    strategy_id=rec.get("strategy_id"),
                )
            except Exception:  # noqa: BLE001
                _sty = None
            if _sty is None:
                self.last_scenario_fire_guard_skip += 1
            else:
                self.last_scenario_fire_signal_none += 1
            return None
        # EV 게이트(Slice-1 SSOT). prior 는 원엔진(source_engine)으로 setup 유형 반영 — fire_signal.
        # engine_name='ZoneScenario' 는 revert prior 로 고정돼 추세형 setup 을 완화하므로 source_engine 사용.
        _engine_for_prior = str(
            getattr(fire_signal, "source_engine", "")
            or getattr(fire_signal, "engine_name", "")
            or ""
        )
        _rr = compute_rr(
            fire_signal.entry_price, fire_signal.stop_loss, fire_signal.take_profit_1, fire_signal.side
        )
        # E3 후속(quant REFUTE S2): live 3점(enqueue/D2/seq)과 동일 cost_r 주입. funding 미주입 = live parity.
        # ⚠️ graded(2026-07-15, Kelly-governed): live 게이트는 deep-floor 만 하드차단·얕은 −EV 는 Kelly 가
        # 0 사이징으로 미개방. 백테는 is_negative_ev(EV<0)로 자르되 Kelly 사이징이 동일 배제 → 순 진입 동치.
        _cost = cost_r_from_geometry(
            fire_signal.entry_price, fire_signal.stop_loss, None, fire_signal.side
        )
        if is_negative_ev(_rr, setup_win_prior(_engine_for_prior), cost_r=_cost):
            self.last_ev_blocked += 1              # 전체(직진입 겸용) 리포트 카운터 — 기존 호환
            self.last_scenario_ev_blocked += 1     # scenario funnel 전용(불변식 항)
            return None
        # W4 L-F #3: fee_edge ceiling 하드게이트(직진입 parity — live fire 경로도 동일 게이트 통과).
        if _fee_edge_ceiling_blocks(_rr, _cost):
            self.last_fee_edge_blocked += 1
            self.last_scenario_fee_edge_blocked += 1
            return None
        # alt_gate(S2 — 직진입 parity, 동일 SSOT). 차단/예외 = 미진입 + alt_blocked 집계 + 기존
        # gate-rejection 기록(직진입 라벨 동형). 예외는 직진입 graceful-skip 동형(1봉 예외로 abort 금지).
        if config.apply_alt_gate and snapshot is not None:
            try:
                gate_result = evaluate_alt_gate(fire_signal, snapshot, btc_snapshot)
            except Exception as exc:  # noqa: BLE001 — 직진입 graceful skip 동형
                self.last_scenario_alt_blocked += 1
                self._record_gate_rejection(
                    symbol=fire_signal.symbol, side=fire_signal.side, tier="unknown",
                    reason=f"alt_gate_error:{exc.__class__.__name__}", timestamp=entry_time,
                )
                return None
            if not gate_result.passed:
                self.last_scenario_alt_blocked += 1
                self._record_gate_rejection(
                    symbol=fire_signal.symbol, side=fire_signal.side, tier=gate_result.tier,
                    reason=gate_result.block_reason, timestamp=entry_time,
                )
                return None
        # B1: fire_signal.trade_style 은 build_scenario_signal 이 이미 resolve 한 값(빈/weird 이면
        # 위에서 guard_skip). 조용한 "scalp" 폴백 금지.
        grade_decision = classify_grade(
            fire_signal.analysis_score,
            symbol=config.symbol,
            style=str(getattr(fire_signal, "trade_style", "") or ""),
            regime=bar_regime,
        )
        # grade 관문(lead 승인 2026-07-07 — 라이브 executor fire 경로 parity, 직진입 allow_entry
        # 차단과 동형·보수 방향). 현행 classify_grade 는 P1a 이후 전 등급 allow_entry=True(scout
        # 해금)라 평시 no-op 방어선이나, 정책 재도입/threshold override 시 백테가 자동 추종한다.
        if not grade_decision.allow_entry:
            self.last_scenario_grade_blocked += 1
            return None
        try:
            style = resolve_trade_style(fire_signal)
        except ValueError:
            # fire 전제 guard(style 미상=fail-closed, 직진입 continue 동형) — funnel guard 항 귀속.
            self.last_scenario_fire_guard_skip += 1
            return None
        lev_decision = resolve_leverage(
            grade_decision.grade, style, config.symbol, config.max_leverage
        )
        _fail_reasons: List[str] = []
        _pos = self._size_risk_open(
            signal=fire_signal,
            entry=float(enter1),
            sl=fire_signal.stop_loss,
            grade=grade_decision.grade,
            style=style,
            applied_leverage=lev_decision.leverage,
            best_score=fire_signal.analysis_score,
            engine_id=str(getattr(fire_signal, "engine_name", "") or "ZoneScenario"),
            entry_time=entry_time,
            balance=balance,
            config=config,
            bar_regime=bar_regime,
            risk_engine=risk_engine,
            risk_settings=risk_settings,
            daily_pnl=daily_pnl,
            consecutive_losses=consecutive_losses,
            fail_reason_out=_fail_reasons,
        )
        if _pos is None:
            # 사이징 실패 vs risk deny 귀속(fail_reason_out) — risk 는 last_risk_blocked(겸용)에 이미
            # 집계됐고 scenario 전용 미러만 추가. silent 종결 금지(funnel 불변식).
            if "risk" in _fail_reasons:
                self.last_scenario_risk_blocked += 1
            else:
                self.last_scenario_fire_size_none += 1
        return _pos

    def run(self, config: BacktestConfig) -> List[ClosedTrade]:
        """P4 Slice-1: 라이브 런타임 상태(kill_switch·funnel) 격리 하에 백테 실행.

        _run 이 추가한 RiskEngine.evaluate_order 는 모듈레벨 should_block_entry()(kill 디스크
        read)·record_funnel()(funnel 디스크 write)을 호출하므로, 라이브 파일을 읽/쓰지 못하게
        _isolated_runtime_state 로 감싼다(라이브 kill 오염·funnel 누적 차단, run 종료 시 원복).
        """
        with _isolated_runtime_state():
            return self._run(config)

    def _run(self, config: BacktestConfig) -> List[ClosedTrade]:
        # P4 Slice-1 D: 심볼 대소문자 1회 정규화(단일 지점). Settings.symbols 는 upper 로 스코프되는데
        # OrderRequest 가 raw 소문자면 'outside approved universe' 로 전량 0-trade(probe 재현) —
        # 여기서 정규화해 이후 모든 소비처(load_candles·OrderRequest·mark_prices·alt_gate ref)가 upper.
        config = replace(config, symbol=str(config.symbol or "").upper())
        # 매 run 시작 시 2차 진입 메타 엔진 상태 초기화 (이전 백테스트와 격리)
        self._second_entry.clear_history()
        self.last_gate_rejections = {}
        self.last_gate_rejection_examples = []
        self.last_enriched_validation = {}
        self.last_ev_blocked = 0
        self.last_fee_edge_blocked = 0
        self.last_risk_blocked = 0
        self.last_risk_block_reasons = {}
        self.last_scenario_enqueued = 0
        self.last_scenario_fired = 0
        self.last_scenario_aborted = {}
        self.last_scenario_grade_blocked = 0
        self.last_scenario_alt_blocked = 0
        self.last_scenario_fee_edge_blocked = 0
        self.last_scenario_ev_blocked = 0
        self.last_scenario_risk_blocked = 0
        self.last_scenario_fire_signal_none = 0
        self.last_scenario_fire_size_none = 0
        self.last_scenario_fire_guard_skip = 0
        self.last_scenario_leftover = 0

        # P4 Slice-2: 진입 경로 플래그 + in-memory scenario 큐. 단일-포지션 시뮬 제약상 큐는 최대 1개
        # 시나리오만 보유(pending 이면 신규 enqueue 금지) — 라이브 duplicate guard 정합. 큐 rec 는
        # ZoneScenario.as_dict() + 캔들 클록 앵커(_enqueue_bar_ts/_last_transition_bar_ts, datetime).
        _scenario_path = bool(getattr(config, "use_scenario_path", False))
        _scenario_queue: List[dict] = []

        # P4 Slice-3a: fill 정직화 플래그(run 시작 시 1회 read — 재현성·overhead 최소화).
        _next_open_entry = _backtest_next_open_entry_enabled()
        _tp_pen = _backtest_fill_penetration() if _backtest_conservative_fill_enabled() else 0.0
        self.last_fill_model = {
            "entry": "next_open" if _next_open_entry else "signal_close",
            "tp_fill": (f"penetration({_tp_pen * 10_000:.1f}bp)" if _tp_pen > 0 else "touch"),
        }

        # preset 활성 엔진만 inner로 사용 — 비활성 엔진 시그널이 2차로 새는 것 방지
        base_engines = [e for e in self._engines if e is not self._second_entry]
        if config.enabled_engines is None:
            inner = base_engines
        else:
            inner = [e for e in base_engines if _engine_id(e) in config.enabled_engines]
        self._second_entry.attach_inner_engines(inner)

        if config.primary_tf not in _TF_TO_FIELD:
            raise ValueError(
                f"Unsupported primary_tf '{config.primary_tf}'. Valid: {sorted(_TF_TO_FIELD)}"
            )

        primary_tf = config.primary_tf
        # P4 Slice-3b: primary 외 적재할 context TF(실 TF) — HTF 앵커(strict-higher) + 저TF(옵션).
        _load_low_tf = _backtest_load_low_tf(config.load_low_tf)
        context_tfs = _resolve_context_tfs(primary_tf, _load_low_tf)

        logger.info("Backtest start: %s / %s, %d years", config.symbol, config.primary_tf, config.years)

        # Download primary TF candles
        primary_candles = load_candles(config.symbol, primary_tf, config.years)
        if len(primary_candles) < _WARMUP_BARS + 10:
            logger.warning("Not enough candles (%d) for %s/%s — need at least %d",
                           len(primary_candles), config.symbol, primary_tf, _WARMUP_BARS + 10)
            return []

        enriched_period = _ENRICHED_PERIOD_BY_TF.get(primary_tf, "15m")
        start_ms = int(primary_candles[0].timestamp.timestamp() * 1000)
        end_ms = int(primary_candles[-1].timestamp.timestamp() * 1000)
        enriched_series = load_cached_enriched_points(
            config.symbol,
            enriched_period,
            start_ms=start_ms,
            end_ms=end_ms,
        )
        enriched_max_age_ms = period_ms(enriched_period) * 2
        self._init_enriched_validation(
            symbol=config.symbol,
            period=enriched_period,
            series=enriched_series,
        )

        # Download context-TF candles (실 TF 키로 적재 — 각 필드 native TF 배치용)
        context_tf_data: Dict[str, List[Candle]] = {}
        for tf_key in context_tfs:
            logger.info("Loading context TF: %s", tf_key)
            context_tf_data[tf_key] = load_candles(config.symbol, tf_key, config.years)

        alt_gate_ref_symbol = str(config.alt_gate_reference_symbol or "BTCUSDT").upper()
        btc_primary_candles: List[Candle] = []
        btc_primary_timestamps: List[datetime] = []
        btc_context_tf_data: Dict[str, List[Candle]] = {}
        if config.apply_alt_gate:
            if config.symbol.upper() == alt_gate_ref_symbol:
                btc_primary_candles = primary_candles
                btc_primary_timestamps = [c.timestamp for c in primary_candles]
                btc_context_tf_data = context_tf_data
            else:
                try:
                    logger.info(
                        "Loading alt_gate reference TF: %s/%s",
                        alt_gate_ref_symbol,
                        primary_tf,
                    )
                    btc_primary_candles = load_candles(
                        alt_gate_ref_symbol,
                        primary_tf,
                        config.years,
                    )
                    btc_primary_timestamps = [c.timestamp for c in btc_primary_candles]
                    for tf_key in context_tfs:
                        logger.info("Loading alt_gate reference context TF: %s/%s", alt_gate_ref_symbol, tf_key)
                        btc_context_tf_data[tf_key] = load_candles(
                            alt_gate_ref_symbol,
                            tf_key,
                            config.years,
                        )
                except Exception as exc:  # noqa: BLE001
                    logger.warning(
                        "alt_gate reference data unavailable for %s: %s; btc_snapshot=None fallback",
                        alt_gate_ref_symbol,
                        exc,
                    )
                    btc_primary_candles = []
                    btc_primary_timestamps = []
                    btc_context_tf_data = {}

        balance = config.initial_balance
        open_position: Optional[_OpenPosition] = None
        closed_trades: List[ClosedTrade] = []

        # P4 Slice-1: fresh 메모리 RiskEngine(enable_persistence 미호출 → 디스크 daily_pnl/kill I/O 없음).
        # symbols 를 백테 심볼로 스코프(universe 체크는 config 범위이지 낙관편향 아님 — 알트 백테를
        # 막지 않기 위함). daily_pnl/연속손실은 백테 내에서 로컬 추적해 context 로 주입(라이브
        # loss-limit 진입 브레이크 재현).
        # C1(deep-review): 게이트-사이징 동일 기준화 — 사이징은 config.max_risk_per_trade_pct×grade_mult
        # 인데 gate 가 code-default(0.015) 면 CLI --risk-pct>0.015 시 전 진입 silent 차단(연구 노브
        # 무력화). gate 완화가 아니라 사이징과 동일 소스로 정합화(라이브도 사이징 base=gate base 동일
        # 구조 — executor._position_size risk_budget=settings.max_risk_per_trade_pct 기반).
        # max_leverage 는 code-default(10)와 config 중 큰 쪽 — resolve_leverage 가 이미
        # config.max_leverage 로 applied lev 를 캡하므로 gate 는 false-deny 방지만(진입 확대 아님).
        _risk_settings = Settings(
            symbols=(config.symbol,),
            max_risk_per_trade_pct=float(config.max_risk_per_trade_pct),
            max_leverage=max(int(Settings.max_leverage), int(config.max_leverage)),
        )
        _risk_engine = RiskEngine(_risk_settings)
        _bt_daily_pnl: float = 0.0
        _bt_daily_date: Optional[str] = None
        _bt_consecutive_losses: int = 0

        # task #9 / IMP-237 (2/2): dynamic-regime parity infrastructure.
        # per-date 메모(레짐은 일 단위 변경) + 과거 US 일지수(yfinance) + BTC 4h/1d 추세 캔들.
        _regime_by_date: Dict[str, str] = {}
        _us_indices_series = None
        _regime_btc_4h: List[Candle] = []
        _regime_btc_1d: List[Candle] = []
        _regime_btc_4h_ts: List[datetime] = []
        _regime_btc_1d_ts: List[datetime] = []
        _fomc_releases: List[datetime] = []
        if config.dynamic_regime:
            from trade.observe.analysis.daily_bias_report import generate_daily_bias as _gen_daily_bias
            from trade.observe.regime.regime_policy import regime_from_bias_verdict as _regime_from_verdict
            # FOMC stand-down 윈도우(발표 4h 전~발표) → live §2 STAND_DOWN → off 재현.
            # _ALL_FOMC 하드코딩 재사용(새 데이터/네트워크 X). per-bar(장중) override.
            from trade.infra.backtest.fomc_schedule import build_fomc_releases, fomc_macro_events_at
            _fomc_releases = build_fomc_releases()
            try:
                from trade.observe.scanner.us_market_client import USMarketClient
                from trade.infra.backtest.us_indices_loader import USIndicesSeries
                _sd = primary_candles[0].timestamp.date().isoformat()
                _ed = (primary_candles[-1].timestamp.date() + timedelta(days=1)).isoformat()
                _us_indices_series = USIndicesSeries(
                    USMarketClient().get_historical_daily(_sd, _ed)
                )
                logger.info(
                    "dynamic_regime ON: US indices trading-days=%d", len(_us_indices_series)
                )
            except (NameError, AttributeError, ImportError, TypeError):
                # 코드버그(import 누락 등)는 graceful 마스킹 금지 — 즉시 표면화(0-A). 과거
                # timedelta 미import NameError 가 'US indices unavailable' 로 위장돼 regime 이
                # 조용히 BTC-추세-only 로 degrade 했던 것을 방지.
                raise
            except Exception as exc:  # noqa: BLE001 — US 데이터/네트워크 없으면 BTC 추세만으로 regime
                logger.warning("dynamic_regime: US indices unavailable (%s); BTC-trend only", exc)
            _ref = str(config.regime_reference_symbol or "BTCUSDT").upper()
            try:
                _regime_btc_4h = load_candles(_ref, "4h", config.years)
                _regime_btc_1d = load_candles(_ref, "1d", config.years)
            except Exception as exc:  # noqa: BLE001
                logger.warning("dynamic_regime: BTC trend candles unavailable (%s)", exc)
            _regime_btc_4h_ts = [c.timestamp for c in _regime_btc_4h]
            _regime_btc_1d_ts = [c.timestamp for c in _regime_btc_1d]

        def _resolve_bar_regime(_c) -> str:
            """진입 봉의 regime 해석 SSOT(직진입/scenario-fire 공용). static config.regime 또는
            dynamic_regime(daily_bias verdict, per-date 캐시 + FOMC stand-down per-bar override).
            입력 lookahead-safe(US 일지수 확정 후·BTC 추세 strict-< 슬라이스). 순수(캐시 population
            외 부작용 없음) — 직진입 경로 결과 byte-identical(구 인라인 로직 그대로 추출)."""
            _r = config.regime
            if not config.dynamic_regime:
                return _r
            _dk = str(_c.timestamp)[:10]
            _cached = _regime_by_date.get(_dk)
            if _cached is None:
                _us_idx = (
                    _us_indices_series.at_or_before(_c.timestamp)
                    if _us_indices_series is not None else None
                )
                _b4 = _closed_higher_slice(_regime_btc_4h, _regime_btc_4h_ts, _c.timestamp, 60)
                _b1 = _closed_higher_slice(_regime_btc_1d, _regime_btc_1d_ts, _c.timestamp, 60)
                _bias = _gen_daily_bias(
                    us_indices=_us_idx,
                    btc_candles_4h=_b4,
                    btc_candles_1d=_b1,
                    fetch_live_market_data=False,
                )
                _cached = _regime_from_verdict(_bias.verdict)
                _regime_by_date[_dk] = _cached
            _r = _cached
            # FOMC stand-down 은 장중 윈도우(발표 4h 전~발표)라 date 캐시와 별개로 per-bar override → off.
            if _fomc_releases and fomc_macro_events_at(_c.timestamp, _fomc_releases):
                _r = "off"
            return _r

        total_bars = len(primary_candles)
        logger.info("Total bars: %d (skipping first %d warmup)", total_bars, _WARMUP_BARS)

        for i in range(_WARMUP_BARS, total_bars):
            candle = primary_candles[i]

            # P4 Slice-1: KST 거래일 경계에서 daily_pnl·연속손실 리셋(risk_engine _maybe_rollover
            # 대응 — 일손실/연속손실 한도는 '당일' 진입 브레이크).
            _bt_date_key = _kst_date_key(candle.timestamp)
            if _bt_date_key != _bt_daily_date:
                _bt_daily_date = _bt_date_key
                _bt_daily_pnl = 0.0
                _bt_consecutive_losses = 0

            # ---- Step 1a: Update trailing SL (A+ 등급, TP1 hit 후) ----
            if (
                open_position is not None
                and open_position.tp1_hit
                and open_position.tp_policy is not None
                and open_position.tp_policy.trail_mode == TRAIL_DONCHIAN
                and open_position.tp_policy.trail_lookback > 0
            ):
                lookback = open_position.tp_policy.trail_lookback
                window = primary_candles[max(0, i - lookback): i]  # 현재 캔들 제외
                if window:
                    if open_position.side == "long":
                        recent_lows = [c.low for c in window]
                        open_position.stop_loss = compute_donchian_trail_long(
                            recent_lows, open_position.stop_loss, lookback
                        )
                    else:  # short
                        recent_highs = [c.high for c in window]
                        open_position.stop_loss = compute_donchian_trail_short(
                            recent_highs, open_position.stop_loss, lookback
                        )

            # ---- Step 1a-2: IMP-014 force close winners at specified UTC hour ----
            if (
                open_position is not None
                and config.force_close_winners_at_utc_hour is not None
                and candle.timestamp.hour == config.force_close_winners_at_utc_hour
            ):
                # 미실현 수익만 청산. 손실 포지션은 trailing SL에 위임
                if open_position.side == "long":
                    unrealized = (candle.close - open_position.entry_price) * open_position.quantity_remaining
                else:
                    unrealized = (open_position.entry_price - candle.close) * open_position.quantity_remaining
                if unrealized > 0 and open_position.quantity_remaining > 0:
                    forced = _make_closed_trade(
                        open_position,
                        exit_price=candle.close,
                        exit_time=candle.timestamp,
                        exit_reason="force_close_session",
                        qty=open_position.quantity_remaining,
                        fee_rate=config.fee_rate,
                    )
                    balance += forced.pnl_usdt
                    closed_trades.append(forced)
                    _bt_daily_pnl += forced.pnl_usdt
                    _bt_consecutive_losses = (
                        _bt_consecutive_losses + 1 if forced.pnl_usdt < 0 else 0
                    )
                    open_position = None

            # ---- Step 1b: Try close ----
            if open_position is not None:
                closed = _try_close_position(open_position, candle, config.fee_rate, _tp_pen)
                if closed is not None:
                    balance += closed.pnl_usdt
                    closed_trades.append(closed)
                    _bt_daily_pnl += closed.pnl_usdt
                    _bt_consecutive_losses = (
                        _bt_consecutive_losses + 1 if closed.pnl_usdt < 0 else 0
                    )
                    # AlBrooks 2차 진입 meta — SL hit 등록
                    if closed.exit_reason == "sl":
                        self._second_entry.register_stop_out(
                            config.symbol, closed.side, closed.exit_time
                        )
                    if closed.exit_reason in ("sl", "tp2", "end_of_data"):
                        open_position = None
                    elif closed.exit_reason == "tp1":
                        # B 등급은 close_at_tp1=True → quantity_remaining=0 → 종료
                        if open_position.quantity_remaining <= 0:
                            open_position = None

            # ---- Step 1c (P4 Slice-2): scenario 큐 상태전이/진입/abort (캔들 클록) ----
            # 큐 rec 을 현재 봉 OHLC 로 1-pass 전이(라이브 evaluate_scenario_pass 의 봉-클록 대응).
            # 클록 계약(패리티 급소): elapsed_min/state_elapsed_min 은 **캔들 timestamp 차이만** 사용
            # (벽시계 datetime.now 금지) — 라이브는 wall-clock, 백테는 bar-clock ("two clocks").
            if _scenario_path and _scenario_queue:
                _rec = _scenario_queue[0]   # 단일-시나리오 불변(큐 비어있지 않으면 open_position None)
                _elapsed_min = (candle.timestamp - _rec["_enqueue_bar_ts"]).total_seconds() / 60.0
                _state_elapsed_min = (
                    candle.timestamp - _rec["_last_transition_bar_ts"]
                ).total_seconds() / 60.0
                _new_state, _abort = _scenario_bar_transition(
                    _rec, candle, _elapsed_min, _state_elapsed_min, _tp_pen
                )
                if _new_state == ABORT:
                    _ar = _abort or "unknown"
                    self.last_scenario_aborted[_ar] = self.last_scenario_aborted.get(_ar, 0) + 1
                    _scenario_queue.clear()
                elif _new_state == ENTER_1:
                    _enter1 = float(_rec.get("enter1") or 0.0)
                    if not (open_position is None and _enter1 > 0):
                        # fire 전제 guard 실패(enter1≤0/포지션 잔존) — silent 종결 금지(funnel 불변식).
                        self.last_scenario_fire_guard_skip += 1
                    else:
                        _fire_regime = _resolve_bar_regime(candle)
                        # S2(alt parity): apply_alt_gate 시 fire 봉 기준 snapshot/btc_snapshot 빌드
                        # (직진입 Step 2 와 동일 빌더·enriched 적용 — lookahead-safe 동일 경계).
                        _fire_snap = None
                        _fire_btc_snap = None
                        if config.apply_alt_gate:
                            _fire_snap = _build_snapshot(
                                config.symbol, primary_tf, primary_candles, i, context_tf_data
                            )
                            _fire_snap = _apply_enriched_point(
                                _fire_snap,
                                enriched_series.at_or_before(
                                    candle.timestamp, max_age_ms=enriched_max_age_ms
                                ),
                            )
                            if config.symbol.upper() == alt_gate_ref_symbol:
                                _fire_btc_snap = _fire_snap
                            else:
                                _fire_btc_snap = _build_reference_snapshot(
                                    alt_gate_ref_symbol, primary_tf, btc_primary_candles,
                                    btc_primary_timestamps, candle.timestamp, btc_context_tf_data,
                                )
                        _pos = self._scenario_fire(
                            _rec, _enter1, candle.timestamp, _fire_regime, balance, config,
                            _risk_engine, _risk_settings, _bt_daily_pnl, _bt_consecutive_losses,
                            snapshot=_fire_snap, btc_snapshot=_fire_btc_snap,
                        )
                        if _pos is not None:
                            open_position = _pos
                            self.last_scenario_fired += 1
                    _scenario_queue.clear()   # ENTER 후 제거(leg2/scale-in = Slice-2c 후속, 범위 밖)
                elif _new_state != _rec.get("state"):
                    _rec["state"] = _new_state
                    _rec["_last_transition_bar_ts"] = candle.timestamp
                    _rec["last_transition_ts"] = candle.timestamp.isoformat()

            # ---- Step 2: Entry evaluation (only if no open position) ----
            if open_position is not None:
                continue
            # P4 Slice-2 단일-시나리오 불변: 대기 시나리오가 있으면 신규 enqueue 안 함(라이브
            # duplicate guard 정합). 큐 비어있지 않음 ⟹ open_position None 이 이 지점에서 보장된다.
            if _scenario_path and _scenario_queue:
                continue

            # IMP-035: 시간대 기반 진입 차단
            if config.block_entry_utc_hours is not None:
                start_h, end_h = config.block_entry_utc_hours
                if start_h <= candle.timestamp.hour <= end_h:
                    continue

            snapshot = _build_snapshot(config.symbol, primary_tf, primary_candles, i, context_tf_data)
            enriched_point = enriched_series.at_or_before(
                candle.timestamp,
                max_age_ms=enriched_max_age_ms,
            )
            self._record_enriched_coverage(enriched_point)
            snapshot = _apply_enriched_point(snapshot, enriched_point)

            # Evaluate all engines, collect candidates
            candidates: List[Tuple[int, str, TradeSignal]] = []
            for engine in self._engines:
                eid = _engine_id(engine)
                # 무기 세트 필터 — enabled_engines 지정 시 그 안의 엔진만 활성
                # 단, ALWAYS_ON_META (메타 wrapper) 는 preset과 무관하게 항상 활성
                if (
                    config.enabled_engines is not None
                    and eid not in config.enabled_engines
                    and eid not in ALWAYS_ON_META
                ):
                    continue
                try:
                    sig = engine.evaluate(snapshot)
                except (NameError, AttributeError, ImportError, TypeError, KeyError) as exc:
                    # 엔진 코드버그(evaluate 계약 드리프트·indicator signature·import rename)는
                    # ERROR 로 표면화(0-A·per-case) — 과거 DEBUG 는 '엔진 미발화'로 위장돼 broken
                    # 엔진이 backtest 에서 조용히 사라지고 결과가 그 엔진을 understate 했다. re-raise
                    # 는 안 함: per-bar×per-engine 루프라 edge-data 1바 예외로 멀티이어 백테 전체를
                    # abort 하지 않도록 graceful-continue(sig=None) 설계 보존 — 단 silent→loud 전환.
                    logger.error("Engine %s CODE BUG at bar %d (signal dropped): %s", eid, i, exc)
                    sig = None
                except Exception as exc:  # noqa: BLE001 — edge-data 등(IndexError/0除算 등)은 기존 graceful
                    logger.debug("Engine %s raised exception at bar %d: %s", eid, i, exc)
                    sig = None
                if sig is not None:
                    candidates.append((sig.analysis_score, eid, sig))

            if not candidates:
                continue

            # R10-1 backtest-live parity: 학습 weapon_weight 를 후보 점수에 적용 (live
            # bot.py hook 미러). default OFF — Loop B grid/parity 시 config 로 활성.
            if config.apply_weapon_weights:
                _ww = config.weapon_weights_override
                if _ww is None:
                    from trade.learn.feedback.weapon_weights_store import load_weapon_weights
                    _ww = load_weapon_weights()
                if _ww:
                    from trade.learn.feedback.weapon_weights_store import boost_signals_with_weights
                    from trade.observe.market_context.tier import classify_symbol_tier
                    _sigs = [c[2] for c in candidates]
                    _boosted = boost_signals_with_weights(_sigs, classify_symbol_tier, _ww)
                    candidates = [
                        (bs.analysis_score, c[1], bs) for c, bs in zip(candidates, _boosted)
                    ]

            # Select highest analysis_score candidate
            candidates.sort(key=lambda x: x[0], reverse=True)
            best_score, best_engine_id, best_signal = candidates[0]

            # IMP-B2: 보조 엔진 confluence score boosting
            # 챔피언 신호 확정 후 보조 엔진이 동일 방향 발화 시 score 가산 (독립 진입 X).
            if config.aux_booster_engines:
                _booster_list = [
                    e for e in self._engines
                    if _engine_id(e) in config.aux_booster_engines
                ]
                _bonus = compute_auxiliary_boost(best_signal, snapshot, _booster_list)
                if _bonus > 0:
                    best_score = min(100, best_score + _bonus)
                    best_signal = replace(best_signal, analysis_score=best_score)

            if best_score < config.min_score:
                continue

            # ---- P4 Slice-2: scenario 경로 = 직진입 대신 zone 시나리오 큐 적재(라이브 planner 재사용) ----
            # best_signal 확정 후 build_zone_scenario 로 좌표 산출 → 큐 적재. 이후 진입 게이트(EV/risk)는
            # 좌표 도달 fire 시점(Step 1c)에 적용(라이브 scenario 경로 parity). 직진입 게이트(EV/alt/grade/
            # 사이징)는 여기서 건너뛴다 — one-path 는 fire 시점 단일 통과("이중 게이트 금지").
            if _scenario_path:
                self._scenario_maybe_enqueue(_scenario_queue, snapshot, best_signal, candle.timestamp)
                continue

            # ---- P4 Slice-1: EV 게이트 (구조적 −EV 진입 제외) ----
            # RR<breakeven(구조적 −EV) 진입 제외 = 백테 낙관 편향 축소(진입 감소 방향만). rr 은 라이브와
            # 동일 compute_rr(계획 진입가 기준), p_win 은 setup_win_prior(추세/회귀 CRYPTO_EV_PRIOR_*,
            # engine_health 디스크 미read → 백테 재현성 보존 + "prior 검증=라이브 cohort" 계약 준수).
            # ⚠️ graded 전환(2026-07-15, Kelly-governed): 라이브 EV *게이트*는 이제 deep-floor(is_deep_negative_ev)
            # 만 하드차단하고 얕은 −EV 는 Kelly(f=EV/rr → −EV 를 0 사이징)가 미개방시킨다. 백테는 여기서
            # is_negative_ev(EV<0 전량)로 자르되, 백테 사이징도 Kelly(_size_pct=max(kelly,0))라 얕은 −EV 를
            # 어차피 0 사이즈로 배제 → **순 진입 population 은 라이브와 동치**(게이트 vs Kelly, 위치만 다름).
            _ev_rr = compute_rr(
                best_signal.entry_price,
                best_signal.stop_loss,
                best_signal.take_profit_1,
                best_signal.side,
            )
            # E3 후속(quant REFUTE S2): live 3점과 동일 cost_r 주입(live↔백테 EV 이원화 봉합)
            _ev_cost = cost_r_from_geometry(
                best_signal.entry_price, best_signal.stop_loss, None, best_signal.side
            )
            if is_negative_ev(_ev_rr, setup_win_prior(best_signal.engine_name), cost_r=_ev_cost):
                self.last_ev_blocked += 1
                continue

            # ---- W4 L-F #3: fee_edge ceiling 하드게이트(live parity) — EV 하드플로어와 별개로 존재하는
            # breakeven_wr>0.45 상한. rr 중간대(p*∈(0.45, EV통과]) 낙관 창 봉합(cost_r 는 EV 게이트와 동일 소스).
            if _fee_edge_ceiling_blocks(_ev_rr, _ev_cost):
                self.last_fee_edge_blocked += 1
                continue

            if config.apply_alt_gate:
                if config.symbol.upper() == alt_gate_ref_symbol:
                    btc_snapshot = snapshot
                else:
                    btc_snapshot = _build_reference_snapshot(
                        alt_gate_ref_symbol,
                        primary_tf,
                        btc_primary_candles,
                        btc_primary_timestamps,
                        candle.timestamp,
                        btc_context_tf_data,
                    )
                try:
                    gate_result = evaluate_alt_gate(best_signal, snapshot, btc_snapshot)
                except (NameError, AttributeError, ImportError, TypeError, KeyError) as exc:
                    # alt_gate 코드버그(evaluate_alt_gate 계약 드리프트·import rename 등)는 ERROR +
                    # 별도 라벨('alt_gate_codebug:*')로 표면화(0-A·per-case) — 과거 WARNING +
                    # 'alt_gate_error' gate-rejection 은 코드버그를 '정상 진입차단'처럼 보이게 해
                    # backtest 진입수를 왜곡했다. gate-rejection 기록·continue 는 보존(백테 회계·
                    # 흐름 유지), severity·라벨만 escalate(데이터 실패와 구분). re-raise 안 함
                    # (per-bar 루프 — 1바 예외로 전체 백테 abort 금지).
                    self._record_gate_rejection(
                        symbol=best_signal.symbol,
                        side=best_signal.side,
                        tier="unknown",
                        reason=f"alt_gate_codebug:{exc.__class__.__name__}",
                        timestamp=candle.timestamp,
                    )
                    logger.error(
                        "alt_gate CODE BUG at bar %d for %s: %s; entry skipped",
                        i, config.symbol, exc,
                    )
                    continue
                except Exception as exc:  # noqa: BLE001 — 데이터/기타는 기존 graceful(rejection + WARNING)
                    self._record_gate_rejection(
                        symbol=best_signal.symbol,
                        side=best_signal.side,
                        tier="unknown",
                        reason=f"alt_gate_error:{exc.__class__.__name__}",
                        timestamp=candle.timestamp,
                    )
                    logger.warning(
                        "alt_gate raised at bar %d for %s: %s; entry skipped",
                        i,
                        config.symbol,
                        exc,
                    )
                    continue
                if not gate_result.passed:
                    self._record_gate_rejection(
                        symbol=best_signal.symbol,
                        side=best_signal.side,
                        tier=gate_result.tier,
                        reason=gate_result.block_reason,
                        timestamp=candle.timestamp,
                    )
                    logger.debug(
                        "alt_gate blocked at bar %d: %s %s — %s",
                        i,
                        best_signal.symbol,
                        best_signal.side,
                        gate_result.block_reason,
                    )
                    continue

            # 등급/스타일/심볼별 차등 레버리지 (memory feedback_high_return.md 정책)
            # IMP-075 (9차 검수 — 결함 9-A): tier-aware grade_min cutoff.
            # symbol/style 전달 → YAML grade_min (BTC 55 / small_alt 65 등).
            # 미전달 시 백테스트가 60 통일 기준으로 평가되어 live executor 와 갈라짐.
            # task #9 / IMP-237 (2/2): per-bar regime (live executor 와 동일 SSOT).
            # daily_bias verdict → regime_from_bias_verdict. 레짐은 일 단위 → date 메모.
            # 입력은 lookahead-safe(US 일지수 21:00 UTC 확정 후 / BTC 추세 strict-< 슬라이스).
            _bar_regime = _resolve_bar_regime(candle)

            grade_decision = classify_grade(
                best_score,
                symbol=config.symbol,
                style=best_signal.trade_style or "scalp",
                regime=_bar_regime,
            )
            if not grade_decision.allow_entry:
                continue
            # TF_STYLE_SR_REDESIGN(2026-06-14): 신호-owns 고정 — live executor 와 **동일 경로+동일 분기**.
            # 구식 grade_resolves_to_style collapse 폐기. 미선언/invalid horizon → live 와 같이 진입
            # 스킵(fail-closed parity — Codex S1: 'scalp' degraded 는 백테에만 가짜 진입 생성하므로 폐기).
            try:
                style = resolve_trade_style(best_signal)
            except ValueError:
                continue
            lev_decision = resolve_leverage(
                grade_decision.grade,
                style,
                config.symbol,
                config.max_leverage,
            )
            applied_leverage = lev_decision.leverage

            # Position sizing
            # P4 Slice-3a: 진입 체결가 = 신호 확정 봉 close(구 낙관) 대신 **다음 봉 open**(라이브
            # next-bar market fill parity — 체결 과대평가 축소). 신호 방향/좌표(side·SL·TP) 결정은 봉
            # i(close)까지 정보로 확정 = no-lookahead(i+1 open 은 미래정보로 신호를 만들지 않는다).
            # ⚠️ 단 i+1 open 은 fill 가로서 아래 _size_risk_open 의 risk_per_unit/RR/Kelly 사이즈·
            # risk_engine 청산버퍼 admission 에 소비된다 → 갭 봉이면 진입 여부(admit/deny)에도 관여한다
            # (lookahead 아님, fill 시점 정보). W4 L-F #4 판정: **fill 현실 반영(정당)** — live executor 도
            # reprice 로 signal.entry_price 를 execution-time mark(live_ref)로 re-anchor 후 그 가격으로
            # 사이징·risk 게이트를 돌린다(IMP-372) → 백테가 i+1 open(next-bar fill)으로 사이징/admission
            # 하는 것이 signal 계획가로 하는 것보다 오히려 live parity 에 가깝고, 갭-조건부 deny(SL부호·
            # 청산버퍼)는 즉시 스톱아웃될 진입을 거르는 보수 방향. 마지막 봉 신호는 다음 봉이 없어 미진입
            # (fill 불가). entry_time 은 신호(결정) 봉 유지(구 거동 — 진입가만 교체). env=0 시 구 exact-close.
            if _next_open_entry:
                if i + 1 >= total_bars:
                    continue
                entry = primary_candles[i + 1].open
            else:
                entry = best_signal.entry_price
            sl = best_signal.stop_loss

            # 사이징 + risk_engine 게이트 + 포지션 생성 = _size_risk_open SSOT(직진입/scenario-fire 공용).
            open_position = self._size_risk_open(
                signal=best_signal,
                entry=entry,
                sl=sl,
                grade=grade_decision.grade,
                style=style,
                applied_leverage=applied_leverage,
                best_score=best_score,
                engine_id=best_engine_id,
                entry_time=candle.timestamp,
                balance=balance,
                config=config,
                bar_regime=_bar_regime,
                risk_engine=_risk_engine,
                risk_settings=_risk_settings,
                daily_pnl=_bt_daily_pnl,
                consecutive_losses=_bt_consecutive_losses,
            )
            if open_position is None:
                continue

            logger.debug(
                "Entry at bar %d: %s %s @ %.4f SL=%.4f TP1=%.4f",
                i, best_signal.side, config.symbol, entry, sl, best_signal.take_profit_1,
            )

        # P4 Slice-2 funnel 자기검증: 데이터 종료 시 미종결(WATCH/APPROACH) 큐 잔여 — leftover 항 귀속
        # (모든 enqueued 는 fired/aborted/차단/leftover 중 정확히 1곳에 종결, silent 경로 0).
        if _scenario_path and _scenario_queue:
            self.last_scenario_leftover += len(_scenario_queue)

        # ---- Step 3: Close any remaining open position at last bar ----
        if open_position is not None:
            last_candle = primary_candles[-1]
            exit_price = last_candle.close
            qty = open_position.quantity_remaining
            closed = _make_closed_trade(
                open_position, exit_price, last_candle.timestamp, "end_of_data", qty, config.fee_rate
            )
            balance += closed.pnl_usdt
            closed_trades.append(closed)

        logger.info(
            "Backtest complete: %d trades, final balance=%.2f (initial=%.2f)",
            len(closed_trades), balance, config.initial_balance,
        )
        return closed_trades
