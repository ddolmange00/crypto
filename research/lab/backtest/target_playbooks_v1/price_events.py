"""Bounded-window OHLCV seed detectors; NOT legacy C-E1 and NOT tuned alpha.
Eight price-only templates supported; C/D/PB06 require enriched causal events.
Single configured timeframe. MTF/external facts enter through the Event contract.
"""
from collections import deque
from dataclasses import dataclass
from .catalog import REGISTRY
from .models import Bar, Event, Fact


@dataclass(frozen=True)
class DetectorConfig:
    window: int = 32
    fast: int = 5
    epsilon_bps: float = 5.0
    buffer_atr: float = .25
    compression_atr: float = 10.0
    balance_atr: float = .5
    overheat_atr: float = 2.0
    max_setup_bars: int = 64


class PriceEvents:
    def __init__(self, strategy_id: str, side: int, config=DetectorConfig()):
        self.spec, self.side, self.cfg = REGISTRY[strategy_id], side, config
        if side not in (-1, 1) or (self.spec.side and side != self.spec.side):
            raise ValueError('UNSUPPORTED_SIDE')
        if strategy_id in ('PB06', 'C', 'D'):
            raise ValueError('ENRICHED_EVENT_FEED_REQUIRED')
        self.history = deque(maxlen=config.window)
        self.track = None
        self.count = 0
        self.last_close = None
        self.symbol = None

    def directed(self, b: Bar):
        s = self.side
        return (s*b.o, b.h if s == 1 else -b.l, b.l if s == 1 else -b.h, s*b.c)

    def on_bar(self, b: Bar) -> list[Event]:
        if self.symbol is not None and b.symbol != self.symbol:
            raise ValueError('DETECTOR_SYMBOL_CHANGED')
        if self.last_close is not None and b.open_at < self.last_close:
            raise ValueError('DUPLICATE_OR_OUT_OF_ORDER')
        if self.last_close is not None and b.open_at != self.last_close:
            self.history.clear()
            self.track = None  # no sequence across a data gap
        self.symbol, self.last_close = b.symbol, b.close_at
        out = self.evaluate(b) if len(self.history) == self.cfg.window else []
        self.history.append(b)
        self.count += 1
        return out

    def evaluate(self, b: Bar) -> list[Event]:
        d = [self.directed(x) for x in self.history]
        o, h, l, c = self.directed(b)
        p = d[-1]
        tr = [max(x[1]-x[2], abs(x[1]-d[i-1][3]), abs(x[2]-d[i-1][3])) for i, x in enumerate(d) if i]
        atr = sum(tr)/len(tr)
        if atr <= 0: return []
        fast, slow = sum(x[3] for x in d[-self.cfg.fast:])/self.cfg.fast, sum(x[3] for x in d)/len(d)
        lo, hi = min(x[2] for x in d), max(x[1] for x in d)
        eps, buf = abs(c)*self.cfg.epsilon_bps/10000, atr*self.cfg.buffer_atr
        sid = self.spec.id
        if self.track is None:
            starts = {'PB01': fast > slow and c > slow,
                      'PB02': hi-lo <= atr*self.cfg.compression_atr,
                      'A': hi-lo <= atr*self.cfg.compression_atr,
                      'PB03': l < lo and c < lo,
                      'PB04': abs(fast-slow) <= atr*self.cfg.balance_atr,
                      'PB05': fast < slow and p[3] <= hi and c > hi+eps,
                      'B': p[3] >= lo and c < lo-eps,
                      'E': slow-c >= atr*self.cfg.overheat_atr}
            if not starts[sid]: return []
            boundary = lo if sid in ('PB03', 'PB04', 'B') else hi
            if sid == 'E': boundary = max(x[1] for x in d[-self.cfg.fast:])
            self.track = dict(cursor=0, born=b.close_at, age=self.count,
                              boundary=boundary, stop=min(lo, l)-buf,
                              target=(lo+hi)/2 if sid == 'PB04' else hi if sid in ('PB03', 'B') else None,
                              pivot_low=l, resume=hi)
        t = self.track
        if self.count-t['age'] > self.cfg.max_setup_bars or c < t['stop']:
            event = self.make_event(b, 'INVALIDATE')
            self.track = None
            return [event]
        cursor = t['cursor']
        kind = self.spec.sequence[cursor]
        boundary = t['boundary']
        conditions = {
            'TREND': True, 'COMPRESSION': True, 'SWEEP': True, 'BALANCE': True,
            'OUTSIDE_BREAK': True, 'OVERHEAT': True,
            'PULLBACK': c < p[3] and l > t['stop'],
            'LOW_CONFIRMED': d[-2][2] < min(d[-3][2], d[-1][2], l),
            'RESUME': c > t['resume']+eps,
            'BREAK': p[3] <= boundary and c > boundary+eps,
            'ACCEPT': c > boundary+eps,
            'RETEST': l <= boundary+eps and c > boundary+eps,
            'FIRST_RETEST': l <= boundary+eps and c > boundary+eps,
            'RECLAIM': c > boundary+eps,
            'LOCAL_CONFIRM': c > p[1]+eps,
            'EDGE_TOUCH': l <= boundary+buf and c >= t['stop'],
            'OLD_BREAK': c > boundary+eps,
            'OPPOSITE_ACCEPT': c > boundary+eps,
            'BREAK_FAILED': c > boundary+eps,
            'FAILED_RETEST': l <= boundary+eps and c > boundary+eps,
            'FIRST_BOUNCE': c < p[3] and c > boundary,
            'BOUNCE_FAILED': c > p[1]+eps,
        }
        if kind == 'FIRST_RETEST' and l <= boundary+eps and c <= boundary+eps:
            event = self.make_event(b, 'INVALIDATE')
            self.track = None
            return [event]
        if not conditions[kind]: return []
        if kind == 'LOW_CONFIRMED':
            t['resume'] = max(d[-2][1], d[-1][1])
        event = self.make_event(b, kind)
        t['cursor'] += 1
        if t['cursor'] == len(self.spec.sequence): self.track = None
        return [event]

    def make_event(self, b: Bar, kind: str) -> Event:
        t, s = self.track, self.side
        oid = f'{b.symbol}:{self.spec.id}:{s}:{t["born"]}'
        facts = {}
        if kind == 'FIRST_RETEST':
            facts['first_retest'] = Fact(1., 'boolean', b.close_at, b.available_at,
                                         b.available_at, 'price-events', 'seed-v1')
        return Event(oid+':'+kind, oid, b.symbol, s, kind, b.close_at, b.available_at,
                     s*t['boundary'], s*t['stop'], None if t['target'] is None else s*t['target'],
                     self.spec.family, facts, oid+':level', entry_price=b.c)
