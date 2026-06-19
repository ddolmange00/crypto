"""Phase 5b — paired challenger A/B(paired_challenger) 단위 테스트."""
from __future__ import annotations

from engine.infra.policy.paired_challenger import analyze_paired_challenger


def _champ(symbol, ts, net, status="closed"):
    return {"shadow_kind": "paired_champion", "status": status, "symbol": symbol,
            "ts": ts, "would_net_pnl_pct": net}


def _chal(symbol, ts, net, preset="ALT", status="closed"):
    return {"shadow_kind": "ab_preset", "status": status, "symbol": symbol, "ts": ts,
            "preset_name": preset, "would_net_pnl_pct": net}


def test_pairs_by_symbol_and_minute_bucket():
    rows = [
        _champ("BTCUSDT", "2026-06-03T10:00:01+09:00", 0.2),
        _chal("BTCUSDT", "2026-06-03T10:00:03+09:00", 0.5),   # 같은 분 → 페어
        _chal("ETHUSDT", "2026-06-03T10:00:03+09:00", 0.9),   # champion 없음 → 페어X
    ]
    r = analyze_paired_challenger(rows)
    assert r["n_pairs"] == 1
    assert r["n_champions"] == 1 and r["n_challenger_signals"] == 2


def test_challenger_better_when_delta_positive():
    rows = []
    for i in range(25):
        ts = f"2026-06-03T10:{i:02d}:01+09:00"
        rows.append(_champ("BTCUSDT", ts, 0.0 + (0.01 if i % 2 else -0.01)))
        rows.append(_chal("BTCUSDT", ts, 0.5 + (0.01 if i % 2 else -0.01)))  # +0.5 우위
    g = analyze_paired_challenger(rows)["groups"][0]
    assert g["n_pairs"] == 25 and g["lcb"] > 0 and g["verdict"] == "challenger_better"
    assert g["challenger_win_rate"] == 100.0


def test_champion_better_when_delta_negative():
    rows = []
    for i in range(25):
        ts = f"2026-06-03T10:{i:02d}:01+09:00"
        rows.append(_champ("BTCUSDT", ts, 0.5))
        rows.append(_chal("BTCUSDT", ts, 0.0 + (0.01 if i % 2 else -0.01)))   # challenger 열위
    g = analyze_paired_challenger(rows)["groups"][0]
    assert g["ucb"] < 0 and g["verdict"] == "champion_better"


def test_accumulating_under_min_sample():
    rows = []
    for i in range(5):
        ts = f"2026-06-03T10:{i:02d}:01+09:00"
        rows.append(_champ("BTCUSDT", ts, 0.0))
        rows.append(_chal("BTCUSDT", ts, 0.5))
    assert analyze_paired_challenger(rows)["groups"][0]["verdict"] == "accumulating"


def test_open_and_missing_net_excluded():
    rows = [
        _champ("BTCUSDT", "2026-06-03T10:00:01+09:00", 0.2),
        _chal("BTCUSDT", "2026-06-03T10:00:03+09:00", 0.5, status="open"),       # open → 제외
        _chal("BTCUSDT", "2026-06-03T10:00:04+09:00", None),                     # net 없음 → 제외
    ]
    r = analyze_paired_challenger(rows)
    assert r["n_pairs"] == 0   # 유효 challenger 없음


def test_empty_safe():
    r = analyze_paired_challenger([])
    assert r["n_pairs"] == 0 and r["groups"] == [] and r["n_champions"] == 0


def test_no_mispair_across_scans_window():
    """Codex S2: 같은 분 2회 스캔(30s 간격)이어도 시간창(20s) 밖 champion 과는 페어 안 됨."""
    rows = [
        _champ("BTCUSDT", "2026-06-03T10:00:00+09:00", 0.1),   # 스캔 A
        _chal("BTCUSDT", "2026-06-03T10:00:01+09:00", 0.5),    # 스캔 A challenger (1s → 페어)
        _chal("BTCUSDT", "2026-06-03T10:00:31+09:00", 9.9),    # 스캔 B challenger (31s → A champ 과 오페어 X)
    ]
    r = analyze_paired_challenger(rows)
    assert r["n_pairs"] == 1                          # 스캔 B challenger 는 페어 안 됨
    assert r["groups"][0]["avg_delta_pct"] == 0.4     # 0.5−0.1 (9.9 오페어면 9.8)


def test_multiple_challenger_presets_grouped():
    rows = []
    for i in range(22):
        ts = f"2026-06-03T11:{i:02d}:01+09:00"
        rows.append(_champ("BTCUSDT", ts, 0.0))
        rows.append(_chal("BTCUSDT", ts, 0.3, preset="ALT_A"))
        rows.append(_chal("BTCUSDT", ts, -0.3, preset="ALT_B"))
    r = analyze_paired_challenger(rows)
    presets = {g["challenger_preset"]: g for g in r["groups"]}
    assert set(presets) == {"ALT_A", "ALT_B"}
    assert presets["ALT_A"]["verdict"] == "challenger_better"
    assert presets["ALT_B"]["verdict"] == "champion_better"
