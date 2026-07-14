"""AB-0027 / IMP-377 D6 (slice 2) — partial-TP pct vol_state 적응 테스트.

검증: partial_pct_vol_factor(전용 dict·master gate·unknown→1.0), apply_vol_state_to_partial_pct
(off(default)→base byte-identical·on factor·**하드클램프 [0.10,0.99] TP2 runner 보존**·
None/unknown/master-off→base). 라이브 경로=PositionMonitor inline(standalone apply_partial_tp1 미사용).
R9(2026-06-23): observe/enforce mode 폐기 → on/off, default OFF(방향 미검증 비활성무기).
"""
from __future__ import annotations

import pytest

from trade.manage.partial_exit import (
    apply_vol_state_to_partial_pct, _exit_vol_partial_enabled,
)
from trade.entry.threshold_resolver import partial_pct_vol_factor


@pytest.fixture(autouse=True)
def _reset(monkeypatch):
    for k in ("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", "CRYPTO_VOL_STATE_ENABLED"):
        monkeypatch.delenv(k, raising=False)


# ── partial_pct_vol_factor ───────────────────────────────────────────
def test_factor_requires_master_gate(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "0")
    assert partial_pct_vol_factor("panic") == 1.0   # master off → identity


def test_factor_values(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    assert partial_pct_vol_factor("calm") == 0.85     # 덜 잠금(추세 태우기)
    assert partial_pct_vol_factor("normal") == 1.0
    assert partial_pct_vol_factor("elevated") == 1.25
    assert partial_pct_vol_factor("panic") == 1.5     # 더 잠금(reversal 前)
    assert partial_pct_vol_factor("unknown") == 1.0
    assert partial_pct_vol_factor(None) == 1.0


# ── enabled flag (R9: default OFF) ────────────────────────────────────
def test_default_on(monkeypatch):
    # 2026-07-02 2차 전환: default ON (R9 보류 해제 — env=0 rollback)
    monkeypatch.delenv("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", raising=False)
    assert _exit_vol_partial_enabled() is True


def test_explicit_off_rollback(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", "0")
    assert _exit_vol_partial_enabled() is False


def test_enabled_flag(monkeypatch):
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", "1")
    assert _exit_vol_partial_enabled() is True


# ── off(default) → base (byte-identical) ─────────────────────────────
def test_off_is_base(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", "0")
    assert apply_vol_state_to_partial_pct(0.50, "panic") == 0.50   # off → base, no multiply


# ── on 방향 ───────────────────────────────────────────────────────────
def test_on_panic_takes_more(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", "1")
    assert apply_vol_state_to_partial_pct(0.50, "panic") == pytest.approx(0.75)   # scalp 0.50*1.5
    assert apply_vol_state_to_partial_pct(0.33, "panic") == pytest.approx(0.495)  # swing 0.33*1.5


def test_on_calm_takes_less(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", "1")
    assert apply_vol_state_to_partial_pct(0.50, "calm") == pytest.approx(0.425)   # 0.50*0.85


# ── 하드클램프 [0.10, 0.99] — TP2 runner 보존 (핵심 안전) ─────────────
def test_clamp_never_reaches_full_exit(monkeypatch):
    """pct 가 1.0 도달 = 전량청산 masquerade(TP2 runner 파괴) → 절대 0.99 초과 금지."""
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", "1")
    # 0.80 * panic 1.5 = 1.2 → clamp 0.99 (≥1% runner 보존)
    assert apply_vol_state_to_partial_pct(0.80, "panic") == pytest.approx(0.99)
    assert apply_vol_state_to_partial_pct(0.99, "panic") == pytest.approx(0.99)


def test_clamp_floor(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", "1")
    # 0.10 * calm 0.85 = 0.085 → clamp 0.10 (TP1 무의미 방지)
    assert apply_vol_state_to_partial_pct(0.10, "calm") == pytest.approx(0.10)


# ── degradation → base ───────────────────────────────────────────────
def test_none_unknown_master_off_is_base(monkeypatch):
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "1")
    monkeypatch.setenv("CRYPTO_EXIT_VOL_PARTIAL_ENABLED", "1")
    assert apply_vol_state_to_partial_pct(0.50, None) == 0.50
    assert apply_vol_state_to_partial_pct(0.50, "unknown") == 0.50
    monkeypatch.setenv("CRYPTO_VOL_STATE_ENABLED", "0")  # master off
    assert apply_vol_state_to_partial_pct(0.50, "panic") == 0.50


# ── winner-timing 결정3/17: partial pct conviction 적응 (항상 적용·on/off 토글 없음·k 는 env 튜닝) ──
def test_conviction_partial_pct(monkeypatch):
    from trade.manage.partial_exit import apply_conviction_to_partial_pct

    monkeypatch.delenv("CRYPTO_EXIT_CONVICTION_PARTIAL_K", raising=False)   # default k=0.5
    # conviction↑→pct↓(hold 더)·↓→pct↑(scale out). k=0.5(=replay 검증값 wt_partial_conv_gain).
    assert abs(apply_conviction_to_partial_pct(0.40, 1.0) - 0.40 * 0.5) < 1e-9   # 러너→덜 익절(0.20)
    assert abs(apply_conviction_to_partial_pct(0.40, -1.0) - 0.40 * 1.5) < 1e-9  # 약화→더 익절(0.60)
    assert apply_conviction_to_partial_pct(0.30, 0.0) == 0.30                    # 중립→무변경
    assert apply_conviction_to_partial_pct(0.30, None) == 0.30                   # 데이터부재(캔들부족) 분기

    # 하드 clamp [0.10,0.90] (replay 검증 clamp)
    assert apply_conviction_to_partial_pct(0.15, 1.0) == 0.10   # 0.15×0.5=0.075 → floor 0.10

    # k 는 env 로 섀도우 튜닝 가능(과대 k 도 clamp 로 안전)
    monkeypatch.setenv("CRYPTO_EXIT_CONVICTION_PARTIAL_K", "5.0")
    assert apply_conviction_to_partial_pct(0.40, -1.0) == 0.90  # 0.40×6=2.4 → ceil 0.90
    assert apply_conviction_to_partial_pct(0.30, 1.0) == 0.10   # 0.30×(1-5)=음수 → floor 0.10

    # 구식(non-conviction)으로 되돌리는 on/off 토글은 삭제됨 → env 세팅해도 항상 적용
    monkeypatch.delenv("CRYPTO_EXIT_CONVICTION_PARTIAL_K", raising=False)
    monkeypatch.setenv("CRYPTO_EXIT_CONVICTION_PARTIAL_ENABLED", "0")   # 무시됨(토글 삭제)
    assert abs(apply_conviction_to_partial_pct(0.40, 1.0) - 0.40 * 0.5) < 1e-9   # 여전히 적용

    # NaN 안전
    assert apply_conviction_to_partial_pct(0.30, float("nan")) == 0.30
