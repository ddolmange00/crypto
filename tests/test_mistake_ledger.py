"""반복실수 cross-day ledger 단위 테스트 (observe/advisory·record-only).

모든 테스트는 tmp_path `path=` override 를 써 prod data/mistake_ledger.jsonl 을 절대 건드리지
않는다(response_log 테스트 방식 동일). compute_mistake_id 시그니처·record_occurrence 스키마/
OFF no-op·summarize/recurring 집계·fail-soft 를 검증.
"""

from __future__ import annotations

import json

from engine.review import mistake_ledger as ml


# ─── compute_mistake_id ─────────────────────────────────────────────────────

def test_compute_mistake_id_dominant_0608_case():
    """06-08 지배 손실 시그니처(LSR Extreme SHORT in up_trend, trend 역행, rvol lo)."""
    rec = {
        "engine": "LongShortRatioExtreme",
        "regime": "up_trend",
        "side": "SHORT",
        "bases": [{"engine": "LongShortRatioExtreme"}],
        "context": {"trend_1h": "bullish", "rvol_15m": 0.429},
    }
    assert (
        ml.compute_mistake_id(rec)
        == "LongShortRatioExtreme|up_trend|SHORT|trendmis=True|bases1|rvol=lo"
    )


def test_compute_mistake_id_none_safe_and_buckets():
    # None context / 미상 trend → trendmis=None, rvol na
    assert ml.compute_mistake_id({"engine": "E", "regime": "r", "side": "long"}) == (
        "E|r|LONG|trendmis=None|bases0|rvol=na"
    )
    # LONG vs bearish 1h = 역행, rvol 경계: 1.0→mid, 2.0→hi
    rec = {"engine": "E", "regime": "r", "side": "LONG", "bases": [1, 2],
           "context": {"trend_1h": "bearish", "rvol_15m": 1.0}}
    assert ml.compute_mistake_id(rec) == "E|r|LONG|trendmis=True|bases2|rvol=mid"
    rec["context"]["rvol_15m"] = 2.0
    assert ml.compute_mistake_id(rec) == "E|r|LONG|trendmis=True|bases2|rvol=hi"
    # 추세 정합(SHORT in bearish) → trendmis=False
    rec2 = {"engine": "E", "regime": "r", "side": "SHORT",
            "context": {"trend_1h": "bearish", "rvol_15m": 0.5}}
    assert ml.compute_mistake_id(rec2) == "E|r|SHORT|trendmis=False|bases0|rvol=lo"


# ─── record_occurrence ──────────────────────────────────────────────────────

def _sample_rec():
    return {
        "opener_id": "abc123",
        "engine": "LongShortRatioExtreme",
        "regime": "up_trend",
        "side": "SHORT",
        "bases": [{"engine": "LongShortRatioExtreme"}],
        "context": {"trend_1h": "bullish", "rvol_15m": 0.429},
        "r_multiple_net": -1.18,
        "outcome": "loss",
    }


def test_record_occurrence_writes_schema(tmp_path):
    p = tmp_path / "mistake_ledger.jsonl"
    ok = ml.record_occurrence(_sample_rec(), "2026-06-08", path=p, enabled=True)
    assert ok is True
    rows = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    assert len(rows) == 1
    r = rows[0]
    for key in ("ts", "date_kst", "mistake_id", "opener_id", "engine", "regime",
                "side", "trend_misaligned", "n_bases", "rvol_bucket", "net_r", "outcome"):
        assert key in r, f"missing key {key}"
    assert r["date_kst"] == "2026-06-08"
    assert r["mistake_id"] == "LongShortRatioExtreme|up_trend|SHORT|trendmis=True|bases1|rvol=lo"
    assert r["net_r"] == -1.18 and r["outcome"] == "loss"
    assert r["trend_misaligned"] is True and r["n_bases"] == 1 and r["rvol_bucket"] == "lo"
    # lesson_excerpt 미전달 → 키 생략
    assert "lesson_excerpt" not in r


def test_record_occurrence_lesson_excerpt_optional(tmp_path):
    p = tmp_path / "mistake_ledger.jsonl"
    ml.record_occurrence(_sample_rec(), "2026-06-08", path=p, enabled=True,
                         lesson_excerpt="추세 역행 숏 금지")
    r = json.loads(p.read_text().splitlines()[0])
    assert r["lesson_excerpt"] == "추세 역행 숏 금지"


def test_record_occurrence_disabled_noop(tmp_path):
    p = tmp_path / "mistake_ledger.jsonl"
    assert ml.record_occurrence(_sample_rec(), "2026-06-08", path=p, enabled=False) is False
    assert not p.exists()


def test_record_occurrence_env_off_noop(tmp_path, monkeypatch):
    monkeypatch.setenv("CRYPTO_MISTAKE_LEDGER_ENABLED", "0")
    p = tmp_path / "mistake_ledger.jsonl"
    # enabled 미전달 → env 게이트가 OFF 판정 → 미기록(byte-identical)
    assert ml.record_occurrence(_sample_rec(), "2026-06-08", path=p) is False
    assert not p.exists()


def test_record_occurrence_fail_soft_empty_rec(tmp_path):
    p = tmp_path / "mistake_ledger.jsonl"
    # 빈/잘못된 rec → 예외 없이 안전 처리
    assert ml.record_occurrence({}, "2026-06-08", path=p, enabled=True) is True
    assert ml.record_occurrence(None, "2026-06-08", path=p, enabled=True) is False  # type: ignore[arg-type]


# ─── summarize_ledger / recurring ───────────────────────────────────────────

def test_summarize_and_recurring_multiday(tmp_path):
    p = tmp_path / "mistake_ledger.jsonl"
    rec = _sample_rec()
    # 같은 mistake_id 를 2일에 걸쳐 occurrence (06-08 ×2, 06-09 ×1)
    ml.record_occurrence(rec, "2026-06-08", path=p, enabled=True)
    ml.record_occurrence(rec, "2026-06-08", path=p, enabled=True)
    ml.record_occurrence(rec, "2026-06-09", path=p, enabled=True)
    # 다른 시그니처를 하루만 (recurring 미포함이어야 함)
    other = {"engine": "Other", "regime": "down_trend", "side": "LONG",
             "context": {"trend_1h": "bullish", "rvol_15m": 3.0}, "r_multiple_net": 0.5}
    ml.record_occurrence(other, "2026-06-08", path=p, enabled=True)

    summary = ml.summarize_ledger(p)
    mid = "LongShortRatioExtreme|up_trend|SHORT|trendmis=True|bases1|rvol=lo"
    assert mid in summary
    s = summary[mid]
    assert s["count"] == 3
    assert s["n_days"] == 2
    assert s["first_seen"] == "2026-06-08" and s["last_seen"] == "2026-06-09"
    assert s["recent_net_r"] == -1.18  # 모두 동일 net_r → 평균 -1.18
    assert s["sample"]["engine"] == "LongShortRatioExtreme"

    rec_list = ml.recurring(p, min_days=2)
    ids = [r["mistake_id"] for r in rec_list]
    assert mid in ids
    # 하루만 발생한 'Other' 시그니처는 미포함
    assert all("Other" not in i for i in ids)


def test_recurring_single_day_excluded(tmp_path):
    p = tmp_path / "mistake_ledger.jsonl"
    ml.record_occurrence(_sample_rec(), "2026-06-08", path=p, enabled=True)
    ml.record_occurrence(_sample_rec(), "2026-06-08", path=p, enabled=True)
    # count=2 지만 n_days=1 → recurring(min_days=2) 미포함
    assert ml.recurring(p, min_days=2) == []
    summary = ml.summarize_ledger(p)
    only = next(iter(summary.values()))
    assert only["count"] == 2 and only["n_days"] == 1


def test_summarize_empty_and_corrupt_failsoft(tmp_path):
    # 없는 파일 → {}
    assert ml.summarize_ledger(tmp_path / "nope.jsonl") == {}
    # 손상된 라인 섞여도 fail-soft (유효 라인만 집계)
    p = tmp_path / "mistake_ledger.jsonl"
    ml.record_occurrence(_sample_rec(), "2026-06-08", path=p, enabled=True)
    with p.open("a", encoding="utf-8") as f:
        f.write("{not json}\n\n")
    summary = ml.summarize_ledger(p)
    assert sum(s["count"] for s in summary.values()) == 1
