"""P0 — trade_style SSOT (engine/execute/execution/trade_style_policy.py).

핀: 신호-owns(grade 직교)·3-tier·미설정 ValueError(조용한 scalp 상속 폐기)·SCALP≠60분(옛 60=day)·StyleSpec.
P0 unwired = byte-identical(어떤 실행경로도 아직 미사용) — 본 테스트는 정책 로직만 격리 검증.
"""
from types import SimpleNamespace

import pytest

from engine.execute.execution.trade_style_policy import (
    DAY,
    SCALP,
    SWING,
    STYLE_SPECS,
    coerce_to_valid_style,
    get_style_spec,
    normalize_style,
    resolve_trade_style,
)


def _sig(style):
    return SimpleNamespace(trade_style=style)


# ── 신호-owns: signal.trade_style 그대로 ──
def test_resolve_trusts_signal():
    assert resolve_trade_style(_sig("scalp")) == SCALP
    assert resolve_trade_style(_sig("day")) == DAY
    assert resolve_trade_style(_sig("swing")) == SWING


# ── grade 직교: 등급이 style 을 안 바꾼다(현 collapse 폐기) ──
def test_grade_does_not_change_style():
    # B등급 swing-의도 → swing 유지(구 grade_resolves_to_style 는 scalp 강등했음 — 폐기됨)
    assert resolve_trade_style(_sig("swing"), grade="B") == SWING
    # A+ 등급 scalp-의도 → scalp 유지(grade 가 swing 으로 안 올림)
    assert resolve_trade_style(_sig("scalp"), grade="A+") == SCALP


# ── 미설정/미상 → ValueError (조용한 'or scalp' 상속 차단) ──
def test_unset_raises():
    for bad in (None, "", "  ", "intraday", "xxx"):
        with pytest.raises(ValueError):
            resolve_trade_style(_sig(bad))


# ── normalize ──
def test_normalize():
    assert normalize_style(" SCALP ") == SCALP
    assert normalize_style("Swing") == SWING
    assert normalize_style("bad") is None
    assert normalize_style(None) is None


# ── StyleSpec: SCALP≠60분(옛 60=day), 3-tier 구조 ──
def test_style_specs_scalp_not_60():
    sc, dy, sw = get_style_spec(SCALP), get_style_spec(DAY), get_style_spec(SWING)
    assert sc.max_hold_native_min < 60          # 진짜 scalp 는 분봉(옛 60=day 정의오류 교정)
    assert sc.extend_cap_min == 0               # scalp 는 추세연장 대상 아님
    assert dy.max_hold_native_min >= sc.max_hold_native_min
    assert sw.max_hold_native_min == 1440        # swing = 멀티데이
    # S/R 참조 TF 가 스타일별로 다름(scalp 단기 / swing HTF)
    assert sc.sr_tfs == ("1m", "5m", "15m") and sw.sr_tfs == ("4h", "1d", "1w")
    assert sc.tp1_partial_pct == 0.50 and sw.tp1_partial_pct == 0.33


def test_get_style_spec_invalid_raises():
    with pytest.raises(ValueError):
        get_style_spec("scalpish")


# ── 3-tier 전부 registry 존재 ──
def test_all_styles_registered():
    assert set(STYLE_SPECS) == {SCALP, DAY, SWING}


# ── broker 경계 방어(Codex S1): coerce_to_valid_style — invalid → scalp(+WARN), valid 보존 ──
def test_coerce_valid_passthrough():
    assert coerce_to_valid_style("swing") == SWING
    assert coerce_to_valid_style("day") == DAY
    assert coerce_to_valid_style(" SCALP ") == SCALP


def test_coerce_invalid_to_scalp():
    # executor 우회 호출의 invalid/None 이 Position enum crash 안 나게 — 결정 아닌 경계 방어.
    for bad in (None, "", "  ", "intraday", "xxx"):
        assert coerce_to_valid_style(bad) == SCALP


def test_normalize_enum_safe():
    # Codex S2: TradeStyle enum 멤버도 정규화돼야(.value) — coerce 가 enum 을 scalp 로 안 떨굼.
    from engine.execute.execution.base import TradeStyle
    assert normalize_style(TradeStyle.SWING) == SWING
    assert normalize_style(TradeStyle.DAY) == DAY
    assert coerce_to_valid_style(TradeStyle.SWING) == SWING   # enum passthrough 보존
    assert resolve_trade_style(SimpleNamespace(trade_style=TradeStyle.DAY)) == DAY
