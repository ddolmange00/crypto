"""tests/test_entry_decision_codec.py — entry_decisions 무손실 슬림 코덱 (DATA_LAYER §E).

검증: 키-단축 round-trip 무손실(float 6sig 허용) · None-drop · v1 passthrough ·
top-level/bases 무변경 · 코드↔키 맵 무결성 · 미등록 키 passthrough.
"""
import hashlib
import json
import math

from trade.learn.entry_decision_codec import (
    SCHEMA_VERSION,
    _CODE_TO_KEY,
    _CONTEXT_KEYS,
    _CS_KEY,
    _KEY_TO_CODE,
    decode_context,
    decode_record,
    encode_context,
    encode_record,
)

# APPEND-ONLY 불변식 골든 핀: 처음 186 키(2026-06-28 마이그레이션 스냅샷)의 순서를 고정한다.
# 이 prefix 의 재정렬/삭제/중간삽입은 과거 v2 레코드(57541+)를 silent 오독시킨다 → 해시로 차단.
# 새 피처는 _CONTEXT_KEYS *끝* 에만 추가(prefix 불변 → 해시 유지, len 만 증가).
_FROZEN_PREFIX_LEN = 186
_FROZEN_PREFIX_SHA256 = "91903aabfa755a8b36d36a666f05f5c194337e4c211dca7970a202ab5260ad2c"


def test_code_map_integrity():
    # 양방향 bijection + 코드는 어떤 full 피처명과도 충돌 없음(코드 ≤2자, 피처 ≥3자).
    assert len(_KEY_TO_CODE) == len(_CONTEXT_KEYS) == len(_CODE_TO_KEY)
    assert all(_CODE_TO_KEY[c] == k for k, c in _KEY_TO_CODE.items())
    assert all(len(c) <= 2 for c in _CODE_TO_KEY)
    assert all(len(k) >= 3 for k in _CONTEXT_KEYS)  # 모든 피처명 ≥3자 → 코드(≤2자)와 불충돌


def test_context_keys_append_only_pinned():
    """APPEND-ONLY 골든 핀(2-lens REFUTE S2): 처음 186키 순서 고정 → 재정렬/삭제/중간삽입 차단.

    base36(index) 코드라 prefix 변경 시 과거 v2 레코드(57541+) 전부 silent 오독. 신규 피처는
    *끝* 에만 추가(이 테스트는 통과 유지, len 만 증가). prefix 변경이 필요한 비상시에만 핀 갱신.
    """
    assert len(_CONTEXT_KEYS) >= _FROZEN_PREFIX_LEN, "키 삭제 금지(append-only)"
    prefix = _CONTEXT_KEYS[:_FROZEN_PREFIX_LEN]
    h = hashlib.sha256("\n".join(prefix).encode()).hexdigest()
    assert h == _FROZEN_PREFIX_SHA256, (
        "APPEND-ONLY 위반 — 기존 186키 prefix 재정렬/삭제/중간삽입 감지. "
        "과거 v2 entry_decisions 레코드를 silent 오독시킨다. 새 피처는 끝에만 추가하라."
    )


def test_future_version_passthrough_not_silent():
    """미지 codec 버전(cs=3)은 silent 오독 대신 passthrough(디코드 안 함) — write 상수 분리 검증."""
    coded = {"ts": "t", _CS_KEY: 3, "context": {"0": 1.0}}  # cs=3 = 미지
    dec = decode_record(coded)
    # 미복원(코드 그대로) — 잘못 복원 안 함
    assert dec.get("context") == {"0": 1.0} or dec == coded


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


def test_unknown_key_collision_escaped_roundtrip():
    """L-E ③a: 미등록 키가 등록 코드와 문자열 충돌해도 raw-escape 로 왕복 무결(오복원 차단)."""
    collide = "a"  # base36(index 10) = 등록 코드. 미등록 ctx 키로 쓰면 구 코드는 오복원.
    assert collide in _CODE_TO_KEY
    ctx = {"adx_1h": 5.0, collide: 9.0}
    enc = encode_context(ctx)
    # 충돌 키는 원 코드("a")로 저장되지 않음 → 이스케이프 접두로 격리(오복원 불가능).
    assert "a" not in enc
    assert enc.get("raw:a") == 9.0
    dec = decode_context(enc)
    assert dec[collide] == 9.0                                # 충돌 키 원형 복원
    assert math.isclose(dec["adx_1h"], 5.0, rel_tol=1e-9)     # 등록 피처는 오염 없이 정상 복원
    # 충돌 코드가 가리키는 등록 피처(btc_htf_align_score)는 미출현(오복원 없음).
    assert _CODE_TO_KEY["a"] not in dec


def test_non_dict_record_decode_safe():
    """L-E ③b: 비-dict(list/scalar) 레코드 decode → 크래시 없이 passthrough(직접 호출자 방어)."""
    assert decode_record([1, 2, 3]) == [1, 2, 3]
    assert decode_record(42) == 42
    assert decode_record("x") == "x"


def test_iter_skips_corrupt_and_non_dict_lines(tmp_path):
    """L-E ③b: iter 는 손상 JSON·비-dict 유효 JSON 라인을 per-line skip(전체 크래시 격리)."""
    from trade.learn.entry_decision_codec import iter_entry_decisions
    p = tmp_path / "entry_decisions.jsonl"
    good = {"ts": "t", "symbol": "BTCUSDT", _CS_KEY: SCHEMA_VERSION, "context": {"0": 22.0}}
    lines = [
        json.dumps(good),
        "{not valid json",       # 손상 라인 → skip
        "[1, 2, 3]",             # 유효 JSON 이나 비-dict → skip (구 버전 크래시 경로)
        "12345",                 # 유효 JSON scalar → skip
        "",                      # 공백 → skip
    ]
    p.write_text("\n".join(lines), encoding="utf-8")
    out = list(iter_entry_decisions(p))
    assert len(out) == 1
    assert out[0]["symbol"] == "BTCUSDT"
    assert out[0]["context"]["adx_1h"] == 22.0  # decode 정상(cs=2 복원)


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
