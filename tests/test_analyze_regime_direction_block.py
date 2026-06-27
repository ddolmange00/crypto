"""B1 regime direction-block 분석기 (scripts/analyze_regime_direction_block.py).

핀: long/short 차단 카운트·비대칭 ratio · per-scan 연속중복 dedup · regime|side · 빈 로그 안전.
"""
from scripts.analysis import analyze_regime_direction_block as az


def _line(symbol="ETHUSDT", regime="bear", conf="high", suppressed="long"):
    return (f"2026-06-11 10:00:00 [INFO] engine.observe.analysis.confluence: regime_direction_block "
            f"symbol={symbol} regime={regime} conf={conf} suppressed={suppressed}\n")


def test_long_block_dominates_bear(tmp_path):
    log = tmp_path / "bot.log"
    # bear 4종목 롱차단 + bull 1종목 숏차단 (연속중복 1건씩 추가 → dedup)
    log.write_text(
        _line("ETHUSDT", "bear", "high", "long")
        + _line("ETHUSDT", "bear", "high", "long")      # 연속중복 → skip
        + _line("SOLUSDT", "bear", "high", "long")
        + _line("XRPUSDT", "bear", "medium", "long")
        + _line("BTCUSDT", "bull", "high", "short"))
    res = az.analyze([str(log)])
    assert res["raw_lines"] == 5 and res["unique_blocks"] == 4   # 연속중복 1 제거
    assert res["by_suppressed"]["long"] == 3 and res["by_suppressed"]["short"] == 1
    assert res["long_block_vs_short_block_ratio"] == 3.0
    assert "EV 누수 의심" in res["verdict"]


def test_dedup_only_consecutive(tmp_path):
    log = tmp_path / "bot.log"
    # 동일 키가 비연속(사이에 다른 키)이면 둘 다 카운트
    log.write_text(
        _line("ETHUSDT", "bear", "high", "long")
        + _line("SOLUSDT", "bear", "high", "long")
        + _line("ETHUSDT", "bear", "high", "long"))
    res = az.analyze([str(log)])
    assert res["unique_blocks"] == 3


def test_empty_safe(tmp_path):
    log = tmp_path / "e.log"
    log.write_text("nothing\n")
    res = az.analyze([str(log)])
    assert res["unique_blocks"] == 0 and "데이터 없음" in res["verdict"]
