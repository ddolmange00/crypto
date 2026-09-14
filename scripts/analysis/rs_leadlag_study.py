#!/usr/bin/env python3
"""S10 — 패밀리 ③ 의 두 가설(H_RS · H_LL)을 아카이브 klines 로 **따로** 채점하는 오프라인 러너.

무엇을 하지 않는가부터: **무기를 만들지 않고, 시나리오·주문 경로를 건드리지 않으며, 런타임을
띄우지 않는다.** 이 스크립트는 `replay/loader.load_dataset` 으로 디스크의 아카이브를 직독해
두 통계 산출물을 내고, 그 결과가 `allocation.conditional_tilt_r` 계수를 **측정값으로** 채울 수
있는지만 판정한다(못 채우면 0.0 유지 + INCONCLUSIVE).

두 가설
-------
* **H_RS** — 라이브 RS 공식(``observe/market_view.relative_strength``)을 아카이브 H1 봉으로
  **그대로 재계산**하고, 06 이 실제로 곱하는 방향 점수(``risk.joint_allocation
  .conditional_mu_adjustment`` 에 ``tilt_r=1.0`` 을 주면 나오는 ∈[-1,+1] 값)와 **이후** h 시간의
  앵커 대비 초과수익의 관계를 잰다. 지평 h 는 **격자 전량**이 보고된다.
* **H_LL** — 공통 패널의 한 스텝 수익에서 동시점 BTC 성분을 OLS 로 제거한 잔차가
  ``r_BTC(t-k)`` 로 설명되는지를 **lag 격자 전량**에서 잰다. ``macro_relation`` 의
  ``max|corr|`` 선택식은 복제하지 않는다(다중시험).

무엇을 재지 **않는가**(범위 정직)
--------------------------------
tilt 에는 두 갈래가 있다 — 앵커 자신의 ``btc_bias`` 갈래와 동종의 RS 순위 갈래
(``conditional_mu_adjustment``). 이 러너는 **RS 순위 갈래만** 잰다. ``btc_bias`` 는 O5 레짐
분류·H4 EMA 구조·taker 불균형을 요구하는데 그것은 관측 파이프라인 전체를 아카이브 위에서
다시 돌려야 나오는 값이고(이 슬라이스의 범위 밖), 앵커는 초과수익의 기준이라 이 실험의
횡단면에 애초에 들어가지 않는다.

**BNB 부재**: 라이브 유니버스는 5 심볼(``infra/config.CORE_SYMBOLS``)이지만 아카이브에는
BNBUSDT 데이터셋이 없다. 그래서 랭크 모집단이 4 심볼(앵커 + 동종 3)이고 방향 점수의 사상은
``peers=3`` 기준 {+1, 0, -1} 이다. 라이브(``peers=4``)는 {+1, +1/3, -1/3, -1} 이므로, 측정된
기울기를 라이브로 옮기려면 "관계가 **분수 순위에 선형**"이라는 가정이 필요하다 — 그 가정은
결과에 명시되고, 계수 등재 판정의 전제로 기록된다.

실행 (한 번만, 산출은 %TEMP% 아래):

    & .\\.venv-win\\Scripts\\python.exe -B -X utf8 scripts/analysis/rs_leadlag_study.py \\
        --out %TEMP%\\s10_rs_leadlag

읽기 전용: 데이터셋 디렉터리와 코드만 읽고, 쓰는 것은 ``--out`` 아래의 JSON 과 trial 원장
sqlite 뿐이다(운영 store·config·.env·봇 무접촉).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]
SOURCE_ROOT = REPO_ROOT / "00_auto_trade" / "src"
if str(SOURCE_ROOT) not in sys.path:
    sys.path.insert(0, str(SOURCE_ROOT))

from auto_trade.research.learn.acceptance import (  # noqa: E402
    ACCEPTANCE_GATES,
    AcceptanceSpec,
    evaluate_partial_acceptance,
)
from auto_trade.research.learn.cross_symbol_predictive import (  # noqa: E402
    MOMENT_CORRELATION,
    BootstrapInterval,
    CrossSection,
    CrossSymbolRefused,
    MomentUnit,
    build_cross_sections,
    cross_sectional_ic,
    family_alpha,
    lagged_correlation_grid,
    moment_block_ci,
    pooled_signal_slope,
    residualize_common_beta,
    require_regular_coordinates,
    section_rank_correlation,
    synchronized_step_returns,
)
from auto_trade.research.learn.paired_block import BLOCK_LENGTH_RULE, DEFAULT_ALPHA, default_block_length  # noqa: E402
from auto_trade.research.learn.trials import (  # noqa: E402
    TRIAL_MODE_RESEARCH,
    Campaign,
    SqliteTrialLedger,
    TrialRecord,
)
from auto_trade.market_data.indicators import RANGE_VOL_PERIOD, build_range_vol_facts  # noqa: E402
from auto_trade.market_data.market_view import (  # noqa: E402
    ANCHOR_SYMBOL,
    BIAS_NEUTRAL,
    RS_HORIZON_BARS,
    MarketViewInput,
    relative_strength,
)
# 수익 공식은 라이브 모듈의 것을 **그대로** 부른다(재발명 금지, 0-A). private 이름이지만
# 이것이 ``build_market_view_input`` 이 쓰는 유일한 수익 정의이고, 여기서 다시 적으면 두 벌이 된다.
from auto_trade.market_data.market_view import _closed_return  # noqa: E402
from auto_trade.market_data.models import CandleBar, MarketRegime  # noqa: E402
from auto_trade.research.replay.loader import load_dataset  # noqa: E402
from auto_trade.research.replay.dataset import DatasetSpec, FileStatus  # noqa: E402
from auto_trade.research.replay.transport import KLINES_SERIES, SeriesKey  # noqa: E402
from auto_trade.risk.joint_allocation import conditional_mu_adjustment  # noqa: E402

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)
DEFAULT_SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT")
CAMPAIGN_ID = "s10_family3_rs_vs_leadlag"
#: 꼬리 분위수를 해상할 최소 재표본 수 = 20 / α. 그보다 적으면 하한이 난수 몇 개에 걸린다.
TAIL_TARGET = 20

#: H_RS 지평 격자 (닫힌 H1 봉 수). 라이브 RS 지평은 (1, 4) 이고(``RS_HORIZON_BARS``), 그것을
#: **포함해** 위아래로 편 격자다 — 어느 지평에서 관계가 서는지는 측정 결과이지 선택이 아니다.
DEFAULT_RS_HORIZONS = (1, 2, 4, 8, 12, 24)

#: H_LL interval → (스텝, lag 격자). k=0 은 잔차 구성상 0 이라 **진단 칸**이고 시험 수에 안 든다.
DEFAULT_LAG_GRID: Mapping[str, Tuple[int, ...]] = {
    "1m": (0, 1, 2, 5, 10),
    "5m": (0, 1, 3, 6, 12),
    "15m": (0, 1, 2, 4, 8),
    "1h": (0, 1, 2, 4, 8),
}
INTERVAL_STEP: Mapping[str, timedelta] = {
    "1m": timedelta(minutes=1),
    "5m": timedelta(minutes=5),
    "15m": timedelta(minutes=15),
    "1h": timedelta(hours=1),
}
#: interval 별 stage-1 재표본 기본값. 실제 횟수는 양측 분할 뒤의 꼬리 해상도까지 올린다.
DEFAULT_LL_RESAMPLES: Mapping[str, int] = {
    "1m": 3000,
    "5m": 2000,
    "15m": 4000,
    "1h": 10000,
}


def _utc(milliseconds: int) -> datetime:
    """ms epoch -> aware UTC (부동소수 나눗셈 없이 — 좌표가 정확히 봉 경계에 앉아야 한다)."""
    return EPOCH + timedelta(milliseconds=int(milliseconds))


def _rss_mb() -> Optional[float]:
    try:
        import psutil
    except ImportError:  # pragma: no cover - 진단 필드일 뿐 계산 경로가 아니다
        return None
    return round(psutil.Process(os.getpid()).memory_info().rss / 2**20, 1)


@dataclass(frozen=True)
class DatasetHandle:
    symbol: str
    directory: Path
    dataset_id: str
    digest: str
    start_date: str
    end_date: str
    present_files: int
    missing_files: int


def _discover_datasets(root: Path, symbols: Sequence[str]) -> Tuple[DatasetHandle, ...]:
    """심볼별로 **가장 긴 창**의 데이터셋 디렉터리를 고른다(사람이 고르지 않게)."""
    handles: List[DatasetHandle] = []
    for symbol in symbols:
        candidates = sorted(root.glob(f"{symbol}_*"))
        best: Optional[DatasetHandle] = None
        for directory in candidates:
            manifest_path = directory / "manifest.json"
            if not manifest_path.is_file():
                continue
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            files = manifest.get("files", [])
            present = sum(1 for entry in files if entry.get("status") == "present")
            handle = DatasetHandle(
                symbol=symbol,
                directory=directory,
                dataset_id=manifest["dataset_id"],
                digest=manifest["digest"],
                start_date=manifest["start_date"],
                end_date=manifest["end_date"],
                present_files=present,
                missing_files=len(files) - present,
            )
            if best is None or handle.start_date < best.start_date:
                best = handle
        if best is None:
            raise SystemExit(f"no dataset for {symbol} under {root}")
        handles.append(best)
    return tuple(handles)


def _kline_rows(loaded, symbol: str, interval: str):
    """klines 행 — ``provider`` 캐시를 쓰지 않고 만들어 **호출자가 바로 버린다**.

    ``LoadedDataset.provider`` 는 만든 행을 붙들고(지연 로딩의 캐시), 5 년 1 분봉은 그 자체로
    수백 MB 다. 여기서는 필요한 칸(close_time·OHLC)만 뽑고 원행을 놓아주면 되므로
    ``bar_close_times`` 와 같은 방식으로 빌더를 직접 부른다.
    """
    builder = loaded.builders.get(SeriesKey(KLINES_SERIES, symbol, interval))
    if builder is None:
        raise SystemExit(f"{symbol} dataset has no klines @{interval}")
    return builder()


def _closes(rows) -> List[Tuple[datetime, float]]:
    return [(_utc(row[6]), float(row[4])) for row in rows]


def _bars(rows) -> List[CandleBar]:
    return [
        CandleBar(
            open_time=_utc(row[0]),
            close_time=_utc(row[6]),
            open=float(row[1]),
            high=float(row[2]),
            low=float(row[3]),
            close=float(row[4]),
            volume=float(row[5]),
        )
        for row in rows
    ]


def _market_view_inputs(
    bars: Sequence[CandleBar], symbol: str
) -> Dict[datetime, MarketViewInput]:
    """봉마다 그 시점의 ``MarketViewInput`` — **그 봉 이하의 마감봉만** 읽는다.

    ``gk_vol`` 은 ``build_range_vol_facts`` 가 창의 마지막 ``RANGE_VOL_PERIOD`` 봉만 쓰므로
    정확히 그만큼을 넘긴다(값은 더 긴 창을 줄 때와 같다). 수익은 라이브의
    ``_closed_return`` 그대로. 창 안에 **한 봉이라도 결측**이면(연속 close_time 간격이 한
    캐이던스가 아니면) 그 좌표는 기권한다 — 결측을 건너뛴 창은 다른 시장시간을 덮는다.
    """
    horizon = max(RS_HORIZON_BARS)
    span = max(RANGE_VOL_PERIOD, horizon + 1)
    step = timedelta(hours=1)
    out: Dict[datetime, MarketViewInput] = {}
    for position in range(span - 1, len(bars)):
        window = bars[position - span + 1 : position + 1]
        contiguous = all(
            window[index + 1].close_time - window[index].close_time == step
            for index in range(len(window) - 1)
        )
        if not contiguous:
            continue
        gk_vol = build_range_vol_facts(window[-RANGE_VOL_PERIOD:]).gk_vol
        if gk_vol is not None and (not math.isfinite(gk_vol) or gk_vol <= 0.0):
            gk_vol = None  # build_market_view_input의 분모 계약과 동일
        closes = [bar.close for bar in window]
        returns = {}
        for bar_count in RS_HORIZON_BARS:
            value = _closed_return(closes, bar_count)
            if value is not None:
                returns[bar_count] = value
        coordinate = window[-1].close_time
        out[coordinate] = MarketViewInput(
            symbol=symbol,
            observed_at=coordinate,
            # 이 러너는 레짐·구조·플로우를 재구성하지 않는다(범위 밖 — 모듈 docstring).
            # ``relative_strength`` 는 이 세 축을 읽지 않으므로 RS 순위는 영향을 받지 않는다.
            regime=MarketRegime.RANGE,
            h1_close_time=coordinate,
            h1_returns=returns,
            gk_vol=gk_vol,
            h1_structure=None,
            h4_structure=None,
            h1_delta_z=None,
            h1_delta_ratio=None,
        )
    return out


def _orientation_signals(
    inputs_by_symbol: Mapping[str, Mapping[datetime, MarketViewInput]],
    *,
    anchor: str,
    coordinates: Sequence[datetime],
) -> Tuple[Dict[datetime, Dict[str, float]], Dict[str, int]]:
    """좌표마다 라이브 RS 순위를 재계산하고, 06 이 곱하는 방향 점수로 바꾼다."""
    signals: Dict[datetime, Dict[str, float]] = {}
    reasons: Dict[str, int] = {}
    for coordinate in coordinates:
        inputs = {
            symbol: series[coordinate]
            for symbol, series in inputs_by_symbol.items()
            if coordinate in series
        }
        if anchor not in inputs:
            reasons["anchor_absent"] = reasons.get("anchor_absent", 0) + 1
            continue
        ranks, rank_reasons = relative_strength(inputs, anchor_symbol=anchor)
        for reason in rank_reasons:
            head = reason.split(":", 1)[0]
            reasons[head] = reasons.get(head, 0) + 1
        if not ranks:
            continue
        section = {}
        for symbol in ranks:
            # tilt_r=1.0 -> 06 이 계수에 곱하는 방향 점수 자체가 나온다(사상 재구현 금지).
            section[symbol] = conditional_mu_adjustment(
                symbol=symbol,
                side="long",
                btc_bias=BIAS_NEUTRAL,
                anchor_symbol=anchor,
                rs_rank=ranks,
                tilt_r=1.0,
            )
        if len(section) >= 2:
            signals[coordinate] = section
    return signals, reasons


def _symbol_correlation(
    sections: Sequence[CrossSection],
    symbol: str,
    *,
    alpha: float,
    resamples: int,
    seed: int,
) -> BootstrapInterval:
    """한 심볼의 (방향점수, 이후 초과수익) 상관 — 시점이 재표본 단위."""
    units: List[MomentUnit] = []
    coordinates: List[datetime] = []
    for section in sections:
        for reading in section.readings:
            if reading.symbol != symbol:
                continue
            x = reading.signal
            y = reading.forward
            coordinates.append(section.coordinate)
            units.append(
                MomentUnit(
                    count=1.0, sum_x=x, sum_y=y, sum_xx=x * x, sum_yy=y * y, sum_xy=x * y
                )
            )
    require_regular_coordinates(coordinates, step=INTERVAL_STEP["1h"])
    return moment_block_ci(
        units,
        statistic=MOMENT_CORRELATION,
        alpha=alpha,
        resamples=resamples,
        seed=seed,
    )


def _digest(payload: object) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    ).hexdigest()


def _code_digest() -> str:
    """러너 + 호출하는 관측/위험/통계/로더를 포함한 소스 내용 정체."""
    from auto_trade.research.replay.driver import runtime_source_content_digest

    return _digest({
        "runner": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "runtime": runtime_source_content_digest(SOURCE_ROOT / "auto_trade"),
    })


def _manifest_coverage(manifest, intervals: Sequence[str]) -> Dict[str, object]:
    """정본 DatasetSpec.plan과 비교: manifest에 행조차 없는 파티션도 결측이다."""
    planned = DatasetSpec(
        symbol=manifest.symbol, start_date=manifest.start_date, end_date=manifest.end_date,
        intervals=tuple(sorted(set(intervals) | {"1h"})),
    ).plan()
    actual = {entry.relative_path: entry for entry in manifest.files}
    coverage = {}
    for interval in sorted(set(intervals) | {"1h"}):
        expected = [entry for entry in planned if entry.series == KLINES_SERIES and entry.interval == interval]
        unlisted = [entry.relative_path for entry in expected if entry.relative_path not in actual]
        declared_missing = [entry.relative_path for entry in expected
                            if entry.relative_path in actual and actual[entry.relative_path].status is not FileStatus.PRESENT]
        coverage[interval] = {
            "expected_partitions": len(expected),
            "present_partitions": len(expected) - len(unlisted) - len(declared_missing),
            "unlisted_partitions": unlisted,
            "declared_missing_partitions": declared_missing,
            "complete": not unlisted and not declared_missing,
        }
    return coverage


def _used_coverage(coordinates: Sequence[datetime], *, step: timedelta) -> Dict[str, object]:
    ordered = sorted(set(coordinates))
    expected = int((ordered[-1] - ordered[0]) / step) + 1 if ordered else 0
    return {
        "window_start": ordered[0].isoformat() if ordered else None,
        "window_end": ordered[-1].isoformat() if ordered else None,
        "coordinates": len(ordered),
        "missing_coordinates": expected - len(ordered),
        "step_seconds": step.total_seconds(),
        "calendar_days": _calendar_days(ordered, step=step),
    }


def _gap_reason(coordinates: Sequence[datetime], *, step: timedelta) -> Optional[str]:
    try:
        require_regular_coordinates(coordinates, step=step)
    except CrossSymbolRefused as exc:
        return str(exc)
    return None


def _refused_interval(*, n: int, alpha: float, resamples: int, seed: int, reason: str) -> Dict[str, object]:
    document = BootstrapInterval(
        point=None, lower=None, upper=None, n=n, n_eff=0.0,
        block_length=default_block_length(n), block_length_rule=BLOCK_LENGTH_RULE,
        resamples=resamples, resamples_used=0, seed=seed, alpha=alpha, degenerate=True,
    ).as_document()
    document.update(disposition="INCONCLUSIVE", refusal=reason)
    return document


def _bootstrap_document(
    measure: Callable[[], BootstrapInterval], *, coordinates: Sequence[datetime],
    step: timedelta, alpha: float, resamples: int, seed: int,
) -> Dict[str, object]:
    """예상된 시계 결측만 해당 측정의 기권으로 남긴다; 다른 계약 오류는 전파한다."""
    reason = _gap_reason(coordinates, step=step)
    document = (
        _refused_interval(n=len(coordinates), alpha=alpha, resamples=resamples, seed=seed, reason=reason)
        if reason else measure().as_document()
    )
    document["available_coverage"] = _used_coverage(coordinates, step=step)
    document["used_coverage"] = _used_coverage([] if reason else coordinates, step=step)
    return document


def _refused_lag_grid(*, lags, n, alpha, resamples, seed, reason) -> List[Dict[str, object]]:
    return [
        {"lag": lag, **_refused_interval(n=max(0, n - lag), alpha=alpha,
                                        resamples=resamples, seed=seed + lag, reason=reason)}
        for lag in lags
    ]


def _full_period_coverage(handles, coverages, manifest_coverage) -> bool:
    """선언 창은 비교 기준일 뿐; 각 실제 사용 창이 전부 덮었을 때만 True."""
    start = max(datetime.fromisoformat(handle.start_date).replace(tzinfo=timezone.utc) for handle in handles)
    end = min(datetime.fromisoformat(handle.end_date).replace(tzinfo=timezone.utc) for handle in handles) + timedelta(days=1)
    return all(entry["complete"] for coverage in manifest_coverage.values() for entry in coverage.values()) and all(
        coverage["coordinates"] > 0 and coverage["missing_coordinates"] == 0
        # 좌표는 봉 끝(-1ms): 그 봉의 시작부터 사용 노출에 포함한다.
        and datetime.fromisoformat(coverage["window_start"]) - timedelta(seconds=coverage["step_seconds"]) < start
        and datetime.fromisoformat(coverage["window_end"]) + timedelta(milliseconds=1) >= end
        for coverage in coverages
    )


def _config_payload(args, *, symbols, anchor, intervals, rs_resamples, ll_resamples) -> Dict[str, object]:
    return {
        "alpha": args.alpha,
        "rs_horizons": list(DEFAULT_RS_HORIZONS),
        "rs_resamples": rs_resamples,
        "lag_grid": {name: list(DEFAULT_LAG_GRID[name]) for name in intervals},
        "ll_resamples": ll_resamples,
        "minute_window_days": args.minute_window_days,
        "seed": args.seed,
        "symbols": list(symbols),
        "anchor": anchor,
        "max_coordinates": args.max_coordinates,
        "stage2_block_draw_budget": float(args.stage2_block_draw_budget),
        "ll_tails": 2,
        "rs_alternative": "greater",
    }


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--datasets-root",
        default=str(REPO_ROOT / "data" / "replay" / "datasets"),
        help="아카이브 데이터셋 루트 (읽기 전용)",
    )
    parser.add_argument("--out", required=True, help="산출 디렉터리 (%%TEMP%% 아래)")
    parser.add_argument("--symbols", default=",".join(DEFAULT_SYMBOLS))
    parser.add_argument("--anchor", default=ANCHOR_SYMBOL)
    parser.add_argument("--seed", type=int, default=20260909)
    parser.add_argument("--alpha", type=float, default=DEFAULT_ALPHA)
    parser.add_argument("--rs-resamples", type=int, default=10000)
    parser.add_argument(
        "--minute-window-days",
        type=int,
        default=180,
        help="1m 격자의 창 길이(일). 전 구간 1m 패널은 이 기기의 가용 RAM 을 넘는다 — "
        "축소 사유를 결과에 싣는다.",
    )
    parser.add_argument(
        "--intervals",
        default="1h,15m,5m,1m",
        help="H_LL 이 볼 interval 들 (쉼표 구분)",
    )
    parser.add_argument(
        "--max-coordinates",
        type=int,
        default=0,
        help="스모크용 상한 (0 = 무제한) — H_RS 좌표 수와 H_LL 패널 행 수를 최신 N 개로 자른다. "
        "0 이 아닌 값으로 낸 산출은 연구 결과가 아니라 배선 확인이다(창이 결과에 그렇게 실린다).",
    )
    parser.add_argument(
        "--stage2-block-draw-budget",
        type=float,
        default=1.2e9,
        help="family α 재확인(stage 2)에 쓸 블록 추첨 총량 상한. 초과하는 칸은 "
        "'해상 불가'로 정직하게 남는다.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    started = time.time()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    symbols = tuple(symbol.strip().upper() for symbol in args.symbols.split(",") if symbol.strip())
    anchor = args.anchor.strip().upper()
    if anchor not in symbols:
        raise SystemExit("anchor must be one of --symbols")
    intervals = tuple(name.strip() for name in args.intervals.split(",") if name.strip())
    for interval in intervals:
        if interval not in DEFAULT_LAG_GRID:
            raise SystemExit(f"no declared lag grid for interval {interval}")
    if not intervals or len(set(intervals)) != len(intervals):
        raise SystemExit("--intervals must be non-empty and unique")
    if args.max_coordinates < 0 or not math.isfinite(args.stage2_block_draw_budget) or args.stage2_block_draw_budget < 0:
        raise SystemExit("coordinate cap and stage2 budget must be finite and non-negative")
    code_digest = _code_digest()

    handles = _discover_datasets(Path(args.datasets_root), symbols)
    peak_rss = _rss_mb()
    # 데이터셋은 **한 번만** 연다: ``load_dataset`` 이 전 파티션의 sha256 을 재대조하므로
    # (게이트④) 심볼·interval 마다 다시 열면 그 검증만 수십 분이 된다. 열린 객체는 행이 아니라
    # 빌더를 들고 있어 메모리는 평평하다.
    loaded_datasets = {}
    manifest_coverage = {}
    for handle in handles:
        opened = time.time()
        loaded_datasets[handle.symbol] = load_dataset(handle.directory)
        manifest_coverage[handle.symbol] = _manifest_coverage(loaded_datasets[handle.symbol].manifest, intervals)
        print(
            f"[load] {handle.dataset_id} verified in {round(time.time() - opened, 1)}s "
            f"(present={handle.present_files} missing={handle.missing_files})",
            flush=True,
        )

    def _track() -> None:
        nonlocal peak_rss
        current = _rss_mb()
        if current is not None and (peak_rss is None or current > peak_rss):
            peak_rss = current

    # ── H_RS: 라이브 RS 공식 재계산 ────────────────────────────────────────────────────
    inputs_by_symbol: Dict[str, Dict[datetime, MarketViewInput]] = {}
    closes_h1: Dict[str, Dict[datetime, float]] = {}
    for handle in handles:
        rows = _kline_rows(loaded_datasets[handle.symbol], handle.symbol, "1h")
        bars = _bars(rows)
        del rows
        closes_h1[handle.symbol] = {bar.close_time: bar.close for bar in bars}
        inputs_by_symbol[handle.symbol] = _market_view_inputs(bars, handle.symbol)
        del bars
        _track()
        print(
            f"[h_rs] {handle.symbol}: {len(inputs_by_symbol[handle.symbol])} rankable H1 coordinates",
            flush=True,
        )

    common = sorted(
        set.intersection(*(set(series) for series in inputs_by_symbol.values()))
    )
    if args.max_coordinates:
        common = common[-args.max_coordinates :]
    signals, rank_reasons = _orientation_signals(
        inputs_by_symbol, anchor=anchor, coordinates=common
    )
    _track()
    print(f"[h_rs] common coordinates={len(common)} signalled={len(signals)}", flush=True)

    rs_family = family_alpha(args.alpha, len(DEFAULT_RS_HORIZONS))
    rs_resamples = max(args.rs_resamples, math.ceil(TAIL_TARGET / rs_family))
    horizons_document: List[Dict[str, object]] = []
    for index, horizon_bars in enumerate(DEFAULT_RS_HORIZONS):
        sections = build_cross_sections(
            signals,
            closes_h1,
            anchor_symbol=anchor,
            horizon=timedelta(hours=horizon_bars),
        )
        ic_coordinates = [section.coordinate for section in sections if section_rank_correlation(section) is not None]
        ic = _bootstrap_document(
            lambda: cross_sectional_ic(sections, alpha=rs_family, resamples=rs_resamples,
                                       seed=args.seed + index, step=INTERVAL_STEP["1h"]),
            coordinates=ic_coordinates, step=INTERVAL_STEP["1h"],
            alpha=rs_family, resamples=rs_resamples, seed=args.seed + index,
        )
        slope = _bootstrap_document(
            lambda: pooled_signal_slope(sections, alpha=rs_family, resamples=rs_resamples,
                                        seed=args.seed + 100 + index, step=INTERVAL_STEP["1h"]),
            coordinates=[section.coordinate for section in sections], step=INTERVAL_STEP["1h"],
            alpha=rs_family, resamples=rs_resamples, seed=args.seed + 100 + index,
        )
        per_symbol = {
            symbol: _bootstrap_document(
                lambda: _symbol_correlation(sections, symbol, alpha=rs_family,
                                            resamples=rs_resamples, seed=args.seed + 200 + index * 10 + position),
                coordinates=[section.coordinate for section in sections
                             if any(reading.symbol == symbol for reading in section.readings)],
                step=INTERVAL_STEP["1h"], alpha=rs_family, resamples=rs_resamples,
                seed=args.seed + 200 + index * 10 + position,
            )
            for position, symbol in enumerate(symbols)
            if symbol != anchor
        }
        horizons_document.append(
            {
                "horizon_bars": horizon_bars,
                "horizon": f"{horizon_bars}h",
                "sections": len(sections),
                "used_coverage": ic["used_coverage"],
                "available_coverage": ic["available_coverage"],
                "live_rs_horizon": horizon_bars in RS_HORIZON_BARS,
                "ic": ic,
                "pooled_slope_return_per_orientation": slope,
                "per_symbol_correlation": per_symbol,
            }
        )
        _track()
        print(
            f"[h_rs] h={horizon_bars}h sections={len(sections)} "
            f"ic={ic['point']} lcb={ic['lower']} refusal={ic.get('refusal', '-')}",
            flush=True,
        )

    # ── H_LL: 공통 beta 제거 + lag 격자 ────────────────────────────────────────────────
    ll_tested_cells = sum(
        len([lag for lag in DEFAULT_LAG_GRID[interval] if lag > 0]) * (len(symbols) - 1)
        for interval in intervals
    )
    ll_family = family_alpha(args.alpha, ll_tested_cells, tails=2)
    ll_stage1_alpha = family_alpha(args.alpha, 1, tails=2)
    ll_resamples = {name: max(DEFAULT_LL_RESAMPLES[name], math.ceil(TAIL_TARGET / ll_stage1_alpha))
                    for name in intervals}
    #: family α 의 꼬리를 해상하려면 이만큼의 재표본이 필요하다 (20 / α — 상수가 아니라 유도).
    stage2_resamples = math.ceil(TAIL_TARGET / ll_family)
    #: 리스트로 드는 이유 = 루프 안에서 깎이는 남은 예산(블록 추첨 총량)이다.
    stage2_budget = [float(args.stage2_block_draw_budget)]
    intervals_document: List[Dict[str, object]] = []
    survivors: List[Dict[str, object]] = []
    for interval in intervals:
        step = INTERVAL_STEP[interval]
        window_note = "full_common_window"
        floor: Optional[datetime] = None
        if interval == "1m" and args.minute_window_days > 0:
            window_note = f"most_recent_{args.minute_window_days}d(RAM)"
        closes_by_symbol: Dict[str, List[Tuple[datetime, float]]] = {}
        for handle in handles:
            rows = _kline_rows(loaded_datasets[handle.symbol], handle.symbol, interval)
            series = _closes(rows)
            del rows
            if interval == "1m" and args.minute_window_days > 0 and series:
                floor = series[-1][0] - timedelta(days=args.minute_window_days)
                series = [item for item in series if item[0] >= floor]
            closes_by_symbol[handle.symbol] = series
            _track()
        coordinates, rows = synchronized_step_returns(
            closes_by_symbol, symbols=symbols, step=step
        )
        del closes_by_symbol
        if args.max_coordinates:
            coordinates = coordinates[-args.max_coordinates :]
            rows = rows[-args.max_coordinates :]
            window_note = f"{window_note}+smoke_cap_{args.max_coordinates}"
        gap_reason = _gap_reason(coordinates, step=step)
        _track()
        print(
            f"[h_ll] {interval}: panel rows={len(rows)} "
            f"{coordinates[0].isoformat() if coordinates else '-'} .. "
            f"{coordinates[-1].isoformat() if coordinates else '-'} rss={_rss_mb()}MB",
            flush=True,
        )
        anchor_index = symbols.index(anchor)
        anchor_column = [row[anchor_index] for row in rows]
        lags = DEFAULT_LAG_GRID[interval]
        resamples = ll_resamples[interval]
        symbol_documents: Dict[str, object] = {}
        for position, symbol in enumerate(symbols):
            if symbol == anchor:
                continue
            if gap_reason:
                symbol_documents[symbol] = {
                    "beta": None, "disposition": "INCONCLUSIVE", "refusal": gap_reason,
                    "residual_lags": _refused_lag_grid(lags=lags, n=len(rows), alpha=ll_stage1_alpha,
                        resamples=resamples, seed=args.seed + 1000 + position, reason=gap_reason),
                    "raw_lags_diagnostic": _refused_lag_grid(lags=lags, n=len(rows), alpha=ll_stage1_alpha,
                        resamples=resamples, seed=args.seed + 2000 + position, reason=gap_reason),
                }
                continue
            column = [row[position] for row in rows]
            fit = residualize_common_beta(anchor_column, column)
            if fit is None:
                symbol_documents[symbol] = {"beta": None, "lags": [], "refusal": "degenerate_window"}
                continue
            grid = lagged_correlation_grid(
                anchor_column,
                fit.residuals,
                lags=lags,
                alpha=ll_stage1_alpha,
                resamples=resamples,
                seed=args.seed + 1000 + position,
                coordinates=coordinates, step=step,
            )
            raw_grid = lagged_correlation_grid(
                anchor_column,
                column,
                lags=lags,
                alpha=ll_stage1_alpha,
                resamples=resamples,
                seed=args.seed + 2000 + position,
                coordinates=coordinates, step=step,
            )
            symbol_documents[symbol] = {
                "beta": fit.beta,
                "residual_lags": [reading.as_document() for reading in grid],
                "raw_lags_diagnostic": [reading.as_document() for reading in raw_grid],
            }
            for reading in grid:
                if reading.lag == 0 or not reading.interval.excludes_zero:
                    continue
                # STAGE 2 — screening을 통과한 칸만 family α로 재측정한다.
                # seed/재표본 수가 달라 구간 중첩은 보장되지 않는다. screening은 보수적으로
                # 발견을 놓칠 수 있으며, 통과하지 않은 칸을 family 기각으로 부르지 않는다.
                entry = {
                    "interval": interval,
                    "symbol": symbol,
                    "lag": reading.lag,
                    "stage1": reading.interval.as_document(),
                    "family_alpha": ll_family,
                    "required_resamples": stage2_resamples,
                }
                blocks = math.ceil(
                    reading.interval.n / max(1, reading.interval.block_length)
                )
                cost = float(stage2_resamples * blocks)
                if cost > stage2_budget[0]:
                    entry["estimated_block_draws"] = cost
                    entry["verdict"] = "family_resolution_unavailable_within_budget"
                    survivors.append(entry)
                    continue
                stage2_budget[0] -= cost
                confirmed = lagged_correlation_grid(
                    anchor_column,
                    fit.residuals,
                    lags=[reading.lag],
                    alpha=ll_family,
                    resamples=stage2_resamples,
                    seed=args.seed + 3000 + position,
                    coordinates=coordinates, step=step,
                )[0]
                entry["estimated_block_draws"] = cost
                entry["stage2"] = confirmed.interval.as_document()
                entry["verdict"] = (
                    "family_significant"
                    if confirmed.interval.excludes_zero
                    else "not_significant_after_family_correction"
                )
                survivors.append(entry)
                print(
                    f"[h_ll] stage2 {interval} {symbol} k={reading.lag} -> {entry['verdict']}",
                    flush=True,
                )
            _track()
            print(
                f"[h_ll] {interval} {symbol} beta={round(fit.beta, 4)} "
                f"stage1_significant={[r.lag for r in grid if r.lag > 0 and r.interval.excludes_zero]}",
                flush=True,
            )
        intervals_document.append(
            {
                "interval": interval,
                "step_seconds": step.total_seconds(),
                "window": window_note,
                "window_start": coordinates[0].isoformat() if coordinates else None,
                "window_end": coordinates[-1].isoformat() if coordinates else None,
                "panel_rows": len(rows),
                "available_coverage": _used_coverage(coordinates, step=step),
                "used_coverage": _used_coverage([] if gap_reason else coordinates[max(lags):], step=step),
                "disposition": "INCONCLUSIVE" if gap_reason else "COMPUTED",
                "refusal": gap_reason,
                "lag_grid": list(lags),
                "stage1_resamples": resamples,
                "symbols": symbol_documents,
            }
        )
        del rows, coordinates, anchor_column

    verdict = _coefficient_verdict(horizons_document, rs_family)
    spec = AcceptanceSpec.stage_one_default()
    consumed = sorted({gate.metric_field for gate in ACCEPTANCE_GATES})
    used_coverages = [entry["used_coverage"] for entry in horizons_document + intervals_document]
    produced = {
        "calendar_days": min(coverage["calendar_days"] for coverage in used_coverages),
        "n_eff": _decision_n_eff(horizons_document),
    }
    partial = evaluate_partial_acceptance(
        spec,
        produced,
        unproduced=[name for name in consumed if name not in produced],
    )

    config_payload = _config_payload(args, symbols=symbols, anchor=anchor,
                                     intervals=intervals, rs_resamples=rs_resamples, ll_resamples=ll_resamples)
    data_payload = [
        {
            "dataset_id": handle.dataset_id,
            "digest": handle.digest,
            "start_date": handle.start_date,
            "end_date": handle.end_date,
            "present_files": handle.present_files,
            "missing_files": handle.missing_files,
            "required_kline_coverage": manifest_coverage[handle.symbol],
        }
        for handle in handles
    ]
    document = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "elapsed_seconds": round(time.time() - started, 1),
        "peak_rss_mb": peak_rss,
        "config": config_payload,
        "datasets": data_payload,
        "scope": {
            "smoke_only": args.max_coordinates > 0,
            "full_period_coverage": args.max_coordinates == 0 and _full_period_coverage(
                handles, used_coverages, manifest_coverage,
            ),
            "measures": "RS rank branch of the conditional tilt only",
            "excludes": "btc_bias branch (needs the O5 regime / H4 structure / taker organs)",
            "peers_in_study": len(symbols) - 1,
            "peers_live": 4,
            "bnb_absent": "BNBUSDT has no archive dataset; live universe has 5 symbols",
        },
        "h_rs": {
            "alternative": "greater; upper bounds and per-symbol correlations are diagnostic",
            "grid_size": len(DEFAULT_RS_HORIZONS),
            "family_alpha": rs_family,
            "resamples": rs_resamples,
            "common_coordinates": len(common),
            "signalled_coordinates": len(signals),
            "rank_exclusion_reasons": rank_reasons,
            "horizons": horizons_document,
        },
        "h_ll": {
            "tested_cells": ll_tested_cells,
            "family_alpha": ll_family,
            "stage1_alpha": ll_stage1_alpha,
            "tails": 2,
            "alpha_rule": "per-tail alpha = total alpha / (tested cells * 2)",
            "diagnostic_lag_zero": "residual vs contemporaneous anchor is 0 by construction",
            "stage2_resamples": stage2_resamples,
            "stage2_block_draw_budget": float(args.stage2_block_draw_budget),
            "stage2_block_draws_left": stage2_budget[0],
            "intervals": intervals_document,
            "stage1_survivors": survivors,
        },
        "verdict": verdict,
        "acceptance": {
            "spec_digest": spec.digest,
            "disposition": partial.disposition.value,
            "reasons": list(partial.reasons),
            "produced": produced,
        },
    }
    if _code_digest() != code_digest:
        raise RuntimeError("study source changed during run; refusing stale result identity")
    document["digests"] = {
        "code": code_digest,
        "data": _digest(data_payload),
        "config": _digest(config_payload),
    }

    trials = _record_trials(out_dir, document, spec)
    document["trials"] = trials

    output_path = _write_result(out_dir, document, spec)
    print(f"\nwrote {output_path}", flush=True)
    print(json.dumps(verdict, indent=2, ensure_ascii=False), flush=True)
    return 0


def _calendar_days(coordinates: Sequence[datetime], *, step: timedelta) -> int:
    """실제로 사용한 고유 관측의 cadence 노출을 일수로 내림; 선언 기간·공백은 세지 않는다."""
    return int(len(set(coordinates)) * step / timedelta(days=1))


def _decision_n_eff(horizons: Sequence[Mapping[str, object]]) -> float:
    """판정을 지배하는 축(라이브 RS 지평 중 가장 짧은 것)의 n_eff."""
    for entry in horizons:
        if entry.get("live_rs_horizon"):
            return float(entry["ic"]["n_eff"])  # type: ignore[index]
    return 0.0


def _coefficient_verdict(
    horizons: Sequence[Mapping[str, object]], family: float
) -> Dict[str, object]:
    """``allocation.conditional_tilt_r`` 를 채울 수 있는가 — 측정값이 아니면 0.0 유지.

    관문 셋(전부 통과해야 등재):

    1. IC 의 **family-보정 하한 > 0** 인 지평이 있다.
    2. 그 지평이 라이브 RS 지평(``RS_HORIZON_BARS`` = 1·4 H1 봉)과 정합한다 — 다른 지평에서만
       서는 관계는 지금의 소비 시점(매 스캔 틱의 μ 조정)과 다른 주장이다.
    3. 그 지평의 풀링 기울기도 하한 > 0 이다(부호가 IC 와 같아야 스케일을 읽을 수 있다).

    셋을 다 통과해도 남는 단위 문제는 별도로 보고한다: 기울기는 **가격 분수/방향점수** 이고
    다이얼은 **R/방향점수** 라, ``tilt_r = slope / risk_unit_fraction`` 의 분모가 필요하다.
    """
    qualifying = []
    for entry in horizons:
        ic = entry["ic"]  # type: ignore[index]
        slope = entry["pooled_slope_return_per_orientation"]  # type: ignore[index]
        ic_positive = (
            ic.get("resolution_sufficient", False) and not ic["degenerate"] and ic["lower"] is not None and ic["lower"] > 0.0
        )
        slope_positive = (
            slope.get("resolution_sufficient", False) and not slope["degenerate"] and slope["lower"] is not None and slope["lower"] > 0.0
        )
        if ic_positive and entry["live_rs_horizon"] and slope_positive:
            qualifying.append(
                {
                    "horizon": entry["horizon"],
                    "ic_lower": ic["lower"],
                    "slope_point": slope["point"],
                    "slope_lower": slope["lower"],
                    "n_eff": ic["n_eff"],
                }
            )
    if not qualifying:
        return {
            "conditional_tilt_r": 0.0,
            "disposition": "INCONCLUSIVE",
            "family_alpha": family,
            "reason": "no live-RS horizon carries an IC lower bound above zero at the "
            "family-corrected alpha; an unmeasured effect stays 0.0 (0-A)",
            "qualifying_horizons": [],
        }
    return {
        "conditional_tilt_r": 0.0,
        "disposition": "MEASURED_SCALE_PENDING_UNIT_CONVERSION",
        "family_alpha": family,
        "reason": "IC and pooled slope both clear zero on a live RS horizon, but the slope is "
        "in price-fraction per orientation unit while the dial is in R; the missing denominator "
        "is the leg risk_unit_fraction (|entry-stop|/entry), which this archive-only sample does "
        "not carry",
        "qualifying_horizons": qualifying,
    }


def _result_identity(document: Mapping[str, object], spec: AcceptanceSpec) -> str:
    return _digest({"digests": document["digests"], "acceptance_spec": spec.digest})


def _write_result(out_dir: Path, document: Dict[str, object], spec: AcceptanceSpec) -> Path:
    """정체별 불변 산출. 같은 정체도 덮어쓰지 않고 명시적으로 거절한다."""
    document["result_id"] = _result_identity(document, spec)
    path = out_dir / f"rs_leadlag_study_{document['result_id']}.json"
    with path.open("x", encoding="utf-8") as output:
        json.dump(document, output, indent=2, sort_keys=True, ensure_ascii=False)
    return path


def _record_trials(
    out_dir: Path, document: Mapping[str, object], spec: AcceptanceSpec
) -> List[Dict[str, object]]:
    """두 가설을 **각각** 계보에 남긴다 — 격자 크기가 다중시험의 분모로 실린다."""
    ledger = SqliteTrialLedger(out_dir / "s10_trials.sqlite3")
    registered_at = datetime.now(timezone.utc)
    ledger.register_campaign(
        Campaign(
            campaign_id=CAMPAIGN_ID,
            acceptance_spec_digest=spec.digest,
            final_holdout_id=f"{CAMPAIGN_ID}:final_holdout",
            registered_at=registered_at,
        )
    )
    digests = document["digests"]  # type: ignore[index]
    rows = []
    for name, hypothesis in (
        (
            "h_rs",
            "H_RS: the live relative-strength rank (mapped to the allocation orientation score "
            "in [-1,+1]) predicts the following h-bar excess return over the anchor; grid = "
            f"{document['h_rs']['grid_size']} horizons (multiple-testing denominator), "  # type: ignore[index]
            f"family alpha {document['h_rs']['family_alpha']}",  # type: ignore[index]
        ),
        (
            "h_ll",
            "H_LL: after removing the contemporaneous common beta on BTC, r_BTC(t-k) predicts "
            "the alt residual; grid = "
            f"{document['h_ll']['tested_cells']} cells (multiple-testing denominator), "  # type: ignore[index]
            f"family alpha {document['h_ll']['family_alpha']}",  # type: ignore[index]
        ),
    ):
        record = TrialRecord(
            trial_id=f"{CAMPAIGN_ID}:{name}:{_result_identity(document, spec)}",
            campaign_id=CAMPAIGN_ID,
            hypothesis=hypothesis,
            code_digest=str(digests["code"]),  # type: ignore[index]
            data_digest=str(digests["data"]),  # type: ignore[index]
            config_digest=str(digests["config"]),  # type: ignore[index]
            created_at=registered_at,
            mode=TRIAL_MODE_RESEARCH,
        )
        ledger.append_trial(record)
        rows.append(
            {
                "trial_id": record.trial_id,
                "hypothesis": record.hypothesis,
                "mode": record.mode,
                "ledger": str(out_dir / "s10_trials.sqlite3"),
            }
        )
    return rows


if __name__ == "__main__":  # pragma: no cover - CLI
    raise SystemExit(main())
