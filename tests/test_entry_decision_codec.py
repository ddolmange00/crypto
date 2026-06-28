"""tests/test_entry_decision_codec.py — entry_decisions 무손실 슬림 코덱 (DATA_LAYER §E).

검증: 키-단축 round-trip 무손실(float 6sig 허용) · None-drop · v1 passthrough ·
top-level/bases 무변경 · 코드↔키 맵 무결성 · 미등록 키 passthrough.
"""
import json
import math

from engine.learn.review.entry_decision_codec import (
    SCHEMA_VERSION,
    _CODE_TO_KEY,
    _CONTEXT_KEYS,
    _KEY_TO_CODE,
    decode_context,
    decode_record,
    encode_context,
    encode_record,
)


def test_code_map_integrity():
    # 양방향 bijection + 코드는 어떤 full 피처명과도 충돌 없음(코드 ≤2자, 피처 ≥4자).
    assert len(_KEY_TO_CODE) == len(_CONTEXT_KEYS) == len(_CODE_TO_KEY)
    assert all(_CODE_TO_KEY[c] == k for k, c in _KEY_TO_CODE.items())
    assert all(len(c) <= 2 for c in _CODE_TO_KEY)
    assert all(len(k) >= 3 for k in _CONTEXT_KEYS)


def test_context_roundtrip_lossless_keys():
    ctx = {k: float(i) * 1.5 for i, k in enumerate(_CONTEXT_KEYS[:10])}
    enc = encode_context(ctx)
    # 키가 실제로 단축됐는지(코드는 모두 길이 ≤2)
    assert all(len(k) <= 2 for k in enc)
    dec = decode_context(enc)
    assert set(dec) == set(ctx)
    for k in ctx:
        assert math.isclose(dec[k], ctx[k], rel_tol=1e-5)


def test_none_dropped_but_zero_false_kept():
    ctx = {"adx_1h": 0, "mss_aligned": False, "eqs_grade": "", "regime": None, "rvol_15m": 1.2}
    enc = encode_context(ctx)
    dec = decode_context(enc)
    assert "regime" not in dec          # None drop
    assert dec["adx_1h"] == 0           # 0 보존
    assert dec["mss_aligned"] is False  # False 보존
    assert dec["eqs_grade"] == ""       # "" 보존
    assert math.isclose(dec["rvol_15m"], 1.2, rel_tol=1e-9)


def test_unknown_key_passthrough():
    # 스냅샷에 없는 신규 피처 → full-name passthrough(시프트/유실 없음).
    ctx = {"adx_1h": 5.0, "brand_new_feature_xyz": 9.0}
    enc = encode_context(ctx)
    dec = decode_context(enc)
    assert dec["brand_new_feature_xyz"] == 9.0
    assert math.isclose(dec["adx_1h"], 5.0, rel_tol=1e-9)


def test_float_rounded_6sig():
    ctx = {"rvol_15m": 1.4881827819401283}
    enc = encode_context(ctx)
    dec = decode_context(enc)
    assert math.isclose(dec["rvol_15m"], 1.48818, abs_tol=1e-5)


def test_record_roundtrip_top_level_unchanged():
    rec = {
        "ts": "2026-06-28T10:00:00+09:00", "symbol": "BTCUSDT", "side": "long",
        "conviction": 0.5, "n_bases": 1, "entry_price": 64000.0, "stop_loss": 63000.0,
        "decision_id": "abc123", "bases": [{"engine": "X", "score": 55, "strength": 0.7}],
        "context": {"adx_1h": 22.0, "mss_aligned": True, "regime": None},
    }
    enc = encode_record(rec)
    assert enc["cs"] == SCHEMA_VERSION
    # top-level + bases byte-identical(인코딩 무영향)
    assert enc["symbol"] == "BTCUSDT" and enc["entry_price"] == 64000.0
    assert enc["bases"] == rec["bases"]
    dec = decode_record(enc)
    assert "cs" not in dec
    assert dec["symbol"] == "BTCUSDT"
    assert dec["context"]["adx_1h"] == 22.0
    assert dec["context"]["mss_aligned"] is True
    assert "regime" not in dec["context"]  # None drop


def test_v1_record_passthrough():
    # cs 마커 없는 v1(full-key) 레코드 → decode passthrough(무변경).
    v1 = {"ts": "t", "symbol": "ETHUSDT", "context": {"adx_1h": 30.0, "rvol_15m": 1.1}}
    dec = decode_record(v1)
    assert dec == v1  # 완전 동일(byte-identical)


def test_no_context_record_safe():
    rec = {"ts": "t", "symbol": "X"}
    assert encode_record(rec) == rec       # context 없으면 무변경
    assert decode_record(rec) == rec


def test_encoded_json_smaller():
    ctx = {k: 1.23456789 for k in _CONTEXT_KEYS}
    rec = {"ts": "t", "symbol": "BTCUSDT", "context": ctx}
    orig = len(json.dumps(rec, ensure_ascii=False))
    slim = len(json.dumps(encode_record(rec), ensure_ascii=False))
    assert slim < orig * 0.7  # 최소 30%+ 절감(키-단축 효과)
