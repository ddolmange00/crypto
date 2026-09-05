#!/usr/bin/env python3
"""04 가 낸 그룹 점수가 실현 R 을 예측하는가 — 점수 캘리브레이션 측정기 (read-only).

감사(2026-09-05)가 짚은 공백: 무기들은 매 스캔마다 그룹 점수(``first_group_scores_json``)를
남기고 시나리오를 만들지만, **그 점수가 결과와 어떤 관계인지 재는 루프가 없었다.** 이 스크립트가
그 한 가지만 한다 — 점수와 실현 R 을 짝지어 **순위상관·분위표·적중률**을 낸다. 아무 다이얼도
바꾸지 않고, 어떤 스토어에도 쓰지 않는다(전부 ``mode=ro``).

읽는 원장:

===============================  ==========================================================
``scan_dispositions.sqlite3``    ``scan_dispositions`` — ``first_scenario_id`` ·
                                 ``first_group_scores_json`` · ``first_available_at``(지식시각)
``learning.sqlite3``             ``exit_reviews`` — ``position_id`` · ``realized_net_r`` ·
                                 ``visible_at``(지식시각)
===============================  ==========================================================

**조인**: ``exit_reviews.position_id`` 는 ``"<scenario_id>:<leg>:<symbol>:<side>"`` 꼴이라
첫 ``:`` 앞이 곧 시나리오 id 다(= ``position_id.startswith(first_scenario_id + ":")``와 동치,
시나리오 id 에 ``:`` 가 없는 한). 매칭 안 된 청산은 버리지 않고 ``unmatched_exits`` 로 센다.

**PIT(무미래참조) 규약 — 이 스크립트의 핵심 계약**:

1. 결과는 **알려진 것만** 쓴다: ``visible_at IS NOT NULL AND visible_at <= --as-of``.
   운영 코드(``learn/exit_review.recent_payloads``)가 쓰는 것과 **글자 그대로 같은 조건**이며,
   ``closed_at``/``reviewed_at`` 은 이벤트 시각이라 소급 스탬프를 물려받을 수 있어 쓰지 않는다.
2. 점수도 그 시점에 알려진 것만 쓴다: ``first_available_at <= --as-of``.
3. **결과가 점수보다 먼저 알려진 짝은 버린다**(``pairs_dropped_outcome_precedes_score``).
   이론상 시나리오→포지션이라 생기지 않지만, 생기면 그것은 조인 오염이지 예측력이 아니다.

사용:

    python3 scripts/analysis/score_calibration.py                       # 지금까지 알려진 전부
    python3 scripts/analysis/score_calibration.py --as-of 2026-09-01T00:00:00+00:00
    python3 scripts/analysis/score_calibration.py --format text
    python3 scripts/analysis/score_calibration.py --json out.json
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Optional, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATA_DIR = PROJECT_ROOT / "data" / "auto_trade_runtime"

# 읽기 전용 커넥션·실패 표기·수치 위생은 일일 리포트가 이미 소유한 계약이다 — 복제하지 않고 쓴다
# (``_query`` 가 내부에서 ``_ro``(``file:...?mode=ro``)로 열고 부재/오류를 사유 문자열로 되돌린다;
# ``_section`` = available/reason 골격, ``_numbers``/``_ratio`` = NaN·div0 위생).
_ANALYSIS_DIR = str(Path(__file__).resolve().parent)
if _ANALYSIS_DIR not in sys.path:
    sys.path.insert(0, _ANALYSIS_DIR)
from daily_self_review import (  # noqa: E402
    _loads,
    _numbers,
    _query,
    _ratio,
    _section,
)

#: 순위상관이 표본잡음과 구별되기 시작하는 최소 짝 수. **미검증 prior** — 연구합의값이 아니라
#: "이 밑에서는 상관계수를 인용하지 말라"는 표기 임계다(n=30 에서 |rho|의 표준오차 ~ 1/sqrt(29)
#: ~ 0.19 라 0.2 미만 신호는 어차피 못 읽는다). 표본이 쌓이면 실측으로 재정한다.
MIN_PAIRED_FOR_CORRELATION = 30

#: 분위표 최대 구간 수 + 한 구간의 최소 표본. ``bins = min(5, n // 5)``.
MAX_BINS = 5
MIN_PER_BIN = 5


# ── 순위상관 (tie-averaged ranks · 외부 의존 0) ──────────────────────────────────────


def average_ranks(values: Sequence[float]) -> list[float]:
    """동점은 평균 순위로 — 동점을 임의 순서로 깨면 상관이 표본 정렬에 의존하게 된다."""
    order = sorted(range(len(values)), key=lambda index: values[index])
    ranks = [0.0] * len(values)
    start = 0
    while start < len(order):
        stop = start
        while (
            stop + 1 < len(order)
            and values[order[stop + 1]] == values[order[start]]
        ):
            stop += 1
        shared = (start + stop) / 2.0 + 1.0
        for position in range(start, stop + 1):
            ranks[order[position]] = shared
        start = stop + 1
    return ranks


def spearman(xs: Sequence[float], ys: Sequence[float]) -> Optional[float]:
    """순위 위의 Pearson = 동점 보정된 Spearman ρ. 정의 불가면 ``None``(0 으로 위장 금지).

    한쪽이 상수면(모든 점수가 같음) 분모가 0 이라 상관은 **미정의**이지 0 이 아니다.
    """
    if len(xs) != len(ys):
        raise ValueError("paired series must have the same length")
    count = len(xs)
    if count < 2:
        return None
    rank_x, rank_y = average_ranks(xs), average_ranks(ys)
    mean_x, mean_y = sum(rank_x) / count, sum(rank_y) / count
    covariance = sum((a - mean_x) * (b - mean_y) for a, b in zip(rank_x, rank_y))
    var_x = sum((a - mean_x) ** 2 for a in rank_x)
    var_y = sum((b - mean_y) ** 2 for b in rank_y)
    if var_x <= 0.0 or var_y <= 0.0:
        return None
    return round(covariance / math.sqrt(var_x * var_y), 6)


def quantile_table(pairs: Sequence[tuple[float, float]]) -> dict:
    """점수 오름차순 분위 구간별 평균 실현 R · 적중률(net_r > 0).

    구간 수 = ``min(MAX_BINS, n // MIN_PER_BIN)``. 2 구간도 못 만들면 표 대신 사유를 남긴다
    (구간 1개짜리 '분위표'는 전체 평균을 분위로 위장하는 것이다).
    """
    count = len(pairs)
    bins = min(MAX_BINS, count // MIN_PER_BIN)
    if bins < 2:
        return {
            "available": False,
            "reason": (
                f"분위표에 필요한 표본 부족 — n={count}, 구간당 최소 {MIN_PER_BIN}건 x 2구간"
            ),
            "bins": [],
        }
    ordered = sorted(pairs, key=lambda item: item[0])
    rows = []
    for index in range(bins):
        start = index * count // bins
        stop = (index + 1) * count // bins
        chunk = ordered[start:stop]
        outcomes = [outcome for _, outcome in chunk]
        wins = [value for value in outcomes if value > 0.0]
        rows.append({
            "bin": index + 1,
            "n": len(chunk),
            "score_min": round(chunk[0][0], 6),
            "score_max": round(chunk[-1][0], 6),
            "mean_net_r": round(sum(outcomes) / len(outcomes), 6),
            "hit_rate": _ratio(len(wins), len(outcomes)),
        })
    return {"available": True, "reason": None, "bins": rows}


def _series(pairs: Sequence[tuple[float, float]], *, min_paired: int) -> dict:
    """한 코호트(그룹 전체 또는 그룹×전략)의 측정 결과."""
    scores = [score for score, _ in pairs]
    outcomes = [outcome for _, outcome in pairs]
    wins = [value for value in outcomes if value > 0.0]
    rho = spearman(scores, outcomes)
    return {
        "n": len(pairs),
        "spearman": rho,
        "spearman_reason": (
            None if rho is not None else "상관 미정의 — 짝 2건 미만이거나 한쪽 계열이 상수"
        ),
        "mean_net_r": round(sum(outcomes) / len(outcomes), 6) if outcomes else None,
        "hit_rate": _ratio(len(wins), len(outcomes)),
        "score_min": round(min(scores), 6) if scores else None,
        "score_max": round(max(scores), 6) if scores else None,
        "sample_insufficient": len(pairs) < min_paired,
        "quantiles": quantile_table(pairs),
    }


# ── 원장 읽기 ───────────────────────────────────────────────────────────────────────


def load_scores(scan_db: Path, as_of: datetime) -> dict:
    """``--as-of`` 시점에 **이미 알려져 있던** 시나리오별 그룹 점수."""

    def run(connection: sqlite3.Connection) -> dict:
        out = _section("시나리오(행)")
        rows = connection.execute(
            "SELECT strategy_id, symbol, side, style, regime, first_scenario_id, "
            "first_group_scores_json, first_available_at FROM scan_dispositions "
            "WHERE first_scenario_id IS NOT NULL AND first_group_scores_json IS NOT NULL "
            "AND first_available_at <= ?",
            (as_of.timestamp(),),
        ).fetchall()
        not_yet_known = connection.execute(
            "SELECT COUNT(*) FROM scan_dispositions "
            "WHERE first_scenario_id IS NOT NULL AND first_group_scores_json IS NOT NULL "
            "AND first_available_at > ?",
            (as_of.timestamp(),),
        ).fetchone()[0]
        scores: dict[str, dict] = {}
        unreadable = 0
        empty_scores = 0
        for row in rows:
            parsed = _loads(row["first_group_scores_json"])
            if parsed is None:
                unreadable += 1
                continue
            groups: dict[str, float] = {}
            for key, value in parsed.items():
                # 유한 수치만 (None·bool·NaN·inf 는 점수가 아니다 — 0 으로 채우지 않고 뺀다).
                usable = _numbers([value])
                if usable:
                    groups[str(key)] = usable[0]
            if not groups:
                empty_scores += 1
                continue
            # 같은 시나리오 id 의 중복 행(재시작 등)은 **먼저 알려진 것**을 남긴다 — 나중 행을
            # 취하면 같은 결과에 더 늦은(=더 많이 아는) 점수를 붙이게 된다.
            existing = scores.get(str(row["first_scenario_id"]))
            if existing is not None and existing["available_at"] <= row["first_available_at"]:
                continue
            scores[str(row["first_scenario_id"])] = {
                "strategy_id": str(row["strategy_id"]),
                "symbol": str(row["symbol"]),
                "side": str(row["side"]),
                "style": str(row["style"]),
                "regime": str(row["regime"]),
                "available_at": float(row["first_available_at"]),
                "groups": groups,
            }
        out.update({
            "available": True,
            "reason": None if rows else "이 컷에 점수 남긴 시나리오 없음",
            "rows": len(rows),
            "scenarios": len(scores),
            "unreadable_scores": unreadable,
            "empty_scores": empty_scores,
            "excluded_not_yet_known": int(not_yet_known),
            "scores": scores,
        })
        return out

    return _query(scan_db, "스캔 처분 원장", run)


def load_outcomes(learning_db: Path, as_of: datetime) -> dict:
    """``--as-of`` 시점에 **이미 보이던** 청산 결과만 (PIT 규약 1)."""

    def run(connection: sqlite3.Connection) -> dict:
        out = _section("청산(행)")
        cut = as_of.astimezone(timezone.utc).isoformat()
        rows = connection.execute(
            "SELECT position_id, realized_net_r, visible_at FROM exit_reviews "
            "WHERE visible_at IS NOT NULL AND visible_at <= ?",
            (cut,),
        ).fetchall()
        hidden = connection.execute(
            "SELECT COUNT(*) FROM exit_reviews "
            "WHERE visible_at IS NULL OR visible_at > ?",
            (cut,),
        ).fetchone()[0]
        outcomes = []
        unscored = 0
        for row in rows:
            value = _numbers([row["realized_net_r"]])
            if not value:
                unscored += 1
                continue
            try:
                visible_at = datetime.fromisoformat(str(row["visible_at"]))
            except ValueError:
                unscored += 1
                continue
            if visible_at.tzinfo is None:
                visible_at = visible_at.replace(tzinfo=timezone.utc)
            outcomes.append({
                "position_id": str(row["position_id"]),
                "net_r": value[0],
                "visible_at": visible_at.timestamp(),
            })
        out.update({
            "available": True,
            "reason": None if rows else "이 컷에 보이는 청산 없음",
            "rows": len(rows),
            "scored": len(outcomes),
            "unscored": unscored,
            "excluded_not_yet_visible": int(hidden),
            "outcomes": outcomes,
        })
        return out

    return _query(learning_db, "청산 복기 원장", run)


# ── 짝짓기 + 집계 ───────────────────────────────────────────────────────────────────


def pair_scores_with_outcomes(scores: Mapping[str, dict], outcomes: Sequence[Mapping]) -> dict:
    """점수 ↔ 결과 짝짓기. 버리는 행은 전부 사유별로 센다(조용한 누락 0)."""
    paired: list[dict] = []
    unmatched = 0
    dropped_precedes = 0
    matched_scenarios: set[str] = set()
    for outcome in outcomes:
        scenario_id = str(outcome["position_id"]).split(":", 1)[0]
        score = scores.get(scenario_id)
        if score is None:
            unmatched += 1
            continue
        if outcome["visible_at"] < score["available_at"]:
            # PIT 규약 3 — 결과가 점수보다 먼저 알려졌으면 예측 관계가 아니다.
            dropped_precedes += 1
            continue
        matched_scenarios.add(scenario_id)
        paired.append({
            "scenario_id": scenario_id,
            "position_id": outcome["position_id"],
            "strategy_id": score["strategy_id"],
            "net_r": outcome["net_r"],
            "groups": score["groups"],
        })
    return {
        "paired": paired,
        "unmatched_exits": unmatched,
        "pairs_dropped_outcome_precedes_score": dropped_precedes,
        "scenarios_paired": len(matched_scenarios),
        "scenarios_unpaired": len(scores) - len(matched_scenarios),
    }


def measure(paired: Sequence[Mapping], *, min_paired: int) -> list[dict]:
    """그룹 점수 키별 측정 + 그 안의 전략별 분해."""
    by_group: dict[str, list[tuple[float, float]]] = {}
    by_group_strategy: dict[str, dict[str, list[tuple[float, float]]]] = {}
    for item in paired:
        for group, score in item["groups"].items():
            pair = (float(score), float(item["net_r"]))
            by_group.setdefault(group, []).append(pair)
            by_group_strategy.setdefault(group, {}).setdefault(
                item["strategy_id"], []
            ).append(pair)
    rendered = []
    for group in sorted(by_group):
        entry = {"group": group}
        entry.update(_series(by_group[group], min_paired=min_paired))
        entry["by_strategy"] = [
            dict({"strategy_id": strategy}, **_series(pairs, min_paired=min_paired))
            for strategy, pairs in sorted(
                by_group_strategy[group].items(),
                key=lambda kv: (-len(kv[1]), kv[0]),
            )
        ]
        rendered.append(entry)
    rendered.sort(key=lambda item: (-item["n"], item["group"]))
    return rendered


def build_report(
    *,
    as_of: datetime,
    data_dir: Path = DEFAULT_DATA_DIR,
    min_paired: int = MIN_PAIRED_FOR_CORRELATION,
    generated_at: Optional[datetime] = None,
) -> dict:
    """점수 캘리브레이션 리포트(기계용 JSON). 순수 읽기 — 어떤 파일도 쓰지 않는다."""
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must be timezone-aware")
    base = Path(data_dir)
    scores = load_scores(base / "scan_dispositions.sqlite3", as_of)
    outcomes = load_outcomes(base / "learning.sqlite3", as_of)
    moment = generated_at or datetime.now(timezone.utc)

    report: dict[str, Any] = {
        "schema": "score_calibration.v1",
        "as_of": as_of.astimezone(timezone.utc).isoformat(),
        "generated_at": moment.astimezone(timezone.utc).isoformat(),
        "data_dir": str(base),
        "min_paired_for_correlation": min_paired,
        "pit_contract": (
            "결과는 visible_at <= as_of 인 것만, 점수는 first_available_at <= as_of 인 것만, "
            "그리고 결과가 점수보다 먼저 알려진 짝은 제외한다."
        ),
        "sources": {
            "scores": {
                key: value for key, value in scores.items() if key != "scores"
            },
            "outcomes": {
                key: value for key, value in outcomes.items() if key != "outcomes"
            },
        },
    }
    if not scores.get("available") or not outcomes.get("available"):
        report["population"] = {
            "available": False,
            "reason": "원장 하나 이상을 읽지 못했다 — 위 sources 의 사유 참조",
        }
        report["by_group"] = []
        report["unavailable_sections"] = ["population"]
        return report

    joined = pair_scores_with_outcomes(scores["scores"], outcomes["outcomes"])
    paired = joined["paired"]
    report["population"] = {
        "available": True,
        "reason": None if paired else "짝지어진 표본 0건 — 아래 사유 카운트 참조",
        "unit": "짝(시나리오 점수 x 청산 결과)",
        "paired": len(paired),
        "scenarios_with_scores": scores["scenarios"],
        "scenarios_paired": joined["scenarios_paired"],
        # 짝지어진 부분집합을 모집단으로 읽지 않도록 **짝 못 지은 쪽도 같이** 낸다.
        "scenarios_unpaired": joined["scenarios_unpaired"],
        "unmatched_exits": joined["unmatched_exits"],
        "pairs_dropped_outcome_precedes_score": joined["pairs_dropped_outcome_precedes_score"],
        "outcomes_excluded_not_yet_visible": outcomes["excluded_not_yet_visible"],
        "scores_excluded_not_yet_known": scores["excluded_not_yet_known"],
        "note": (
            "unpaired = 아직 안 열렸거나·진입 안 했거나·아직 청산 전인 시나리오다. "
            "짝지어진 것만 보고 '점수 낸 시나리오의 성적'이라 읽으면 생존편향이다."
        ),
    }
    report["by_group"] = measure(paired, min_paired=min_paired)
    report["sample_insufficient"] = len(paired) < min_paired
    report["unavailable_sections"] = [
        name
        for name, value in report.items()
        if isinstance(value, dict) and value.get("available") is False
    ]
    return report


# ── 한국어 요약 ─────────────────────────────────────────────────────────────────────


def _num(value: Any, digits: int = 3) -> str:
    if value is None:
        return "미확인"
    try:
        return f"{float(value):.{digits}f}"
    except (TypeError, ValueError):
        return "미확인"


def render_korean(report: Mapping[str, Any]) -> str:
    lines = [
        f"🎚 점수 캘리브레이션 (as-of {report.get('as_of')})",
    ]
    population = report.get("population") or {}
    if not population.get("available"):
        lines.append(f"모집단 미확인: {population.get('reason')}")
        sources = report.get("sources") or {}
        for name, section in sources.items():
            if not section.get("available"):
                lines.append(f"- {name}: {section.get('reason')}")
        return "\n".join(lines)

    lines.append(
        f"짝 {population.get('paired')}건 "
        f"(점수 시나리오 {population.get('scenarios_with_scores')} 중 "
        f"{population.get('scenarios_paired')} 짝지음 · 미짝 "
        f"{population.get('scenarios_unpaired')})"
    )
    lines.append(
        f"제외 — 아직 안 보이는 청산 {population.get('outcomes_excluded_not_yet_visible')} · "
        f"미매칭 청산 {population.get('unmatched_exits')} · "
        f"결과가 점수보다 먼저 {population.get('pairs_dropped_outcome_precedes_score')}"
    )
    if report.get("sample_insufficient"):
        lines.append(
            f"[표본 부족] 짝 < {report.get('min_paired_for_correlation')} — "
            "순위상관을 신호로 읽지 말 것"
        )

    for entry in report.get("by_group") or []:
        head = (
            f"· {entry['group']} — n={entry['n']} · ρ={_num(entry.get('spearman'))}"
            f" · 적중 {_num(entry.get('hit_rate'), 3)} · 평균 {_num(entry.get('mean_net_r'))}R"
        )
        if entry.get("sample_insufficient"):
            head += " (표본부족)"
        lines.append(head)
        if entry.get("spearman") is None:
            lines.append(f"    상관: {entry.get('spearman_reason')}")
        quantiles = entry.get("quantiles") or {}
        if quantiles.get("available"):
            lines.append(
                "    분위 " + " | ".join(
                    f"{row['bin']}:{_num(row['mean_net_r'], 2)}R/{_num(row['hit_rate'], 2)}"
                    f"(n={row['n']})"
                    for row in quantiles["bins"]
                )
            )
        else:
            lines.append(f"    분위표 없음: {quantiles.get('reason')}")
    if not report.get("by_group"):
        lines.append("측정 가능한 그룹 점수 없음")
    return "\n".join(lines)


# ── CLI ─────────────────────────────────────────────────────────────────────────────


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="04 그룹 점수 vs 실현 R 캘리브레이션 측정 (read-only)"
    )
    parser.add_argument(
        "--as-of",
        default=None,
        help="PIT 컷 (ISO8601, tz 포함 — 기본: 지금 UTC). 이 시각에 알려진 것만 쓴다",
    )
    parser.add_argument("--data-dir", default=str(DEFAULT_DATA_DIR))
    parser.add_argument(
        "--min-paired", type=int, default=MIN_PAIRED_FOR_CORRELATION,
        help="이 미만이면 sample_insufficient 표기(미검증 prior)",
    )
    parser.add_argument(
        "--format", choices=("json", "text", "both"), default="both",
        help="json=기계용 · text=한국어 요약 · both=둘 다",
    )
    parser.add_argument("--json", dest="json_path", default=None, help="JSON 을 이 경로에 저장")
    args = parser.parse_args(argv)

    if args.as_of:
        as_of = datetime.fromisoformat(args.as_of)
        if as_of.tzinfo is None:
            as_of = as_of.replace(tzinfo=timezone.utc)
    else:
        as_of = datetime.now(timezone.utc)

    report = build_report(
        as_of=as_of, data_dir=Path(args.data_dir), min_paired=int(args.min_paired)
    )
    if args.json_path:
        path = Path(args.json_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.format in ("json", "both") and not args.json_path:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    if args.format in ("text", "both"):
        print(render_korean(report))
    # 종료코드는 '읽을 수 있었나'만 말한다 — 상관계수의 좋고 나쁨은 코드로 표현하지 않는다.
    return 0 if not report.get("unavailable_sections") else 1


if __name__ == "__main__":
    raise SystemExit(main())
