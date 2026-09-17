"""Bounded deterministic wiring. Real-data wire mode deliberately computes NO PnL."""
from collections import Counter
from dataclasses import asdict
from math import isclose
from ..catalog import REGISTRY, Policy
from ..rolling_market_facts import RollingMarketFacts
from .activation import Activation
from .execution import ScopedSimulator
from .management_feed import ManagementFeed
from .relative_strength import RelativeStrength
from .timeframes import FrameBook, FrameConfig


class Pipeline:
    def __init__(self,symbols,strategy='A',side=1,replay=False,cfg=FrameConfig(),policy=Policy()):
        if strategy in ('D','PB06'):
            raise ValueError('DATA_UNAVAILABLE:external_source_producer_not_bound')
        if strategy not in REGISTRY or side not in (-1,1) or REGISTRY[strategy].side not in (0,side):
            raise ValueError('UNSUPPORTED_STRATEGY_OR_SIDE')
        if strategy == 'C' and 'BTCUSDT' not in symbols:
            raise ValueError('C_REQUIRES_BTC_REFERENCE')
        self.symbols, self.strategy, self.side = tuple(symbols),strategy,side
        self.books = {s:FrameBook(cfg) for s in symbols}
        self.market_facts = {s:RollingMarketFacts() for s in symbols}
        tradable = [s for s in symbols if strategy != 'C' or s != 'BTCUSDT']
        if replay and len(tradable) != 1:
            raise ValueError('MULTIASSET_SHARED_CAPITAL_NOT_IMPLEMENTED')
        self.activations = {s:Activation(strategy,side,cfg,policy) for s in tradable}
        self.rs = {s:RelativeStrength(s) for s in tradable} if strategy == 'C' else {}
        self.sim = ScopedSimulator(tradable[0],policy=policy) if replay else None
        self.feed = ManagementFeed(policy)
        self.evidence = {s:[Activation(pb,sign,cfg,policy) for pb in ('PB01','PB02','PB03','PB05')
                            for sign in (1,-1) if (pb,sign)!=(strategy,side)] for s in symbols} if replay else {}
        self.scenarios, self.management_events = [], []
        self.counts = Counter()
        self.last_open = None
        self.derived = Counter()
        self.mismatches = []
        self.last_bar = {}

    def on_group(self,group,stored=None):
        if not group: return
        opens = {b.open_at for b in group.values()}
        if len(opens)!=1: raise ValueError('GROUP_OPEN_TIME_MISMATCH')
        opening = next(iter(opens))
        if self.last_open is not None and opening <= self.last_open:
            raise ValueError('GROUP_NOT_STRICTLY_LATER')
        self.last_open = opening
        done = {}
        for symbol in sorted(group):
            b = group[symbol]
            if b.symbol != symbol or symbol not in self.books:
                raise ValueError('UNKNOWN_STREAM')
            if b.available_at != b.close_at:
                raise ValueError('REPLAY_REQUIRES_EXPLICIT_BACKFILL_CLOSE_ASSUMPTION')
            if self.sim and symbol == self.sim.symbol: self.sim.on_bar(b)  # Existing stops/intents before current CLOSE information.
            done[symbol] = self.books[symbol].on_bar(b)
            if stored is not None: self.compare_derived(symbol,done[symbol],stored)
            self.last_bar[symbol] = b
        for symbol,act in self.activations.items():
            if symbol not in group:
                if symbol in self.rs: self.rs[symbol].reset()
                continue
            b,book = group[symbol],self.books[symbol]
            external = []
            if symbol in self.rs and '15m' in done[symbol]:
                external = self.rs[symbol].on_pair(done[symbol]['15m'],done.get('BTCUSDT',{}).get('15m'))
            facts = self.market_facts[symbol].compact_before(done[symbol]['15m'],act.side) if '15m' in done[symbol] else None
            scenarios,_ = act.on_bar(b,done[symbol],book,external,shared_facts=facts)
            for s in scenarios:
                self.scenarios.append(asdict(s))
                self.counts['activated'] += 1
            if self.sim:
                self.manage_before_entries(b,book,done[symbol],act.compiled_final,facts)
                for s in scenarios:
                    occupied = any(c.thesis_alive and (c.tranches or cid in {k for k,_,_ in self.sim.pending})
                                   for cid,c in self.sim.campaigns.items() if cid in self.sim.active_ids)
                    if occupied:
                        self.counts['one_slot_deferred'] += 1
                    else:
                        self.sim.submit(s)
            self.counts['base_bars'] += 1
            if '15m' in done[symbol]: self.market_facts[symbol].commit(done[symbol]['15m'])

    def dispatch(self,cid,event,b):
        self.sim.on_campaign_event(cid,event,b.available_at)
        self.management_events.append({'campaign_id':cid,**asdict(event)})
        self.counts['management_'+event.kind] += 1

    def manage_before_entries(self,b,book,completed,own_evidence,shared_facts=None):
        final = list(own_evidence)
        # Evidence price detectors only advance on completed 15m bars; between those
        # closes there can be no new compiled evidence, so avoid 7 Activation calls.
        if '15m' in completed:
            for detector in self.evidence[b.symbol]:
                facts = self.market_facts[b.symbol].compact_before(completed['15m'],detector.side)
                detector.on_bar(b,completed,book,shared_facts=facts)
                final += detector.compiled_final
        for cid in tuple(self.sim.active_ids):
            c = self.sim.campaigns[cid]
            if book.gap:
                self.feed.memory.pop(cid,None)
                c.opposition.clear()
            for event in self.feed.on_close(c,b,book): self.dispatch(cid,event,b)
            for e in final:
                for event in self.feed.register_opposition(c,e,b): self.dispatch(cid,event,b)

    def compare_derived(self,symbol,completed,stored):
        for tf,b in completed.items():
            if tf == '5m': continue
            expected = stored.get((symbol,tf,b.open_at))
            self.derived[tf+'_built'] += 1
            if expected is None:
                self.derived[tf+'_missing_stored'] += 1
                continue
            same = all(isclose(getattr(b,x),getattr(expected,x),rel_tol=1e-12,abs_tol=1e-8)
                       for x in ('o','h','l','c','volume'))
            self.derived[tf+'_compared'] += 1
            if not same:
                self.mismatches.append((symbol,tf,b.open_at))

    def summary(self):
        return {'grade':'PRICE_ONLY_RESEARCH_REPLAY' if self.sim else 'REAL_DATA_WIRING_ONLY_NO_PNL',
                'strategy':self.strategy,'side':self.side,'counts':dict(self.counts),
                'activation':{s:dict(a.counts) for s,a in self.activations.items()},
                'rs':{s:dict(r.counts) for s,r in self.rs.items()},
                'frames':{s:dict(b.counts) for s,b in self.books.items()},
                'derived_parity':dict(self.derived),'derived_mismatches':self.mismatches,
                'portfolio':self.sim.report() if self.sim else None,
                'limitations':['No original PIT revision proof; explicit historical-close assumption.',
                               'No futures funding, margin, liquidation or shared multiasset portfolio.',
                               'MTF/RS thresholds are unoptimized research seeds.']}


def run_streams(streams,strategy='A',side=1,replay=False,cfg=FrameConfig()):
    symbols = sorted({s for s,tf in streams if tf=='5m'})
    p = Pipeline(symbols,strategy,side,replay,cfg)
    stored = {(s,tf,b.open_at):b for (s,tf),bars in streams.items() if tf!='5m' for b in bars}
    # Hot single-symbol research path: source stream is already ordered/audited.
    # Avoid rebuilding 525k one-item dictionaries and sorting their timestamps.
    if len(symbols) == 1:
        symbol = symbols[0]
        for b in streams[symbol,'5m']:
            p.on_group({symbol:b},stored)
        return p
    groups = {}
    for symbol in symbols:
        for b in streams[symbol,'5m']:
            groups.setdefault(b.open_at,{})[symbol] = b
    for opening in sorted(groups): p.on_group(groups[opening],stored)
    return p
