"""scripts/analyze_rvol_tod_observe.py — D3 rvol_tod observe 분석기.

핀(Codex S2 2026-06-11): per-scan 중복 봉을 1회만 카운트(unique bar-state) — raw line 카운트가
unique decision state 를 ~50x 과대계상하던 것(=enforce evidence 과장) 교정.
"""
from scripts.analysis import analyze_rvol_tod_observe as az


def _line(engine="DonchianVolumeBreakout", symbol="BTCUSDT", hour=16, wd="wd",
          avg20=100.0, tod=80.0, sample=288, last=90.0, mult=1.2,
          wba="True", wbt="False"):
    # wba=True/wbt=False = avg20 blocks, tod allows → tod LOOSER
    return (f"2026-06-11 10:00:00 [INFO] rvol_tod_observe engine={engine} symbol={symbol} "
            f"bucket=({hour}, '{wd}') avg20={avg20} tod={tod} sample={sample} last={last} "
            f"mult={mult} would_block_avg={wba} would_block_tod={wbt}\n")


def test_dedup_collapses_per_scan_repeats(tmp_path):
    log = tmp_path / "bot.log"
    # 같은 봉 3회 재스캔(동일 라인) + 다른 봉 1회(다른 last/baseline) → unique=2, raw=4.
    log.write_text(
        _line() * 3
        + _line(hour=1, avg20=200.0, tod=240.0, last=210.0, wba="False", wbt="True"))  # busy-hour STRICTER
    res = az.analyze([str(log)])
    assert res["raw_lines"] == 4
    assert res["total_events"] == 2          # dedup
    assert res["dedup_ratio"] == 2.0
    assert res["tod_looser"] == 1 and res["tod_stricter"] == 1
    assert res["looser_by_hour"] == {16: 1} and res["stricter_by_hour"] == {1: 1}


def test_empty_log_safe(tmp_path):
    log = tmp_path / "empty.log"
    log.write_text("no matching lines here\n")
    res = az.analyze([str(log)])
    assert res["total_events"] == 0 and res["raw_lines"] == 0
    assert res["tod_avg20_mean_ratio"] is None
