"""LSR 임계 enforce 판정기 (scripts/analyze_lsr_threshold.py).

핀: (1) LSR-endorsed 필터(절대극단×방향). (2) would_fire_relative=False(baseline) cohort net-R join.
   (3) enforce_percentile_ready 게이트 (False cohort n≥min_n + mean net-R<0 = 거르는 게 +EV).
   (4) historical(lsr_pct=None) 안전 — pct 미적재 verdict. (5) 빈 파일 안전.
데이터 레이어 = entry_decisions.jsonl(context.long_short_ratio[_pct] + decision_id).
"""
import json

from scripts.analysis import analyze_lsr_threshold as az


def _write_entry_decisions(path, rows):
    """rows: [(decision_id, side, lsr, lsr_pct, engine)]"""
    with path.open("w", encoding="utf-8") as fh:
        for did, side, lsr, lsr_pct, eng in rows:
            rec = {"decision_id": did, "side": side, "chosen_engine": eng,
                   "context": {"long_short_ratio": lsr, "long_short_ratio_pct": lsr_pct}}
            fh.write(json.dumps(rec) + "\n")


def test_is_lsr_endorsed():
    assert az._is_lsr_endorsed(2.6, "short") is True      # 롱 과열 → short endorse
    assert az._is_lsr_endorsed(2.6, "long") is False      # 방향 불일치
    assert az._is_lsr_endorsed(0.3, "long") is True       # 숏 과열 → long endorse
    assert az._is_lsr_endorsed(1.8, "short") is False     # 비-극단
    assert az._is_lsr_endorsed(None, "short") is False
    assert az._is_lsr_endorsed(float("nan"), "short") is False


def test_would_fire_relative():
    assert az._would_fire_relative(95.0, "short") is True   # 자기분포 상위
    assert az._would_fire_relative(60.0, "short") is False  # baseline
    assert az._would_fire_relative(5.0, "long") is True
    assert az._would_fire_relative(None, "short") is None   # pct 미적재(historical)


def test_pct_bucket():
    assert az._pct_bucket(10) == "<50"
    assert az._pct_bucket(80) == "70-90"
    assert az._pct_bucket(95) == ">=90"
    assert az._pct_bucket(None) == "?"


def test_filter_excludes_non_endorsed(tmp_path, monkeypatch):
    rows = [("d0", "short", 2.8, 95.0, "LongShortRatioExtreme"),  # endorsed
            ("d1", "short", 1.5, 40.0, "Breakdown"),              # lsr<2.5 → 제외
            ("d2", "long", 2.8, 95.0, "FearGreed")]               # 방향 불일치 → 제외
    jp = tmp_path / "ed.jsonl"
    _write_entry_decisions(jp, rows)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total_events"] == 1            # d0 만 endorsed
    assert res["side_counts"] == {"short": 1}


def test_enforce_percentile_ready_when_baseline_negative(tmp_path, monkeypatch):
    # 40 baseline 발화(lsr_pct=60 → would_relative=False), mean net-R<0 → 거르는 게 +EV.
    rows = [(f"d{i}", "short", 2.8, 60.0, "LongShortRatioExtreme") for i in range(40)]
    jp = tmp_path / "ed.jsonl"
    _write_entry_decisions(jp, rows)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {f"d{i}": -0.5 for i in range(40)})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["net_r_by_relative"]["false"]["n"] == 40
    assert res["net_r_by_relative"]["false"]["mean"] == -0.5
    assert res["enforce_percentile_ready"] is True
    assert "PERCENTILE-ENFORCE +EV" in res["verdict"]
    assert res["fire_counts"]["false"] == 40


def test_baseline_positive_means_dont_enforce(tmp_path, monkeypatch):
    rows = [(f"d{i}", "short", 2.8, 60.0, "LongShortRatioExtreme") for i in range(40)]
    jp = tmp_path / "ed.jsonl"
    _write_entry_decisions(jp, rows)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {f"d{i}": 0.4 for i in range(40)})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["enforce_percentile_ready"] is False
    assert "비권장" in res["verdict"]


def test_historical_no_pct_verdict(tmp_path, monkeypatch):
    # lsr_pct=None(historical) → pct cohort 0, lsr 값/net-R 은 가용. enforce 미준비 + PCT 미적재 verdict.
    rows = [(f"d{i}", "short", 2.7, None, "LongShortRatioExtreme") for i in range(40)]
    jp = tmp_path / "ed.jsonl"
    _write_entry_decisions(jp, rows)
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {f"d{i}": -0.3 for i in range(40)})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["enforce_percentile_ready"] is False
    assert res["fire_counts"].get("none") == 40
    assert "PCT 미적재" in res["verdict"]
    # historical 도 lsr 값 버킷 net-R 은 측정됨 (2.7 → '2.6-2.8' 버킷)
    assert res["net_r_by_val_bucket"]["2.6-2.8"]["n"] == 40


def test_empty_file_safe(tmp_path, monkeypatch):
    jp = tmp_path / "e.jsonl"
    jp.write_text("")
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total_events"] == 0 and res["enforce_percentile_ready"] is False
