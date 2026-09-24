#!/usr/bin/env python3
"""C30-05 Python 참조 parity golden — 지도 생산자 swing·VP 만 (PLAN I23, ARCHITECTURE §7-1 "지도 parity").

| golden | Arm A (``legacy_symbol``) | Rust 쌍둥이 (``rust/crypto-map/tests/pycompat.rs``) | 비교 |
|---|---|---|---|
| ``map/swing`` 피벗 | ``market_data/indicators.py`` ``confirmed_swing_highs`` · ``confirmed_swing_lows`` (``structure/swing.py`` 가 부르는 확정 피벗) | ``producers::pivots::compute_confirmed_pivots`` | (index, price e8) exact |
| ``map/swing`` ATR | ``market_data/indicators.py`` ``wilder_atr_series`` | ``atr::compute_wilder_atr_series`` | f64 비트 |
| ``map/profile`` | ``structure/profile.py`` ``build_volume_profile`` | ``producers::profile::build_volume_profile`` | price_min · bin_size · poc · hvn f64 비트, abstained |

``structure/swing.py`` 의 클러스터·held 계보는 v3 canon 이 다르게 정했다(ATR 병합·확인봉 마감 1회 판정 등 7곳,
``pipeline/results/session_20260925_v3_30pct_slice1.md``) → golden 대상 아님. VP 는 Arm A ``minimum_candles``(10) 문턱의
Rust 대응이 없어(커널 창 ≥ 24봉) 10봉 이상 사례만 둔다.

입력 봉(e8 정수 ``[open_time_us, open, high, low, close, volume]``) = 손 사례(동률·외봉·짧은 시리즈·평탄·abstain·
거래량 0) + 결정적 난수 보행(``random.Random(seed)``) + 로컬 Binance 원본 1h/4h 일별 zip(``data/replay/datasets``,
읽기 전용 — 경로·sha256 기록, FINAL_LOCK 창 밖을 원장 검증 뒤 확인). 공용 틀 = ``golden_export_harness``(정준 줄 ·
f64b · 바이트코드 미기록 · 불러온 Arm A 원천 = I30-a 고정 커밋 대조). ``legacy_git_sha`` = 실행 시점 ``git rev-parse HEAD``
(불러온 Arm A 원천에 HEAD 대비 미커밋 변경이 없을 때만 쓴다).

실행: ``.venv-win/Scripts/python.exe scripts/research/golden_export_map.py``
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import random
import sys
import zipfile
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Sequence, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.research.golden_export_harness import (  # noqa: E402 (repository root on sys.path first)
    SCHEMA,
    _git,
    e8_to_float,
    f64b,
    prepare_legacy_imports,
    us_to_datetime,
    verify_loaded_legacy_sources,
    write_cases,
)

GOLDEN_MAP = ROOT / "tests" / "v3" / "golden" / "map"
DATASETS = ROOT / "data" / "replay" / "datasets"
HOUR = 3_600_000_000
TF_US = {"H1": HOUR, "H4": 4 * HOUR, "D1": 24 * HOUR, "W1": 7 * 24 * HOUR}
PIVOTS = ("market_data/indicators.py::confirmed_swing_highs", "market_data/indicators.py::confirmed_swing_lows")
ATR = "market_data/indicators.py::wilder_atr_series"
PROFILE = "structure/profile.py::build_volume_profile"
ATR_PERIOD = 14  # map.atr (STRATEGY §12) = Arm A PER_BAR_CONVENTIONS["atr"]
KERNEL_VP = {"bins": 240, "peak_separation_e8": 5_000_000, "min_structure_separation_e8": 100_000, "hvn_mean_factor_e8": 100_000_000, "minimum_candles": 10}
Bar = Tuple[int, int, int, int, int, int]


# ---------------------------------------------------------------- inputs


def build_walk(seed: int, count: int, tf: str, start_us: int, price_e8: int, tick_e8: int, step_ticks: int, lot_e8: int) -> List[Bar]:
    """Seeded random walk on the tick grid (mean-reverting pull so prices revisit areas and build HVNs)."""
    rng = random.Random(seed)
    bars, close, anchor = [], price_e8, price_e8
    for index in range(count):
        open_ = close
        pull = (anchor - close) // (8 * tick_e8)
        close = max(tick_e8, open_ + (rng.randint(-step_ticks, step_ticks) + pull) * tick_e8)
        high = max(open_, close) + rng.randint(0, step_ticks // 2) * tick_e8
        low = max(tick_e8, min(open_, close) - rng.randint(0, step_ticks // 2) * tick_e8)
        volume = rng.randint(0, 4000) * lot_e8 if rng.random() > 0.05 else 0
        bars.append((start_us + index * TF_US[tf], open_, high, low, close, volume))
    return bars


def build_hand_bars(tf: str, start_us: int, rows: Sequence[Tuple[int, int, int, int, int]]) -> List[Bar]:
    """(open, high, low, close, volume) in whole units → e8 bars."""
    return [(start_us + index * TF_US[tf], *(value * 100_000_000 for value in row)) for index, row in enumerate(rows)]


def _parse_decimal_e8(text: str) -> int:
    scaled = Decimal(text) * 100_000_000
    if scaled != scaled.to_integral_value():
        raise ValueError(f"{text!r} is not on the e8 grid")
    return int(scaled)


def read_native_bars(pair: str, interval: str, days: Sequence[str]) -> Tuple[List[Bar], List[Dict[str, str]]]:
    """Binance native kline rows of local replay dataset daily zips (first dataset copy by path) and their provenance."""
    bars, sources = [], []
    for day in days:
        candidates = sorted(DATASETS.glob(f"*/daily/klines/{pair}/{interval}/{pair}-{interval}-{day}.zip"))
        if not candidates:
            raise FileNotFoundError(f"no local {pair} {interval} file for {day} under {DATASETS}")
        path = candidates[0]
        data = path.read_bytes()
        sources.append({"path": path.relative_to(ROOT).as_posix(), "sha256": hashlib.sha256(data).hexdigest()})
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            text = archive.read(archive.namelist()[0]).decode("utf-8")
        for row in csv.reader(io.StringIO(text)):
            if row and row[0] != "open_time":
                bars.append((int(row[0]) * 1_000, *(_parse_decimal_e8(field) for field in row[1:6])))
    return bars, sources


def validate_outside_final_locks(symbol: str, bars: Sequence[Bar], tf: str) -> None:
    """The real windows must not touch a FINAL_LOCK window of the symbol (ledger chain verified first)."""
    if str(ROOT / "python" / "src") not in sys.path:
        sys.path.insert(0, str(ROOT / "python" / "src"))
    from crypto_etl import holdout

    data = (ROOT / holdout.LEDGER_PATH).read_bytes()
    holdout.verify_ledger_bytes(data)
    start, end = bars[0][0], bars[-1][0] + TF_US[tf]
    for line in data.decode("utf-8").splitlines():
        row = json.loads(line)
        window = row["window"]
        if row["kind"] == holdout.KIND_FINAL_LOCK and symbol in row["symbols"] and window["t0_us"] < end and (window["end_open"] or start < window["t1_us"]):
            raise ValueError(f"{symbol} window touches FINAL_LOCK {row['id']}")


def build_inputs() -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """(swing inputs, profile inputs): each {case_id, tf, bars, …, source}."""
    day = 24 * HOUR
    h1 = 1_782_864_000_000_000  # 2026-07-01T00:00Z
    monday = 1_782_691_200_000_000  # 2026-06-29T00:00Z (Monday)
    swing = [
        {"case_id": "hand_equal_highs_abstain_k2", "tf": "H1", "k": 2, "bars": build_hand_bars("H1", h1, [(10, 11, 9, 10, 1), (10, 12, 9, 11, 1), (11, 14, 10, 13, 1), (13, 14, 11, 12, 1), (12, 13, 8, 9, 1), (9, 10, 7, 8, 1), (8, 11, 7, 10, 1), (10, 12, 9, 11, 1), (11, 16, 10, 15, 1), (15, 15, 12, 13, 1), (13, 14, 11, 12, 1), (12, 13, 10, 11, 1)])},
        {"case_id": "hand_outside_bar_k1", "tf": "H1", "k": 1, "bars": build_hand_bars("H1", h1, [(10, 11, 9, 10, 1), (10, 12, 9, 11, 2), (11, 12, 10, 11, 1), (11, 15, 5, 12, 3), (12, 13, 10, 11, 1), (11, 12, 9, 10, 2), (10, 11, 9, 10, 1)])},
        {"case_id": "hand_short_series_k3", "tf": "H1", "k": 3, "bars": build_hand_bars("H1", h1, [(10, 11, 9, 10, 1), (10, 13, 9, 12, 1), (12, 13, 10, 11, 1), (11, 12, 8, 9, 1), (9, 10, 8, 9, 1), (9, 11, 8, 10, 1)])},
        {"case_id": "hand_flat_k2", "tf": "H1", "k": 2, "bars": build_hand_bars("H1", h1, [(10, 10, 10, 10, 1)] * 20)},
        {"case_id": "walk_h1_k4_seed11", "tf": "H1", "k": 4, "bars": build_walk(11, 160, "H1", h1, 6_000_000_000_000, 10_000_000, 400, 100_000)},
        {"case_id": "walk_h4_k4_seed12", "tf": "H4", "k": 4, "bars": build_walk(12, 120, "H4", h1, 300_000_000_000, 1_000_000, 300, 100_000)},
        {"case_id": "walk_d1_k5_seed13", "tf": "D1", "k": 5, "bars": build_walk(13, 90, "D1", h1 - 90 * day, 60_000_000, 10_000, 200, 10_000_000)},
        {"case_id": "walk_w1_k2_seed14", "tf": "W1", "k": 2, "bars": build_walk(14, 60, "W1", monday - 60 * 7 * day, 60_000_000_000, 1_000_000, 500, 1_000_000)},
    ]
    profile = [
        {"case_id": "hand_abstain_narrow_window", "tf": "H1", "bars": [(h1 + i * HOUR, 10_000_000_000, 10_002_000_000, 9_998_000_000 + (i % 3) * 1_000_000, 10_001_000_000, (i + 1) * 100_000_000) for i in range(12)]},
        {"case_id": "hand_flat_bars_and_zero_volume", "tf": "H1", "bars": build_hand_bars("H1", h1, [(100, 104, 99, 103, 5), (103, 103, 103, 103, 7), (103, 105, 101, 102, 0), (102, 102, 102, 102, 3), (102, 106, 100, 105, 4), (105, 107, 104, 106, 0), (106, 106, 106, 106, 9), (106, 108, 103, 104, 2), (104, 105, 100, 101, 6), (101, 101, 101, 101, 1), (101, 103, 99, 100, 3), (100, 102, 98, 101, 2)])},
        {"case_id": "hand_all_zero_volume_none", "tf": "H1", "bars": build_hand_bars("H1", h1, [(100, 102, 99, 101, 0)] * 10)},
        {"case_id": "hand_single_price_none", "tf": "H1", "bars": build_hand_bars("H1", h1, [(100, 100, 100, 100, 5)] * 10)},
        {"case_id": "walk_h1_window168_seed21", "tf": "H1", "bars": build_walk(21, 168, "H1", h1, 6_000_000_000_000, 10_000_000, 400, 100_000)},
        {"case_id": "walk_h4_window180_seed22", "tf": "H4", "bars": build_walk(22, 180, "H4", h1, 300_000_000_000, 1_000_000, 300, 100_000)},
        {"case_id": "walk_d1_session24_seed23", "tf": "H1", "bars": build_walk(23, 24, "H1", h1, 60_000_000, 10_000, 100, 10_000_000)},
        {"case_id": "walk_near_abstain_structural_sep_seed24", "tf": "H1", "bars": build_walk(24, 48, "H1", h1, 6_000_000_000_000, 10_000_000, 150, 100_000)},
        {"case_id": "walk_bins20_seed25", "tf": "H1", "bins": 20, "bars": build_walk(25, 60, "H1", h1, 300_000_000_000, 1_000_000, 300, 100_000)},
    ]
    _record_real_inputs(swing, profile)
    return swing, profile


def _record_real_inputs(swing: List[Dict[str, Any]], profile: List[Dict[str, Any]]) -> None:
    btc_days = [f"2026-07-{d:02d}" for d in range(1, 8)]
    june = [f"2026-06-{d:02d}" for d in range(1, 31)]
    real = {
        "btc_1h": ("BTC", "BTCUSDT", "1h", "H1", btc_days),
        "xrp_4h": ("XRP", "XRPUSDT", "4h", "H4", june),
        "eth_4h": ("ETH", "ETHUSDT", "4h", "H4", june),
        "xrp_1h": ("XRP", "XRPUSDT", "1h", "H1", ["2026-07-15"]),
    }
    loaded = {}
    for name, (symbol, pair, interval, tf, days) in real.items():
        bars, sources = read_native_bars(pair, interval, days)
        validate_outside_final_locks(symbol, bars, tf)
        loaded[name] = {"tf": tf, "bars": bars, "source": {"symbol": symbol, "kind": f"Binance USDⓈ-M native {interval} klines (local replay dataset copy)", "files": sources}}
    swing.append({"case_id": "real_btc_1h_2026-07-01_168_k4", "k": 4, **loaded["btc_1h"]})
    swing.append({"case_id": "real_xrp_4h_2026-06_180_k4", "k": 4, **loaded["xrp_4h"]})
    profile.append({"case_id": "real_btc_1h_2026-07-01_window168", **loaded["btc_1h"]})
    profile.append({"case_id": "real_eth_4h_2026-06_window180", **loaded["eth_4h"]})
    profile.append({"case_id": "real_xrp_1h_2026-07-15_session24", **loaded["xrp_1h"]})


# ---------------------------------------------------------------- expected (Arm A)


def build_candles(bars: Sequence[Bar], tf: str) -> tuple:
    """Arm A candles of e8 bars: prices by the harness ``e8_to_float``; volume by int true division, correctly rounded
    at any magnitude (= Rust ``Vol::to_f64`` / ``e8_to_f64``; real XRP volumes exceed the harness's 2^53 guard)."""
    from auto_trade.market_data.models import CandleBar

    return tuple(
        CandleBar(us_to_datetime(t), us_to_datetime(t + TF_US[tf]), e8_to_float(o), e8_to_float(h), e8_to_float(low), e8_to_float(c), v / 100_000_000)
        for t, o, h, low, c, v in bars
    )


def _build_golden_row(primitive: str, case_id: str, legacy_symbol: str, legacy_sha: str, payload: Dict[str, Any], expected: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "schema": SCHEMA, "primitive": primitive, "case_id": case_id, "legacy_symbol": legacy_symbol, "legacy_git_sha": legacy_sha,
        "input": payload, "expected": expected, "compare": "exact",
    }


def _build_input_payload(case: Dict[str, Any], **extra: Any) -> Dict[str, Any]:
    payload = {"tf": case["tf"], "bars": [list(bar) for bar in case["bars"]], **extra}
    if "source" in case:
        payload["source"] = case["source"]
    return payload


def build_swing_rows(cases: Sequence[Dict[str, Any]], legacy_sha: str) -> List[Dict[str, Any]]:
    from auto_trade.market_data.indicators import confirmed_swing_highs, confirmed_swing_lows, wilder_atr_series

    rows = []
    for case in cases:
        candles = build_candles(case["bars"], case["tf"])
        for symbol, function, column in ((PIVOTS[0], confirmed_swing_highs, 2), (PIVOTS[1], confirmed_swing_lows, 3)):
            pivots = []
            for index, price in function(candles, case["k"]):
                if price != e8_to_float(case["bars"][index][column]):
                    raise ValueError(f"{case['case_id']}: pivot {index} price {price!r} is not its bar's {column}")
                pivots.append([index, case["bars"][index][column]])
            suffix = "highs" if column == 2 else "lows"
            rows.append(_build_golden_row("map_swing", f"{case['case_id']}_{suffix}", symbol, legacy_sha, _build_input_payload(case, k=case["k"]), {"pivots": pivots}))
        atr = [None if value is None else f64b(value) for value in wilder_atr_series(candles, ATR_PERIOD)]
        rows.append(_build_golden_row("map_swing", f"{case['case_id']}_atr", ATR, legacy_sha, _build_input_payload(case, period=ATR_PERIOD), {"atr": atr}))
    return rows


def build_profile_rows(cases: Sequence[Dict[str, Any]], legacy_sha: str) -> List[Dict[str, Any]]:
    from auto_trade.structure.config import LevelConfig
    from auto_trade.structure.profile import build_volume_profile

    defaults = LevelConfig()
    kernel = {"bins": defaults.profile_bins, "peak_separation_e8": round(defaults.peak_separation_fraction * 1e8), "min_structure_separation_e8": round(defaults.min_structure_separation_fraction * 1e8), "hvn_mean_factor_e8": round(defaults.hvn_mean_factor * 1e8), "minimum_candles": defaults.minimum_candles}
    if kernel != KERNEL_VP:
        raise ValueError(f"Arm A LevelConfig defaults {kernel} moved from the kernel VP rule {KERNEL_VP}")
    rows = []
    for case in cases:
        config = {**KERNEL_VP, "bins": case.get("bins", KERNEL_VP["bins"])}
        level_config = LevelConfig(
            profile_bins=config["bins"], min_structure_separation_fraction=e8_to_float(config["min_structure_separation_e8"]),
            peak_separation_fraction=e8_to_float(config["peak_separation_e8"]), hvn_mean_factor=e8_to_float(config["hvn_mean_factor_e8"]),
        )
        candles = build_candles(case["bars"], case["tf"])
        if len(candles) < level_config.minimum_candles:
            raise ValueError(f"{case['case_id']}: fewer than minimum_candles bars (no Rust twin of that gate)")
        profile = build_volume_profile(candles, timeframe=case["tf"], watermark=candles[-1].close_time, config=level_config)
        expected: Dict[str, Any] = {"profile": None}
        if profile is not None:
            expected = {"profile": {"price_min": f64b(profile.price_min), "bin_size": f64b(profile.bin_size), "poc": f64b(profile.poc), "hvn": [f64b(node.price) for node in profile.hvn], "abstained": profile.structure_abstained}}
        payload = _build_input_payload(case, config=config, kernel_config=config == KERNEL_VP)
        rows.append(_build_golden_row("map_profile", case["case_id"], PROFILE, legacy_sha, payload, expected))
    return rows


def validate_legacy_at_head() -> str:
    """HEAD sha after checking that no imported Arm A source differs from HEAD (and, by the harness, from 75116beb)."""
    verify_loaded_legacy_sources()
    loaded = sorted(
        Path(module.__file__).resolve().relative_to(ROOT).as_posix()
        for module in list(sys.modules.values())
        if getattr(module, "__file__", None) and Path(module.__file__).resolve().is_relative_to(ROOT / "00_auto_trade")
    )
    dirty = _git("diff", "--name-only", "HEAD", "--", *loaded).split()
    if dirty:
        raise RuntimeError(f"Arm A sources differ from HEAD (uncommitted): {dirty}")
    head = _git("rev-parse", "HEAD").strip()
    if len(head) != 40:
        raise RuntimeError(f"git HEAD {head!r} is not a 40-hex sha")
    return head


def main() -> int:
    prepare_legacy_imports()
    swing_cases, profile_cases = build_inputs()
    head = _git("rev-parse", "HEAD").strip()
    swing_rows = build_swing_rows(swing_cases, head)
    profile_rows = build_profile_rows(profile_cases, head)
    if validate_legacy_at_head() != head:
        raise RuntimeError("git HEAD moved during the export")
    for primitive, rows in (("swing", swing_rows), ("profile", profile_rows)):
        count, digest = write_cases(f"map_{primitive}", rows, GOLDEN_MAP / primitive / "cases.jsonl")
        print(f"golden_export_map primitive=map_{primitive} rows={count} legacy_git_sha={head} sha256={digest}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
