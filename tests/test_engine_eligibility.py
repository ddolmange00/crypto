"""엔진×조건 net-R eligibility 층 (P1, §Part 2 / §5 P1) — observe·record-only.

검증 축:
  1. build_eligibility_map: per-engine verdict (suppress/conditional/eligible/insufficient) + 포켓/sink.
  2. classify_eligibility: 포켓 보존(LSR×funding_flat) / sink suppress / risk-monotonic strength / 미추적 permit.
  3. feature_buckets_from_context: analyze_conditional_ev._features 와 *동일 경계* (consistency pin).
  4. load_eligibility_map: 부재/손상 → None (fail-soft).
  5. observe wiring: flag OFF → elig_* 미기록(byte-identical) / flag ON + 맵 → 기록(행동 무변경).
  6. 버킷 helper(fg/rs/session) 경계.
"""
from __future__ import annotations

import json
import types

import pytest

from engine.observe.analysis import engine_eligibility as ee
from engine.decide.signal import engine_profile as ep


# ─────────────────────────────────────────────────────────────────────────────
# 1. build_eligibility_map — per-engine verdict
# ─────────────────────────────────────────────────────────────────────────────
def _rows_for_engine(engine, net_rs, *, funding_sign="flat", **dims):
    out = []
    for nr in net_rs:
        row = {"engine": engine, "net_r": nr, "funding_sign": funding_sign}
        row.update(dims)
        out.append(row)
    return out


def test_map_suppress_global_negative_no_pocket():
    # FearGreed-like: 글로벌 −EV, n≥engine_min_n, +EV 포켓 0 → suppress.
    rows = _rows_for_engine("FG", [-0.3] * 12, funding_sign="flat")
    em = ee.build_eligibility_map(rows, min_n=8, engine_min_n=10)
    info = em["engines"]["FG"]
    assert info["verdict"] == ee.ENGINE_SUPPRESS
    assert info["pockets"] == []
    assert info["global"]["mean_r"] < 0


def test_map_conditional_global_negative_with_pocket():
    # LSR-like: 글로벌 −EV 지만 funding_flat 셀(n≥min_n, mean>0) 존재 → conditional + 포켓 보존.
    rows = (
        _rows_for_engine("LSR", [0.05] * 11, funding_sign="flat")     # +EV 포켓 (n11)
        + _rows_for_engine("LSR", [-0.6] * 9, funding_sign="neg")     # sink (n9)
    )
    em = ee.build_eligibility_map(rows, min_n=8, engine_min_n=10)
    info = em["engines"]["LSR"]
    assert info["verdict"] == ee.ENGINE_CONDITIONAL
    assert info["global"]["mean_r"] < 0                 # 글로벌은 음수
    pockets = {(p["dim"], p["cell"]) for p in info["pockets"]}
    sinks = {(s["dim"], s["cell"]) for s in info["sinks"]}
    assert ("funding_sign", "flat") in pockets          # +EV 포켓 보존
    assert ("funding_sign", "neg") in sinks             # sink 식별


def test_map_eligible_global_positive():
    rows = _rows_for_engine("WIN", [0.2] * 12)
    em = ee.build_eligibility_map(rows, min_n=8, engine_min_n=10)
    assert em["engines"]["WIN"]["verdict"] == ee.ENGINE_ELIGIBLE


def test_map_insufficient_thin_engine():
    # n<engine_min_n → insufficient(미추적), 글로벌이 음수여도 suppress 로 승격 안 함.
    rows = _rows_for_engine("THIN", [-0.5] * 5)
    em = ee.build_eligibility_map(rows, min_n=8, engine_min_n=10)
    assert em["engines"]["THIN"]["verdict"] == ee.ENGINE_INSUFFICIENT


def test_map_thin_cell_not_promoted_to_pocket():
    # 셀 n<min_n 은 +EV 여도 포켓 승격 금지(PBO).
    rows = _rows_for_engine("E", [-0.3] * 12, funding_sign="neg")
    rows += _rows_for_engine("E", [0.9] * 3, funding_sign="flat")  # +EV 지만 n3<8
    em = ee.build_eligibility_map(rows, min_n=8, engine_min_n=10)
    info = em["engines"]["E"]
    assert info["verdict"] == ee.ENGINE_SUPPRESS   # 포켓 미승격 → suppress
    assert info["pockets"] == []


# ─────────────────────────────────────────────────────────────────────────────
# 2. classify_eligibility — runtime verdict
# ─────────────────────────────────────────────────────────────────────────────
def _policy():
    rows = (
        _rows_for_engine("LSR", [0.05] * 11, funding_sign="flat")
        + _rows_for_engine("LSR", [-0.6] * 9, funding_sign="neg")
        + _rows_for_engine("FG", [-0.33] * 20, funding_sign="flat")
        + _rows_for_engine("WIN", [0.2] * 12, funding_sign="flat")
        + _rows_for_engine("THIN", [-0.5] * 5, funding_sign="flat")
    )
    return ee.build_eligibility_map(rows, min_n=8, engine_min_n=10)


def test_classify_pocket_preserved():
    # conditional 엔진 + 포켓 조건(funding_flat) → eligible (Kelly 글로벌이 죽일 +EV 포켓 보존).
    pol = _policy()
    r = ee.classify_eligibility("LSR", {"funding_sign": "flat"}, pol)
    assert r["verdict"] == ee.ELIG_ELIGIBLE
    assert r["basis"].startswith("pocket:")
    assert r["strength"] == 0.0


def test_classify_sink_suppressed():
    pol = _policy()
    r = ee.classify_eligibility("LSR", {"funding_sign": "neg"}, pol)
    assert r["verdict"] == ee.ELIG_SUPPRESS
    assert r["basis"].startswith("sink:")
    assert r["strength"] > 0.0


def test_classify_conditional_other_downsize():
    # conditional 엔진, 조건이 포켓도 sink 도 아님 → 약한 downsize.
    pol = _policy()
    r = ee.classify_eligibility("LSR", {"funding_sign": "pos"}, pol)
    assert r["verdict"] == ee.ELIG_DOWNSIZE
    assert r["basis"] == "global_negative_conditional"


def test_classify_suppress_engine_always_suppress():
    pol = _policy()
    r = ee.classify_eligibility("FG", {"funding_sign": "flat"}, pol)
    assert r["verdict"] == ee.ELIG_SUPPRESS
    assert r["basis"] == "global_negative_no_pocket"


def test_classify_eligible_engine():
    pol = _policy()
    r = ee.classify_eligibility("WIN", {"funding_sign": "flat"}, pol)
    assert r["verdict"] == ee.ELIG_ELIGIBLE
    assert r["basis"] == "global_positive"


def test_classify_insufficient_engine_permitted():
    # 미추적(insufficient) → eligible (억제 안 함 — 신규/dormant 엔진 보호).
    pol = _policy()
    r = ee.classify_eligibility("THIN", {"funding_sign": "flat"}, pol)
    assert r["verdict"] == ee.ELIG_ELIGIBLE
    assert r["basis"] == "insufficient_sample"


def test_classify_unknown_engine_untracked():
    pol = _policy()
    r = ee.classify_eligibility("NEVER_SEEN", {"funding_sign": "flat"}, pol)
    assert r["verdict"] == ee.ELIG_ELIGIBLE
    assert r["basis"] == "untracked"


def test_classify_none_policy_returns_none():
    assert ee.classify_eligibility("LSR", {"funding_sign": "flat"}, None) is None
    assert ee.classify_eligibility("", {"funding_sign": "flat"}, _policy()) is None


def test_classify_none_buckets_no_raise():
    # Codex S2: conditional 엔진 + buckets=None → AttributeError 금지(None-guard). downsize 로 안전 귀결.
    pol = _policy()
    r = ee.classify_eligibility("LSR", None, pol)
    assert r is not None and r["verdict"] == ee.ELIG_DOWNSIZE  # 포켓/sink 미적중 → downsize


def test_build_map_filters_non_finite_net_r():
    # Codex S2: NaN/Inf net_r → 통계 오염 차단(제외). 유한 rows 만 집계.
    rows = _rows_for_engine("E", [-0.3] * 11)
    rows += [{"engine": "E", "net_r": float("nan"), "funding_sign": "flat"},
             {"engine": "E", "net_r": float("inf"), "funding_sign": "flat"}]
    em = ee.build_eligibility_map(rows, min_n=8, engine_min_n=10)
    g = em["engines"]["E"]["global"]
    assert g["n"] == 11                       # NaN/Inf 2건 제외
    assert g["mean_r"] == g["mean_r"]         # not NaN


def test_classify_risk_monotonic_strength():
    # 더 깊은 −EV(sink −0.6) suppress strength > 글로벌 −0.33 suppress strength.
    pol = _policy()
    sink = ee.classify_eligibility("LSR", {"funding_sign": "neg"}, pol)
    glob = ee.classify_eligibility("FG", {"funding_sign": "flat"}, pol)
    assert sink["strength"] > glob["strength"]      # −0.6 깊은 sink > −0.33 글로벌
    # eligible 은 항상 strength 0.
    assert ee.classify_eligibility("WIN", {"funding_sign": "flat"}, pol)["strength"] == 0.0


def test_classify_pocket_precedence_over_sink():
    # 포켓 dim 과 sink dim 이 동시 적중하면 포켓 우선(+EV 보존 의도). 둘 다 기록.
    rows = (
        _rows_for_engine("E", [0.05] * 11, funding_sign="flat", symbol="ETH")
        + _rows_for_engine("E", [-0.5] * 9, funding_sign="neg", symbol="SOL")
    )
    pol = ee.build_eligibility_map(rows, min_n=8, engine_min_n=10)
    # funding_flat(포켓) + symbol=SOL(sink) 동시 → 포켓 우선 eligible, 단 matched_sink 도 기록.
    r = ee.classify_eligibility("E", {"funding_sign": "flat", "symbol": "SOL"}, pol)
    assert r["verdict"] == ee.ELIG_ELIGIBLE
    assert r["matched_pocket"] is not None
    assert r["matched_sink"] is not None


# ─────────────────────────────────────────────────────────────────────────────
# 3. feature_buckets_from_context — _features 와 동일 경계 (consistency pin)
# ─────────────────────────────────────────────────────────────────────────────
def test_feature_buckets_match_analyze_features():
    from scripts.analysis.analyze_conditional_ev import _features

    samples = [
        {"chosen_engine": "X", "symbol": "BTCUSDT", "side": "long",
         "ts": "2026-06-12T05:00:00+00:00",
         "context": {"regime": "up_trend", "trend_1h": "bullish", "trend_4h": "bullish",
                     "funding_rate": 0.0002, "oi_change_pct": 1.2, "rvol_15m": 1.8,
                     "fear_greed": 80, "rs_percentile": 70}},
        {"chosen_engine": "Y", "symbol": "ETHUSDT", "side": "short",
         "ts": "2026-06-12T13:00:00+00:00",
         "context": {"regime": "up_chop", "trend_1h": "bearish", "trend_4h": "bullish",
                     "funding_rate": -0.0001, "oi_change_pct": -0.8, "rvol_15m": 1.0,
                     "fear_greed": 20, "rs_percentile": 10}},
        {"chosen_engine": "Z", "symbol": "SOLUSDT", "side": "long",
         "ts": "2026-06-12T20:00:00+00:00",
         "context": {"regime": "down_trend", "funding_rate": 0.0, "oi_change_pct": 0.0,
                     "rvol_15m": 0.5, "fear_greed": 50, "rs_percentile": 50}},
    ]
    for dec in samples:
        feat = _features(dec)                      # diagnosis SSOT 버킷
        buckets = ee.feature_buckets_from_context(
            dec["context"], symbol=dec["symbol"], side=dec["side"], ts=dec["ts"],
        )
        for dim in ee.CONDITION_DIMS:
            assert buckets[dim] == feat[dim], f"{dim}: {buckets[dim]} != {feat[dim]} (dec={dec['chosen_engine']})"


def test_feature_buckets_none_context():
    b = ee.feature_buckets_from_context(None)
    assert b["funding_sign"] == "?" and b["symbol"] == "?"


# ─────────────────────────────────────────────────────────────────────────────
# 4. load_eligibility_map — fail-soft
# ─────────────────────────────────────────────────────────────────────────────
def test_load_map_absent_returns_none(tmp_path):
    assert ee.load_eligibility_map(tmp_path / "nope.json") is None


def test_load_map_corrupt_returns_none(tmp_path):
    p = tmp_path / "bad.json"
    p.write_text("{not json", encoding="utf-8")
    assert ee.load_eligibility_map(p) is None


def test_load_map_invalid_utf8_returns_none(tmp_path):
    # Codex S2: invalid UTF-8 → UnicodeDecodeError(ValueError) 도 포착 → None(never raise).
    p = tmp_path / "binary.json"
    p.write_bytes(b"\xff\xfe\x00\x01not utf8")
    assert ee.load_eligibility_map(p) is None


def test_load_map_valid(tmp_path):
    p = tmp_path / "map.json"
    p.write_text(json.dumps({"engines": {"LSR": {"verdict": "conditional",
                 "global": {"n": 20, "mean_r": -0.26}, "pockets": [], "sinks": []}}}),
                 encoding="utf-8")
    m = ee.load_eligibility_map(p)
    assert m is not None and "LSR" in m["engines"]


def test_load_map_missing_engines_key(tmp_path):
    p = tmp_path / "map.json"
    p.write_text(json.dumps({"foo": 1}), encoding="utf-8")
    assert ee.load_eligibility_map(p) is None


# ─────────────────────────────────────────────────────────────────────────────
# 5. observe wiring — flag OFF byte-identical / flag ON 기록
# ─────────────────────────────────────────────────────────────────────────────
def _candles(n, close=100.0, vol=10.0):
    return [
        types.SimpleNamespace(open=close, high=close, low=close, close=close, volume=vol)
        for _ in range(n)
    ]


def _snap(funding=0.0):
    return types.SimpleNamespace(
        candles_1h=_candles(60), candles_4h=_candles(60), candles_15m=_candles(30),
        mark_price=100.0, funding_rate=funding, news=(),
    )


def test_eligibility_observe_flag_default_on(monkeypatch):
    # default ON(검증완료 record-only 도리). 미설정 → 관측 켜짐.
    monkeypatch.delenv("CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED", raising=False)
    assert ep._eligibility_observe_enabled() is True


def test_eligibility_observe_flag_off(monkeypatch):
    # 명시적 OFF(=0) → byte-identical (A/B 효과분리용).
    for v in ("0", "false", "no", "off"):
        monkeypatch.setenv("CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED", v)
        assert ep._eligibility_observe_enabled() is False


def test_observe_absent_when_off(monkeypatch):
    # 명시적 flag OFF(=0) → elig_* 키 미기록 (byte-identical).
    monkeypatch.setenv("CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED", "0")
    ctx = ep._build_decision_context(_snap(), regime="down_trend", symbol="BTCUSDT",
                                     side="short", engine="FG")
    assert "elig_verdict" not in ctx


def test_observe_present_when_on_with_map(monkeypatch):
    # flag ON + 맵 → elig_* 기록. 행동 무변경(ctx 는 반환 dict, 주문/사이징 무관).
    monkeypatch.setenv("CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED", "1")
    monkeypatch.setattr(ee, "load_eligibility_map", lambda *a, **k: _policy())
    ctx = ep._build_decision_context(_snap(funding=0.0), regime="down_trend",
                                     symbol="BTCUSDT", side="short", engine="FG")
    assert ctx["elig_verdict"] == ee.ELIG_SUPPRESS         # FG=글로벌 −EV 엔진
    assert "elig_basis" in ctx and "elig_strength" in ctx


def test_observe_no_map_no_keys(monkeypatch):
    # flag ON 이지만 맵 부재 → 기록 안 함(fail-soft, byte-identical).
    monkeypatch.setenv("CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED", "1")
    monkeypatch.setattr(ee, "load_eligibility_map", lambda *a, **k: None)
    ctx = ep._build_decision_context(_snap(), regime="down_trend", symbol="BTCUSDT",
                                     side="short", engine="FG")
    assert "elig_verdict" not in ctx


def test_observe_no_engine_no_keys(monkeypatch):
    # engine="" → eligibility 블록 skip (엔진 없으면 분류 불가).
    monkeypatch.setenv("CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED", "1")
    monkeypatch.setattr(ee, "load_eligibility_map", lambda *a, **k: _policy())
    ctx = ep._build_decision_context(_snap(), regime="down_trend", symbol="BTCUSDT",
                                     side="short", engine="")
    assert "elig_verdict" not in ctx


def test_observe_failsoft_on_exception(monkeypatch):
    # load_eligibility_map 예외 → ctx 정상 반환(키 미기록, 진입 흐름 무영향).
    monkeypatch.setenv("CRYPTO_ENGINE_ELIGIBILITY_OBSERVE_ENABLED", "1")

    def _boom(*a, **k):
        raise RuntimeError("boom")

    monkeypatch.setattr(ee, "load_eligibility_map", _boom)
    ctx = ep._build_decision_context(_snap(), regime="down_trend", symbol="BTCUSDT",
                                     side="short", engine="FG")
    assert "elig_verdict" not in ctx
    assert ctx["regime"] == "down_trend"   # 기존 ctx 정상


# ─────────────────────────────────────────────────────────────────────────────
# 6. 버킷 helper 경계
# ─────────────────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("val,expect", [
    (None, "?"), (10, "xfear"), (24.9, "xfear"), (25, "fear"), (44, "fear"),
    (45, "neutral"), (54, "neutral"), (55, "greed"), (74, "greed"), (75, "xgreed"), (90, "xgreed"),
])
def test_fg_bucket(val, expect):
    assert ee.fg_bucket(val) == expect


@pytest.mark.parametrize("val,expect", [
    (None, "?"), (0, "weak"), (32.9, "weak"), (33, "mid"), (66, "mid"), (67, "strong"), (99, "strong"),
])
def test_rs_bucket(val, expect):
    assert ee.rs_bucket(val) == expect


# ─────────────────────────────────────────────────────────────────────────────
# 7. cohort 게이트 — forward-only(OOS) (Codex S0 fix: in-sample 우위로 ready=true 금지)
# ─────────────────────────────────────────────────────────────────────────────
def test_cohort_gate_requires_forward_not_insample(monkeypatch):
    import scripts.analysis.analyze_eligibility_cohort as cohort

    # 시나리오: in-sample 은 suppress(−0.5) < permit(+0.1) 명확하지만 forward 진입은 thin(<min_n).
    # → eligibility_gate_ready 는 *반드시* False (forward 미충족). in-sample 자명우위로 true 금지.
    rows = []
    netr = {}
    for i in range(40):                       # in-sample suppress (forward=False)
        did = f"s{i}"
        rows.append({"decision_id": did, "ts": "2026-01-01T00:00:00+00:00",
                     "engine": "FG", "verdict": "suppress", "basis": "x",
                     "strength": 0.5, "is_forward": False})
        netr[did] = -0.5
    for i in range(40):                       # in-sample permit (forward=False)
        did = f"p{i}"
        rows.append({"decision_id": did, "ts": "2026-01-01T00:00:00+00:00",
                     "engine": "WIN", "verdict": "eligible", "basis": "x",
                     "strength": 0.0, "is_forward": False})
        netr[did] = 0.1
    for i in range(3):                        # forward suppress (n=3 < min_n=30)
        did = f"fs{i}"
        rows.append({"decision_id": did, "ts": "2026-12-01T00:00:00+00:00",
                     "engine": "FG", "verdict": "suppress", "basis": "x",
                     "strength": 0.5, "is_forward": True})
        netr[did] = -0.5

    monkeypatch.setattr(cohort, "_load_rows", lambda *a, **k: rows)
    monkeypatch.setattr(cohort, "_netr_by_decision", lambda venue: netr)
    monkeypatch.setattr(cohort, "load_eligibility_map", lambda *a, **k: {"built_at": "2026-06-01"},
                        raising=False)
    # load_eligibility_map 는 analyze 내부 lazy import — engine_eligibility 측을 패치.
    monkeypatch.setattr(ee, "load_eligibility_map", lambda *a, **k: {"built_at": "2026-06-01"})

    res = cohort.analyze(min_n=30)
    assert res["eligibility_gate_ready"] is False             # forward thin → 게이트 미통과
    # in-sample 수치는 참고로 노출되나 게이트엔 미반영.
    assert res["net_r_suppress_vs_permit"]["suppress"]["mean"] < 0
    assert "INSUFFICIENT(forward)" in res["verdict"]


def test_cohort_is_forward_timezone_aware(tmp_path):
    # Codex S0(2차): entry ts=KST(+09:00), built_at=UTC(+00:00). 문자열 비교는 false-forward 유발.
    # aware datetime 절대시각 비교로 교정됐는지 — lexical-after 지만 실제-before 는 forward=False.
    import scripts.analysis.analyze_eligibility_cohort as cohort

    built_at = "2026-06-12T08:14:29+00:00"                 # UTC 08:14
    # (A) KST 08:46 = UTC(전날) 23:46 < built_at → lexical "08:46+09:00">"08:14+00:00" 이나 forward=False.
    # (B) KST 2026-06-13T00:00 = UTC 06-12 15:00 > built_at → genuine forward=True.
    rows_jsonl = [
        {"decision_id": "A", "ts": "2026-06-12T08:46:07+09:00", "chosen_engine": "FG",
         "symbol": "BTCUSDT", "side": "short", "context": {"funding_rate": 0.0}},
        {"decision_id": "B", "ts": "2026-06-13T00:00:00+09:00", "chosen_engine": "FG",
         "symbol": "BTCUSDT", "side": "short", "context": {"funding_rate": 0.0}},
    ]
    p = tmp_path / "ed.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows_jsonl), encoding="utf-8")
    emap = {"engines": {"FG": {"verdict": "suppress",
            "global": {"n": 20, "mean_r": -0.33}, "pockets": [], "sinks": []}}}
    loaded = cohort._load_rows(p, emap, forward_after=built_at)
    by_id = {r["decision_id"]: r for r in loaded}
    assert by_id["A"]["is_forward"] is False    # lexical-after but UTC-before → NOT forward
    assert by_id["B"]["is_forward"] is True      # genuine forward


def test_cohort_parse_iso():
    import scripts.analysis.analyze_eligibility_cohort as cohort
    a = cohort._parse_iso("2026-06-12T08:46:07+09:00")
    b = cohort._parse_iso("2026-06-12T08:14:29+00:00")
    assert a is not None and b is not None
    assert a < b                                 # KST 08:46 = UTC 전날 23:46 < UTC 08:14
    assert cohort._parse_iso("") is None
    assert cohort._parse_iso("garbage") is None


def test_session_kst():
    assert ee.session_kst("2026-06-12T05:00:00+00:00") == "asia"     # 14:00 KST
    assert ee.session_kst("2026-06-12T12:00:00+00:00") == "europe"   # 21:00 KST
    assert ee.session_kst("2026-06-12T13:00:00+00:00") == "us"       # 22:00 KST
    assert ee.session_kst("") == "?"
    assert ee.session_kst("garbage") == "?"
