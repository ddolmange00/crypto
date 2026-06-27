"""over_extension_gate enforce 판정기 (scripts/analyze_over_extension.py).

핀: (1) block/pass cohort net-R join 통계. (2) enforce_block_ready 게이트 = task 2-1 기준
   (block 이 pass 보다 *유의하게* 나쁨 + n≥min_n 양쪽 + block<0). (3) 게이트 역전/유의성/표본
   미달 분기. (4) ext_score 전제 진단. (5) 빈 journal 안전. (6) Welch t 헬퍼.
"""
import json

from scripts.analysis import analyze_over_extension as az


def _write_journal(path, events):
    with path.open("w", encoding="utf-8") as fh:
        for e in events:
            fh.write(json.dumps({"event_type": "over_extension_observe", "payload": e}) + "\n")


def _mixed_events(n_block, n_pass):
    """block n_block 건 + pass n_pass 건 (decision_id 분리)."""
    ev = [{"would_action": "block", "decision_id": f"b{i}", "ext_score": 0.85} for i in range(n_block)]
    ev += [{"would_action": "pass", "decision_id": f"p{i}", "ext_score": 0.1} for i in range(n_pass)]
    return ev


def test_new_event_name_and_action_key(tmp_path):
    """R9(2026-06-23): 신규 event_type 'over_extension' + payload 'action' 키 수집(레거시 호환 유지)."""
    p = tmp_path / "j.jsonl"
    with p.open("w", encoding="utf-8") as fh:
        # 신규: event_type=over_extension, action 키
        fh.write(json.dumps({"event_type": "over_extension",
                             "payload": {"action": "block", "decision_id": "n1", "ext_score": 0.85}}) + "\n")
        # 레거시: event_type=over_extension_observe, would_action 키
        fh.write(json.dumps({"event_type": "over_extension_observe",
                             "payload": {"would_action": "pass", "decision_id": "o1", "ext_score": 0.1}}) + "\n")
    evs = az._load_events(p)
    assert len(evs) == 2   # 신규 + 레거시 둘 다 수집
    actions = sorted((e.get("would_action") or e.get("action") or "?") for e in evs)
    assert actions == ["block", "pass"]   # action(신규)·would_action(레거시) 둘 다 인식


def test_ext_bucket():
    assert az._ext_bucket(0.05) == "0.0-0.2"
    assert az._ext_bucket(0.5) == "0.4-0.6"
    assert az._ext_bucket(0.95) == "0.8-1.0"
    assert az._ext_bucket("nan") == "?"


def test_stats_basic():
    s = az._stats([1.0, -1.0, 2.0])
    assert s["n"] == 3 and s["sum"] == 2.0 and s["win_rate"] == round(2 / 3, 3)
    assert az._stats([])["n"] == 0


def test_welch_t_directionality():
    # a(낮은 평균) − b(높은 평균) → t<0. 표본<2 → None.
    t, df = az._welch_t([-0.5, -0.4, -0.6, -0.5], [0.4, 0.3, 0.5, 0.4])
    assert t is not None and t < 0
    assert az._welch_t([1.0], [2.0, 3.0]) == (None, None)


def test_enforce_ready_when_block_significantly_worse(tmp_path, monkeypatch):
    # block 이 pass 보다 유의하게 나쁨(block≈−0.5, pass≈+0.2) + n≥30 양쪽 → enforce-block ready.
    events = _mixed_events(40, 40)
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    # 약간의 분산을 줘 Welch 분모가 0 이 아니게.
    netr = {f"b{i}": -0.5 + (0.02 if i % 2 else -0.02) for i in range(40)}
    netr.update({f"p{i}": 0.2 + (0.02 if i % 2 else -0.02) for i in range(40)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["net_r_by_action"]["block"]["n"] == 40
    assert res["block_vs_pass"]["block_worse_than_pass"] is True
    assert res["block_vs_pass"]["significant"] is True
    assert res["enforce_block_ready"] is True
    assert "ENFORCE-BLOCK +EV" in res["verdict"]


def test_not_ready_when_block_better_than_pass(tmp_path, monkeypatch):
    # ⭐ 핵심 회귀: block<0 이어도 block 이 pass 보다 *덜* 나쁘면(게이트 역전) enforce 금지.
    # (라이브 관측 패턴: block −0.05 > pass −0.28 → block<0 만 보면 false-positive 였던 결함.)
    events = _mixed_events(40, 40)
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    netr = {f"b{i}": -0.05 + (0.01 if i % 2 else -0.01) for i in range(40)}
    netr.update({f"p{i}": -0.30 + (0.01 if i % 2 else -0.01) for i in range(40)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["net_r_by_action"]["block"]["mean"] < 0          # block 절대 손실이지만
    assert res["block_vs_pass"]["block_worse_than_pass"] is False  # pass 보다 덜 나쁨
    assert res["enforce_block_ready"] is False
    assert "역전" in res["verdict"] or "비변별" in res["verdict"]


def test_not_ready_when_difference_insignificant(tmp_path, monkeypatch):
    # block 이 pass 보다 약간 낮으나 분산 커서 유의하지 않음 → INSUFFICIENT(유의성).
    events = _mixed_events(40, 40)
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    netr = {f"b{i}": (-1.5 if i % 2 else 1.3) for i in range(40)}   # mean≈−0.1, 분산 큼
    netr.update({f"p{i}": (-1.4 if i % 2 else 1.4) for i in range(40)})  # mean≈0.0
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["block_vs_pass"]["block_worse_than_pass"] is True
    assert res["block_vs_pass"]["significant"] is False
    assert res["enforce_block_ready"] is False
    assert "INSUFFICIENT" in res["verdict"]


def test_block_positive_means_dont_enforce(tmp_path, monkeypatch):
    # block 진입이 +EV(>=0) 면 막으면 손실 → enforce 비권장.
    events = _mixed_events(40, 40)
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    netr = {f"b{i}": 0.4 + (0.01 if i % 2 else -0.01) for i in range(40)}
    netr.update({f"p{i}": -0.1 + (0.01 if i % 2 else -0.01) for i in range(40)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["enforce_block_ready"] is False
    assert "비권장" in res["verdict"]


def test_insufficient_sample(tmp_path, monkeypatch):
    # block n<min_n → 표본 미달.
    events = _mixed_events(1, 40)
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    netr = {"b0": -0.5}
    netr.update({f"p{i}": -0.3 for i in range(40)})
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["enforce_block_ready"] is False
    assert "INSUFFICIENT" in res["verdict"]


def test_ext_premise_diagnostic(tmp_path, monkeypatch):
    # 높은 ext 버킷이 더 좋으면 premise_holds=False (전제 반증).
    events = ([{"would_action": "pass", "decision_id": f"lo{i}", "ext_score": 0.1} for i in range(5)]
              + [{"would_action": "block", "decision_id": f"hi{i}", "ext_score": 0.9} for i in range(5)])
    jp = tmp_path / "j.jsonl"
    _write_journal(jp, events)
    netr = {f"lo{i}": -0.4 for i in range(5)}     # 낮은 ext = 나쁨
    netr.update({f"hi{i}": 0.3 for i in range(5)})  # 높은 ext = 좋음
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: netr)
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["ext_score_premise"] is not None
    assert res["ext_score_premise"]["premise_holds"] is False


def test_empty_journal_safe(tmp_path, monkeypatch):
    jp = tmp_path / "e.jsonl"
    jp.write_text("")
    monkeypatch.setattr(az, "_netr_by_decision", lambda v: {})
    res = az.analyze(jp, venue="paper", min_n=30)
    assert res["n_total_events"] == 0 and res["enforce_block_ready"] is False
    assert res["ext_score_premise"] is None
