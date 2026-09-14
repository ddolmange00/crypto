"""S10 runner contracts; synthetic in-memory rows and isolated temporary outputs only."""
from __future__ import annotations

import json
import math
import random
from dataclasses import asdict, replace
from datetime import date, datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from auto_trade.research.learn.acceptance import AcceptanceSpec
from auto_trade.research.learn.cross_symbol_predictive import CrossSymbolRefused
from auto_trade.market_data.models import CandleBar, MarketRegime, Timeframe
from auto_trade.market_data.market_view import build_market_view_input
from auto_trade.research.replay.dataset import DatasetFile, DatasetManifest, DatasetSpec, FileStatus
from scripts.analysis import rs_leadlag_study as study

START = datetime(2024, 1, 1, tzinfo=timezone.utc)
HOUR = timedelta(hours=1)
SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT")


def _bars(count=160, seed=1, flat=False):
    rng = random.Random(seed)
    price = 100.0
    bars = []
    for index in range(count):
        closing = price if flat else price * math.exp(rng.gauss(0.0, 0.004))
        bars.append(CandleBar(
            open_time=START + index * HOUR, close_time=START + (index + 1) * HOUR - timedelta(milliseconds=1),
            open=price, high=price if flat else max(price, closing) * 1.002,
            low=price if flat else min(price, closing) * 0.998,
            close=closing, volume=1.0,
        ))
        price = closing
    return bars


def _manifest(symbol="BTCUSDT", *, missing=(), unlisted=()):
    spec = DatasetSpec(symbol=symbol, start_date=date(2024, 1, 1),
                       end_date=date(2024, 1, 8), intervals=("1h",))
    planned = [entry for entry in spec.plan() if entry.series == "klines"]
    files = tuple(DatasetFile(**asdict(entry), status=FileStatus.MISSING if index in missing else FileStatus.PRESENT,
                              sha256="" if index in missing else "a" * 64, size_bytes=0 if index in missing else 1)
                  for index, entry in enumerate(planned) if index not in unlisted)
    return DatasetManifest(dataset_id=spec.dataset_id, symbol=symbol, start_date=spec.start_date,
                           end_date=spec.end_date, intervals=spec.intervals, files=files)


def test_flat_bar_producer_matches_live_none_denominator():
    bars = _bars(flat=True)
    inputs = {symbol: study._market_view_inputs(bars, symbol) for symbol in SYMBOLS}
    coordinate = bars[-1].close_time
    facts = study.build_range_vol_facts(bars)
    snapshot = SimpleNamespace(
        symbol="ETHUSDT", coherent_watermark=coordinate,
        candles={Timeframe.H1: bars}, range_vol_facts={Timeframe.H1: facts},
        market_conditions=SimpleNamespace(primary_regime=MarketRegime.RANGE),
        bar_flow_facts={}, trend_facts={},
    )
    assert facts.gk_vol == 0.0
    assert build_market_view_input(snapshot).gk_vol is None
    assert inputs["ETHUSDT"][coordinate].gk_vol is None
    signals, reasons = study._orientation_signals(inputs, anchor="BTCUSDT", coordinates=[coordinate])
    assert signals == {}
    assert reasons["reading_absent"] > 0


@pytest.mark.parametrize("future", ["append", "mutation"])
def test_past_features_and_orientation_are_invariant_under_future_changes(future):
    original = {symbol: _bars(90, seed=index) for index, symbol in enumerate(SYMBOLS)}
    cutoff = original["BTCUSDT"][59].close_time
    before = {symbol: study._market_view_inputs(bars[:60], symbol) for symbol, bars in original.items()}
    after = {}
    for symbol, bars in original.items():
        if future == "mutation":
            bars = [bar if bar.close_time <= cutoff else replace(
                bar, open=bar.open * 3, high=bar.high * 3, low=bar.low * 3, close=bar.close * 3,
            ) for bar in bars]
        after[symbol] = study._market_view_inputs(bars, symbol)
        assert {at: value for at, value in after[symbol].items() if at <= cutoff} == before[symbol]
    coordinates = sorted(before["BTCUSDT"])
    assert study._orientation_signals(after, anchor="BTCUSDT", coordinates=coordinates) == study._orientation_signals(
        before, anchor="BTCUSDT", coordinates=coordinates,
    )


def test_actual_used_days_do_not_expand_to_declared_span_or_across_gaps():
    coordinates = [START + index * HOUR for index in range(24)]
    coordinates += [START + timedelta(days=365) + index * HOUR for index in range(24)]
    coverage = study._used_coverage(coordinates, step=HOUR)
    assert coverage["calendar_days"] == 2
    assert coverage["missing_coordinates"] == 364 * 24
    assert study._calendar_days(coordinates[-3:], step=HOUR) == 0


def test_manifest_plan_reports_both_unlisted_and_explicit_missing_partitions():
    manifest = _manifest(missing=(2,), unlisted=(4,))
    coverage = study._manifest_coverage(manifest, ["1h"])["1h"]
    expected = [entry for entry in DatasetSpec(symbol=manifest.symbol, start_date=manifest.start_date,
                end_date=manifest.end_date, intervals=manifest.intervals).plan() if entry.series == "klines"]
    assert coverage["expected_partitions"] == 8
    assert coverage["present_partitions"] == 6
    assert coverage["declared_missing_partitions"] == [expected[2].relative_path]
    assert coverage["unlisted_partitions"] == [expected[4].relative_path]
    assert not coverage["complete"]
    assert study._manifest_coverage(_manifest(), ["1h"])["1h"]["complete"]


def _synthetic_runner(monkeypatch, tmp_path):
    manifests = {symbol: _manifest(symbol) for symbol in SYMBOLS}
    handles = tuple(study.DatasetHandle(symbol, tmp_path / symbol, manifest.dataset_id,
                    manifest.digest, manifest.start_date.isoformat(), manifest.end_date.isoformat(), 8, 0)
                    for symbol, manifest in manifests.items())
    monkeypatch.setattr(study, "_discover_datasets", lambda root, symbols: handles)
    monkeypatch.setattr(study, "load_dataset", lambda path: SimpleNamespace(manifest=manifests[path.name]))
    rows = {}
    for index, symbol in enumerate(SYMBOLS):
        rows[symbol] = [(int((bar.open_time - study.EPOCH).total_seconds() * 1000),
                         bar.open, bar.high, bar.low, bar.close, bar.volume,
                         int((bar.close_time - study.EPOCH).total_seconds() * 1000)) for bar in _bars(seed=index)]
    monkeypatch.setattr(study, "_kline_rows", lambda loaded, symbol, interval: rows[symbol])
    monkeypatch.setattr(study, "_code_digest", lambda: "b" * 64)
    monkeypatch.setattr(study, "_rss_mb", lambda: None)
    monkeypatch.setattr(study, "DEFAULT_RS_HORIZONS", (1, 4))
    monkeypatch.setattr(study, "DEFAULT_LAG_GRID", {"1h": (0, 1)})
    monkeypatch.setattr(study, "DEFAULT_LL_RESAMPLES", {"1h": 100})
    monkeypatch.setattr(study, "TAIL_TARGET", 1)
    return ["--out", str(tmp_path), "--datasets-root", str(tmp_path / "unused"),
            "--intervals", "1h", "--rs-resamples", "20", "--stage2-block-draw-budget", "0"]


def test_runner_smoke_reports_used_coverage_and_splits_two_tail_budget(monkeypatch, tmp_path):
    argv = _synthetic_runner(monkeypatch, tmp_path)
    assert study.main(argv + ["--max-coordinates", "8"]) == 0
    document = json.loads(next(tmp_path.glob("rs_leadlag_study_*.json")).read_text(encoding="utf-8"))
    assert document["acceptance"]["produced"]["calendar_days"] == 0
    assert document["acceptance"]["disposition"] == "inconclusive"
    assert document["scope"]["smoke_only"] and not document["scope"]["full_period_coverage"]
    assert document["verdict"]["conditional_tilt_r"] == 0.0
    assert document["h_ll"]["tested_cells"] * 2 * document["h_ll"]["family_alpha"] == pytest.approx(0.0125)
    assert document["h_ll"]["stage1_alpha"] == pytest.approx(0.0125 / 2)
    assert document["h_rs"]["horizons"][0]["ic"]["resolution_sufficient"] is False


def test_runner_records_gap_refusal_and_continues_other_intervals_without_shrinking_family(monkeypatch, tmp_path):
    argv = _synthetic_runner(monkeypatch, tmp_path)
    monkeypatch.setattr(study, "DEFAULT_LAG_GRID", {"1h": (0, 1), "5m": (0, 1)})
    monkeypatch.setattr(study, "DEFAULT_LL_RESAMPLES", {"1h": 100, "5m": 100})
    original = study.synchronized_step_returns
    def gapped(*args, **kwargs):
        coordinates, rows = original(*args, **{**kwargs, "step": HOUR})
        if kwargs["step"] == HOUR:
            return coordinates[:80] + coordinates[81:], rows[:80] + rows[81:]
        return tuple(START + index * kwargs["step"] for index in range(len(rows))), rows
    monkeypatch.setattr(study, "synchronized_step_returns", gapped)
    original_grid = study.lagged_correlation_grid
    def grid(*args, **kwargs):
        assert kwargs["step"] == timedelta(minutes=5), "gapped H1 reached sampler"
        return original_grid(*args, **kwargs)
    monkeypatch.setattr(study, "lagged_correlation_grid", grid)
    assert study.main(argv + ["--intervals", "1h,5m"]) == 0
    document = json.loads(next(tmp_path.glob("rs_leadlag_study_*.json")).read_text(encoding="utf-8"))
    ll = document["h_ll"]
    assert ll["tested_cells"] == 6
    assert ll["family_alpha"] == pytest.approx(0.0125 / (6 * 2))
    refused, computed = ll["intervals"]
    assert refused["disposition"] == "INCONCLUSIVE"
    assert "irregular panel" in refused["refusal"]
    assert refused["available_coverage"]["missing_coordinates"] == 1
    assert refused["used_coverage"]["coordinates"] == 0
    assert computed["disposition"] == "COMPUTED"
    assert computed["used_coverage"]["coordinates"] > 0
    for symbol in SYMBOLS[1:]:
        readings = refused["symbols"][symbol]["residual_lags"]
        assert [reading["lag"] for reading in readings] == [0, 1]
        assert all(reading["disposition"] == "INCONCLUSIVE" and reading["resamples_used"] == 0 for reading in readings)
        assert computed["symbols"][symbol]["residual_lags"][1]["point"] is not None


def test_budget_changes_trial_and_result_identity_without_overwriting(monkeypatch, tmp_path):
    argv = _synthetic_runner(monkeypatch, tmp_path) + ["--max-coordinates", "8"]
    legacy = tmp_path / "rs_leadlag_study.json"
    legacy.write_text("prior dirty result", encoding="utf-8")
    assert study.main(argv) == 0
    first_path = next(tmp_path.glob("rs_leadlag_study_*.json"))
    first_bytes = first_path.read_bytes()
    assert study.main(argv + ["--stage2-block-draw-budget", "1"]) == 0
    paths = list(tmp_path.glob("rs_leadlag_study_*.json"))
    assert len(paths) == 2
    documents = [json.loads(path.read_text(encoding="utf-8")) for path in paths]
    assert documents[0]["digests"]["config"] != documents[1]["digests"]["config"]
    assert {row["trial_id"] for row in documents[0]["trials"]}.isdisjoint(
        row["trial_id"] for row in documents[1]["trials"])
    with pytest.raises(FileExistsError):
        study.main(argv)
    assert first_path.read_bytes() == first_bytes
    assert legacy.read_text(encoding="utf-8") == "prior dirty result"


def test_imported_behavior_source_changes_code_digest(monkeypatch, tmp_path):
    source = tmp_path / "src"
    package = source / "auto_trade"
    package.mkdir(parents=True)
    behavior = package / "market_view.py"
    behavior.write_text("RS_HORIZON_BARS = (1, 4)\n", encoding="utf-8")
    monkeypatch.setattr(study, "SOURCE_ROOT", source)
    before = study._code_digest()
    behavior.write_text("RS_HORIZON_BARS = (1, 8)\n", encoding="utf-8")
    assert study._code_digest() != before


@pytest.mark.parametrize("axis", ["code", "data"])
def test_code_and_data_changes_create_distinct_trials_and_results(axis, tmp_path):
    document = {"digests": {"code": "c" * 64, "data": "d" * 64, "config": "e" * 64},
                "h_rs": {"grid_size": 6, "family_alpha": 0.0125 / 6},
                "h_ll": {"tested_cells": 48, "family_alpha": 0.0125 / 96}}
    spec = AcceptanceSpec.stage_one_default()
    first = study._record_trials(tmp_path, document, spec)
    path = study._write_result(tmp_path, document, spec)
    original = path.read_bytes()
    document["digests"][axis] = "f" * 64
    second = study._record_trials(tmp_path, document, spec)
    assert first[0]["trial_id"] != second[0]["trial_id"]
    assert study._write_result(tmp_path, document, spec) != path
    assert path.read_bytes() == original


def test_source_change_during_run_refuses_stale_identity(monkeypatch, tmp_path):
    argv = _synthetic_runner(monkeypatch, tmp_path)
    digests = iter(("a" * 64, "b" * 64))
    monkeypatch.setattr(study, "_code_digest", lambda: next(digests))
    with pytest.raises(RuntimeError, match="source changed during run"):
        study.main(argv + ["--max-coordinates", "8"])
    assert not list(tmp_path.glob("rs_leadlag_study_*.json"))
    assert not (tmp_path / "s10_trials.sqlite3").exists()


def test_manifest_declared_window_cannot_certify_short_actual_coverage():
    manifest = _manifest()
    handle = SimpleNamespace(start_date=manifest.start_date.isoformat(), end_date=manifest.end_date.isoformat())
    complete = {manifest.symbol: study._manifest_coverage(manifest, ["1h"])}
    short = study._used_coverage([START + index * HOUR for index in range(24)], step=HOUR)
    assert not study._full_period_coverage([handle], [short], complete)
    full = study._used_coverage([START + (index + 1) * HOUR - timedelta(milliseconds=1)
                                for index in range(8 * 24)], step=HOUR)
    assert study._full_period_coverage([handle], [full], complete)
    incomplete = {manifest.symbol: study._manifest_coverage(_manifest(unlisted=(3,)), ["1h"])}
    assert not study._full_period_coverage([handle], [full], incomplete)


@pytest.mark.parametrize("budget,verdict", [(0, "family_resolution_unavailable_within_budget"),
                                           (100000, "family_significant")])
def test_runner_stage2_budget_uses_two_tail_resolution_without_large_draws(monkeypatch, tmp_path, budget, verdict):
    argv = _synthetic_runner(monkeypatch, tmp_path)
    rng = random.Random(101)
    anchor = [rng.gauss(0, 1) for _ in range(160)]
    rows = tuple((anchor[index],) + tuple(
        (anchor[index - 1] if index else 0.0) + rng.gauss(0, 0.1) for _ in range(3)
    ) for index in range(len(anchor)))
    coordinates = tuple(START + index * HOUR for index in range(len(rows)))
    monkeypatch.setattr(study, "synchronized_step_returns", lambda *args, **kwargs: (coordinates, rows))
    assert study.main(argv + ["--stage2-block-draw-budget", str(budget)]) == 0
    document = json.loads(next(tmp_path.glob("rs_leadlag_study_*.json")).read_text(encoding="utf-8"))
    ll = document["h_ll"]
    assert ll["stage1_survivors"]
    assert {entry["verdict"] for entry in ll["stage1_survivors"]} == {verdict}
    assert ll["stage2_resamples"] == math.ceil(study.TAIL_TARGET / (0.0125 / (3 * 2)))
    assert 0 <= budget - ll["stage2_block_draws_left"] <= 100000
    for entry in ll["stage1_survivors"]:
        if "stage2" in entry:
            assert entry["stage2"]["alpha"] == pytest.approx(0.0125 / (3 * 2))
    assert document["verdict"]["conditional_tilt_r"] == 0.0


@pytest.mark.parametrize("missing", ["section", "symbol"])
def test_runner_rs_gap_refusals_remain_local_and_keep_the_nominal_grid(monkeypatch, tmp_path, missing):
    argv = _synthetic_runner(monkeypatch, tmp_path)
    original = study._orientation_signals
    def gapped(*args, **kwargs):
        signals, reasons = original(*args, **kwargs)
        coordinate = sorted(signals)[60]
        if missing == "section":
            del signals[coordinate]
        else:
            del signals[coordinate]["ETHUSDT"]
        return signals, reasons
    monkeypatch.setattr(study, "_orientation_signals", gapped)
    assert study.main(argv) == 0
    document = json.loads(next(tmp_path.glob("rs_leadlag_study_*.json")).read_text(encoding="utf-8"))
    rs = document["h_rs"]
    assert rs["grid_size"] == 2
    assert rs["family_alpha"] == pytest.approx(0.0125 / 2)
    assert [entry["horizon_bars"] for entry in rs["horizons"]] == [1, 4]
    for entry in rs["horizons"]:
        affected = entry["ic"] if missing == "section" else entry["per_symbol_correlation"]["ETHUSDT"]
        assert affected["disposition"] == "INCONCLUSIVE"
        assert "irregular panel" in affected["refusal"]
        assert affected["available_coverage"]["missing_coordinates"] == 1
        assert affected["used_coverage"]["coordinates"] == 0
        if missing == "symbol":
            assert "refusal" not in entry["ic"]
            assert "refusal" not in entry["per_symbol_correlation"]["SOLUSDT"]
    assert document["h_ll"]["intervals"][0]["disposition"] == "COMPUTED"
    assert document["verdict"]["conditional_tilt_r"] == 0.0
