"""`crypto_py` PyO3 wheel smoke test (PLAN I32-p C80-09; ARCHITECTURE.md §1-1 row 10 · §10-6).

`crypto_py` is excluded from `rust/Cargo.toml` `default-members` and is not part of the normal
`.venv` (ARCHITECTURE.md §10-4 "제외": crypto-py is built with maturin, not pip-installed into the
shared venv). This file therefore skips cleanly (not fail) whenever the extension is not importable
— that is the expected state of `uv run --project python pytest python/tests`. To actually exercise
it, build the wheel with maturin and install it into a throwaway venv (never `python/.venv`):

    maturin build --release -m rust/crypto-py/Cargo.toml -i <python3.12> -o <scratch>/wheel
    python -m venv <scratch>/venv
    <scratch>/venv/Scripts/python -m pip install --no-index --find-links <scratch>/wheel crypto_py
    <scratch>/venv/Scripts/python -m pip install pytest pyarrow
    <scratch>/venv/Scripts/python -m pytest python/tests/test_crypto_py_smoke.py
"""

import json
from pathlib import Path

import pytest

crypto_py = pytest.importorskip(
    "crypto_py", reason="crypto_py is a maturin wheel, not part of python/.venv (ARCHITECTURE.md §10-4)"
)

pa = pytest.importorskip("pyarrow", reason="map_snapshot's bar table is Arrow IPC (pyarrow needed only to build/read it)")

REPO_ROOT = Path(__file__).resolve().parents[2]
CANON_GOLDEN = REPO_ROOT / "rust" / "crypto-domain" / "tests" / "golden" / "canon_v1.json"
VENUE_QTY_GOLDEN = REPO_ROOT / "tests" / "v3" / "golden" / "primitive" / "venue_qty_filter" / "cases.jsonl"


def _canon_cases():
    data = json.loads(CANON_GOLDEN.read_text(encoding="utf-8"))
    return data["tag"], {case["id"]: case for case in data["cases"]}


def test_canonical_hash_matches_rust_golden():
    """`canonical_hash` = `tagged_hash(tag, canonical_bytes)` only (module doc); the canonical
    bytes here are the golden's own `expected.hex` (already-canonical JSON), not re-encoded."""
    tag, cases = _canon_cases()
    for case_id in ("canon-001", "canon-002"):
        case = cases[case_id]
        canonical_bytes = bytes.fromhex(case["expected"]["hex"])
        assert crypto_py.canonical_hash(tag, canonical_bytes) == case["expected"]["tagged_sha256"]


def test_canonical_hash_distinguishes_tag_and_bytes():
    assert crypto_py.canonical_hash("crypto.v3.test.v1", b"abc") == (
        "ba089458037dc5fb52c65fc73ee3eb3882d72ea734550e680865d3c3fe8a2e22"
    )
    assert crypto_py.canonical_hash("crypto.v3.other.v1", b"abc") != crypto_py.canonical_hash(
        "crypto.v3.test.v1", b"abc"
    )


def _venue_qty_cases(limit: int):
    cases = []
    with VENUE_QTY_GOLDEN.open(encoding="utf-8") as handle:
        for line in handle:
            cases.append(json.loads(line))
            if len(cases) >= limit:
                break
    return cases


def test_quantize_from_f64_snap_matches_venue_qty_filter_golden():
    for case in _venue_qty_cases(limit=8):
        qty = float(case["input"]["quantity_repr"])
        step_e8 = case["input"]["step_size_e8"]
        got = crypto_py.quantize_from_f64_snap(qty, step_e8)
        assert got == case["expected"]["quantity_e8"], case["case_id"]


def test_quantize_qty_floors_to_step_and_denies_below_minimum():
    spec = dict(
        venue="binance_um",
        symbol="BTC",
        effective_from_us=0,
        tick_e8=1,
        step_e8=100_000,
        min_qty_e8=100_000,
        min_notional_e16=0,
        mmr_e8=1_000_000,
        mmr_cum_e16=0,
        mmr_table_version="v1",
        provenance="A_DIRECT",
    )
    # 1.234_5678_9 BTC floored to a 0.001 step -> 1.234.
    assert crypto_py.quantize_qty(**spec, qty_e8=123_456_789, reference_px_e8=1) == 123_400_000
    with pytest.raises(ValueError, match="below min_qty"):
        crypto_py.quantize_qty(**spec, qty_e8=1, reference_px_e8=1)


_H1_US = 3_600_000_000
_BAR_SCHEMA = pa.schema(
    [
        ("venue", pa.utf8()),
        ("symbol", pa.utf8()),
        ("origin", pa.utf8()),
        ("tf", pa.utf8()),
        ("open_time_us", pa.int64()),
        ("open_e8", pa.int64()),
        ("high_e8", pa.int64()),
        ("low_e8", pa.int64()),
        ("close_e8", pa.int64()),
        ("volume_e8", pa.int64()),
        ("finalized", pa.bool_()),
        ("bar_source_revision", pa.int32()),
        ("late", pa.bool_()),
    ]
)


def _bars_ipc(n: int) -> bytes:
    base = 10_000_00_000_000
    open_e8 = [base + i * 1_000_000 for i in range(n)]
    table = pa.table(
        {
            "venue": ["binance_um"] * n,
            "symbol": ["BTC"] * n,
            "origin": ["NATIVE"] * n,
            "tf": ["H1"] * n,
            "open_time_us": [i * _H1_US for i in range(n)],
            "open_e8": open_e8,
            "high_e8": [px + 2_000_000 for px in open_e8],
            "low_e8": [px - 2_000_000 for px in open_e8],
            "close_e8": [px + 500_000 for px in open_e8],
            "volume_e8": [100_00_000_000] * n,
            "finalized": [True] * n,
            "bar_source_revision": [0] * n,
            "late": [False] * n,
        },
        schema=_BAR_SCHEMA,
    )
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    return sink.getvalue().to_pybytes()


def test_map_snapshot_runs_on_a_tiny_synthetic_bar_set():
    n = 20
    out = crypto_py.map_snapshot(_bars_ipc(n), "BTC", n * _H1_US, 1)
    table = pa.ipc.open_stream(out).read_all()
    assert table.column_names == [
        "parent_level_id",
        "symbol",
        "tf",
        "source",
        "kind",
        "anchor_e8",
        "formed_at_us",
        "available_at_us",
    ]
    metadata = table.schema.metadata
    assert metadata[b"symbol"] == b"BTC"
    assert metadata[b"decision_at_us"] == str(n * _H1_US).encode()


def _minimal_card_context(card_id):
    return {
        "card_id": card_id,
        "symbol": "BTC",
        "recipe_id": "r1",
        "kind": "SC-SB",
        "variant": "SB-R",
        "rank": "PRIMARY",
        "stages": ["SCOUT"],
        "lifecycle": "CREATED",
        "stf": "H1",
        "track_id": "0000000000000001",
        "phase": "TESTING",
        "phase_since_us": 1_000,
        "episode_id": "0000000000000001",
        "touch_id": None,
        "episode_start_us": 500,
        "gapped_episode": False,
        "anchor_zone": {"lo_e8": 100, "hi_e8": 200},
        "geometry": {"lo_e8": 100, "hi_e8": 200, "mid_e8": 150, "eps_e8": 1, "a_f64": 1.0},
        "thesis_px_e8": 99,
        "triggered_at_us": None,
        "ttl_end_us": 100_000,
        "tick_e8": 1,
    }


_MISSING_FEED = {
    "m1": {"status": "MISSING", "bars": []},
    "m5": {"status": "MISSING", "bars": []},
    "m15": {"status": "MISSING", "bars": []},
    "stf": {"status": "MISSING", "bars": []},
    "atr_15m_f64": None,
}


@pytest.mark.parametrize(
    "card_id, error",
    [
        (1, TypeError),  # a raw Python int is not a hex-string id: refused before parsing.
        ("1", ValueError),  # too short (not 16 digits).
        ("000000000000000G", ValueError),  # not hex.
        ("000000000000000A", ValueError),  # must be lowercase.
    ],
)
def test_evaluate_trigger_refuses_non_canonical_ids(card_id, error):
    with pytest.raises(error):
        crypto_py.evaluate_trigger(
            _minimal_card_context(card_id), "SCOUT", 2_000, _MISSING_FEED, [], None
        )


def test_evaluate_trigger_returns_a_typed_result():
    card_context = {
        # ids are the canon's 16-lowercase-hex-digit `u64` id wire form
        # (`crypto_domain::ids::encode_u64_id`/`parse_u64_id`, lead decision 2026-09-27), not ints.
        "card_id": "0000000000000001",
        "symbol": "BTC",
        "recipe_id": "r1",
        "kind": "SC-SB",
        "variant": "SB-R",
        "rank": "PRIMARY",
        "stages": ["SCOUT"],
        "lifecycle": "CREATED",
        "stf": "H1",
        "track_id": "0000000000000001",
        "phase": "TESTING",
        "phase_since_us": 1_000,
        "episode_id": "0000000000000001",
        "touch_id": None,
        "episode_start_us": 500,
        "gapped_episode": False,
        "anchor_zone": {"lo_e8": 100, "hi_e8": 200},
        "geometry": {"lo_e8": 100, "hi_e8": 200, "mid_e8": 150, "eps_e8": 1, "a_f64": 1.0},
        "thesis_px_e8": 99,
        "triggered_at_us": None,
        "ttl_end_us": 100_000,
        "tick_e8": 1,
    }
    missing_slice = {"status": "MISSING", "bars": []}
    feed = {
        "m1": missing_slice,
        "m5": missing_slice,
        "m15": missing_slice,
        "stf": missing_slice,
        "atr_15m_f64": None,
    }
    # sTF feed MISSING short-circuits `qualify_stage` to `NotQualified(StfGapped)` (module doc):
    # a minimal, always-valid fixture that still exercises the real kernel call end to end.
    result = crypto_py.evaluate_trigger(card_context, "SCOUT", 2_000, feed, [], None)
    assert result == {"qualified": False, "reason": "STF_GAPPED"}
