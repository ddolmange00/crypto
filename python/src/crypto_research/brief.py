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

**BTC/ETH options + multi-venue sections (PLAN I38-e C90-22)**: reads `crypto_etl.options`/`crypto_etl.cross_venue`
lake artifacts directly (`options/{dvol,gamma}_<currency>.v1.json`, `cross_venue/{oi_funding,premium}_<symbol>.v1.json`)
— these are Python ETL-computed reference data (like the macro artifacts above), never a Rust kernel decision
output, so reading them here is not a kernel-logic duplication (ARCHITECTURE P-4 only concerns `crypto-map`/
`crypto-scenario` state). The GEX/DVOL/premium numbers restate what `crypto_etl.options_gamma`/`crypto_etl.cross_venue`
already computed; they enter the kernel only as `OBS-03`-style context (record-only), never sizing.

**BTC/ETH map section** (`crypto_research.brief_market`): trend per TF, nearest support/resistance zones and the
strongest liquidation bins come from the kernel's own read-only dumps (`crypto-runtime map|lsm|liqmap dump`) at the
last close at or before `at` — no Python re-implementation (ARCHITECTURE P-4). `--runtime` picks the binary (default:
the release build), `--no-market` skips the section. The funding/OI numbers of the options section come from the ETL's
own venue polling (Bybit/OKX/Coinbase/Binance reference), not from the kernel's `ContextSeries`.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from dataclasses import dataclass
from pathlib import Path

from crypto_contracts.num import e8_to_f64

from crypto_research.brief_market import build_market_lines, read_kernel_market

#: Release binary the map section runs (`crypto-runtime map|lsm|liqmap dump`).
DEFAULT_RUNTIME = Path("rust/target/release/crypto-runtime.exe")
#: Symbols of the map section (report only).
MARKET_SYMBOLS = ("BTC", "ETH")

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


def _read_optional(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


DVOL_BAR_US = 3600 * 10**6  # Deribit DVOL resolution 3600 s; `at_us` = candle open


def latest_row(rows: list[dict], time_key: str, at_us: int) -> dict | None:
    """The last row of ``rows`` (ascending by ``time_key``) with ``rows[time_key] <= at_us``, or ``None``."""
    candidates = [row for row in rows if row[time_key] <= at_us]
    return max(candidates, key=lambda row: row[time_key]) if candidates else None


def latest_gamma(lake_root: Path, currency: str, at_us: int) -> dict | None:
    """Most recent `options/gamma_<currency>.v1.json` row at/before ``at_us`` (PLAN I38-e; forward-only stream, so
    ``None`` before first collection is UNMEASURED, not zero)."""
    doc = _read_optional(lake_root / "options" / f"gamma_{currency.lower()}.v1.json")
    if doc is None:
        return None
    rows = [r for r in doc.get("rows", []) if r["currency"] == currency.upper()]
    return latest_row(rows, "snapshot_at_us", at_us)


def latest_dvol(lake_root: Path, currency: str, at_us: int) -> dict | None:
    """Most recent `options/dvol_<currency>.v1.json` row KNOWN at ``at_us`` (PLAN I38-e). A row's `at_us` is its 1h
    candle open, so its close is known only from `at_us + 1h` (engine DvolPolicy::bar)."""
    doc = _read_optional(lake_root / "options" / f"dvol_{currency.lower()}.v1.json")
    if doc is None:
        return None
    return latest_row(doc.get("rows", []), "at_us", at_us - DVOL_BAR_US)


def latest_premium(lake_root: Path, symbol: str, at_us: int) -> dict | None:
    """Most recent `cross_venue/premium_<symbol>.v1.json` row at/before ``at_us`` (PLAN I38-e; `None` for BNB —
    no Coinbase spot listing, module docs of `crypto_etl.sources.coinbase`)."""
    doc = _read_optional(lake_root / "cross_venue" / f"premium_{symbol.lower()}.v1.json")
    if doc is None:
        return None
    return latest_row([r for r in doc.get("rows", []) if r["symbol"] == symbol.upper()], "at_us", at_us)


def latest_oi_funding(lake_root: Path, symbol: str, at_us: int) -> dict:
    """Most recent Bybit/OKX OI and funding rows at/before ``at_us`` from `cross_venue/oi_funding_<symbol>.v1.json`
    (PLAN I38-e); each key is `None` when that venue/kind has no row yet at ``at_us``."""
    doc = _read_optional(lake_root / "cross_venue" / f"oi_funding_{symbol.lower()}.v1.json")
    rows = [r for r in doc.get("rows", []) if r["symbol"] == symbol.upper()] if doc else []
    by_venue_kind = lambda venue, kind: latest_row(  # noqa: E731 (local helper, not a callable of its own)
        [r for r in rows if r["venue"] == venue and r["kind"] == kind], "at_us", at_us
    )
    return {
        "bybit_oi": by_venue_kind("bybit", "OI"), "bybit_funding": by_venue_kind("bybit", "FUNDING"),
        "okx_oi": by_venue_kind("okx", "OI"), "okx_funding": by_venue_kind("okx", "FUNDING"),
    }


def build_options_cross_venue_lines(lake_root: Path, currency: str, at_us: int) -> list[str]:
    """Korean lines for one currency's options + multi-venue context (module doc "BTC/ETH options" section);
    each fact is reported only when a row exists at/before ``at_us`` — a missing artifact/row is stated as
    UNMEASURED, never fabricated as zero (I13)."""
    lines: list[str] = []
    dvol = latest_dvol(lake_root, currency, at_us)
    gamma = latest_gamma(lake_root, currency, at_us)
    if dvol is None and gamma is None:
        lines.append(f"{currency} 옵션(Deribit): 수집된 스냅샷 없음")
    else:
        parts = []
        if dvol is not None:
            parts.append(f"DVOL {e8_to_f64(dvol['close_e8']):.1f}({_fmt_time(dvol['at_us'])})")
        if gamma is not None:
            flip_e8 = gamma["gamma_flip_level_e8"]
            max_pain_e8 = gamma["max_pain_e8"]
            gex_total = e8_to_f64(gamma["gex_total_e8"])
            parts.append(
                f"GEX {'양(콜 우위)' if gex_total >= 0 else '음(풋 우위)' } "
                f"{abs(gex_total):,.0f} USD/1%"
                + (f", flip {e8_to_f64(flip_e8):,.0f}" if flip_e8 is not None else ", flip 없음(창 밖)")
                + (f", max pain {e8_to_f64(max_pain_e8):,.0f}" if max_pain_e8 is not None else "")
                + f" (스냅샷 {_fmt_time(gamma['snapshot_at_us'])}, 부호규약 {gamma['sign_convention']}, 기록용)"
            )
        lines.append(f"{currency} 옵션(Deribit): " + " · ".join(parts))
    oi_funding = latest_oi_funding(lake_root, currency, at_us)
    oi_parts = []
    if oi_funding["bybit_oi"] is not None:
        oi_parts.append(f"Bybit OI {e8_to_f64(oi_funding['bybit_oi']['open_interest_base_e8']):,.0f}")
    if oi_funding["okx_oi"] is not None:
        oi_parts.append(f"OKX OI {e8_to_f64(oi_funding['okx_oi']['open_interest_base_e8']):,.0f}")
    if oi_funding["bybit_funding"] is not None:
        oi_parts.append(f"Bybit 펀딩 {e8_to_f64(oi_funding['bybit_funding']['funding_rate_e8']) * 100:+.4f}%")
    if oi_funding["okx_funding"] is not None:
        oi_parts.append(f"OKX 펀딩 {e8_to_f64(oi_funding['okx_funding']['funding_rate_e8']) * 100:+.4f}%")
    premium = latest_premium(lake_root, currency, at_us)
    if premium is not None:
        oi_parts.append(
            f"코인베이스 프리미엄 현물 {e8_to_f64(premium['premium_vs_spot_pct_e8']):+.3f}% / "
            f"perp {e8_to_f64(premium['premium_vs_perp_pct_e8']):+.3f}%"
            f"({_fmt_time(premium['at_us'])})"
        )
    lines.append(
        f"{currency} 포지셔닝(Bybit·OKX·Coinbase, 기록용): " + (" · ".join(oi_parts) if oi_parts else "수집된 값 없음")
    )
    return lines


def build_briefing_korean(lake_root: Path, at_us: int, runtime: Path | None = None) -> str:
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

    for currency in ("BTC", "ETH"):
        lines.extend(build_options_cross_venue_lines(lake_root, currency, at_us))

    if runtime is not None:
        for symbol in MARKET_SYMBOLS:
            lines.extend(build_market_lines(read_kernel_market(runtime, lake_root, symbol, at_us)))
    else:
        lines.append("지도: 생략(--no-market)")
    lines.append(
        "참고: 옵션·거래소 포지셔닝 수치는 ETL이 직접 폴링한 값(기록용, D-19)이고, 지도·청산 밀집은 커널 덤프 값이다."
    )
    return "\n".join(lines)


def register(subparsers: argparse._SubParsersAction) -> None:
    parser = subparsers.add_parser("brief", help="deterministic Korean macro briefing (PLAN I38-d C90-21)")
    parser.add_argument("--lake-root", default="data/lake")
    parser.add_argument("--at", required=True, help="ISO 8601 instant or epoch microseconds")
    _add_market_args(parser)
    parser.set_defaults(
        func=lambda args: print(build_briefing_korean(Path(args.lake_root), parse_at(args.at), _runtime_of(args))) or 0
    )


def _add_market_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--runtime", default=str(DEFAULT_RUNTIME), help="crypto-runtime binary for the map section")
    parser.add_argument("--no-market", action="store_true", help="skip the BTC/ETH map section")


def _runtime_of(args: argparse.Namespace) -> Path | None:
    return None if args.no_market else Path(args.runtime)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="crypto_research.brief")
    parser.add_argument("--lake-root", default="data/lake")
    parser.add_argument("--at", required=True, help="ISO 8601 instant or epoch microseconds")
    _add_market_args(parser)
    args = parser.parse_args(argv)
    print(build_briefing_korean(Path(args.lake_root), parse_at(args.at), _runtime_of(args)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
