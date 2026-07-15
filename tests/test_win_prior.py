"""tests/test_win_prior.py — EV Stage-2 셋업별 승률 prior + shrinkage (2026-07-05)."""
from __future__ import annotations

from trade.entry.win_prior import (
    prior_trend, prior_revert, is_trend_following,
    setup_win_prior, shrink_k, shrunk_p_win,
)


def test_priors_default():
    # ⚠️ 임시 baseline(대표님 2026-07-05): 추세 스캘핑 미완성 조기차단 방지 → PRIOR_TREND 문헌 0.40 →
    # 0.505(Stage-1 중립 근처). 문헌값 복귀 = 알고리즘 완성 후(회귀가드 — 의도적 un-gate 명시).
    assert prior_trend() == 0.505
    assert prior_revert() == 0.55


def test_prior_trend_literature_value_via_env(monkeypatch):
    """문헌값(0.40) 복귀 경로 보존 — env override 로 즉시 복귀 가능(임시 baseline 은 default 만)."""
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.40")
    assert prior_trend() == 0.40


def test_is_trend_following_ssot():
    # regime_side_gate._TREND_FOLLOWING SSOT 재사용
    assert is_trend_following("TrendPullback")
    assert is_trend_following("Breakdown")
    assert is_trend_following("Day15m")
    assert not is_trend_following("ZoneScenario")     # 평균회귀성
    assert not is_trend_following("FearGreedExtreme")
    assert not is_trend_following("")                 # unknown → revert(보수)


def test_ev_trend_extra_classifies_new_trend_engines():
    """S2: polarity 집합 밖 추세형 엔진(TrendInitiation·AlBrooks2ndEntry·MTFConfluenceSwing)이
    EV prior 에서 trend 로. 이전엔 revert prior(0.55)로 silent 완화되던 갭. _EV_TREND_EXTRA 로 봉합."""
    assert is_trend_following("TrendInitiation")
    assert is_trend_following("AlBrooks2ndEntry")
    assert is_trend_following("MTFConfluenceSwing")   # L3-a(진단 2026-07-06 RC-5)
    # trend prior(임시 baseline 0.505, 구: 0.55 revert) — B 는 revert→trend 분류 교정이 요지
    assert setup_win_prior("TrendInitiation") == prior_trend()
    assert setup_win_prior("AlBrooks2ndEntry") == prior_trend()
    assert setup_win_prior("MTFConfluenceSwing") == prior_trend()
    assert setup_win_prior("TrendInitiation") != prior_revert()


def test_ev_trend_extra_env_override(monkeypatch):
    """CRYPTO_EV_TREND_EXTRA_ENGINES override — 콤마 목록으로 EV 추세형 집합 교체."""
    monkeypatch.setenv("CRYPTO_EV_TREND_EXTRA_ENGINES", "FooEngine, BarEngine")
    assert is_trend_following("FooEngine")
    assert is_trend_following("BarEngine")
    assert not is_trend_following("TrendInitiation")     # 기본집합 대체됨
    assert is_trend_following("TrendPullback")           # polarity 집합은 불변(항상 trend)


def test_setup_win_prior():
    assert setup_win_prior("TrendPullback") == prior_trend()   # 임시 baseline 0.505
    assert setup_win_prior("ZoneScenario") == 0.55


def test_shrunk_missing_data_returns_prior():
    assert shrunk_p_win("ZoneScenario", "swing", None, 0) == 0.55
    assert shrunk_p_win("ZoneScenario", "swing", 0.3, 0) == 0.55
    assert shrunk_p_win("ZoneScenario", "swing", 0.3, None) == 0.55
    assert shrunk_p_win("TrendPullback", "swing", None, 100) == prior_trend()   # 0.505


def test_shrunk_formula(monkeypatch):
    # prior·k 명시 고정(default 변경에 안정적 — 공식 검증은 값과 무관)
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.40")   # 문헌값으로 고정(공식 검증용)
    monkeypatch.setenv("CRYPTO_EV_SHRINK_K", "40")
    monkeypatch.setenv("CRYPTO_EV_SHRINK_K_SCALP", "20")
    # raw 0.3, prior 0.55(revert), n=40, k=40(swing) → 0.55+(0.3-0.55)*40/80 = 0.425
    assert abs(shrunk_p_win("ZoneScenario", "swing", 0.3, 40) - 0.425) < 1e-9
    # n→∞ → raw
    assert abs(shrunk_p_win("ZoneScenario", "swing", 0.3, 1_000_000) - 0.3) < 1e-3
    # trend prior: raw 0.2, prior 0.40, n=10, k=20(scalp) → 0.40+(0.2-0.40)*10/30 = 0.333
    assert abs(shrunk_p_win("Scalp1m", "scalp", 0.2, 10) - (0.40 - 0.2/3)) < 1e-9


def test_shrunk_clamped():
    assert 0.0 < shrunk_p_win("X", "swing", 0.0, 100) < 1.0
    assert 0.0 < shrunk_p_win("X", "swing", 1.0, 100) < 1.0
    # 범위 밖 raw → prior (방어)
    assert shrunk_p_win("ZoneScenario", "swing", 1.5, 100) == 0.55
    assert shrunk_p_win("ZoneScenario", "swing", -0.1, 100) == 0.55


def test_shrink_k_by_style():
    # ⚠️ 임시 baseline(대표님 2026-07-05): 추세 스캘핑 미완성 조기차단 방지 → k 문헌(150/70) → 5000
    # 상향(raw 비중↓). 문헌값 복귀 = 알고리즘 완성 후(회귀가드 — 의도적 un-gate 명시).
    assert shrink_k("scalp") == 5000.0
    assert shrink_k("SCALP_3m") == 5000.0
    assert shrink_k("swing") == 5000.0
    assert shrink_k("") == 5000.0


def test_shrink_k_literature_value_via_env(monkeypatch):
    """문헌값(150/70) 복귀 경로 보존 — env override(임시 baseline 은 default 만)."""
    monkeypatch.setenv("CRYPTO_EV_SHRINK_K", "150")
    monkeypatch.setenv("CRYPTO_EV_SHRINK_K_SCALP", "70")
    assert shrink_k("swing") == 150.0
    assert shrink_k("scalp") == 70.0


def test_trend_scalp_ungate_baseline_default(monkeypatch):
    """⚠️ 회귀가드(대표님 2026-07-05 임시 un-gate): 추세 스캘핑 미완성 → 낮은 페이퍼 raw(≈0.36)로
    조기 차단 방지. **대표값 추세 scalp 엔진(Breakdown raw 0.36, n 큰 케이스)이 RR=1.0(Stage-1 중립)·
    RR=1.5 에서 EV 게이트 통과**함을 default env 로 고정. 나중에 문헌값(0.40/150/70) 복귀 시 이 테스트가
    깨지며 "의도적 baseline 이었음"을 명시(silent 회귀 방지). 공식 불변 — default 값만."""
    from trade.entry.entry_quality_score import is_negative_ev
    # Breakdown = 추세형(polarity SSOT). raw 0.36, n=47(현 페이퍼) 대표.
    p = shrunk_p_win("Breakdown", "scalp", 0.36, 47)
    assert p >= 0.50, f"trend scalp shrunk p_win={p:.4f} < 0.50 → RR=1.0 신호 차단됨(un-gate 실패)"
    # RR=1.0(scalp 신호 실제 방출 RR = Stage-1 breakeven)·RR=1.5(RR_TARGET) 둘 다 통과(-EV 아님)
    assert not is_negative_ev(1.0, p), "RR=1.0 추세 scalp 신호가 차단되면 안 됨(Stage-1 중립 baseline)"
    assert not is_negative_ev(1.5, p), "RR=1.5 추세 scalp 신호가 차단되면 안 됨"
    # 회귀형(revert)은 개방 유지(무영향 대조): breakeven 0.818 < 1.0
    p_rev = shrunk_p_win("FearGreedExtreme", "swing", 0.45, 30)
    assert not is_negative_ev(0.9, p_rev), "회귀형 rr=0.9 개방 유지(대표님 무이의)"


def test_shrink_k_negative_env_clamped(monkeypatch):
    """C3: 음수 k env → max(0,k) 클램프. 구: CRYPTO_EV_SHRINK_K=-81 & n=81 → nn+k=0 ZeroDivisionError."""
    monkeypatch.setenv("CRYPTO_EV_SHRINK_K", "-81")
    monkeypatch.setenv("CRYPTO_EV_SHRINK_K_SCALP", "-10")
    assert shrink_k("swing") == 0.0
    assert shrink_k("scalp") == 0.0
    # n=81, k=0 → prior+(raw−prior)*81/81 = raw (division-by-zero 미발생)
    assert abs(shrunk_p_win("ZoneScenario", "swing", 0.3, 81) - 0.3) < 1e-9


def test_env_override(monkeypatch):
    monkeypatch.setenv("CRYPTO_EV_PRIOR_TREND", "0.35")
    monkeypatch.setenv("CRYPTO_EV_PRIOR_REVERT", "0.50")
    monkeypatch.setenv("CRYPTO_EV_SHRINK_K", "30")
    assert prior_trend() == 0.35
    assert prior_revert() == 0.50
    assert shrink_k("swing") == 30.0


# ── Stage-2 P2: resolve_entry_p_win (engine_health TTL 캐시) + k 진단기 ──────────

import pytest

import trade.entry.win_prior as win_prior_mod
from trade.entry.win_prior import estimate_shrink_k_epv_vhm, resolve_entry_p_win


@pytest.fixture(autouse=True)
def _clear_pwin_cache():
    """스텁 payload 가 TTL 캐시로 타 테스트에 새는 것 방지(전후 격리)."""
    win_prior_mod._PWIN_CACHE.clear()
    yield
    win_prior_mod._PWIN_CACHE.clear()


def _stub_health(monkeypatch, payload, counter=None):
    """engine_health.compute_engine_health 스텁 + 캐시 격리."""
    win_prior_mod._PWIN_CACHE.clear()
    import trade.learn.engine_health as eh

    def _fake(venue, **kw):
        if counter is not None:
            counter.append(venue)
        return payload
    monkeypatch.setattr(eh, "compute_engine_health", _fake)


def test_resolve_entry_p_win_shrinks_from_health(monkeypatch):
    monkeypatch.setenv("CRYPTO_EV_SHRINK_K", "40")
    _stub_health(monkeypatch, {"ZoneScenario": {"n": 40, "win_rate": 0.3}})
    # prior 0.55(revert), raw 0.3, n 40, k 40 → 0.55 + (0.3−0.55)×40/80 = 0.425
    assert abs(resolve_entry_p_win("ZoneScenario", "swing") - 0.425) < 1e-9


def test_resolve_entry_p_win_fallback_to_prior(monkeypatch):
    _stub_health(monkeypatch, {})
    assert resolve_entry_p_win("ZoneScenario", "swing") == 0.55        # revert prior
    assert resolve_entry_p_win("TrendPullback", "swing") == prior_trend()  # trend prior(임시 0.505)


def test_resolve_entry_p_win_load_failure_fail_soft(monkeypatch):
    win_prior_mod._PWIN_CACHE.clear()
    import trade.learn.engine_health as eh

    def _boom(venue, **kw):
        raise RuntimeError("disk")
    monkeypatch.setattr(eh, "compute_engine_health", _boom)
    assert resolve_entry_p_win("ZoneScenario", "swing") == 0.55   # setup prior 폴백


def test_resolve_entry_p_win_ttl_cache(monkeypatch):
    calls: list = []
    _stub_health(monkeypatch, {"X": {"n": 10, "win_rate": 0.5}}, counter=calls)
    resolve_entry_p_win("X", "swing")
    resolve_entry_p_win("X", "swing")
    resolve_entry_p_win("Y", "scalp")
    assert len(calls) == 1, "TTL 내 재호출은 디스크 재읽기 금지"
    # TTL=0 → 매 호출 재로드
    monkeypatch.setenv("CRYPTO_EV_PWIN_CACHE_TTL_SEC", "0")
    win_prior_mod._PWIN_CACHE.clear()
    calls.clear()
    resolve_entry_p_win("X", "swing")
    resolve_entry_p_win("X", "swing")
    assert len(calls) == 2


def test_estimate_shrink_k_epv_vhm_synthetic():
    # 셀 (0.4,50)(0.5,50)(0.6,50): EPV=(0.24+0.25+0.24)/3, 표본분산 var=0.02/2(n_cells−1 분모),
    # mean(p(1−p)/n)=EPV/50 → VHM=var−EPV/50, k=EPV/VHM
    out = estimate_shrink_k_epv_vhm([(0.4, 50), (0.5, 50), (0.6, 50)])
    assert out["n_cells"] == 3
    epv = (0.24 + 0.25 + 0.24) / 3
    vhm = (0.02 / 2) - epv / 50   # 표본분산(n−1=2) — C2 편향보정
    assert abs(out["epv"] - epv) < 1e-12
    assert abs(out["vhm"] - vhm) < 1e-12
    assert abs(out["k"] - epv / vhm) < 1e-6


def test_estimate_shrink_k_homogeneous_cells_returns_none():
    # 동질 셀(전부 같은 p̂) → var 0 → VHM≤ε → k̂ 신뢰 불가 = None(C2 정직화, 구 2.4e8 오도 제거)
    out = estimate_shrink_k_epv_vhm([(0.5, 30), (0.5, 30), (0.5, 30)])
    assert out["k"] is None
    assert out["vhm"] <= 1e-9


def test_is_trend_following_fail_strict_on_ssot_error(monkeypatch):
    """C4: _TREND_FOLLOWING SSOT 조회 실패 시 fail-strict — trend prior 폴백(non-trend 완화 대신).

    구현: regime_side_gate import 를 실패시켜 except 경로 유도."""
    import builtins
    _orig_import = builtins.__import__

    def _boom(name, *a, **k):
        if name == "trade.execute.regime_side_gate":
            raise ImportError("simulated SSOT unavailable")
        return _orig_import(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", _boom)
    assert is_trend_following("AnyEngine") is True            # fail-strict = trend
    assert setup_win_prior("AnyEngine") == prior_trend()     # trend prior(임시 0.505)


def test_estimate_shrink_k_invalid_inputs():
    assert estimate_shrink_k_epv_vhm([]) == {"k": None, "epv": None, "vhm": None, "n_cells": 0}
    out = estimate_shrink_k_epv_vhm([(1.5, 10), (-0.1, 10), (0.5, 0), ("x", 5), (0.5, 20)])
    assert out["n_cells"] == 1   # 유효 셀 (0.5, 20) 만
    assert out["k"] is None      # n_cells<2 → 표본분산 정의불가 → None (C2)


# ── C6: 실 trade_log → build_learning_positions → engine_health → shrunk 통합 커버리지 ──


def _open_row(oid, signal, price=100.0, qty=2.0, sl=95.0, ts="2026-06-04T01:00:00+09:00"):
    return {
        "id": oid, "ts": ts, "symbol": "BTCUSDT", "side": "BUY",
        "direction": "LONG", "qty": qty, "price": price, "signal": signal, "note": "open",
        "pair_id": oid, "stop_loss": sl,
        "initial_entry_price": price, "initial_stop_loss": sl, "fee": 0.0,
        "trade_style": "swing",
    }


def _close_row(cid, oid, price, qty=2.0, ts="2026-06-04T02:00:00+09:00"):
    return {
        "id": cid, "ts": ts, "symbol": "BTCUSDT", "side": "SELL", "direction": "LONG",
        "qty": qty, "price": price, "note": "full_close", "pair_id": oid, "fee": 0.0,
    }


def test_resolve_entry_p_win_integration_real_trade_log(monkeypatch, tmp_path):
    """C6: 실 trade_log rows → reconstructor net-R → engine_health win_rate → resolve_entry_p_win
    이 **shrunk 값(prior 아님)** 을 반환. 실측혼합 경로 end-to-end 커버리지(구 0)."""
    import json
    import trade.learn.engine_health as eh
    import trade.entry.win_prior as wp

    # SL=95, entry=100 → 1R=5. 승리(price=105=+1R)·패배(price=95=−1R) 혼합.
    # ZoneScenario(revert prior 0.55) 엔진에 승 6 / 패 2 = raw win_rate 0.75, n=8.
    rows = []
    for i in range(6):   # 승리
        rows.append(_open_row(f"w{i}", "ZoneScenario"))
        rows.append(_close_row(f"wc{i}", f"w{i}", price=105.0))
    for i in range(2):   # 패배
        rows.append(_open_row(f"l{i}", "ZoneScenario"))
        rows.append(_close_row(f"lc{i}", f"l{i}", price=95.0))
    # conftest _isolate_ev_pwin_source 가 _eh._TRADE_LOG 를 이 tmp 경로로 redirect(같은 tmp_path).
    (tmp_path / "trade_log_isolated.json").write_text(json.dumps(rows), encoding="utf-8")
    assert eh._TRADE_LOG == tmp_path / "trade_log_isolated.json"   # 격리 경로 확인

    # 실 health 계산(스텁 아님). conftest 가 CRYPTO_LEARNING_VENUE=all(테스트 기본) → 전체 ledger.
    # resolve_entry_p_win → _load_engine_health_cached → compute_engine_health(None) 실경로 통과.
    monkeypatch.setenv("CRYPTO_EV_SHRINK_K", "8")   # k=8, n=8 → 실측 50% 반영
    wp._PWIN_CACHE.clear()
    health = eh.compute_engine_health(None)         # venue=None = 전체(reconstruct 성립)
    assert health.get("ZoneScenario", {}).get("n") == 8
    assert health["ZoneScenario"]["win_rate"] == 0.75

    p = resolve_entry_p_win("ZoneScenario", "swing")
    # prior 0.55(revert), raw 0.75, n 8, k 8 → 0.55 + (0.75−0.55)×8/16 = 0.65 (shrunk, prior 아님)
    assert abs(p - 0.65) < 1e-9
    assert p != prior_revert()   # prior 폴백이 아니라 실측 혼합 경로임을 확정


# ── scenario_type-aware prior (2026-07-15, quant REFUTE 봉합) ─────────────────────
def test_scenario_type_forces_trend_prior_for_misclassified_engine():
    """추세/모멘텀 아키타입(impulse/breakout/continuation/breakdown)은 engine is_trend_following
    오분류(revert 0.55 과대추정)를 우회하고 trend prior 확정."""
    from trade.strategy.scenario.types import (
        ST_IMPULSE_LONG, ST_BREAKOUT_RETEST_LONG,
        ST_TREND_CONTINUATION_SHORT, ST_SUPPORT_BREAKDOWN_SHORT,
    )
    # 이 엔진들은 is_trend_following=False → engine-only 는 revert(0.55) 과대추정
    for eng in ("VolatilityContraction", "LiquidityGap", "BullFlag", "AscendingTriangle"):
        assert is_trend_following(eng) is False
        assert setup_win_prior(eng) == prior_revert()
        for st in (ST_IMPULSE_LONG, ST_BREAKOUT_RETEST_LONG,
                   ST_TREND_CONTINUATION_SHORT, ST_SUPPORT_BREAKDOWN_SHORT):
            assert setup_win_prior(eng, st) == prior_trend()   # 아키타입이 trend prior 확정


def test_scenario_type_mr_sweep_empty_byte_identical():
    """MR/sweep(reversal)/빈값 scenario_type = engine 기반 유지(라이브 거동 불변 — override 는 추세 전용)."""
    from trade.strategy.scenario.types import (
        ST_MEAN_REVERSION, ST_SWEEP_RECLAIM_LONG, ST_OWN_LEVEL,
    )
    for eng in ("VWAPReclaim", "WyckoffSpring", "KeltnerRSI", "MomentumBurst"):
        base = setup_win_prior(eng)
        for st in (ST_MEAN_REVERSION, ST_SWEEP_RECLAIM_LONG, ST_OWN_LEVEL, ""):
            assert setup_win_prior(eng, st) == base


def test_shrunk_p_win_threads_scenario_type():
    """shrunk_p_win 이 scenario_type 을 prior 로 전달(raw 없음 → prior 직접 확인)."""
    from trade.strategy.scenario.types import ST_IMPULSE_LONG
    # raw None → prior. LiquidityGap engine-only=revert, impulse=trend.
    assert shrunk_p_win("LiquidityGap", "day", None, None) == prior_revert()
    assert shrunk_p_win("LiquidityGap", "day", None, None, ST_IMPULSE_LONG) == prior_trend()
