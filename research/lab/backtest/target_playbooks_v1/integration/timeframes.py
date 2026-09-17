"""Gap-aware UTC aggregation and confirmed-only structure. O(bars * fixed window)."""
from collections import Counter, deque
from dataclasses import dataclass
from ..models import Bar
from .data_reader import TIMEFRAMES


@dataclass(frozen=True)
class FrameConfig:
    history: int = 96
    pivot_k: int = 2
    atr_window: int = 14
    context_min_bars: int = 20
    buffer_atr: float = .25
    epsilon_bps: float = 5.0
    trigger_wait_seconds: int = 1800
    acceptance_bars: int = 2

    def __post_init__(self):
        if min(self.pivot_k, self.atr_window, self.context_min_bars, self.trigger_wait_seconds, self.acceptance_bars) < 1:
            raise ValueError('INVALID_FRAME_CONFIG')
        if self.history < max(self.context_min_bars, 2*self.pivot_k+1, self.atr_window+1):
            raise ValueError('INSUFFICIENT_FRAME_HISTORY')
        if self.buffer_atr < 0 or self.epsilon_bps < 0:
            raise ValueError('INVALID_FRAME_BUFFER')


@dataclass(frozen=True)
class Pivot:
    kind: str
    price: float
    formed_at: int
    available_at: int
    timeframe: str


class FrameState:
    def __init__(self, timeframe, cfg):
        self.timeframe, self.cfg = timeframe, cfg
        self.bars = deque(maxlen=cfg.history)
        self.pivots = deque(maxlen=cfg.history)

    def append(self, b):
        if self.bars and b.open_at != self.bars[-1].close_at:
            self.bars.clear()
            self.pivots.clear()
        self.bars.append(b)
        k = self.cfg.pivot_k
        if len(self.bars) < 2*k+1:
            return
        w = list(self.bars)[-(2*k+1):]
        mid, other = w[k], w[:k]+w[k+1:]
        if all(mid.l < x.l for x in other):
            self.pivots.append(Pivot('LOW', mid.l, mid.open_at, b.available_at, self.timeframe))
        if all(mid.h > x.h for x in other):
            self.pivots.append(Pivot('HIGH', mid.h, mid.open_at, b.available_at, self.timeframe))

    def atr(self):
        bars = list(self.bars)[-(self.cfg.atr_window+1):]
        if len(bars) < self.cfg.atr_window+1:
            return None
        tr = [max(b.h-b.l, abs(b.h-a.c), abs(b.l-a.c)) for a,b in zip(bars,bars[1:])]
        return sum(tr)/len(tr)

    def fresh(self, at):
        return bool(self.bars and self.bars[-1].available_at <= at
                    and 0 <= at-self.bars[-1].close_at < TIMEFRAMES[self.timeframe])


class FrameBook:
    def __init__(self, cfg=FrameConfig()):
        self.cfg = cfg
        self.states = {tf: FrameState(tf,cfg) for tf in TIMEFRAMES}
        # O(1) aggregation accumulators: [bucket, count, open, high, low, close, volume, available_at].
        self.groups = {tf: None for tf in TIMEFRAMES if tf != '5m'}
        self.symbol = self.source = None
        self.last_close = None
        self.counts = Counter()
        self.gap = False

    def on_bar(self, b):
        if b.close_at-b.open_at != 300 or b.open_at % 300:
            raise ValueError('EXPECTED_ALIGNED_5M')
        if self.symbol is not None and (b.symbol != self.symbol or b.source != self.source):
            raise ValueError('FRAME_STREAM_IDENTITY_CHANGED')
        if self.last_close is not None and b.open_at < self.last_close:
            raise ValueError('FRAME_DUPLICATE_OR_OUT_OF_ORDER')
        self.gap = self.last_close is not None and b.open_at != self.last_close
        if self.gap:
            self.counts['gaps'] += 1
            for state in self.states.values():
                state.bars.clear()
                state.pivots.clear()
            for tf in self.groups: self.groups[tf] = None
        self.symbol, self.source, self.last_close = b.symbol, b.source, b.close_at
        completed = {'5m': b}
        self.states['5m'].append(b)
        src = b
        for tf,base in (('15m',300),('1h',900),('4h',3600),('1d',14400)):
            if tf != '15m' and src is b: break
            step = TIMEFRAMES[tf]; bucket = src.open_at//step*step; g = self.groups[tf]
            if g is not None and g[0] != bucket:
                self.counts['incomplete_'+tf] += 1; g = self.groups[tf] = None
            if g is None:
                if src.open_at != bucket: break
                g = self.groups[tf] = [bucket,0,src.o,src.h,src.l,src.c,0.0,src.available_at]
            g[1] += 1; g[3] = max(g[3],src.h); g[4] = min(g[4],src.l); g[5] = src.c
            g[6] += src.volume; g[7] = max(g[7],src.available_at)
            if src.close_at != bucket+step: break
            if g[1] != step//base: raise ValueError('AGGREGATION_COUNT_MISMATCH')
            agg = Bar(b.symbol,bucket,bucket+step,g[7],g[2],g[3],g[4],g[5],g[6],b.source+'|AGG:'+tf)
            self.states[tf].append(agg); self.counts[tf] += 1; completed[tf] = agg
            self.groups[tf] = None; src = agg
        self.counts['5m'] += 1
        return completed

    def context(self, price, side, at):
        out = {'ready': True, 'timeframes': {}, 'resistance': None, 'support': None}
        ahead, behind = [], []
        for tf in ('1h','4h'):
            state = self.states[tf]
            ready = state.fresh(at) and len(state.bars) >= self.cfg.context_min_bars
            out['ready'] &= ready
            out['timeframes'][tf] = {'ready': ready, 'bars': len(state.bars),
                                    'last_close': state.bars[-1].close_at if state.bars else None}
            if not ready: continue
            bars = list(state.bars)
            out['timeframes'][tf]['direction'] = (1 if bars[-1].c > bars[0].c else -1 if bars[-1].c < bars[0].c else 0)
            for p in state.pivots:
                if p.available_at > at: continue
                if p.kind == ('HIGH' if side == 1 else 'LOW') and side*(p.price-price) > 0:
                    ahead.append(p)
                if p.kind == ('LOW' if side == 1 else 'HIGH') and side*(price-p.price) > 0:
                    behind.append(p)
        if ahead: out['resistance'] = min(ahead,key=lambda p: side*(p.price-price))
        if behind: out['support'] = min(behind,key=lambda p: side*(price-p.price))
        return out

    def floor(self, side, at, born_at=0, tf='15m'):
        state = self.states[tf]
        atr = state.atr()
        if atr is None or not state.fresh(at): return None
        eligible = [p for p in state.pivots if p.kind == ('LOW' if side == 1 else 'HIGH')
                    and p.formed_at >= born_at and p.available_at <= at]
        if not eligible: return None
        p = eligible[-1]
        mark = state.bars[-1].c
        buffer = max(atr*self.cfg.buffer_atr, mark*self.cfg.epsilon_bps/10000)
        stop = p.price-side*buffer
        return (stop,p) if stop > 0 and side*(mark-stop) > 0 else None
