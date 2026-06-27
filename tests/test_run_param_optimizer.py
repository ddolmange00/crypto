"""R5-② Loop B runner (scripts/run_param_optimizer.py).

핀: swing-TF 가드(스캘프 거부) · persist 는 holdout-accept 시에만 · report 모드 무영속 · combo 경로 ·
   CLI 스캘프 거부 exit. optimizer/store 는 주입(실 backtest 무실행).
"""
import pytest

from scripts.research import run_param_optimizer as rp
from engine.infra.backtest.param_optimizer import OptimizeResult, MultiOptimizeResult


def _accepted_single():
    return OptimizeResult(key="atr_sl_mult", baseline_value=1.3, best_value=1.6,
                          accepted=True, reason="ACCEPT", per_value=())


def _rejected_single():
    return OptimizeResult(key="atr_sl_mult", baseline_value=1.3, best_value=None,
                          accepted=False, reason="REJECT(holdout 미달)", per_value=())


def _dummy_make_fn(*a, **k):
    return lambda v: []     # 실 backtest 대체(optimize 주입이라 호출 안 됨)


def test_swing_tf_guard():
    assert rp.is_swing_tf("4h") and rp.is_swing_tf("1d") and rp.is_swing_tf("15m")
    assert not rp.is_swing_tf("1m") and not rp.is_swing_tf("5m")


def test_scalp_tf_rejected():
    with pytest.raises(ValueError, match="스캘프"):
        rp.run_single("BTCUSDT", "1m", "atr_sl_mult", [1.0, 1.3],
                      _optimize=lambda *a, **k: _accepted_single(), _make_fn=_dummy_make_fn)


def test_persist_only_on_accept():
    calls = []
    res, persisted = rp.run_single(
        "BTCUSDT", "4h", "atr_sl_mult", [1.0, 1.3, 1.6], persist=True,
        _optimize=lambda *a, **k: _accepted_single(), _make_fn=_dummy_make_fn,
        _persist_fn=lambda r: (calls.append(r) or True),
    )
    assert res.accepted is True and persisted is True and len(calls) == 1


def test_no_persist_on_reject():
    calls = []
    res, persisted = rp.run_single(
        "BTCUSDT", "4h", "atr_sl_mult", [1.0, 1.3], persist=True,
        _optimize=lambda *a, **k: _rejected_single(), _make_fn=_dummy_make_fn,
        _persist_fn=lambda r: (calls.append(r) or False),
    )
    # persist_accepted(real) 는 accepted=False 면 no-op → 여기선 _persist_fn 이 False 반환
    assert res.accepted is False and persisted is False


def test_report_mode_no_persist_call():
    """persist=False(report-only) → _persist_fn 절대 호출 안 됨."""
    calls = []
    _res, persisted = rp.run_single(
        "BTCUSDT", "4h", "atr_sl_mult", [1.0, 1.3], persist=False,
        _optimize=lambda *a, **k: _accepted_single(), _make_fn=_dummy_make_fn,
        _persist_fn=lambda r: (calls.append(r) or True),
    )
    assert persisted is False and calls == []


def test_combo_path():
    res, persisted = rp.run_combo(
        "BTCUSDT", "4h", {"atr_sl_mult": [1.0, 1.3], "grade_min": [55, 58]}, persist=True,
        _optimize=lambda *a, **k: MultiOptimizeResult(
            keys=("atr_sl_mult", "grade_min"), baselines={}, best_combo={"atr_sl_mult": 1.3, "grade_min": 58},
            accepted=True, reason="ACCEPT", per_combo=()),
        _make_fn=lambda *a, **k: (lambda c: []),
        _persist_fn=lambda r: True,
    )
    assert res.accepted is True and persisted is True


def test_cli_scalp_rejected_exit():
    rc = rp.main(["--symbol", "BTCUSDT", "--tf", "5m", "--key", "atr_sl_mult", "--grid", "1.0,1.3"])
    assert rc == 2     # 스캘프 TF → ERROR exit


def test_parse_grid():
    assert rp._parse_grid("1.0,1.3, 1.6") == [1.0, 1.3, 1.6]


# ── Codex S2: persist 시 holdout floor 강제 ──────────────────────────────────

def test_persist_floor_enforced_on_persist():
    """--persist + 낮춘 임계 → optimize 에 정책 floor(1.2/50) 강제 전달(sub-floor 영속 차단)."""
    captured = {}

    def _opt(key, grid, fn, **kw):
        captured.update(kw)
        return _rejected_single()
    rp.run_single("BTCUSDT", "4h", "atr_sl_mult", [1.0], persist=True,
                  min_holdout_pf=0.5, min_holdout_trades=10,
                  _optimize=_opt, _make_fn=_dummy_make_fn, _persist_fn=lambda r: False)
    assert captured["min_holdout_pf"] == 1.2 and captured["min_holdout_trades"] == 50


def test_report_mode_keeps_low_threshold():
    """report-only(persist=False)는 탐색 위해 낮은 임계 그대로(floor 강제 안 함)."""
    captured = {}

    def _opt(key, grid, fn, **kw):
        captured.update(kw)
        return _rejected_single()
    rp.run_single("BTCUSDT", "4h", "atr_sl_mult", [1.0], persist=False,
                  min_holdout_pf=0.5, min_holdout_trades=10,
                  _optimize=_opt, _make_fn=_dummy_make_fn)
    assert captured["min_holdout_pf"] == 0.5 and captured["min_holdout_trades"] == 10


def test_persist_thresholds_helper():
    assert rp._persist_thresholds(0.5, 10, True) == (1.2, 50, True)
    assert rp._persist_thresholds(1.5, 80, True) == (1.5, 80, False)   # 이미 floor 위
    assert rp._persist_thresholds(0.5, 10, False) == (0.5, 10, False)  # report 자유


# ── Codex S3: simulator 미지원 swing TF 거부 ────────────────────────────────

def test_unsupported_swing_tf_rejected():
    assert not rp.is_swing_tf("2h") and not rp.is_swing_tf("3d") and not rp.is_swing_tf("6h")
    assert rp.is_swing_tf("30m") and rp.is_swing_tf("1w")   # simulator _TF_MAP 지원분
    with pytest.raises(ValueError):
        rp.run_single("BTCUSDT", "2h", "atr_sl_mult", [1.0],
                      _optimize=lambda *a, **k: _accepted_single(), _make_fn=_dummy_make_fn)
