"""``python -m crypto_research.brief --lake-root data/lake --at <ISO8601|epoch_us>`` (PLAN I38-d C90-21):
deterministic Korean-language briefing from rule-computed numbers only — no LLM (STRATEGY §19 2026-09-27 note).

Reads the macro lake artifacts `crypto_etl.macro_calendar` writes (`macro_calendar.v1.json`,
`us_macro_daily.v1.json`, `macro_surprise.v1.json`) and restates the SAME regime rule
`crypto_scenario::macro_ctx::regime` (Rust, the decision-affecting owner) already documents: VIX >= 30 stress /
< 20 calm (Whaley), close >= 200-observation mean = at/above trend (Brock·Lakonishok·LeBaron 1992), broad dollar
+2% / 20 observations, 10-year yield +50bp / 20 observations, RISK_OFF/RISK_ON/NEUTRAL as in the module doc.
**This module is report-only** (C90-21 "숫자 브리핑... LLM 없음") — it never feeds a trading decision; the Rust
regime is the sole authority for that, and a numeric mismatch here changes nothing about order flow.

Also reports: upcoming/active D-30 scheduled-macro windows (STATE-05) and the most recent measured macro surprise
(§18-0 2, `MACRO_SURPRISE`) inside its post-release window (`SurprisePolicy::INITIAL.post_release_horizon`, 24h).

**Known limitation (documented, not fabricated):** BTC/major map state (trend, nearest levels, liquidation
clusters) and live funding/positioning are NOT included — they are Rust `crypto-map`/`crypto-scenario` kernel
outputs with no read-only CLI export at this PLAN slice; a future `crypto-runtime dump` addition would need to
supply them instead of a Python reimplementation (avoiding kernel-logic duplication, ARCHITECTURE P-4).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from dataclasses import dataclass
from pathlib import Path

# Rule constants (module doc; `crypto_scenario::macro_ctx::regime::RegimePolicy::INITIAL`, `# unverified initial`).
TREND_WINDOW = 200
CHANGE_WINDOW = 20
VIX_HIGH = 30.0
VIX_LOW = 20.0
DOLLAR_STRESS_PCT = 2.0
RATES_STRESS_BP = 50.0
#: `SurprisePolicy::INITIAL.post_release_horizon` (I38-f), microseconds.
SURPRISE_POST_RELEASE_HORIZON_US = 24 * 3_600_000_000
#: Upcoming-events look-ahead window for the briefing (report only, not a STRATEGY value).
UPCOMING_WINDOW_DAYS = 14

KOREAN_EVENT_NAME = {"CPI": "CPI", "NFP": "고용지표(NFP)", "PCE": "근원 PCE", "FOMC": "FOMC"}
KOREAN_REGIME = {"RISK_ON": "RISK_ON (위험선호)", "RISK_OFF": "RISK_OFF (위험회피)", "NEUTRAL": "NEUTRAL (중립)"}
KOREAN_DIRECTION = {
    "SUPPORTS_LONG": "롱 우호", "SUPPORTS_SHORT": "숏 우호", "NEUTRAL": "중립", "MIXED": "혼재",
}


def parse_at(text: str) -> int:
    """Epoch microseconds from a plain integer or an ISO 8601 instant (UTC assumed if no offset)."""
    if text.isdigit() or (text.startswith("-") and text[1:].isdigit()):
        return int(text)
    parsed = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return int(parsed.astimezone(dt.timezone.utc).timestamp() * 1_000_000)


def _fmt_time(us: int) -> str:
    return dt.datetime.fromtimestamp(us / 1_000_000, tz=dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


@dataclass(frozen=True)
class SeriesReading:
    """The observations of one daily series `available_at <= at`, most recent last."""

    rows: list[tuple[int, float, int]]  # (day_us, value, available_at_us)

    def latest(self) -> tuple[int, float, int] | None:
        return self.rows[-1] if self.rows else None

    def change_pct(self, window: int) -> float | None:
        """Relative change over `window` observations (dollar index rule: +2% / 20 observations)."""
        if len(self.rows) <= window:
            return None
        old, new = self.rows[-1 - window][1], self.rows[-1][1]
        if old == 0:
            return None
        return (new - old) / old * 100.0

    def change_abs(self, window: int) -> float | None:
        """Absolute difference over `window` observations (yield rule: +50bp = +0.50 percentage points)."""
        if len(self.rows) <= window:
            return None
        return self.rows[-1][1] - self.rows[-1 - window][1]

    def trend_mean(self, window: int) -> float | None:
        if len(self.rows) < window:
            return None
        return sum(v for _, v, _ in self.rows[-window:]) / window


def _load_series(doc: dict, series_id: str, at_us: int) -> SeriesReading:
    """Every series value is stored e8-scaled (`crypto_etl.macro_daily` / Rust `DailyObservation.value`, "percent
    × 1e8 for the yield" — the same 1e8 scale applies to every series, index levels included)."""
    for series in doc.get("series", []):
        if series["id"] != series_id:
            continue
        rows = [(row[0], row[1] / 100_000_000, row[2]) for row in series["observations"] if row[2] <= at_us]
        return SeriesReading(rows)
    return SeriesReading([])


def evaluate_regime(daily_doc: dict, at_us: int) -> dict:
    """Restates `crypto_scenario::macro_ctx::regime::evaluate_macro_regime` (module doc) for reporting; `None`
    fields are UNKNOWN (I13 — never a laundered NEUTRAL)."""
    vix = _load_series(daily_doc, "VIXCLS", at_us)
    sp500 = _load_series(daily_doc, "SP500", at_us)
    dollar = _load_series(daily_doc, "DTWEXBGS", at_us) or _load_series(daily_doc, "DTWEXB", at_us)
    ust10y = _load_series(daily_doc, "DGS10", at_us)

    vix_latest = vix.latest()
    sp_latest = sp500.latest()
    sp_mean = sp500.trend_mean(TREND_WINDOW)
    dollar_change = dollar.change_pct(CHANGE_WINDOW)
    rates_change_pp = ust10y.change_abs(CHANGE_WINDOW)  # DGS10 is percentage points; 1pp = 100bp
    rates_change_bp = None if rates_change_pp is None else rates_change_pp * 100.0

    if vix_latest is None or sp_latest is None or sp_mean is None:
        return {"risk": None, "reason": "VIX 또는 S&P500 200관측 평균 UNKNOWN (관측 부족)"}
    above_trend = sp_latest[1] >= sp_mean
    dollar_stress = dollar_change is not None and dollar_change >= DOLLAR_STRESS_PCT
    rates_stress = rates_change_bp is not None and rates_change_bp >= RATES_STRESS_BP
    vix_value = vix_latest[1]
    risk_off = vix_value >= VIX_HIGH or (not above_trend and vix_value >= VIX_LOW) or (dollar_stress and rates_stress)
    if risk_off:
        risk = "RISK_OFF"
    elif vix_value < VIX_LOW and above_trend and not dollar_stress and not rates_stress:
        risk = "RISK_ON"
    else:
        risk = "NEUTRAL"
    return {
        "risk": risk, "vix": vix_value, "vix_day": vix_latest[0], "above_trend": above_trend,
        "sp500": sp_latest[1], "sp500_200d_mean": sp_mean,
        "dollar_change_pct_20d": dollar_change, "dollar_stress": dollar_stress,
        "rates_change_bp_20d": rates_change_bp, "rates_stress": rates_stress,
    }


def upcoming_windows(calendar_doc: dict, at_us: int, horizon_days: int) -> list[dict]:
    horizon_us = horizon_days * 24 * 3_600_000_000
    return [
        {"kind": event["kind"], "release_at_us": event["release_at_us"], "date_et": event["date_et"]}
        for event in calendar_doc.get("events", [])
        if -3_600_000_000 <= event["release_at_us"] - at_us <= horizon_us
    ]


def latest_surprise(surprise_doc: dict, at_us: int) -> dict | None:
    candidates = [
        row for row in surprise_doc.get("rows", [])
        if row.get("status") == "MEASURED"
        and row["release_at_us"] <= at_us <= row["release_at_us"] + SURPRISE_POST_RELEASE_HORIZON_US
    ]
    return max(candidates, key=lambda row: row["release_at_us"]) if candidates else None


def build_briefing_korean(lake_root: Path, at_us: int) -> str:
    macro_dir = lake_root / "macro"
    calendar_doc = json.loads((macro_dir / "macro_calendar.v1.json").read_text(encoding="utf-8"))
    daily_doc = json.loads((macro_dir / "us_macro_daily.v1.json").read_text(encoding="utf-8"))
    surprise_path = macro_dir / "macro_surprise.v1.json"
    surprise_doc = json.loads(surprise_path.read_text(encoding="utf-8")) if surprise_path.exists() else {"rows": []}

    lines = [f"[{_fmt_time(at_us)} 기준 거시 브리핑]"]

    regime = evaluate_regime(daily_doc, at_us)
    if regime["risk"] is None:
        lines.append(f"레짐: 판정 불가 ({regime['reason']})")
    else:
        lines.append(
            f"레짐: {KOREAN_REGIME[regime['risk']]} — VIX {regime['vix']:.1f}"
            f"({'고점' if regime['vix'] >= VIX_HIGH else '저점' if regime['vix'] < VIX_LOW else '중간'}), "
            f"S&P500 200일 평균 {'상회' if regime['above_trend'] else '하회'}, "
            f"달러 20일 변화 {regime['dollar_change_pct_20d']:+.2f}%"
            f"{'(스트레스)' if regime['dollar_stress'] else ''}, "
            f"10년물 20일 변화 {regime['rates_change_bp_20d']:+.0f}bp"
            f"{'(스트레스)' if regime['rates_stress'] else ''}."
        )

    windows = upcoming_windows(calendar_doc, at_us, UPCOMING_WINDOW_DAYS)
    if windows:
        parts = [f"{KOREAN_EVENT_NAME.get(w['kind'], w['kind'])} {w['date_et']}(ET)" for w in windows]
        lines.append(f"예정 발표(향후 {UPCOMING_WINDOW_DAYS}일): " + ", ".join(parts))
    else:
        lines.append(f"예정 발표(향후 {UPCOMING_WINDOW_DAYS}일): 없음")

    surprise = latest_surprise(surprise_doc, at_us)
    if surprise:
        z = surprise["z_e8"] / 100_000_000
        direction = KOREAN_DIRECTION.get(surprise["direction"], surprise["direction"])
        lines.append(
            f"최근 서프라이즈: {KOREAN_EVENT_NAME.get(surprise['kind'], surprise['kind'])} z={z:+.2f} ({direction}, "
            f"발표 {_fmt_time(surprise['release_at_us'])})"
        )
    else:
        lines.append("최근 서프라이즈: 최근 24시간 이내 측정된 발표 없음")

    lines.append(
        "제한: BTC/알트 지도(추세·레벨·청산 클러스터)와 실시간 펀딩/포지셔닝은 본 브리핑에 포함되지 않음"
        "(Rust crypto-map/crypto-scenario 커널 산출물 — 읽기 전용 CLI export 없음, PLAN I38-d 남은 위험)."
    )
    return "\n".join(lines)


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("brief", help="deterministic Korean macro briefing (PLAN I38-d C90-21)")
    parser.add_argument("--lake-root", default="data/lake")
    parser.add_argument("--at", required=True, help="ISO 8601 instant or epoch microseconds")
    parser.set_defaults(func=lambda args: print(build_briefing_korean(Path(args.lake_root), parse_at(args.at))) or 0)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="crypto_research.brief")
    parser.add_argument("--lake-root", default="data/lake")
    parser.add_argument("--at", required=True, help="ISO 8601 instant or epoch microseconds")
    args = parser.parse_args(argv)
    print(build_briefing_korean(Path(args.lake_root), parse_at(args.at)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
