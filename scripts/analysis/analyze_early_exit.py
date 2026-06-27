#!/usr/bin/env python3
"""조기청산 opportunity cost 분석 (read-only) — 주인님 진단 정량화 도구.

주인님 지적(2026-06-05): "자리 좋은데 왜 일찍 청산하고 더 나쁜 자리에서 재진입하나"
= 트레일 SL / TIME_STOP 이 추세를 조기 절단 → MFE 를 대거 버림 → FOMO 재진입 손실(감정매매).

두 축으로 정량화:
1. **capture gap** (trade_log 즉시): 청산 사유 × 엔진 × 스타일별 `capture_ratio = pnl_pct/mfe_pct`
   (1.0=MFE 다 먹음, 낮으면 조기청산) + `left_on_table = mfe_pct − pnl_pct`(버린 이익%).
   TP1/TP2(의도익절)는 양호, TRAILING_SL/TIME_STOP 이 MFE 대부분 버리면 = 트레일·타임스탑 문제.
2. **post-exit drift** (`--with-postexit`, 최근 캔들 범위): 청산 후 N분간 방향 유리 best move%
   = "들고 있었으면 더 먹었을 이익"(TIME_STOP 추세절단 직접 측정). 1m 캔들 범위 내 청산만.

⚠️ 진단 도구 — 주문/리스크/학습 무변경. 트레일 ATR / proof 기준 / TIME_STOP 조정은
이 데이터(per exit_reason×engine n≥30)로 결정. 추측 박기 금지(0-A). [[feedback_promote_preserve_scalp_profit]]

사용: python3 scripts/analyze_early_exit.py [--venue paper] [--with-postexit] [--min-n 30]
"""
from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from config.settings import Settings  # noqa: E402  경로 SSOT (DATA_LAYER §5-D-2)
TRADE_LOG = Settings.trade_log_path

# capture 분석에서 "이익 기회 있던" 청산 기준 — mfe 가 이 % 이상 났을 때만 capture 계산.
_MFE_MIN_PCT = 0.1
POSTEXIT_HORIZONS_MIN = (15, 30, 60, 120)


def _load_trades() -> list:
    if not TRADE_LOG.exists():
        return []
    d = json.loads(TRADE_LOG.read_text(encoding="utf-8"))
    return d if isinstance(d, list) else d.get("trades", [])


def _mean(vals):
    v = [x for x in vals if x is not None]
    return round(sum(v) / len(v), 4) if v else None


def _venue_match(t: dict, venue) -> bool:
    if not venue:
        return True
    m = t.get("mode")
    return m == venue or (venue == "binance_virtual" and m is None)


def _capture_analysis(closes: list, min_n: int) -> dict:
    """exit_reason × engine × style 별 capture gap."""
    groups: dict = defaultdict(list)
    for t in closes:
        key = (
            t.get("exit_reason") or "?",
            t.get("signal") or "?",
            str(t.get("trade_style") or "?"),
        )
        groups[key].append(t)

    out = {}
    for key, rows in sorted(groups.items()):
        mfes = [r.get("mfe_pct") for r in rows if r.get("mfe_pct") is not None]
        pnls = [r.get("pnl_pct") for r in rows if r.get("pnl_pct") is not None]
        # capture 는 이익 기회(mfe>min) 있던 청산만 — 손실만 난 건 분모 무의미.
        pos = [
            (r["mfe_pct"], r["pnl_pct"])
            for r in rows
            if r.get("mfe_pct") is not None and r.get("pnl_pct") is not None
            and r["mfe_pct"] > _MFE_MIN_PCT
        ]
        cap = _mean([p / m for m, p in pos]) if pos else None
        left = _mean([max(0.0, m - p) for m, p in pos]) if pos else None
        out["|".join(map(str, key))] = {
            "n": len(rows),
            "n_with_mfe": len(pos),
            "mfe_pct_avg": _mean(mfes),
            "pnl_pct_avg": _mean(pnls),
            "capture_ratio_avg": cap,            # pnl/mfe (낮을수록 조기청산)
            "left_on_table_pct_avg": left,       # 버린 이익%
            "low_sample": len(rows) < min_n,
        }
    return out


def _parse_ts(ts: str):
    try:
        return datetime.fromisoformat(ts)
    except (TypeError, ValueError):
        return None


def _candle_ms(ts) -> int:
    """Candle.timestamp 는 datetime(주로) 또는 epoch(ms/s) — 모두 epoch ms 로 정규화."""
    if isinstance(ts, datetime):
        return int(ts.timestamp() * 1000)
    f = float(ts)
    return int(f if f > 1e12 else f * 1000)


def _compute_drift(ex_px, is_short, candles_hl, ex_ms, horizons) -> dict:
    """청산 후 윈도우에서 horizon별 favorable drift%(들고 있었으면 best move) 계산 — pure fn.

    candles_hl: list[(open_ms, high, low)] (청산 후 캔들). 양수=청산 후 방향이 유리하게 이동.
    LONG 은 high 최대치, SHORT 는 low 최소치 기준. 윈도우에 캔들 없으면 그 horizon 생략.

    주의(codex S2/S3, 2026-06-06):
    - drift 는 **gross 가격 변화율**(fee/슬리피지 미차감) — net 이익 아님.
    - horizon 경계는 1m 캔들 단위 — end_ms 에 걸친 캔들의 high/low 가 horizon 을 최대 1분
      넘어설 수 있음(1m granularity artifact). enforce 판단 시 ±1m 해상도로 해석.
    - 미경과 horizon 의 partial-window 편향(S1)은 호출부 `_postexit_drift` 에서 now 게이팅으로 처리.
    """
    out: dict = {}
    for hz in horizons:
        end_ms = ex_ms + hz * 60_000
        window = [c for c in candles_hl if ex_ms < c[0] <= end_ms]
        if not window:
            continue
        if is_short:
            best = min(c[2] for c in window)  # low
            drift = (ex_px - best) / ex_px * 100  # 청산 후 더 내려감(숏 유리)=+
        else:
            best = max(c[1] for c in window)  # high
            drift = (best - ex_px) / ex_px * 100
        out[hz] = drift
    return out


def _postexit_drift(closes: list, client=None) -> dict:
    """청산 후 N분 방향 유리 best move% — 청산 trade별 historical 1m kline 윈도우 fetch.

    각 청산의 ts 기준 [ts, ts+max_horizon] 구간 1m 캔들을 startTime/endTime 으로 직접
    fetch → 25h 보다 오래된 청산도 재현 가능(과거 '최근 1500개=25h' 방식의 join=0 결함 수정).
    fetch 실패 / 빈 range / post 캔들 없음 은 조용히 skip 하지 않고 카운트해 명시 출력.
    client 주입 가능(단위 테스트용) — 미주입 시 BinanceLiveClient 생성.
    """
    if client is None:
        try:
            from engine.observe.scanner.binance_live_client import BinanceLiveClient
            client = BinanceLiveClient()
        except Exception as exc:  # noqa: BLE001
            return {"error": f"client init 실패: {exc}"}

    max_hz = max(POSTEXIT_HORIZONS_MIN)
    fetch_limit = max_hz + 5  # 1m 캔들 개수 여유분 (max_horizon 분 + buffer)
    # codex S1: 청산 후 horizon 이 아직 경과 안 한 최근 청산은 partial-window 라
    # 해당 horizon 의 best move 를 과소측정 → p50 왜곡. now 기준으로 미경과 horizon 제외.
    now_ms = int(datetime.now(timezone.utc).timestamp() * 1000)

    groups: dict = defaultdict(lambda: defaultdict(list))  # exit_reason -> horizon -> [drift%]
    stats = {
        "total": len(closes),
        "skipped_parse": 0,        # symbol/ts/price/direction 누락
        "fetch_failed": 0,         # get_klines_range None — 네트워크/HTTP 실패
        "empty_range": 0,          # fetch OK 이나 Binance 빈 응답 (range miss / 보존범위 밖)
        "no_post_window": 0,       # 캔들 있으나 청산 후 horizon 내 캔들 없음
        "incomplete_recent": 0,    # post 캔들 있으나 모든 horizon 미경과(청산<15min 전) → 전체 제외
        "incomplete_horizon_drops": 0,  # 일부 horizon 만 미경과로 제외한 sample 수(부분 join)
        "joined": 0,
    }
    for t in closes:
        sym = t.get("symbol")
        ex_ts = _parse_ts(t.get("ts") or "")
        try:
            ex_px = float(t.get("price"))
        except (TypeError, ValueError):
            ex_px = None
        direction = (t.get("direction") or "").upper()
        if not sym or ex_ts is None or ex_px is None or direction not in ("LONG", "SHORT"):
            stats["skipped_parse"] += 1
            continue
        ex_ms = int(ex_ts.timestamp() * 1000)
        end_ms_fetch = ex_ms + max_hz * 60_000
        candles = client.get_klines_range(sym, "1m", ex_ms, end_ms_fetch, limit=fetch_limit)
        if candles is None:
            stats["fetch_failed"] += 1
            continue
        if not candles:
            stats["empty_range"] += 1
            continue
        cs = [(_candle_ms(c.timestamp), float(c.high), float(c.low)) for c in candles]
        drifts = _compute_drift(ex_px, direction == "SHORT", cs, ex_ms, POSTEXIT_HORIZONS_MIN)
        if not drifts:
            stats["no_post_window"] += 1
            continue
        # 미경과 horizon(현재시각 기준 end 가 미래) 제외 — partial-window 편향 차단(S1).
        complete = {hz: d for hz, d in drifts.items() if ex_ms + hz * 60_000 <= now_ms}
        if not complete:
            stats["incomplete_recent"] += 1  # 청산이 너무 최근 → 경과 horizon 없음
            continue
        stats["incomplete_horizon_drops"] += len(drifts) - len(complete)
        er = t.get("exit_reason") or "?"
        for hz, d in complete.items():
            groups[er][hz].append(d)
        stats["joined"] += 1

    summary = {}
    for er, hz_map in sorted(groups.items()):
        summary[er] = {
            f"{hz}min": {"n": len(v), "favorable_drift_pct_p50": _percentile(v, 0.5)}
            for hz, v in sorted(hz_map.items())
        }
    return {"by_exit_reason": summary, "joined_closes": stats["joined"], "fetch_stats": stats}


def _percentile(values, q):
    if not values:
        return None
    s = sorted(values)
    n = len(s)
    if n == 1:
        return s[0]
    idx = (n - 1) * q
    lo = int(idx)
    frac = idx - lo
    return round(s[lo] + frac * (s[lo + 1] - s[lo]), 4) if lo + 1 < n else s[lo]


def analyze(venue=None, min_n: int = 30, with_postexit: bool = False) -> dict:
    trades = _load_trades()
    closes = [
        t for t in trades
        if isinstance(t, dict) and t.get("exit_reason") and _venue_match(t, venue)
    ]
    res = {
        "capture": _capture_analysis(closes, min_n),
        "total_closes": len(closes),
        "min_n": min_n,
    }
    if with_postexit:
        res["post_exit_drift"] = _postexit_drift(closes)
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--venue", default=None)
    ap.add_argument("--with-postexit", action="store_true", help="청산 후 추세(캔들) 분석 추가")
    ap.add_argument("--min-n", type=int, default=30)
    args = ap.parse_args()
    res = analyze(args.venue, min_n=args.min_n, with_postexit=args.with_postexit)
    print(json.dumps(res, ensure_ascii=False, indent=2))
    print(f"\n📊 청산 {res['total_closes']}건 capture 분석 (capture_ratio 낮을수록 조기청산):")
    # exit_reason 별 집계(엔진/스타일 합산) 요약
    by_er: dict = defaultdict(lambda: {"n": 0, "left": [], "cap": []})
    for k, v in res["capture"].items():
        er = k.split("|")[0]
        by_er[er]["n"] += v["n"]
        if v["left_on_table_pct_avg"] is not None:
            by_er[er]["left"].append(v["left_on_table_pct_avg"])
        if v["capture_ratio_avg"] is not None:
            by_er[er]["cap"].append(v["capture_ratio_avg"])
    for er, agg in sorted(by_er.items(), key=lambda x: -x[1]["n"]):
        cap = _mean(agg["cap"])
        left = _mean(agg["left"])
        cap_s = f"{cap:.0%}" if cap is not None else "n/a"
        left_s = f"{left:.2f}%p" if left is not None else "n/a"
        print(f"  {er:20} n={agg['n']:>3}  capture~{cap_s:>6}  버린이익~{left_s}")
    if args.with_postexit and "post_exit_drift" in res:
        ped = res["post_exit_drift"]
        if ped.get("error"):
            print(f"⚠️  post-exit: {ped['error']}")
        else:
            st = ped.get("fetch_stats", {})
            print(f"\n📈 청산 후 추세(캔들 join {ped['joined_closes']}건) — favorable drift%"
                  f"(들고 있었으면, gross·fee미차감):")
            # 조용히 skip 금지 — fetch 결과 버킷 명시 출력 (join=0 원인 추적용)
            if st:
                print(
                    f"   fetch: total={st.get('total')} joined={st.get('joined')} "
                    f"fetch_failed={st.get('fetch_failed')} empty_range={st.get('empty_range')} "
                    f"no_post_window={st.get('no_post_window')} "
                    f"incomplete_recent={st.get('incomplete_recent')} skipped_parse={st.get('skipped_parse')}"
                )
                if st.get("incomplete_horizon_drops"):
                    print(f"   ℹ️  미경과 horizon {st['incomplete_horizon_drops']}개 제외"
                          f"(최근 청산 partial-window 편향 차단)")
                if st.get("fetch_failed"):
                    print(f"   ⚠️  {st['fetch_failed']}건 네트워크/HTTP fetch 실패 — drift 누락(재실행 권장)")
            for er, hz in ped["by_exit_reason"].items():
                parts = [f"{h}={d['favorable_drift_pct_p50']}%(n{d['n']})" for h, d in hz.items()]
                print(f"  {er:20} {' '.join(parts)}")


if __name__ == "__main__":
    main()
