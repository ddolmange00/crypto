"""StrategyBundle 계약 잠금 — 전략·시나리오·관리매뉴얼 한 세트 (백테스터 실행 단위)."""
from __future__ import annotations

import pytest

from auto_trade.position.playbook import ManagementPlaybook
from auto_trade.research.replay.bundle import StrategyBundle
from auto_trade.strategies.spec import StrategyState


def test_bundle_identity_binds_all_three_elements() -> None:
    base = StrategyBundle(
        bundle_id="b1",
        strategy_id="A_pullback_swing",
        playbook=ManagementPlaybook.hold_to_scenario(),
        parameter_overrides={"trend_slow_ema": 50},
    )
    same = StrategyBundle(
        bundle_id="b1",
        strategy_id="A_pullback_swing",
        playbook=ManagementPlaybook.hold_to_scenario(),
        parameter_overrides={"trend_slow_ema": 50.0},
    )
    assert base.digest == same.digest
    other_playbook = StrategyBundle(
        bundle_id="b1",
        strategy_id="A_pullback_swing",
        playbook=ManagementPlaybook(playbook_id="v2"),
        parameter_overrides={"trend_slow_ema": 50},
    )
    assert base.digest != other_playbook.digest  # 매뉴얼이 바뀌면 번들이 다른 실험이다


def test_bundle_rejects_non_finite_overrides_and_blank_ids() -> None:
    with pytest.raises(ValueError, match="finite"):
        StrategyBundle(
            bundle_id="b1", strategy_id="s",
            playbook=ManagementPlaybook.hold_to_scenario(),
            parameter_overrides={"x": float("nan")},
        )
    with pytest.raises(ValueError, match="strategy_id"):
        StrategyBundle(bundle_id="b1", strategy_id="  ", playbook=ManagementPlaybook.hold_to_scenario())


def test_forced_state_is_part_of_the_bundle_identity() -> None:
    """강제 상태가 다르면 **다른 실험**이다 — 같은 run_id 아래 두 성적이 섞이면 안 된다."""
    def _make(force_state):
        return StrategyBundle(
            bundle_id="b1",
            strategy_id="A_pullback_swing",
            playbook=ManagementPlaybook.hold_to_scenario(),
            force_state=force_state,
        )

    plain = _make(None)
    forced = _make(StrategyState.ACTIVE)
    assert plain.force_state is None
    assert forced.force_state is StrategyState.ACTIVE
    assert plain.digest != forced.digest
    assert forced.digest == _make(StrategyState.ACTIVE).digest
    assert forced.digest != _make(StrategyState.PASSIVE_OBSERVE).digest


def test_forced_state_must_be_a_roster_state() -> None:
    """문자열·불리언이 상태로 둔갑하면 조립이 그것을 SPEC 에 얹으려다 늦게 죽는다."""
    for bad in ("active", 1, True):
        with pytest.raises(ValueError, match="force_state"):
            StrategyBundle(
                bundle_id="b1",
                strategy_id="A_pullback_swing",
                playbook=ManagementPlaybook.hold_to_scenario(),
                force_state=bad,
            )

