"""breakout_archetype_ev_backtest.py — BREAKOUT archetype 진입 기하 +EV 오프라인 판정 (2026-07-14).

대표님/lead 지시: zone_scenario._build_breakout(flag CRYPTO_ARCHETYPE_BREAKOUT_ENABLED)의 진입 기하가
first-hit net-R 기준 +EV(mean>0)인지, 현행(flag OFF = MR-retest tight 기하) 대비 frequency·EV 우월한지
오프라인으로 판정한다. **이 결과가 라이브 flip 여부를 결정 → 백테 로직 정확성 최우선.**

## 방법 (task 방법 A — build_zone_scenario 직접 호출 경로, 기하 재구현 0)
1. **snapshot 재구성**: 심볼별 각 sr_tf(day=15m/1h, swing=4h/1d/1w) klines 연속 시리즈를 공개 GET
   (BinanceLiveClient.get_klines_range, 정책 허용 read-only)으로 수집 → 앵커 TF(가장 fine sr_tf) 그리드의
   각 시점 t 에서 **t 까지 마감된 봉만** 슬라이스해 경량 snapshot(SimpleNamespace, build_sr_map 가 읽는
   candles_*/mark_price/symbol 필드만) 구성. mark_price = 앵커 봉 close[t].
2. **좌표 획득**: 그 snapshot 으로 build_zone_scenario(engine=BREAKOUT 엔진, side=long, style) 를
   **flag OFF / ON 각각** 호출(env per-call 토글) → produced 여부 + block_reason + 좌표(enter1/sl/tp).
   p_win 은 **결정론 값 주입**(라이브 engine_health 디스크 read = 시간누설/비재현 차단, 양 flag 동일값 →
   -EV 게이트 대칭). scenario_type=None(auto-route) → OFF=_build_meanreversion(breakout_retest_long tight),
   ON=_build_breakout(stop-entry).
3. **first-hit net-R**: 앵커 TF forward 봉(t+1..t+horizon)에서
   - flag ON  (stop-entry, enter1=res.hi>mark): high>=enter1 최초 봉 = 체결(미터치=미체결).
   - flag OFF (MR-retest, enter1=support.hi<mark): low<=enter1 최초 봉 = 체결.
   체결 후 SL(long low<=sl)/TP(high>=tp) first-hit, **동일봉 SL∧TP=SL(보수)**. horizon 내 미해소=종가청산.
   net-R = (exit−enter1)/risk − fee_r,  risk=enter1−sl(long, >0),  fee_r=enter1·(2·fee_rate)/risk.

## 모집단 2종 (정직 — 신호 약함과 기하 분리)
- **UNCONDITIONED(grid)**: 모든 그리드 시점 = 기하가 얼마나 자주 produce 하고 그 EV. (비-breakout 봉 과표집)
- **BREAKOUT-CONDITIONED**: 앵커 봉이 *가격기반 breakout* 트리거(Donchian: close>prior-D high ∧ vol>k·prior
  평균 = DonchianVolumeBreakout 의 가격 로직, thesis=BREAKOUT)를 발화한 부분집합만. = 가격기반 BREAKOUT
  **발화 모집단**의 충실한 근사. **핵심 판정은 이 모집단**(라이브 신호가 타는 실제 봉).

## lookahead 0 (S0 불변식)
snapshot·트리거 = bars[0..t](마감봉만). forward first-hit = bars[t+1..]. 동일봉 SL 우선. 좌표 재현 금지.

## 정직 한계
first-hit intrabar 근사(앵커 TF 해상도)·SL-first 보수·오프라인 캔들 venue·표본크기·p_win prior 주입값
민감도·가격기반 트리거는 orderbook/funding/OI 기반 breakout 엔진(LiquidityGap/FundingFlow 등)은 미포함.

usage:
  python3 scripts/analysis/breakout_archetype_ev_backtest.py --style day --days 60
  python3 scripts/analysis/breakout_archetype_ev_backtest.py --style swing --days 500 --horizon-bars 60
"""
from __future__ import annotations

import argparse
import os
import statistics as st
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from types import SimpleNamespace

from trade.strategy.scenario.zone_scenario import build_zone_scenario  # noqa: E402
from trade.entry.trade_style_policy import get_style_spec, normalize_style  # noqa: E402
from trade.observe.analysis.entry_quality import resolve_taker_fee_rate  # noqa: E402
from trade.strategy.engines.multi_tf._common import htf_trend_bias, htf_chop  # noqa: E402
from trade.observe.analysis.technical import wilder_atr  # noqa: E402


def donchian_levels(series: List[object], i: int, donchian: int) -> Tuple[float, float]:
    """엔진(DonchianVolumeBreakout)이 실제 감지한 자기 레벨 = prior-D-bar Donchian 채널.
    반환 (channel_high, channel_low) = (max high[i-D..i-1], min low[i-D..i-1]). bars[<i] 만(lookahead 0)."""
    hh = max(float(series[j].high) for j in range(i - donchian, i))
    ll = min(float(series[j].low) for j in range(i - donchian, i))
    return hh, ll


def causal_atr(series: List[object], i: int, period: int = 14) -> Optional[float]:
    """bar i 까지 마감봉 ATR(14). lookahead 0 (series[..i])."""
    lo = max(0, i - period - 5)
    try:
        return wilder_atr(series[lo:i + 1], period)
    except Exception:  # noqa: BLE001
        return None


def resolve_first_hit(entry_px: float, sl: float, tp: float, fwd: List[object],
                      fee_rate: float, slip_bps: float = 0.0) -> Optional[Tuple[float, bool]]:
    """이미 진입 확정된 상태의 first-hit(long). entry_px 에서 SL(low<=sl)/TP(high>=tp), 동일봉 SL-first.
    slip_bps: taker(즉시/시장) 진입 슬리피지(long 위로 불리). limit(retest) 진입은 0. risk=fill−sl.
    반환 (net_r, resolved) 또는 None(risk<=0/빈 fwd)."""
    fill = entry_px * (1.0 + slip_bps / 10_000.0)
    risk = fill - sl
    if risk <= 0 or not fwd:
        return None
    fee_r = fill * (2.0 * fee_rate) / risk
    for b in fwd:
        lo, hi = float(b.low), float(b.high)
        if lo <= sl:
            return (sl - fill) / risk - fee_r, True
        if hi >= tp:
            return (tp - fill) / risk - fee_r, True
    return (float(fwd[-1].close) - fill) / risk - fee_r, False


def retest_confirmed(fwd: List[object], res_lo: float, res_hi: float, window: int,
                     reclaim_ref: str, retest_depth: str) -> Optional[int]:
    """breakout 트리거 후 retest+reclaim 확증(거짓돌파 배제 필터, entry_orderpath #1) — 확증 봉 index.

    확증 = window 봉 내 어느 봉이 (a) broken level 로 되돌아옴(retest: low <= dip_level) ∧
      (b) 그 level 위로 close 복귀(reclaim/hold: close >= ref). 하나라도 만족한 최초 봉 index 반환.
      미확증(되돌림 없이 달아남 or back-inside 실패)=None → 그 breakout 제외.
    - retest_depth: 'hi'=low<=res_hi(level zone 상단 터치) / 'lo'=low<=res_lo(band 아래 dip, 엄격).
    - reclaim_ref: 'hi'=close>=res_hi(level 위 완전 reclaim) / 'lo'=close>=res_lo(band 하단 hold) / 'mid'.
    lookahead 0: 판정 = 각 봉 마감(low/close)만. 확증시점 이후 forward 는 caller 가 c+1 부터."""
    dip_level = res_hi if retest_depth == "hi" else res_lo
    ref = {"hi": res_hi, "lo": res_lo, "mid": (res_lo + res_hi) / 2.0}[reclaim_ref]
    w = min(window, len(fwd))
    for c in range(w):
        b = fwd[c]
        if float(b.low) <= dip_level and float(b.close) >= ref:
            return c
    return None


def htf_continuation_pass(c1h: List[object]) -> Optional[bool]:
    """HTF continuation 필터(신호품질 게이트) — 실함수 재사용(재구현 0). 마감 candles_1h 만(lookahead 0).
      · htf_trend_bias(c1h) == "long"  (1h EMA20>50 = bullish 정렬; 함수는 "long"/"short"/None 반환)
      · htf_chop(c1h) is False          (EMA20/50 분리 ≥ 0.5×ATR = chop 아님 = 명확추세)
    둘 다 통과 = True. None(데이터부족)/미정렬/chop = False. 데이터 부족 시 None(집계 제외 신호)."""
    if not c1h or len(c1h) < 50:
        return None
    bias = htf_trend_bias(c1h)
    chop = htf_chop(c1h)
    return (bias == "long") and (chop is False)

# TF interval → ms (openTime + tf_ms = close time)
_TF_MS = {
    "1m": 60_000, "3m": 180_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000,
    "1h": 3_600_000, "4h": 14_400_000, "1d": 86_400_000, "1w": 604_800_000,
}
# style sr_tf → snapshot 속성명 (levels/api._TF_ATTR 정합)
_TF_ATTR = {
    "1m": "candles_1m", "3m": "candles_3m", "5m": "candles_5m", "15m": "candles_15m",
    "30m": "candles_30m", "1h": "candles_1h", "4h": "candles_4h", "1d": "candles_1d",
    "1w": "candles_1w",
}
# LiveMarketDataClient 가 적재하는 TF별 최근 봉 수 (재현)
_TF_KEEP = {"1m": 120, "3m": 120, "5m": 120, "15m": 100, "30m": 100,
            "1h": 100, "4h": 100, "1d": 60, "1w": 60}

# BREAKOUT 엔진(thesis=BREAKOUT). 좌표 라우팅은 side=long 이라 엔진명 무관하나, thesis 판정을 위해
# ENGINE_THESIS 에 BREAKOUT 로 등록된 가격기반 구조돌파 엔진 사용(_BREAKOUT_RETEST_ENGINES 정합).
_BREAKOUT_ENGINE = "DonchianVolumeBreakout"


# ─────────────────────────── klines 수집 (공개 GET, 페이지네이션) ───────────────────────────

def fetch_series(client, symbol: str, interval: str, days: int) -> List[object]:
    """[now-days, now] 연속 klines(오름차순 openTime). 1500-limit 페이지네이션. 마감봉만."""
    tf_ms = _TF_MS[interval]
    now_ms = int(time.time() * 1000)
    start_target = now_ms - days * 86_400_000
    end = now_ms
    out: List[object] = []
    seen = set()
    while end > start_target:
        start = max(start_target, end - 1500 * tf_ms)
        chunk = client.get_klines_range(symbol, interval, start, end, limit=1500)
        if not chunk:
            break
        added = 0
        for c in chunk:
            ts = int(c.timestamp.timestamp() * 1000)
            if ts in seen:
                continue
            seen.add(ts)
            out.append(c)
            added += 1
        if added == 0:
            break
        earliest = min(int(c.timestamp.timestamp() * 1000) for c in chunk)
        end = earliest - 1
        if earliest <= start_target:
            break
    out.sort(key=lambda c: c.timestamp)
    # forming(미마감) 마지막 봉 제거: openTime + tf_ms > now → 미마감
    out = [c for c in out if int(c.timestamp.timestamp() * 1000) + tf_ms <= now_ms]
    return out


def _ts_ms(c) -> int:
    return int(c.timestamp.timestamp() * 1000)


def build_snapshot(symbol: str, mark: float, series_by_tf: Dict[str, List[object]],
                   anchor_close_ms: int) -> SimpleNamespace:
    """anchor_close_ms 까지 **마감된** 봉만 슬라이스한 경량 snapshot. lookahead 0."""
    ns = SimpleNamespace(symbol=symbol, mark_price=mark)
    for tf, series in series_by_tf.items():
        tf_ms = _TF_MS[tf]
        closed = [c for c in series if _ts_ms(c) + tf_ms <= anchor_close_ms]
        keep = _TF_KEEP.get(tf, 100)
        setattr(ns, _TF_ATTR[tf], closed[-keep:])
    # 미사용 TF 속성도 빈 튜플로(getattr 안전)
    for attr in set(_TF_ATTR.values()):
        if not hasattr(ns, attr):
            setattr(ns, attr, ())
    return ns


# ─────────────────────────── first-hit net-R ───────────────────────────

@dataclass
class FillResult:
    filled: bool
    net_r: Optional[float]      # 체결된 경우만
    resolved: bool              # SL/TP 로 청산됐는지(False=horizon 종가)


def first_hit_net_r(enter1: float, sl: float, tp: float, is_stop_entry: bool,
                    fwd: List[object], fee_rate: float, *, slip_bps: float = 0.0,
                    fill_window: int = 0) -> FillResult:
    """long 전용. **is_stop_entry 는 좌표 기하로 판정**(enter1>mark=stop / enter1<mark=retest) — flag 아님
    (S1 교정: flag ON 이 res 부재로 MR 폴백하면 enter1<mark retest 이므로 flag 로 판정하면 phantom 체결).
    stop-entry: high>=enter1 최초봉 체결(위로 돌파). retest: low<=enter1 최초봉 체결(아래로 되돌림).
    체결 후 SL(low<=sl)/TP(high>=tp) first-hit, 동일봉 SL∧TP=SL(보수). risk=enter1−sl.
    slip_bps: stop-entry 체결 슬리피지(long=위로 불리, S3 비대칭 낙관 교정). retest(limit)=슬립 0.
    fill_window: 체결 스캔 봉 상한(0=horizon 전체). 라이브 큐 TTL 근사 — 초과 미체결=unfilled."""
    risk = enter1 - sl
    if risk <= 0:
        return FillResult(False, None, False)
    fee_r = enter1 * (2.0 * fee_rate) / risk
    fw = fill_window if fill_window and fill_window > 0 else len(fwd)
    # 실제 체결가: stop-entry 는 슬리피지 반영(long 위로), retest limit 는 enter1 그대로
    fill_px = enter1 * (1.0 + slip_bps / 10_000.0) if is_stop_entry else enter1
    filled = False
    fill_idx = -1
    for k, b in enumerate(fwd):
        hi, lo = float(b.high), float(b.low)
        if not filled:
            if k >= fw:
                return FillResult(False, None, False)   # 큐 TTL 내 미체결
            trig = (hi >= enter1) if is_stop_entry else (lo <= enter1)
            if not trig:
                continue
            filled = True
            fill_idx = k
            # 체결 봉 내 SL/TP 동시검사(동일봉 SL 우선). SL/TP 는 계획 좌표(slip 은 진입가에만).
            if lo <= sl:
                return FillResult(True, (sl - fill_px) / risk - fee_r, True)
            if hi >= tp:
                return FillResult(True, (tp - fill_px) / risk - fee_r, True)
            continue
        if lo <= sl:
            return FillResult(True, (sl - fill_px) / risk - fee_r, True)
        if hi >= tp:
            return FillResult(True, (tp - fill_px) / risk - fee_r, True)
    if not filled:
        return FillResult(False, None, False)
    # horizon 내 미해소 → 종가청산
    exit_px = float(fwd[-1].close)
    return FillResult(True, (exit_px - fill_px) / risk - fee_r, False)


# ─────────────────────────── breakout 트리거 (가격기반, DonchianVolumeBreakout 로직) ─────────

def donchian_breakout(series: List[object], i: int, donchian: int, vol_mult: float,
                      vol_lb: int) -> bool:
    """앵커 봉 i 가 breakout 발화? close[i]>max(high[i-D..i-1]) ∧ vol[i]>vol_mult·mean(vol[i-V..i-1]).
    bars[0..i]만 사용(lookahead 0)."""
    if i < max(donchian, vol_lb) + 1:
        return False
    prior_high = max(float(series[j].high) for j in range(i - donchian, i))
    if float(series[i].close) <= prior_high:
        return False
    vols = [float(series[j].volume) for j in range(i - vol_lb, i)]
    mv = sum(vols) / len(vols) if vols else 0.0
    if mv <= 0:
        return False
    return float(series[i].volume) > vol_mult * mv


# ─────────────────────────── 판정 집계 ───────────────────────────

@dataclass
class Sub:
    """기하 subgroup(stop=enter1>mark / retest=enter1<mark) 집계."""
    produced: int = 0
    filled: int = 0
    unfilled: int = 0
    resolved: int = 0
    net_rs: List[float] = field(default_factory=list)
    rr_list: List[float] = field(default_factory=list)

    def add(self, net_r: Optional[float], resolved: bool, rr: Optional[float]) -> None:
        self.produced += 1
        if rr is not None:
            self.rr_list.append(rr)
        if net_r is None:
            self.unfilled += 1
            return
        self.filled += 1
        if resolved:
            self.resolved += 1
        self.net_rs.append(net_r)


@dataclass
class Bucket:
    """(flag, population) 별 집계 — 기하로 stop/retest 분리(S1/S2 오귀속 교정)."""
    n_eval: int = 0
    block_reasons: Dict[str, int] = field(default_factory=dict)
    stop: Sub = field(default_factory=Sub)     # enter1>mark: 진짜 breakout stop-entry
    retest: Sub = field(default_factory=Sub)   # enter1<mark: retest / MR 폴백
    stop_htf: Sub = field(default_factory=Sub)     # stop-entry ∧ HTF continuation 필터 통과
    retest_htf: Sub = field(default_factory=Sub)   # retest ∧ HTF 필터 통과(현행 MR 참고)
    stop_retest: Sub = field(default_factory=Sub)  # stop-entry ∧ retest-reclaim 확증(직교 필터)
    # 2026-07-15 quant-reviewer S1 probe: 라이브-등가 체결(확증봉 close@MARKET, fire.py:173 entry=mark)
    #   vs stop_retest(백테 res.hi 체결). risk=fill−sl. overshoot(close≥tp)=라이브 미진입(coord 불변식)=제외.
    stop_retest_live: Sub = field(default_factory=Sub)
    stop_retest_reanchor: Sub = field(default_factory=Sub)  # 대표님(i): TP 재앵커(RR 보존)
    stop_retest_run: Sub = field(default_factory=Sub)       # 대표님(ii): 고정TP 제거 러닝(오버슈트 포착)
    stop_retest_manage: Sub = field(default_factory=Sub)    # ⭐우리 실관리(구조트레일+부분익절) 적용 EV
    stop_retest_retlim: Sub = field(default_factory=Sub)    # ⭐돌파-후-리테스트 지정가(res.hi) + 우리관리
    stop_retest_retlim_pyr: Sub = field(default_factory=Sub)  # ⭐retest-limit + 불타기(pyramid)

    @property
    def produced(self) -> int:
        return self.stop.produced + self.retest.produced

    def add_block(self, reasons: List[str]):
        tag = reasons[-1] if reasons else "produced?"
        self.block_reasons[tag] = self.block_reasons.get(tag, 0) + 1


def _fmt_sub(name: str, s: Sub, n_eval: int) -> None:
    pr = 100 * s.produced / n_eval if n_eval else 0.0
    line = f"    [{name}] produced={s.produced} ({pr:.1f}%)  filled={s.filled}  unfilled={s.unfilled}"
    if s.rr_list:
        line += f"  RR(mean/med)={st.mean(s.rr_list):.2f}/{st.median(s.rr_list):.2f}"
    print(line)
    if s.net_rs:
        n = len(s.net_rs)
        wr = 100 * sum(1 for v in s.net_rs if v > 0) / n
        srt = sorted(s.net_rs)
        p10, p90 = srt[int(n * 0.1)], srt[min(n - 1, int(n * 0.9))]
        ev = sum(s.net_rs) / s.produced if s.produced else 0.0
        print(f"        filled net-R mean={st.mean(s.net_rs):+.4f}R  median={st.median(s.net_rs):+.4f}R"
              f"  win={wr:.1f}%  p10={p10:+.2f} p90={p90:+.2f}  |  EV/produced(미체결=0R)={ev:+.4f}R")
    else:
        print("        filled net-R 표본 0")


def _report_bucket(label: str, b: Bucket) -> None:
    print(f"\n── {label} ──")
    prod_rate = 100 * b.produced / b.n_eval if b.n_eval else 0.0
    print(f"  n_eval={b.n_eval}  produced={b.produced} ({prod_rate:.1f}%)  "
          f"[stop-entry(breakout)={b.stop.produced} · retest/MR폴백={b.retest.produced}]")
    if b.block_reasons:
        top = sorted(b.block_reasons.items(), key=lambda x: -x[1])[:6]
        print(f"  block/skip 사유: " + "  ".join(f"{k}={v}" for k, v in top))
    _fmt_sub("STOP-ENTRY 기하 (enter1>mark)", b.stop, b.n_eval)
    if b.stop_htf.produced:
        pr_pass = 100 * b.stop_htf.produced / b.stop.produced if b.stop.produced else 0.0
        print(f"    └ HTF-filtered (필터통과율 {pr_pass:.0f}% of stop):")
        _fmt_sub("  STOP ∧ HTF continuation", b.stop_htf, b.n_eval)
    if b.stop_retest.produced:
        pr_rc = 100 * b.stop_retest.produced / b.stop.produced if b.stop.produced else 0.0
        print(f"    └ retest-확증 (직교 필터, 확증통과율 {pr_rc:.0f}% of stop):")
        _fmt_sub("  STOP ∧ retest-reclaim 확증", b.stop_retest, b.n_eval)
    if b.stop_retest_live.produced:
        print(f"    └ ⭐retest-확증 LIVE-fill (확증봉 close@MARKET=fire.py 라이브등가, overshoot 제외):")
        _fmt_sub("  STOP ∧ retest-확증 LIVE", b.stop_retest_live, b.n_eval)
    if b.stop_retest_reanchor.produced:
        print(f"    └ ⭐(i) LIVE + TP 재앵커(close+height, RR 보존):")
        _fmt_sub("  STOP ∧ LIVE reanchor-TP", b.stop_retest_reanchor, b.n_eval)
    if b.stop_retest_run.produced:
        print(f"    └ ⭐(ii) LIVE + let-it-run(고정TP 제거, SL만·horizon, 오버슈트 포착):")
        _fmt_sub("  STOP ∧ LIVE run", b.stop_retest_run, b.n_eval)
    if b.stop_retest_manage.produced:
        print(f"    └ ⭐⭐우리 실관리(structure_trail=구조트레일+TP1 부분익절0.5+no-retreat) 적용 EV:")
        _fmt_sub("  STOP ∧ LIVE + 우리관리", b.stop_retest_manage, b.n_eval)
    if b.stop_retest_retlim.produced:
        pr_rl = 100 * b.stop_retest_retlim.produced / b.stop.produced if b.stop.produced else 0.0
        print(f"    └ ⭐⭐돌파-후-리테스트 지정가(res.hi)+우리관리 (되돌림 온 것만, 체결율 {pr_rl:.0f}% of stop):")
        _fmt_sub("  STOP → retest-LIMIT + 우리관리", b.stop_retest_retlim, b.n_eval)
    if b.stop_retest_retlim_pyr.produced:
        print(f"    └ ⭐⭐⭐retest-LIMIT + 불타기(pyramid, 추세확인 add·anti-martingale):")
        _fmt_sub("  STOP → retest-LIMIT + 불타기", b.stop_retest_retlim_pyr, b.n_eval)
    _fmt_sub("RETEST 기하   (enter1<mark)", b.retest, b.n_eval)
    if b.retest_htf.produced:
        _fmt_sub("  RETEST ∧ HTF continuation(현행 참고)", b.retest_htf, b.n_eval)


def run(args) -> None:
    from trade.observe.scanner.binance_live_client import BinanceLiveClient
    client = BinanceLiveClient()

    style = normalize_style(args.style)
    if style is None:
        print(f"invalid style: {args.style}")
        return
    sr_tfs = list(get_style_spec(style).sr_tfs)
    anchor_tf = sr_tfs[0]   # 가장 fine = 그리드/forward 앵커 (day=15m, swing=4h)
    fee_rate = resolve_taker_fee_rate()
    symbols = [s.strip().upper() for s in args.symbols.split(",") if s.strip()]
    p_win = args.p_win

    print("=" * 78)
    print(f"BREAKOUT archetype EV 백테  style={style}  sr_tfs={sr_tfs}  anchor={anchor_tf}")
    print(f"symbols={symbols}  days={args.days}  horizon={args.horizon_bars}bars  step={args.step}")
    print(f"p_win(주입, 양 flag 동일)={p_win}  fee_rate(one-way)={fee_rate}  "
          f"slip_bps(stop)={args.slip_bps}  fill_window={args.fill_window or 'horizon'}  "
          f"donchian={args.donchian} vol_mult={args.vol_mult}")
    print(f"retest-확증: window={args.retest_window}  reclaim_ref={args.reclaim_ref}  "
          f"retest_depth={args.retest_depth}")
    print("=" * 78)

    # 4 buckets: (OFF/ON) × (uncond/breakout-cond)
    buckets = {(f, p): Bucket() for f in ("OFF", "ON") for p in ("uncond", "cond")}
    # ⭐대표님: 신호품질=엔진 native 강도(거래량배수·돌파거리). retest-limit cond 트레이드별 (강도, net_r)
    #   기록 → tercile net-R 로 "강할수록 outcome 좋은가"(predictive=차등사이징 정당) 검증.
    strength_rows: List[tuple] = []
    # 엔진-own-level arms (DonchianVolumeBreakout 자기 채널레벨, breakout-conditioned only)
    own_conf = Sub()   # (b) own-level + retest-확증 (근사: entry=L, SL=L−1×ATR, TP=L+range)
    own_imm = Sub()    # (c) own-level 즉시(확증無)
    own_live = Sub()   # (d) own-level + retest-확증, **엔진 _build_signal 실 SL/TP 기하** (라이브 정합)
    own_limit_C = Sub()  # (e) L 지정가 정직 resting(dip=low≤L 무조건 체결, reclaim 필터無, breakdown 포함)
    own_hybrid = Sub()   # (f) reclaim-gated limit@L hybrid — 확증(reclaim) 본 후 *이후* 재dip 체결(정직 (b))

    for sym in symbols:
        series_by_tf: Dict[str, List[object]] = {}
        for tf in sr_tfs:
            s = fetch_series(client, sym, tf, args.days)
            series_by_tf[tf] = s
        # HTF continuation 필터용 1h 시리즈(swing sr_tfs 엔 1h 부재 → 별도 fetch). day 는 이미 보유.
        series_1h = series_by_tf.get("1h") or fetch_series(client, sym, "1h", args.days)
        anchor = series_by_tf[anchor_tf]
        if len(anchor) < args.warmup + args.horizon_bars + 5:
            print(f"[{sym}] 앵커 봉 부족 ({len(anchor)}) — skip")
            continue
        tf_ms = _TF_MS[anchor_tf]
        n = len(anchor)
        used = 0
        n_bo = 0
        # 매 봉 breakout 조건 판정(cond 모집단은 전 breakout 봉 포함 — 앵커 stride 무관).
        #   uncond 는 stride 로 표집. breakout 봉 OR 그리드 봉만 build_zone_scenario 호출.
        for i in range(args.warmup, n - args.horizon_bars - args.retest_window):
            is_bo = donchian_breakout(anchor, i, args.donchian, args.vol_mult, args.vol_lb)
            on_grid = ((i - args.warmup) % args.step == 0)
            if not is_bo and not on_grid:
                continue
            anchor_close_ms = _ts_ms(anchor[i]) + tf_ms
            mark = float(anchor[i].close)
            snap = build_snapshot(sym, mark, series_by_tf, anchor_close_ms)
            fwd = anchor[i + 1:i + 1 + args.horizon_bars]
            # retest-확증 arm 은 확증봉 이후 horizon 을 보려면 더 긴 forward 필요
            fwd_ext = anchor[i + 1:i + 1 + args.horizon_bars + args.retest_window]
            if len(fwd) < 5:
                continue
            # HTF continuation 필터(마감 1h 만, lookahead 0): 1h 봉 close+1h_ms <= anchor_close
            c1h = [c for c in series_1h if _ts_ms(c) + _TF_MS["1h"] <= anchor_close_ms][-100:]
            htf_pass = htf_continuation_pass(c1h)   # True/False/None
            pops = (["uncond"] if on_grid else []) + (["cond"] if is_bo else [])
            if not pops:
                continue
            used += 1
            if is_bo:
                n_bo += 1
                # ── 엔진-own-level arms (전략 자기판단): Donchian 자기 채널레벨 앵커 ──
                ch, cl = donchian_levels(anchor, i, args.donchian)
                H = ch - cl
                atr_t = causal_atr(anchor, i)
                if H > 0 and atr_t and atr_t > 0:
                    k_sl = args.own_sl_k * atr_t
                    # (c) own-level 즉시(확증無): entry=breakout close(mark, taker), SL=level 아래, TP=measured move
                    sl_c, tp_c = ch - k_sl, ch + H
                    rr_c = (tp_c - mark) / (mark - sl_c) if (mark - sl_c) > 0 else None
                    r_imm = resolve_first_hit(mark, sl_c, tp_c, fwd, fee_rate, slip_bps=args.slip_bps)
                    if r_imm is not None:
                        own_imm.add(r_imm[0], r_imm[1], rr_c)
                    # (b) own-level + retest-확증(strict, 단일레벨 L=ch): 확증봉 이후 limit 진입 at L
                    cc = retest_confirmed(fwd_ext, ch, ch, args.retest_window, "hi", "hi")
                    if cc is not None:
                        post = fwd_ext[cc + 1:cc + 1 + args.horizon_bars]
                        if len(post) >= 5:
                            sl_b, tp_b = ch - k_sl, ch + H
                            rr_b = (tp_b - ch) / (ch - sl_b) if (ch - sl_b) > 0 else None
                            r_b = resolve_first_hit(ch, sl_b, tp_b, post, fee_rate, slip_bps=0.0)
                            if r_b is not None:
                                own_conf.add(r_b[0], r_b[1], rr_b)
                    # (d) own-level LIVE 기하 — DonchianVolumeBreakout._build_signal(long) 정확 재현.
                    #   C=mark(=anchor[i].close=breakout close), ch=channel_break(돌파레벨 L),
                    #   cl=channel_bound(반대편 채널). 엔진 SL/TP = 절대가(fill 기준 재계산 금지 —
                    #   라이브 position_monitor 가 scenario 절대 SL/TP 사용). 진입=확증봉 시장가(reclaim close).
                    #   엔진 기본값: ATR_SL_MULT=1.2 · RR_TARGET=1.6. apply_sltp_multiplier(변동성 배수 ~1.0)
                    #   는 정직 한계로 생략(주석). breakout-conditioned + retest-reclaim 확증 후에만 진입.
                    C = mark
                    atr_stop = C - 1.2 * atr_t                 # 엔진 CRYPTO_DONCHIAN_VOLUME_ATR_SL_MULT=1.2
                    stop_loss = max(cl, atr_stop)              # max(channel_bound, atr_stop)
                    if stop_loss >= C:
                        stop_loss = atr_stop
                    risk_C = C - stop_loss                     # >0 아니면 skip (엔진 risk<=0 return None)
                    if risk_C > 0:
                        tp1 = C + 1.6 * risk_C                 # 엔진 CRYPTO_DONCHIAN_VOLUME_RR_TARGET=1.6
                        cc_l = retest_confirmed(fwd_ext, ch, ch, args.retest_window, "hi", "hi")
                        if cc_l is not None:
                            post_l = fwd_ext[cc_l + 1:cc_l + 1 + args.horizon_bars]
                            if len(post_l) >= 5:
                                fill = float(fwd_ext[cc_l].close)   # reclaim close(시장가, ≥L; slip_bps=0 근사)
                                rr_live = ((tp1 - fill) / (fill - stop_loss)
                                           if (fill - stop_loss) > 0 else None)
                                # SL/TP 는 엔진 절대가(stop_loss, tp1) 그대로 — fill 기준 재계산 금지.
                                r_live = resolve_first_hit(fill, stop_loss, tp1, post_l,
                                                           fee_rate, slip_bps=0.0)
                                if r_live is not None:
                                    own_live.add(r_live[0], r_live[1], rr_live)
                    # (e) L 지정가 정직 resting — (b) own_conf 의 lookahead 착시 반증용.
                    #   (b)/(d)/(a) 는 "retest_confirmed(low≤L ∧ close≥L reclaim)한 봉만" 집계 = close 로
                    #   체결 사후필터 = 미세 lookahead(reclaim 실패=breakdown 을 표본에서 배제). 실제 resting
                    #   지정가는 dip(low≤L) 시 reclaim 무관 전부 체결(breakdown 포함). Option C = 정직 실현가능.
                    #   무장=봉 i(마감), 체결·판정=fwd_ext(i 이후)만 → lookahead 0. 체결봉 j 포함부터 first-hit
                    #   (체결봉이 SL=L−kATR 까지 더 내려갔으면 즉시 −1R = breakdown 정직 반영, SL-first).
                    sl_e, tp_e = ch - k_sl, ch + H
                    rr_e = (tp_e - ch) / (ch - sl_e) if (ch - sl_e) > 0 else None
                    j_fill = None
                    w_e = min(args.retest_window, len(fwd_ext))
                    for j in range(w_e):
                        if float(fwd_ext[j].low) <= ch:   # dip=low≤L → resting 지정가 체결(reclaim 무관)
                            j_fill = j
                            break
                    if j_fill is not None:
                        post_e = fwd_ext[j_fill:j_fill + 1 + args.horizon_bars]  # 체결봉 포함
                        if len(post_e) >= 5:
                            r_e = resolve_first_hit(ch, sl_e, tp_e, post_e, fee_rate, slip_bps=0.0)
                            if r_e is not None:
                                own_limit_C.add(r_e[0], r_e[1], rr_e)
                    # (f) reclaim-gated limit@L hybrid — (b) 의 정직·실현가능 버전 (적대검증 gap 봉합).
                    #   확증(reclaim close≥L)을 *본 후* L 지정가 무장 → 그 *이후* 봉에서 재-dip(low≤L) 시 체결.
                    #   확증 정보를 정직하게 사용(미래 종가 안 씀 — 확증봉은 봉 i 이후 fwd_ext 마감, 진입은 그
                    #   *이후* 봉의 low). (b) phantom(확증봉 즉시체결 가정) 제거 · (e) breakdown 과다도 회피.
                    #   확증 후 재-dip 없으면 미집계(winner 놓침 정직 반영). SL/TP = level-anchored 절대가.
                    cc_h = retest_confirmed(fwd_ext, ch, ch, args.retest_window, "hi", "hi")
                    if cc_h is not None:
                        post_scan = fwd_ext[cc_h + 1:cc_h + 1 + args.retest_window]
                        j_rel = None
                        for jr in range(len(post_scan)):
                            if float(post_scan[jr].low) <= ch:   # 확증 *이후* 재-dip → L 지정가 체결
                                j_rel = jr
                                break
                        if j_rel is not None:
                            g = cc_h + 1 + j_rel                 # fwd_ext 절대 index (체결봉)
                            post_h = fwd_ext[g:g + 1 + args.horizon_bars]  # 체결봉 포함부터 first-hit
                            if len(post_h) >= 5:
                                sl_h, tp_h = ch - k_sl, ch + H
                                rr_h = (tp_h - ch) / (ch - sl_h) if (ch - sl_h) > 0 else None
                                r_h = resolve_first_hit(ch, sl_h, tp_h, post_h, fee_rate, slip_bps=0.0)
                                if r_h is not None:
                                    own_hybrid.add(r_h[0], r_h[1], rr_h)

            for flag in ("OFF", "ON"):
                os.environ["CRYPTO_ARCHETYPE_BREAKOUT_ENABLED"] = "1" if flag == "ON" else "0"
                br: List[str] = []
                sc = build_zone_scenario(snap, "long", _BREAKOUT_ENGINE,
                                         scenario_type=None, trade_style=style,
                                         block_reason=br, p_win=p_win)
                # 좌표 기하 판정(S1 교정): flag 아닌 enter1 vs mark 로 stop/retest 분류.
                if sc is not None:
                    enter1, sl, tp = float(sc.enter1), float(sc.structural_sl), float(sc.tp)
                    risk = enter1 - sl
                    rr = (tp - enter1) / risk if risk > 0 else None
                    is_stop = enter1 > mark
                    fr = first_hit_net_r(enter1, sl, tp, is_stop, fwd, fee_rate,
                                         slip_bps=(args.slip_bps if is_stop else 0.0),
                                         fill_window=args.fill_window)
                    # retest-reclaim 확증 arm (stop-entry 만, 직교 필터): 확증봉 c 이후 horizon first-hit
                    rc = None
                    rc_live = None
                    rc_reanchor = None   # 대표님(i): TP 재앵커=close+height (RR 보존)
                    rc_run = None        # 대표님(ii): 고정TP 제거, SL만·horizon 러닝 (오버슈트 포착)
                    rc_manage = None     # ⭐대표님 지시(2026-07-15): 우리 실관리(구조트레일+TP1 부분익절) 적용 EV
                    rc_retlim = None     # ⭐대표님: "돌파하고 리테스트 진입"=res.hi 지정가(되돌림 체결)+우리관리
                    rc_retlim_pyr = None # ⭐대표님: retest-limit 진입 + 불타기(struct_pyramid, 추세확인 add)
                    if is_stop:
                        c = retest_confirmed(fwd_ext, float(sc.target_lo), float(sc.target_hi),
                                             args.retest_window, args.reclaim_ref, args.retest_depth)
                        if c is not None:
                            post = fwd_ext[c + 1:c + 1 + args.horizon_bars]
                            if len(post) >= 5:
                                rc = first_hit_net_r(enter1, sl, tp, True, post, fee_rate,
                                                     slip_bps=args.slip_bps, fill_window=args.fill_window)
                                # S1 probe(라이브-등가): 확증봉 close@MARKET 진입(fire.py:173 entry=mark),
                                #   risk=fill−sl, overshoot(close≥tp)=라이브 coord 불변식 미진입=제외.
                                _cc = float(fwd_ext[c].close) * (1.0 + args.slip_bps / 10_000.0)
                                _rk = _cc - sl
                                if _rk > 0:
                                    _fee = _cc * (2.0 * fee_rate) / _rk
                                    _height = tp - enter1   # measured-move 폭(res.hi 기준)

                                    def _scan(_tp_target):
                                        """post 에서 SL(low≤sl)/TP(high≥target, None=무TP) first-hit → (net_r, resolved)."""
                                        for _b in post:
                                            if float(_b.low) <= sl:
                                                return (sl - _cc) / _rk - _fee, True
                                            if _tp_target is not None and float(_b.high) >= _tp_target:
                                                return (_tp_target - _cc) / _rk - _fee, True
                                        return (float(post[-1].close) - _cc) / _rk - _fee, False

                                    # 고정TP(원판정): overshoot(close≥tp)=라이브 coord 불변식 미진입=제외
                                    if _cc < tp:
                                        _nr, _rv = _scan(tp)
                                        rc_live = (_nr, _rv, (tp - _cc) / _rk)
                                    # (i) 재앵커: TP=close+height (RR≈원래대로 보존)
                                    if _height > 0:
                                        _nr2, _rv2 = _scan(_cc + _height)
                                        rc_reanchor = (_nr2, _rv2, _height / _rk)
                                    # (ii) let-it-run: 고정TP 제거 (SL 만·horizon 러닝 = 오버슈트 포착 상한)
                                    _nr3, _rv3 = _scan(None)
                                    rc_run = (_nr3, _rv3, _height / _rk if _height > 0 else 0.0)
                                    # ⭐대표님 지시: 우리 실관리(policy_structure_trail=구조트레일+TP1 부분익절 0.5
                                    #   +no-retreat, swing_frac3/struct_buf0.5) 적용. coord 불변식(sl<entry<tp) 만
                                    #   (라이브 fire.py:133 동형 — overshoot 제외). atr_r=sc.atr/risk.
                                    if sl < _cc < tp and _height > 0:
                                        from scripts.analysis.manage_replay import (
                                            ReplayPos as _RP, policy_structure_trail as _pst,
                                            FEE_ROUNDTRIP as _FEE,
                                        )
                                        _atr = float(getattr(sc, "atr", 0.0) or 0.0)
                                        _atr_r = (_atr / _rk) if _rk > 0 and _atr > 0 else 1.0
                                        _pos = _RP(symbol=sym, is_long=True, avg_entry=_cc, risk=_rk,
                                                   init_sl=sl, tp1=tp, tp2=None, open_ms=0, close_ms=0,
                                                   actual_net_r=None, signal="breakout", style="swing")
                                        _gross = _pst(_pos, post, atr_r=_atr_r,
                                                      cfg={"swing_frac": 3, "struct_buf": 0.5, "partial": 0.5})
                                        rc_manage = (_gross - _cc * _FEE / _rk, True, _height / _rk)
                        # ⭐대표님: "돌파하고 리테스트 진입" — reclaim 확증 무관·독립(survivorship 0).
                        #   돌파(high≥enter1=res.hi) 후 되돌림(low≤enter1) 첫 봉에 res.hi 지정가 체결(realistic
                        #   좋은가격). 되돌림 안 오면 miss(강한 돌파 놓침)·되돌림이 breakdown이면 SL 포함. 우리관리.
                        _rk_l = enter1 - sl
                        if _rk_l > 0 and tp > enter1:
                            _bk = next((_k for _k, _b in enumerate(fwd_ext)
                                        if float(_b.high) >= enter1), None)
                            _rt = None
                            if _bk is not None:
                                _rt = next((_k for _k in range(_bk + 1, len(fwd_ext))
                                            if float(fwd_ext[_k].low) <= enter1), None)
                            if _rt is not None:
                                _post_rt = fwd_ext[_rt + 1:_rt + 1 + args.horizon_bars]
                                if len(_post_rt) >= 5:
                                    from scripts.analysis.manage_replay import (
                                        ReplayPos as _RP2, policy_structure_trail as _pst2,
                                        FEE_ROUNDTRIP as _FEE2,
                                    )
                                    _atr2 = float(getattr(sc, "atr", 0.0) or 0.0)
                                    _atr_r2 = (_atr2 / _rk_l) if _rk_l > 0 and _atr2 > 0 else 1.0
                                    _pos2 = _RP2(symbol=sym, is_long=True, avg_entry=enter1, risk=_rk_l,
                                                 init_sl=sl, tp1=tp, tp2=None, open_ms=0, close_ms=0,
                                                 actual_net_r=None, signal="breakout", style="swing")
                                    _g2 = _pst2(_pos2, _post_rt, atr_r=_atr_r2,
                                                cfg={"swing_frac": 3, "struct_buf": 0.5, "partial": 0.5})
                                    rc_retlim = (_g2 - enter1 * _FEE2 / _rk_l, True, (tp - enter1) / _rk_l)
                                    # ⭐대표님: retest-limit 진입 + 불타기(Turtle ½N, winner+구조확인 add·anti-martingale)
                                    from scripts.analysis.manage_replay import policy_struct_pyramid as _pyr
                                    _gp = _pyr(_pos2, _post_rt, atr_r=_atr_r2,
                                               cfg={"swing_frac": 3, "struct_buf": 0.5, "pyr_step_n": 0.5,
                                                    "pyr_add_w": 0.5, "pyr_max_adds": 2})
                                    rc_retlim_pyr = (_gp - enter1 * _FEE2 / _rk_l, True, (tp - enter1) / _rk_l)
                for pop in pops:
                    b = buckets[(flag, pop)]
                    b.n_eval += 1
                    if sc is None:
                        b.add_block(br)
                        continue
                    sub = b.stop if is_stop else b.retest
                    sub.add(fr.net_r if fr.filled else None, fr.resolved, rr)
                    # HTF continuation 필터 통과분 별도 집계(신호품질 arm)
                    if htf_pass is True:
                        (b.stop_htf if is_stop else b.retest_htf).add(
                            fr.net_r if fr.filled else None, fr.resolved, rr)
                    # retest-확증 통과분(stop-entry 만) — 확증 안 된 건 미집계(제외)
                    if is_stop and rc is not None:
                        b.stop_retest.add(rc.net_r if rc.filled else None, rc.resolved, rr)
                    if is_stop and rc_live is not None:
                        b.stop_retest_live.add(rc_live[0], rc_live[1], rc_live[2])
                    if is_stop and rc_reanchor is not None:
                        b.stop_retest_reanchor.add(rc_reanchor[0], rc_reanchor[1], rc_reanchor[2])
                    if is_stop and rc_run is not None:
                        b.stop_retest_run.add(rc_run[0], rc_run[1], rc_run[2])
                    if is_stop and rc_manage is not None:
                        b.stop_retest_manage.add(rc_manage[0], rc_manage[1], rc_manage[2])
                    if is_stop and rc_retlim is not None:
                        b.stop_retest_retlim.add(rc_retlim[0], rc_retlim[1], rc_retlim[2])
                    if is_stop and rc_retlim_pyr is not None:
                        b.stop_retest_retlim_pyr.add(rc_retlim_pyr[0], rc_retlim_pyr[1], rc_retlim_pyr[2])
        print(f"[{sym}] anchor_bars={n} evaluated={used} breakout_bars={n_bo}")

    os.environ["CRYPTO_ARCHETYPE_BREAKOUT_ENABLED"] = "0"   # 원상복구

    # ─── 리포트 ───
    print("\n" + "#" * 78)
    print("# 결과 (produced=시나리오 생성 · filled=forward 체결 · net-R=first-hit, fee 차감)")
    print("#" * 78)
    for pop, plabel in (("cond", "BREAKOUT-CONDITIONED (핵심 판정 — 가격기반 breakout 발화 모집단)"),
                        ("uncond", "UNCONDITIONED (전 그리드 — 기하 broad 참고)")):
        print(f"\n{'='*78}\n[{plabel}]\n{'='*78}")
        off, on = buckets[("OFF", pop)], buckets[("ON", pop)]
        _report_bucket(f"flag OFF (현행)  pop={pop}", off)
        _report_bucket(f"flag ON  (breakout archetype)  pop={pop}", on)
        # 판정 — 핵심 대조는 [flag ON 의 STOP-ENTRY 기하(진짜 breakout)] vs [flag OFF 전체(현행 진입)].
        #   flag ON 의 retest subgroup 은 res 부재 MR 폴백(현행과 동일 성격) = 오염분리 표기.
        on_bo = on.stop                              # 진짜 breakout stop-entry
        off_all_net = off.stop.net_rs + off.retest.net_rs
        off_prod = off.produced
        on_bo_m = st.mean(on_bo.net_rs) if on_bo.net_rs else 0.0
        on_bo_ev = sum(on_bo.net_rs) / on_bo.produced if on_bo.produced else 0.0
        off_m = st.mean(off_all_net) if off_all_net else 0.0
        off_ev = sum(off_all_net) / off_prod if off_prod else 0.0
        on_bo_pr = on_bo.produced / on.n_eval if on.n_eval else 0.0
        off_pr = off_prod / off.n_eval if off.n_eval else 0.0
        print(f"\n  ▶ 판정 [{pop}]  (핵심 = flag ON 의 STOP-ENTRY subgroup = 진짜 breakout 기하)")
        print(f"    flag ON breakout(stop): produced율={on_bo_pr*100:.1f}%  filled net-R mean={on_bo_m:+.4f}R"
              f"  EV/produced={on_bo_ev:+.4f}R  (n_fill={len(on_bo.net_rs)})")
        print(f"    flag OFF 현행(전체):     produced율={off_pr*100:.1f}%  filled net-R mean={off_m:+.4f}R"
              f"  EV/produced={off_ev:+.4f}R  (n_fill={len(off_all_net)})")
        print(f"    ⚠️ flag ON 의 retest/MR폴백 {on.retest.produced}건은 오염분리(현행과 동일 성격, breakout 아님)")
        verdict_ev = "✅ +EV" if on_bo_m > 0 else "❌ -EV(STOP)"
        print(f"    → breakout 기하(unfiltered) filled net-R mean = {on_bo_m:+.4f}R  {verdict_ev}")
        freq_sup = "우월" if on_bo_pr > off_pr else "열위/동등"
        ev_sup = "우월" if on_bo_ev >= off_ev else "열위"
        print(f"    → 현행 대비: frequency(produced율) {freq_sup} · EV/produced {ev_sup}")
        # ── 신호품질 arm: HTF-filtered breakout (핵심 후속질문) ──
        hf = on.stop_htf
        if hf.net_rs:
            n = len(hf.net_rs)
            wr = 100 * sum(1 for v in hf.net_rs if v > 0) / n
            hf_m = st.mean(hf.net_rs)
            hf_ev = sum(hf.net_rs) / hf.produced if hf.produced else 0.0
            # RR 2.1 breakeven WR ≈ 32%
            be_wr = 100 * (1.0 / (1.0 + st.mean(hf.rr_list))) if hf.rr_list else 32.0
            gate = "✅ 관문해소" if (wr > be_wr and hf_m > 0) else "❌ 여전히 부족"
            print(f"    ▶▶ HTF-filtered breakout: n_fill={n}  WR={wr:.1f}%  (breakeven≈{be_wr:.1f}%)  "
                  f"filled net-R mean={hf_m:+.4f}R  EV/produced={hf_ev:+.4f}R  → {gate}")
            if n < 30:
                print(f"       ⚠️ 과소표본(n_fill={n}<30) — 판정 신뢰도 낮음, 표본 확대 필요")
        else:
            print("    ▶▶ HTF-filtered breakout: 필터 통과 체결 표본 0 (필터가 breakout 을 전량 억제)")
        # ── 직교 확증 arm: retest-reclaim 확증 breakout (결정적 후속질문) ──
        rc = on.stop_retest
        if rc.net_rs:
            n = len(rc.net_rs)
            wr = 100 * sum(1 for v in rc.net_rs if v > 0) / n
            rc_m = st.mean(rc.net_rs)
            rc_ev = sum(rc.net_rs) / rc.produced if rc.produced else 0.0
            be_wr = 100 * (1.0 / (1.0 + st.mean(rc.rr_list))) if rc.rr_list else 32.0
            pr = 100 * rc.produced / on.stop.produced if on.stop.produced else 0.0
            gate = "✅ 관문해소" if (wr > be_wr and rc_m > 0) else "❌ 여전히 부족"
            print(f"    ▶▶ retest-확증 breakout: 확증율={pr:.0f}%  n_fill={n}  WR={wr:.1f}%  "
                  f"(breakeven≈{be_wr:.1f}%)  filled net-R mean={rc_m:+.4f}R  EV/produced={rc_ev:+.4f}R  → {gate}")
            if n < 30:
                print(f"       ⚠️ 과소표본(n_fill={n}<30) — 판정 신뢰도 낮음, 표본 확대 필요")
        else:
            print("    ▶▶ retest-확증 breakout: 확증 통과 체결 표본 0 (되돌림-reclaim 확증 미발생)")

    # ─── 엔진-own-level vs funnel 비교 (대표님 개별-주문 아키텍처 결정 근거) ───
    print(f"\n{'='*78}\n[엔진-own-level(전략 자기판단) vs funnel(zone 귀속) — 개별-주문 아키텍처 EV 근거]\n{'='*78}")
    print(f"  own-level = DonchianVolumeBreakout 자기 채널레벨(prior-{args.donchian}bar high/low), breakout-conditioned")
    print(f"  own SL = level − {args.own_sl_k}×ATR · TP = level + 채널range(measured move)")
    funnel_conf = buckets[("ON", "cond")].stop_retest      # (a) funnel res.hi + 확증

    def _own_line(tag: str, s: Sub) -> None:
        if not s.net_rs:
            print(f"  {tag:38} 체결 표본 0")
            return
        n = len(s.net_rs)
        wr = 100 * sum(1 for v in s.net_rs if v > 0) / n
        m = st.mean(s.net_rs)
        ev = sum(s.net_rs) / s.produced if s.produced else 0.0
        be = 100 * (1.0 / (1.0 + st.mean(s.rr_list))) if s.rr_list else 32.0
        rr = st.mean(s.rr_list) if s.rr_list else 0.0
        warn = "  ⚠️n<30" if n < 30 else ""
        vd = "✅+EV" if m > 0 else "❌−EV"
        print(f"  {tag:40} n={n:<4} WR={wr:4.1f}% (be≈{be:4.1f}%) RR={rr:.2f} "
              f"net-R mean={m:+.4f}R EV={ev:+.4f}R {vd}{warn}")

    _own_line("(a) funnel(zone res.hi)+확증", funnel_conf)
    _own_line("(b) engine-own-level+확증", own_conf)
    _own_line("(c) engine-own-level 즉시(확증無)", own_imm)
    _own_line("(d) engine-own-level LIVE기하(엔진 실SL/TP)", own_live)
    _own_line("(e) own-level LIMIT@L 정직(reclaim필터無·breakdown포함)", own_limit_C)
    _own_line("(f) own-level reclaim-gated limit hybrid(정직 (b))", own_hybrid)
    ob_m = st.mean(own_conf.net_rs) if own_conf.net_rs else 0.0
    oc_m = st.mean(own_imm.net_rs) if own_imm.net_rs else 0.0
    ol_m = st.mean(own_live.net_rs) if own_live.net_rs else 0.0
    oe_m = st.mean(own_limit_C.net_rs) if own_limit_C.net_rs else 0.0
    of_m = st.mean(own_hybrid.net_rs) if own_hybrid.net_rs else 0.0
    fa_m = st.mean(funnel_conf.net_rs) if funnel_conf.net_rs else 0.0
    print("\n  ▶ 판정 (엔진-own-level 아키텍처)")
    print(f"    · own-level+확증 +EV? {'✅' if ob_m > 0 else '❌'} ({ob_m:+.4f}R)")
    print(f"    · funnel+확증 대비 우월? {'✅ own 우월' if ob_m > fa_m else '❌ funnel 우월/동등'} "
          f"(own {ob_m:+.4f} vs funnel {fa_m:+.4f})")
    print(f"    · own-level 확증無 −EV? {'✅ (확증 필수 재확인)' if oc_m < 0 else '❌ (확증無도 +EV)'} ({oc_m:+.4f}R)")
    # ── (d) LIVE 기하 판정 (라이브 own-level 진입경로 실 SL/TP 정합 — 핵심 결정) ──
    nl = len(own_live.net_rs)
    ol_vd = "✅ +EV(mean>0)" if ol_m > 0 else "❌ −EV(mean≤0)"
    print(f"    · (d) LIVE 기하(엔진 실 SL/TP) +EV? {ol_vd} ({ol_m:+.4f}R, n_fill={nl})")
    delta = ol_m - ob_m
    print(f"      vs (b) 근사기하: {'우월' if ol_m > ob_m else '열위/동등'} "
          f"(LIVE {ol_m:+.4f} − 근사 {ob_m:+.4f} = {delta:+.4f}R)")
    if nl < 30:
        print(f"      ⚠️ 과소표본(n_fill={nl}<30) — LIVE 기하 판정 신뢰도 낮음, 표본 확대 필요")
    # ── (e) 정직 resting 지정가 판정 ((b) own_conf 의 lookahead 착시 반증) ──
    ne = len(own_limit_C.net_rs)
    oe_vd = "✅ +EV(mean>0)" if oe_m > 0 else "❌ −EV(mean≤0)"
    print(f"    · (e) LIMIT@L 정직(reclaim필터無·breakdown포함) +EV? {oe_vd} ({oe_m:+.4f}R, n_fill={ne})")
    be_delta = ob_m - oe_m
    la_verdict = ("✅ (b)의 +EV 는 lookahead 착시 확정 (reclaim 종가 사후필터가 breakdown 배제)"
                  if be_delta > 0.15 else
                  "△ (b)−(e) 괴리 작음 — (b) +EV 상당분 실현가능")
    print(f"      (b) own_conf 대비: (b) {ob_m:+.4f} − (e) {oe_m:+.4f} = Δ{be_delta:+.4f}R  → {la_verdict}")
    if ne < 30:
        print(f"      ⚠️ 과소표본(n_fill={ne}<30) — 정직 지정가 판정 신뢰도 낮음")
    # ── (f) reclaim-gated hybrid 판정 (적대검증 gap 봉합 — 정직 실현가능 (b)) ──
    nf = len(own_hybrid.net_rs)
    of_vd = "✅ +EV(mean>0)" if of_m > 0 else "❌ −EV(mean≤0)"
    print(f"    · (f) reclaim-gated hybrid(정직 (b)) +EV? {of_vd} ({of_m:+.4f}R, n_fill={nf})")
    # 확증 후 재-dip 체결율 = winner 놓침 규모 (own_hybrid.produced=재dip체결·own_conf.produced=확증총수)
    fill_rate = 100 * own_hybrid.produced / own_conf.produced if own_conf.produced else 0.0
    print(f"      확증 후 재-dip 체결율={fill_rate:.0f}% (확증 {own_conf.produced}건 중 {own_hybrid.produced}건 체결"
          f" — 나머지 {own_conf.produced - own_hybrid.produced}건=확증 후 미복귀=winner 놓침)")
    if of_m > 0:
        print(f"      → ✅ 정직 +EV 경로 발견 ((f) 가 realizable — 이게 fix)")
    else:
        print(f"      → ❌ breakout own-level 진입 전 realizable 기하 −EV 확정 "
              f"((b) phantom 착시 · (d)/(e)/(f) 실현가능 전부 −EV)")
    if nf < 30:
        print(f"      ⚠️ 과소표본(n_fill={nf}<30) — hybrid 판정 신뢰도 낮음")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--style", default="day", help="day / swing (scalp 도 가능하나 task 범위=day/swing)")
    ap.add_argument("--symbols", default="BTCUSDT,ETHUSDT,SOLUSDT,XRPUSDT,DOGEUSDT")
    ap.add_argument("--days", type=int, default=60, help="klines lookback(일). swing 은 1w 위해 크게(예 500)")
    ap.add_argument("--horizon-bars", dest="horizon_bars", type=int, default=96,
                    help="forward first-hit 앵커 봉 수(day 15m·96=24h / swing 4h·60=10d)")
    ap.add_argument("--step", type=int, default=4, help="그리드 간격(앵커 봉)")
    ap.add_argument("--warmup", type=int, default=120, help="앵커 시리즈 워밍업 봉(HTF/ATR 확보)")
    ap.add_argument("--p-win", dest="p_win", type=float, default=0.505,
                    help="주입 p_win(양 flag 동일, 결정론). 라이브 default=prior_trend 0.505. 0.40=문헌값 민감도")
    ap.add_argument("--slip-bps", dest="slip_bps", type=float, default=1.0,
                    help="stop-entry 체결 슬리피지(bp, long 위로 불리 — S3 비대칭 낙관 교정). retest=0")
    ap.add_argument("--fill-window", dest="fill_window", type=int, default=0,
                    help="체결 스캔 봉 상한(0=horizon 전체=라이브 큐 미체결 무제한 근사). 라이브 TTL 캡 실험용")
    ap.add_argument("--retest-window", dest="retest_window", type=int, default=8,
                    help="retest-확증 창(트리거 후 N봉 내 되돌림-reclaim. day 8·swing 12 권장)")
    ap.add_argument("--reclaim-ref", dest="reclaim_ref", default="hi", choices=["hi", "lo", "mid"],
                    help="reclaim 기준: hi=close>=res.hi(완전 reclaim) / lo=close>=res.lo(band hold) / mid")
    ap.add_argument("--retest-depth", dest="retest_depth", default="hi", choices=["hi", "lo"],
                    help="retest 깊이: hi=low<=res.hi(level 터치) / lo=low<=res.lo(band 아래 dip, 엄격)")
    ap.add_argument("--own-sl-k", dest="own_sl_k", type=float, default=1.0,
                    help="엔진-own-level SL = level − k×ATR(structural tight stop below own level)")
    ap.add_argument("--donchian", type=int, default=20, help="breakout: prior-D high 돌파")
    ap.add_argument("--vol-mult", dest="vol_mult", type=float, default=1.5, help="breakout: vol>k·평균")
    ap.add_argument("--vol-lb", dest="vol_lb", type=int, default=20, help="breakout: 거래량 평균 lookback")
    run(ap.parse_args())


if __name__ == "__main__":
    main()
