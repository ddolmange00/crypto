"""Target management proposes intents; only simulator effects change inventory."""
from dataclasses import dataclass, field
from .catalog import Policy, REGISTRY
from .models import Event, Intent, Scenario


@dataclass
class Tranche:
    tranche_id: str
    role: str
    side: int
    quantity: float
    entry: float
    stop: float
    born_at: int
    entry_fee: float
    birth_event: str
    original_r: float


@dataclass
class Campaign:
    scenario: Scenario
    tranches: list[Tranche] = field(default_factory=list)
    thesis_alive: bool = True
    watch_continuation: bool = False
    adds: int = 0
    reentries: int = 0
    initial_quantity: float = 0.0
    opposition: list[Event] = field(default_factory=list)
    proposed_events: set[str] = field(default_factory=set)
    target: float | None = None


class TargetManager:
    def __init__(self, policy: Policy = Policy()):
        self.policy = policy

    @staticmethod
    def number(e: Event, name: str, unit: str, now: int):
        f = e.facts.get(name)
        return f.value if f and f.usable(now, unit) else None

    def on_event(self, c: Campaign, e: Event, now: int, mark: float) -> list[Intent]:
        s = c.scenario
        if (e.symbol != s.symbol or e.available_at > now or e.ambiguous
                or e.available_at < s.born_at):
            return []
        if e.event_id in c.proposed_events or now < e.observed_at:
            return []
        c.proposed_events.add(e.event_id)
        spec = REGISTRY[s.strategy_id]
        def intent(action, role='', price=None, reason=''):
            return Intent(s.scenario_id + ':' + e.event_id + ':' + action + ':' + role,
                          action, e.event_id, now, role, price, reason or e.kind)
        if e.kind == 'INVALIDATE' and e.opportunity_id == s.opportunity_id:
            c.thesis_alive = False
            c.watch_continuation = False
            return [intent('CANCEL_ADDS'), intent('EXIT')]
        if not c.thesis_alive:
            return []
        if e.kind == 'OPPOSING_PLAYBOOK_EVENT' and e.side == -s.side and e.playbook != spec.family:
            return [intent('REDUCE', 'TACTICAL')]
        if e.side == s.side and e.kind in ('TACTICAL_INVALID', 'EXPANSION_INVALID'):
            return [intent('REDUCE', e.kind.split('_')[0])]
        if e.side == s.side and e.kind == 'TARGET_REACHED':
            if spec.target_style != 'runner':
                return [intent('EXIT', reason='STRUCTURAL_TARGET_EXIT')]
            next_target = self.number(e, 'next_target', 'price', now)
            floor = self.number(e, 'confirmed_stop', 'price', now)
            payoff = self.number(e, 'incremental_net', 'price', now)
            accepted = self.number(e, 'target_accepted', 'boolean', now)
            out = [intent('REDUCE', 'TACTICAL')]
            if (accepted == 1 and floor is not None and next_target is not None
                    and payoff is not None and payoff > self.policy.min_forward_net
                    and s.side * (next_target - mark) > 0):
                out += [intent('TIGHTEN', price=floor), intent('EXTEND', price=next_target)]
            return out
        if e.side == s.side and e.kind == 'STRUCTURE_ADVANCE' and spec.target_style != 'range_exit':
            floor = self.number(e, 'confirmed_stop', 'price', now)
            return [intent('TIGHTEN', price=floor)] if floor is not None else []
        ready = self.failed_opposition(c, e)
        fresh_resume = e.kind in ('RESUME', 'RETEST_HOLD') and e.side == s.side
        if not (ready or fresh_resume) or not spec.allow_add:
            return []
        floor = self.number(e, 'confirmed_stop', 'price', now)
        if floor is None or s.side * (mark - floor) <= 0:
            return []
        if not c.tranches:
            if c.watch_continuation and c.reentries < self.policy.max_reentries:
                return [intent('REENTER', 'TACTICAL', floor)]
            return []
        if c.adds >= self.policy.max_adds:
            return []
        pnl = sum(t.side * (mark - t.entry) * t.quantity for t in c.tranches)
        if pnl <= 0 or any(s.side * (floor - t.stop) < 0 for t in c.tranches):
            return []
        return [intent('TIGHTEN', price=floor), intent('ADD', 'EXPANSION', floor,
                'FAILED_OPPOSITION_SEQUENCE' if ready else 'PULLBACK_RESUME')]

    def failed_opposition(self, c: Campaign, e: Event) -> bool:
        steps = ('OPPOSING_SETUP', 'OPPOSING_INVALIDATED', 'RECLAIM', 'ACCEPT', 'RETEST_HOLD')
        if c.opposition and e.available_at - c.opposition[0].available_at > self.policy.ttl_seconds:
            c.opposition.clear()
        if e.kind == steps[0] and e.side == -c.scenario.side:
            c.opposition = [e]
            return False
        n = len(c.opposition)
        if not n or e.kind != steps[n]:
            return False
        first, last = c.opposition[0], c.opposition[-1]
        expected_side = -c.scenario.side if n == 1 else c.scenario.side
        if (e.side != expected_side or e.observed_at <= last.observed_at
                or e.level_id != first.level_id or e.opportunity_id != first.opportunity_id):
            return False
        c.opposition.append(e)
        if len(c.opposition) == len(steps):
            c.opposition.clear()
            return True
        return False
