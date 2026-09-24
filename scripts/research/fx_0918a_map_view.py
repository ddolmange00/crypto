#!/usr/bin/env python3
"""C30-09 FX-0918-A 03:00 지도 뷰 재현 보고 (PLAN I23-d, STRATEGY TEST-03 T100 · 게이트 아님).

``crypto-runtime map dump --members`` 의 BTC 1H 줄(T = 2026-09-18T03:00Z)을 설계 원문
``docs/research/2026-09-23-scenario-first-v3/06_scenario_engine_v3_1.md`` §I-1a 의 03:00 뷰 목록(A_1H 366.3, §B 규칙,
**VP·W1 피벗 제외**)과 대조한다: 뷰 경계(설계는 0.1 반올림 → 허용 0.05)·폭/A·등급·구성 멤버, 그리고 같은 절 카드 결정표의
03:00 행(Zlow RB · Ztop RB · Ztop RF)의 기하(P · E · T1_near · target — slip 무관 항)를 :mod:`crypto_research.density`
게이트로 다시 계산한다. 커널 지도는 VP HVN·W1 피벗을 포함하므로 그 차이는 "설계 조건 밖"으로 따로 적는다.

실행(``python/.venv``): ``python/.venv/Scripts/python.exe scripts/research/fx_0918a_map_view.py --map <btc_h1_members.jsonl> --out <report.md>``
exit 0 = 보고 작성 · 1 = T 줄 없음/오류 줄 · 2 = 입력 오류.
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from crypto_research.density import RoomCanon, evaluate_card, find_neighbours
from crypto_research.dumps import DumpError, MapLine, MapMember, MapView, iter_map_dump

DESIGN_DOC = "docs/research/2026-09-23-scenario-first-v3/06_scenario_engine_v3_1.md §I-1a (lines 918-931, 950-957)"
DECISION_AT = datetime(2026, 9, 18, 3, 0, tzinfo=timezone.utc)
DESIGN_A_S = 366.3
DESIGN_CLOSE = 77349.0
TOLERANCE_E8 = 5_000_000  # 0.05: the design prints prices rounded to 0.1 (compared on the e8 grid, no float edge)
TF = {"1H": "H1", "4H": "H4", "D1": "D1", "W1": "W1", "MO1": "MO1"}
LABELS = {  # design label → (dump source, kind, tf or None = the design tf)
    "PH": ("SWING_PIVOT", "HIGH", None), "PL": ("SWING_PIVOT", "LOW", None),
    "PDH": ("PERIOD_HIGH", "HIGH", "D1"), "PWH": ("PERIOD_HIGH", "HIGH", "W1"), "PWC": ("PERIOD_CLOSE", "CENTER", "W1"),
    "PMH": ("PERIOD_HIGH", "HIGH", "MO1"), "PMC": ("PERIOD_CLOSE", "CENTER", "MO1"),
}
# (name, lo, hi, width/A, grade, members (tf, label, price | "lo~hi" range)) — transcribed from the design table.
DESIGN_VIEWS: tuple[tuple[str, float, float, float, str, tuple[tuple[str, str, str], ...]], ...] = (
    ("Zlow", 76566.0, 77149.8, 1.59, "MAJOR", (("4H", "PL", "76649"), ("4H", "PL", "76853.1"), ("4H", "PL", "76947.2"), ("1H", "PL", "76667.3"), ("1H", "PH", "76749.1"), ("W1", "PWC", "76805.0"), ("D1", "PDH", "77149.8"), ("1H", "PH", "77149.8"))),
    ("Ztop", 77149.8, 77783.2, 1.73, "MAJOR", (("1H", "PH", "77321.0"), ("1H", "PH", "77323.6"), ("1H", "PH", "77427.4"), ("1H", "PH", "77477.4"), ("1H", "PL", "77441.6"), ("4H", "PL", "77600.0"), ("4H", "PL", "77600.1"))),
    ("T78315", 78131.8, 78314.9, 0.50, "MINOR", (("4H", "PH", "78314.9"),)),
    ("V78458", 78458.0, 78801.2, 0.94, "MAJOR", (("MO1", "PMC", "78549.6"), ("4H", "PL", "78618.1"))),
    ("V79045", 79045.4, 79570.9, 1.43, "MAJOR", (("4H", "PH", "79228.5~79570.9"), ("D1", "PH", "79455.0"))),
    ("V79571", 79570.9, 79859.8, 0.79, "MAJOR", (("4H", "PH", "79570.9~79859.8"),)),
    ("V79984", 79983.9, 80167.0, 0.50, "MINOR", (("4H", "PH", "80167.0"),)),
    ("Z3", 80227.7, 80536.1, 0.84, "MAJOR", (("W1", "PWH", "80410.8"), ("4H", "PH", "80536.1"))),
    ("V81087", 81087.4, 81270.5, 0.50, "MINOR", (("4H", "PH", "81270.5"),)),
    ("V81317", 81316.9, 81500.0, 0.50, "MAJOR", (("4H", "PH", "81500.0"), ("D1", "PH", "81500.0"), ("MO1", "PMH", "81500.0"))),
)
DESIGN_TAU_EXCLUDED = (("1H", "PH", "77291.2", 4), ("1H", "PL", "77129.0", 5), ("1H", "PL", "77025.1", 5), ("1H", "PL", "76837.8", 5))
# card decision rows of the 03:00 map: (anchor view, kind, P, E, T1_near, target, design net_room_r incl. slip 15.3)
DESIGN_CARDS = (("Zlow", "RB", None, None, 77149.8, None, None), ("Ztop", "RB", 77838.1, 76875.1, 78131.8, 293.7, 0.205), ("Ztop", "RF", 77094.9, 78057.9, 77149.8, -54.9, -0.131))


def _price(value_e8: int) -> float:
    return value_e8 / 1e8


def _e8(price: float) -> int:
    """e8 of a design price printed with at most 2 decimals (exact after rounding)."""
    return round(price * 100) * 1_000_000


def read_line_at(paths: Sequence[Path], at_us: int) -> MapLine | None:
    for path in paths:
        for item in iter_map_dump(path):
            if isinstance(item, MapLine) and item.symbol == "BTC" and item.stf == "H1" and item.t_us == at_us:
                return item
    return None


def evaluate_view_match(design: tuple, views: Sequence[MapView]) -> tuple[str, MapView | None]:
    name, lo, hi, _, grade, _ = design
    overlapping = [view for view in views if _price(view.lo_e8) <= hi and _price(view.hi_e8) >= lo]
    if not overlapping:
        return "MISSING", None
    best = max(overlapping, key=lambda view: min(hi, _price(view.hi_e8)) - max(lo, _price(view.lo_e8)))
    exact = abs(best.lo_e8 - _e8(lo)) <= TOLERANCE_E8 and abs(best.hi_e8 - _e8(hi)) <= TOLERANCE_E8
    return ("MATCH" if exact and best.grade == grade else "SHIFTED"), best


def _find_member_hits(entry: tuple[str, str, str], members: Sequence[MapMember]) -> list[MapMember]:
    tf, label, price = entry
    source, kind, fixed_tf = LABELS[label]
    wanted_tf = fixed_tf or TF[tf]
    low, high = (_e8(float(part)) for part in price.split("~")) if "~" in price else (_e8(float(price)),) * 2
    return [
        member for member in members
        if member.source == source and member.kind == kind and member.tf == wanted_tf and low - TOLERANCE_E8 <= member.anchor_e8 <= high + TOLERANCE_E8
    ]


def compare_members(design: tuple, view: MapView | None, members: Sequence[MapMember]) -> dict[str, Any]:
    found, missing = [], []
    for entry in design[5]:
        (found if _find_member_hits(entry, members) else missing).append(" ".join(entry))
    if view is None:
        return {"found": found, "missing": missing, "extra": []}
    lo, hi = _price(view.lo_e8), _price(view.hi_e8)
    designed = {id(member) for entry in design[5] for member in _find_member_hits(entry, members)}
    extra = [
        f"{member.tf} {member.source} {member.kind} {_price(member.anchor_e8):.2f}" + (" (설계 조건 밖: VP·W1 피벗 제외)" if member.source in ("VOLUME_HVN", "VOLUME_POC") or (member.source == "SWING_PIVOT" and member.tf == "W1") else "")
        for member in members if lo <= _price(member.anchor_e8) <= hi and id(member) not in designed
    ]
    return {"found": found, "missing": missing, "extra": extra}


def compute_card_rows(line: MapLine, matched: dict[str, MapView | None], canon: RoomCanon) -> list[dict[str, Any]]:
    blocking = sorted((view for view in line.views if view.blocking), key=lambda view: (view.lo_e8, view.hi_e8))
    above, below = find_neighbours(blocking)
    rows = []
    for name, kind, price, emergency, t1_near, target, net in DESIGN_CARDS:
        anchor = matched.get(name)
        position = next((index for index, view in enumerate(blocking) if view is anchor), None)
        design = {"P": price, "E": emergency, "T1_near": t1_near, "target": target, "net_room_r(slip 15.3 포함)": net}
        if anchor is None or position is None or line.a_s is None:
            rows.append({"card": f"{name} {kind}", "design": design, "kernel": "anchor view missing or not blocking"})
            continue
        card = evaluate_card(kind, anchor, (above if kind == "RB" else below)[position], line.a_s, canon.funding_rate("H1"), canon)
        rows.append({"card": f"{name} {kind}", "design": design, "kernel": {"P": card.price, "E": card.emergency, "T1_near": card.t1_near, "target": card.target, "net_room_r(slip 제외 → 실제보다 큼)": card.net_room_r}})
    return rows


def _fmt(value: Any) -> str:
    return "—" if value is None else f"{value:,.2f}" if isinstance(value, float) else str(value)


def render_report(line: MapLine, rows: list[dict[str, Any]], cards: list[dict[str, Any]], extras: list[str], counts: dict[str, int]) -> str:
    lines = [
        "# C30-09 FX-0918-A 03:00 지도 뷰 재현 보고 (게이트 아님)", "",
        f"- 설계 원문: `{DESIGN_DOC}` — 조건: A_1H {DESIGN_A_S}, VP·W1 피벗 제외, 종가 {DESIGN_CLOSE:,.1f}",
        f"- 커널 줄: t = {DECISION_AT:%Y-%m-%dT%H:%MZ} · close {_fmt(None if line.close_e8 is None else _price(line.close_e8))} · A_s {_fmt(line.a_s)} (Δ {_fmt(None if line.a_s is None else line.a_s - DESIGN_A_S)}) · views {len(line.views)} · active_below {line.active_below} · active_above {line.active_above}",
        f"- 요약: {counts}", "", "| 설계 뷰 | 설계 [lo, hi] · 폭/A · 등급 | 커널 뷰 [lo, hi] · 폭/A · 등급 · blocking | 판정 | 멤버 찾음 / 없음 | 커널 추가 멤버 |", "|---|---|---|---|---|---|",
    ]
    for row in rows:
        lines.append(f"| {row['name']} | {row['design']} | {row['kernel']} | **{row['verdict']}** | {'; '.join(row['members']['found']) or '—'} / {'; '.join(row['members']['missing']) or '—'} | {'; '.join(row['members']['extra']) or '—'} |")
    lines += ["", f"- 설계에서 τ로 제외한 멤버: {', '.join(' '.join(map(str, item)) for item in DESIGN_TAU_EXCLUDED)}", "", "## 설계 범위 [76,566, 81,500] 안의 커널 추가 뷰", "", *([f"- {item}" for item in extras] or ["- 없음"]), "",
              "## 카드 결정표 03:00 행 기하 재계산 (slip·tick·스윕 제외 = density proxy와 같은 식)", "", "| 카드 | 설계 | 커널 |", "|---|---|---|"]
    lines += [f"| {row['card']} | {row['design']} | {row['kernel']} |" for row in cards]
    return "\n".join(lines) + "\n"


def build_rows(line: MapLine) -> tuple[list[dict[str, Any]], dict[str, MapView | None], list[str], dict[str, int]]:
    rows, matched, counts, used = [], {}, {"MATCH": 0, "SHIFTED": 0, "MISSING": 0}, set()
    for design in DESIGN_VIEWS:
        verdict, view = evaluate_view_match(design, line.views)
        counts[verdict] += 1
        matched[design[0]] = view
        used.add(id(view))
        kernel = "—" if view is None else f"[{_price(view.lo_e8):,.2f}, {_price(view.hi_e8):,.2f}] · {(_price(view.hi_e8) - _price(view.lo_e8)) / line.a_s if line.a_s else float('nan'):.2f} · {view.grade} · {view.blocking}"
        rows.append({"name": design[0], "design": f"[{design[1]:,.1f}, {design[2]:,.1f}] · {design[3]} · {design[4]}", "kernel": kernel, "verdict": verdict, "members": compare_members(design, view, line.members or ())})
    extras = [
        f"[{_price(view.lo_e8):,.2f}, {_price(view.hi_e8):,.2f}] {view.grade} blocking={view.blocking}"
        for view in line.views if id(view) not in used and _price(view.hi_e8) >= DESIGN_VIEWS[0][1] and _price(view.lo_e8) <= DESIGN_VIEWS[-1][2]
    ]
    counts["EXTRA"] = len(extras)
    return rows, matched, extras, counts


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--map", type=Path, nargs="+", required=True, help="BTC H1 crypto-runtime map dump --members JSONL covering 2026-09-18T03:00Z")
    parser.add_argument("--out", type=Path, required=True, help="markdown report")
    args = parser.parse_args(argv)
    at_us = int((DECISION_AT - datetime(1970, 1, 1, tzinfo=timezone.utc)).total_seconds()) * 1_000_000
    try:
        line = read_line_at(args.map, at_us)
    except (DumpError, OSError) as error:
        sys.stderr.write(f"fx_0918a: {error}\n")
        return 2
    if line is None or line.error is not None or line.members is None:
        sys.stderr.write(f"fx_0918a: BTC H1 line at {DECISION_AT:%Y-%m-%dT%H:%MZ}: {'absent' if line is None else line.error or 'no members (--members missing)'}\n")
        return 1
    rows, matched, extras, counts = build_rows(line)
    cards = compute_card_rows(line, matched, RoomCanon())
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(render_report(line, rows, cards, extras, counts), encoding="utf-8", newline="\n")
    print(f"fx_0918a views design={len(DESIGN_VIEWS)} match={counts['MATCH']} shifted={counts['SHIFTED']} missing={counts['MISSING']} extra={counts['EXTRA']} a_s={line.a_s} design_a_s={DESIGN_A_S} out={args.out.as_posix()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
