"""manage_replay.py — 최근 실제 포지션 × 1m klines 오프라인 반사실 관리 replay 하니스.

대표님 지시(2026-07-13): "매매 포지션관리는 최근 포지션 잡아서 테스트 — 이렇게 했으면 얼마 벌고
손실 얼마 줄이는지 그거만 체크하고 바로 실제 시스템 재편." 이 스크립트가 그 측정 엔진이다.
POSITION_MGMT_REDESIGN.md 슬라이스 0 — 이후 모든 관리 변경(연속 conviction 트레일·scale-out·
구조파괴 컷)을 여기에 policy 로 꽂아 baseline 대비 Δ(수익/손실축소/MFE capture)를 오프라인 확정한다.

## 조립 (3 building block — 신규 산출 0)
1. 포지션 소스 = build_learning_positions(trades, venue="paper") — net-R SSOT(r_multiple_net, gross 금지).
   opener_id 로 raw opener 조인 → initial_entry_price·initial_stop_loss·tp1·tp2.
2. 가격경로 = BinanceLiveClient.get_klines_range(sym,"1m",open_ms,end_ms) (analyze_early_exit 재사용,
   공개 GET = 정책 허용 read-only). None=fetch_failed / []=empty_range 구분 카운트.
3. 관리 시뮬 = bar-by-bar barrier vs dynamic (m7_dynamic_manage 루프 이식, 합성진입→실포지션).

## R 좌표계 (reconstructor 정합 — S2 경고 준수)
R(P) = (P − avg_entry)·sign / risk,  risk = |initial_entry − initial_stop_loss|.
baseline·counterfactual 둘 다 이 좌표 + 동일 fee 모델 → Δ만 load-bearing(절대 EV 아님).

## lookahead 0 (S0 불변식)
바 j 결정 = bars[0..j] 정보만. 동일봉 SL·TP 동시 터치 = 보수적 SL 우선. 트레일 tighten 은 peak 를
현재봉으로 갱신하되 청산 평가는 *다음봉*부터(m7 동일 — 동일봉 intra-bar lookahead 차단).

usage:
  python3 scripts/analysis/manage_replay.py [--venue paper] [--max-n 80] [--trail-k 2.0] [--partial 0.5]
  python3 scripts/analysis/manage_replay.py --style swing --since 2026-07-01
"""
from __future__ import annotations

import argparse
import json
import os
import statistics as st
import sys
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config.settings import Settings  # noqa: E402
from trade.learn.position_reconstructor import build_learning_positions
from trade.learn.trade_log_reader import load_raw_trades

# 1m klines 디스크 캐시(재실행 시 재fetch 회피 — client in-memory 캐시 위 추가층)
_CACHE_DIR = os.path.join(
    "/private/tmp/claude-501/-Users-ljm-CRYPTO-PROJECT",
    "manage_replay_klines_cache",
)
FEE_ROUNDTRIP = 0.0008   # taker 왕복 근사(m7 동일) — baseline·dynamic 동일 적용


# ─────────────────────────── 데이터 로드 ───────────────────────────

@dataclass
class ReplayPos:
    symbol: str
    is_long: bool
    avg_entry: float
    risk: float               # |init_entry − init_sl| (>0)
    init_sl: float
    tp1: Optional[float]
    tp2: Optional[float]
    open_ms: int
    close_ms: int
    actual_net_r: Optional[float]
    signal: str
    style: str
    entry_conv: Optional[float] = None    # 진입 시점 conviction(사이징 신호 검증용, synthetic)


def _parse_ts_ms(ts: str) -> Optional[int]:
    if not ts:
        return None
    try:
        dt = datetime.fromisoformat(ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except (TypeError, ValueError):
        return None


def build_replay_positions(
    *, venue: str, since: str = "", style: str = "", max_n: int = 0,
) -> Tuple[List[ReplayPos], Dict[str, int]]:
    """clean 포지션 → ReplayPos(초기 SL/TP 조인). 카운트 반환(skip 사유 명시)."""
    trades = load_raw_trades()
    openers = {t.get("id"): t for t in trades if isinstance(t, dict) and t.get("id")}
    cleans = build_learning_positions(trades, venue=venue)
    stats = {"clean": len(cleans), "no_opener": 0, "bad_risk": 0, "style_skip": 0, "since_skip": 0}
    out: List[ReplayPos] = []
    for p in cleans:
        if style and (p.entry_trade_style or p.trade_style) != style:
            stats["style_skip"] += 1
            continue
        op = openers.get(getattr(p, "opener_id", ""))
        if not op:
            stats["no_opener"] += 1
            continue
        init_entry = _f(op.get("initial_entry_price"))
        init_sl = _f(op.get("initial_stop_loss", op.get("stop_loss")))
        if init_entry is None or init_sl is None:
            stats["no_opener"] += 1
            continue
        risk = abs(init_entry - init_sl)
        if risk <= 0 or p.avg_entry_price <= 0:
            stats["bad_risk"] += 1
            continue
        open_ms = _parse_ts_ms(p.open_ts)
        close_ms = _parse_ts_ms(p.close_ts)
        if open_ms is None or close_ms is None:
            stats["bad_risk"] += 1
            continue
        if since:
            since_ms = _parse_ts_ms(since if "T" in since else since + "T00:00:00+00:00")
            if since_ms is not None and open_ms < since_ms:
                stats["since_skip"] += 1
                continue
        out.append(ReplayPos(
            symbol=p.symbol, is_long=(p.direction == "LONG"), avg_entry=p.avg_entry_price,
            risk=risk, init_sl=init_sl, tp1=_f(op.get("tp1")), tp2=_f(op.get("tp2")),
            open_ms=open_ms, close_ms=close_ms, actual_net_r=p.r_multiple_net,
            signal=p.source_engine or p.signal, style=(p.entry_trade_style or p.trade_style or "?"),
        ))
    out.sort(key=lambda r: r.open_ms, reverse=True)   # 최근 우선
    if max_n > 0:
        out = out[:max_n]
    return out, stats


def _f(v) -> Optional[float]:
    try:
        f = float(v)
        return f if f == f else None   # NaN 차단
    except (TypeError, ValueError):
        return None


# ─────────────────────────── klines fetch ───────────────────────────

@dataclass
class Bar:
    high: float
    low: float
    close: float


def fetch_path(pos: ReplayPos, *, horizon_min: int, client) -> Optional[List[Bar]]:
    """[open_ms, open_ms+horizon] 1m 캔들. None=fetch 실패, []=빈 range. 디스크 캐시."""
    end_ms = pos.open_ms + horizon_min * 60_000
    limit = min(horizon_min + 5, 1499)
    os.makedirs(_CACHE_DIR, exist_ok=True)
    ck = os.path.join(_CACHE_DIR, f"{pos.symbol}_{pos.open_ms}_{end_ms}_{limit}.json")
    if os.path.exists(ck):
        try:
            raw = json.load(open(ck))
            return [Bar(*b) for b in raw] if raw else []
        except (ValueError, OSError):
            pass
    candles = client.get_klines_range(pos.symbol, "1m", pos.open_ms, end_ms, limit=limit)
    if candles is None:
        return None
    bars = [Bar(float(c.high), float(c.low), float(c.close)) for c in candles]
    try:
        json.dump([[b.high, b.low, b.close] for b in bars], open(ck, "w"))
    except OSError:
        pass
    return bars


# ─────────────────────────── 관리 policy (pluggable) ───────────────────────────
# policy(pos, bars) → gross R (fee 차감 전). 호출측이 fee 차감. lookahead 0 엄수.

def _r(pos: ReplayPos, price: float) -> float:
    sign = 1.0 if pos.is_long else -1.0
    return (price - pos.avg_entry) * sign / pos.risk


def policy_barrier(pos: ReplayPos, bars: List[Bar], *, atr_r: float, cfg: dict) -> float:
    """baseline: 초기 SL / TP1 전량. 현행 고정 barrier 근사."""
    sl = pos.init_sl
    tp1 = pos.tp1
    for b in bars:
        hit_sl = (b.low <= sl) if pos.is_long else (b.high >= sl)
        hit_tp = tp1 is not None and ((b.high >= tp1) if pos.is_long else (b.low <= tp1))
        if hit_sl:                       # 동일봉 SL·TP → SL 우선(보수)
            return _r(pos, sl)
        if hit_tp:
            return _r(pos, tp1)
    return _r(pos, bars[-1].close)       # horizon 종가 청산


def policy_dynamic(pos: ReplayPos, bars: List[Bar], *, atr_r: float, cfg: dict) -> float:
    """재설계 백본(price-only): TP1 부분익절(scale-out) + BE + 모멘텀-조건부 트레일 + 구조파괴 컷.

    - scale-out: TP1 도달 시 partial 비중 익절, SL→BE, 나머지 트레일(SOTA: 트레일 단독 X, 결합 O).
    - 모멘텀-조건부 트레일(Kaminski-Lo): 러너 살아있으면(peak 갱신중·giveback 작음) 넓은 k,
      죽으면(giveback 큼) 타이트 k. atr_r = ATR/risk (R단위 변동성).
    - 구조파괴 컷: 직전 causal swing low(long) 이탈 = 방향오류 빠른 감지 → 잔여 즉시 컷(손실축소 레버).
    """
    partial = cfg["partial"]
    k_alive = cfg["trail_k"]
    k_dead = max(1.0, cfg["trail_k"] * 0.5)    # 1.0×ATR보다 타이트 금지(설계)
    give_cap = cfg["giveback_cap"]             # R단위 giveback 임계(모멘텀死 판정)
    sw_lb = cfg["swing_lb"]
    sl = pos.init_sl
    tp1 = pos.tp1
    room_r = _r(pos, tp1) if tp1 is not None else None
    tp1_hit = False
    peak = -1e18                                # R단위 최고 favorable
    swing = _CausalSwing(sw_lb, pos.is_long)
    atr_abs = atr_r * pos.risk                  # ATR 절대값(트레일 계산용)
    struct_margin = cfg["struct_margin"] * atr_abs   # 구조파괴 노이즈 버퍼(0.25ATR)
    grace = cfg["grace_bars"]                    # 진입 노이즈 흡수(SEED — 조기 whipsaw 컷 금지)
    for j, b in enumerate(bars):
        fav = _r(pos, b.high if pos.is_long else b.low)
        if not tp1_hit:
            hit_sl = (b.low <= sl) if pos.is_long else (b.high >= sl)
            if hit_sl:
                return _r(pos, sl)
            # 개떡 진입 손실축소: TP1 전에도 구조파괴(직전 지지/저항 이탈, margin 초과)면 조기 컷
            # = 방향오류 빠른 감지(init_sl 대기보다 작은 손실). grace 경과 후만(SEED 노이즈 흡수).
            if j >= grace and swing.broken_by(b, struct_margin):
                return _r(pos, swing.level - struct_margin if pos.is_long
                          else swing.level + struct_margin)
            if room_r is not None and ((b.high >= tp1) if pos.is_long else (b.low <= tp1)):
                tp1_hit = True
                peak = max(peak, fav)
                swing.update(b)
                continue                        # 동일봉 트레일 평가 보류(lookahead 차단)
            swing.update(b)
            continue
        # --- TP1 후: scale-out 잔여 트레일 + 구조파괴 컷 ---
        peak = max(peak, fav)
        giveback = peak - fav
        alive = giveback <= give_cap             # 모멘텀 살아있음(연속 근사)
        k = k_alive if alive else k_dead
        peak_price = pos.avg_entry + (peak * pos.risk if pos.is_long else -peak * pos.risk)
        trail_price = (peak_price - k * atr_abs) if pos.is_long else (peak_price + k * atr_abs)
        be = pos.avg_entry
        eff_sl = max(trail_price, be) if pos.is_long else min(trail_price, be)
        # 구조파괴 컷: 직전 swing 이탈(잔여 즉시 청산, 방향오류 손실축소)
        struct_break = swing.broken_by(b, struct_margin)
        hit_trail = (b.low <= eff_sl) if pos.is_long else (b.high >= eff_sl)
        if struct_break:
            lvl = swing.level - struct_margin if pos.is_long else swing.level + struct_margin
            rem_r = _r(pos, lvl)                 # 구조레벨서 컷
            return partial * room_r + (1 - partial) * rem_r
        if hit_trail:
            rem_r = _r(pos, eff_sl)
            return partial * room_r + (1 - partial) * rem_r
        swing.update(b)
    # horizon 종가
    if tp1_hit and room_r is not None:
        return partial * room_r + (1 - partial) * _r(pos, bars[-1].close)
    return _r(pos, bars[-1].close)


def policy_structure_trail(pos: ReplayPos, bars: List[Bar], *, atr_r: float, cfg: dict) -> float:
    """대표님 지적 정답 — 구조(higher-low) 기반 트레일 = 눌림 관용·모멘텀 조건부(Kaminski-Lo).

    Chandelier(peak−k·ATR)는 가격 바로 뒤에 붙어 정상 눌림에 털림(winner 손상). 대신:
    - 스탑 = 직전 *확정* swing-low(long) − 버퍼(struct_buf×ATR). ratchet UP only(no-retreat).
    - 상승추세는 higher-low 계속 형성 → 스탑이 눌림 저점 아래에 머묾 → 정상 눌림 생존.
      추세 반전(higher-low 이탈)일 때만 청산 = "눌림 vs 반전" 구조적 판별.
    - TP1 부분익절(scale-out)로 일부 확보, 나머지는 구조 트레일로 러너 확보(못먹는 문제 해결).
    - loser: higher-low 미형성 → 스탑 init_sl 근처 유지 → 조기 손실컷은 그대로.

    swing-low 확정 = causal fractal(frac 바 뒤 확정 — lookahead 0). 확정 전엔 스탑 미이동.
    """
    frac = cfg["swing_frac"]
    buf = cfg["struct_buf"] * atr_r * pos.risk
    partial = cfg["partial"]
    is_long = pos.is_long
    tp1 = pos.tp1
    room_r = _r(pos, tp1) if tp1 is not None else None
    stop = pos.init_sl
    tp1_hit = False
    ext: List[float] = []        # low(long)/high(short) 시퀀스 — fractal 확정용
    for j, b in enumerate(bars):
        ext.append(b.low if is_long else b.high)
        # 1) 청산 체크(동일봉 SL 우선 — 보수)
        hit_stop = (b.low <= stop) if is_long else (b.high >= stop)
        if hit_stop:
            r_exit = _r(pos, stop)
            return (partial * room_r + (1 - partial) * r_exit) if tp1_hit else r_exit
        # 2) TP1 부분익절(scale-out) — 나머지는 구조 트레일로 러너
        if not tp1_hit and room_r is not None and ((b.high >= tp1) if is_long else (b.low <= tp1)):
            tp1_hit = True
        # 3) swing 확정(frac 바 뒤) → higher-low(long) 아래로 스탑 ratchet up(no-retreat)
        c = j - frac
        if c - frac >= 0:
            window = ext[c - frac:c + frac + 1]
            piv = ext[c]
            if is_long and piv == min(window):
                cand = piv - buf
                if cand > stop:              # higher-low = 상승구조 → 스탑 상향(눌림 아래)
                    stop = cand
            elif (not is_long) and piv == max(window):
                cand = piv + buf
                if cand < stop:
                    stop = cand
    # horizon 종가
    r_end = _r(pos, bars[-1].close)
    return (partial * room_r + (1 - partial) * r_end) if tp1_hit else r_end


def _pyr_gross_r(pos: ReplayPos, legs: List[Tuple[float, float]], exit_price: float) -> float:
    """다레그(불타기) 가중 R = Σ w_i·(exit−entry_i)·sign / risk (초기 risk 단위, 초기 qty=weight 1)."""
    sign = 1.0 if pos.is_long else -1.0
    return sum(w * (exit_price - e) * sign / pos.risk for e, w in legs)


def policy_struct_pyramid(pos: ReplayPos, bars: List[Bar], *, atr_r: float, cfg: dict) -> float:
    """struct_trail + Turtle ½N 불타기(2차진입) — 대표님 "2차진입 넣었으면 더 좋았을 것" 실측.

    struct_trail이 살려둔 러너에 **winner+구조확인(higher-low 형성=상승추세)에만** 유리이동 ½N마다
    레그 추가(anti-martingale — loser엔 절대 add). whole-stack 스톱(전 레그 동일 구조 스톱서 청산).
    레그 entry=milestone price(보수적으로 그 레벨서 체결 가정), 가중 add_w·max_adds·fee 반영.
    """
    frac = cfg["swing_frac"]
    buf = cfg["struct_buf"] * atr_r * pos.risk
    is_long = pos.is_long
    N = atr_r * pos.risk                          # ATR 절대(½N step)
    step = cfg["pyr_step_n"] * N
    add_w = cfg["pyr_add_w"]
    max_adds = cfg["pyr_max_adds"]
    fee_r = pos.avg_entry * FEE_ROUNDTRIP / pos.risk
    stop = pos.init_sl
    legs: List[Tuple[float, float]] = [(pos.avg_entry, 1.0)]
    next_add = pos.avg_entry + step if is_long else pos.avg_entry - step
    ext: List[float] = []
    for j, b in enumerate(bars):
        ext.append(b.low if is_long else b.high)
        hit_stop = (b.low <= stop) if is_long else (b.high >= stop)
        if hit_stop:
            extra_fee = fee_r * (sum(w for _, w in legs) - 1.0)
            return _pyr_gross_r(pos, legs, stop) - extra_fee
        # 불타기: winner(milestone>entry by construction) + 구조확인(stop이 init_sl 위=higher-low 형성)
        uptrend = (stop > pos.init_sl) if is_long else (stop < pos.init_sl)
        reached = (b.high >= next_add) if is_long else (b.low <= next_add)
        if reached and uptrend and (len(legs) - 1) < max_adds:
            legs.append((next_add, add_w))
            next_add = next_add + step if is_long else next_add - step
        c = j - frac
        if c - frac >= 0:
            window = ext[c - frac:c + frac + 1]
            piv = ext[c]
            if is_long and piv == min(window) and piv - buf > stop:
                stop = piv - buf
            elif (not is_long) and piv == max(window) and piv + buf < stop:
                stop = piv + buf
    extra_fee = fee_r * (sum(w for _, w in legs) - 1.0)
    return _pyr_gross_r(pos, legs, bars[-1].close) - extra_fee


def policy_conviction(pos: ReplayPos, bars: List[Bar], *, atr_r: float, cfg: dict) -> float:
    """slice 1 — 다인자 conviction 게이팅 (manage_conviction 소비). 목표 = loser 절감 + winner 무손상.

    price-유도 인자(모멘텀 EMA-slope·구조 여유폭 — SOTA 견고 백본)로 매 틱 conviction_delta ∈[-1,1]
    산출 → **하나의 스칼라가 셋 구동**: ①컷(conviction<cut_thr = 방향오류 조기감지) ②트레일 버퍼 폭
    (conviction↑ → 넓혀 러너 room = 눌림 관용) ③불타기 게이트(conviction>pyr_thr = 진짜 추세만).
    라이브에선 여기에 funding/OI/GEX/CVD/macro/news 인자를 soft-prior로 추가 배관(동일 종합기).
    lookahead 0: 인자는 bars[0..j]만. 동일봉 SL 우선.
    """
    from trade.manage.manage_conviction import synthesize_conviction, tanh_norm

    is_long = pos.is_long
    N = atr_r * pos.risk if atr_r > 0 else pos.risk
    frac = cfg["swing_frac"]
    cut_thr = cfg["conv_cut"]
    pyr_thr = cfg["conv_pyr"]
    room_gain = cfg["conv_room_gain"]
    struct_scale = cfg["struct_scale"]
    grace = cfg["grace_bars"]
    fee_r = pos.avg_entry * FEE_ROUNDTRIP / pos.risk
    a_f = 2.0 / (cfg["ema_fast"] + 1.0)
    a_s = 2.0 / (cfg["ema_slow"] + 1.0)
    ema_f = ema_s = bars[0].close
    stop = pos.init_sl
    legs: List[Tuple[float, float]] = [(pos.avg_entry, 1.0)]   # whole-stack 회계(부분익절 없음)
    next_add = pos.avg_entry + (cfg["pyr_step_n"] * N if is_long else -cfg["pyr_step_n"] * N)
    ext: List[float] = []
    last_swing = pos.init_sl                       # 구조 ref(확정 swing) — 초기 = 진입 SL
    persist = int(cfg.get("cut_persist", 1))       # 컷 지속성: conv<임계 연속 K봉(1=즉시)
    neg_streak = 0                                 # 연속 음 conviction 봉 카운트

    def _exit(price: float) -> float:              # whole-stack 청산 R(레그 fee 반영)
        return _pyr_gross_r(pos, legs, price) - fee_r * (sum(w for _, w in legs) - 1.0)

    for j, b in enumerate(bars):
        ext.append(b.low if is_long else b.high)
        ema_f += a_f * (b.close - ema_f)
        ema_s += a_s * (b.close - ema_s)
        if (b.low <= stop) if is_long else (b.high >= stop):     # 동일봉 SL 우선(보수)
            return _exit(stop)
        # --- 다인자 conviction (price-유도: 모멘텀 EMA-slope·구조 여유폭) ---
        mom_raw = (ema_f - ema_s) / N
        if not is_long:
            mom_raw = -mom_raw
        struct_raw = ((b.close - last_swing) if is_long else (last_swing - b.close)) / (struct_scale * N)
        conv = synthesize_conviction({
            "momentum": tanh_norm(mom_raw, cfg["mom_scale"]),
            "structure": tanh_norm(struct_raw, 1.0),
        }).delta
        # ① 컷: conviction 음(방향오류/반전) → whole-stack 시장청산(조기 손실컷). grace 후만.
        # cut_losers_only(배포 predicate 모델): current R≤0(비이익)만 컷 — winner 는 트레일 담당(§2-C).
        # cut_persist: conv<임계가 연속 K봉 지속해야 컷(1봉 blip=winner 눌림 vs 지속=진짜 반전 판별).
        neg_streak = neg_streak + 1 if conv < cut_thr else 0
        if (j >= grace and neg_streak >= persist
                and (not cfg.get("cut_losers_only") or _r(pos, b.close) <= 0)):
            return _exit(b.close)
        # ② 불타기: 진짜 추세(conviction>pyr + 상승구조 확인)에만 add
        uptrend = (stop > pos.init_sl) if is_long else (stop < pos.init_sl)
        reached = (b.high >= next_add) if is_long else (b.low <= next_add)
        if reached and uptrend and conv > pyr_thr and (len(legs) - 1) < cfg["pyr_max_adds"]:
            legs.append((next_add, cfg["pyr_add_w"]))
            next_add = next_add + (cfg["pyr_step_n"] * N if is_long else -cfg["pyr_step_n"] * N)
        # ③ 구조 swing 확정 → 버퍼 = conviction-scaled(높으면 넓혀 눌림 관용) → 스탑 ratchet(no-retreat)
        c = j - frac
        if c - frac >= 0:
            window = ext[c - frac:c + frac + 1]
            piv = ext[c]
            if (is_long and piv == min(window)) or ((not is_long) and piv == max(window)):
                last_swing = piv
                buf = cfg["struct_buf"] * (1.0 + room_gain * max(0.0, conv)) * N
                cand = piv - buf if is_long else piv + buf
                if (is_long and cand > stop) or ((not is_long) and cand < stop):
                    stop = cand
    return _exit(bars[-1].close)


def policy_winner_timing(pos: ReplayPos, bars: List[Bar], *, atr_r: float, cfg: dict, mode: str) -> float:
    """slice 1 — winner-timing 결정(BE·time-stop·partial)의 **conviction-조건화 가치** 격리 측정.

    §8 표 결정 3·4·9·17 = 정적 상수 → conviction 연속함수. 같은 정책을 두 mode 로 돌려 Δ 로
    conviction-조건화 순가치만 분리한다(진입/트레일 백본은 동일 — winner-timing 레버만 차이):
      - mode="static":     BE=고정 trigger·time-stop=고정 bars 컷·partial=고정 비율(현행 라이브 근사).
      - mode="conviction": BE defer(conv≥θ=추세 살아있음→러너 room, 늦은 BE)·time-stop 연장(conv≥θ→cap
                           까지)·partial 스케일(conv 낮으면 더 익절). = 설계 §2-C(conviction↑→보류).

    winner-timing 만 조건화하고 **컷은 없음**(slice2b 교훈: 컷=net-neg). BE defer 는 손실측 SL 넓힘이
    아니라 *이동 지연*(init_sl 유지)일 뿐 — reversal 시 init_sl 손실은 static 과 동일 상한. 이익측에서만
    갈림(러너 생존). lookahead 0: 결정은 종가확정 r_close·bars[0..j]. 동일봉 SL 우선. fee=caller 1회.
    """
    from trade.manage.manage_conviction import synthesize_conviction, tanh_norm

    is_long = pos.is_long
    N = atr_r * pos.risk if atr_r > 0 else pos.risk
    frac = cfg["swing_frac"]
    struct_scale = cfg["struct_scale"]
    grace = cfg["grace_bars"]
    conv_mode = (mode == "conviction")
    partial_base = cfg["wt_partial"]
    be_trig = cfg["wt_be_trig"]
    be_theta = cfg["wt_be_defer_theta"]
    ts_bars = cfg["wt_ts_bars"]
    ts_cap = cfg["wt_ts_cap"]
    ts_theta = cfg["wt_ts_theta"]
    p_gain = cfg["wt_partial_conv_gain"]
    room_gain = cfg["conv_room_gain"]
    a_f = 2.0 / (cfg["ema_fast"] + 1.0)
    a_s = 2.0 / (cfg["ema_slow"] + 1.0)
    ema_f = ema_s = bars[0].close
    stop = pos.init_sl
    tp1 = pos.tp1
    room_r = _r(pos, tp1) if tp1 is not None else None
    tp1_hit = False
    be_moved = False
    realized = 0.0            # partial 로 확정된 R
    taken = 0.0               # 청산된 비중(0..1)
    ext: List[float] = []
    last_swing = pos.init_sl

    def _remainder_exit(price: float) -> float:
        return realized + (1.0 - taken) * _r(pos, price)

    for j, b in enumerate(bars):
        ext.append(b.low if is_long else b.high)
        ema_f += a_f * (b.close - ema_f)
        ema_s += a_s * (b.close - ema_s)
        # 동일봉 SL 우선(보수) — 잔여 청산
        if (b.low <= stop) if is_long else (b.high >= stop):
            return _remainder_exit(stop)
        # conviction (종가확정 — lookahead 0)
        mom_raw = (ema_f - ema_s) / N
        if not is_long:
            mom_raw = -mom_raw
        struct_raw = ((b.close - last_swing) if is_long else (last_swing - b.close)) / (struct_scale * N)
        conv = synthesize_conviction({
            "momentum": tanh_norm(mom_raw, cfg["mom_scale"]),
            "structure": tanh_norm(struct_raw, 1.0),
        }).delta
        r_close = _r(pos, b.close)
        # ── 결정 3·17: TP1 부분익절 (conv 낮으면 더 익절 = 약한 추세 확정) ──
        if not tp1_hit and room_r is not None and ((b.high >= tp1) if is_long else (b.low <= tp1)):
            tp1_hit = True
            if conv_mode:
                f = max(0.10, min(0.90, partial_base * (1.0 - p_gain * conv)))
            else:
                f = partial_base
            realized += f * room_r
            taken = f
        # ── 결정 9: BE 이동 (conv≥θ = 추세 살아있음 → defer = 늦은 BE, 러너 room) ──
        if not be_moved and r_close >= be_trig:
            defer = conv_mode and (conv >= be_theta)
            if not defer:
                be = pos.avg_entry
                if (is_long and be > stop) or ((not is_long) and be < stop):
                    stop = be
                be_moved = True
        # ── 결정 7(백본): 구조 swing 트레일 ratchet (conv-scaled 버퍼 = 눌림 관용) ──
        c = j - frac
        if c - frac >= 0:
            window = ext[c - frac:c + frac + 1]
            piv = ext[c]
            if (is_long and piv == min(window)) or ((not is_long) and piv == max(window)):
                last_swing = piv
                buf_mult = (1.0 + room_gain * max(0.0, conv)) if conv_mode else 1.0
                buf = cfg["struct_buf"] * buf_mult * N
                cand = piv - buf if is_long else piv + buf
                if (is_long and cand > stop) or ((not is_long) and cand < stop):
                    stop = cand
        # ── 결정 4: time-stop (static=고정 컷 / conv=추세 살아있으면 cap 까지 연장) ──
        held = j + 1
        if held >= ts_bars and j >= grace:
            extend = conv_mode and (conv >= ts_theta) and (held < ts_cap)
            if not extend:
                return _remainder_exit(b.close)
    return _remainder_exit(bars[-1].close)


class _CausalSwing:
    """인과적 swing(직전 확정 fractal). long=지지(swing low), short=저항(swing high). lookahead 0."""
    def __init__(self, lb: int, is_long: bool):
        self.lb = lb
        self.is_long = is_long
        self._ext: List[float] = []   # 최근 확정 극점
        self.level = -1e18 if is_long else 1e18

    def update(self, b: Bar):
        self._ext.append(b.low if self.is_long else b.high)
        if len(self._ext) > self.lb:
            self._ext.pop(0)
        if self._ext:
            # long: 최근 창의 최저 지지 / short: 최고 저항
            self.level = min(self._ext) if self.is_long else max(self._ext)

    def broken_by(self, b: Bar, margin: float) -> bool:
        """구조 이탈(margin 초과 = 노이즈 버퍼). long=지지 하향, short=저항 상향."""
        if self.level in (-1e18, 1e18):
            return False
        return (b.low < self.level - margin) if self.is_long else (b.high > self.level + margin)


# ─────────────────────────── 러너 (execute) ───────────────────────────

def _atr_series(bars: List[Bar], period: int = 14) -> List[Optional[float]]:
    """causal ATR(SMA of TR). bars[i] 확정 후 값(lookahead 0)."""
    trs: List[float] = []
    out: List[Optional[float]] = [None] * len(bars)
    prev_close = bars[0].close
    for i, b in enumerate(bars):
        tr = max(b.high - b.low, abs(b.high - prev_close), abs(b.low - prev_close))
        trs.append(tr)
        prev_close = b.close
        if i >= period:
            out[i] = sum(trs[i - period + 1:i + 1]) / period
    return out


def _ema_series(vals: List[float], span: float) -> List[float]:
    a = 2.0 / (span + 1.0)
    out: List[float] = []
    e = vals[0]
    for v in vals:
        e += a * (v - e)
        out.append(e)
    return out


def generate_synthetic_pairs(client, args, cfg) -> Tuple[List[Tuple[ReplayPos, List[Bar]]], dict]:
    """차트 여러 지점 = 진입 가정 → 관리 결과 (van Tharp/Kaminski-Lo random-entry로 관리 edge 격리).

    심볼×타임프레임 시리즈마다 grid(매 step봉)로 진입 시나리오 생성 — 진입가=종가, side=추세정렬
    (close>EMA50 롱), init_sl=entry∓k·ATR, tp1=entry±rr·risk. 관리 정책이 진입 품질과 무관하게
    payoff 분포를 개선하는지 대량 표본(수천)으로 측정 → conviction 임계 robust 튜닝. lookahead 0.
    """
    syms = [s.strip().upper() for s in args.syn_symbols.split(",") if s.strip()]
    tfs = [t.strip() for t in args.syn_tfs.split(",") if t.strip()]
    pairs: List[Tuple[ReplayPos, List[Bar]]] = []
    meta = {"series": 0, "scenarios": 0, "syms": syms, "tfs": tfs, "empty": 0}
    for sym in syms:
        for tf in tfs:
            candles = client.get_candles(sym, tf, limit=1500)
            if not candles or len(candles) < 120:
                meta["empty"] += 1
                continue
            from trade.manage.manage_conviction import synthesize_conviction, tanh_norm
            bars_all = [Bar(float(c.high), float(c.low), float(c.close)) for c in candles]
            closes = [b.close for b in bars_all]
            atrs = _atr_series(bars_all, 14)
            ema = _ema_series(closes, 50)
            ema_f = _ema_series(closes, cfg["ema_fast"])
            ema_s = _ema_series(closes, cfg["ema_slow"])
            n = len(bars_all)
            meta["series"] += 1
            for i in range(60, n - args.syn_min_fwd, args.syn_step):
                atr = atrs[i]
                if not atr or atr <= 0:
                    continue
                entry = closes[i]
                is_long = closes[i] > ema[i]           # 추세정렬 진입(현실적)
                risk = args.syn_sl_k * atr
                if risk <= 0 or entry <= 0:
                    continue
                init_sl = entry - risk if is_long else entry + risk
                tp1 = entry + args.syn_rr * risk if is_long else entry - args.syn_rr * risk
                fwd = bars_all[i:min(n, i + args.syn_horizon)]
                if len(fwd) < 10:
                    continue
                # 진입 시점 conviction (lookahead 0 — bars[..i]만): 사이징 신호 검증용
                mom_raw = (ema_f[i] - ema_s[i]) / atr
                if not is_long:
                    mom_raw = -mom_raw
                lo = i - 20 if i >= 20 else 0
                swing_ref = min(b.low for b in bars_all[lo:i + 1]) if is_long \
                    else max(b.high for b in bars_all[lo:i + 1])
                struct_raw = ((entry - swing_ref) if is_long else (swing_ref - entry)) / (cfg["struct_scale"] * atr)
                econv = synthesize_conviction({
                    "momentum": tanh_norm(mom_raw, cfg["mom_scale"]),
                    "structure": tanh_norm(struct_raw, 1.0),
                }).delta
                pos = ReplayPos(symbol=sym, is_long=is_long, avg_entry=entry, risk=risk,
                                init_sl=init_sl, tp1=tp1, tp2=None, open_ms=0, close_ms=0,
                                actual_net_r=None, signal="syn", style=tf, entry_conv=econv)
                pairs.append((pos, fwd))
                meta["scenarios"] += 1
    return pairs, meta


def _eval_pair(pos: ReplayPos, bars: List[Bar], cfg: dict) -> Tuple[Optional[float], ...]:
    atr_r = _atr_r_estimate(bars, pos.risk)
    fee_r = pos.avg_entry * FEE_ROUNDTRIP / pos.risk
    return (
        pos.actual_net_r,
        policy_barrier(pos, bars, atr_r=atr_r, cfg=cfg) - fee_r,
        policy_dynamic(pos, bars, atr_r=atr_r, cfg=cfg) - fee_r,
        policy_structure_trail(pos, bars, atr_r=atr_r, cfg=cfg) - fee_r,
        policy_struct_pyramid(pos, bars, atr_r=atr_r, cfg=cfg) - fee_r,
        policy_conviction(pos, bars, atr_r=atr_r, cfg=cfg) - fee_r,
        policy_winner_timing(pos, bars, atr_r=atr_r, cfg=cfg, mode="static") - fee_r,       # idx 6
        policy_winner_timing(pos, bars, atr_r=atr_r, cfg=cfg, mode="conviction") - fee_r,   # idx 7
    )


def _cfg_from_args(args) -> dict:
    return {"partial": args.partial, "trail_k": args.trail_k,
            "giveback_cap": args.giveback_cap, "swing_lb": args.swing_lb,
            "struct_margin": args.struct_margin, "grace_bars": args.grace_bars,
            "swing_frac": args.swing_frac, "struct_buf": args.struct_buf,
            "pyr_step_n": args.pyr_step_n, "pyr_add_w": args.pyr_add_w, "pyr_max_adds": args.pyr_max_adds,
            "conv_cut": args.conv_cut, "conv_pyr": args.conv_pyr, "conv_room_gain": args.conv_room_gain,
            "struct_scale": args.struct_scale, "ema_fast": args.ema_fast, "ema_slow": args.ema_slow,
            "mom_scale": args.mom_scale, "cut_losers_only": args.cut_losers_only,
            "cut_persist": args.cut_persist,
            "wt_partial": args.wt_partial, "wt_be_trig": args.wt_be_trig,
            "wt_be_defer_theta": args.wt_be_defer_theta, "wt_ts_bars": args.wt_ts_bars,
            "wt_ts_cap": args.wt_ts_cap, "wt_ts_theta": args.wt_ts_theta,
            "wt_partial_conv_gain": args.wt_partial_conv_gain}


def _split_report(recs, idx: int, name: str) -> None:
    """정책 idx 를 ref(actual 있으면 actual, 없으면 barrier) 대비 ref-부호로 분해."""
    rows = [(r[0] if r[0] is not None else r[1], r[idx]) for r in recs]
    dd = [x - a for a, x in rows]
    loss = [x - a for a, x in rows if a < 0]
    win = [x - a for a, x in rows if a >= 0]
    print(f"\n[Δ {name} − ref] n={len(rows)} mean={st.mean(dd):+.4f}R  median={st.median(dd):+.4f}R")
    if loss:
        print(f"  ├ ref 손실 {len(loss)}건: 평균 {st.mean(loss):+.4f}R 개선 (총 {sum(loss):+.1f}R)")
    if win:
        print(f"  └ ref 이익 {len(win)}건: 평균 {st.mean(win):+.4f}R 변화 (총 {sum(win):+.1f}R)")


def _sweep_conv_cut(pairs, cfg) -> None:
    """conviction 컷 임계 스윕 — winner 손상 ~0 유지하며 loser 절감 최대인 지점 탐색(날카롭게)."""
    print("\n=== conviction 컷 임계 스윕 (ref=barrier 부호 분해) ===")
    print(f"  {'cut':>6} {'mean':>9} {'loser개선총':>11} {'winner변화총':>12} {'win%':>6}")
    for cut in (-0.5, -0.45, -0.4, -0.35, -0.3, -0.25, -0.2, -0.15, -0.1):
        c2 = dict(cfg, conv_cut=cut)
        vals, loss, win = [], [], []
        for pos, bars in pairs:
            atr_r = _atr_r_estimate(bars, pos.risk)
            fee_r = pos.avg_entry * FEE_ROUNDTRIP / pos.risk
            cr = policy_conviction(pos, bars, atr_r=atr_r, cfg=c2) - fee_r
            br = policy_barrier(pos, bars, atr_r=atr_r, cfg=c2) - fee_r
            vals.append(cr)
            (loss if br < 0 else win).append(cr - br)
        wr = 100 * sum(1 for v in vals if v > 0) / len(vals)
        print(f"  {cut:>6.2f} {st.mean(vals):>+9.4f} {sum(loss):>+11.1f} {sum(win):>+12.1f} {wr:>6.1f}")


def _entry_conv_sizing_report(pairs, recs) -> None:
    """진입 conviction별 R — R이 conviction과 함께 오르면 conviction-비례 사이징이 복리로 정당(대표님 '시드/배율↑')."""
    rows = [(pos.entry_conv, r[5]) for (pos, _), r in zip(pairs, recs) if pos.entry_conv is not None]
    if len(rows) < 25:
        return
    rows.sort(key=lambda x: x[0])
    n = len(rows)
    q = n // 5
    print("\n=== 진입 conviction별 관리R (사이징 신호 검증 — 대표님 '시드/배율↑') ===")
    print(f"  {'분위':>10} {'entry_conv':>12} {'mean R':>9} {'win%':>6} {'n':>5}")
    labels = ["Q1(최저)", "Q2", "Q3", "Q4", "Q5(최고)"]
    for k in range(5):
        seg = rows[k * q:(k + 1) * q] if k < 4 else rows[4 * q:]
        rs = [r for _, r in seg]
        cv = [c for c, _ in seg]
        wr = 100 * sum(1 for v in rs if v > 0) / len(rs)
        print(f"  {labels[k]:>10} {sum(cv) / len(cv):>+12.3f} {st.mean(rs):>+9.4f} {wr:>6.1f} {len(rs):>5}")
    flat = st.mean([r for _, r in rows])
    pos_rows = [(max(0.0, c), r) for c, r in rows]
    wsum = sum(w for w, _ in pos_rows)
    wmean = sum(w * r for w, r in pos_rows) / wsum if wsum > 0 else flat
    print(f"\n  flat 사이징 mean R          = {flat:+.4f}")
    print(f"  conviction-비례 사이징 mean R = {wmean:+.4f}  (Δ {wmean - flat:+.4f}R/건 — edge에 비례한 베팅)")
    print("  ⚠️ 배율↑는 edge×변동성 동시 증폭 → Kelly 분수·청산버퍼·heat캡 안에서만(무작정 X)")


def run(args):
    from trade.observe.scanner.binance_live_client import BinanceLiveClient
    client = BinanceLiveClient()
    cfg = _cfg_from_args(args)
    if args.mode == "synthetic":
        pairs, meta = generate_synthetic_pairs(client, args, cfg)
        print(f"=== manage_replay [synthetic — 차트 grid 진입] ===")
        print(f"gen: series={meta['series']} scenarios={meta['scenarios']} syms={meta['syms']} tfs={meta['tfs']}")
        ref_label = "barrier(naive 고정관리)"
    else:
        positions, load_stats = build_replay_positions(
            venue=args.venue, since=args.since, style=args.style, max_n=args.max_n)
        print(f"=== manage_replay [venue={args.venue} — 실 포지션] ===")
        print(f"load: {load_stats}  → 대상 {len(positions)}")
        pairs = []
        fetch = {"joined": 0, "fetch_failed": 0, "empty_range": 0, "too_long": 0}
        for pos in positions:
            hold_min = max(1, int((pos.close_ms - pos.open_ms) / 60_000))
            if hold_min > 1490:
                fetch["too_long"] += 1
                continue
            bars = fetch_path(pos, horizon_min=min(hold_min + args.extra_min, 1490), client=client)
            if bars is None:
                fetch["fetch_failed"] += 1
                continue
            if not bars:
                fetch["empty_range"] += 1
                continue
            fetch["joined"] += 1
            pairs.append((pos, bars))
        print(f"fetch: {fetch}")
        ref_label = "actual(실 관리)"
    if not pairs:
        print("no pairs — 종료.")
        return
    recs = [_eval_pair(pos, bars, cfg) for pos, bars in pairs]
    has_actual = any(r[0] is not None for r in recs)
    print(f"\n## n={len(recs)} (fee {FEE_ROUNDTRIP} 왕복 차감 · ref={ref_label})")
    if has_actual:
        _report("actual(실 관리 = ref)", [r[0] for r in recs if r[0] is not None])
    mb = _report("barrier(naive 고정)", [r[1] for r in recs])
    _report("dynamic(구조컷 타이트)", [r[2] for r in recs])
    ms = _report("struct_trail(눌림관용)", [r[3] for r in recs])
    mp = _report("struct_pyramid(+불타기)", [r[4] for r in recs])
    mc = _report("conviction(다인자★)", [r[5] for r in recs])
    print("  ── winner-timing(결정 3·4·9·17 = BE·time-stop·partial) conviction-조건화 격리 ──")
    mws = _report("  wt_static(고정 winner타이밍)", [r[6] for r in recs])
    mwc = _report("  wt_conviction(조건화★)", [r[7] for r in recs])
    _split_report(recs, 4, "struct_pyramid(단일인자)")
    _split_report(recs, 5, "conviction(다인자)")
    # winner-timing 순가치 = conviction mode − static mode(같은 백본, 레버만 차이)
    wt_delta = [r[7] - r[6] for r in recs]
    wt_up = [d for d in wt_delta if d > 1e-9]
    wt_dn = [d for d in wt_delta if d < -1e-9]
    print(f"\n[Δ wt_conviction − wt_static] n={len(recs)} mean={st.mean(wt_delta):+.4f}R  "
          f"median={st.median(wt_delta):+.4f}R  (조건화 순가치)")
    print(f"  ├ 개선 {len(wt_up)}건 (총 {sum(wt_up):+.1f}R) / 악화 {len(wt_dn)}건 (총 {sum(wt_dn):+.1f}R)")
    best = max((ms, "struct_trail"), (mp, "struct_pyramid"), (mc, "conviction"), (mwc, "wt_conviction"))
    print(f"\n[판정] 최우수 mean = {best[1]}({best[0]:+.4f}R). barrier(naive) {mb:+.4f}")
    print("[slice1 성공기준] wt_conviction ≥ wt_static (winner-timing 조건화가 순가치 양(+))")
    if args.mode == "synthetic":
        _entry_conv_sizing_report(pairs, recs)
    if args.sweep:
        _sweep_conv_cut(pairs, cfg)


def _atr_r_estimate(bars: List[Bar], risk: float) -> float:
    if risk <= 0 or not bars:
        return 0.5
    ranges = [(b.high - b.low) for b in bars if b.high >= b.low]
    if not ranges:
        return 0.5
    return max(0.05, st.median(ranges) / risk)


def _report(label: str, vals: List[float]) -> float:
    if not vals:
        print(f"  {label:24} (표본 0)")
        return 0.0
    n = len(vals)
    wr = 100 * sum(1 for v in vals if v > 0) / n
    srt = sorted(vals)
    p10 = srt[int(n * 0.1)]
    p90 = srt[min(n - 1, int(n * 0.9))]
    print(f"  {label:24} n={n:3} mean={st.mean(vals):+.4f}R  median={st.median(vals):+.4f}R  "
          f"win={wr:4.1f}%  p10={p10:+.2f}  p90={p90:+.2f}")
    return st.mean(vals)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", default="positions", choices=["positions", "synthetic"],
                    help="positions=실 봇 포지션 / synthetic=차트 grid 진입 시나리오(대량표본)")
    ap.add_argument("--sweep", action="store_true", help="conviction 컷 임계 스윕(날카롭게 튜닝)")
    # --- synthetic ---
    ap.add_argument("--syn-symbols", dest="syn_symbols",
                    default="BTCUSDT,ETHUSDT,SOLUSDT,BNBUSDT,XRPUSDT,DOGEUSDT")
    ap.add_argument("--syn-tfs", dest="syn_tfs", default="5m,15m,1h",
                    help="타임프레임(scalp=5m/day=15m/swing=1h)")
    ap.add_argument("--syn-step", dest="syn_step", type=int, default=15, help="진입 grid 간격(bars)")
    ap.add_argument("--syn-sl-k", dest="syn_sl_k", type=float, default=1.5, help="init SL = k·ATR")
    ap.add_argument("--syn-rr", dest="syn_rr", type=float, default=2.0, help="tp1 = rr·risk")
    ap.add_argument("--syn-horizon", dest="syn_horizon", type=int, default=120, help="forward bars")
    ap.add_argument("--syn-min-fwd", dest="syn_min_fwd", type=int, default=30, help="최소 forward bars")
    ap.add_argument("--seed", type=int, default=20260713)
    ap.add_argument("--venue", default="paper")
    ap.add_argument("--style", default="", help="scalp/day/swing 필터(빈값=전체)")
    ap.add_argument("--since", default="", help="open_ts 하한(YYYY-MM-DD 또는 ISO)")
    ap.add_argument("--max-n", dest="max_n", type=int, default=80, help="최근 N개(0=전체)")
    ap.add_argument("--extra-min", dest="extra_min", type=int, default=240,
                    help="청산 후 추가 horizon(러너 연장 가치 측정)")
    ap.add_argument("--partial", type=float, default=0.5, help="TP1 부분익절 비중")
    ap.add_argument("--trail-k", dest="trail_k", type=float, default=2.5, help="트레일 ATR 배수(러너)")
    ap.add_argument("--giveback-cap", dest="giveback_cap", type=float, default=0.7,
                    help="R단위 giveback 임계(초과=모멘텀死)")
    ap.add_argument("--swing-lb", dest="swing_lb", type=int, default=20, help="구조 swing lookback(bars)")
    ap.add_argument("--struct-margin", dest="struct_margin", type=float, default=0.25,
                    help="구조파괴 노이즈 버퍼(×ATR)")
    ap.add_argument("--grace-bars", dest="grace_bars", type=int, default=5,
                    help="진입 grace(SEED — 조기 whipsaw 컷 금지 bars)")
    ap.add_argument("--swing-frac", dest="swing_frac", type=int, default=3,
                    help="구조 트레일 fractal 반폭(swing 확정 지연 bars)")
    ap.add_argument("--struct-buf", dest="struct_buf", type=float, default=0.5,
                    help="higher-low 아래 트레일 버퍼(×ATR — 눌림 관용도)")
    ap.add_argument("--pyr-step-n", dest="pyr_step_n", type=float, default=0.5,
                    help="불타기 add 간격(×ATR — Turtle ½N)")
    ap.add_argument("--pyr-add-w", dest="pyr_add_w", type=float, default=0.5,
                    help="레그당 가중(초기 qty 대비)")
    ap.add_argument("--pyr-max-adds", dest="pyr_max_adds", type=int, default=2,
                    help="최대 불타기 레그 수")
    # --- conviction(slice 1) ---
    ap.add_argument("--conv-cut", dest="conv_cut", type=float, default=-0.35,
                    help="conviction 컷 임계(이하=방향오류 조기컷, soft)")
    ap.add_argument("--conv-pyr", dest="conv_pyr", type=float, default=0.30,
                    help="conviction 불타기 게이트(초과=진짜 추세만 add)")
    ap.add_argument("--conv-room-gain", dest="conv_room_gain", type=float, default=1.0,
                    help="conviction↑ 시 트레일 버퍼 확대 계수(눌림 관용)")
    ap.add_argument("--struct-scale", dest="struct_scale", type=float, default=3.0,
                    help="구조 여유폭 정규화 스케일(×ATR)")
    ap.add_argument("--ema-fast", dest="ema_fast", type=float, default=9.0, help="모멘텀 EMA fast span")
    ap.add_argument("--ema-slow", dest="ema_slow", type=float, default=21.0, help="모멘텀 EMA slow span")
    ap.add_argument("--mom-scale", dest="mom_scale", type=float, default=0.5,
                    help="모멘텀 tanh 정규화 스케일")
    ap.add_argument("--cut-losers-only", dest="cut_losers_only", action="store_true",
                    help="배포 predicate 모델: conviction 컷을 current R≤0(손실)만(winner 보호)")
    ap.add_argument("--cut-persist", dest="cut_persist", type=int, default=1,
                    help="컷 지속성: conv<임계 연속 K봉(1=즉시, 진짜반전 vs 눌림 blip 판별)")
    # --- winner-timing(slice 1: 결정 3·4·9·17) ---
    ap.add_argument("--wt-partial", dest="wt_partial", type=float, default=0.4,
                    help="TP1 부분익절 기본 비중(static)")
    ap.add_argument("--wt-be-trig", dest="wt_be_trig", type=float, default=1.0,
                    help="BE 이동 트리거(R)")
    ap.add_argument("--wt-be-defer-theta", dest="wt_be_defer_theta", type=float, default=0.30,
                    help="conviction≥θ 면 BE 이동 지연(늦은 BE=러너 room)")
    ap.add_argument("--wt-ts-bars", dest="wt_ts_bars", type=int, default=60,
                    help="time-stop 기본 horizon(bars=분@1m)")
    ap.add_argument("--wt-ts-cap", dest="wt_ts_cap", type=int, default=240,
                    help="time-stop 연장 상한(bars)")
    ap.add_argument("--wt-ts-theta", dest="wt_ts_theta", type=float, default=0.0,
                    help="conviction≥θ 면 time-stop 연장(추세 살아있음)")
    ap.add_argument("--wt-partial-conv-gain", dest="wt_partial_conv_gain", type=float, default=0.5,
                    help="partial 비중 conviction 스케일(conv 낮으면 더 익절)")
    run(ap.parse_args())


if __name__ == "__main__":
    main()
