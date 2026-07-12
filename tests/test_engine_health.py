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


def test_signal_keying_orphan_fallback_when_no_source_engine(monkeypatch):
    """W4 L-D orphan 폴백 계약 pin(구 'scenario 분리' 계약은 L-D 로 폐기 — engine_health.py:75-80).

    ⚠️ 이 테스트는 **source_engine 미보존(orphan)** 케이스만 검증한다: _pos() fixture 는
    source_engine 속성이 없어 keying=`source_engine or signal` 이 signal 로 폴백한다(하위호환).
    현행 라이브 데이터는 opener 에 source_engine 을 스탬프하므로(position_reconstructor.py:440,618)
    시나리오 발화는 원엔진으로 pooling 된다 — 그 계약은 test_ld_keying_source_engine_priority 가 pin.
    즉 여기서 'ZoneScenario' 가 분리되는 건 원엔진 비오염 가드가 아니라 orphan 폴백일 뿐이다."""
    positions = ([_pos("Breakdown", -0.3, opener_id="imm1"),
                  _pos("Breakdown", -0.3, opener_id="imm2"),
                  _pos("ZoneScenario", +0.5, opener_id="scn1")])  # orphan(source_engine 미보존)
    _patch_positions(monkeypatch, positions)
    h = eh.compute_engine_health("paper", min_n=1, net_r_floor=-0.10, trades=[{"x": 1}])
    # source_engine 부재 → signal 폴백: Breakdown 2건·ZoneScenario 1건으로 분리(폴백 결과)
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
