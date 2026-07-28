"""Liquidation-cascade price-signature backtest — **판정: 기각(REFUTED), 2026-07-28**.

## 최종 판정 (등록 보류의 근거 — 이 헤더가 결론, 아래는 설계 기록)

팩토리얼 전수(지평 3m/15m × 진입 fade/fade_retest/ride × 이벤트 크기 0.5~4% × 리테스트 기하
q 0.10~0.50 ≈ 60개 구성, 180일 × 6심볼, 비용 정직: taker 왕복 0.10%+슬리피지) 결과:

1. **중형 캐스케이드(다리 1.2%) fade**: gross +0.03~+0.08R 로 신호는 실재하나 **수수료 아래**
   (진입 기하의 리스크 분모 0.3~0.5% ≈ 비용 바닥 0.303%와 같은 급 — max_entry_cost_r 게이트가
   거부할 기하). 순기대값 전 셀 음수.
2. **대형 캐스케이드(≥1.8%)**: fade·ride **양방향 gross 음수** — flush 후는 방향이 아니라
   양방향 채찍질(chop). 어느 쪽을 타도 털린다 (3m 지평).
3. **15m 지평**: 최고 셀 net +0.29R 이나 n=11/180일 — 주장 불가·빈도 붕괴(0.06건/일).

교훈 2건(하니스 자산): ①같은-봉 지정가+스톱 동시관통 미검사는 WR 90% 가짜 양수를 만든다
(수정 전 fade_retest가 그랬다 — 모드 분기 버그와 함께 잡음) ②gross/net 분해 없이는 "신호가
없는가, 비용이 먹는가"를 구분할 수 없다.

라이브 forceOrder 피드(observe/cascade.py)의 실제 노티셔널 트리거는 이 가격-쌍둥이보다 정보가
많을 수 있으므로, 무기 등록의 재검토 조건 = 페이퍼에서 forceOrder 이벤트의 사후 markout 이
이 백테스트와 다르게 나올 때(P2-D0 분모 축적 후).

─────────────────────────────────────────────────────────────────────────────
(이하 원설계 문서 — 하니스 사용법·전략 정의. 판정은 위가 권위.)

## 무엇을 검증하나 (그리고 무엇은 못 하나 — 정직 명시)

실무기(무기 폴더 CF1)는 라이브 forceOrder 피드(observe/cascade.py)의 강제청산 노티셔널을 1차
증거로 쓴다. 그 피드의 **히스토리는 공개 REST 에 존재하지 않으므로**, 이 백테스트는 분류기와
같은 야드스틱을 쓰는 가격-시그니처 쌍둥이(flush bar: range ≥ 2.0×ATR15 + 거래량 z + taker 쏠림)
로 진입 자리의 경제성을 검증한다. 쌍둥이↔forceOrder 진실의 상관은 페이퍼-섀도우에서 확증한다
(feedback_run_on_paper — 최종 심판은 페이퍼).

## 전략 (fade the terminal overshoot)

1. **flush**: 연속 방향 봉 마지막에 range ≥ K_ATR×ATR15(분류기 상수 2.0 재사용) + volume z ≥ Z
   + taker 쏠림(매도 flush 면 taker_buy_share ≤ 0.5-IMB) 인 봉 — 강제 플로우의 가격 지문.
2. **stabilization(질서 확인)**: flush 후 W 봉 안에 flush 봉 range 의 RECLAIM_FRAC 이상을 되돌린
   종가 — 지지선 연구(질서접근 74% 반등)의 판별을 트리거로 옮긴 것. 없으면 no-trade (계속
   무너지는 패닉은 타지 않는다).
3. **entry**: stabilization 봉 종가. **stop**: flush 극단 ∓ max(noise floor, 0.25×flush range).
4. **exit**: 우리 청산 독트린의 충실 축약 —
   - 라쳇 트레일: peak run 의 give-back 밴드(0.6/0.45/0.25 — manage/charter 밴드 재사용,
     proof 구간별)로만 조인다(no-retreat).
   - BE 승격: +1.0R 도달 시 stop → entry+왕복비용(net-BE).
   - 시간 상한: MAX_HOLD_BARS (스윙성 이벤트 반전이므로 8h/3m=160봉).
   고정 TP first-hit 는 쓰지 않는다(feedback_ev_test_with_full_system_management).
5. **비용**: taker 0.05% ×2 + 캐스케이드 체결 불리 슬리피지 SLIP(진입 레그, 보수 0.05%).

## 사용

    python3 scripts/analysis/cascade_backtest.py --fetch     # 공개 klines 캐시 (재실행 안전)
    python3 scripts/analysis/cascade_backtest.py --run       # 백테스트 + 리포트
    python3 scripts/analysis/cascade_backtest.py --run --grid # 소격자 민감도(과적합 감시용 ±)

공개 GET /fapi/v1/klines 만 사용한다(무인증·실거래 capability 0).
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

SYMBOLS = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "DOGEUSDT", "BNBUSDT")
INTERVAL = "3m"
INTERVAL_MS = 3 * 60 * 1000
DAYS = 180
CACHE_DIR = Path(__file__).resolve().parent / "cache" / "cascade_klines"
BASE_URL = "https://fapi.binance.com/fapi/v1/klines"

# ── 시그니처 파라미터 (이론 앵커: 분류기·차터 상수 재사용, 신규 자유상수는 4개뿐) ──
K_ATR = 2.0            # observe/cascade.py CASCADE_RANGE_ATR15_MULT 재사용 (변경 금지 축)
ATR_PERIOD = 14        # 분류기와 동일
VOL_Z = 4.0            # 거래량 z-score 하한 (자유상수 — grid 로 민감도 확인)
IMB = 0.15             # taker 쏠림: 매도 flush 면 buy_share <= 0.5-IMB (자유상수)
FLUSH_LEG_BARS = 5     # flush 직전 누적 다리: 이 봉수 안의 방향 낙폭까지 합산해 캐스케이드 다리로 본다
FLUSH_LEG_MIN_FRAC = 0.008  # 다리(누적) 최소 낙폭 0.8% — 수수료 바닥(0.303%)의 ~2.6배, 캐스케이드급만
RECLAIM_FRAC = 0.382   # stabilization 되돌림 하한 (피보 최소 되돌림 — 관례 앵커)
CONFIRM_BARS = 3       # flush 후 stabilization 대기 봉 수 (자유상수)
STOP_PAD_FRAC = 0.25   # stop = 극단 ∓ max(noise, 0.25×flush range)
NOISE_FLOOR = 0.00364  # 왕복 총비용 기반 스톱 노이즈 바닥 (manage 독트린 값 재사용)
MAX_HOLD_BARS = 160    # 8h @ 3m
FEE_SIDE = 0.0005      # taker 0.05% (2026-07-26 FEE-1 확정 요율)
SLIP_ENTRY = 0.0005    # 캐스케이드 직후 얇은 호가 보수 가산 (진입 레그)
# 라쳇: 1R proof 전에는 하드스톱만(스톱 압착 금지 — 07-22 실사고 독트린), 이후 charter 밴드.
RATCHET = ((2.0, 0.25), (1.0, 0.45))  # (proof_R 하한, give-back 허용)
BE_PROOF_R = 1.0
COOLDOWN_BARS = 20     # 같은 심볼 재진입 쿨다운 (이벤트 중복 계상 방지)
MODE = "fade"          # fade(확인 후 추격) | ride(연쇄 추종) | fade_retest(안정화 후 존 리테스트 지정가)
RETEST_Q = 0.15        # 리테스트 지정가 = flush 극단 + q×range (진입≈극단 — R 분모 축소가 목적)
RETEST_TTL_BARS = 20   # 지정가 유효 봉수 (1h @ 3m) — 안 오면 miss (기회비용, 손실 아님)


@dataclass
class Bar:
    open_time: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    taker_buy_volume: float


@dataclass
class Trade:
    symbol: str
    side: str
    entry_time: int
    entry: float
    stop: float
    exit_time: int
    exit: float
    exit_reason: str
    net_r: float
    gross_r: float
    hold_bars: int
    flush_range_frac: float
    mfe_r: float


def _fetch_page(symbol: str, start_ms: int, end_ms: int) -> list:
    url = (
        f"{BASE_URL}?symbol={symbol}&interval={INTERVAL}"
        f"&startTime={start_ms}&endTime={end_ms}&limit=1500"
    )
    with urllib.request.urlopen(url, timeout=15) as response:
        return json.load(response)


def fetch_symbol(symbol: str) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{symbol}_{INTERVAL}_{DAYS}d.json"
    if path.exists():
        print(f"{symbol}: cache hit ({path.name})")
        return
    now_ms = int(time.time() * 1000)
    start = (now_ms - DAYS * 86_400_000) // INTERVAL_MS * INTERVAL_MS
    rows: list = []
    cursor = start
    while cursor < now_ms:
        page = _fetch_page(symbol, cursor, now_ms - 1)
        if not page:
            break
        rows.extend(page)
        cursor = int(page[-1][6]) + 1  # last close_time + 1ms
        time.sleep(0.25)  # 공개 rate-limit 예양
        if len(page) < 1500:
            break
    # 마지막 봉은 미확정일 수 있다 — 닫힌 봉만 보존 (lookahead 방지)
    rows = [row for row in rows if int(row[6]) < now_ms]
    path.write_text(json.dumps(rows))
    print(f"{symbol}: fetched {len(rows)} closed bars -> {path.name}")


def load_bars(symbol: str) -> List[Bar]:
    path = CACHE_DIR / f"{symbol}_{INTERVAL}_{DAYS}d.json"
    rows = json.loads(path.read_text())
    return [
        Bar(
            open_time=int(r[0]),
            open=float(r[1]),
            high=float(r[2]),
            low=float(r[3]),
            close=float(r[4]),
            volume=float(r[5]),
            taker_buy_volume=float(r[9]),
        )
        for r in rows
    ]


def wilder_atr(bars: Sequence[Bar], index: int, period: int) -> Optional[float]:
    if index < period + 1:
        return None
    trs = []
    for i in range(index - period, index):
        prev_close = bars[i - 1].close
        trs.append(
            max(
                bars[i].high - bars[i].low,
                abs(bars[i].high - prev_close),
                abs(bars[i].low - prev_close),
            )
        )
    return sum(trs) / len(trs)


def volume_z(bars: Sequence[Bar], index: int, window: int = 96) -> Optional[float]:
    if index < window:
        return None
    sample = [b.volume for b in bars[index - window : index]]
    mean = sum(sample) / window
    stdev = statistics.pstdev(sample)
    if stdev <= 0:
        return None
    return (bars[index].volume - mean) / stdev


def detect_flush(bars: Sequence[Bar], i: int) -> Optional[str]:
    """봉 i 가 캐스케이드 다리의 terminal flush 인가 — 'sell' / 'buy' / None.

    단봉 range 만이 아니라 **직전 FLUSH_LEG_BARS 누적 다리**의 방향 낙폭이 FLUSH_LEG_MIN_FRAC
    이상일 것을 요구한다 — 캐스케이드는 연쇄(다리)지 단봉 소음이 아니다. 이것이 1차 실행에서
    9.45건/일로 일상 변동성까지 잡히던 진위 결함의 수정이다.
    """
    atr = wilder_atr(bars, i, ATR_PERIOD)
    if atr is None or atr <= 0:
        return None
    bar = bars[i]
    if (bar.high - bar.low) < K_ATR * atr:
        return None
    z = volume_z(bars, i)
    if z is None or z < VOL_Z:
        return None
    if bar.volume <= 0:
        return None
    buy_share = bar.taker_buy_volume / bar.volume
    down = bar.close < bar.open
    leg_start = bars[max(0, i - FLUSH_LEG_BARS)].open
    if down and buy_share <= 0.5 - IMB:
        leg_drop = (leg_start - bar.low) / leg_start
        if leg_drop >= FLUSH_LEG_MIN_FRAC:
            return "sell"
        return None
    if (not down) and buy_share >= 0.5 + IMB:
        leg_rise = (bar.high - leg_start) / leg_start
        if leg_rise >= FLUSH_LEG_MIN_FRAC:
            return "buy"
        return None
    return None


def simulate(bars: Sequence[Bar], symbol: str) -> List[Trade]:
    trades: List[Trade] = []
    i = ATR_PERIOD + 100
    last_exit_index = -10**9
    while i < len(bars) - CONFIRM_BARS - 2:
        if i - last_exit_index < COOLDOWN_BARS:
            i += 1
            continue
        flush_side = detect_flush(bars, i)
        if flush_side is None:
            i += 1
            continue
        flush = bars[i]
        flush_range = flush.high - flush.low
        # ── 두 가설, 같은 이벤트: fade(질서 반등 확인 후 역추세) vs ride(약반등 실패 후 연쇄 추종) ──
        entry_index = None
        side = None
        stop_anchor = None  # fade=flush 극단 / ride=실패반등 극단
        if MODE in ("fade", "fade_retest"):
            for j in range(i + 1, min(i + 1 + CONFIRM_BARS, len(bars))):
                bar = bars[j]
                if flush_side == "sell":
                    if bar.close >= flush.low + RECLAIM_FRAC * flush_range and bar.close > bar.open:
                        entry_index, side, stop_anchor = j, "long", flush.low
                        break
                    if bar.low < flush.low:  # 계속 무너짐(패닉) -> fade 금지
                        break
                else:
                    if bar.close <= flush.high - RECLAIM_FRAC * flush_range and bar.close < bar.open:
                        entry_index, side, stop_anchor = j, "short", flush.high
                        break
                    if bar.high > flush.high:
                        break
        else:  # ride: CONFIRM_BARS 안에 되돌림이 RECLAIM_FRAC 미달(약반등)이고 극단을 재관통하면 추종
            bounce_extreme = None
            for j in range(i + 1, min(i + 1 + CONFIRM_BARS + 2, len(bars))):
                bar = bars[j]
                if flush_side == "sell":
                    bounce_extreme = max(bounce_extreme or bar.high, bar.high)
                    if bounce_extreme >= flush.low + RECLAIM_FRAC * flush_range:
                        break  # 반등이 강함 -> 연쇄 죽음, ride 금지
                    if bar.close < flush.low:  # 약반등 후 신저 종가 = 연쇄 계속
                        entry_index, side, stop_anchor = j, "short", bounce_extreme
                        break
                else:
                    bounce_extreme = min(bounce_extreme or bar.low, bar.low)
                    if bounce_extreme <= flush.high - RECLAIM_FRAC * flush_range:
                        break
                    if bar.close > flush.high:
                        entry_index, side, stop_anchor = j, "long", bounce_extreme
                        break
        if entry_index is None:
            i += 1
            continue

        if MODE == "fade_retest":
            # 안정화는 확인됐다(fade 와 동일 게이트) — 진입은 추격이 아니라 flush 존 리테스트
            # 지정가. 체결 보수 가정: 봉이 지정가를 **관통**해야 체결(터치=미체결), maker 라
            # 진입 슬리피지 0 (수수료는 보수적으로 taker 유지). 역선택(계속 무너지는 리테스트가
            # 우선 체결)은 스톱 손실로 전액 계상된다.
            limit = (
                flush.low + RETEST_Q * flush_range
                if side == "long"
                else flush.high - RETEST_Q * flush_range
            )
            fill_index = None
            for j in range(entry_index + 1, min(entry_index + 1 + RETEST_TTL_BARS, len(bars))):
                bar = bars[j]
                if side == "long" and bar.low < limit:
                    fill_index = j
                    break
                if side == "short" and bar.high > limit:
                    fill_index = j
                    break
            if fill_index is None:
                i = entry_index + 1
                continue
            entry_index = fill_index
            entry = limit
            fill_bar_low = bars[fill_index].low
            fill_bar_high = bars[fill_index].high
        else:
            raw_entry = bars[entry_index].close
            entry = (
                raw_entry * (1 + SLIP_ENTRY) if side == "long" else raw_entry * (1 - SLIP_ENTRY)
            )
        pad = max(NOISE_FLOOR * entry, STOP_PAD_FRAC * flush_range)
        stop = (stop_anchor - pad) if side == "long" else (stop_anchor + pad)
        risk = abs(entry - stop)
        if risk <= 0 or risk / entry < 2 * FEE_SIDE:
            i = entry_index + 1
            continue
        # 체결 봉 자체의 스톱 관통 검사 (낙관 편향 봉합): 지정가와 스톱을 한 봉이 동시 관통하면
        # 그 봉에서 스톱 체결로 계상한다 — 캐스케이드 봉은 정확히 이런 모양이 흔하다.
        if MODE == "fade_retest":
            if (side == "long" and fill_bar_low <= stop) or (
                side == "short" and fill_bar_high >= stop
            ):
                gross = -1.0
                fee_r = (2 * FEE_SIDE * entry) / risk
                trades.append(
                    Trade(
                        symbol=symbol, side=side, entry_time=bars[entry_index].open_time,
                        entry=entry, stop=stop, exit_time=bars[entry_index].open_time,
                        exit=stop, exit_reason="stop_same_bar", net_r=gross - fee_r,
                        gross_r=gross, hold_bars=0,
                        flush_range_frac=flush_range / flush.close, mfe_r=0.0,
                    )
                )
                last_exit_index = entry_index
                i = entry_index + 1
                continue

        # ── 보유 시뮬: 라쳇 트레일(no-retreat) + net-BE + 시간 상한 ──
        peak_r = 0.0
        trail = stop
        exit_price = None
        exit_reason = "time_stop"
        k = entry_index
        for k in range(entry_index + 1, min(entry_index + 1 + MAX_HOLD_BARS, len(bars))):
            bar = bars[k]
            if side == "long":
                # 봉 내 순서 보수 가정: 스톱 먼저 검사 (worst-case first)
                if bar.low <= trail:
                    exit_price = trail
                    exit_reason = "stop" if trail <= stop else "trail"
                    break
                run_r = (bar.high - entry) / risk
            else:
                if bar.high >= trail:
                    exit_price = trail
                    exit_reason = "stop" if trail >= stop else "trail"
                    break
                run_r = (entry - bar.low) / risk
            peak_r = max(peak_r, run_r)
            # net-BE 승격
            if peak_r >= BE_PROOF_R:
                be = entry * (1 + 2 * FEE_SIDE) if side == "long" else entry * (1 - 2 * FEE_SIDE)
                trail = max(trail, be) if side == "long" else min(trail, be)
            # 라쳇: 1R proof 전에는 하드스톱만(밴드 미매칭). 트레일은 현재가에서 노이즈-바닥
            # 이상 떨어진 곳까지만 조인다(스톱 압착 금지 — 07-22 실사고 독트린).
            for proof, give in RATCHET:
                if peak_r >= proof:
                    allowed = peak_r * give
                    level = (
                        entry + (peak_r - allowed) * risk
                        if side == "long"
                        else entry - (peak_r - allowed) * risk
                    )
                    floor_gap = NOISE_FLOOR * entry
                    if side == "long":
                        level = min(level, bar.close - floor_gap)
                        trail = max(trail, level)
                    else:
                        level = max(level, bar.close + floor_gap)
                        trail = min(trail, level)
                    break
        if exit_price is None:
            exit_price = bars[k].close
        gross = (
            (exit_price - entry) / risk if side == "long" else (entry - exit_price) / risk
        )
        fee_r = (2 * FEE_SIDE * entry) / risk
        trades.append(
            Trade(
                symbol=symbol,
                side=side,
                entry_time=bars[entry_index].open_time,
                entry=entry,
                stop=stop,
                exit_time=bars[k].open_time,
                exit=exit_price,
                exit_reason=exit_reason,
                net_r=gross - fee_r,
                gross_r=gross,
                hold_bars=k - entry_index,
                flush_range_frac=flush_range / flush.close,
                mfe_r=peak_r,
            )
        )
        last_exit_index = k
        i = k + 1
    return trades


def report(all_trades: List[Trade]) -> dict:
    if not all_trades:
        return {"trades": 0}
    nets = [t.net_r for t in all_trades]
    wins = [n for n in nets if n > 0]
    losses = [n for n in nets if n <= 0]
    gross_win = sum(wins)
    gross_loss = -sum(losses) or 1e-9
    equity, peak, mdd = 0.0, 0.0, 0.0
    for n in nets:
        equity += n
        peak = max(peak, equity)
        mdd = max(mdd, peak - equity)
    return {
        "trades": len(nets),
        "per_day": round(len(nets) / DAYS, 2),
        "win_rate": round(len(wins) / len(nets), 3),
        "expectancy_R": round(sum(nets) / len(nets), 3),
        "total_R": round(sum(nets), 1),
        "profit_factor": round(gross_win / gross_loss, 2),
        "avg_win_R": round(sum(wins) / len(wins), 2) if wins else 0.0,
        "avg_loss_R": round(sum(losses) / len(losses), 2) if losses else 0.0,
        "max_win_R": round(max(nets), 2),
        "mdd_R": round(mdd, 1),
        "median_hold_bars": statistics.median(t.hold_bars for t in all_trades),
        "runner_3R_count": sum(1 for n in nets if n >= 3.0),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--grid", action="store_true")
    parser.add_argument("--dump", type=str, default="")
    parser.add_argument("--mode", choices=("fade", "ride", "fade_retest"), default="fade")
    args = parser.parse_args()
    global MODE
    MODE = args.mode

    if args.fetch:
        for symbol in SYMBOLS:
            fetch_symbol(symbol)
    if args.run:
        all_trades: List[Trade] = []
        per_symbol = {}
        for symbol in SYMBOLS:
            trades = simulate(load_bars(symbol), symbol)
            per_symbol[symbol] = report(trades)
            all_trades.extend(trades)
        print(json.dumps({"ALL": report(all_trades), "per_symbol": per_symbol}, indent=2))
        if args.dump:
            Path(args.dump).write_text(
                json.dumps([t.__dict__ for t in all_trades], indent=1)
            )
    if args.grid:
        global VOL_Z, IMB, RECLAIM_FRAC, CONFIRM_BARS
        base = (VOL_Z, IMB, RECLAIM_FRAC, CONFIRM_BARS)
        rows = []
        for vz in (2.5, 3.0, 3.5):
            for rf in (0.30, 0.382, 0.50):
                for cb in (2, 3, 5):
                    VOL_Z, RECLAIM_FRAC, CONFIRM_BARS = vz, rf, cb
                    trades: List[Trade] = []
                    for symbol in SYMBOLS:
                        trades.extend(simulate(load_bars(symbol), symbol))
                    summary = report(trades)
                    rows.append(
                        {
                            "vol_z": vz,
                            "reclaim": rf,
                            "confirm": cb,
                            "trades": summary.get("trades", 0),
                            "exp_R": summary.get("expectancy_R"),
                            "PF": summary.get("profit_factor"),
                            "total_R": summary.get("total_R"),
                        }
                    )
        (VOL_Z, IMB, RECLAIM_FRAC, CONFIRM_BARS) = base
        print(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
