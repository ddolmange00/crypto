"""IMP-075 — Tier × Style × Regime threshold resolver (config-driven, no hardcode).

Replaces scattered per-engine constants with a single source of truth at
``config/profiles/tier_thresholds.yaml``. Any signal engine or gate can
ask::

    profile = resolve(symbol="BTCUSDT", style="scalp", regime="neutral")
    if rsi_value < profile["rsi_long"][0] or rsi_value > profile["rsi_long"][1]:
        # outside the tier-aware RSI band → score penalty
        ...

Key design choices
------------------
* YAML is loaded once + cached (thread-safe).
* All numeric values pass through ``_coerce`` → fail-fast on bad types.
* Missing/empty tier/style/regime falls back to a safe default cell
  (tier→major_alt, style→scalp, regime→neutral); never crashes.
* IMP-362: a *non-empty invalid* regime is fail-closed to ``off`` (entry
  gate tightens) + a warning — it signals a caller bug, not a default.
  Note ``off`` tightens *entry eligibility* (higher grade_min, confirm
  candle, adx block) but has wider ATR stop/TP geometry, so it is
  "entry-conservative", not strictly lowest-risk on every axis.
* Every threshold key has a hard-coded *baseline* fallback in
  ``_BASELINE_THRESHOLDS`` so engines keep working if the YAML is wiped.
* ``override_env(key)`` lets a specific tunable be overridden via
  ``CRYPTO_TH__<KEY>`` env var for fast tuning without YAML edits.

Tier lookup uses :func:`engine.observe.market_context.tier.classify_symbol_tier`
(SSOT) — adding a new symbol there propagates here automatically.
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# ── allowed dimensions ────────────────────────────────────────────────
TIERS = ("btc", "major_alt", "small_alt")
STYLES = ("scalp", "swing")   # YAML 셀에 실재(validate/list_cells 검증 대상)
# S2(STYLE_SEPARATION): day 는 별도 YAML 셀 없이 scalp↔swing **동적 보간**(_cell). 정적 9셀 추가
# (117값 직관) 대신 — scalp/swing byte-identical 보존 + day 자동 추종. normalize 가 day 보존.
_RESOLVABLE_STYLES = ("scalp", "day", "swing")
REGIMES = ("on", "neutral", "off")

# ── baseline (fallback) thresholds — never crash on missing data ─────
# These mirror the "neutral / major_alt / scalp" cell of the YAML so
# behaviour stays close to the historical defaults when YAML is absent.
_BASELINE_THRESHOLDS: Dict[str, Any] = {
    "rsi_long":               [48, 72],
    "rsi_short":              [30, 52],
    "ema_pullback_pct":       0.80,
    "vol_mult":               1.40,
    "atr_sl_mult":            1.30,
    "atr_tp1_mult":           1.80,
    "atr_tp2_mult":           3.00,
    "grade_min":              58,
    "adx_min":                20,
    "adx_block":              False,
    "confirm_candle":         False,
    "max_open_per_tier":      2,
    "correlation_block_rho":  0.80,
    # AB-0027 D2: funding 극단 임계(|funding_rate| ≥ 이 값 = 과열). 3 funding 엔진 공용.
    # YAML 셀이 regime/tier 동적 override, vol_state factor 가 변동성 동적. baseline=기존 하드코딩 0.0005.
    "funding_extreme":        0.0005,
}

# ── AB-0026 / IMP-377 D1: ATR vol-state 곱연산 factor (키스톤) ──────────────
# regime(on/neutral/off, macro risk) 에 **직교**하는 per-symbol 변동성 상태로 ATR geometry
# 동적화. 핵심 안전이득 = atr_sl_mult: CALM 좁힘(노이즈 적음)·PANIC 넓힘(노이즈 손절 회피).
# atr_tp 도 대체로 같은 방향 스케일 → R:R 과도왜곡 회피. grade_min 은 고변동서 가산(엄격).
# 수치 = 연구 D1 prior(관측 전). 라이브 default ON(2026-06-23 dormant-flag 도리: 섀도우=안전판,
# explicit OFF=rollback — vol_state_enabled() docstring 과 동일 의도). 폭주는 _VOL_STATE_CLAMP 이
# 바운드. Stage-2 cohort 보정 대상(냉정진단 2026-07-02 P0③ — 주석-코드 모순 해소, 동작 무변경).
_VOL_STATE_FACTORS: Dict[str, Dict[str, float]] = {
    "calm":     {"atr_sl_mult": 0.85, "atr_tp1_mult": 0.90, "atr_tp2_mult": 0.90, "vol_mult": 0.90, "funding_extreme": 0.80, "grade_min_add": 0.0},
    "normal":   {"atr_sl_mult": 1.00, "atr_tp1_mult": 1.00, "atr_tp2_mult": 1.00, "vol_mult": 1.00, "funding_extreme": 1.00, "grade_min_add": 0.0},
    "elevated": {"atr_sl_mult": 1.30, "atr_tp1_mult": 1.20, "atr_tp2_mult": 1.30, "vol_mult": 1.15, "funding_extreme": 1.25, "grade_min_add": 3.0},
    "panic":    {"atr_sl_mult": 1.60, "atr_tp1_mult": 1.50, "atr_tp2_mult": 1.60, "vol_mult": 1.30, "funding_extreme": 1.50, "grade_min_add": 8.0},
}
# 곱연산 후 안전 clamp (factor 폭주·음수 차단)
_VOL_STATE_CLAMP: Dict[str, Tuple[float, float]] = {
    "atr_sl_mult": (0.5, 3.0), "atr_tp1_mult": (0.5, 5.0),
    "atr_tp2_mult": (0.5, 6.0), "vol_mult": (0.5, 3.0),
    "funding_extreme": (0.0001, 0.01),
}


def vol_state_enabled() -> bool:
    """D1 factor 적용 여부. default ON — explicit OFF is rollback."""
    return os.environ.get("CRYPTO_VOL_STATE_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def chandelier_vol_factor(vol_state: Optional[str]) -> float:
    """AB-0027 D6: chandelier trail ATR mult 의 vol_state 배수.

    SSOT 재사용 — entry SL geometry 와 동종 수량이므로 ``_VOL_STATE_FACTORS[...]["atr_sl_mult"]``
    factor 를 그대로(calm 0.85 tighter / panic 1.60 wider). entry/exit 레짐 일관성. CRYPTO_VOL_STATE_ENABLED
    off or unknown/None → 1.0(identity). 적용 게이팅(off/observe/enforce)은 chandelier 측 mode 플래그.
    """
    if not vol_state_enabled():
        return 1.0
    st = str(vol_state or "").strip().lower()
    factors = _VOL_STATE_FACTORS.get(st)
    if not factors:
        return 1.0
    try:
        f = float(factors.get("atr_sl_mult", 1.0))
    except (TypeError, ValueError):
        return 1.0
    return f if (f == f and f > 0) else 1.0   # NaN/≤0 → identity


# AB-0027 D6 slice3: max-hold 의 vol_state 배수. panic/elevated → 단축(노출↓·tail 회피),
# calm → 연장(추세 태우기, lengthen 서브플래그 ON 시만). 전용 dict.
_MAX_HOLD_VOL_FACTORS = {"calm": 1.25, "normal": 1.0, "elevated": 0.7, "panic": 0.5}
_MAX_HOLD_FACTOR_CLAMP = (0.3, 1.5)


def max_hold_vol_factor(vol_state: Optional[str]) -> float:
    """D6: max_hold 의 vol_state 배수. CRYPTO_VOL_STATE_ENABLED off/unknown/None → 1.0.

    ⚠️ 치명적 방향 안전(하드코딩): **panic/elevated 는 절대 연장 불가(≤1.0)** — 어떤 env override
    도 못 뚫는다(긴 보유=fat-tail 노출 = 자본파괴). calm/normal 만 ≥1.0 가능(연장은 호출부 서브플래그 gate).
    """
    if not vol_state_enabled():
        return 1.0
    st = str(vol_state or "").strip().lower()
    base = _MAX_HOLD_VOL_FACTORS.get(st)
    if base is None:
        return 1.0
    env = os.environ.get(f"CRYPTO_MAX_HOLD_VOL_FACTOR_{st.upper()}")
    if env:
        try:
            v = float(env)
            if v == v and v > 0:
                base = v
        except (TypeError, ValueError):
            pass
    lo, hi = _MAX_HOLD_FACTOR_CLAMP
    base = max(lo, min(hi, base))
    if st in ("panic", "elevated"):   # 하드 안전: 고변동은 단축만(연장 절대 금지)
        base = min(base, 1.0)
    return base


# AB-0027 D6 slice2: partial-TP pct 의 vol_state 배수 (전용 magnitudes — atr_sl_mult 와 분리).
# panic/elevated → 일찍 더 잠금(fat-tail reversal 前 realize), calm → 덜(추세 태우기).
# 데이터(15m elevated 평균회귀)와 정합. _VOL_STATE_FACTORS 매트릭스/spread 미오염(전용 dict).
_PARTIAL_PCT_VOL_FACTORS = {"calm": 0.85, "normal": 1.0, "elevated": 1.25, "panic": 1.5}


def partial_pct_vol_factor(vol_state: Optional[str]) -> float:
    """D6: partial TP1 pct 의 vol_state 배수. CRYPTO_VOL_STATE_ENABLED off/unknown/None → 1.0."""
    if not vol_state_enabled():
        return 1.0
    st = str(vol_state or "").strip().lower()
    f = _PARTIAL_PCT_VOL_FACTORS.get(st)
    if f is None:
        return 1.0
    return f if (f == f and f > 0) else 1.0


def funding_extreme_dynamic_enabled() -> bool:
    """AB-0027 D2: funding 엔진이 동적 funding_extreme(regime/tier/vol_state) 사용 여부.

    default ON — resolve()["funding_extreme"](YAML 셀 regime/tier + vol_state factor) 사용.
    explicit OFF 는 static 임계 rollback.
    """
    return os.environ.get("CRYPTO_FUNDING_EXTREME_DYNAMIC_ENABLED", "1").strip().lower() not in (
        "0", "false", "no", "off", "",
    )


def _apply_vol_state_factor(out: Dict[str, Any], vol_state: Optional[str]) -> Dict[str, Any]:
    """resolved 임계 dict 에 vol_state 곱연산층 적용(flag ON 시만). 알 수 없는 state=무변경."""
    if not vol_state or not vol_state_enabled():
        return out
    st = str(vol_state).strip().lower()
    factors = _VOL_STATE_FACTORS.get(st)
    if not factors:
        return out
    for key, (lo, hi) in _VOL_STATE_CLAMP.items():
        val = out.get(key)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            scaled = float(val) * factors[key]
            # Codex S2: funding_extreme 은 1e-5 정밀도 핵심 → 6자리. ATR mult 등은 4자리.
            ndigits = 6 if key == "funding_extreme" else 4
            out[key] = round(max(lo, min(hi, scaled)), ndigits)
    gm = out.get("grade_min")
    if isinstance(gm, (int, float)) and not isinstance(gm, bool):
        out["grade_min"] = int(max(0.0, min(100.0, float(gm) + factors["grade_min_add"])))
    return out


# ── module state ──────────────────────────────────────────────────────
_LOCK = threading.RLock()
_CACHE: Optional[Dict[str, Any]] = None        # parsed YAML
_CACHE_MTIME: Optional[float] = None
from config.settings import PROJECT_ROOT  # 경로 SSOT (DATA_LAYER_AUDIT §5-B): parents[3] → canonical
_DEFAULT_PATH = PROJECT_ROOT / "config" / "profiles" / "tier_thresholds.yaml"


def _config_path() -> Path:
    """Resolved YAML path (env override supported for tests / staging)."""
    raw = os.getenv("CRYPTO_TIER_THRESHOLDS_PATH", "").strip()
    if raw:
        return Path(raw)
    return _DEFAULT_PATH


def _load_yaml(path: Path) -> Dict[str, Any]:
    if not path.exists():
        logger.warning("[threshold_resolver] YAML missing: %s → baseline only", path)
        return {}
    try:
        import yaml  # local import — PyYAML 의존성 한정
    except ImportError:
        logger.error("[threshold_resolver] PyYAML not installed → baseline only")
        return {}
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            logger.error("[threshold_resolver] %s root must be mapping", path)
            return {}
        return data
    except Exception as exc:  # noqa: BLE001
        logger.error("[threshold_resolver] YAML parse error: %s", exc)
        return {}


def _ensure_loaded(force: bool = False) -> Dict[str, Any]:
    """Load + mtime-watch + return cached data."""
    global _CACHE, _CACHE_MTIME
    path = _config_path()
    with _LOCK:
        try:
            mtime = path.stat().st_mtime if path.exists() else None
        except OSError:
            mtime = None
        if force or _CACHE is None or mtime != _CACHE_MTIME:
            _CACHE = _load_yaml(path)
            _CACHE_MTIME = mtime
        return _CACHE or {}


def clear_cache() -> None:
    """Test helper — drop cached YAML so next call re-loads."""
    global _CACHE, _CACHE_MTIME
    with _LOCK:
        _CACHE = None
        _CACHE_MTIME = None


# ── coercion / safety ─────────────────────────────────────────────────

def _coerce(key: str, value: Any) -> Any:
    """Best-effort coercion to the *expected* type of the baseline value."""
    baseline = _BASELINE_THRESHOLDS.get(key)
    if baseline is None:
        return value
    try:
        if isinstance(baseline, bool):
            if isinstance(value, str):
                return value.strip().lower() in ("1", "true", "yes", "on")
            return bool(value)
        if isinstance(baseline, int) and not isinstance(baseline, bool):
            return int(float(value))
        if isinstance(baseline, float):
            return float(value)
        if isinstance(baseline, list):
            seq = list(value) if isinstance(value, Sequence) and not isinstance(value, str) else [value]
            coerced = [float(x) for x in seq]
            # Length must match baseline (e.g. rsi_long needs [low, high]).
            if len(coerced) != len(baseline):
                logger.warning("[threshold_resolver] %s length %d != baseline %d — using baseline",
                               key, len(coerced), len(baseline))
                return list(baseline)
            return coerced
    except (TypeError, ValueError) as exc:
        logger.warning("[threshold_resolver] coerce %s=%r failed: %s — using baseline",
                       key, value, exc)
        return baseline
    return value


def _try_coerce(key: str, value: Any) -> Tuple[bool, Any]:
    """override 층용 coerce — (성공 여부, 값). _coerce 는 실패 시 baseline 을 반환해 실패를
    구분 못 하므로(S4 quant F2), baseline 과의 동일성 검사가 아닌 **형상 사전검증**으로 판정:
    list-baseline 키는 길이 일치 sequence 만, scalar 키는 변환 가능성만 확인."""
    baseline = _BASELINE_THRESHOLDS.get(key)
    try:
        if isinstance(baseline, bool):
            return True, _coerce(key, value)
        if isinstance(baseline, list):
            if (isinstance(value, Sequence) and not isinstance(value, str)
                    and len(list(value)) == len(baseline)):
                return True, [float(x) for x in value]
            return False, None
        if isinstance(baseline, int):
            fv = float(value)
            if not math.isfinite(fv):     # inf/nan → int() 는 OverflowError/ValueError
                return False, None
            return True, int(fv)
        if isinstance(baseline, float):
            return True, float(value)
        return True, value
    except (TypeError, ValueError, OverflowError):
        # deep-review S3: int(float('1e999'))=OverflowError 는 (TypeError,ValueError) 밖이라
        # 구 코드에서 resolve() 밖까지 전파돼 스캔 loud-fail — 층 무시(fall-through)로 흡수.
        return False, None


def _override_from_env(
    key: str,
    current: Any,
    strategy_overrides: Optional[Dict[str, Any]] = None,
) -> Any:
    """Per-key override 레이어. 우선순위: env > **전략**(S4) > 학습(engine_params.json) > current(YAML/baseline).

    - env ``CRYPTO_TH__<KEY>`` (grid·수동, 최우선 — 전략층 불변규약 1 "explicit env wins")
    - **S4 전략 gate_overrides** (`trade/strategy/strategies.py` StrategySpec.gate_overrides) — 번들의
      의도적 선언이 전역 학습값에 밀리지 않는다(전략 계약 보존). 소유 전략이 있는 발화 경로만
      주입되며 미주입(None/키 부재) 시 아래 층과 byte-identical.
    - **R10-4 학습 파라미터** (`engine_params_store`, Loop B holdout 채택값)
    """
    # S4 quant 검수(F2): override 층의 coerce 실패는 baseline 격하가 아니라 **그 층 무시**
    # (fall-through — garbage env/선언이 YAML 셀값을 무음으로 baseline 까지 끌어내리지 않는다).
    # cell 값 자체의 coerce(resolve_by_tier 루프)는 기존대로 baseline 폴백이 옳다.
    env_name = f"CRYPTO_TH__{key.upper()}"
    raw = os.getenv(env_name)
    if raw is not None and raw.strip() != "":
        ok, coerced = _try_coerce(key, raw)
        if ok:
            return coerced
        logger.warning("[threshold_resolver] env %s=%r coerce 실패 — env 층 무시", env_name, raw)
    if strategy_overrides:
        sval = strategy_overrides.get(key)
        if sval is not None:
            ok, coerced = _try_coerce(key, sval)
            if ok:
                return coerced
            logger.warning("[threshold_resolver] strategy override %s=%r coerce 실패 — 전략 층 무시",
                           key, sval)
    # R10-4: 학습된 threshold (engine_params.json) — env/전략 없을 때만. 비활성/미존재 시 None.
    from engine.decide.grade.engine_params_store import get_override
    learned = get_override(key)
    if learned is not None:
        return learned
    return current


# ── public API ────────────────────────────────────────────────────────

def normalize_tier(raw: str) -> str:
    raw = (raw or "").strip().lower()
    return raw if raw in TIERS else "major_alt"


def normalize_style(raw: str) -> str:
    """scalp/day/swing 보존(S2). day 는 YAML 셀이 없고 _cell 이 scalp↔swing 보간으로 생성.
    미상/garbage → scalp(보수 fallback)."""
    raw = (raw or "").strip().lower()
    return raw if raw in _RESOLVABLE_STYLES else "scalp"


def normalize_regime(raw: str) -> str:
    """IMP-362: missing/empty 와 invalid 를 구분.

    * missing/empty(호출자 인자 생략·"") → "neutral" (정상 기본값).
    * non-empty invalid(버그성 garbage 값) → "off" + warning(진입게이트 fail-closed).

    참고: live 경로의 regime 은 ``macro_regime_provider``(on/off/neutral) 와
    ``regime_from_bias_verdict``(on/off/neutral) 에서만 오므로 invalid 분기는
    실질적으로 버그 탐지용이다(정상 런타임에서 도달 0). regime_cell 의
    {trend}_{vol} 라벨은 attribution 축이라 이 함수에 들어오지 않는다.
    """
    raw = (raw or "").strip().lower()
    if raw in REGIMES:
        return raw
    if raw == "":
        return "neutral"
    logger.warning("[threshold_resolver] invalid regime=%r → 'off' (fail-closed)", raw)
    return "off"


_BOOL_KEYS = frozenset({"adx_block", "confirm_candle"})
_INT_KEYS = frozenset({"grade_min", "adx_min", "max_open_per_tier"})


def _interp_value(key: str, a: Any, b: Any) -> Any:
    """scalp(a)↔swing(b) 보간 — day 셀 동적 생성(S2). 한쪽 None → 있는 값.

    [low,high]=원소평균 · float=평균 · int=반올림 · bool=보수적(or, 엄격=day 진입 안전측).
    """
    if a is None:
        return b
    if b is None:
        return a
    if isinstance(a, (list, tuple)) and isinstance(b, (list, tuple)) and len(a) == len(b):
        return [_interp_value(key, x, y) for x, y in zip(a, b)]
    if key in _BOOL_KEYS:
        return bool(a) or bool(b)
    try:
        mid = (float(a) + float(b)) / 2.0
    except (TypeError, ValueError):
        return a
    return int(round(mid)) if key in _INT_KEYS else mid


def _interpolate_day_cell(data: Dict[str, Any], tier: str, regime: str) -> Dict[str, Any]:
    """day 셀 = 같은 tier/regime 의 scalp↔swing 셀 보간(YAML 무변경 = scalp/swing byte-identical
    보존). 한쪽 셀 부재 → 있는 셀. day horizon(15m~1h)이 scalp(1m~15m)·swing(4h~1d) 중간임을 반영.
    """
    sc = _cell(data, tier, "scalp", regime)
    sw = _cell(data, tier, "swing", regime)
    if not sc:
        return sw
    if not sw:
        return sc
    out: Dict[str, Any] = {}
    for key in set(sc) | set(sw):
        out[key] = _interp_value(key, sc.get(key), sw.get(key))
    return out


def _cell(data: Dict[str, Any], tier: str, style: str, regime: str) -> Dict[str, Any]:
    """Walk tier→style→regime with safe fallbacks. day = scalp↔swing 동적 보간(S2)."""
    if style == "day":
        return _interpolate_day_cell(data, tier, regime)
    tier_block = data.get(tier) or {}
    style_block = tier_block.get(style) or {}
    cell = style_block.get(regime) or {}
    return cell if isinstance(cell, dict) else {}


def resolve_by_tier(
    tier: str,
    style: str = "scalp",
    regime: str = "neutral",
    vol_state: Optional[str] = None,
    strategy_overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Return the full threshold dict for a *tier* (without symbol lookup).

    AB-0026 D1: ``vol_state``(calm/normal/elevated/panic) 가 주어지고 flag ON 이면
    ATR geometry(atr_sl/tp·vol_mult·grade_min)에 곱연산 factor 적용(키스톤 동적화).
    None/flag OFF → 무변경(기존 동작 = backward compat).

    S4 (전략층): ``strategy_overrides``(StrategySpec.gate_overrides) 가 주어지면 per-key 로
    env 다음·학습 이전 우선순위로 삽입(_override_from_env 참조). vol_state factor 는 기존처럼
    최후 곱(전략 선언값도 변동성 동적화 대상 — 셀값과 동일 취급). None/빈 dict → 무변경.
    """
    tier = normalize_tier(tier)
    style = normalize_style(style)
    regime = normalize_regime(regime)
    data = _ensure_loaded()

    cell = _cell(data, tier, style, regime)
    if not cell:
        # fall back to neutral within same tier+style
        cell = _cell(data, tier, style, "neutral")
    if not cell:
        cell = _cell(data, "major_alt", "scalp", "neutral")

    out: Dict[str, Any] = {}
    for key, baseline in _BASELINE_THRESHOLDS.items():
        value = cell.get(key, baseline)
        value = _coerce(key, value)
        value = _override_from_env(key, value, strategy_overrides)
        out[key] = value
    out = _apply_vol_state_factor(out, vol_state)  # AB-0026 D1
    return out


def resolve(
    symbol: str,
    style: str = "scalp",
    regime: str = "neutral",
    vol_state: Optional[str] = None,
    strategy_overrides: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Symbol-aware lookup — classifies tier via SSOT and resolves cell.

    Returns
    -------
    dict with *only* threshold keys (every key in ``_BASELINE_THRESHOLDS``),
    coerced to expected types. **No metadata mixed in** — callers may safely
    do ``func(**resolver.resolve(symbol))`` without polluting kwargs.
    Use :func:`resolve_meta` for the (tier, style, regime) triple.
    """
    from engine.observe.market_context.tier import classify_symbol_tier
    tier = classify_symbol_tier(symbol)
    return resolve_by_tier(
        tier, style, regime, vol_state=vol_state, strategy_overrides=strategy_overrides,
    )


def resolve_meta(
    symbol: str,
    style: str = "scalp",
    regime: str = "neutral",
) -> Dict[str, str]:
    """Companion to :func:`resolve` — returns the resolved dimension labels.

    Separate from ``resolve()`` so the threshold dict stays a clean
    numeric mapping (safe for ``**kwargs`` spread, ``dict.items()`` iter).
    """
    from engine.observe.market_context.tier import classify_symbol_tier
    safe_sym = str(symbol or "").upper()
    return {
        "symbol": safe_sym,
        "tier": classify_symbol_tier(safe_sym),
        "style": normalize_style(style),
        "regime": normalize_regime(regime),
    }


def list_cells() -> Sequence[Tuple[str, str, str]]:
    """Enumerate every (tier, style, regime) triple defined in the YAML."""
    data = _ensure_loaded()
    out = []
    for tier in TIERS:
        tier_block = data.get(tier) or {}
        for style in STYLES:
            style_block = tier_block.get(style) or {}
            for regime in REGIMES:
                if isinstance(style_block.get(regime), dict):
                    out.append((tier, style, regime))
    return tuple(out)


def validate_yaml_at_startup() -> Tuple[bool, str]:
    """IMP-075 (8차 검수 — 결함 8): YAML 구조 startup 검증.

    bot.py / main.py 부팅 시 호출해야 하는 헬스체크. YAML 파싱 실패 또는
    18셀 미만이면 silent degrade 가 일어나므로, 운영자에게 즉시 알림.

    Returns
    -------
    (ok, message)
        ok=True 면 모든 18셀 + 키 검증 통과.
        ok=False 면 message 에 결함 사유 (Telegram 알림 / 로그용).
    """
    data = _ensure_loaded(force=True)
    if not data:
        return False, "[threshold_resolver] YAML 로드 실패 또는 비어있음 — baseline fallback only"
    cells = list_cells()
    expected = len(TIERS) * len(STYLES) * len(REGIMES)
    if len(cells) < expected:
        missing = []
        for t in TIERS:
            for s in STYLES:
                for r in REGIMES:
                    if (t, s, r) not in cells:
                        missing.append(f"{t}.{s}.{r}")
        return False, f"[threshold_resolver] YAML 셀 {len(cells)}/{expected} 누락: {','.join(missing[:5])}"
    # 키 완전성 검증 (각 셀에 baseline 키 모두 있는지)
    incomplete = []
    for tier, style, regime in cells:
        cell = _cell(data, tier, style, regime)
        for key in _BASELINE_THRESHOLDS:
            if key not in cell:
                incomplete.append(f"{tier}.{style}.{regime}:{key}")
                if len(incomplete) >= 5:
                    break
        if len(incomplete) >= 5:
            break
    if incomplete:
        return False, f"[threshold_resolver] YAML 키 누락: {','.join(incomplete)}"
    return True, f"[threshold_resolver] OK — {len(cells)} cells × {len(_BASELINE_THRESHOLDS)} keys"


__all__ = (
    "TIERS", "STYLES", "REGIMES",
    "clear_cache",
    "list_cells",
    "normalize_tier", "normalize_style", "normalize_regime",
    "resolve",
    "resolve_by_tier",
    "resolve_meta",
    "validate_yaml_at_startup",
)
