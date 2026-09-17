"""15m setup -> separate later 5m confirmation -> next-open scenario intent."""
from collections import Counter
from dataclasses import dataclass, replace
from hashlib import sha256
from ..catalog import Policy, REGISTRY
from ..models import Event, Fact
from ..price_events import PriceEvents
from ..fast_price_events import FastPriceEvents
from ..scenarios import ScenarioEngine
from .timeframes import FrameConfig


@dataclass
class Armed:
    scenario: object
    trigger: float
    armed_at: int


class Activation:
    def __init__(self, strategy, side, cfg=FrameConfig(), policy=Policy()):
        self.strategy, self.side, self.cfg, self.policy = strategy, side, cfg, policy
        self.detector = None if strategy in ('C','D','PB06') else FastPriceEvents(strategy,side)
        self.engine = ScenarioEngine(REGISTRY[strategy],policy)
        self.armed = None
        self.counts = Counter()
        self.last_context = None
        self.compiled_final = []

    def reset_gap(self):
        if self.detector is not None:
            self.detector = FastPriceEvents(self.strategy,self.side)
        self.engine = ScenarioEngine(REGISTRY[self.strategy],self.policy)
        self.armed = None
        self.counts['gap_reset'] += 1

    def on_events(self, events, trigger_bar):
        for e in events:
            s = self.engine.on_event(e,e.available_at)
            self.counts['events'] += 1
            if s is not None:
                trigger = trigger_bar.h if s.side == 1 else trigger_bar.l
                self.armed = Armed(s,trigger,trigger_bar.available_at)
                self.counts['setups'] += 1
                self.compiled_final.append(e)

    def on_bar(self, bar, completed, book, external_events=(), shared_facts=None):
        self.compiled_final = []
        if book.gap: self.reset_gap()
        out = []
        if self.armed and bar.available_at > self.armed.armed_at:
            a, s = self.armed, self.armed.scenario
            if (bar.close_at-a.armed_at > self.cfg.trigger_wait_seconds
                    or s.side*(bar.c-s.invalidation) <= 0):
                self.counts['expired_or_invalid'] += 1
                self.armed = None
            elif s.side*(bar.c-a.trigger) > bar.c*self.cfg.epsilon_bps/10000:
                context = book.context(bar.c,s.side,bar.available_at)
                self.last_context = context
                if not context['ready']:
                    self.counts['context_not_ready'] += 1
                elif s.target is not None and s.side*(s.target-bar.c) <= 0:
                    self.counts['target_already_passed'] += 1
                    self.armed = None
                else:
                    targets = [s.target] if s.target else []
                    if context['resistance']: targets.append(context['resistance'].price)
                    target = min(targets,key=lambda x:s.side*(x-bar.c)) if targets else None
                    cost = bar.c*2*(self.policy.fee_bps+self.policy.slippage_bps)/10000
                    if target is not None and s.side*(target-bar.c) <= cost:
                        self.counts['target_distance_below_cost'] += 1
                        self.armed = None
                    else:
                        tid = s.scenario_id+':5m:'+str(bar.close_at)
                        width = bar.c*self.policy.entry_band_bps/10000
                        out.append(replace(s, scenario_id=sha256(tid.encode()).hexdigest()[:24],
                                           born_at=bar.available_at, expires_at=bar.available_at+self.policy.ttl_seconds,
                                           entry_low=bar.c-width, entry_high=bar.c+width, target=target,
                                           event_ids=s.event_ids+(tid,), policy_version='target-mtf-v0.2-research'))
                        self.counts['activated'] += 1
                        self.armed = None
        raw = list(external_events)
        if '15m' in completed and self.detector is not None:
            raw += (self.detector.on_bar_compact(completed['15m'],shared_facts)
                    if isinstance(shared_facts,tuple) else self.detector.on_bar_facts(completed['15m'],shared_facts)
                    if shared_facts is not None else self.detector.on_bar(completed['15m']))
        self.on_events(raw,bar)
        return out, raw
