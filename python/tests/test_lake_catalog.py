"""crypto_etl catalog (T124, ARCHITECTURE.md §3-2 row r): VIEWs only over manifest-listed Parquet, FINAL_LOCK rows invisible,
read-only readers refuse writes/DDL, and a rebuild while a reader is open shows that reader the old generation only."""

from __future__ import annotations

import duckdb
import pytest

from crypto_etl import catalog
from crypto_etl.holdout import utc_us
from lake_testkit import bar_columns, build_lake_root, build_series_entry, final_lock, mark_columns, write_lake_file, write_manifest

MINUTE = 60_000_000
T0 = utc_us(2021, 1, 1)


def _root(tmp_path):
    locks = [final_lock("HF1-BTC", ("BTC",), T0 + 2 * MINUTE, T0 + 4 * MINUTE), final_lock("HF1-ETH", ("ETH",), T0, T0 + 10 * MINUTE)]
    root = build_lake_root(tmp_path, locks)
    btc = write_lake_file(root, "binance_um", "BTC", "bars_1m", bar_columns([T0 + index * MINUTE for index in range(6)]))
    eth = write_lake_file(root, "binance_um", "ETH", "bars_1m", bar_columns([T0 + index * MINUTE for index in range(3)]))
    mark = write_lake_file(root, "binance_um", "BTC", "mark_1m", mark_columns([T0 + index * MINUTE for index in range(6)]))
    series = [build_series_entry(root, "BTC", "bars_1m", [btc]), build_series_entry(root, "BTC", "mark_1m", [mark]), build_series_entry(root, "ETH", "bars_1m", [eth])]
    write_manifest(root, "binance_um", series)
    return root, eth["path"]


def test_views_only_and_locked_rows_are_not_readable(tmp_path):
    root, eth_path = _root(tmp_path)
    summary = catalog.rebuild_catalog(root)
    assert summary["current"] == "data/lake/_catalog/gen-000001.duckdb" and summary["views"]["binance_um_bars_1m"] == {"files_listed": 2, "files_referenced": 1}
    reader = catalog.connect_catalog(root)
    try:
        assert reader.execute("SELECT count(*) FROM duckdb_tables()").fetchone()[0] == 0
        views = {name: sql for name, sql in reader.execute("SELECT view_name, sql FROM duckdb_views() WHERE NOT internal").fetchall()}
        assert set(views) == {"binance_um_bars_1m", "binance_um_mark_1m", "catalog_info"}
        minutes = [row[0] for row in reader.execute("SELECT epoch_us(open_time) FROM binance_um_bars_1m WHERE symbol = 'BTC' ORDER BY 1").fetchall()]
        assert minutes == [T0, T0 + MINUTE, T0 + 4 * MINUTE, T0 + 5 * MINUTE]
        assert reader.execute("SELECT count(*) FROM binance_um_bars_1m WHERE symbol = 'ETH'").fetchone()[0] == 0
        assert eth_path.rsplit("/", 3)[0] not in views["binance_um_bars_1m"]  # binance_um/ETH/bars_1m: a wholly locked file is not referenced
        assert reader.execute("SELECT count(*) FROM binance_um_mark_1m").fetchone()[0] == 4
    finally:
        reader.close()


@pytest.mark.parametrize("statement", ["CREATE TABLE t (i INTEGER)", "CREATE VIEW v AS SELECT 1", "DROP VIEW binance_um_bars_1m", "CREATE TABLE t AS SELECT * FROM binance_um_bars_1m"])
def test_a_reader_connection_refuses_writes_and_ddl(tmp_path, statement):
    root, _ = _root(tmp_path)
    catalog.rebuild_catalog(root)
    reader = catalog.connect_catalog(root)
    try:
        with pytest.raises(duckdb.Error):
            reader.execute(statement)
    finally:
        reader.close()


def test_a_rebuild_while_a_reader_is_open_keeps_that_reader_on_its_generation(tmp_path):
    root, _ = _root(tmp_path)
    catalog.rebuild_catalog(root)
    old_reader = catalog.connect_catalog(root)
    try:
        second = catalog.rebuild_catalog(root)
        assert second["current"].endswith("gen-000002.duckdb")
        assert "gen-000001.duckdb" in second["removed_generations"] + second["kept_generations_in_use"]
        assert old_reader.execute("SELECT generation FROM catalog_info").fetchone()[0] == 1
        assert old_reader.execute("SELECT count(*) FROM binance_um_bars_1m").fetchone()[0] == 4
        new_reader = catalog.connect_catalog(root)
        assert new_reader.execute("SELECT generation FROM catalog_info").fetchone()[0] == 2
        new_reader.close()
    finally:
        old_reader.close()
    third = catalog.rebuild_catalog(root)
    names = sorted(entry.name for entry in (root / catalog.CATALOG_DIR).iterdir())
    assert names == ["CURRENT", "gen-000003.duckdb"] and third["kept_generations_in_use"] == []
