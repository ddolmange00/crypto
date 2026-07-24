"""Typed, immutable runtime configuration for the V3 application."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from enum import Enum
from types import MappingProxyType
from typing import Mapping, Tuple


CORE_SYMBOLS: Tuple[str, ...] = (
    "BTCUSDT",
    "ETHUSDT",
    "SOLUSDT",
    "XRPUSDT",
    "BNBUSDT",
    "DOGEUSDT",
)


class RuntimeMode(str, Enum):
    # SHADOW is the ONLY runtime mode: paper-shadow @ mainnet public data (실거래 영구 차단).
    # The former PAPER_REPLAY / BINANCE_VIRTUAL enum members were removed with the demo-fapi
    # effect scaffold (구조확정 4, binance_virtual 은퇴) so the config can no longer express a
    # non-shadow execution venue at all.
    SHADOW = "shadow"


# O5 market-condition dials register here as typed numeric dials. The plan (§6.1)
# promised ``auto_trade.infra.settings`` but that module was never created, so the
# dials land in this existing registry instead — the minimal-change extension of the
# established typed-dial SSOT (lead judgment 2026-07-18). The default *values* live
# consumer-side in ``observe/conditions.py`` (matching how ``entry.buffer_atr`` /
# ``risk.edge_slope`` keep their defaults at the consumer); ``test_conditions`` asserts
# every conditions default sits inside these registered bounds so the two never drift.
#
# I-2 scan-loop cadence dials follow the same pattern: keys + bounds register here, the
# default *values* live consumer-side in ``app/types.py`` (``DEFAULT_SCAN_*_SECONDS``).
# I-3b adds the scenario-watch cadence dial the same way; its CadencedLoop is assembled
# in I-4 (``DEFAULT_WATCH_INTERVAL_SECONDS`` lives consumer-side in ``app/types.py``).
APP_SCAN_INTERVAL_KEY = "app.scan_interval_seconds"
APP_SCAN_TIMEOUT_KEY = "app.scan_timeout_seconds"
APP_WATCH_INTERVAL_KEY = "app.watch_interval_seconds"
# Execution fee SSOT (I-4a): the single taker/maker rate every fee sink must charge. The
# default *values* live consumer-side in ``app/fees.py`` (matching how conditions/scan dials
# keep defaults at the consumer); only the keys + sanity bounds register here. Both the
# shadow ledger fallback fee (SqliteEffectStore.shadow_fee_rate) and the entry-execution
# taker fill (EntryExecutionPipeline.taker_fee_rate) resolve from this one source so a
# persisted fill and a feeless-event fallback can never price at two different rates.
EXECUTION_TAKER_FEE_KEY = "execution.taker_fee_rate"
EXECUTION_MAKER_FEE_KEY = "execution.maker_fee_rate"
# Venue bracket notional cap (I-4a): the per-symbol notional ceiling the static
# ConfigVenueBracketPort serves until a real per-tier ``leverageBracket`` source exists. The
# default *value* lives consumer-side in ``app/venue_bracket.py`` (``_CONSERVATIVE_MAX_NOTIONAL``,
# matching how conditions/scan/fee dials keep their defaults at the consumer); only the key +
# sanity bounds register here.
VENUE_MAX_NOTIONAL_KEY = "venue.max_notional_usdt"
# Execution latency-slippage dial (I-4b): the assumed adverse mid-move (bps) a shadow taker
# fill pays for decide->execute latency (``EntryExecutionPipeline.latency_adverse_move_bps``).
# Same execution-economics family as the fee dials; the default *value* lives consumer-side in
# ``app/fees.py`` (``DEFAULT_LATENCY_ADVERSE_MOVE_BPS``, a conservative paper-tuning target),
# only the key + sanity bounds register here.
EXECUTION_LATENCY_ADVERSE_MOVE_BPS_KEY = "execution.latency_adverse_move_bps"
# I-4b loop cadence dials: the scenario-entry / kill-recovery / calibration loops each consume
# an interval dial the same way scan/watch do. Default *values* live consumer-side in
# ``app/types.py`` (``DEFAULT_*_INTERVAL_SECONDS``); only the keys + sanity bounds register here.
APP_ENTRY_INTERVAL_KEY = "app.entry_interval_seconds"
APP_EXIT_INTERVAL_KEY = "app.exit_interval_seconds"
APP_MANAGE_INTERVAL_KEY = "app.manage_interval_seconds"
APP_KILL_INTERVAL_KEY = "app.kill_interval_seconds"
APP_CALIBRATION_INTERVAL_KEY = "app.calibration_interval_seconds"
# M9-c exit-review lane cadence (post-hoc trade self-critique; record-only, non-critical). Same
# dial pattern as calibration — default *value* lives consumer-side in ``app/types.py``.
APP_EXIT_REVIEW_INTERVAL_KEY = "app.exit_review_interval_seconds"
# Graduation proof lane cadence (record-only proof runner; non-critical). Same dial pattern as
# calibration/exit-review — default *value* lives consumer-side in ``app/types.py``.
APP_GRADUATION_PROOF_INTERVAL_KEY = "app.graduation_proof_interval_seconds"
APP_CLOCK_INTERVAL_KEY = "app.clock_interval_seconds"
APP_MACRO_INTERVAL_KEY = "app.macro_interval_seconds"
NUMERIC_TUNING_KEYS = frozenset(
    {
        "entry.buffer_atr",
        # S1 (2026-07-24) chop-shakeout 결정성 게이트: 닫힌봉 무효화 이탈이 STRUCTURAL_INVALIDATION 을
        # 발화하려면 넘어야 하는 ATR 노이즈 밴드 배수(비-chop / RANGE·TRANSITION chop). bounds 는 lower-
        # EXCLUSIVE (0,5] 라 exact 0 은 거부된다 — 작은 양수로 낮추면 밴드≈0≈pre-S1(거의 항상 발화). 완전
        # disable(byte-identical pre-S1)은 InvalidationDecisivenessConfig(enabled=False)/None 주입.
        # manage_execution.InvalidationDecisivenessConfig.from_tuning 이 소비.
        "manage.invalidation_decisive_atr_mult",
        "manage.invalidation_decisive_atr_mult_chop",
        "risk.edge_slope",
        "conditions.regime_adx_trend",
        "conditions.regime_adx_range",
        "conditions.regime_hurst_trend",
        "conditions.regime_hurst_range",
        "conditions.vol_shock_enter_pct",
        "conditions.vol_shock_exit_pct",
        "conditions.derivative_dislocation_enter",
        # NOTE: ``conditions.derivative_dislocation_exit`` was removed as a dead dial — a
        # single point-in-time funding sample has no series to run exit hysteresis over, so
        # the key was inert. Re-register it (here and in observe.conditions) once an O6+
        # funding *series* makes genuine exit hysteresis evaluable.
        APP_SCAN_INTERVAL_KEY,
        APP_SCAN_TIMEOUT_KEY,
        APP_WATCH_INTERVAL_KEY,
        APP_ENTRY_INTERVAL_KEY,
        APP_EXIT_INTERVAL_KEY,
        APP_MANAGE_INTERVAL_KEY,
        APP_KILL_INTERVAL_KEY,
        APP_CALIBRATION_INTERVAL_KEY,
        APP_EXIT_REVIEW_INTERVAL_KEY,
        APP_GRADUATION_PROOF_INTERVAL_KEY,
        APP_CLOCK_INTERVAL_KEY,
        APP_MACRO_INTERVAL_KEY,
        EXECUTION_TAKER_FEE_KEY,
        EXECUTION_MAKER_FEE_KEY,
        EXECUTION_LATENCY_ADVERSE_MOVE_BPS_KEY,
        VENUE_MAX_NOTIONAL_KEY,
        # O6 macro risk-score synthesizer (observe/risk_score.py) — the five SIGNED ETF-proxy
        # weights + the neutral deadband + the B4 trail-and-hold R floor. Documented research
        # priors (crypto-direction sign baked in), forward-reweight targets once Stage-1 data
        # accumulates. env-free typed dials (구조확정 env 정책: no new pipeline env toggle).
        "macro.risk_weight_spy",
        "macro.risk_weight_qqq",
        "macro.risk_weight_uup",
        "macro.risk_weight_tlt",
        "macro.risk_weight_vixy",
        "macro.risk_neutral_band",
        "macro.hold_floor_r",
    }
)
NUMERIC_TUNING_BOUNDS = MappingProxyType(
    {
        "entry.buffer_atr": (0.0, 5.0),
        "manage.invalidation_decisive_atr_mult": (0.0, 5.0),
        "manage.invalidation_decisive_atr_mult_chop": (0.0, 5.0),
        "risk.edge_slope": (0.0, 1.0),
        "conditions.regime_adx_trend": (0.0, 100.0),
        "conditions.regime_adx_range": (0.0, 100.0),
        "conditions.regime_hurst_trend": (0.0, 1.0),
        "conditions.regime_hurst_range": (0.0, 1.0),
        "conditions.vol_shock_enter_pct": (0.0, 100.0),
        "conditions.vol_shock_exit_pct": (0.0, 100.0),
        "conditions.derivative_dislocation_enter": (0.0, 1.0),
        # Scan cadence must be positive; ceilings are generous sanity bounds (interval
        # up to 1h, one scan tick up to 10m) so a fat-fingered dial fails config
        # validation instead of freezing or thrashing the poller.
        APP_SCAN_INTERVAL_KEY: (0.0, 3600.0),
        APP_SCAN_TIMEOUT_KEY: (0.0, 600.0),
        # Scenario-watch cadence must be positive; ceiling matches the scan interval
        # sanity bound (up to 1h) so a fat-fingered dial fails config validation.
        APP_WATCH_INTERVAL_KEY: (0.0, 3600.0),
        # Entry/exit/kill/calibration cadences share the same positive-and-<=1h sanity bound
        # as the scan/watch intervals so a fat-fingered cadence fails config validation.
        APP_ENTRY_INTERVAL_KEY: (0.0, 3600.0),
        APP_EXIT_INTERVAL_KEY: (0.0, 3600.0),
        APP_MANAGE_INTERVAL_KEY: (0.0, 3600.0),
        APP_KILL_INTERVAL_KEY: (0.0, 3600.0),
        APP_CALIBRATION_INTERVAL_KEY: (0.0, 3600.0),
        # Exit-review cadence (same positive-and-<=1h sanity bound). A slow record-only lane.
        APP_EXIT_REVIEW_INTERVAL_KEY: (0.0, 3600.0),
        # Graduation proof cadence (same positive-and-<=1h sanity bound). A slow record-only lane.
        APP_GRADUATION_PROOF_INTERVAL_KEY: (0.0, 3600.0),
        # Exchange clock-offset refresh cadence (same positive-and-<=1h sanity bound).
        APP_CLOCK_INTERVAL_KEY: (0.0, 3600.0),
        # O6 macro-collector cadence (same positive-and-<=1h sanity bound). Slow lane; a
        # fat-fingered sub-second value would just hammer the vendor GETs, so it fails
        # config validation instead.
        APP_MACRO_INTERVAL_KEY: (0.0, 3600.0),
        # Fees must be positive; the 1% ceiling is a generous sanity bound (Binance VIP0
        # taker is 0.04%, far below) so a fat-fingered fee fails config validation instead
        # of silently draining the shadow ledger. A literal zero-fee run is set by direct
        # constructor injection in tests, not via config (0.0 is outside these bounds).
        EXECUTION_TAKER_FEE_KEY: (0.0, 0.01),
        EXECUTION_MAKER_FEE_KEY: (0.0, 0.01),
        # Latency slippage must be positive; the 100 bps ceiling is a generous sanity bound
        # (the conservative default is 1 bps, far below) so a fat-fingered value fails config
        # validation instead of silently modelling an implausible fill cost.
        EXECUTION_LATENCY_ADVERSE_MOVE_BPS_KEY: (0.0, 100.0),
        # Venue notional cap must be positive; the 100M USDT ceiling is a generous sanity
        # bound for the placeholder single-tier bracket (default 1M, far below) so a
        # fat-fingered dial fails config validation instead of silently over-permitting size.
        VENUE_MAX_NOTIONAL_KEY: (0.0, 100_000_000.0),
        # Macro risk-score weights are SIGNED (crypto-direction sign baked in), so the bound is
        # symmetric [-1, 1]; the synthesizer clamps the composite to [-1, 1] regardless. The
        # neutral band is a |score| deadband in [0, 1]; the hold floor is an at/below-breakeven R
        # in [-1, 0] (never an unbounded negative — a deep loser is still flattened at time-stop).
        "macro.risk_weight_spy": (-1.0, 1.0),
        "macro.risk_weight_qqq": (-1.0, 1.0),
        "macro.risk_weight_uup": (-1.0, 1.0),
        "macro.risk_weight_tlt": (-1.0, 1.0),
        "macro.risk_weight_vixy": (-1.0, 1.0),
        "macro.risk_neutral_band": (0.0, 1.0),
        "macro.hold_floor_r": (-1.0, 0.0),
    }
)


@dataclass(frozen=True)
class RuntimeConfig:
    mode: RuntimeMode
    symbols: Tuple[str, ...] = CORE_SYMBOLS
    strategy_ids: Tuple[str, ...] = ()
    numeric_tuning: Mapping[str, float] = field(default_factory=dict)
    version: int = 1

    def __post_init__(self) -> None:
        if not isinstance(self.mode, RuntimeMode):
            raise TypeError("mode must be a RuntimeMode")
        if self.version < 1:
            raise ValueError("config version must be positive")

        symbols = tuple(value.strip().upper() for value in self.symbols)
        if not symbols or any(not value for value in symbols):
            raise ValueError("symbols must be non-empty")
        if len(set(symbols)) != len(symbols):
            raise ValueError("symbols must be unique")

        strategies = tuple(value.strip() for value in self.strategy_ids)
        if any(not value for value in strategies):
            raise ValueError("strategy ids must be non-empty")
        if len(set(strategies)) != len(strategies):
            raise ValueError("strategy ids must be unique")

        tuning: dict[str, float] = {}
        for raw_key, raw_value in self.numeric_tuning.items():
            key = raw_key.strip().lower()
            if not key:
                raise ValueError("numeric tuning key must be non-empty")
            if key not in NUMERIC_TUNING_KEYS:
                raise ValueError(f"not a registered numeric tuning key: {raw_key}")
            if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
                raise TypeError(f"numeric tuning value must be numeric: {raw_key}")
            value = float(raw_value)
            if not math.isfinite(value):
                raise ValueError(f"numeric tuning value must be finite: {raw_key}")
            lower, upper = NUMERIC_TUNING_BOUNDS[key]
            if not lower < value <= upper:
                raise ValueError(f"numeric tuning value outside registered bounds: {raw_key}")
            tuning[key] = value

        object.__setattr__(self, "symbols", symbols)
        object.__setattr__(self, "strategy_ids", strategies)
        object.__setattr__(self, "numeric_tuning", MappingProxyType(tuning))

    @property
    def digest(self) -> str:
        payload = {
            "mode": self.mode.value,
            "symbols": self.symbols,
            "strategy_ids": self.strategy_ids,
            "numeric_tuning": dict(self.numeric_tuning),
            "version": self.version,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode()).hexdigest()
