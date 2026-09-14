"""Execution fee SSOT (I-4a) — one resolved rate for both fee sinks (dualization lock)."""

from __future__ import annotations

import pytest

from auto_trade.app.fees import (
    DEFAULT_LATENCY_ADVERSE_MOVE_BPS,
    DEFAULT_MAKER_FEE_RATE,
    DEFAULT_TAKER_FEE_RATE,
    build_fee_injected_stores,
    resolve_maker_fee,
    resolve_round_trip_cost_fraction,
    resolve_taker_fee,
)
from auto_trade.storage.config import (
    EXECUTION_LATENCY_ADVERSE_MOVE_BPS_KEY,
    EXECUTION_MAKER_FEE_KEY,
    EXECUTION_TAKER_FEE_KEY,
    RuntimeConfig,
    RuntimeMode,
)
from auto_trade.storage.effect_store import SqliteEffectStore
from auto_trade.structure.config import LevelConfig
from auto_trade.position.payoff import PayoffConfig
from auto_trade.risk.models import RiskLimits
from auto_trade.setup.geometry_primitives.ladder import LadderConfig
from auto_trade.setup.geometry_primitives.structural_target import (
    DEFAULT_STRUCTURAL_TARGET_POLICY,
)
from auto_trade.strategies.models import Side


def _config(tuning=None):
    return RuntimeConfig(mode=RuntimeMode.SHADOW, numeric_tuning=tuning or {})


def test_resolvers_return_defaults_when_unset() -> None:
    config = _config()
    assert resolve_taker_fee(config) == DEFAULT_TAKER_FEE_RATE
    assert resolve_maker_fee(config) == DEFAULT_MAKER_FEE_RATE


def test_defaults_are_the_published_binance_schedule() -> None:
    """FEE-1: 요율은 취향이 아니라 거래소 고시값이다 (Binance USDⓈ-M Regular User).

    taker 0.05% / maker 0.02% — support 360033544231. 2026-07-26 이전 taker 기본값 0.04% 는
    실제보다 25% 싸게 체결을 계산했고, 그 낙관은 아래 모든 비용 하한으로 전파됐다.
    BNB 할인(0.045%)은 반영하지 않는다(계정 상태 의존 — 보수적인 쪽).
    """
    assert DEFAULT_TAKER_FEE_RATE == 0.0005
    assert DEFAULT_MAKER_FEE_RATE == 0.0002


def test_the_published_taker_rate_propagates_to_every_round_trip_consumer() -> None:
    """요율 하나가 왕복 기본값 세 곳과 유도 하한 두 곳을 동시에 움직여야 한다(값 이중화 금지).

    사다리는 S03 교정 3차(Codex R3 C)에서 이 목록에서 빠졌다 — rung 실익은 04 의 수수료 배수가
    아니라 06 ADD 레인이 판정하므로 ``LadderConfig`` 는 요율을 아예 들고 있지 않다.
    """
    round_trip = DEFAULT_TAKER_FEE_RATE * 2
    assert round_trip == pytest.approx(0.0010)

    # 왕복 수수료를 기본값으로 들고 있는 소비자 전수.
    assert RiskLimits().round_trip_fee_fraction == pytest.approx(round_trip)
    assert PayoffConfig().round_trip_fee_fraction == pytest.approx(round_trip)
    assert LevelConfig().min_structure_separation_fraction == pytest.approx(round_trip)
    assert not hasattr(LadderConfig(), "round_trip_fee_fraction")

    # 유도 하한 2곳의 실수치 잠금. 목표 하한은 S03 교정 2차에서 **손익분기**(왕복 집행 비용을
    # 정확히 갚는 방향별 수익률)로 바뀌었다 — 임의 배수(fee/0.33 = 0.3030%)는 목표 경로에서
    # 삭제됐다. 스톱 노이즈 바닥은 그대로 0.3030%(지연 미주입 기준)라 두 하한은 이제 다른 값이다.
    assert DEFAULT_STRUCTURAL_TARGET_POLICY.min_target_reward_fraction_for(
        Side.LONG
    ) == pytest.approx(0.00120072, abs=1e-8)
    assert DEFAULT_STRUCTURAL_TARGET_POLICY.min_target_reward_fraction_for(
        Side.SHORT
    ) == pytest.approx(0.00119928, abs=1e-8)
    payoff = PayoffConfig()
    assert payoff.round_trip_cost() * payoff.min_stop_fee_mult == pytest.approx(
        0.003030, abs=1e-6
    )


def test_round_trip_cost_adds_latency_to_both_legs() -> None:
    """비용 = 수수료 + 2 x 지연(bps). 지연은 진입·청산 양쪽 체결가에 붙는다(shadow fill)."""
    config = _config()
    fee = DEFAULT_TAKER_FEE_RATE * 2
    cost = resolve_round_trip_cost_fraction(config, round_trip_fee_fraction=fee)

    assert DEFAULT_LATENCY_ADVERSE_MOVE_BPS == 1.0
    assert cost == pytest.approx(fee + 2 * 0.0001)
    assert cost > fee


def test_round_trip_cost_follows_the_latency_dial() -> None:
    config = _config({EXECUTION_LATENCY_ADVERSE_MOVE_BPS_KEY: 3.0})
    cost = resolve_round_trip_cost_fraction(config, round_trip_fee_fraction=0.0010)
    assert cost == pytest.approx(0.0010 + 2 * 0.0003)
    # 등록 bounds 가 0 을 거부하므로(``lower < value``) 비용은 언제나 수수료보다 **크다** —
    # 지연 항이 0 으로 접혀 하한이 조용히 수수료로 돌아가는 경로가 config 단계에서 막혀 있다.
    with pytest.raises(ValueError, match="registered bounds"):
        _config({EXECUTION_LATENCY_ADVERSE_MOVE_BPS_KEY: 0.0})


def test_round_trip_cost_rejects_a_malformed_fee() -> None:
    for bad in (float("nan"), -0.001, 1.0):
        with pytest.raises(ValueError, match="round_trip_fee_fraction"):
            resolve_round_trip_cost_fraction(_config(), round_trip_fee_fraction=bad)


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
