"""C20-08 cross golden, Python side (ARCHITECTURE.md §5-1 ~ §5-7).

Reads the same files as ``rust/crypto-domain/tests/golden_num_time.rs`` / ``golden_canon.rs``:
``rust/crypto-domain/tests/golden/{num,time,canon}_v1.json``. Every case must reproduce the expected
integer / IEEE-754 bits / canonical bytes / error kind exactly (byte difference 0).
"""

from __future__ import annotations

import json
import math
import struct
from datetime import date, timedelta
from decimal import Decimal, localcontext
from fractions import Fraction
from pathlib import Path

import pytest

from crypto_contracts import canon, num, timeutil

GOLDEN = Path(__file__).resolve().parents[2] / "rust" / "crypto-domain" / "tests" / "golden"


def _load(name: str) -> dict:
    return json.loads((GOLDEN / name).read_text(encoding="utf-8"))


def _f64(hex_bits: str) -> float:
    return struct.unpack(">d", bytes.fromhex(hex_bits))[0]


def _bits(value: float) -> str:
    return struct.pack(">d", value).hex()


def _outcome(fn, *args) -> dict:
    try:
        value = fn(*args)
    except (num.NumError, timeutil.TimeError) as error:
        return {"error": error.kind}
    return {"value": str(value) if isinstance(value, int) else value}


NUM = {
    "parse_decimal_e8": lambda i: _outcome(num.parse_decimal_e8, i["text"]),
    "parse_decimal_e8_i64": lambda i: _outcome(num.parse_decimal_e8_i64, i["text"]),
    "e8_to_f64": lambda i: {"f64b": _bits(num.e8_to_f64(int(i["value"])))},
    "stat_to_hash_e8": lambda i: _outcome(num.stat_to_hash_e8, _f64(i["x"])),
    "stat_to_e8": lambda i: _outcome(num.stat_to_e8, _f64(i["x"]), i["rounding"]),
    "quantize_from_f64_snap": lambda i: _outcome(num.quantize_from_f64_snap, _f64(i["qty"]), int(i["step"])),
    "floor_to_tick": lambda i: _outcome(num.floor_to_tick, int(i["px"]), int(i["tick"])),
    "ceil_to_tick": lambda i: _outcome(num.ceil_to_tick, int(i["px"]), int(i["tick"])),
    "stop_outward": lambda i: _outcome(num.stop_outward, int(i["px"]), int(i["tick"]), i["side"]),
    "floor_to_step": lambda i: _outcome(num.floor_to_step, int(i["qty"]), int(i["step"])),
    "notional": lambda i: _outcome(num.notional, int(i["px"]), int(i["qty"])),
    "mul_rate": lambda i: _outcome(num.mul_rate, int(i["money"]), int(i["rate"]), i["rounding"]),
    "settle_cash_flow": lambda i: _outcome(num.settle_cash_flow, int(i["base"]), int(i["rate"]), i["flow"]),
    "parse_canonical_i128": lambda i: _outcome(num.parse_canonical_i128, i["text"]),
}


def _civil(i: dict) -> dict:
    result = _outcome(timeutil.civil_from_days, int(i["days"]))
    if "value" not in result:
        return result
    year, month, day = result["value"]
    return {"value": {"year": str(year), "month": month, "day": day}}


def _check_available(i: dict) -> dict:
    result = _outcome(timeutil.check_bar_available_at, int(i["open"]), i["tf"], int(i["available_at"]))
    return {"value": "ok"} if "value" in result else result


TIME = {
    "days_from_civil": lambda i: _outcome(timeutil.days_from_civil, int(i["year"]), i["month"], i["day"]),
    "civil_from_days": _civil,
    "bar_open": lambda i: _outcome(timeutil.bar_open, i["tf"], int(i["at"])),
    "bar_close": lambda i: _outcome(timeutil.bar_close, i["tf"], int(i["open"])),
    "parse_epoch": lambda i: _outcome(timeutil.parse_epoch, int(i["raw"]), i["unit"]),
    "normalize_tz": lambda i: _outcome(timeutil.normalize_tz, i["tz"]),
    "bar_open_from_label": lambda i: _outcome(timeutil.bar_open_from_label, int(i["label"]), i["semantics"], i["tf"]),
    "historical_available_at": lambda i: _outcome(timeutil.historical_available_at, int(i["open"]), i["tf"], int(i["lag"])),
    "check_bar_available_at": _check_available,
}


def _mismatches(golden: dict, evaluators: dict) -> list[str]:
    report = []
    for case in golden["cases"]:
        actual = evaluators[case["fn"]](case["input"])
        if actual != case["expected"]:
            report.append(f"{case['id']} {case['input']}: expected {case['expected']}, got {actual}")
    return report


def test_num_golden_matches_rust_byte_for_byte():
    golden = _load("num_v1.json")
    assert golden["contract_version"] == num.NUMERIC_CONTRACT_VERSION
    assert len(golden["cases"]) >= 400
    assert _mismatches(golden, NUM) == []


def test_time_golden_matches_rust_byte_for_byte():
    golden = _load("time_v1.json")
    assert golden["contract_version"] == timeutil.TIME_CONTRACT_VERSION
    assert len(golden["cases"]) >= 190
    assert _mismatches(golden, TIME) == []


def test_canonical_bytes_hashes_and_object_wire_forms_match_rust():
    golden = _load("canon_v1.json")
    report = []
    for case in golden["cases"]:
        try:
            data = canon.encode_canonical(case["value"])
        except canon.CanonicalError as error:
            actual = {"error": "float" if "float" in str(error) else "integer_out_of_range"}
        else:
            actual = {"hex": data.hex(), "tagged_sha256": canon.tagged_hash(golden["tag"], data).hex()}
        if actual != case["expected"]:
            report.append(f"{case['id']}: expected {case['expected']}, got {actual}")
        if case.get("object") == "EntryIntent":
            body_hash = canon.tagged_hash("crypto.v3.EntryIntent.v1", canon.encode_canonical(case["value"]["body"]))
            if body_hash.hex() != case["value"]["intent_hash"]:
                report.append(f"{case['id']}: intent_hash is not the body digest")
    assert sum(1 for case in golden["cases"] if "object" in case) >= 8
    assert report == []


def test_run_key_and_decision_chain_match_rust():
    chain = _load("canon_v1.json")["chain"]
    inputs = b"".join(bytes.fromhex(chain[key]) for key in ("tape_hash", "fingerprint", "package_set_hash", "capability_mask_hash"))
    run_key = canon.tagged_hash("crypto.v3.RunKey.v1", inputs)
    assert run_key.hex() == chain["run_key"]
    head = canon.tagged_hash("crypto.v3.chain.genesis", run_key)
    assert head.hex() == chain["genesis_head"]
    for push in chain["pushes"]:
        digest = canon.tagged_hash("crypto.v3.DurableTransition.v1", canon.encode_canonical(push["transition"]))
        assert digest.hex() == push["transition_digest"]
        head = canon.tagged_hash("crypto.v3.chain", head + int(push["seq"]).to_bytes(8, "big") + digest)
        assert head.hex() == push["head"]


def _num_oracle(case: dict) -> bool | None:
    """Independent stdlib check of one expected num value; ``None`` = no oracle for this case."""
    fn, given, expected = case["fn"], case["input"], case["expected"]
    if fn == "e8_to_f64":
        return _bits(float(Fraction(int(given["value"]), 10**8))) == expected["f64b"]
    if "value" not in expected:
        return None
    if fn == "parse_decimal_e8":
        with localcontext() as ctx:
            ctx.prec = 200
            scaled = Decimal(given["text"]).scaleb(8)
        return scaled == scaled.to_integral_value() and int(scaled) == int(expected["value"])
    if fn == "mul_rate":
        exact = Fraction(int(given["money"]) * int(given["rate"]), 10**8)
        rounded = math.floor(exact) if given["rounding"] == "FLOOR" else math.ceil(exact)
        return rounded == int(expected["value"])
    if fn in ("floor_to_tick", "ceil_to_tick"):
        units = Fraction(int(given["px"]), int(given["tick"]))
        rounded = math.floor(units) if fn == "floor_to_tick" else math.ceil(units)
        return rounded * int(given["tick"]) == int(expected["value"])
    return None


def _time_oracle(case: dict) -> bool | None:
    """Independent ``datetime`` check of one expected time value (years 1..9999 only)."""
    fn, given, expected = case["fn"], case["input"], case["expected"]
    epoch = date(1970, 1, 1)
    if fn == "days_from_civil" and 1 <= int(given["year"]) <= 9999:
        try:
            real = date(int(given["year"]), given["month"], given["day"])
        except ValueError:
            return expected == {"error": "invalid_date"}
        return expected == {"value": str((real - epoch).days)}
    if fn == "civil_from_days" and "value" in expected and abs(int(given["days"])) < 2_900_000:
        real = epoch + timedelta(days=int(given["days"]))
        return expected["value"] == {"year": str(real.year), "month": real.month, "day": real.day}
    if fn == "bar_open" and "value" in expected and given["tf"] in ("W1", "MO1"):
        opened_us, at_us = int(expected["value"]), int(given["at"])
        if opened_us % timeutil.DAY_US or not 0 <= at_us < 2**62:
            return None
        opened = epoch + timedelta(days=opened_us // timeutil.DAY_US)
        at = epoch + timedelta(days=at_us // timeutil.DAY_US)
        if given["tf"] == "W1":
            return opened.weekday() == 0 and 0 <= (at - opened).days < 7
        return opened.day == 1 and (opened.year, opened.month) == (at.year, at.month)
    return None


def test_golden_expectations_agree_with_independent_oracles():
    """The expected values come from ``crypto_contracts``; stdlib oracles re-derive them so a bug shared
    by both twins cannot hide inside the golden (the Arm A ``quantize_quantity`` snap oracle ran at
    generation time under ``.venv-win`` — ``python/.venv`` must not import Arm A, ARCHITECTURE.md §4-4)."""
    checked, report = 0, []
    for name, oracle in (("num_v1.json", _num_oracle), ("time_v1.json", _time_oracle)):
        for case in _load(name)["cases"]:
            verdict = oracle(case)
            if verdict is None:
                continue
            checked += 1
            if not verdict:
                report.append(f"{case['id']} {case['input']} → {case['expected']}")
    assert report == []
    assert checked >= 150


def test_t01_seconds_read_as_milliseconds_is_refused():
    raw = 1_726_963_200
    assert timeutil.civil_from_days(raw * 1_000 // timeutil.DAY_US) == (1970, 1, 20)
    with pytest.raises(timeutil.TimeError) as refused:
        timeutil.parse_epoch(raw, "MILLIS")
    assert refused.value.kind == "implausible"
    assert timeutil.parse_epoch(raw, "SECONDS") == 1_726_963_200_000_000


def test_snap_threshold_is_arm_a_one_billionth_of_a_step():
    assert num.STEP_SNAP_FRACTION == Decimal("1e-9")
    assert num.quantize_from_f64_snap(0.0029999999999999996, 100_000) == 300_000
    assert num.quantize_from_f64_snap(0.000999999999, 100_000) == 100_000
    assert num.quantize_from_f64_snap(0.00099999999, 100_000) == 0
