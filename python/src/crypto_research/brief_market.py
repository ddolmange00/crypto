"""BTC/ETH market-map section of the Korean briefing (PLAN I38-d C90-21), read from the kernel's own dumps.

The numbers come from `crypto-runtime` read-only dumps over the lake — never a Python re-implementation of the map
(ARCHITECTURE P-4):

- `map dump --stf H4`: the card views at the last closed H4 bar at or before `at` (zones, grade, blocking) and the
  active support/resistance indexes;
- `lsm dump --stf H4`: the trend readings per TF at that close (direction, health);
- `liqmap dump`: the own liquidation map (map producer 7) at the last hour boundary at or before `at` (strongest
  long/short liquidation bins).

Each dump runs over a one-minute range that holds exactly one instant (`[t, t + 1m)`), so it emits the reading at
`t <= at` only. The dumps keep their holdout read guard (FINAL_LOCK windows are refused) and report uncollected lake
spans as an error line; this module prints such errors instead of guessing. Report only — no trading decision reads
this text.
"""

from __future__ import annotations

import json
import subprocess
import tempfile
from pathlib import Path

from crypto_contracts.num import e8_to_f64

MINUTE_US = 60_000_000
HOUR_US = 60 * MINUTE_US
H4_US = 4 * HOUR_US
#: Strongest liquidation bins listed per side (report only).
LIQ_TOP = 2

KOREAN_TREND = {"UP": "상승", "DOWN": "하락", "RANGE": "횡보", "TRANSITION": "전환"}
KOREAN_HEALTH = {"HEALTHY": "양호", "WEAKENING": "약화", "EXHAUSTED": "소진", "BROKEN": "붕괴"}
TREND_ORDER = ("H1", "H4", "D1", "W1", "MO1")


def _iso(us: int) -> str:
    import datetime as dt

    return dt.datetime.fromtimestamp(us / 1_000_000, tz=dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _run_dump(runtime: Path, args: list[str], out: Path) -> list[dict]:
    """Runs one dump command; returns its JSONL lines (the summary line included)."""
    proc = subprocess.run(
        [str(runtime), *args, "--out", str(out)], capture_output=True, text=True, encoding="utf-8", check=False
    )
    if proc.returncode != 0 and not out.exists():
        message = (proc.stderr or proc.stdout or "").strip().splitlines()
        raise RuntimeError(message[-1] if message else f"dump exit {proc.returncode}")
    return [json.loads(line) for line in out.read_text(encoding="utf-8").splitlines() if line.strip()]


def read_kernel_market(runtime: Path, lake_root: Path, symbol: str, at_us: int) -> dict:
    """The three dump readings for `symbol` at `at_us` (module doc). Errors are returned, not raised."""
    close_us = at_us - at_us % H4_US
    hour_us = at_us - at_us % HOUR_US
    common = ["--venue", "binance_um", "--symbol", symbol, "--lake-root", str(lake_root)]
    reading: dict = {"symbol": symbol, "close_us": close_us, "hour_us": hour_us}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        window = ["--from", _iso(close_us), "--to", _iso(close_us + MINUTE_US)]
        try:
            reading["map"] = _first_line(_run_dump(runtime, ["map", "dump", *common, *window, "--stf", "H4"], work / "m.jsonl"), "crypto.v3.map_dump.v1")
            reading["lsm"] = _first_line(_run_dump(runtime, ["lsm", "dump", *common, *window, "--stf", "H4"], work / "l.jsonl"), "crypto.v3.lsm_dump.close.v1")
            liq_window = ["--from", _iso(hour_us), "--to", _iso(hour_us + MINUTE_US), "--top", str(LIQ_TOP)]
            reading["liq"] = _first_line(_run_dump(runtime, ["liqmap", "dump", *common, *liq_window], work / "q.jsonl"), "crypto.v3.liqmap_dump.v1")
        except (OSError, RuntimeError, ValueError) as err:
            reading["error"] = str(err)
    return reading


def _first_line(lines: list[dict], schema: str) -> dict | None:
    return next((line for line in lines if line.get("schema") == schema), None)


def _px(e8: int | str) -> str:
    return f"{e8_to_f64(int(e8)):,.0f}"


def _zone(view: dict) -> str:
    kind = "차단" if view.get("blocking") else "비차단"
    return f"{_px(view['lo_e8'])}~{_px(view['hi_e8'])}({view.get('grade', '?')}, {kind})"


def format_trend(lsm: dict | None) -> str:
    readings = (lsm or {}).get("trend", {}).get("readings") or []
    by_tf = {r.get("tf"): r for r in readings}
    parts = []
    for tf in TREND_ORDER:
        r = by_tf.get(tf)
        if r:
            direction = KOREAN_TREND.get(r.get("direction"), r.get("direction"))
            health = KOREAN_HEALTH.get(r.get("health"), r.get("health"))
            parts.append(f"{tf} {direction}({health})")
    return " · ".join(parts) if parts else "추세 판독 없음"


def format_levels(map_line: dict | None) -> str:
    if not map_line or map_line.get("error"):
        return f"레벨 산출 불가({(map_line or {}).get('error', '덤프 없음')})"
    views = map_line.get("views") or []
    below, above = map_line.get("active_below"), map_line.get("active_above")
    support = _zone(views[below]) if isinstance(below, int) and below < len(views) else "없음"
    resistance = _zone(views[above]) if isinstance(above, int) and above < len(views) else "없음"
    return f"가까운 지지 {support} · 저항 {resistance}"


def format_liquidation(liq: dict | None) -> str:
    if not liq:
        return "청산맵 없음"
    longs = [f"{_px(b[0])}~{_px(b[1])}" for b in (liq.get("top_long") or [])[:LIQ_TOP]]
    shorts = [f"{_px(b[0])}~{_px(b[1])}" for b in (liq.get("top_short") or [])[:LIQ_TOP]]
    return f"청산 밀집 — 아래(롱 청산) {', '.join(longs) or '없음'} / 위(숏 청산) {', '.join(shorts) or '없음'}"


def build_market_lines(reading: dict) -> list[str]:
    symbol = reading["symbol"]
    if reading.get("error"):
        return [f"{symbol} 지도: 산출 불가 ({reading['error']})"]
    map_line = reading.get("map")
    if map_line and map_line.get("error"):
        return [f"{symbol} 지도: 산출 불가 ({map_line['error']})"]
    price = _px(map_line["close_e8"]) if map_line and map_line.get("close_e8") else "?"
    head = f"{symbol} {price} (H4 마감 {_iso(reading['close_us'])[:16].replace('T', ' ')} UTC 기준)"
    return [
        f"{head}: 추세 {format_trend(reading.get('lsm'))}",
        f"  {format_levels(map_line)}",
        f"  {format_liquidation(reading.get('liq'))}",
    ]
