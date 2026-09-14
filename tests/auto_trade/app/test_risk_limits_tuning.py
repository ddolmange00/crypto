"""사이징 한도 설정화 (대표님 2026-07-26) — ``risk.*`` 다이얼 → RiskLimits 주입 계약.

대표님 지시: "사이즈를 키우고 싶다 — 일단 사이징 한도 설정화만 해두고 값은 지금 그대로."
따라서 이 테스트가 잠그는 것은 두 가지다:
  1. **미주입 시 거동 불변** — 다이얼을 하나도 안 넣으면 기존 dataclass 기본값 그대로(byte-identical).
     라이브가 지금 이 상태이므로 이 슬라이스는 거동 변경이 0이어야 한다.
  2. **키울 수 있고, 잘못 키우면 부팅에서 막힌다** — 위로 열려 있되 오타/정합성 위반은 fail-closed.
"""

from __future__ import annotations

import pytest

from auto_trade.app.bootstrap import _risk_limits_from_tuning
from auto_trade.storage.config import RuntimeConfig, RuntimeMode
from auto_trade.risk.models import RiskLimits

_FEE = 0.0008
_SCALARS = (
    "target_notional_fraction",
    "max_total_margin_fraction",
    "max_trade_risk_fraction",
    "max_portfolio_heat_fraction",
    "max_cluster_heat_fraction",
    "max_symbol_notional_fraction",
    "max_leverage",
    "max_daily_loss_fraction",
    "max_fill_risk_drift",
    "min_reward_to_risk",
)


def _cfg(**tuning):
    return RuntimeConfig(mode=RuntimeMode.SHADOW, numeric_tuning=tuning or {})


def test_no_dials_is_byte_identical_to_dataclass_defaults():
    # 라이브 현재 상태: 다이얼 미주입 → 기존 기본값 그대로여야 한다(이 슬라이스는 거동 변경 0).
    defaults = RiskLimits()
    got = _risk_limits_from_tuning(_cfg(), round_trip_fee_fraction=_FEE)
    for field in _SCALARS:
        assert getattr(got, field) == getattr(defaults, field), field
    assert dict(got.style_base_r) == dict(defaults.style_base_r)
    assert dict(got.tier_mult) == dict(defaults.tier_mult)


def test_fee_is_still_injected_from_the_resolved_taker_rate():
    # 수수료는 app.fees SSOT 에서 주입되던 기존 계약이 유지돼야 한다(게이트가 실제 체결 수수료와 동기).
    got = _risk_limits_from_tuning(_cfg(), round_trip_fee_fraction=0.0012)
    assert got.round_trip_fee_fraction == pytest.approx(0.0012)


def test_size_can_be_increased_through_the_dials():
    # 대표님 목표: 나중에 사이즈를 키운다. notional 배수는 1.0 상한이 없어 위로 열려 있어야 한다.
    got = _risk_limits_from_tuning(
        _cfg(
            **{
                "risk.target_notional_fraction": 2.5,
                "risk.max_total_margin_fraction": 0.8,
                "risk.max_symbol_notional_fraction": 4.0,
                "risk.max_trade_risk_fraction": 0.03,
                "risk.max_portfolio_heat_fraction": 0.09,
                "risk.max_cluster_heat_fraction": 0.06,
                "risk.max_leverage": 15,
            }
        ),
        round_trip_fee_fraction=_FEE,
    )
    assert got.target_notional_fraction == pytest.approx(2.5)
    assert got.max_total_margin_fraction == pytest.approx(0.8)
    assert got.max_symbol_notional_fraction == pytest.approx(4.0)
    assert got.max_trade_risk_fraction == pytest.approx(0.03)
    assert got.max_leverage == 15 and isinstance(got.max_leverage, int)


def test_fill_risk_drift_ceiling_can_be_tightened_through_its_dial():
    # 체결시점 리스크-드리프트 상한(2026-07-28)도 같은 규약으로 조인다: 미주입=1.8 기본,
    # 주입하면 그 값이 두 리스크-증가 체결 레인(entry/_fill_add)의 천장이 된다.
    assert _risk_limits_from_tuning(
        _cfg(), round_trip_fee_fraction=_FEE
    ).max_fill_risk_drift == pytest.approx(1.8)
    got = _risk_limits_from_tuning(
        _cfg(**{"risk.max_fill_risk_drift": 1.05}), round_trip_fee_fraction=_FEE
    )
    assert got.max_fill_risk_drift == pytest.approx(1.05)


def test_style_base_r_overrides_only_the_named_style():
    # 스타일별 리스크는 지정한 스타일만 덮어쓰고 나머지·tier_mult 는 기본값을 유지한다.
    defaults = RiskLimits()
    got = _risk_limits_from_tuning(
        _cfg(**{"risk.style_base_r_day": 0.015}), round_trip_fee_fraction=_FEE
    )
    assert got.style_base_r["day"] == pytest.approx(0.015)
    assert got.style_base_r["scalp"] == defaults.style_base_r["scalp"]
    assert got.style_base_r["swing"] == defaults.style_base_r["swing"]
    assert dict(got.tier_mult) == dict(defaults.tier_mult)


@pytest.mark.parametrize(
    "key,bad",
    (
        ("risk.target_notional_fraction", 50.0),   # 오타(2.0 대신 50)
        ("risk.max_total_margin_fraction", 5.0),   # 단위 필드 초과
        ("risk.max_trade_risk_fraction", 5.0),     # 0.05 를 5 로
        ("risk.max_leverage", 100.0),              # 레버리지 폭주
        ("risk.target_notional_fraction", 0.0),    # lower-EXCLUSIVE
        # 드리프트 상한은 lower-EXCLUSIVE (1.0, 2.0]: 1.0 정확히는 진입 레인 영구 폐쇄라 표현 불가,
        # 2.0 초과는 게이트 무의미. 0.9 같은 값은 애초에 리스크 배수로 성립하지 않는다.
        ("risk.max_fill_risk_drift", 1.0),
        ("risk.max_fill_risk_drift", 0.9),
        ("risk.max_fill_risk_drift", 2.5),
        # 보상/리스크 하한도 lower-EXCLUSIVE (0, 10]: 0 은 파일로 게이트를 끄는 것이고, 10 초과는
        # 사실상 진입 레인 폐쇄라 둘 다 다이얼로 표현 가능해서는 안 된다.
        ("risk.min_reward_to_risk", 0.0),
        ("risk.min_reward_to_risk", 20.0),
    ),
)
def test_out_of_range_dial_is_rejected_at_config_load(key, bad):
    # 오타는 조용히 클램프되지 않고 부팅에서 거부된다(사이즈 사고 1차 차단).
    with pytest.raises(ValueError):
        _cfg(**{key: bad})


def test_incoherent_combination_is_rejected_at_construction():
    # 2차 방어: 범위는 통과해도 정합성이 깨지면 RiskLimits 가 거부한다.
    # (a) 스타일 기본 리스크가 트레이드 캡을 초과
    with pytest.raises(ValueError):
        _risk_limits_from_tuning(
            _cfg(**{"risk.style_base_r_day": 0.4, "risk.max_trade_risk_fraction": 0.02}),
            round_trip_fee_fraction=_FEE,
        )
    # (b) 트레이드 리스크가 포트폴리오 heat 캡을 초과
    with pytest.raises(ValueError):
        _risk_limits_from_tuning(
            _cfg(
                **{
                    "risk.max_trade_risk_fraction": 0.10,
                    "risk.max_portfolio_heat_fraction": 0.06,
                }
            ),
            round_trip_fee_fraction=_FEE,
        )


def test_every_registered_risk_dial_has_bounds():
    # 등록만 하고 bounds 를 빠뜨리면 검증 없이 통과한다 — 그 드리프트를 막는다.
    from auto_trade.storage.config import NUMERIC_TUNING_BOUNDS, NUMERIC_TUNING_KEYS

    risk_keys = {k for k in NUMERIC_TUNING_KEYS if k.startswith("risk.")}
    assert risk_keys, "risk 다이얼이 하나도 등록되지 않았다"
    missing = risk_keys - set(NUMERIC_TUNING_BOUNDS)
    assert not missing, f"bounds 누락: {sorted(missing)}"


def test_current_live_defaults_sit_inside_registered_bounds():
    # 기본값이 등록 범위 밖이면 "기본값 그대로 주입"이 부팅을 깨뜨린다 — 그 모순을 잠근다.
    from auto_trade.storage.config import NUMERIC_TUNING_BOUNDS

    d = RiskLimits()
    pairs = {
        "risk.target_notional_fraction": d.target_notional_fraction,
        "risk.max_total_margin_fraction": d.max_total_margin_fraction,
        "risk.max_trade_risk_fraction": d.max_trade_risk_fraction,
        "risk.max_portfolio_heat_fraction": d.max_portfolio_heat_fraction,
        "risk.max_cluster_heat_fraction": d.max_cluster_heat_fraction,
        "risk.max_symbol_notional_fraction": d.max_symbol_notional_fraction,
        "risk.max_leverage": float(d.max_leverage),
        "risk.max_daily_loss_fraction": d.max_daily_loss_fraction,
        "risk.style_base_r_scalp": d.style_base_r["scalp"],
        "risk.style_base_r_day": d.style_base_r["day"],
        "risk.style_base_r_swing": d.style_base_r["swing"],
        "risk.min_add_fraction_of_open": d.min_add_fraction_of_open,
        "risk.max_fill_risk_drift": d.max_fill_risk_drift,
        "risk.min_reward_to_risk": d.min_reward_to_risk,
    }
    for key, value in pairs.items():
        low, high = NUMERIC_TUNING_BOUNDS[key]
        assert low < value <= high, f"{key}={value} outside ({low}, {high}]"


# ── 운영자 튜닝 파일 로더 (대표님이 실제로 값을 넣는 표면) ──────────────────────────


def test_missing_tuning_file_yields_empty_mapping(tmp_path):
    # 파일이 없으면(기본 상태) 빈 매핑 → 전 소비자가 기본값 사용 = 현재 라이브와 동일.
    from auto_trade.storage.config import load_numeric_tuning

    assert dict(load_numeric_tuning(tmp_path)) == {}


def test_tuning_file_overrides_and_ignores_comment_keys(tmp_path):
    import json

    from auto_trade.storage.config import RUNTIME_TUNING_FILENAME, load_numeric_tuning

    (tmp_path / RUNTIME_TUNING_FILENAME).write_text(
        json.dumps(
            {
                "_README": ["주석은 무시된다"],
                "_risk.target_notional_fraction": "설명 문자열",
                "risk.target_notional_fraction": 2.0,
            }
        ),
        encoding="utf-8",
    )
    loaded = load_numeric_tuning(tmp_path)
    assert dict(loaded) == {"risk.target_notional_fraction": 2.0}
    got = _risk_limits_from_tuning(_cfg(**dict(loaded)), round_trip_fee_fraction=_FEE)
    assert got.target_notional_fraction == pytest.approx(2.0)


def test_unregistered_key_in_file_fails_boot(tmp_path):
    # 오타 키가 조용히 무시되면 "고쳤는데 안 바뀐다"가 된다 — 부팅에서 터뜨린다.
    import json

    from auto_trade.storage.config import RUNTIME_TUNING_FILENAME, load_numeric_tuning

    (tmp_path / RUNTIME_TUNING_FILENAME).write_text(
        json.dumps({"risk.target_notional_fractoin": 2.0}), encoding="utf-8"
    )
    with pytest.raises(ValueError):
        _cfg(**dict(load_numeric_tuning(tmp_path)))


def test_shipped_example_file_matches_current_defaults():
    # 예시 파일을 그대로 복사해 써도 거동이 변하지 않아야 한다(값은 전부 현재 기본값).
    import json
    from pathlib import Path

    example = (
        Path(__file__).resolve().parents[3] / "config" / "runtime_tuning.example.json"
    )
    assert example.exists(), "예시 파일이 사라졌다 — 운영자 표면 소실"
    payload = {
        k: v for k, v in json.loads(example.read_text(encoding="utf-8")).items()
        if not k.startswith("_")
    }
    got = _risk_limits_from_tuning(_cfg(**payload), round_trip_fee_fraction=_FEE)
    defaults = RiskLimits()
    for field in _SCALARS:
        assert getattr(got, field) == getattr(defaults, field), field
    assert dict(got.style_base_r) == dict(defaults.style_base_r)


def test_per_position_margin_footprint_dial_is_injected_and_defaults_to_the_whole_budget():
    # 2026-09-03 실가동 부검: 레버리지 솔버가 "맞는 최저 레버리지"를 고르므로 기준이 총 예산이면
    # 첫 진입이 예산의 50~100% 를 삼킨다. 포지션당 발자국 다이얼은 미주입이면 종전 거동(None →
    # max_total_margin_fraction) 이고, 주입하면 총 예산 안에서만 허용된다.
    unset = _risk_limits_from_tuning(_cfg(), round_trip_fee_fraction=_FEE)
    assert unset.per_leg_margin_fraction is None
    assert unset.effective_per_leg_margin_fraction == pytest.approx(
        unset.max_total_margin_fraction
    )
    got = _risk_limits_from_tuning(
        _cfg(**{"risk.per_leg_margin_fraction": 0.1}), round_trip_fee_fraction=_FEE
    )
    assert got.per_leg_margin_fraction == pytest.approx(0.1)
    assert got.effective_per_leg_margin_fraction == pytest.approx(0.1)
    # 총 예산보다 큰 발자국은 조용한 no-op 이 아니라 부팅 거부(2차 방어).
    with pytest.raises(ValueError, match="per_leg_margin_fraction"):
        _risk_limits_from_tuning(
            _cfg(**{"risk.per_leg_margin_fraction": 0.8}), round_trip_fee_fraction=_FEE
        )
    with pytest.raises(ValueError):
        _cfg(**{"risk.per_leg_margin_fraction": 1.5})


def test_reward_to_risk_floor_dial_is_injected_and_cannot_be_switched_off_from_the_file():
    # 2026-09-05 게이트 감사: 목표와 스톱을 서로 비교하는 게이트가 없어 RR 0.3 트레이드가 무제한
    # 승인됐다. 같은 규약으로 노출한다 — 미주입이면 consumer 기본값(1.2), 주입하면 그 값이 06 의
    # 하한이 되고, 파일로 0(=끄기)을 넣는 것은 정책 변경이라 부팅에서 거부된다.
    assert _risk_limits_from_tuning(
        _cfg(), round_trip_fee_fraction=_FEE
    ).min_reward_to_risk == pytest.approx(1.2)
    got = _risk_limits_from_tuning(
        _cfg(**{"risk.min_reward_to_risk": 1.5}), round_trip_fee_fraction=_FEE
    )
    assert got.min_reward_to_risk == pytest.approx(1.5)
    with pytest.raises(ValueError):
        _cfg(**{"risk.min_reward_to_risk": 0.0})


def test_economic_size_floor_dial_is_injected_and_cannot_be_switched_off_from_the_file():
    assert _risk_limits_from_tuning(_cfg(), round_trip_fee_fraction=_FEE).min_size_fraction_of_intent == (
        pytest.approx(0.25)
    )
    got = _risk_limits_from_tuning(
        _cfg(**{"risk.min_size_fraction_of_intent": 0.4}), round_trip_fee_fraction=_FEE
    )
    assert got.min_size_fraction_of_intent == pytest.approx(0.4)
    with pytest.raises(ValueError):
        _cfg(**{"risk.min_size_fraction_of_intent": 0.0})
