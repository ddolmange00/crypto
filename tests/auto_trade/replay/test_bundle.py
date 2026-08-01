"""StrategyBundle 계약 잠금 — 전략·시나리오·관리매뉴얼 한 세트 (백테스터 실행 단위)."""
from __future__ import annotations

import pytest

from auto_trade.manage.playbook import ManagementPlaybook
from auto_trade.replay.bundle import StrategyBundle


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
