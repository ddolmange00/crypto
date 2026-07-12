"""scripts/analyze_macro_regime_transitions.py — R4-② 전이 분석기 + dwell 시뮬레이션."""
from datetime import datetime, timedelta

from scripts.analysis import analyze_macro_regime_transitions as az


def _t(mins):
    return datetime(2026, 1, 1, 0, 0, 0) + timedelta(minutes=mins)


def test_simulate_dwell_suppresses_rapid_flips():
    # timeline[0]=seed(ON@0). 5/10분 whipsaw → 15m dwell: OFF@5 보류(held ON), ON@10 ==held skip.
    timeline = [(_t(0), "ON"), (_t(5), "OFF"), (_t(10), "ON")]
    assert az._simulate_dwell(timeline, 15) == 0     # seed ON 유지, 전부 보류/무변경
    assert az._simulate_dwell(timeline, 0) == 2      # dwell 0 → seed 이후 2변경 전부 수용


def test_simulate_dwell_accepts_spaced_flips():
    # seed ON@0; 20분 후 OFF(경과 수용), 40분 후 ON(20분 경과 수용) = 2변경 수용.
    timeline = [(_t(0), "ON"), (_t(20), "OFF"), (_t(40), "ON")]
    assert az._simulate_dwell(timeline, 15) == 2


def test_simulate_dwell_same_label_not_flip():
    # seed ON@0; ON@5 동일(무변경); OFF@20 경과 수용 = 1.
    timeline = [(_t(0), "ON"), (_t(5), "ON"), (_t(20), "OFF")]
    assert az._simulate_dwell(timeline, 15) == 1


def test_analyze_parses_and_simulates(tmp_path):
    log = tmp_path / "bot.log"
    log.write_text(
        "2026-01-01 00:00:00 [INFO] trade.observe.macro_regime_provider: macro_regime_transition "
        "from=INIT to=ON raw=ON hyst=0m reasons=-\n"
        "2026-01-01 00:05:00 [INFO] trade.observe.macro_regime_provider: macro_regime_transition "
        "from=ON to=OFF raw=OFF hyst=0m reasons=vix\n"
        "2026-01-01 00:10:00 [INFO] trade.observe.macro_regime_provider: macro_regime_transition "
        "from=OFF to=ON raw=ON hyst=0m reasons=-\n")
    res = az.analyze([str(log)])
    assert res["raw_flips"] == 2                      # seed(INIT) 제외, 2변경
    # 15m dwell: seed ON@0 → OFF@5 보류, ON@10 무변경 = 둘 다 억제 → suppressed 2 (Codex S2 교정)
    assert res["dwell_simulation"]["15m"]["suppressed"] == 2


def test_empty_log_safe(tmp_path):
    log = tmp_path / "empty.log"
    log.write_text("nothing here\n")
    res = az.analyze([str(log)])
    assert res["raw_flips"] == 0 and res["raw_flips_per_hour"] is None
