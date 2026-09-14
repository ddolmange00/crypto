"""Market-condition facts: 2-axis regime + hysteretic overlays (no-policy fact layer).

``classify_market_conditions`` re-derives a :class:`MarketConditionSet` purely from a
closed 1h candle window plus a point-in-time funding observation. It produces *facts*
only — a regime label and a set of active overlays — never a decision or an action verb.
The condition -> action map is built in the 06/08 layers, not here (plan Task 6.2).

Purity: no wall-clock, no disk store, no mutable module state. The hysteresis state,
``entered_at`` and ``revision`` are re-derived from the input window on every call, so
the same input always yields the same output (replay-deterministic — the naked_poc/RF3
precedent). ``entered_at`` is a closed-bar close_time (or ``captured_at`` when nothing is
observable), guaranteeing ``entered_at <= captured_at`` (``models.py`` :224).

Primary regime (2-axis consensus, ported from the legacy
``trade/observe/regime/regime_classifier.py::classify_trend_range`` :127-183, ADX+Hurst
only — the ER/VR 4-axis extension is deliberately *not* ported, it is a later
calibration candidate):

    axis            source                              trend        range
    --------------- ----------------------------------- ------------ ------------
    Wilder ADX(14)  observe.indicators.warmed_wilder_adx a > 25       a < 20
    Hurst R/S (AL)  observe.indicators.hurst_from_closes h > 0.5759   h < 0.4241

    The Hurst band is DERIVED, not quoted: the estimator is Anis-Lloyd bias-corrected and the band
    is 0.5 +/- 1.645 * (its measured null sigma at the pinned window) = a declared 10% two-sided
    false-positive rate. See ``_HURST_NULL_SIGMA`` for why the literature 0.45/0.55 is not usable
    here. Both axes read a PINNED suffix, so neither moves when the fetched window changes.

    Each axis returns one of four verdicts: ``trend`` / ``range`` (DECISIVE), ``neutral``
    (inside its band = measured, no opinion) or ``abstain`` (uncomputable). The consensus
    counts DECISIVE verdicts only:

        exactly one decisive axis        -> that label
        two decisive axes that agree     -> that label
        two decisive axes that disagree  -> TRANSITION
        no decisive axis (all neutral / abstaining, but at least one computable)
                                         -> TRANSITION
        neither axis computable          -> UNKNOWN

    A neutral axis DEFERS — it is not counted as a dissenting vote (correction 2026-09-04, see
    ``_HURST_NULL_SIGMA``'s live-measurement note). UNKNOWN stays reserved for genuine *inability
    to compute* (legacy :148-160): disagreement and neutrality are TRANSITION, never UNKNOWN, since
    over-emitting UNKNOWN would silence every downstream weapon (trade-0 regression). The whole
    split is locked by the test matrix.

Overlay condition specs (implemented — 3 of 8; the other 5 are contract skeletons with
coverage telemetry only, see ``_UNIMPLEMENTED_OVERLAYS``). An overlay false-positive
DEFERs an entire symbol unless the overlay is demoted to observe-only, so the implemented
set is minimal and conservative:

    VOL_SHOCK
      required facts   : >= atr_period+2 closed 1h candles (ATR%/price series)
      enter threshold  : ATR(14)/price percentile > 85 (vol_state PANIC boundary)
      exit threshold   : percentile <= 70 (NORMAL boundary; asymmetric hysteresis)
      duration         : 1 closed bar (bar-by-bar hysteresis, no dwell requirement)
      minimum evidence : >= 20 prior ATR% samples (vol_state _MIN_SAMPLE)
      missing-data     : overlay off + coverage evidence, never UNKNOWN
      revision rule    : each ON<->OFF flip in the bounded window increments revision

    DERIVATIVE_DISLOCATION
      required facts   : VALID finite funding_rate observation (point-in-time)
      enter threshold  : |funding| >= 0.003 (legacy extreme-funding threshold)
      exit threshold   : deferred — a single point-in-time funding sample has no series
                         to run hysteresis over, so no exit dial is registered (see the
                         ``_DERIV_ENTER`` note; re-add at O6+ when a funding series exists)
      duration         : instantaneous (single sample — no funding series in O5)
      minimum evidence : 1 VALID funding sample
      missing-data     : overlay off + coverage evidence
      revision rule    : point-in-time — does not enter the hysteresis timeline

    EVENT_WINDOW (P2-O6)
      required facts   : an injected versioned ``EventWindowFact`` (observe/event_window)
      enter condition  : a USABLE fact whose window is RELEASE (D-3h..D+1h) or POST_VOL
      exit condition   : the window's own geometry (the schedule is the state — no hysteresis)
      minimum evidence : a published, fresh, past-dated reading; every other status records
                         the reason (missing / stale / future / error / schedule_exhausted /
                         before_coverage)
      missing-data     : overlay off + coverage evidence, never a measured "no event"
      revision rule    : the publisher's monotonic revision travels ON the fact, not in the
                         hysteresis timeline (this overlay is not path-dependent)
      gating           : DEMOTED to observe-only (models.OBSERVE_ONLY_OVERLAYS) — the window is
                         a 06 SIZE dial (risk/event_window_policy), never an entry veto

Wiring contract (the I-2 integrator that calls this producer MUST honor these three — they
are what keeps the re-derived facts replay-deterministic and lookahead-free):

  1. Input = watermark-truncated closed H1 series ONLY. Pass the same ``candles_1h`` the
     capture call-site already clipped to ``coherent_watermark`` (bars with
     ``close_time <= coherent_watermark``, which is itself ``<= captured_at``). That
     call-site truncation is the PRIMARY lookahead defense; Guard 1 below only re-asserts it
     producer-side (defense-in-depth), so the caller must still never hand in un-truncated
     or mixed-timeframe candles.

  2. Fixed-length window. VOL_SHOCK is path-dependent (bar-by-bar hysteresis seeded from
     the oldest bar) and Wilder ADX carries a length-dependent recursive seed, so a symbol
     MUST be classified over a fixed-length H1 window every frame or the regime and
     overlays (hence ``CellKey.regime`` and replay identity) will not reproduce. The window
     also needs a min-history floor: percentile prior (100) + ATR period (14) + margin
     => >= ~160 closed H1 bars recommended. Below that floor a VOL_SHOCK that entered
     *before* the supplied window cannot be reconstructed (the seed state is forced OFF) —
     a known false-OFF limitation; feed enough history rather than the bare minimum.

  3. Funding unit = per-interval funding-rate fraction (e.g. 0.0003 = 0.03% per funding
     interval), matching ``_DERIV_ENTER``. Do not pass an annualized or percent-scaled
     value or the DERIVATIVE_DISLOCATION magnitude comparison is wrong.

  4. ``event_window`` (P2-O6, optional) = the versioned :class:`EventWindowFact` read ONCE per scan
     tick from ``LatestMarketContextHolder.latest_event_window`` and passed unchanged for every
     symbol of that frame, so one frame carries one revision. This producer only RECORDS it (fact,
     not policy): an active window sets the EVENT_WINDOW overlay — demoted to observe-only in
     ``models.OBSERVE_ONLY_OVERLAYS``, so it cannot veto a detector or a materialization — and the
     evidence line carries the status/revision/digest. Absent (None) = "no reading published",
     reported as coverage, never as a measured "no event".

  5. ``h1_observed_at`` (D-4, optional) = the ADMISSION BOUND of the very window passed as
     ``candles_1h`` (``models.candle_admission_bound(watermark, klines_received[H1])``) — the
     instant that window was observable, which is also what decided which bars it carries. Pass
     the same value the truncation used; passing ``captured_at`` instead would charge the frame's
     own assembly latency to the feed. It changes NO label and NO overlay: its only effect is a
     ``stale_h1`` evidence line when the newest closed bar is older than one H1 cadence, so a
     regime held over a frozen tape is auditable as held rather than read as a fresh measurement.
     Omitting it falls back to ``captured_at`` and is byte-identical to the pre-D-4 output on any
     fresh window.
"""

from __future__ import annotations

import math
from datetime import datetime
from typing import List, Mapping, NamedTuple, Optional, Sequence, Tuple

from auto_trade.market_data.cascade import LiquidationCascadeFact
from auto_trade.market_data.event_window import (
    EventWindowFact,
    EventWindowSourceStatus,
)
from auto_trade.market_data.horizons import (
    HURST_RETURNS,
    PER_BAR_CONVENTIONS,
    Z_BASELINE_SAMPLES,
    bars_in,
)
from auto_trade.market_data.indicators import (
    hurst_from_closes,
    midrank_percentile,
    warmed_wilder_adx,
)
from auto_trade.market_data.macro_calendar import EventWindow
from auto_trade.market_data.models import (
    CandleBar,
    MarketConditionSet,
    MarketOverlay,
    MarketRegime,
    Timeframe,
    timeframe_seconds,
)
from auto_trade.market_data.quality import FieldQuality, Observed

# ── Regime axis thresholds (typed dials; config keys in infra.config.NUMERIC_TUNING_KEYS) ──
_ADX_TREND = 25.0    # regime_classifier.py:61 _ADX_TREND — Wilder ADX > 25 strong trend
_ADX_RANGE = 20.0    # regime_classifier.py:62 _ADX_RANGE — ADX < 20 range/chop
# ── Hurst regime band: DERIVED from the estimator's own null, not copied from the literature ──
#
# 0.45/0.55 is the textbook band and it was wrong here twice over. The estimator was biased (fixed
# 2026-08-10 by the Anis-Lloyd correction in ``indicators.anis_lloyd_expected_rs``), and even with
# the bias gone the band is far narrower than the estimator's own sampling noise: at the pinned
# window it is 1.08 sigma wide, so **28% of pure random walks get a non-random label** (실측, 6,000
# i.i.d. draws). A threshold tighter than the measurement's own error bar is not a threshold.
#
# So the band is a declared FALSE-POSITIVE RATE instead. ``_HURST_NULL_SIGMA`` is the measured
# standard deviation of the corrected estimator under i.i.d. Gaussian input AT EXACTLY the pinned
# configuration below (n=512 returns, lags 10..50): 0.044806 +/- 0.000409 (MC se), 6,000 draws,
# median 0.497532. ``_HURST_BAND_Z`` then buys a two-sided rate: 1.645 -> 10% (실측 10.20%).
#
# ── U9-c 재측정 (2026-09-13) ────────────────────────────────────────────────────────────
# 창이 480 에서 정책 하한(``horizons.HURST_RETURNS[0]`` = 512)으로 올라갔고, sigma 는 그 새 창에서
# **다시 측정**했다 — 창을 옮기고 옛 sigma 를 들고 가면 선언한 오탐율이 측정되지 않은 값이 된다
# (그것이 U9-b2 가 이 행을 이월한 이유다). 절차·seed 는 스크립트가 소유한다:
#   ``scripts/diagnostics/hurst_null_sigma.py --windows 480 512 1024 --draws 6000 --seed 20260913``
# 같은 seed 로 n=480 을 다시 재면 0.046100 +/- 0.000421 이 나와 구 기록 0.04615 를 MC 오차 안에서
# **재현**한다(= 이 스크립트가 옛 측정과 같은 절차라는 증거). 세 창의 결과와 그 해석 =
#   ``pipeline/results/session_20260913_upgrade_bundle/maps/hurst_null_sigma_remeasure.md``
# 권고선 1024 는 sigma 0.031445 (밴드 0.4483/0.5517) 로 더 좁지만, 그 창을 **공급할 수 없다**
# (아래 ``HURST_MIN_CLOSED_BARS`` 의 공급 주석): H1 한 페이지가 500봉이라 1024 는 REST 페이지
# 여러 장을 요구한다. 512 는 정책 하한이자 오늘 공급 경계에 가장 가까운 선택이다.
#
# ⚠️ The sigma is only valid at that configuration. That is precisely why the window is PINNED
# rather than "whatever was fetched" — see ``_HURST_RETURN_WINDOW``.
#
# Cost of the wider band, measured on the same draws so the trade is visible rather than assumed:
# detection of genuine dynamics falls from ~82% (literature band) to ~62-66% (AR(1) phi=-0.4 and
# fractional d=+/-0.15). We buy that with the project's standing preference — a leak costs more than
# a missed opportunity for direction/quality gates (PRINCIPLES §7-3).
#   ⚠️ The second half of this justification was RETIRED 2026-09-04. It used to read "and regime is a
#   two-axis CONSENSUS, so a Hurst false positive alone cannot produce a RANGE/TREND label" — under
#   the corrected consensus below a lone decisive axis DOES carry the label, so a Hurst false
#   positive can produce one whenever ADX is neutral. The band's own 10% two-sided rate is now the
#   only thing standing behind that axis; do not widen it on the old consensus argument.
#
# ── 2026-09-04 live re-measurement: the band is CORRECT and the axis is nearly always SILENT ──
# 24h of production snapshots (data/auto_trade_runtime/observation_snapshots.sqlite3, 9,335 rows,
# 6 symbols — the store is live, so a later read returns a few more) put the live H1 Hurst at
# 0.4690..0.5440: **0 of 9,335 readings landed outside this band**. That is not a broken threshold,
# it is the honest answer to the question the band asks — at H1 over a 20-day window, live crypto is
# statistically indistinguishable from a random walk. Per-symbol dispersion is 0.0076..0.0132 sd,
# i.e. 3.5-6x SMALLER than the estimator's own error bar (0.04615), so no threshold placed around
# 0.5 can separate signal from measurement noise here. The window is the only real lever and it is
# out of reach (268 bars -> sigma 0.063; 480 -> 0.046; sigma 0.010 would need ~10,000 H1 bars =
# 14 months, far past the 500-bar / weight-2 fetch tier).
#
# A per-symbol ROLLING-QUANTILE band (the symbol's own recent Hurst percentiles) was measured as the
# alternative and is deliberately NOT shipped: it manufactures decisiveness out of noise. Counting,
# on the same rows, how often a decisive empirical-band Hurst AGREES with a decisive ADX —
#     p25/p75 win=240  : n=1,783  agree 43.9% +/- 1.2pp
#     p25/p75 win=960  : n=2,869  agree 59.3% +/- 0.9pp
#     p10/p90 win=240  : n=700    agree 43.3% +/- 1.9pp
# — the sign of the relationship FLIPS with the window length, which is what a fitted artifact looks
# like, not a signal. Since the consensus below lets a decisive axis veto the other, wiring this
# would destroy ADX labels at a rate set by an arbitrary window choice. The real defect was the
# consensus rule counting a silent axis as a dissenting vote; that is what got fixed.
_HURST_NULL_SIGMA = 0.044806
_HURST_BAND_Z = 1.645
_HURST_TREND = 0.5 + _HURST_BAND_Z * _HURST_NULL_SIGMA  # 0.5737
_HURST_RANGE = 0.5 - _HURST_BAND_Z * _HURST_NULL_SIGMA  # 0.4263

# ── VOL_SHOCK overlay thresholds (ATR%/price percentile hysteresis) ──
_VOL_SHOCK_ENTER_PCT = 85.0  # vol_state.py:31 _P_ELEVATED — PANIC boundary (enter)
_VOL_SHOCK_EXIT_PCT = 70.0   # vol_state.py:30 _P_NORMAL — NORMAL boundary (exit; asymmetric)

# ── Regime-input freshness (D-4) ──
# NOT a new dial. It is the SAME rule ``strategy/requirements.py`` already applies to every
# weapon's candle window, instantiated for H1: the bound is ONE CADENCE and the reference is the
# window's own admission bound (``models.candle_admission_bound``), never the capture clock. That
# pairing is what makes the bound satisfiable — measured from the admission bound a live series'
# newest close is always < 1 cadence old, while a dead feed ages past it because the reference
# keeps advancing with each window RECEIPT while ``close_time`` does not (the identical derivation
# is written out at strategy/requirements.py:172-186 for the 15m manifests' 900.0s).
_H1_MAX_CLOSE_AGE_SECONDS = float(timeframe_seconds(Timeframe.H1))

# ── DERIVATIVE_DISLOCATION overlay threshold (funding magnitude) ──
_DERIV_ENTER = 0.003  # legacy CRYPTO_EXTREME_FUNDING_THRESHOLD — |funding| >= 0.3% extreme
# The exit dial (~0.002) is intentionally NOT registered: with a single point-in-time
# funding sample there is no series to run hysteresis over, so the value would be an inert
# dead dial. Re-register a ``conditions.derivative_dislocation_exit`` key here and in
# infra.config once an O6+ funding *series* makes genuine exit hysteresis evaluable.

# Canonical dial SSOT — ``(config_key, _Dials field, default)`` for the 7 live conditions
# dials. ``CONDITION_DIAL_DEFAULTS`` (config-bound coherence check) and the injection
# lookup both derive from this one tuple, so the config registry, the consumer-side
# defaults and the injected-override path cannot drift apart.
_DIAL_SPECS: Tuple[Tuple[str, str, float], ...] = (
    ("conditions.regime_adx_trend", "adx_trend", _ADX_TREND),
    ("conditions.regime_adx_range", "adx_range", _ADX_RANGE),
    ("conditions.regime_hurst_trend", "hurst_trend", _HURST_TREND),
    ("conditions.regime_hurst_range", "hurst_range", _HURST_RANGE),
    ("conditions.vol_shock_enter_pct", "vol_shock_enter", _VOL_SHOCK_ENTER_PCT),
    ("conditions.vol_shock_exit_pct", "vol_shock_exit", _VOL_SHOCK_EXIT_PCT),
    ("conditions.derivative_dislocation_enter", "deriv_enter", _DERIV_ENTER),
)

# Config-key -> default map (test_conditions asserts each default sits in its registered
# bounds; keeps the config registry and these consumer-side defaults from drifting).
CONDITION_DIAL_DEFAULTS = {key: default for key, _field, default in _DIAL_SPECS}
_DIAL_FIELD_BY_KEY = {key: field for key, field, _default in _DIAL_SPECS}
_DIAL_DEFAULTS = {field: default for _key, field, default in _DIAL_SPECS}


class _Dials(NamedTuple):
    """Resolved conditions thresholds — module defaults unless overridden by injection."""

    adx_trend: float
    adx_range: float
    hurst_trend: float
    hurst_range: float
    vol_shock_enter: float
    vol_shock_exit: float
    deriv_enter: float


def _resolve_dials(dials: Optional[Mapping[str, float]]) -> _Dials:
    """Merge injected ``conditions.*`` overrides onto the module defaults and enforce
    cross-key band coherence (fail closed).

    Only ``conditions.*`` keys are consumed; keys in other namespaces belong to their own
    consumers (``RuntimeConfig`` already validates the shared numeric-tuning map), but an
    unrecognised ``conditions.*`` key raises rather than being silently ignored — a typo or
    a removed dead dial must not pass unnoticed. The asymmetric-hysteresis and consensus
    bands require exit < enter and range < trend on every axis; a violation would invert
    the overlay/regime logic, so it raises."""
    resolved = dict(_DIAL_DEFAULTS)
    if dials:
        for key, raw in dials.items():
            if not key.startswith("conditions."):
                continue
            field = _DIAL_FIELD_BY_KEY.get(key)
            if field is None:
                raise ValueError(f"unknown conditions dial: {key}")
            value = float(raw)
            if not math.isfinite(value):
                raise ValueError(f"conditions dial must be finite: {key}")
            resolved[field] = value
    dial = _Dials(**resolved)
    if dial.vol_shock_exit >= dial.vol_shock_enter:
        raise ValueError("vol_shock_exit must be below vol_shock_enter")
    if dial.adx_range >= dial.adx_trend:
        raise ValueError("regime_adx_range must be below regime_adx_trend")
    if dial.hurst_range >= dial.hurst_trend:
        raise ValueError("regime_hurst_range must be below regime_hurst_trend")
    return dial

# ── Structural constants (legacy indicator structure — fixed, not tuning knobs) ──
#
# 계급(U9 정책, ``observe/horizons``): ADX/ATR 기간 = **P**(봉단위 관례, 값 유지) ·
# 백분위 사전분포 = **S**(표본 수, TF 무관) · Hurst 창 = **S**(수익률 표본 수) ·
# 리플레이 창 = **H**(시간). 아래는 그 분류대로 정책에서 읽거나, 읽지 못하는 사유를 명시한다.
_ADX_PERIOD = PER_BAR_CONVENTIONS["adx"].bar_periods[0]   # 14 — regime_classifier.py:128 default
_ATR_PERIOD = PER_BAR_CONVENTIONS["atr"].bar_periods[0]   # 14 — vol_state.py:32 _DEFAULT_ATR_PERIOD
#: 백분위 사전분포 = **표본 수**(S 계급)이지 시간이 아니다 — R3 §4 "percentile/z 최소 100".
#: 값은 구 리터럴 100(vol_state.py:33 ``_DEFAULT_LOOKBACK``)과 동일하고, 같은 정책 상수를
#: ``indicators.RANGE_VOL_BASELINE`` 도 읽으므로 두 소비자가 갈라질 수 없다.
_VOL_LOOKBACK = Z_BASELINE_SAMPLES[0]
_VOL_MIN_SAMPLE = 20    # vol_state.py:35 _MIN_SAMPLE — prior sample floor (new-listing guard)
_HURST_MIN_LAG = 10     # hurst.py:25 default min_lag
_HURST_MAX_LAG_CAP = 50  # regime_classifier.py:145 min(50, n//2) adaptive cap
#: PINNED Hurst input length in log returns — the axis abstains below it rather than being judged
#: against a band calibrated for a different window (``_HURST_NULL_SIGMA``). 계급 = **S**(표본 수)
#: 이므로 값은 정책의 표본 하한(``horizons.HURST_RETURNS[0]``)에서 **읽는다**: 리터럴이 사라지고,
#: 정책이 움직이면 이 창도 같이 움직인다(그때 sigma 재측정이 다시 필요하다 — 아래 참조).
#: 512 returns of H1 = 21.3 days. A pinned suffix also means a later fetch-depth change cannot move
#: the axis, the same discipline ``levels/book.LEVEL_BOOK_STRUCTURAL_WINDOW_BARS`` applies to
#: geometry. 268 (the pre-2026-08-10 incidental length) gives sigma 0.063 and a 44% false-positive
#: rate even after the bias correction — the window, not the threshold, is the primary lever.
#:
#: ⚠️ 이 값을 바꾸면 ``_HURST_NULL_SIGMA`` 는 **측정되지 않은 값**이 된다(밴드가 그 sigma 에서
#: 유도되므로 임계가 조용히 틀린다). 창을 움직이는 변경은 반드시
#: ``scripts/diagnostics/hurst_null_sigma.py`` 를 같은 seed 로 다시 돌려 sigma·밴드·오탐율을
#: 함께 갱신한다(§3-A: 근거 없이 값 이동 금지).
_HURST_RETURN_WINDOW = HURST_RETURNS[0]
#: 이 축이 **판정을 내리려면** 프레임에 있어야 하는 H1 종결봉 수(수익률 n 개 = 종결봉 n+1 개).
#: 소비자가 자기 요구를 선언하는 자리다 — 수집 층(``observe/capture.O5_H1_MIN_HISTORY_BARS``)이
#: 이 숫자를 **복사**해 들고 있는 것이 이원화이고, 그 복사본이 낡으면 축이 조용히 기권한다.
#:
#: 🔴 **현재 미충족(U9-c 가 만든 공급 부채, 보고됨)**: 이 창은 513 종결봉을 요구하는데 라이브 H1
#: 공급은 500봉이다(``app/scan._derive_fetch_limits`` 실측 = 495 floor + margin 5, 한 kline 응답
#: 상한 ``KLINE_RESPONSE_MAX_BARS`` = 500). 즉 수집 floor 를 올리기 전까지 이 축은 **매 프레임
#: 기권**한다. 기권은 잘못된 판정보다 낫고(밴드가 측정되지 않은 sigma 로 판정하는 쪽이 더 나쁘다),
#: 레짐 라벨은 바뀌지 않는다 — ``_regime_from_axes`` 는 neutral 과 abstain 을 똑같이 "의견 없음"
#: 으로 세고, 실측상 이 축이 결정적이었던 적은 24h·9,335행에서 0 회다. 바뀌는 것은 ①기록되던
#: Hurst 값이 ``None`` 이 되는 것과 ②ADX 도 기권하는 프레임이 TRANSITION 대신 UNKNOWN 이 되는
#: 코너 하나다. 해소 = ``observe/capture.O5_H1_MIN_HISTORY_BARS`` 를 이 값 이상으로 올리는 한 줄
#: (U9-c 의 경계 밖 파일이라 lead 가 적용한다) + 그때 H1 fetch 가 518 로 올라 Binance kline
#: weight tier 2 → 5 가 되는 비용 판정.
HURST_MIN_CLOSED_BARS = _HURST_RETURN_WINDOW + 1
#: 히스테리시스 전이 타임라인(entered_at / revision)의 유계 창 — **시간 선언**(2일)이고 봉 수는
#: H1 로 나눠 파생한다(= 48, 구 리터럴과 동일). 창이 유계라 재유도 비용이 공급 봉 수와 무관하고,
#: entered_at 은 이 창 안에서 귀속된다. TF 가 바뀌면 "2일"이 따라오지 48 이 따라오지 않는다.
_REPLAY_WINDOW_SECONDS = 2 * 86_400
_REPLAY_WINDOW = bars_in(_REPLAY_WINDOW_SECONDS, Timeframe.H1)

_REGIME_BY_LABEL = {
    "trend": MarketRegime.TREND,
    "range": MarketRegime.RANGE,
    "transition": MarketRegime.TRANSITION,
}

# Overlays kept as contract skeletons only (never activated) with a coverage reason.
# Inventing thresholds/feeds for these would be a guess (0-A) or a duplicate.
# EVENT_WINDOW left this map on 2026-07-26 (P2-O6): its feed is the credential-free
# ``observe/event_window`` publisher, so claiming "no_feed" about a fact we can compute was the
# false absence the audit named. It is now carried below from the injected EventWindowFact.
class OverlayProducerContract(NamedTuple):
    producer_status: str
    reason: str


_UNIMPLEMENTED_OVERLAY_REASONS: Mapping[MarketOverlay, str] = {
    MarketOverlay.CONTAGION: "no_formula_source(await_research)",
    MarketOverlay.DATA_DEGRADED: "duplicate_of_materializer_non_healthy_defer(via_negativa)",
    # LIQUIDATION_CASCADE graduated 2026-07-27 (B1): the !forceOrder@arr collector + the pure
    # classifier (observe/cascade.py) now judge it — carried below from the injected fact.
    # DROUGHT reason CORRECTED the same day (자가정정): depth REST has existed all along
    # (sources/binance_rest.depth), so "l2_depth_unbuilt" was a false absence — what is actually
    # missing is a measured drought FORMULA (aibrain gives the wall rule an unspecified N-multiple;
    # inventing one is 0-A). OBI instrumentation first, threshold from the census.
    MarketOverlay.LIQUIDITY_DROUGHT: "no_formula_source(obi_threshold_census_pending)",
    MarketOverlay.EXCHANGE_DEGRADED: "no_feed(exchange_incident_unbuilt)",
}
OVERLAY_PRODUCER_CONTRACTS: Mapping[MarketOverlay, OverlayProducerContract] = {
    overlay: OverlayProducerContract("no_producer", reason)
    for overlay, reason in _UNIMPLEMENTED_OVERLAY_REASONS.items()
}
_UNIMPLEMENTED_COVERAGE: Tuple[str, ...] = tuple(
    f"{overlay.value} producer=no_producer coverage=unimplemented:{contract.reason}"
    for overlay, contract in OVERLAY_PRODUCER_CONTRACTS.items()
)


class _VolBar(NamedTuple):
    close_time: datetime
    on: bool
    evaluable: bool
    percentile: Optional[float]
    candle_index: int


def _true_ranges(candles: Sequence[CandleBar]) -> List[float]:
    """True range per bar (len = n-1; index i is the TR of ``candles[i+1]``)."""
    return [
        max(
            current.high - current.low,
            abs(current.high - previous.close),
            abs(current.low - previous.close),
        )
        for previous, current in zip(candles, candles[1:])
    ]


def _sma_atr_pct_series(candles: Sequence[CandleBar]) -> List[Tuple[int, float]]:
    """``(candle_index, SMA-ATR(14)/close)`` per bar — SIMPLE-MEAN ATR, deliberately NOT
    ``indicators.wilder_atr``. The VOL_SHOCK enter/exit percentiles (85/70) were censused
    on this SMA form (legacy ``vol_state.py::_atr_pct_series`` :72-89 parity), so the
    formula and the thresholds move together or not at all; never cross-compare these
    ratios with the Wilder-ATR tree (cascade/trend/weapons). ``candle_index`` is the
    close bar the ratio is normalised against, so the hysteresis timeline maps back to
    close_times."""
    trs = _true_ranges(candles)
    if len(trs) < _ATR_PERIOD:
        return []
    out: List[Tuple[int, float]] = []
    for end in range(_ATR_PERIOD, len(trs) + 1):
        window = trs[end - _ATR_PERIOD:end]
        atr = sum(window) / _ATR_PERIOD
        close = candles[end].close
        if close > 0 and atr >= 0:
            out.append((end, atr / close))
    return out


def _hysteresis_step(
    state: bool,
    percentile: float,
    enter: float = _VOL_SHOCK_ENTER_PCT,
    exit_pct: float = _VOL_SHOCK_EXIT_PCT,
) -> bool:
    """Asymmetric VOL_SHOCK hysteresis transition: enter only above ``enter`` (default 85),
    exit only at/below ``exit_pct`` (default 70). Inside the (exit, enter] band the state
    is held — the crux of the asymmetry, so it is a testable pure step."""
    if not state and percentile > enter:
        return True
    if state and percentile <= exit_pct:
        return False
    return state


def _vol_shock_timeline(
    candles: Sequence[CandleBar],
    enter: float = _VOL_SHOCK_ENTER_PCT,
    exit_pct: float = _VOL_SHOCK_EXIT_PCT,
) -> List[_VolBar]:
    """Bar-by-bar VOL_SHOCK hysteresis over the full ATR% series (stateful, seeded from
    the oldest bar). Bars with fewer than ``_VOL_MIN_SAMPLE`` prior samples are not
    evaluable (state stays OFF — such bars are always a leading prefix)."""
    series = _sma_atr_pct_series(candles)
    values = [value for _, value in series]
    timeline: List[_VolBar] = []
    state = False
    for step, (candle_index, current) in enumerate(series):
        prior = values[:step]
        window = prior[-_VOL_LOOKBACK:] if len(prior) > _VOL_LOOKBACK else prior
        close_time = candles[candle_index].close_time
        if len(window) < _VOL_MIN_SAMPLE:
            timeline.append(_VolBar(close_time, state, False, None, candle_index))
            continue
        # The midrank percentile organ (``indicators.midrank_percentile``) — relocated verbatim from
        # this module so the range-vol percentile shares ONE definition; behaviour unchanged.
        percentile = midrank_percentile(window, current)
        state = _hysteresis_step(state, percentile, enter, exit_pct)
        timeline.append(_VolBar(close_time, state, True, percentile, candle_index))
    return timeline


#: Axis verdicts that carry an opinion. ``neutral`` (inside the band) and ``abstain``
#: (uncomputable) carry none, so the consensus below never counts them as dissent.
_DECISIVE_AXIS_STATES = frozenset({"trend", "range"})
#: The "not computable" verdict, spelled once so the consensus table and the ADX-only replay
#: timeline (``_entered_at_and_revision``) name the same silence.
_AXIS_ABSTAIN = "abstain"


def _axis_state(
    value: Optional[float], range_below: float, trend_above: float
) -> str:
    """One axis' verdict: ``trend`` / ``range`` (decisive), ``neutral`` (measured, inside the
    band = no opinion) or ``abstain`` (not computable).

    Splitting ``neutral`` out of ``transition`` is the whole 2026-09-04 correction: the old code
    labelled an in-band reading ``transition`` and then compared it to the other axis as if it
    were a vote, so one permanently in-band axis forced TRANSITION on every frame."""
    if value is None:
        return _AXIS_ABSTAIN
    if value > trend_above:
        return "trend"
    if value < range_below:
        return "range"
    return "neutral"


def _adx_axis(
    candles: Sequence[CandleBar], dials: _Dials
) -> Tuple[Optional[float], str]:
    """``(adx_value, verdict)`` for the ADX axis — the ONE definition of that axis.

    Shared by the live 2-axis consensus and the ADX-only replay timeline so the hysteresis axis
    cannot drift from the axis the live label is built on (the warmed suffix, the non-finite
    guard and the band are stated here once)."""
    value = warmed_wilder_adx(candles, _ADX_PERIOD)
    if value is not None and not math.isfinite(value):
        value = None
    return value, _axis_state(value, dials.adx_range, dials.adx_trend)


def _regime_from_axes(adx_state: str, hurst_state: str) -> MarketRegime:
    """The consensus label table (module docstring's verdict table) — the SINGLE mapping.

    Both the live 2-axis read and the ADX-only replay timeline resolve their label here, so a
    replay bar and a live bar can never disagree about what a given pair of verdicts means. An
    axis that is passed ``_AXIS_ABSTAIN`` simply carries no opinion, exactly as an uncomputable
    axis does live."""
    if adx_state == _AXIS_ABSTAIN and hurst_state == _AXIS_ABSTAIN:
        return MarketRegime.UNKNOWN
    # Count OPINIONS, not axes: a neutral/abstaining axis defers to the decisive one instead of
    # being read as dissent. TRANSITION is left for a genuine conflict (two decisive, opposed) or
    # for "nobody had an opinion" — never manufactured by an axis that simply had nothing to say.
    decisive = [
        state for state in (adx_state, hurst_state) if state in _DECISIVE_AXIS_STATES
    ]
    if decisive and len(set(decisive)) == 1:
        return _REGIME_BY_LABEL[decisive[0]]
    return _REGIME_BY_LABEL["transition"]


class _RegimeRead(NamedTuple):
    """Regime plus the per-axis provenance behind it (index 0 stays the regime, so the
    hysteresis timeline's ``[0]`` reads are unchanged)."""

    regime: MarketRegime
    adx: Optional[float]
    hurst: Optional[float]
    adx_axis: str
    hurst_axis: str


def _classify_regime(
    candles: Sequence[CandleBar],
    dials: _Dials,
) -> _RegimeRead:
    """2-axis ADX+Hurst consensus at the last bar (see the module docstring's verdict table)."""
    # WARMED ADX (2026-08-10): the raw organ smooths recursively over EVERY bar handed in, so this
    # axis used to be a function of the fetch depth. That was harmless only while the depth never
    # moved — and it was about to move, because the Hurst axis needed a longer window. Pinning ADX
    # to its own declared warm-up suffix (``wilder_adx_lookback``) means the two axes can be sized
    # independently, which is the whole point of the 2026-08-09 warm-up contract.
    adx_value, adx_state = _adx_axis(candles, dials)
    # Hurst 입력 = **로그수익률**(증분). 가격 레벨은 적분 계열이라 R/S 가 무엇이든 H≈1 을
    # 내는 수학 결함이었다(2026-08-02 교정 실측: 합성 랜덤워크/평균회귀/추세 = 1.000/1.000/0.991
    # 로 무변별 · 실봉 BTC/ETH 1h = 정확히 1.0 고정). 변환·lag 정책의 SSOT 는 이제
    # ``indicators.hurst_from_closes`` 하나이며(세 번째 오용 자리를 만들지 않는다), 이 층은
    # **창 길이만** 소유한다.
    #
    # 창은 고정 suffix 다. 밴드(``_HURST_TREND``/``_HURST_RANGE``)가 이 길이에서 측정한 귀무 sigma
    # 로 유도됐으므로, 창이 흔들리면 임계가 조용히 틀린다 — 짧으면 판정 대신 기권한다(fail-closed).
    if len(candles) <= _HURST_RETURN_WINDOW:
        hurst_value = None
    else:
        hurst_value = hurst_from_closes(
            [candle.close for candle in candles[-(_HURST_RETURN_WINDOW + 1):]],
            max_lag_cap=_HURST_MAX_LAG_CAP,
        )
    hurst_state = _axis_state(hurst_value, dials.hurst_range, dials.hurst_trend)
    return _RegimeRead(
        _regime_from_axes(adx_state, hurst_state),
        adx_value,
        hurst_value,
        adx_state,
        hurst_state,
    )


def _funding_value(funding: Optional[Observed[object]]) -> Tuple[bool, float]:
    """``(usable, value)`` for a funding observation. Usable iff present, VALID quality
    and finite numeric; otherwise the overlay cannot fire (coverage recorded upstream)."""
    if funding is None:
        return False, 0.0
    if funding.meta.quality is not FieldQuality.VALID:
        return False, 0.0
    if funding.value is None:
        return False, 0.0
    try:
        value = float(funding.value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False, 0.0
    if not math.isfinite(value):
        return False, 0.0
    return True, value


def _entered_at_and_revision(
    candles: Sequence[CandleBar],
    vol_timeline: List[_VolBar],
    captured_at: datetime,
    dials: _Dials,
) -> Tuple[datetime, int]:
    """Re-derive ``entered_at`` and ``revision`` from the bounded window.

    The tracked signature is ``(regime_label, vol_shock_on)`` per bar over the last
    ``_REPLAY_WINDOW`` (48) ATR% bars: ``revision`` counts signature flips in the window
    and ``entered_at`` is the close_time of the bar that began the **window-local run
    start** — the first bar of the current run *within the 48-bar window*, NOT a lifetime
    run start. Because the window is bounded, a run that actually began before the window
    is attributed to the window's first bar, so a consumer must read ``entered_at`` as
    "stable since (at least) this bar within the replay window", never as a lifetime age.
    When no ATR% bar exists (too few candles) the condition set has no observable history,
    so it is stamped at ``captured_at`` (revision 0).

    THE TIMELINE IS THE ADX HYSTERESIS AXIS (2026-09-05, quant audit P3). Each replay bar
    resolves its label from the ADX verdict alone, with the Hurst axis passed as ABSTAIN —
    the live label above may additionally carry the Hurst axis, so this reads as "how long
    has the ADX axis held" rather than as a replay of the full 2-axis label. Two reasons,
    both measured:

      * COST. The window is a growing PREFIX, so re-running the full classifier meant a Hurst
        R/S (pure-Python, lags 10..50 over 481 closes) on every replay bar whose prefix passed
        ``_HURST_RETURN_WINDOW`` — ~20 of the 48 bars at the production floor
        (``capture.O5_H1_MIN_HISTORY_BARS`` = 495), i.e. ~21 Hurst runs per symbol per frame
        instead of the one the live label needs.
      * CORRECTNESS. Those 48 prefixes STRADDLE the 480-return pin (~448..500 bars), so the
        same tape was judged ADX-only on the older bars and 2-axis on the newer ones. A label
        step produced purely by the window crossing that boundary was counted as a genuine
        ``revision`` — a fabricated transition, not an observed one.

    Nothing is lost that the axis could actually say: over 24h of production readings the Hurst
    axis was decisive 0 times (9,335 rows, see ``_HURST_NULL_SIGMA``'s live re-measurement), so
    the replay label it produced was the ADX label in every case where the pin was even met."""
    if not vol_timeline:
        return captured_at, 0
    window = vol_timeline[-_REPLAY_WINDOW:]
    signatures = [
        (
            _regime_from_axes(
                _adx_axis(candles[: bar.candle_index + 1], dials)[1], _AXIS_ABSTAIN
            ),
            bar.on,
        )
        for bar in window
    ]
    revision = sum(
        1 for left, right in zip(signatures, signatures[1:]) if left != right
    )
    current = signatures[-1]
    entered_index = 0
    for index in range(len(signatures) - 1, -1, -1):
        if signatures[index] == current:
            entered_index = index
        else:
            break
    return window[entered_index].close_time, revision


def _event_window_evidence(fact: EventWindowFact) -> str:
    """One evidence line carrying the whole event-window provenance (single token + version).

    Same shape for every status so a log/replay parser never has to branch: the leading
    ``event_window=<label>`` is the six-way status axis (``EventWindowFact.label``), followed by the
    revision + schedule digest that identify WHICH reading was consumed, then either the event
    identity (usable) or the fallback reason (unusable).
    """
    head = (
        f"event_window={fact.label} revision={fact.revision} "
        f"digest={fact.schedule_digest or 'none'} source={fact.source or 'none'}"
    )
    if fact.usable:
        if fact.window is EventWindow.NONE:
            runway = "none" if fact.runway_days is None else str(fact.runway_days)
            return f"{head} runway_days={runway}"
        scheduled = "none" if fact.scheduled_at is None else fact.scheduled_at.isoformat()
        kind = "none" if fact.event_kind is None else fact.event_kind.value
        return f"{head} kind={kind} scheduled_at={scheduled}"
    return f"{head} reason={fact.fallback_reason}"


def _event_window_facts(
    fact: Optional[EventWindowFact], captured_at: datetime
) -> Tuple[bool, str]:
    """``(overlay_active, evidence)`` for the event axis — record-only, never a policy.

    A fact resolved AFTER this frame's capture clock is demoted to FUTURE here (defense in depth):
    the holder already refuses a publication from the reader's future, but the frame's own watermark
    is a different, EARLIER instant than the tick's read clock, so the frame re-asserts it against
    ``captured_at`` rather than trusting the caller's timing.
    """
    if fact is None:
        return False, "event_window=unpublished coverage=no_event_window_fact"
    if (
        fact.usable
        and fact.resolved_at is not None
        and fact.resolved_at > captured_at
    ):
        return False, (
            f"event_window={EventWindowSourceStatus.FUTURE.value} revision={fact.revision} "
            f"digest={fact.schedule_digest or 'none'} source={fact.source or 'none'} "
            "reason=resolved_after_frame_watermark"
        )
    return fact.active, _event_window_evidence(fact)


def _stale_h1_evidence(
    candles: Sequence[CandleBar],
    captured_at: datetime,
    h1_observed_at: Optional[datetime],
) -> Optional[str]:
    """``stale_h1 ...`` when the supplied H1 window is older than one cadence, else ``None``.

    Age is measured from the window's own admission bound (``h1_observed_at``) — the instant it
    was observable — never from ``captured_at``, which is read after every later field GET and
    would report the frame's own assembly latency as a data fault (``models.py``:234-245). When
    the caller supplies no bound the capture clock is the only reference available; the fallback
    is stated here rather than silently assumed, and it can only make the window look STALER
    (``captured_at >= admission bound``), which is the safe direction for a report.

    An empty window is not stale — it is absent, and the regime line's ``bars=0`` plus the axes'
    own ``abstain`` verdicts already carry that. Reporting "stale" for "nothing" would invent a
    fault that the data does not support.
    """
    if not candles:
        return None
    reference = captured_at if h1_observed_at is None else h1_observed_at
    age_seconds = (reference - candles[-1].close_time).total_seconds()
    if age_seconds <= _H1_MAX_CLOSE_AGE_SECONDS:
        return None
    basis = "captured_at" if h1_observed_at is None else "admission_bound"
    return (
        f"stale_h1 age={age_seconds:.0f}s>max{_H1_MAX_CLOSE_AGE_SECONDS:.0f}s basis={basis} "
        f"newest_close={candles[-1].close_time.isoformat()} regime_label=held"
    )


def classify_market_conditions(
    *,
    candles_1h: Sequence[CandleBar],
    funding: Optional[Observed[object]],
    captured_at: datetime,
    dials: Optional[Mapping[str, float]] = None,
    event_window: Optional[EventWindowFact] = None,
    liquidation_cascade: Optional["LiquidationCascadeFact"] = None,
    h1_observed_at: Optional[datetime] = None,
) -> MarketConditionSet:
    """Re-derive market-condition facts from a closed 1h window + point-in-time funding.

    ``candles_1h`` must be closed bars with ``close_time <= captured_at`` (the caller
    truncates to the coherent watermark; Guard 1 below re-asserts it producer-side).
    ``dials`` optionally injects ``conditions.*`` threshold overrides — module defaults
    are used for any key not supplied (see ``_resolve_dials`` and the Wiring contract in
    the module docstring). Pure and deterministic: same input, same ``MarketConditionSet``.

    ``h1_observed_at`` (D-4, optional) is the instant the supplied H1 window was OBSERVABLE —
    its admission bound (``models.candle_admission_bound``), which the capture seam already
    computes to decide which bars this window carries. Supplied, it lets the regime say whether
    it is reading a LIVE tape or a frozen one; omitted, the reference falls back to
    ``captured_at`` and the output is byte-identical to the pre-D-4 behaviour.

    What a stale window does NOT do is change the label. This function is pure over the window,
    so a frozen feed re-derives the SAME regime from the SAME bars — the previous label is held by
    construction, with no state and no new branch. Emitting UNKNOWN instead would silence every
    weapon on a feed hiccup, which is the trade-0 regression the consensus rules above are
    explicitly written to avoid. The ONLY change is that the frame now SAYS so: a ``stale_h1``
    evidence line names the age and the bound, so a held label is auditable as held rather than
    read as a fresh measurement. It is emitted only when the window is actually stale — a fresh
    frame's evidence is unchanged.
    """
    if captured_at.tzinfo is None or captured_at.utcoffset() is None:
        raise ValueError("captured_at must be timezone-aware")
    if liquidation_cascade is not None:
        liquidation_cascade.validate_as_of(captured_at)
    if h1_observed_at is not None and (
        h1_observed_at.tzinfo is None or h1_observed_at.utcoffset() is None
    ):
        raise ValueError("h1_observed_at must be timezone-aware")
    candles = tuple(candles_1h)

    # Guard 1 (defense-in-depth lookahead): the capture call-site truncates to the coherent
    # watermark upstream (the primary defense), but re-assert it here so a wiring mistake
    # that leaks a bar with close_time > captured_at into the regime / CellKey cannot pass
    # silently (an S0-class future-bar leak). This producer is the last gate before the fact
    # is minted.
    for candle in candles:
        if candle.close_time > captured_at:
            raise ValueError(
                "candle close_time must not exceed captured_at (lookahead guard)"
            )

    resolved = _resolve_dials(dials)

    regime_read = _classify_regime(candles, resolved)
    regime, adx_value, hurst_value = (
        regime_read.regime,
        regime_read.adx,
        regime_read.hurst,
    )
    vol_timeline = _vol_shock_timeline(
        candles, resolved.vol_shock_enter, resolved.vol_shock_exit
    )

    overlays: set = set()
    evidence: List[str] = []

    vol_current = vol_timeline[-1] if vol_timeline else None
    if vol_current is not None and vol_current.evaluable:
        prev_on = vol_timeline[-2].on if len(vol_timeline) >= 2 else False
        pct = vol_current.percentile
        if not prev_on and vol_current.on:
            transition = "entered"
        elif prev_on and not vol_current.on:
            transition = "exited"
        else:
            transition = "held"
        if pct > resolved.vol_shock_enter:
            band_pos = f">enter{resolved.vol_shock_enter:.0f}"
        elif pct <= resolved.vol_shock_exit:
            band_pos = f"<=exit{resolved.vol_shock_exit:.0f}"
        else:
            band_pos = (
                f"in_band(exit{resolved.vol_shock_exit:.0f},"
                f"enter{resolved.vol_shock_enter:.0f}]"
            )
        if vol_current.on:
            overlays.add(MarketOverlay.VOL_SHOCK)
        state_word = "on" if vol_current.on else "off"
        evidence.append(
            f"vol_shock {state_word} transition={transition} "
            f"atr_pct_percentile={pct:.1f} {band_pos}"
        )
    else:
        evidence.append(
            f"vol_shock coverage=insufficient_sample(need>={_VOL_MIN_SAMPLE}_prior)"
        )

    funding_usable, funding_value = _funding_value(funding)
    if not funding_usable:
        evidence.append("derivative_dislocation coverage=funding_unavailable")
    elif abs(funding_value) >= resolved.deriv_enter:
        overlays.add(MarketOverlay.DERIVATIVE_DISLOCATION)
        evidence.append(
            f"derivative_dislocation abs_funding={abs(funding_value):.5f}"
            f">=enter{resolved.deriv_enter}"
        )
    else:
        evidence.append(
            f"derivative_dislocation abs_funding={abs(funding_value):.5f}"
            f"<enter{resolved.deriv_enter}"
        )

    event_active, event_evidence = _event_window_facts(event_window, captured_at)
    if event_active:
        overlays.add(MarketOverlay.EVENT_WINDOW)
    evidence.append(event_evidence)

    # B1 (2026-07-27): the liquidation-cascade judgment, carried from the injected fact (the same
    # graduation shape as EVENT_WINDOW). Blind ≠ measured-quiet: an unusable fact keeps the overlay
    # OFF but its reason lands in coverage, so the five fade weapons that BLOCK on this overlay can
    # be audited for what they could not see.
    if liquidation_cascade is None:
        evidence.append("liquidation_cascade coverage=no_feed(collector_unwired)")
    elif liquidation_cascade.active:
        overlays.add(MarketOverlay.LIQUIDATION_CASCADE)
        evidence.append(
            "liquidation_cascade=active side="
            f"{liquidation_cascade.cascade_side} "
            f"liq_usdt={liquidation_cascade.bucket_liq_usdt:.0f}"
        )
    elif liquidation_cascade.usable:
        evidence.append(
            f"liquidation_cascade=quiet reason={liquidation_cascade.reason} "
            f"liq_usdt={liquidation_cascade.bucket_liq_usdt:.0f}"
        )
    else:
        evidence.append(
            f"liquidation_cascade coverage={liquidation_cascade.reason}"
        )

    adx_text = f"{adx_value:.2f}" if adx_value is not None else "none"
    hurst_text = f"{hurst_value:.3f}" if hurst_value is not None else "none"
    # The per-axis verdicts are carried verbatim so a silent axis is AUDITABLE rather than
    # invisible: the 2026-09-03 "regime=transition 100%" incident was undiagnosable from this line
    # because a neutral Hurst and a genuine two-axis conflict printed identically. ``adx=``/
    # ``hurst=`` keep their exact spelling — dashboard/crypto_reader.py:2868-2869 matches them with
    # ``\badx=([\d.]+|none)\b`` word boundaries, which the ``*_axis=`` tokens cannot collide with.
    evidence.append(
        f"regime={regime.value} adx={adx_text} adx_axis={regime_read.adx_axis} "
        f"hurst={hurst_text} hurst_axis={regime_read.hurst_axis} bars={len(candles)}"
    )
    # D-4: a frozen H1 feed still produces a confident-looking regime, because the same old bars
    # keep re-deriving the same label. The label is CORRECT to hold (see the docstring) but it is
    # no longer a fresh measurement, and nothing said so. Say it — after the regime line, so the
    # qualifier reads next to what it qualifies. Absent when the window is fresh, so this adds no
    # per-frame noise and no evidence churn to a healthy tape.
    h1_stale_evidence = _stale_h1_evidence(candles, captured_at, h1_observed_at)
    if h1_stale_evidence is not None:
        evidence.append(h1_stale_evidence)
    evidence.extend(_UNIMPLEMENTED_COVERAGE)

    entered_at, revision = _entered_at_and_revision(
        candles, vol_timeline, captured_at, resolved
    )

    return MarketConditionSet(
        primary_regime=regime,
        overlays=frozenset(overlays),
        evidence=tuple(evidence),
        entered_at=entered_at,
        revision=revision,
        liquidation_cascade=liquidation_cascade,
    )


__all__ = [
    "CONDITION_DIAL_DEFAULTS",
    "HURST_MIN_CLOSED_BARS",
    "OVERLAY_PRODUCER_CONTRACTS",
    "OverlayProducerContract",
    "classify_market_conditions",
]
