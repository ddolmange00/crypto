"""crypto_research.ladder_daily (PLAN I33 C90-02): the D-1 daily log-return measure over synthetic kernel
replay lines — calendar-day denominator (no-trade days count), bankruptcy as a terminal −∞ outcome, a
missing midnight mark as an error, bound direction and location equivariance of the block bootstrap,
and the pooled equal-weight average."""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np
import pytest

from crypto_research import ladder_daily as ld

E16 = 10**16
DAY_US = 86_400_000_000
# 2026-08-20T15:00:00Z = KST 2026-08-21 00:00.
FIRST_MIDNIGHT_US = 1_787_238_000_000_000
INIT = 10_000.0


def _money(value: float) -> str:
    return str(round(value * E16))


def _run_lines(
    name: str,
    symbol: str,
    equities: list[float],
    campaigns: list[tuple[float, float]] = (),
    bankrupt_from: int | None = None,
    fees: float = 0.0,
    turnover: float = 0.0,
    funding: float = 0.0,
) -> list[dict]:
    header = {
        "schema": ld.RUN_SCHEMA,
        "run_id": "t",
        "run_name": name,
        "symbol": symbol,
        "equity_init_e16": _money(INIT),
        "from_us": FIRST_MIDNIGHT_US,
        "to_us": FIRST_MIDNIGHT_US + (len(equities) - 1) * DAY_US,
    }
    days = []
    for index, equity in enumerate(equities):
        bankrupt = bankrupt_from is not None and index >= bankrupt_from
        days.append(
            {
                "schema": ld.DAY_SCHEMA,
                "run_name": name,
                "symbol": symbol,
                "kst_date": f"day{index}",
                "at_us": FIRST_MIDNIGHT_US + index * DAY_US,
                "equity_e16": _money(equity),
                "bankrupt": bankrupt,
            }
        )
    campaign_lines = [
        {
            "schema": ld.CAMPAIGN_SCHEMA,
            "run_name": name,
            "symbol": symbol,
            "filled": True,
            "realized_e16": _money(realized),
            "fees_e16": _money(fee),
        }
        for realized, fee in campaigns
    ]
    summary = {
        "schema": ld.SUMMARY_SCHEMA,
        "run_name": name,
        "symbol": symbol,
        "fees_e16": _money(fees),
        "funding_e16": _money(funding),
        "funding_settlements": 3 if funding else 0,
        "funding_fallback_settlements": 1 if funding else 0,
        "turnover_notional_e16": _money(turnover),
        "fills": 2 * len(campaigns),
        "final_equity_e16": _money(equities[-1]),
    }
    return [header, *days, *campaign_lines, summary]


def _write(tmp_path: Path, lines: list[dict]) -> Path:
    path = tmp_path / "kernel.jsonl"
    path.write_text("".join(json.dumps(line) + "\n" for line in lines), encoding="utf-8")
    return path


def test_calendar_day_denominator_counts_no_trade_days(tmp_path: Path) -> None:
    equities = [INIT] * 10
    equities[3] = INIT * 1.10  # one trade on day 3 …
    equities[4:] = [INIT * 1.10] * 6  # … then flat
    equities[7:] = [INIT * 1.10 * 0.95] * 3  # one trade on day 7
    path = _write(
        tmp_path,
        _run_lines("t/BTC", "BTC", equities, campaigns=[(1000.0, 5.0), (-500.0, 5.0)], fees=10.0, turnover=40_000.0, funding=-2.5),
    )
    report = ld.build_report(path)
    btc = report.symbols[0]
    assert btc.series.n_days == 9  # 10 midnight marks → 9 calendar days, 7 of them without a trade
    expected_mean = (math.log(1.10) + math.log(0.95)) / 9
    assert btc.series.mean_log == pytest.approx(expected_mean)
    assert btc.series.daily_geometric_mean == pytest.approx(math.expm1(expected_mean))
    assert btc.series.positive_days == 1
    assert btc.trades == 2
    assert btc.trades_per_day == pytest.approx(2 / 9)
    assert btc.gross_profit == pytest.approx(1000.0)
    assert btc.fees_to_gross_profit == pytest.approx(0.01)
    assert btc.turnover == pytest.approx(4.0)
    assert btc.funding_total == pytest.approx(-2.5)
    assert (btc.funding_settlements, btc.funding_fallback_settlements) == (3, 1)
    assert "1 fallback" in ld.build_text(report)
    assert btc.series.max_drawdown == pytest.approx(0.05)
    assert btc.series.ruin is False
    assert report.pooled is None


def test_bankruptcy_is_a_terminal_minus_infinity_never_a_finite_penalty(tmp_path: Path) -> None:
    equities = [INIT, INIT * 1.01, INIT * 0.5, 0.0, 0.0, 0.0]
    path = _write(tmp_path, _run_lines("t/ETH", "ETH", equities, bankrupt_from=3))
    report = ld.build_report(path)
    series = report.symbols[0].series
    assert series.ruin is True
    assert series.n_days == 3  # the ruin day is the last counted day
    assert series.mean_log == -math.inf
    assert series.lower_bound_auto == -math.inf
    assert series.lower_bound_half_block == -math.inf
    assert series.lower_bound_double_block == -math.inf
    assert series.lower_bound_hac_t == -math.inf
    assert series.max_drawdown == 1.0
    assert series.ruin_day == "2026-08-24"
    text = ld.build_text(report)
    assert "RUIN" in text
    assert '"-inf"' in ld.report_to_json(report)


def test_missing_midnight_mark_is_an_error_not_a_zero(tmp_path: Path) -> None:
    lines = _run_lines("t/SOL", "SOL", [INIT, INIT * 1.01, INIT * 1.02, INIT * 1.03])
    gapped = [line for line in lines if not (line["schema"] == ld.DAY_SCHEMA and line["kst_date"] == "day2")]
    with pytest.raises(ld.LadderError, match="2 days apart"):
        ld.build_report(_write(tmp_path, gapped))
    unmarked = _run_lines("t/SOL", "SOL", [INIT, INIT * 1.01, INIT * 1.02])
    unmarked[2]["equity_e16"] = None
    with pytest.raises(ld.LadderError, match="no equity mark"):
        ld.build_report(_write(tmp_path, unmarked))
    incomplete = _run_lines("t/SOL", "SOL", [INIT, INIT * 1.01])[:-1]
    with pytest.raises(ld.LadderError, match="no summary line"):
        ld.build_report(_write(tmp_path, incomplete))


def test_block_bootstrap_bound_direction_monotonicity_and_shift() -> None:
    rng = np.random.default_rng(7)
    x = rng.normal(loc=0.002, scale=0.02, size=400)
    block = ld.politis_white_block_length(x)
    assert 1.0 <= block <= math.ceil(min(3 * math.sqrt(400), 400 / 3))
    bound = ld.bootstrap_lower_bound(x, block, ld.ALPHA)
    assert bound < x.mean()
    looser = ld.bootstrap_lower_bound(x, block, 0.05)
    assert bound <= looser < x.mean(), "a smaller α gives a lower bound"
    shifted = ld.bootstrap_lower_bound(x + 0.01, block, ld.ALPHA)
    assert shifted == pytest.approx(bound + 0.01, abs=1e-12), "fixed seed: the bound is location-equivariant"
    hac, bandwidth = ld.newey_west_lower_bound(x, ld.ALPHA)
    assert hac < x.mean()
    assert bandwidth == math.floor(4 * (400 / 100) ** (2 / 9))
    # A persistent series gets a longer block than white noise of the same length.
    persistent = np.empty(400)
    persistent[0] = 0.0
    for index in range(1, 400):
        persistent[index] = 0.8 * persistent[index - 1] + rng.normal(scale=0.01)
    assert ld.politis_white_block_length(persistent) > ld.politis_white_block_length(rng.normal(size=400))
    # Same input, same seed → same bound (the report is a function of the file alone).
    assert ld.bootstrap_lower_bound(x, block, ld.ALPHA) == bound


def test_pooled_is_the_equal_weight_average_of_daily_log_returns(tmp_path: Path) -> None:
    btc = [INIT, INIT * 1.02, INIT * 1.02, INIT * 1.01, INIT * 1.03, INIT * 1.03]
    eth = [INIT, INIT * 0.99, INIT * 1.00, INIT * 1.00, INIT * 1.02, INIT * 1.05]
    lines = _run_lines("t/BTC", "BTC", btc) + _run_lines("t/ETH", "ETH", eth)
    report = ld.build_report(_write(tmp_path, lines))
    assert report.pooled is not None
    assert report.pooled.label == ld.POOLED_LABEL
    expected = (np.diff(np.log(btc)) + np.diff(np.log(eth))) / 2
    assert report.pooled.n_days == 5
    assert report.pooled.mean_log == pytest.approx(float(expected.mean()))
    assert "standalone_equal_weight" in ld.build_text(report)
    # A ruin in one symbol is −∞ for the pool from that day on.
    ruined = _run_lines("t/BTC", "BTC", btc) + _run_lines("t/ETH", "ETH", [INIT, INIT, INIT, 0.0, 0.0, 0.0], bankrupt_from=3)
    pooled = ld.build_report(_write(tmp_path, ruined)).pooled
    assert pooled is not None and pooled.ruin and pooled.n_days == 3


def test_cli_writes_json_and_returns_2_on_a_bad_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    path = _write(tmp_path, _run_lines("t/XRP", "XRP", [INIT, INIT * 1.01, INIT * 1.02, INIT * 1.00]))
    out = tmp_path / "report.json"
    assert ld.main(["--input", str(path), "--json", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["symbols"][0]["series"]["n_days"] == 3
    assert "XRP" in capsys.readouterr().out
    bad = tmp_path / "bad.jsonl"
    bad.write_text("{}\n", encoding="utf-8")
    assert ld.main(["--input", str(bad)]) == 2
