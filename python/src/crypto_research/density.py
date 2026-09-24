"""C30-08 map density report (PLAN I23-d, STRATEGY D-32): blocking-view spacing, zone widths and a preliminary
ROOM_FAIL proxy from ``crypto-runtime map dump`` lines (5 symbols × {1H, 4H} × full history).

Per (symbol, sTF), over the closes whose line has no ``error`` and a non-null ``a_s_f64`` (A_s, price units):

- views and blocking views per close; zone width / A_s of every view with the OBS-04 bound
  ``min_w ≤ width ≤ 2·A_s + min_w`` (violations counted); gaps between adjacent blocking views in A_s units
  (``next.lo − hi``; an overlap is counted, never clipped).
- **Active-level proxy** — SB · SX at ``active_below``, RB · RF at ``active_above`` — with the §5 SC-CORE / §9 EXEC-00
  room gate at the first stage's worst price (the geometry of the FX-0918-A card table): long P = hi + peg·A_s, short
  P = lo − peg·A_s; T1 = nearest blocking view beyond the anchor in the trade direction, T1_near its near edge;
  E = lo − ε − m·A_s (long) / hi + ε + m·A_s (short), ε = eps_k·A_s; u = |P − E| + f_m·P + f_t·E; cost = f_m·P +
  f_t·T1_near + fund·P; net_room_r = (target − cost) / u; COST_FAIL ⇔ target < cost_multiple·cost; pass(r) ⇔
  net_room_r ≥ r ∧ ¬COST_FAIL for r = room_min_r WITH · NEUTRAL · AGAINST. No T1 = BLUE_SKY (needs the last leg
  height, not in the dump) — counted apart, never as pass or fail.
- **Any-view indicator**: the same gate with every blocking view of the close as the anchor (all four kinds). A card
  needs an approach to an anchor whose gate passes, so a UTC month with no passing (view, kind) at any close of either
  sTF has no card for that symbol: below ``density.min_cards`` (1 per symbol per month, 1H + 4H, D-32).

Parameters = STRATEGY §12 PARAM-00 (:class:`RoomCanon`). **Missing from the map dump, therefore left out**: ``exec.slip``
(spread_p95 · ATR_1m / ATR_5m), the tick floor of ε and of the E buffer, the approach-origin extreme band (SB · RF T1
candidate), the sweep low / high since TOUCH (E), the alignment (I25, 40%). Each omission can only raise net_room_r or
lower the cost floor (slip adds to cost and u; the floors and the sweep widen u; the extreme band only brings T1
closer), so every FAIL share here is a **lower bound** and a below-floor month is certain; a passing proxy is not a card.
"""

from __future__ import annotations

import argparse
import calendar
import json
import sys
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import numpy as np

from crypto_research.dumps import DumpError, MapLine, MapView, iter_map_dump

SYMBOLS = ("BTC", "ETH", "SOL", "XRP", "BNB")
KINDS = ("SB", "SX", "RB", "RF")
LONG_KINDS = frozenset({"SB", "RB"})
STF_HOURS = {"H1": 1, "H4": 4}
QUANTILES = (0.05, 0.25, 0.5, 0.75, 0.95)
EXAMPLE_LIMIT = 10  # unverified initial: error-line examples kept per series
_EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


@dataclass(frozen=True)
class RoomCanon:
    """STRATEGY §12 PARAM-00 values of the proxy (all ``# unverified initial`` in the canon; read here, never tuned)."""

    peg_cap: float = 0.15  # exec.peg_cap × A_s (first stage worst price)
    eps_k: float = 0.25  # lsm.eps_k × A_s (ε without its tick floor)
    emergency_m: float = 0.5  # mgmt.emergency_m × A_pin (A_pin = A_s of the close)
    fee_maker: float = 0.0002  # fees maker (app/fees.py:57-58)
    fee_taker: float = 0.0005  # fees taker
    cost_multiple: float = 3.0  # card.cost_multiple
    funding_per_8h: float = 0.0001  # cost.funding_fallback: 0.01%/8h paid (no estimate in the dump)
    min_width: float = 0.25  # map.min_width × A_s (OBS-04 width bound)
    room_min_r: tuple[tuple[str, float], ...] = (("WITH", 0.8), ("NEUTRAL", 1.0), ("AGAINST", 1.2))  # card.room_min_r
    hold_bars: tuple[tuple[str, int], ...] = (("H1", 12), ("H4", 18))  # cost.expected_hold_bars
    min_cards_per_symbol_month: int = 1  # density.min_cards (D-32, 1H + 4H)

    def funding_rate(self, stf: str) -> float:
        """fund_rate = funding_per_8h × H_exp / 8h, H_exp = expected_hold_bars × sTF hours."""
        return self.funding_per_8h * dict(self.hold_bars)[stf] * STF_HOURS[stf] / 8


@dataclass(frozen=True)
class CardProxy:
    kind: str
    price: float
    emergency: float
    t1_near: float | None
    target: float | None
    cost: float | None
    u: float
    net_room_r: float | None
    cost_fail: bool | None

    def passes(self, threshold: float) -> bool:
        return self.net_room_r is not None and self.net_room_r >= threshold and not self.cost_fail


def evaluate_card(kind: str, anchor: MapView, t1: MapView | None, a_s: float, fund_rate: float, canon: RoomCanon) -> CardProxy:
    """Room gate of one card on ``anchor`` with target view ``t1`` (module docs); ``t1`` None = BLUE_SKY."""
    lo, hi = anchor.lo_e8 / 1e8, anchor.hi_e8 / 1e8
    offset = canon.eps_k * a_s + canon.emergency_m * a_s
    if kind in LONG_KINDS:
        price, emergency = hi + canon.peg_cap * a_s, lo - offset
        t1_near = None if t1 is None else t1.lo_e8 / 1e8
        target = None if t1_near is None else t1_near - price
    else:
        price, emergency = lo - canon.peg_cap * a_s, hi + offset
        t1_near = None if t1 is None else t1.hi_e8 / 1e8
        target = None if t1_near is None else price - t1_near
    u = abs(price - emergency) + canon.fee_maker * price + canon.fee_taker * emergency
    if target is None or t1_near is None:
        return CardProxy(kind, price, emergency, None, None, None, u, None, None)
    cost = canon.fee_maker * price + canon.fee_taker * t1_near + fund_rate * price
    return CardProxy(kind, price, emergency, t1_near, target, cost, u, (target - cost) / u, target < canon.cost_multiple * cost)


def find_neighbours(blocking: Sequence[MapView]) -> tuple[list[MapView | None], list[MapView | None]]:
    """For blocking views sorted by (lo, hi): the nearest view wholly above (lo ≥ hi) and wholly below (hi ≤ lo) each."""
    above: list[MapView | None] = []
    below: list[MapView | None] = []
    for index, view in enumerate(blocking):
        above.append(next((other for other in blocking[index + 1 :] if other.lo_e8 >= view.hi_e8), None))
        below.append(next((other for other in reversed(blocking[:index]) if other.hi_e8 <= view.lo_e8), None))
    return above, below


def _month(t_us: int) -> str:
    return (_EPOCH + timedelta(microseconds=t_us)).strftime("%Y-%m")


@dataclass
class SeriesDensity:
    """Accumulators of one (symbol, sTF) series."""

    symbol: str
    stf: str
    closes: int = 0
    a_s_missing: int = 0
    errors: dict[str, int] = field(default_factory=dict)
    error_examples: list[dict[str, Any]] = field(default_factory=list)
    anomalies: dict[str, int] = field(default_factory=dict)
    views: list[int] = field(default_factory=list)
    blocking: list[int] = field(default_factory=list)
    widths: list[float] = field(default_factory=list)
    gaps: list[float] = field(default_factory=list)
    active: dict[str, dict[str, Any]] = field(default_factory=dict)
    month_closes: dict[str, int] = field(default_factory=dict)
    month_error_lines: dict[str, int] = field(default_factory=dict)
    month_pass: dict[str, set[str]] = field(default_factory=dict)
    close_any_pass: dict[str, int] = field(default_factory=dict)

    def count(self, bucket: dict[str, int], key: str) -> None:
        bucket[key] = bucket.get(key, 0) + 1


def _record_error(series: SeriesDensity, line: MapLine) -> None:
    text = (line.error or "")[:160]
    series.count(series.errors, text)
    series.count(series.month_error_lines, _month(line.t_us))
    if len(series.error_examples) < EXAMPLE_LIMIT:
        series.error_examples.append({"t_us": line.t_us, "error": text})


def _view_key(view: MapView) -> tuple[int, int]:
    return view.lo_e8, view.hi_e8


def _record_geometry(series: SeriesDensity, line: MapLine, a_s: float, blocking: Sequence[MapView], canon: RoomCanon) -> None:
    series.views.append(len(line.views))
    series.blocking.append(len(blocking))
    low_e8, high_e8 = canon.min_width * a_s * 1e8 - 2, (2.0 + canon.min_width) * a_s * 1e8 + 2  # ±2 e8: lo floor / hi ceil
    for view in line.views:
        series.widths.append((view.hi_e8 - view.lo_e8) / 1e8 / a_s)
        if not low_e8 <= view.hi_e8 - view.lo_e8 <= high_e8:
            series.count(series.anomalies, "width_outside_obs04_bound")
    for lower, upper in zip(blocking, blocking[1:]):
        if upper.lo_e8 < lower.hi_e8:
            series.count(series.anomalies, "blocking_overlap")
        else:
            series.gaps.append((upper.lo_e8 - lower.hi_e8) / 1e8 / a_s)


def _record_active(series: SeriesDensity, line: MapLine, a_s: float, blocking: list[MapView], neighbours: tuple[list, list], canon: RoomCanon) -> None:
    fund = canon.funding_rate(line.stf)
    for kinds, index in ((("SB", "SX"), line.active_below), (("RB", "RF"), line.active_above)):
        if index is None:
            continue
        anchor = line.views[index]
        pool, (above, below) = blocking, neighbours
        if not anchor.blocking:  # the contract says blocking; kept as an anomaly, T1 still searched among blocking views
            series.count(series.anomalies, "active_view_not_blocking")
            pool = sorted([*blocking, anchor], key=_view_key)
            above, below = find_neighbours(pool)
        position = next(pos for pos, view in enumerate(pool) if view is anchor)
        for kind in kinds:
            target = above[position] if kind in LONG_KINDS else below[position]
            _record_card(series.active.setdefault(kind, {}), evaluate_card(kind, anchor, target, a_s, fund, canon), canon)


def _record_card(stats: dict[str, Any], card: CardProxy, canon: RoomCanon) -> None:
    stats["n"] = stats.get("n", 0) + 1
    if card.net_room_r is None:
        stats["blue_sky"] = stats.get("blue_sky", 0) + 1
        return
    stats.setdefault("net_room_r", []).append(card.net_room_r)
    stats["cost_fail"] = stats.get("cost_fail", 0) + int(bool(card.cost_fail))
    for name, threshold in canon.room_min_r:
        stats[f"room_fail_{name}"] = stats.get(f"room_fail_{name}", 0) + int(card.net_room_r < threshold)
        stats[f"pass_{name}"] = stats.get(f"pass_{name}", 0) + int(card.passes(threshold))


def _record_any_view(series: SeriesDensity, line: MapLine, a_s: float, blocking: list[MapView], neighbours: tuple[list, list], canon: RoomCanon) -> None:
    fund, month = canon.funding_rate(line.stf), _month(line.t_us)
    cards = [
        evaluate_card(kind, view, (neighbours[0] if kind in LONG_KINDS else neighbours[1])[position], a_s, fund, canon)
        for position, view in enumerate(blocking)
        for kind in KINDS
    ]
    for name, threshold in canon.room_min_r:
        if any(card.passes(threshold) for card in cards):
            series.count(series.close_any_pass, name)
            series.month_pass.setdefault(name, set()).add(month)


def record_line(series: SeriesDensity, line: MapLine, canon: RoomCanon) -> None:
    """Adds one map dump close to ``series`` (error lines are counted, never dropped)."""
    series.closes += 1
    if line.error is not None:
        _record_error(series, line)
        return
    if line.a_s is None or not line.a_s > 0:
        series.a_s_missing += 1
        return
    a_s = line.a_s
    series.count(series.month_closes, _month(line.t_us))
    blocking = sorted((view for view in line.views if view.blocking), key=_view_key)
    neighbours = find_neighbours(blocking)
    _record_geometry(series, line, a_s, blocking, canon)
    _record_active(series, line, a_s, blocking, neighbours, canon)
    _record_any_view(series, line, a_s, blocking, neighbours, canon)


def summarize_values(values: Iterable[float]) -> dict[str, Any]:
    array = np.asarray(list(values), dtype=np.float64)
    if array.size == 0:
        return {"n": 0}
    quantiles = np.quantile(array, QUANTILES)
    return {"n": int(array.size), "min": float(array.min()), "mean": float(array.mean()), "max": float(array.max()), **{f"p{int(q * 100):02d}": float(v) for q, v in zip(QUANTILES, quantiles)}}


def _compute_share(count: int, total: int) -> float | None:
    return None if total == 0 else count / total


def summarize_series(series: SeriesDensity, canon: RoomCanon) -> dict[str, Any]:
    valid = series.closes - sum(series.errors.values()) - series.a_s_missing
    active = {}
    for kind, stats in sorted(series.active.items()):
        judged = stats["n"] - stats.get("blue_sky", 0)
        active[kind] = {
            "closes_with_anchor": stats["n"], "blue_sky": stats.get("blue_sky", 0), "judged": judged, "cost_fail_share": _compute_share(stats.get("cost_fail", 0), judged),
            **{f"room_fail_share_{name}": _compute_share(stats.get(f"room_fail_{name}", 0), judged) for name, _ in canon.room_min_r},
            **{f"pass_share_{name}": _compute_share(stats.get(f"pass_{name}", 0), judged) for name, _ in canon.room_min_r},
            "net_room_r": summarize_values(stats.get("net_room_r", [])),
        }
    return {
        "symbol": series.symbol, "stf": series.stf, "closes": series.closes, "valid_closes": valid, "error_lines": sum(series.errors.values()),
        "errors_by_text": series.errors, "error_examples": series.error_examples, "a_s_missing": series.a_s_missing, "anomalies": series.anomalies,
        "views_per_close": summarize_values(series.views), "blocking_per_close": summarize_values(series.blocking),
        "width_over_a_s": summarize_values(series.widths), "blocking_gap_over_a_s": summarize_values(series.gaps),
        "blocking_gap_zero_share": _compute_share(sum(1 for gap in series.gaps if gap == 0.0), len(series.gaps)),
        "active_level_proxy": active, "closes_with_any_passing_view": {name: series.close_any_pass.get(name, 0) for name, _ in canon.room_min_r},
    }


def _compute_expected_closes(month: str, stf: str) -> int:
    year, number = (int(part) for part in month.split("-"))
    return calendar.monthrange(year, number)[1] * 24 // STF_HOURS[stf]


def evaluate_floor(series_list: Sequence[SeriesDensity], canon: RoomCanon) -> dict[str, Any]:
    """Per symbol (1H + 4H together): months with valid closes but no passing (view, kind) per threshold = below
    density.min_cards; months whose every line is an error line (lock, NOT_READY, gap …) are listed apart as not
    evaluated, never folded into either count."""
    result: dict[str, Any] = {}
    for symbol in sorted({series.symbol for series in series_list}, key=_symbol_rank):
        mine = [series for series in series_list if series.symbol == symbol]
        months = sorted({month for series in mine for month in series.month_closes})
        coverage = {month: {series.stf: round(series.month_closes.get(month, 0) / _compute_expected_closes(month, series.stf), 4) for series in mine} for month in months}
        below = {}
        for name, _ in canon.room_min_r:
            passing = set().union(*(series.month_pass.get(name, set()) for series in mine))
            below[name] = [month for month in months if month not in passing]
        error_only = sorted({month for series in mine for month in series.month_error_lines} - set(months))
        result[symbol] = {
            "months": len(months), "stfs": sorted(series.stf for series in mine), "min_cards_per_month": canon.min_cards_per_symbol_month,
            "error_only_months": error_only,
            "below_floor_months": below, "below_floor_share": {name: (len(value) / len(months) if months else None) for name, value in below.items()},
            "month_coverage": coverage,
        }
    return result


def _symbol_rank(symbol: str) -> int:
    return SYMBOLS.index(symbol) if symbol in SYMBOLS else len(SYMBOLS)


# ---------------------------------------------------------------- command

MISSING = (
    ("exec.slip", "max(spread_p95, 0.5·ATR_1m) · 1m 결손 0.2·ATR_5m", "dump에 호가·1m/5m ATR 없음 → cost·u에서 뺌"),
    ("tick 바닥", "ε = max(tick, 0.25·A_s) · E 버퍼 max(0.5·A_pin, tick)", "dump에 tick 없음 → 바닥 생략"),
    ("접근 기원 극점", "SB·RF의 T1 후보", "봉·LSM 필요 → 후보에서 뺌"),
    ("sweep low/high since TOUCH", "E = min(I, sweep) − 버퍼", "LSM 에피소드 필요(40%) → I만 사용"),
    ("정렬", "room_min_r[정렬]", "I25(40%) → WITH·NEUTRAL·AGAINST 세 문턱 모두 보고"),
)


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return "—"
    return f"{value:.{digits}f}" if isinstance(value, float) else str(value)


def _render_geometry(report: dict[str, Any]) -> list[str]:
    lines = [
        "## 계열별 기하", "",
        "| symbol | sTF | closes(valid/err/A_s 없음) | views p50/p95 | blocking p50/p95 | width/A_s p05/p50/p95 | gap/A_s p05/p25/p50/p75/p95 | gap=0 | 이상 |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for row in report["series"]:
        views, blocks, width, gap = row["views_per_close"], row["blocking_per_close"], row["width_over_a_s"], row["blocking_gap_over_a_s"]
        lines.append(
            f"| {row['symbol']} | {row['stf']} | {row['closes']} ({row['valid_closes']}/{row['error_lines']}/{row['a_s_missing']}) | "
            f"{_fmt(views.get('p50'), 0)}/{_fmt(views.get('p95'), 0)} | {_fmt(blocks.get('p50'), 0)}/{_fmt(blocks.get('p95'), 0)} | "
            f"{'/'.join(_fmt(width.get(k), 2) for k in ('p05', 'p50', 'p95'))} | {'/'.join(_fmt(gap.get(k), 2) for k in ('p05', 'p25', 'p50', 'p75', 'p95'))} | "
            f"{_fmt(row['blocking_gap_zero_share'])} | {row['anomalies'] or '—'} |"
        )
    return lines


def _render_gate(report: dict[str, Any], names: list[str]) -> list[str]:
    lines = [
        "## 활성 레벨 여지 게이트 proxy (판정 = BLUE_SKY 제외, 비율은 하한)", "",
        f"| symbol | sTF | kind | judged / blue_sky | COST_FAIL | ROOM_FAIL {'/'.join(names)} | pass {'/'.join(names)} | net_room_r p50 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for row in report["series"]:
        for kind, stats in row["active_level_proxy"].items():
            fails = "/".join(_fmt(stats[f"room_fail_share_{name}"]) for name in names)
            passes = "/".join(_fmt(stats[f"pass_share_{name}"]) for name in names)
            lines.append(
                f"| {row['symbol']} | {row['stf']} | {kind} | {stats['judged']} / {stats['blue_sky']} | {_fmt(stats['cost_fail_share'])} | {fails} | {passes} | {_fmt(stats['net_room_r'].get('p50'))} |"
            )
    lines += ["", "| symbol | sTF | any-view 통과 close 수 " + "/".join(names) + " |", "|---|---|---|"]
    lines += [f"| {row['symbol']} | {row['stf']} | {'/'.join(str(row['closes_with_any_passing_view'][name]) for name in names)} |" for row in report["series"]]
    return lines


def render_markdown(report: dict[str, Any]) -> str:
    names = [name for name, _ in report["canon"]["room_min_r"]]
    lines = [
        "# C30-08 지도 밀도 리포트", "",
        f"- 생성 {report['generated_at']} · 입력 {len(report['inputs'])}개 · 모든 FAIL 비율 = **하한**(아래 결손 파라미터), 통과 proxy ≠ 카드", "",
        "## 파라미터(STRATEGY §12 PARAM-00)", "", f"`{json.dumps(report['canon'], ensure_ascii=False)}`", "",
        "## dump에 없어서 뺀 파라미터(값을 지어내지 않음)", "", "| 키 | 정의 | 처리 |", "|---|---|---|",
        *[f"| {key} | {rule} | {note} |" for key, rule, note in MISSING], "",
        *_render_geometry(report), "", *_render_gate(report, names), "",
        f"## density.min_cards 대조 (심볼당 월 {report['canon']['min_cards_per_symbol_month']}장, 1H+4H, any-view 지표 = 필요조건)", "",
        f"| symbol | 평가 months | 하한 미달 월 수 {'/'.join(names)} | 미달 월(NEUTRAL, 앞 12개) | 오류 줄만 있는 월(평가 불가) |", "|---|---|---|---|---|",
    ]
    for symbol, floor in report["floor"].items():
        counts = "/".join(str(len(floor["below_floor_months"][name])) for name in names)
        below = ", ".join(floor["below_floor_months"].get("NEUTRAL", [])[:12]) or "—"
        lines.append(f"| {symbol} | {floor['months']} | {counts} | {below} | {len(floor['error_only_months'])} |")
    lines += ["", "## 오류 줄(세기만 함)", "", *[f"- {row['symbol']} {row['stf']}: {row['errors_by_text'] or '없음'}" for row in report["series"]]]
    return "\n".join(lines) + "\n"


def _read_series(paths: Sequence[Path], canon: RoomCanon) -> tuple[dict[tuple[str, str], SeriesDensity], list[dict[str, Any]]]:
    series: dict[tuple[str, str], SeriesDensity] = {}
    summaries: list[dict[str, Any]] = []
    for path in paths:
        for item in iter_map_dump(path):
            if not isinstance(item, MapLine):
                summaries.append({"file": path.name, **item})
                continue
            if item.stf not in STF_HOURS:
                raise DumpError(f"{path}: stf {item.stf} is not H1 or H4")
            record_line(series.setdefault((item.symbol, item.stf), SeriesDensity(item.symbol, item.stf)), item, canon)
    return series, summaries


def main(argv: Sequence[str] | None = None) -> int:
    """``python -m crypto_research.density --map <map dump> … --out R.md [--json R.json]``: exit 0 report · 2 input error."""
    parser = argparse.ArgumentParser(prog="python -m crypto_research.density", description=(__doc__ or "").split("\n", 1)[0])
    parser.add_argument("--map", type=Path, nargs="+", required=True, help="crypto-runtime map dump JSONL files (H1 and H4, any symbols)")
    parser.add_argument("--out", type=Path, required=True, help="markdown report")
    parser.add_argument("--json", type=Path, help="optional JSON report")
    args = parser.parse_args(argv)
    canon = RoomCanon()
    try:
        series, summaries = _read_series(args.map, canon)
    except (DumpError, OSError) as error:
        sys.stderr.write(f"density: {error}\n")
        return 2
    ordered = [series[key] for key in sorted(series, key=lambda key: (_symbol_rank(key[0]), key[1]))]
    report = {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "inputs": [path.as_posix() for path in args.map], "canon": asdict(canon),
        "series": [summarize_series(item, canon) for item in ordered], "floor": evaluate_floor(ordered, canon), "dump_summaries": summaries,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render_markdown(report), encoding="utf-8", newline="\n")
    if args.json is not None:
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    for row in report["series"]:
        gap = row["blocking_gap_over_a_s"]
        print(f"density symbol={row['symbol']} stf={row['stf']} closes={row['closes']} valid={row['valid_closes']} error_lines={row['error_lines']} gap_p50={_fmt(gap.get('p50'))} gap_zero_share={_fmt(row['blocking_gap_zero_share'])}")
    for symbol, floor in report["floor"].items():
        below = " ".join(f"below_floor_{name}={len(months)}" for name, months in floor["below_floor_months"].items())
        print(f"density_floor symbol={symbol} months={floor['months']} error_only_months={len(floor['error_only_months'])} {below}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
