"""신호 기반 청산 스키마 — TP 제거 + ExitPolicy (대표님 2026-07-22, S1).

시나리오가 TP 가격을 **강제로** 들고 있어야 했던 제약을 풀고(=돌파 단타가 억지 TP 를 짓지 않게),
"이 셋업의 청산 신호가 무엇인가"를 선언하는 ExitPolicy 를 담을 수 있게 한다.
"""

from __future__ import annotations

import pytest

from auto_trade.setup.models import (
    ExitPolicy,
    ExitStyle,
    PayoffPlan,
    PriceBand,
    TargetSpec,
    ThesisKind,
    determine_exit_style,
)


@pytest.mark.parametrize(
    "htf_trend_aligned, volatility_shock, expected",
    [
        (True, False, ExitStyle.SWING),   # HTF trend backs the entry, calm -> ride it (SWING)
        (True, True, ExitStyle.SCALP),    # trend but vol-shocked -> take it fast
        (False, False, ExitStyle.SCALP),  # burst without trend backing -> SCALP
        (False, True, ExitStyle.SCALP),
    ],
)
def test_determine_exit_style_is_context_not_strategy_fixed(
    htf_trend_aligned, volatility_shock, expected
) -> None:
    # S5: the SAME strategy is SWING or SCALP depending on the entry context (대표님 §2), not a
    # per-strategy constant — SWING only when a HTF trend backs the side AND volatility is calm.
    assert (
        determine_exit_style(
            htf_trend_aligned=htf_trend_aligned, volatility_shock=volatility_shock
        )
        is expected
    )


def test_a_scenario_can_declare_no_price_target() -> None:
    """대표님 "시나리오에서 tp를 없애라": 빈 targets + ExitPolicy 로 매매 계획이 성립한다."""
    plan = PayoffPlan(
        targets=(),
        runner_policy="signal_driven",
        max_holding_seconds=3600,
        exit_policy=ExitPolicy(ThesisKind.MOMENTUM, ExitStyle.SCALP, runner_fraction=0.3),
    )
    assert plan.targets == ()
    assert plan.exit_policy.thesis_kind is ThesisKind.MOMENTUM
    assert plan.exit_policy.style is ExitStyle.SCALP


def test_the_old_fixed_target_plan_still_works_unchanged() -> None:
    """기존 시나리오(구조선 TP)는 byte-identical — 이 슬라이스는 요구를 없앴을 뿐 제거가 아니다."""
    band = PriceBand(99.0, 101.0, 100.0)
    plan = PayoffPlan(
        targets=(TargetSpec("tp1", "lvl", band, 1.0),),
        runner_policy="structure_trail",
        max_holding_seconds=7200,
    )
    assert len(plan.targets) == 1
    assert plan.exit_policy is None


def test_thesis_kind_defines_what_decay_means() -> None:
    """청산 신호가 셋업마다 다르다는 것을 타입으로 고정."""
    assert {k.value for k in ThesisKind} == {"momentum", "mean_reversion", "continuation"}


def test_runner_fraction_bounds() -> None:
    for bad in (-0.1, 1.1, float("nan")):
        with pytest.raises(ValueError):
            ExitPolicy(ThesisKind.MOMENTUM, ExitStyle.SCALP, runner_fraction=bad)
    # 0 과 1 은 경계 허용(전량 스케일아웃 / 전량 러너).
    assert ExitPolicy(ThesisKind.MOMENTUM, ExitStyle.SCALP, runner_fraction=0.0)
    assert ExitPolicy(ThesisKind.MOMENTUM, ExitStyle.SCALP, runner_fraction=1.0)


def test_structural_ceiling_is_optional_context_not_an_order() -> None:
    """구조선은 있으면 러너 참고, 없으면 순수 신호 청산 — 둘 다 유효."""
    assert ExitPolicy(
        ThesisKind.CONTINUATION, ExitStyle.SWING, 0.4, structural_ceiling=None
    )
    ceil = PriceBand(120.0, 122.0, 121.0)
    p = ExitPolicy(ThesisKind.CONTINUATION, ExitStyle.SWING, 0.4, structural_ceiling=ceil)
    assert p.structural_ceiling.reference == 121.0


def test_malformed_exit_policy_is_rejected() -> None:
    with pytest.raises(ValueError):
        PayoffPlan(targets=(), runner_policy="x", max_holding_seconds=1, exit_policy="nope")
    with pytest.raises(ValueError):
        ExitPolicy("momentum", ExitStyle.SCALP, 0.3)  # str, not ThesisKind


def test_exit_policy_survives_store_round_trip(tmp_path) -> None:
    """직렬화 왕복에서 ExitPolicy 가 소실되면 안 된다 — 생산자만 만들고 저장에서 잃는 실패 방지."""
    from auto_trade.storage.scenario_store import _payoff_from, _payoff_payload

    original = PayoffPlan(
        targets=(),
        runner_policy="signal_driven",
        max_holding_seconds=1800,
        exit_policy=ExitPolicy(
            ThesisKind.MEAN_REVERSION,
            ExitStyle.SWING,
            runner_fraction=0.25,
            structural_ceiling=PriceBand(98.0, 102.0, 100.0),
        ),
    )
    restored = _payoff_from(_payoff_payload(original))
    assert restored.exit_policy == original.exit_policy
    assert restored.targets == ()


def test_an_old_payload_without_exit_policy_loads_as_none() -> None:
    """구 payload(키 없음)는 exit_policy=None 으로 로드 — 기존 저장분 하위호환."""
    from auto_trade.storage.scenario_store import _payoff_from

    legacy = {"targets": [], "runner_policy": "structure_trail", "max_holding_seconds": 7200}
    assert _payoff_from(legacy).exit_policy is None
