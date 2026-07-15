"""Governance helpers for the active CRYPTO_PROJECT `.env` surface.

The active env file should hold only operator-owned knobs: entry plugin
inclusion, gates/risk rails, app/provider settings, and major fixed parameters.
Ad-hoc IMP feature toggles should move into system defaults or registries
instead of living permanently in `.env`.
"""
from __future__ import annotations

import ast
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from trade.strategy.registry import (
    _CRYPTO_ENTRY_PLUGIN_FLAGS,
    _CRYPTO_ENTRY_PLUGIN_SPECS,
)

_FALSE_TRUE_MODE_SUFFIXES = ("_ENABLED", "_MODE")

_APP_MARKERS = (
    "KEY",
    "SECRET",
    "TOKEN",
    "PASSWORD",
    "PASSPHRASE",
    "PRIVATE",
    "PROVIDER",
    "MODEL",
    "AINC",
    "LLM",
    "OLLAMA",
    "GEMINI",
    "NEWS",
    "FEED",
    "URL",
)

_GATE_MARKERS = (
    "GATE",
    "GUARD",
    "RISK",
    "STOP",
    "KILL",
    "BLOCK",
    "REDUCE",
    "DAMPER",
    "BREAKEVEN",
    "CORRELATION",
    "DISASTER",
    "ORPHAN",
    "RECONCILE",
    "ADOPTION",
    "LADDER",
    "EXIT",
    "TRAIL",
    "SLIPPAGE",
    "SIZING",
    "PORTFOLIO",
    "LOSS",
    "KELLY",
    "REANCHOR",
    "CONFLUENCE",
    "PULLBACK",
    "SCENARIO",
    "PERSONA",
    "FILTER",
    "PROMOTION",
    "SCHEDULER",
    "EVOLUTION",
    "D8_",
    "TB_",
    "VOL_OF_VOL",
)

_FIXED_MARKERS = (
    "MIN",
    "MAX",
    "PCT",
    "SEC",
    "TTL",
    "LIMIT",
    "WINDOW",
    "LOOKBACK",
    "BUFFER",
    "MULT",
    "RATIO",
    "THRESHOLD",
    "FLOOR",
    "CAP",
    "CONF",
    "SAMPLES",
    "TEMPERATURE",
    "RVOL",
    "HEAT",
    "LEVERAGE",
    "COUNT",
    "N_",
    "_N",
    "TOP",
    "WEIGHT",
    "SCORE",
    "SYMBOLS",
    "TIER",
    "MODE",
)

_FIXED_RUNTIME_KEYS = {
    "CRYPTO_BROKER",
    "CRYPTO_MAX_PORTFOLIO_HEAT",
    "CRYPTO_PRICE_AUTHORITY",
    "CRYPTO_TRADING_MODE",
    "CRYPTO_UNIVERSE_TIER",
    "CRYPTO_MTF_ALLOWED_SYMBOLS",
}

_ENGINE_EXTRA_KEYS = {
    "CRYPTO_AI_NATIVE_ENABLED",
    "CRYPTO_BASIS_WIRING_ENABLED",
    "CRYPTO_FUNDING_EXTREME_DYNAMIC_ENABLED",
    "CRYPTO_LIMIT_ORDER_ENABLED",
    "CRYPTO_MICROSTRUCTURE_ENABLED",
    "CRYPTO_PAPER_RESTING_SIM_ENABLED",
    "CRYPTO_PENDING_MAKER_LIFECYCLE_ENABLED",
    "CRYPTO_MULTI_TF_ENABLED",
    "CRYPTO_PERSONA_ROUTER_ENABLED",
    "CRYPTO_REGIME_SWITCHING_ENABLED",
    "CRYPTO_RS_ENABLED",
    "CRYPTO_RVOL_TOD_ENABLED",
    "CRYPTO_SEQ_ENABLED",
    "CRYPTO_SESSION_DYNAMIC_ENABLED",
    "CRYPTO_VOL_STATE_ENABLED",
    "CRYPTO_VWAP_SCORE_ENABLED",
    "CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED",
    "CRYPTO_WS_SCALP_ENABLED",
    "CRYPTO_USER_STREAM_ENABLED",
    # TRADING_STRATEGY_SYSTEM_DESIGN 아키타입 진입 빌더 inclusion 토글(scenario-generator 무기 on/off,
    # engine-inclusion 성격 — no_target_zone 우회 아키타입). default OFF→오프라인검증+2-lens→페이퍼 ON.
    "CRYPTO_ARCHETYPE_BREAKOUT_ENABLED",
    "CRYPTO_ARCHETYPE_CONTINUATION_ENABLED",
    "CRYPTO_ARCHETYPE_IMPULSE_ENABLED",
    "CRYPTO_ARCHETYPE_VPVR_ENABLED",
    # §10 impulse 숏 페이퍼 학습 토글 — continuation/vpvr 숏과 동일 규율(페이퍼는 잠금 이유 없음, 실측이 곧 입증).
    "CRYPTO_IMPULSE_SHORT_ENABLED",
    # §8 leg2(2차 진입) 셋업 재판정 게이트 — scale_in add 前 셋업 유효성(MSS+close_accept[+vol]) 재확인 토글.
    "CRYPTO_LEG2_SETUP_VALIDITY_ENABLED",
    # §8 leg2 vol-expansion 항 배수(셋업 재판정의 vol 부분 — session-avg volume × mult, prior 1.5).
    "CRYPTO_LEG2_VOL_EXPAND_MULT",
    # §8 Path B ladder resting leg2 셋업 재판정 cancel 트리거(binance_virtual + paper resting 공용) on/off.
    "CRYPTO_LEG2_RESTING_SETUP_VALIDITY_ENABLED",
}

_APP_EXTRA_KEYS = {
    "CRYPTO_AINC_ASYNC_LLM_ENABLED",
    "CRYPTO_LLM_ENTRY_PC_ENABLED",
}

_SYSTEM_DEFAULT_OBSERVE_KEYS = {
    "CRYPTO_PULLBACK_QUEUE_ENABLED",
    "CRYPTO_SCENARIO_COORD_OBSERVE",
    "CRYPTO_SCENARIO_PROB_OBSERVE_ENABLED",
}

_DEFAULT_ON_ENV_REMOVAL_KEYS = {
    "CRYPTO_LLM_ENTRY_PC_ENABLED",
    "CRYPTO_LLM_EXIT_SANITY_ENABLED",
}

_DATA_GATED_ENV_KEYS: set[str] = set()

DEFAULT_ENTRY_PLUGIN_ENV_VALUES = {
    # C-5: folklore(default_enabled=False) = "0", 나머지 "1" (런타임 default 와 정합 — 리포트 거짓 방지).
    spec.flag: ("1" if spec.default_enabled else "0")
    for spec in _CRYPTO_ENTRY_PLUGIN_SPECS
}
DEFAULT_OPTIONAL_ENGINE_ENV_VALUES = DEFAULT_ENTRY_PLUGIN_ENV_VALUES

DEFAULT_SYSTEM_ENV_VALUES = {
    **DEFAULT_ENTRY_PLUGIN_ENV_VALUES,
    "CRYPTO_AINC_ASYNC_LLM_ENABLED": "1",
    "CRYPTO_AINC_NEWS_CONTEXT_ENABLED": "1",
    "CRYPTO_AINC_POSITION_MGR_HOOK": "1",
    "CRYPTO_AI_NATIVE_ENABLED": "1",
    "CRYPTO_BG_RECONCILE_ENABLED": "1",
    "CRYPTO_BREAKDOWN_ORDERLY_GATE_MODE": "enforce",
    "CRYPTO_BREAKEVEN_FEE_AWARE_ENABLED": "1",
    "CRYPTO_BREAKEVEN_R_ENABLED": "1",
    # CRYPTO_CONFLUENCE_BOOST_ENABLED 은퇴 — E6(2026-07-12) 11-factor 곱 폐기로 confluence_boost 모듈 삭제.
    "CRYPTO_DRAWDOWN_DAMPER_ENABLED": "1",
    "CRYPTO_DYNAMIC_SLIPPAGE_ENABLED": "1",
    "CRYPTO_DYNAMIC_TP2_REANCHOR_ENABLED": "1",
    "CRYPTO_D8_DYNAMIC_LIMITS_ENABLED": "1",
    "CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_BUFFER_BPS": "50",
    "CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED": "1",
    "CRYPTO_EXIT_VOL_CHANDELIER_ENABLED": "1",  # 2026-07-02 2차 전환(R9 보류 해제)
    "CRYPTO_EXIT_VOL_MAXHOLD_ENABLED": "1",  # 2026-07-02 default ON (downside-only 단축=보수화)
    "CRYPTO_EXIT_VOL_PARTIAL_ENABLED": "1",  # 2026-07-02 2차 전환(R9 보류 해제)
    "CRYPTO_FUNDING_EXTREME_DYNAMIC_ENABLED": "1",
    # CRYPTO_GRADE_SIZING_ENABLED 은퇴 — E8-a(2026-07-12) grade tier 사이징 폐기(E5 비단조·A+≈C WR)로
    # grade_sizing 모듈 삭제. live=단일 Kelly(E6), 백테=classify_grade 라벨만, scout 캡=executor 상수 0.25.
    "CRYPTO_LADDER_ENTRY_ENABLED": "1",
    "CRYPTO_NEWS_FEED_ENABLED": "1",
    "CRYPTO_ORPHAN_AUTO_CLOSE": "1",
    "CRYPTO_PERSONA_MTF_BLEND_ENABLED": "1",
    "CRYPTO_PERSONA_PRESERVE_SWING_ENABLED": "1",
    "CRYPTO_PERSONA_ROUTER_ENABLED": "1",
    "CRYPTO_PROMOTION_REQUIRE_TREND_FLIP": "1",
    "CRYPTO_REGIME_ENGINE_GATE_ENABLED": "1",
    "CRYPTO_REVERSE_EXIT_ENABLED": "1",
    "CRYPTO_RS_ENABLED": "1",
    "CRYPTO_SESSION_DYNAMIC_ENABLED": "1",
    "CRYPTO_TB_FILL_GRACE_ENABLED": "1",
    "CRYPTO_TB_PER_ENGINE_ENABLED": "1",
    "CRYPTO_TRAIL_DYNAMIC_MULT_ENABLED": "1",
    "CRYPTO_USER_STREAM_ENABLED": "1",
    "CRYPTO_VOL_OF_VOL_FREEZE_ENABLED": "1",
    "CRYPTO_VOL_STATE_ENABLED": "1",
    "CRYPTO_VOL_TARGET_SIZING_ENABLED": "1",
    "CRYPTO_WEAPON_WEIGHTS_LEARNED_ENABLED": "1",
    "CRYPTO_WS_SCALP_ENABLED": "1",
    "CRYPTO_MAX_LOSS_R_CAP": "2.5",
}


@dataclass(frozen=True)
class EnvKeyClassification:
    key: str
    category: str
    reason: str


@dataclass(frozen=True)
class EnvKeyUsage:
    key: str
    path: str
    line: int
    reader: str
    default: Optional[str] = None


@dataclass(frozen=True)
class EnvSurfaceEntry:
    key: str
    category: str
    reason: str
    stage: str
    surface_kind: str
    bucket: str
    action: str
    in_env: bool
    env_state: str
    default_state: str
    usage_count: int
    files: tuple[str, ...]


_TRUE_VALUES = {"1", "true", "yes", "on"}
_FALSE_VALUES = {"0", "false", "no", "off", ""}


def load_env_key_values(env_path: Path) -> Dict[str, str]:
    key_values: Dict[str, str] = {}
    try:
        with open(env_path, encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key_values[key.strip()] = value.split("#", 1)[0].strip()
    except OSError:
        return {}
    return key_values


def load_crypto_env(env_path: Path) -> Dict[str, str]:
    """Parse a simple KEY=VALUE env file through the governance SSOT."""
    return load_env_key_values(env_path)


def crypto_env_flag(env: dict, name: str, default: bool = False) -> bool:
    """Resolve a crypto boolean flag with runtime env overriding file values."""
    raw = os.environ.get(name, env.get(name))
    if raw is None:
        return default
    value = str(raw).strip().lower()
    if value in _TRUE_VALUES:
        return True
    if value in _FALSE_VALUES:
        return False
    return default


def _constant_text(node: ast.AST) -> Optional[str]:
    if isinstance(node, ast.Constant):
        return str(node.value)
    return None


def _call_reader_name(func: ast.AST) -> str:
    if isinstance(func, ast.Attribute):
        base = _call_reader_name(func.value)
        return f"{base}.{func.attr}" if base else func.attr
    if isinstance(func, ast.Name):
        return func.id
    return ""


def collect_crypto_env_usages_from_text(text: str, path: str = "<string>") -> List[EnvKeyUsage]:
    """Return literal `CRYPTO_*` env reads from Python source text."""
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    usages: List[EnvKeyUsage] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not node.args:
            continue
        key = _constant_text(node.args[0])
        if not key or not key.startswith("CRYPTO_"):
            continue
        reader = _call_reader_name(node.func)
        if not (
            reader.endswith("getenv")
            or reader.endswith("environ.get")
            or reader in {"_env_flag", "_env_bool", "_env_int", "_env_float", "_truthy_env", "_flag_on"}
        ):
            continue
        default: Optional[str] = None
        if len(node.args) >= 2:
            default = _constant_text(node.args[1])
        for keyword in node.keywords:
            if keyword.arg == "default":
                default = _constant_text(keyword.value)
                break
        usages.append(
            EnvKeyUsage(
                key=key,
                path=path,
                line=getattr(node, "lineno", 0),
                reader=reader,
                default=default,
            )
        )
    usages.sort(key=lambda item: (item.key, item.path, item.line, item.reader))
    return usages


def collect_crypto_env_usages(paths: Iterable[Path]) -> List[EnvKeyUsage]:
    usages: List[EnvKeyUsage] = []
    for path in paths:
        if path.is_dir():
            candidates = sorted(path.rglob("*.py"))
        else:
            candidates = [path]
        for candidate in candidates:
            try:
                text = candidate.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            usages.extend(collect_crypto_env_usages_from_text(text, str(candidate)))
    usages.extend(
        EnvKeyUsage(
            key=spec.flag,
            path="trade/strategy/registry.py",
            line=0,
            reader="EntryPluginSpec",
            default=("1" if spec.default_enabled else "0"),   # C-5: folklore=default-OFF
        )
        for spec in _CRYPTO_ENTRY_PLUGIN_SPECS
    )
    usages.extend(
        [
            EnvKeyUsage(
                key="CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_ENABLED",
                path="trade/execute/binance_virtual.py",
                line=0,
                reader="os.getenv_constant",
                default="1",
            ),
            EnvKeyUsage(
                key="CRYPTO_EXCHANGE_NATIVE_DISASTER_STOP_BUFFER_BPS",
                path="trade/execute/binance_virtual.py",
                line=0,
                reader="os.getenv_constant",
                default="50",
            ),
        ]
    )
    return sorted(usages, key=lambda item: (item.key, item.path, item.line, item.reader))


def _value_state(value: Optional[str]) -> str:
    if value is None:
        return "missing"
    raw = str(value).strip().lower()
    if raw in _TRUE_VALUES:
        return "true"
    if raw in _FALSE_VALUES:
        return "false"
    return "custom"


def _default_state(usages: List[EnvKeyUsage]) -> str:
    states = {_value_state(usage.default) for usage in usages if usage.default is not None}
    if not states:
        return "missing"
    if len(states) == 1:
        return next(iter(states))
    return "mixed"


def _surface_bucket_and_action(
    key: str,
    cls: EnvKeyClassification,
    *,
    in_env: bool,
    env_state: str,
    default_state: str,
    usage_count: int,
) -> tuple[str, str]:
    if cls.category == "disallowed":
        return "removal_candidate", cls.reason
    if key in _DATA_GATED_ENV_KEYS:
        return "review_required", "data_gated_activation_not_auto_removed"
    if key in _SYSTEM_DEFAULT_OBSERVE_KEYS:
        return "system_default", "remove_env_surface_use_code_default"
    if key in _DEFAULT_ON_ENV_REMOVAL_KEYS and env_state == "false" and default_state == "true":
        return "system_default", "remove_false_env_to_use_code_default_on"
    if in_env and usage_count == 0:
        return "removal_candidate", "active_env_key_has_no_literal_runtime_consumer"
    if in_env and env_state == "false" and cls.category in {"app", "entry_plugin", "engine", "gate"}:
        return "review_required", "false_env_blocks_feature_or_policy"
    if in_env:
        return "operator_knob", "allowed_explicit_operator_surface"
    if default_state == "false" and cls.category in {"app", "entry_plugin", "engine", "gate"}:
        return "review_required", "code_default_off_candidate"
    return "system_default", "not_in_env_uses_code_default"


def _surface_kind(bucket: str, *, in_env: bool) -> str:
    if bucket == "removal_candidate":
        return "removal_candidate"
    if bucket == "system_default":
        return "system_default"
    if in_env:
        return "operator_knob"
    return "system_default"


def _env_key_stage(key: str, cls: EnvKeyClassification) -> str:
    if cls.category == "app":
        if "ENTRY" in key or "AINC" in key or "LLM" in key:
            return "entry_plan_builder"
        return "market_context"
    if cls.category == "entry_plugin" or key in _ENGINE_EXTRA_KEYS:
        return "signal_functions"
    if "SCENARIO" in key:
        return "scenario_generator"
    if "GRADE" in key or "PERSONA" in key or "CONFLUENCE" in key or "ENTRY" in key:
        return "entry_engine"
    if cls.category == "fixed":
        if key in {"CRYPTO_BROKER", "CRYPTO_PRICE_AUTHORITY"}:
            return "order_executor"
        if key in {"CRYPTO_TRADING_MODE", "CRYPTO_UNIVERSE_TIER", "CRYPTO_MTF_ALLOWED_SYMBOLS"}:
            return "market_context"
        return "risk_router"
    if cls.category == "gate":
        if any(marker in key for marker in ("EXIT", "TRAIL", "REANCHOR", "TB_", "BREAKEVEN")):
            return "order_executor"
        if any(marker in key for marker in ("RISK", "STOP", "KILL", "REDUCE", "DAMPER", "SIZING", "PORTFOLIO", "LOSS", "KELLY")):
            return "risk_router"
        if "PULLBACK" in key:
            return "entry_plan_builder"
        return "entry_engine"
    return "unknown"


def build_env_surface_report(env: Dict[str, str], usages: Iterable[EnvKeyUsage]) -> List[EnvSurfaceEntry]:
    usage_by_key: Dict[str, List[EnvKeyUsage]] = {}
    for usage in usages:
        usage_by_key.setdefault(usage.key, []).append(usage)
    keys = sorted(set(env) | set(usage_by_key))
    report: List[EnvSurfaceEntry] = []
    for key in keys:
        value = env.get(key)
        cls = classify_crypto_env_key(key, value or "")
        if cls.category == "non_crypto":
            continue
        key_usages = usage_by_key.get(key, [])
        env_state = _value_state(value) if key in env else "missing"
        default_state = _default_state(key_usages)
        bucket, action = _surface_bucket_and_action(
            key,
            cls,
            in_env=key in env,
            env_state=env_state,
            default_state=default_state,
            usage_count=len(key_usages),
        )
        report.append(
            EnvSurfaceEntry(
                key=key,
                category=cls.category,
                reason=cls.reason,
                stage=_env_key_stage(key, cls),
                surface_kind=_surface_kind(bucket, in_env=key in env),
                bucket=bucket,
                action=action,
                in_env=key in env,
                env_state=env_state,
                default_state=default_state,
                usage_count=len(key_usages),
                files=tuple(sorted({usage.path for usage in key_usages})),
            )
        )
    return report


def _has_marker(key: str, markers: tuple[str, ...]) -> bool:
    return any(marker in key for marker in markers)


def _is_entry_plugin_key(key: str) -> bool:
    return key in {flag for flag, _class_name in _CRYPTO_ENTRY_PLUGIN_FLAGS}


def _is_scalar_fixed_value(value: str) -> bool:
    raw = str(value or "").strip()
    if not raw:
        return False
    if "," in raw:
        return True
    try:
        float(raw)
        return True
    except ValueError:
        return False


def classify_crypto_env_key(key: str, value: str = "") -> EnvKeyClassification:
    if not key.startswith("CRYPTO_"):
        return EnvKeyClassification(key, "non_crypto", "outside_crypto_governance")
    if key in _SYSTEM_DEFAULT_OBSERVE_KEYS:
        return EnvKeyClassification(key, "disallowed", "system_default_observe_not_env_surface")
    if key in _FIXED_RUNTIME_KEYS:
        return EnvKeyClassification(key, "fixed", "runtime_boundary")
    if _is_entry_plugin_key(key) or key in _ENGINE_EXTRA_KEYS:
        return EnvKeyClassification(key, "entry_plugin", "entry_signal_plugin_inclusion")
    if key in _APP_EXTRA_KEYS:
        return EnvKeyClassification(key, "app", "app_integration_control")
    if _has_marker(key, _APP_MARKERS):
        return EnvKeyClassification(key, "app", "app_provider_or_secret_config")
    if _has_marker(key, _GATE_MARKERS):
        return EnvKeyClassification(key, "gate", "gate_or_risk_policy")
    if key.endswith(_FALSE_TRUE_MODE_SUFFIXES):
        return EnvKeyClassification(key, "disallowed", "ad_hoc_toggle_not_engine_or_gate")
    if _has_marker(key, _FIXED_MARKERS) and _is_scalar_fixed_value(value):
        return EnvKeyClassification(key, "fixed", "major_fixed_parameter")
    return EnvKeyClassification(key, "disallowed", "not_in_allowed_env_surface")


def find_disallowed_crypto_env_keys(env: Dict[str, str]) -> List[str]:
    return [
        key
        for key, value in sorted(env.items())
        if classify_crypto_env_key(key, value).category == "disallowed"
    ]


def classify_env(env: Dict[str, str]) -> Dict[str, List[str]]:
    categories: Dict[str, List[str]] = {}
    for key, value in sorted(env.items()):
        cls = classify_crypto_env_key(key, value)
        categories.setdefault(cls.category, []).append(key)
    return categories
