"""tests/test_divergence_baseline.py — A5 괴리 rolling baseline provider 검증.

per-symbol 누적·dedup·영속·동적 z-score·lookahead 차단.
"""
from __future__ import annotations

import json

from engine.observe.analysis.divergence_baseline import DivergenceBaselineProvider


def _prov(tmp_path, maxlen=288):
    return DivergenceBaselineProvider(path=str(tmp_path / "div.json"), maxlen=maxlen)


def test_record_and_history(tmp_path):
    p = _prov(tmp_path)
    for v in [0.1, 0.2, 0.3]:
        p.record("BTCUSDT", v)
    assert p.history("BTCUSDT") == [0.1, 0.2, 0.3]
    assert p.sample_count("BTCUSDT") == 3


def test_last_signed_set_and_read(tmp_path):
    # ①-갭2: (div, z) 런타임 캐시 — market_state G3 가 재fetch 없이 읽음.
    p = _prov(tmp_path)
    assert p.last_signed("BTCUSDT") is None        # 미관측 → None
    p.set_last_signed("BTCUSDT", 0.5, 2.0)
    assert p.last_signed("BTCUSDT") == (0.5, 2.0)


def test_last_signed_none_invalidates_stale(tmp_path):
    # Codex S2: 실패 스캔(div/z None)이 이전 stale 값을 지워야 함(미관측=폴백).
    p = _prov(tmp_path)
    p.set_last_signed("BTCUSDT", 0.5, 2.0)
    p.set_last_signed("BTCUSDT", None, None)       # 실패 스캔 → 무효화
    assert p.last_signed("BTCUSDT") is None
    p.set_last_signed("BTCUSDT", 0.3, 1.0)
    p.set_last_signed("BTCUSDT", 0.3, float("nan"))  # 비유한 z → 무효화
    assert p.last_signed("BTCUSDT") is None


def test_consecutive_duplicate_deduped(tmp_path):
    # LSR 5m 갱신 → 15s 스캔 동일 div 반복 → dedup(분포 왜곡 차단).
    p = _prov(tmp_path)
    for v in [0.5, 0.5, 0.5, 0.6, 0.6, 0.5]:
        p.record("BTCUSDT", v)
    assert p.history("BTCUSDT") == [0.5, 0.6, 0.5]  # 연속 중복만 제거(비연속 0.5 재등장 OK)


def test_none_and_nonfinite_ignored(tmp_path):
    p = _prov(tmp_path)
    p.record("BTCUSDT", None)
    p.record("BTCUSDT", float("nan"))
    p.record("BTCUSDT", float("inf"))
    p.record("BTCUSDT", 0.1)
    assert p.history("BTCUSDT") == [0.1]


def test_persistence_survives_reload(tmp_path):
    path = str(tmp_path / "div.json")
    p1 = DivergenceBaselineProvider(path=path)
    for v in [0.1, 0.2, 0.3]:
        p1.record("ETHUSDT", v)
    assert p1.flush() is True
    # 디스크에서 새 인스턴스 load → 동일 history.
    p2 = DivergenceBaselineProvider(path=path)
    assert p2.history("ETHUSDT") == [0.1, 0.2, 0.3]
    # 파일 형식 확인.
    with open(path) as f:
        assert json.load(f)["ETHUSDT"] == [0.1, 0.2, 0.3]


def test_flush_noop_when_clean(tmp_path):
    p = _prov(tmp_path)
    assert p.flush() is False  # 기록 없음 → no-op
    p.record("BTCUSDT", 0.1)
    assert p.flush() is True
    assert p.flush() is False  # 두번째는 dirty 아님


def test_maxlen_eviction(tmp_path):
    p = _prov(tmp_path, maxlen=20)
    for i in range(50):
        p.record("BTCUSDT", float(i))  # 전부 distinct → dedup 없음
    h = p.history("BTCUSDT")
    assert len(h) == 20            # 캡
    assert h[0] == 30.0 and h[-1] == 49.0  # 최근 20개


def test_zscore_lookahead_safe(tmp_path):
    """zscore(현재div)는 record 전 호출 → 과거 history 만 사용(현재 미포함)."""
    p = _prov(tmp_path)
    # 25개 과거 spread 분포 적재(MAD>0).
    for v in ([-2.0, -1.0, 0.0, 1.0, 2.0] * 5):
        p.record("BTCUSDT", v + 1e-9 * (hash(str(v)) % 7))  # 미세 변화로 dedup 회피
    # 현재 극단 div 의 z-score(아직 record 안 함) → history(과거)만 반영.
    n_before = p.sample_count("BTCUSDT")
    z = p.zscore("BTCUSDT", 5.0)
    assert z is not None and z > 0
    assert p.sample_count("BTCUSDT") == n_before  # zscore 가 history 안 바꿈


def test_zscore_none_when_insufficient(tmp_path):
    p = _prov(tmp_path)
    for v in [0.1, 0.2, 0.3]:
        p.record("BTCUSDT", v)
    assert p.zscore("BTCUSDT", 0.5) is None  # <20 표본
