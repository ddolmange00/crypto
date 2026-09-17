"""One-symbol offline linear-PnL simulator. Never calls an exchange or a DB.
No futures margin/liquidation model: output is price-only research, not OOS evidence.
"""
from dataclasses import asdict
from .catalog import Policy
from .management import Campaign, Tranche, TargetManager
from .models import Bar, Event, Intent, Scenario
from .risk import ResearchProfile, approve_quantity


class Simulator:
    def __init__(self, symbol: str, profile=ResearchProfile(), policy=Policy()):
        self.symbol, self.profile, self.policy = symbol, profile, policy
        self.cash = profile.initial_cash
        self.campaigns: dict[str, Campaign] = {}
        self.pending: list[tuple[str, Intent, float]] = []
        self.effects: list[dict] = []
        self.curve: list[tuple[int, float]] = []  # retained for contract/debug compatibility
        self._peak_equity = profile.initial_cash
        self._max_drawdown = 0.0
        self.executed: set[str] = set()
        self.manager = TargetManager(policy)
        self.last_close = -1
        self.mark = 0.0
        self.active_ids: set[str] = set()

    def slip(self, price: float, side: int, opening: bool) -> float:
        return price * (1 + side * (1 if opening else -1) * self.policy.slippage_bps / 10000)

    def equity(self, mark: float) -> float:
        return self.cash + sum(t.side * (mark - t.entry) * t.quantity
                               for cid in self.active_ids for c in (self.campaigns[cid],) for t in c.tranches)

    def gross(self, mark: float) -> float:
        return sum(t.quantity * mark for cid in self.active_ids for c in (self.campaigns[cid],) for t in c.tranches)

    def submit(self, s: Scenario):
        if s.symbol != self.symbol:
            raise ValueError('ONE_SYMBOL_SIMULATOR')
        if s.scenario_id in self.campaigns:
            return
        self.campaigns[s.scenario_id] = Campaign(s, target=s.target)
        self.active_ids.add(s.scenario_id)
        i = Intent(s.scenario_id + ':ENTER', 'ENTER', s.event_ids[-1], s.born_at)
        self.pending.append((s.scenario_id, i, 0.0))

    def on_event(self, e: Event, as_of: int):
        for cid in tuple(self.active_ids):
            c = self.campaigns[cid]
            intents = self.manager.on_event(c, e, as_of, self.mark)
            for i in intents:
                if i.action == 'CANCEL_ADDS':
                    self.pending = [(k, x, q) for k, x, q in self.pending
                                    if k != cid or x.action not in ('ENTER', 'ADD', 'REENTER')]
                    continue
                self.pending.append((cid, i, 0.0))

    def record(self, cid, action, at, **fields):
        self.effects.append(dict(campaign_id=cid, action=action, at=at, **fields))

    def open_inventory(self, cid: str, i: Intent, bar: Bar):
        c = self.campaigns[cid]
        s = c.scenario
        if (not c.thesis_alive or i.available_at > bar.open_at
                or bar.open_at - i.available_at > self.policy.intent_ttl_seconds):
            return
        price = self.slip(bar.o, s.side, True)
        stop = s.initial_stop if i.action == 'ENTER' else i.price
        if stop is None or not s.entry_low <= price <= s.entry_high and i.action == 'ENTER':
            self.record(cid, 'REJECT', bar.open_at, reason='ENTRY_BAND_OR_STOP')
            return
        if i.action == 'ENTER' and bar.open_at > s.expires_at:
            self.record(cid, 'REJECT', bar.open_at, reason='SCENARIO_EXPIRED')
            return
        wanted = (self.profile.campaign_risk_seed / abs(price - stop)
                  if i.action == 'ENTER' and price != stop else c.initial_quantity * self.policy.add_fraction)
        if i.action == 'ADD' and (not c.tranches or c.adds >= self.policy.max_adds):
            return
        if i.action == 'REENTER' and (c.tranches or not c.watch_continuation
                                      or c.reentries >= self.policy.max_reentries):
            return
        q = approve_quantity(price, stop, s.side, wanted * self.profile.fill_fraction,
                             self.equity(price), self.gross(price), self.policy.fee_bps, self.profile)
        if not q:
            self.record(cid, 'REJECT', bar.open_at, reason='FEASIBILITY')
            return
        self.record(cid, 'FILL_DECISION', bar.open_at, requested_quantity=wanted,
                    filled_quantity=q, cancelled_quantity=max(0., wanted-q))
        roles = self.policy.role_weights if i.action == 'ENTER' else ((i.role, 1.0),)
        for role, weight in roles:
            part = q * weight
            fee = part * price * self.policy.fee_bps / 10000
            tid = cid + ':' + str(len(self.effects))
            c.tranches.append(Tranche(tid, role, s.side, part, price, stop,
                                      bar.open_at, fee, i.event_id, abs(price - stop)))
            self.cash -= fee
            self.record(cid, i.action, bar.open_at, tranche_id=tid, role=role, quantity=part,
                        price=price, fee=fee, event_id=i.event_id, reason=i.reason)
        if i.action == 'ENTER': c.initial_quantity = q
        if i.action == 'ADD': c.adds += 1
        if i.action == 'REENTER': c.reentries += 1
        c.watch_continuation = False
        self.active_ids.add(cid)

    def close_inventory(self, cid, role, reference, at, reason):
        c = self.campaigns[cid]
        for t in list(c.tranches):
            if role and role != t.role:
                continue
            price = self.slip(reference, t.side, False)
            pnl = t.side * (price - t.entry) * t.quantity
            fee = t.quantity * price * self.policy.fee_bps / 10000
            self.cash += pnl - fee
            self.record(cid, 'CLOSE', at, tranche_id=t.tranche_id, role=t.role, quantity=t.quantity,
                        price=price, pnl=pnl, fee=fee, net=pnl-fee-t.entry_fee, reason=reason,
                        entry_price=t.entry, born_at=t.born_at, original_r=t.original_r)
            c.tranches.remove(t)
        if not c.tranches:
            c.watch_continuation = c.thesis_alive and reason not in ('INVALIDATE', 'STOP')

    def apply_intent(self, cid, i, bar):
        c = self.campaigns[cid]
        if i.action in ('ENTER', 'ADD', 'REENTER'):
            return self.open_inventory(cid, i, bar)
        if i.action in ('EXIT', 'REDUCE'):
            return self.close_inventory(cid, i.role, bar.o, bar.open_at, i.reason)
        if i.action == 'TIGHTEN' and i.price is not None:
            if c.scenario.side * (bar.o - i.price) <= 0:
                return self.close_inventory(cid, '', bar.o, bar.open_at, 'FLOOR_ALREADY_CROSSED')
            for t in c.tranches:
                if t.side * (i.price - t.stop) > 0:
                    t.stop = i.price
            self.record(cid, 'TIGHTEN', bar.open_at, price=i.price)
        if i.action == 'EXTEND' and i.price is not None:
            if c.target is None or c.scenario.side * (i.price - c.target) > 0:
                c.target = i.price
                self.record(cid, 'EXTEND', bar.open_at, price=i.price)

    def on_bar(self, bar: Bar):
        if bar.symbol != self.symbol or bar.open_at < self.last_close:
            raise ValueError('BAR_ORDER_OR_SYMBOL')
        # Vast majority of research bars have no live campaign or intent. Preserve
        # close-to-close equity/MDD exactly while skipping all inventory machinery.
        if not self.active_ids and not self.pending:
            self.mark, self.last_close = bar.c, bar.close_at
            eq = self.cash
            self._peak_equity = max(self._peak_equity, eq)
            self._max_drawdown = max(self._max_drawdown, (self._peak_equity-eq)/self._peak_equity)
            return
        ready = [(cid, i, q) for cid, i, q in self.pending if i.available_at <= bar.open_at]
        self.pending = [(cid, i, q) for cid, i, q in self.pending if i.available_at > bar.open_at]
        # At a gap open an EXISTING stop executes before discretionary open actions.
        for cid in tuple(self.active_ids):
            c = self.campaigns[cid]
            for t in list(c.tranches):
                if t.side * (bar.o - t.stop) <= 0:
                    self.close_tranche(cid, t, bar.o, bar.open_at, 'STOP')
        priority = {'EXIT': 0, 'REDUCE': 1, 'TIGHTEN': 2, 'EXTEND': 3, 'ENTER': 4, 'REENTER': 5, 'ADD': 6}
        for cid, i, _ in sorted(ready, key=lambda x: (priority[x[1].action], x[1].intent_id)):
            if i.intent_id not in self.executed:
                self.apply_intent(cid, i, bar)
                self.executed.add(i.intent_id)
        for cid in tuple(self.active_ids):
            c = self.campaigns[cid]
            for t in list(c.tranches):
                if (t.side == 1 and bar.l <= t.stop) or (t.side == -1 and bar.h >= t.stop):
                    self.close_tranche(cid, t, t.stop, bar.close_at, 'STOP')
        pending_ids = {cid for cid, _, _ in self.pending}
        for cid in tuple(self.active_ids):
            c = self.campaigns[cid]
            if cid not in pending_ids and not c.tranches and (not c.watch_continuation or bar.close_at > c.scenario.expires_at):
                self.active_ids.discard(cid)
        self.mark, self.last_close = bar.c, bar.close_at
        eq = self.equity(bar.c)
        self._peak_equity = max(self._peak_equity, eq)
        self._max_drawdown = max(self._max_drawdown, (self._peak_equity-eq)/self._peak_equity)

    def close_tranche(self, cid, tranche, price, at, reason):
        # Preserve layer attribution: temporary identity selection, not role-wide closing.
        c = self.campaigns[cid]
        rest = [t for t in c.tranches if t is not tranche]
        c.tranches = [tranche]
        self.close_inventory(cid, '', price, at, reason)
        c.tranches = rest
        if rest: c.watch_continuation = False

    def report(self):
        closes = [x for x in self.effects if x['action'] == 'CLOSE']
        wins = sum(x['net'] for x in closes if x['net'] > 0)
        losses = -sum(x['net'] for x in closes if x['net'] < 0)
        mdd = self._max_drawdown
        campaign_net = {}
        for x in closes:
            campaign_net[x['campaign_id']] = campaign_net.get(x['campaign_id'], 0.) + x['net']
        closed_campaigns = {cid: net for cid, net in campaign_net.items() if not self.campaigns[cid].tranches}
        cp = sum(x for x in closed_campaigns.values() if x > 0)
        cl = -sum(x for x in closed_campaigns.values() if x < 0)
        return {'closed_campaigns': len(closed_campaigns), 'campaign_profit_factor': cp/cl if cl else None,
                'grade': 'OFFLINE_PRICE_ONLY_RESEARCH', 'closed_tranches': len(closes),
                'terminal_equity': self.equity(self.mark) if self.mark else self.cash,
                'max_drawdown_close_to_close': mdd, 'profit_factor_tranche_diagnostic': wins/losses if losses else None,
                'open_tranches': sum(len(c.tranches) for c in self.campaigns.values()),
                'fees': sum(x.get('fee', 0) for x in self.effects),
                'liquidation': None, 'funding': None, 'profile': asdict(self.profile)}
