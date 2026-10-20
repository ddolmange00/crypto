"""JSONL (``crypto-runtime liqmap dump``) → desk heat-map grid conversion; no exe, synthetic rows."""

import importlib.util
from pathlib import Path
import sys

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/ops/crypto_liq_heatmap.py"
SPEC = importlib.util.spec_from_file_location("crypto_liq_heatmap", SCRIPT)
heat = importlib.util.module_from_spec(SPEC)
sys.modules[SPEC.name] = heat
SPEC.loader.exec_module(heat)

H = 3_600_000_000
E8 = 100_000_000


def _row(at_h, avail_h, width, bins, ref=100, epoch_h=0):
    return {"at_us": at_h * H, "available_at_us": avail_h * H, "epoch_us": epoch_h * H, "bucket_width_e8": width * E8,
            "ref_px_e8": ref * E8,
            "bins": [[lo * E8, hi * E8, str(int(l * E8)), str(int(s * E8))] for lo, hi, l, s in bins]}


def test_rebin_conserves_mass_with_overlap_and_clipping():
    long_, short, cl, cs = heat.rebin([[90 * E8, 100 * E8, str(1000 * E8), str(10 * E8)],
                                      [0, 10 * E8, str(7 * E8), "0"]], lo=95, step=2.0, n=10)
    assert sum(long_) + cl == pytest.approx(1007)
    assert sum(short) + cs == pytest.approx(10)
    assert cl == pytest.approx(500 + 7)  # half of the first bin below the grid, all of the second
    assert long_[0] == pytest.approx(200) and long_[2] == pytest.approx(100)


def test_build_grid_fixed_axis_staleness_and_downsample():
    rows = [_row(h, h, 2 if h < 3 else 3, [(80, 90, 50, 0), (110, 116, 0, 40)], ref=100 + h % 2, epoch_h=h // 3)
            for h in range(6)]
    rows.append(_row(6, 5, 3, [(80, 90, 999, 999)]))  # frozen repeat after the inputs stopped
    rows.append({"schema": "summary", "lines": 7})
    grid = heat.build_grid(rows, window_days=1, max_cols=3, max_rows=20, span=0.15)
    assert grid["lake_end"] == 5 * 3600
    assert grid["times"] == [h * 3600 for h in (1, 3, 5)]  # 6 fresh rows → 3 columns of 2, frozen row dropped
    assert grid["step_minutes"] == 120
    assert len(grid["prices"]) <= 20 and all(len(c) == len(grid["prices"]) for c in grid["long"] + grid["short"])
    assert grid["price_lo"] <= 100 * 0.85 and grid["price_hi"] >= 101 * 1.15
    assert grid["prices"][1] - grid["prices"][0] == pytest.approx(grid["bin_px"])
    assert grid["epoch_end"] == 3600
    for c in range(3):  # per-column mass: grid + mean clipped = source totals
        assert sum(grid["long"][c]) + grid["clipped_long"] == pytest.approx(50, rel=1e-3)
        assert sum(grid["short"][c]) + grid["clipped_short"] == pytest.approx(40, rel=1e-3)
    assert 999 not in [v for c in grid["long"] for v in c]


def test_build_grid_without_rows_is_none():
    assert heat.build_grid([{"schema": "summary"}]) is None
