"""반복실수 cross-day ledger 단위 테스트 (observe/advisory·record-only).

모든 테스트는 tmp_path `path=` override 를 써 prod data/mistake_ledger.jsonl 을 절대 건드리지
않는다(response_log 테스트 방식 동일). compute_mistake_id 시그니처·record_occurrence 스키마/
OFF no-op·summarize/recurring 집계·fail-soft 를 검증.
"""

from __future__ import annotations

import json

from engine.learn.review import mistake_ledger as ml


# ─── compute_mistake_id ─────────────────────────────────────────────────────

def test_compute_mistake_id_dominant_0608_case():
    """06-08 지배 손실 시그니처(LSR Extreme SHORT in up_trend, trend 역행, rvol low).

    R4-6: rvol 버킷이 regime_classifier.rvol_bucket SSOT(경계 0.8/1.5·라벨 low/mid/high)로
    단일화 — 0.429<0.8 → 'low'(구 'lo').
    """
    rec = {
        "engine": "LongShortRatioExtreme",
        "regime": "up_trend",
        "side": "SHORT",
        "bases": [{"engine": "LongShortRatioExtreme"}],
        "context": {"trend_1h": "bullish", "rvol_15m": 0.429},
    }
    assert (
        ml.compute_mistake_id(rec)
        == "LongShortRatioExtreme|up_trend|SHORT|trendmis=True|bases1|rvol=low"
    )


def test_compute_mistake_id_none_safe_and_buckets():
    # None context / 미상 trend → trendmis=None, rvol ? (R4-6: regime_classifier SSOT 미상라벨)
    assert ml.compute_mistake_id({"engine": "E", "regime": "r", "side": "long"}) == (
        "E|r|LONG|trendmis=None|bases0|rvol=?"
    )
    # LONG vs bearish 1h = 역행, rvol 경계(regime_classifier 0.8/1.5): 1.0→mid, 2.0→high
    rec = {"engine": "E", "regime": "r", "side": "LONG", "bases": [1, 2],
           "context": {"trend_1h": "bearish", "rvol_15m": 1.0}}
    assert ml.compute_mistake_id(rec) == "E|r|LONG|trendmis=True|bases2|rvol=mid"
    rec["context"]["rvol_15m"] = 2.0
    assert ml.compute_mistake_id(rec) == "E|r|LONG|trendmis=True|bases2|rvol=high"
    # 경계 이동 입증(R4-6): 0.9 는 구버킷 'lo'(<1.0) → 신버킷 'mid'(≥0.8)
    rec["context"]["rvol_15m"] = 0.9
    assert ml.compute_mistake_id(rec) == "E|r|LONG|trendmis=True|bases2|rvol=mid"
    # 추세 정합(SHORT in bearish) → trendmis=False, 0.5<0.8 → low
    rec2 = {"engine": "E", "regime": "r", "side": "SHORT",
            "context": {"trend_1h": "bearish", "rvol_15m": 0.5}}
    assert ml.compute_mistake_id(rec2) == "E|r|SHORT|trendmis=False|bases0|rvol=low"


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
    assert r["mistake_id"] == "LongShortRatioExtreme|up_trend|SHORT|trendmis=True|bases1|rvol=low"
    assert r["net_r"] == -1.18 and r["outcome"] == "loss"
    assert r["trend_misaligned"] is True and r["n_bases"] == 1 and r["rvol_bucket"] == "low"
    # lesson_excerpt 미전달 → 키 생략
    assert "lesson_excerpt" not in r


def test_record_occurrence_row_symbol_exit_reason_capit(tmp_path):
    # AB-0033: symbol/exit_reason/capitulation_1h additive 메타 필드(confound 추적).
    p = tmp_path / "mistake_ledger.jsonl"
    rec = _sample_rec()
    rec["symbol"] = "SOLUSDT"
    rec["exit_reason"] = "HARD_SL_HIT"
    rec["context"] = {"trend_1h": "bullish", "rvol_15m": 0.429, "capitulation_1h": True}
    assert ml.record_occurrence(rec, "2026-06-08", path=p, enabled=True) is True
    r = json.loads(p.read_text().splitlines()[0])
    assert r["symbol"] == "SOLUSDT"
    assert r["exit_reason"] == "HARD_SL_HIT"
    assert r["capitulation_1h"] is True
    # mistake_id 는 symbol/exit_reason 미포함(시그니처 폭발 방지)
    assert "SOLUSDT" not in r["mistake_id"] and "HARD_SL" not in r["mistake_id"]


def test_record_occurrence_row_meta_none_safe(tmp_path):
    # symbol/exit_reason/capitulation 부재 → None (날조 금지).
    p = tmp_path / "mistake_ledger.jsonl"
    assert ml.record_occurrence(_sample_rec(), "2026-06-08", path=p, enabled=True) is True
    r = json.loads(p.read_text().splitlines()[0])
    assert r["symbol"] is None and r["exit_reason"] is None and r["capitulation_1h"] is None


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


# ─── 학습 위생 가드 (fake-win/추정청산 제외) ────────────────────────────────

def _artifact_rec(**flags):
    """clean _sample_rec + 학습 hygiene 플래그 override."""
    rec = _sample_rec()
    rec.update(flags)
    return rec


def test_fake_event_entry_stale_fully_excluded(tmp_path):
    # 가짜 0분 TP1(entry_stale_fake_win) = 가짜 이벤트 → occurrence 자체 제외(미기록).
    p = tmp_path / "mistake_ledger.jsonl"
    rec = _artifact_rec(entry_stale_fake_win=True, r_multiple_net=1.0012, outcome="win")
    assert ml.record_occurrence(rec, "2026-06-05", path=p, enabled=True) is False
    assert not p.exists()


def test_unverified_pnl_external_close_keeps_occurrence_excludes_netr(tmp_path):
    # 추정 외부청산(external_close_estimate) = 실제 청산이나 P&L 미검증 →
    # occurrence(반복신호)는 보존, net_r/outcome 만 제외(mean_R/loss_rate 오염 차단).
    p = tmp_path / "mistake_ledger.jsonl"
    rec = _artifact_rec(external_close_estimate=True, r_multiple_net=-0.5, outcome="loss")
    assert ml.record_occurrence(rec, "2026-06-05", path=p, enabled=True) is True
    r = json.loads(p.read_text().splitlines()[0])
    assert r["net_r"] is None and r["outcome"] is None
    assert r["net_r_excluded"] == "external_close_estimate"
    # summarize: occurrence 는 카운트되나 net_r 은 mean/loss 산식에서 제외(None skip).
    summary = ml.summarize_ledger(p)
    s = next(iter(summary.values()))
    assert s["count"] == 1
    assert s["mean_net_r"] is None and s["loss_rate"] is None


def test_record_occurrence_records_clean_trade_with_flags_false(tmp_path):
    # 플래그가 False/부재면 정상 기록 (control).
    p = tmp_path / "mistake_ledger.jsonl"
    rec = _artifact_rec(entry_stale_fake_win=False, external_close_estimate=False)
    assert ml.record_occurrence(rec, "2026-06-08", path=p, enabled=True) is True
    rows = [json.loads(l) for l in p.read_text().splitlines() if l.strip()]
    assert len(rows) == 1 and rows[0]["net_r"] == -1.18 and "net_r_excluded" not in rows[0]


def test_hygiene_master_off_records_artifact_with_real_netr(tmp_path, monkeypatch):
    # 마스터 롤백: CRYPTO_MISTAKE_LEDGER_HYGIENE_ENABLED=0 → artifact 도 실 net_r 로 기록(기존 동작).
    monkeypatch.setenv("CRYPTO_MISTAKE_LEDGER_HYGIENE_ENABLED", "0")
    p = tmp_path / "mistake_ledger.jsonl"
    rec = _artifact_rec(entry_stale_fake_win=True, r_multiple_net=1.0012, outcome="win")
    assert ml.record_occurrence(rec, "2026-06-05", path=p, enabled=True) is True
    r = json.loads(p.read_text().splitlines()[0])
    assert r["net_r"] == 1.0012 and "net_r_excluded" not in r


def test_hygiene_inherits_reconstructor_flag_off(tmp_path, monkeypatch):
    # per-artifact 정책 SSOT: reconstructor entry_stale 가드 OFF → fake-event 도 기록(실 net_r).
    monkeypatch.setenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", "0")
    p = tmp_path / "mistake_ledger.jsonl"
    rec = _artifact_rec(entry_stale_fake_win=True, r_multiple_net=1.0012, outcome="win")
    assert ml.record_occurrence(rec, "2026-06-05", path=p, enabled=True) is True
    r = json.loads(p.read_text().splitlines()[0])
    assert r["net_r"] == 1.0012  # entry_stale 가드 OFF → 제외 안 함
    # external_close 가드는 여전히 ON → occurrence 보존·net_r 제외.
    p2 = tmp_path / "ml2.jsonl"
    rec2 = _artifact_rec(external_close_estimate=True, r_multiple_net=-0.5, outcome="loss")
    assert ml.record_occurrence(rec2, "2026-06-05", path=p2, enabled=True) is True
    assert json.loads(p2.read_text().splitlines()[0])["net_r"] is None


def test_learning_artifact_kind_helper(monkeypatch):
    # 헬퍼 직접 검증 (default 가드 ON 가정).
    monkeypatch.delenv("CRYPTO_MISTAKE_LEDGER_HYGIENE_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_ENTRY_STALE_QUARANTINE_ENABLED", raising=False)
    monkeypatch.delenv("CRYPTO_EXTERNAL_CLOSE_ESTIMATE_QUARANTINE_ENABLED", raising=False)
    assert ml._learning_artifact_kind({"entry_stale_fake_win": True}) == ml._ARTIFACT_FAKE_EVENT
    assert ml._learning_artifact_kind({"external_close_estimate": True}) == ml._ARTIFACT_UNVERIFIED_PNL
    assert ml._learning_artifact_kind({"entry_stale_fake_win": False}) is None
    assert ml._learning_artifact_kind({}) is None
    assert ml._learning_artifact_kind({"opener_id": "x"}) is None
    # 마스터 OFF → 항상 None
    monkeypatch.setenv("CRYPTO_MISTAKE_LEDGER_HYGIENE_ENABLED", "0")
    assert ml._learning_artifact_kind({"entry_stale_fake_win": True}) is None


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
    mid = "LongShortRatioExtreme|up_trend|SHORT|trendmis=True|bases1|rvol=low"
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
