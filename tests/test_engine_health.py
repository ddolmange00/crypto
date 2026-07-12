"""Phase 4 (재설계) — EngineHealth net-R 권고 로직 단위 테스트.

build_learning_positions(reconstructor)를 stub 으로 대체해 suppress/watch/keep 임계만 검증.
"""
from types import SimpleNamespace

import trade.learn.engine_health as eh


def _pos(signal, net_r, opener_id=""):
    return SimpleNamespace(signal=signal, r_multiple_net=net_r, opener_id=opener_id)


def _patch_positions(monkeypatch, positions):
    import trade.learn.position_reconstructor as pr
    monkeypatch.setattr(pr, "build_learning_positions", lambda *a, **k: positions)
    # trade_log 비어도 동작하게 trades 직접 주입(아래 호출이 trades= 로 우회)


def test_suppress_when_below_floor_and_enough_n(monkeypatch):
    _patch_positions(monkeypatch, [_pos("Bleeder", -0.3) for _ in range(20)])
    h = eh.compute_engine_health("paper", min_n=20, net_r_floor=-0.10, trades=[{"x": 1}])
    assert h["Bleeder"]["recommendation"] == "suppress"
    assert h["Bleeder"]["n"] == 20
    assert h["Bleeder"]["net_r_mean"] == -0.3


def test_watch_when_negative_but_small_sample(monkeypatch):
    _patch_positions(monkeypatch, [_pos("Small", -0.3) for _ in range(5)])
    h = eh.compute_engine_health("paper", min_n=20, net_r_floor=-0.10, trades=[{"x": 1}])
    assert h["Small"]["recommendation"] == "watch"  # n<min_n → suppress 아님


def test_keep_when_positive(monkeypatch):
    _patch_positions(monkeypatch, [_pos("Winner", +0.2) for _ in range(25)])
    h = eh.compute_engine_health("paper", min_n=20, net_r_floor=-0.10, trades=[{"x": 1}])
    assert h["Winner"]["recommendation"] == "keep"
    assert h["Winner"]["win_rate"] == 1.0


def test_above_floor_not_suppressed(monkeypatch):
    # mean -0.05 > floor -0.10 → suppress 아님(watch — 음수지만 floor 위)
    _patch_positions(monkeypatch, [_pos("Mild", -0.05) for _ in range(30)])
    h = eh.compute_engine_health("paper", min_n=20, net_r_floor=-0.10, trades=[{"x": 1}])
    assert h["Mild"]["recommendation"] == "watch"


def test_suppress_candidates_ordered_by_bleed(monkeypatch):
    positions = ([_pos("BigBleed", -0.5) for _ in range(20)]
                 + [_pos("SmallBleed", -0.15) for _ in range(20)]
                 + [_pos("Good", +0.3) for _ in range(20)])
    _patch_positions(monkeypatch, positions)
    cands = eh.suppress_candidates("paper", min_n=20, net_r_floor=-0.10, trades=[{"x": 1}])
    assert cands == ["BigBleed", "SmallBleed"]  # 출혈 큰 순, Good 제외


def test_empty_trades_yields_empty(monkeypatch):
    h = eh.compute_engine_health("paper", trades=[])
    assert h == {}


def test_scenario_timed_separated_by_source_engine_name(monkeypatch):
    """zone scenario-timed 진입은 engine_name='ZoneScenario'(source 분리)라 원 엔진 net-R 비오염 (Codex S1)."""
    positions = ([_pos("Breakdown", -0.3, opener_id="imm1"),
                  _pos("Breakdown", -0.3, opener_id="imm2"),
                  _pos("ZoneScenario", +0.5, opener_id="scn1")])  # scenario-timed = 별도 signal
    _patch_positions(monkeypatch, positions)
    h = eh.compute_engine_health("paper", min_n=1, net_r_floor=-0.10, trades=[{"x": 1}])
    # 원 엔진은 즉시진입 2건만(−0.3×2), scenario 는 ZoneScenario 로 분리(원 엔진 비오염)
    assert h["Breakdown"]["n"] == 2 and h["Breakdown"]["net_r_mean"] == -0.3
    assert "ZoneScenario" in h and h["ZoneScenario"]["n"] == 1
    assert h["ZoneScenario"]["net_r_mean"] == 0.5


def _pos_se(signal, source_engine, net_r, opener_id=""):
    return SimpleNamespace(signal=signal, source_engine=source_engine,
                           r_multiple_net=net_r, opener_id=opener_id)


def test_ld_keying_source_engine_priority(monkeypatch):
    """W4 L-D pin: 시나리오 발화(signal='ZoneScenario', source_engine=원엔진) 실측은 원엔진
    키로 귀속(소비자 resolve_entry_p_win 이 원엔진 조회 — data_rollup 동형). source_engine
    미보존 레거시(orphan)는 signal 폴백(무해 잔존)."""
    positions = [
        _pos_se("ZoneScenario", "TrendPullback", +1.0, opener_id="s1"),  # stamped → 원엔진
        _pos_se("ZoneScenario", "", -1.0, opener_id="s2"),               # orphan → 폴백
        _pos_se("Breakdown", "", +0.5, opener_id="d1"),                  # direct
    ]
    _patch_positions(monkeypatch, positions)
    h = eh.compute_engine_health("paper", min_n=1, net_r_floor=-0.10, trades=[{"x": 1}])
    assert h["TrendPullback"]["n"] == 1 and h["TrendPullback"]["net_r_mean"] == 1.0
    assert h["ZoneScenario"]["n"] == 1 and h["ZoneScenario"]["net_r_mean"] == -1.0
    assert h["Breakdown"]["n"] == 1
