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

Tier lookup uses :func:`engine.signal.tier_classifier.classify_symbol_tier`
(SSOT) — adding a new symbol there propagates here automatically.
"""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Dict, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

# ── allowed dimensions ────────────────────────────────────────────────
TIERS = ("btc", "major_alt", "small_alt")
STYLES = ("scalp", "swing")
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
}

# ── module state ──────────────────────────────────────────────────────
_LOCK = threading.RLock()
_CACHE: Optional[Dict[str, Any]] = None        # parsed YAML
_CACHE_MTIME: Optional[float] = None
_DEFAULT_PATH = Path(__file__).resolve().parents[2] / "config" / "profiles" / "tier_thresholds.yaml"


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


def _override_from_env(key: str, current: Any) -> Any:
    """Per-key override 레이어. 우선순위: env > 학습(engine_params.json) > current(YAML/baseline).

    - env ``CRYPTO_TH__<KEY>`` (grid·수동, 최우선)
    - **R10-4 학습 파라미터** (`engine_params_store`, Loop B holdout 채택값) — env 없을 때만 (live 소비)
    """
    env_name = f"CRYPTO_TH__{key.upper()}"
    raw = os.getenv(env_name)
    if raw is not None and raw.strip() != "":
        return _coerce(key, raw)
    # R10-4: 학습된 threshold (engine_params.json) — env 없을 때만. 비활성/미존재 시 None.
    from engine.signal.engine_params_store import get_override
    learned = get_override(key)
    if learned is not None:
        return learned
    return current


# ── public API ────────────────────────────────────────────────────────

def normalize_tier(raw: str) -> str:
    raw = (raw or "").strip().lower()
    return raw if raw in TIERS else "major_alt"


def normalize_style(raw: str) -> str:
    raw = (raw or "").strip().lower()
    return raw if raw in STYLES else "scalp"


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


def _cell(data: Dict[str, Any], tier: str, style: str, regime: str) -> Dict[str, Any]:
    """Walk tier→style→regime with safe fallbacks."""
    tier_block = data.get(tier) or {}
    style_block = tier_block.get(style) or {}
    cell = style_block.get(regime) or {}
    return cell if isinstance(cell, dict) else {}


def resolve_by_tier(
    tier: str,
    style: str = "scalp",
    regime: str = "neutral",
) -> Dict[str, Any]:
    """Return the full threshold dict for a *tier* (without symbol lookup)."""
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
        value = _override_from_env(key, value)
        out[key] = value
    return out


def resolve(
    symbol: str,
    style: str = "scalp",
    regime: str = "neutral",
) -> Dict[str, Any]:
    """Symbol-aware lookup — classifies tier via SSOT and resolves cell.

    Returns
    -------
    dict with *only* threshold keys (every key in ``_BASELINE_THRESHOLDS``),
    coerced to expected types. **No metadata mixed in** — callers may safely
    do ``func(**resolver.resolve(symbol))`` without polluting kwargs.
    Use :func:`resolve_meta` for the (tier, style, regime) triple.
    """
    from engine.signal.tier_classifier import classify_symbol_tier
    tier = classify_symbol_tier(symbol)
    return resolve_by_tier(tier, style, regime)


def resolve_meta(
    symbol: str,
    style: str = "scalp",
    regime: str = "neutral",
) -> Dict[str, str]:
    """Companion to :func:`resolve` — returns the resolved dimension labels.

    Separate from ``resolve()`` so the threshold dict stays a clean
    numeric mapping (safe for ``**kwargs`` spread, ``dict.items()`` iter).
    """
    from engine.signal.tier_classifier import classify_symbol_tier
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
