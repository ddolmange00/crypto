"""Execution fee SSOT (I-4a) — one resolved rate for both fee sinks (dualization lock)."""

from __future__ import annotations

import pytest

from auto_trade.app.fees import (
    DEFAULT_MAKER_FEE_RATE,
    DEFAULT_TAKER_FEE_RATE,
    build_fee_injected_stores,
    resolve_maker_fee,
    resolve_taker_fee,
)
from auto_trade.infra.config import (
    EXECUTION_MAKER_FEE_KEY,
    EXECUTION_TAKER_FEE_KEY,
    RuntimeConfig,
    RuntimeMode,
)
from auto_trade.infra.effect_store import SqliteEffectStore


def _config(tuning=None):
    return RuntimeConfig(mode=RuntimeMode.SHADOW, numeric_tuning=tuning or {})


def test_resolvers_return_defaults_when_unset() -> None:
    config = _config()
    assert resolve_taker_fee(config) == DEFAULT_TAKER_FEE_RATE
    assert resolve_maker_fee(config) == DEFAULT_MAKER_FEE_RATE


def test_resolvers_honor_registered_overrides() -> None:
    config = _config(
        {EXECUTION_TAKER_FEE_KEY: 0.0006, EXECUTION_MAKER_FEE_KEY: 0.0003}
    )
    assert resolve_taker_fee(config) == pytest.approx(0.0006)
    assert resolve_maker_fee(config) == pytest.approx(0.0003)


def test_out_of_bounds_fee_is_rejected_by_config() -> None:
    with pytest.raises(ValueError, match="registered bounds"):
        _config({EXECUTION_TAKER_FEE_KEY: 0.02})  # above the 1% sanity ceiling


def test_taker_default_locks_effect_store_fallback_default(tmp_path) -> None:
    # The two independent fee fallbacks (the fee SSOT default and the SqliteEffectStore
    # constructor default) must agree, or a fill priced by the resolver and a feeless
    # event's ledger fallback would diverge — the latent dualization this SSOT closes.
    store = SqliteEffectStore(tmp_path / "fees.sqlite3")
    assert store.shadow_fee_rate == pytest.approx(DEFAULT_TAKER_FEE_RATE)


def test_both_sinks_consume_the_same_resolved_value(tmp_path) -> None:
    # I-4b resolves once and injects into both sinks; here we prove the resolved value flows
    # unchanged into the shadow ledger and is a valid taker rate for the entry pipeline range.
    config = _config({EXECUTION_TAKER_FEE_KEY: 0.0006})
    resolved = resolve_taker_fee(config)

    store = SqliteEffectStore(tmp_path / "fees2.sqlite3", shadow_fee_rate=resolved)
    assert store.shadow_fee_rate == pytest.approx(resolved)
    # EntryExecutionPipeline validates taker_fee_rate in [0, 1); the resolved value must pass.
    assert 0 <= resolved < 1


def test_co_injection_helper_feeds_both_sinks_from_one_resolve(tmp_path) -> None:
    # A runtime override (0.0006) must reach BOTH sinks from a single resolve: the shadow
    # ledger's shadow_fee_rate and the taker rate the assembly injects into the entry pipeline.
    config = _config({EXECUTION_TAKER_FEE_KEY: 0.0006, EXECUTION_MAKER_FEE_KEY: 0.0003})
    bundle = build_fee_injected_stores(config, tmp_path / "coinj.sqlite3")

    resolved_taker = resolve_taker_fee(config)
    assert bundle.taker_fee_rate == pytest.approx(resolved_taker)
    assert bundle.effect_store.shadow_fee_rate == pytest.approx(resolved_taker)
    assert bundle.maker_fee_rate == pytest.approx(resolve_maker_fee(config))
    # The co-injected taker rate is a valid EntryExecutionPipeline injection ([0, 1)).
    assert 0 <= bundle.taker_fee_rate < 1


def test_co_injection_helper_rejects_separate_shadow_fee(tmp_path) -> None:
    # shadow_fee_rate is owned by the co-injection; passing it separately would re-open the
    # dualization the helper closes, so it is refused.
    with pytest.raises(ValueError, match="co-injected"):
        build_fee_injected_stores(_config(), tmp_path / "x.sqlite3", shadow_fee_rate=0.0006)
