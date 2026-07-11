"""tests/test_imp378_combined_mult_clamp.py — combined_mult env-gated clamp.

`engine.execute.execution.executor._resolve_combined_mult_clamp()` + its use right before
`_position_size()` in `Executor.execute()`.

배경: `combined_mult` 은 독립 배수들의 *무클램프 곱*
(ev × seq × kelly × damper × grade × lves × confluence × vol_target). 여러 배수가
동시에 size-up 하면(ev 1.3 / grade A+ 1.20 / confluence 1.25 / kelly>1 / vol_target)
곱이 2.5x 를 넘을 수 있다. 하류 notional/abs cap 은 *실현 qty* 만 min() 으로 묶을 뿐
곱 자체는 묶지 않는다 → IMP-378 가 곱에 선택적 ceiling/floor 적용.

CRITICAL: env 미설정 시 byte-identical no-op (기존 사이징 불변).
"""
from __future__ import annotations

import math
import os
from unittest.mock import patch


def _mk_signal(side="long", entry=50000.0, sl=49000.0):
    from trade.strategy.engines.trend_pullback import TradeSignal
    return TradeSignal(
        symbol="BTCUSDT", side=side,
        entry_price=entry, stop_loss=sl,
        take_profit_1=entry * 1.03, take_profit_2=entry * 1.05,
        reason="test",
    )


def _mk_ctx(equity=10000.0):
    from engine.risk.risk.risk_engine import RiskContext
    return RiskContext(equity=equity, open_positions={}, mark_prices={})


def _mk_engine():
    from engine.execute.execution.executor import Executor
    from config.settings import Settings
    engine = object.__new__(Executor)
    engine._settings = Settings()
    return engine


def _clamp(*args, **kwargs):
    from engine.execute.execution.executor import _resolve_combined_mult_clamp
    return _resolve_combined_mult_clamp(*args, **kwargs)


# ── (1) env 미설정 → baseline 과 byte-identical qty (no-op) ──────────────────

@patch.dict(os.environ, {}, clear=False)
def test_unset_env_is_byte_identical_noop():
    """CAP/FLOOR 둘 다 미설정 → mult 그대로 반환 + qty 가 baseline 과 동일."""
    os.environ.pop("CRYPTO_COMBINED_MULT_CAP", None)
    os.environ.pop("CRYPTO_COMBINED_MULT_FLOOR", None)
    engine = _mk_engine()

    raw = 2.8  # 만약 2.5 cap 이 켜졌다면 잘렸을 값
    clamped, bound, info = _clamp(raw)
    assert clamped == raw            # 정확히 동일 (byte-identical)
    assert bound is False
    assert info == {}

    # _position_size 경유 qty 도 baseline 과 완전 동일해야 함 (동작 변화 0).
    base = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=raw)
    via_clamp = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=clamped)
    assert base == via_clamp

    # kelly no-entry(0) / 음수(버그입력) 도 미설정 시 그대로 통과해야 skip 의미 보존.
    assert _clamp(0.0) == (0.0, False, {})
    assert _clamp(-1.5) == (-1.5, False, {})


# ── (2) cap 이 bind → combined_mult clamp ───────────────────────────────────

@patch.dict(os.environ, {"CRYPTO_COMBINED_MULT_CAP": "2.5"}, clear=False)
def test_cap_binds_clamps_product():
    os.environ.pop("CRYPTO_COMBINED_MULT_FLOOR", None)

    clamped, bound, info = _clamp(3.2)
    assert math.isclose(clamped, 2.5, rel_tol=1e-9)
    assert bound is True
    assert math.isclose(info["original"], 3.2, rel_tol=1e-9)
    assert math.isclose(info["clamped"], 2.5, rel_tol=1e-9)
    assert info["ceil"] == 2.5
    assert info["floor"] is None

    # cap 미만 → 변경 없음, bound=False
    under, under_bound, _ = _clamp(2.0)
    assert math.isclose(under, 2.0, rel_tol=1e-9)
    assert under_bound is False

    # 정확히 cap 값 → bound 아님 (> 만 자름)
    eq, eq_bound, _ = _clamp(2.5)
    assert math.isclose(eq, 2.5, rel_tol=1e-9)
    assert eq_bound is False


@patch.dict(os.environ, {"CRYPTO_COMBINED_MULT_FLOOR": "0.5"}, clear=False)
def test_floor_binds_only_for_positive_under_floor():
    os.environ.pop("CRYPTO_COMBINED_MULT_CAP", None)

    # 양수 under-floor → 들어올림
    clamped, bound, info = _clamp(0.2)
    assert math.isclose(clamped, 0.5, rel_tol=1e-9)
    assert bound is True
    assert info["floor"] == 0.5

    # 0(kelly no-entry, 의도된 skip) → floor 가 부활시키면 안 됨
    z, z_bound, _ = _clamp(0.0)
    assert z == 0.0
    assert z_bound is False

    # 음수(버그입력) → floor 가 양수로 뒤집으면 안 됨
    n, n_bound, _ = _clamp(-1.5)
    assert n == -1.5
    assert n_bound is False


# ── (3) NaN/Inf 안전성 ──────────────────────────────────────────────────────

@patch.dict(os.environ, {"CRYPTO_COMBINED_MULT_CAP": "2.5", "CRYPTO_COMBINED_MULT_FLOOR": "0.1"}, clear=False)
def test_nan_inf_passthrough_for_downstream_sanitizer():
    """비유한값은 clamp 가 건드리지 않고 그대로 통과 → _position_size sanitizer 가 처리.

    Inf → cap(2.5) 으로 바꾸면 상류 장애가 'max-size 진입' 으로 둔갑(폭주) → 금지.
    NaN/+Inf 는 _position_size 에서 1.0 fallback, -Inf 는 sm<=0 → skip."""
    nan_c, nan_b, nan_info = _clamp(float("nan"))
    assert math.isnan(nan_c)
    assert nan_b is False
    assert nan_info == {}

    inf_c, inf_b, _ = _clamp(float("inf"))
    assert inf_c == float("inf")
    assert inf_b is False

    ninf_c, ninf_b, _ = _clamp(float("-inf"))
    assert ninf_c == float("-inf")
    assert ninf_b is False

    # 비유한값이 _position_size 로 흘러도 기존 sanitizer 가 안전 처리하는지 확인.
    engine = _mk_engine()
    base = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=1.0)
    nan_q = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=nan_c)
    pinf_q = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=inf_c)
    ninf_q = engine._position_size(_mk_signal(), _mk_ctx(), applied_leverage=1, size_multiplier=ninf_c)
    assert math.isclose(nan_q, base, rel_tol=1e-6)   # NaN → 1.0 fallback
    assert math.isclose(pinf_q, base, rel_tol=1e-6)  # +Inf → 1.0 fallback (NOT cap → no blowup)
    assert ninf_q == 0.0                              # -Inf → sm<=0 → skip


@patch.dict(os.environ, {"CRYPTO_COMBINED_MULT_CAP": "0.1", "CRYPTO_COMBINED_MULT_FLOOR": "0.5"}, clear=False)
def test_contradictory_config_ceiling_wins():
    """Codex S1 회귀: floor > cap (모순 설정) 시 ceiling 이 항상 이긴다(runaway 방지 불가침).

    cap=0.1, floor=0.5 → 어떤 입력도 결과는 ceiling(0.1) 을 넘지 못한다.
    floor 가 먼저 0.05→0.5 로 올려도 cap 이 0.1 로 되돌린다."""
    # 큰 값 → cap
    big, big_b, big_info = _clamp(3.2)
    assert math.isclose(big, 0.1, rel_tol=1e-9)       # floor(0.5) 로 새지 않고 cap(0.1)
    assert big_b is True
    assert math.isclose(big_info["clamped"], 0.1, rel_tol=1e-9)
    # under-floor 작은 양수 → floor 가 0.5 로 올려도 cap 이 0.1 로 되돌림
    small, small_b, _ = _clamp(0.05)
    assert math.isclose(small, 0.1, rel_tol=1e-9)     # ceiling 이 최종 hard bound
    assert small_b is True
    # 0(skip) → floor/cap 모두 미작동 → 0 유지
    z, z_b, _ = _clamp(0.0)
    assert z == 0.0 and z_b is False


@patch.dict(os.environ, {"CRYPTO_COMBINED_MULT_CAP": "garbage", "CRYPTO_COMBINED_MULT_FLOOR": "-1"}, clear=False)
def test_malformed_env_values_are_ignored():
    """파싱 불가 cap('garbage'), 비양수 floor('-1') → 해당 bound 미적용 → 값 불변/bound False.

    env 가 set 되어 no-op 분기는 통과하지만, 두 bound 모두 무효라 곱은 그대로 → bound=False."""
    clamped, bound, info = _clamp(3.2)
    assert math.isclose(clamped, 3.2, rel_tol=1e-9)   # cap='garbage' 무시 → 자르지 않음
    assert info["ceil"] is None                        # 파싱 실패 → ceil 미적용
    assert info["floor"] is None                       # '-1' < 0 → floor 미적용
    assert bound is False                               # 실효 bound 없음 → 값 불변
