"""Causal management-event producers; every output is addressed to ONE campaign."""
from dataclasses import dataclass, field
from ..catalog import Policy, REGISTRY
from ..models import Event, Fact


@dataclass
class Memory:
    targets: set = field(default_factory=set)
    accept_target: float | None = None
    accepts: int = 0
    last_pivot: int = -1
    resume: tuple | None = None
    opposition: tuple | None = None
    role_keys: set = field(default_factory=set)


class ManagementFeed:
    def __init__(self, policy=Policy()):
        self.policy = policy
        self.memory = {}

    def event(self, c, b, kind, facts=None, side=None, origin=None, suffix=''):
        s = c.scenario
        oid = origin.opportunity_id if origin else s.opportunity_id
        level = origin.level_id if origin else s.level_id
        eid = f'{s.scenario_id}:{kind}:{b.close_at}:{suffix}'
        return Event(eid, oid, b.symbol, s.side if side is None else side, kind,
                     b.close_at, b.available_at, origin.anchor if origin else (s.entry_low+s.entry_high)/2,
                     origin.invalidation if origin else s.invalidation,
                     c.target, origin.playbook if origin else REGISTRY[s.strategy_id].family,
                     facts or {}, level, entry_price=b.c)

    @staticmethod
    def fact(value, unit, b, source='management-feed-v0.2'):
        return Fact(value, unit, b.close_at, b.available_at, b.available_at, source, 'research-seed-v1')

    def register_opposition(self, c, e, b):
        s = c.scenario
        if (not c.thesis_alive or not c.tranches or e.side != -s.side
                or e.symbol != s.symbol or e.available_at < s.born_at
                or e.playbook == REGISTRY[s.strategy_id].family):
            return []
        m = self.memory.setdefault(s.scenario_id,Memory())
        if m.opposition and m.opposition[0].opportunity_id == e.opportunity_id:
            return []
        m.opposition = (e,0,b.close_at)
        return [self.event(c,b,'OPPOSING_PLAYBOOK_EVENT',side=e.side,origin=e,suffix=e.event_id),
                self.event(c,b,'OPPOSING_SETUP',side=e.side,origin=e,suffix=e.event_id)]

    def opposition_step(self, c, b, book, m):
        if m.opposition is None: return []
        e, stage, last_at = m.opposition
        if b.close_at <= last_at: return []
        if b.available_at-e.available_at > self.policy.ttl_seconds:
            m.opposition = None
            return []
        side, eps = c.scenario.side, b.c*book.cfg.epsilon_bps/10000
        favorable = side*(b.c-e.anchor) > eps
        touched = b.l <= e.anchor+eps if side == 1 else b.h >= e.anchor-eps
        ok = (e.side*(b.c-e.invalidation) <= 0 if stage == 0
              else favorable and touched if stage == 3 else favorable)
        if not ok: return []
        kinds = ('OPPOSING_INVALIDATED','RECLAIM','ACCEPT','RETEST_HOLD')
        floor = book.floor(side,b.available_at,c.scenario.born_at)
        facts = {'confirmed_stop': self.fact(floor[0],'price',b)} if floor else {}
        out = self.event(c,b,kinds[stage],facts, e.side if stage == 0 else side, e, e.event_id)
        m.opposition = None if stage == 3 else (e,stage+1,b.close_at)
        return [out]

    def on_close(self, c, b, book):
        s = c.scenario
        if b.symbol != s.symbol or b.available_at < s.born_at:
            return []
        m = self.memory.setdefault(s.scenario_id,Memory())
        if not c.thesis_alive: return []
        if s.side*(b.c-s.invalidation) <= 0:
            m.opposition = None
            return [self.event(c,b,'INVALIDATE')]
        if not c.tranches and not c.watch_continuation: return []
        out = self.opposition_step(c,b,book,m)
        floor = book.floor(s.side,b.available_at,s.born_at)
        if floor and floor[1].formed_at != m.last_pivot:
            value, pivot = floor
            m.last_pivot = pivot.formed_at
            h = list(book.states['15m'].bars)
            threshold = max(x.h for x in h[-3:]) if s.side == 1 else min(x.l for x in h[-3:])
            m.resume = (threshold,value,b.close_at,pivot.formed_at)
            if c.tranches and all(s.side*(value-t.stop) >= 0 for t in c.tranches):
                out.append(self.event(c,b,'STRUCTURE_ADVANCE',{'confirmed_stop':self.fact(value,'price',b)}))
        if m.resume:
            trigger, stop, formed, key = m.resume
            if b.close_at > formed and s.side*(b.c-trigger) > b.c*book.cfg.epsilon_bps/10000:
                out.append(self.event(c,b,'RESUME',{'confirmed_stop':self.fact(stop,'price',b)},suffix=str(key)))
                m.resume = None
            elif s.side*(b.c-stop) <= 0:
                m.resume = None
        if c.tranches:
            out += self.role_events(c,b,book,m)
            out += self.target_events(c,b,book,m,floor)
        return out

    def role_events(self,c,b,book,m):
        out = []
        for role,tf in (('TACTICAL','15m'),('EXPANSION','5m')):
            if not any(t.role == role for t in c.tranches): continue
            born = max(t.born_at for t in c.tranches if t.role == role)
            pivots = [p for p in book.states[tf].pivots if p.formed_at >= born
                      and p.available_at <= b.available_at
                      and p.kind == ('LOW' if c.scenario.side == 1 else 'HIGH')]
            if not pivots: continue
            p = pivots[-1]
            key = (role,p.formed_at)
            if key not in m.role_keys and c.scenario.side*(b.c-p.price) < 0:
                out.append(self.event(c,b,role+'_INVALID',suffix=str(p.formed_at)))
                m.role_keys.add(key)
        return out

    def target_events(self,c,b,book,m,floor):
        target, side = c.target, c.scenario.side
        if target is None: return []
        if m.accept_target != target:
            m.accept_target, m.accepts = target, 0
        eps = b.c*book.cfg.epsilon_bps/10000
        m.accepts = m.accepts+1 if side*(b.c-target) > eps else 0
        touched = b.h >= target if side == 1 else b.l <= target
        accepted = m.accepts >= book.cfg.acceptance_bars
        phase = 'accepted' if accepted else 'touch'
        if not touched or (target,phase) in m.targets: return []
        m.targets.add((target,phase))
        facts = {'target_accepted': self.fact(float(accepted),'boolean',b)}
        context = book.context(b.c,side,b.available_at)
        nxt = context['resistance']
        if accepted and floor and context['ready'] and nxt and side*(nxt.price-target)>0:
            cost = b.c*2*(self.policy.fee_bps+self.policy.slippage_bps)/10000
            facts.update(confirmed_stop=self.fact(floor[0],'price',b),
                         next_target=self.fact(nxt.price,'price',b),
                         incremental_net=self.fact(side*(nxt.price-b.c)-cost,'price',b))
        return [self.event(c,b,'TARGET_REACHED',facts,suffix=phase)]
