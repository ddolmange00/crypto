"""Scope events explicitly; reuse v0.1 price-only execution, never its broadcast API."""
from ..simulator import Simulator


class SortedIds(set):
    def __iter__(self):
        return iter(sorted(set.__iter__(self)))


class ScopedSimulator(Simulator):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.active_ids = SortedIds()
        self.reference_mark = None

    def equity(self,mark):
        return super().equity(self.reference_mark if self.reference_mark is not None else mark)

    def gross(self,mark):
        return super().gross(self.reference_mark if self.reference_mark is not None else mark)

    def open_inventory(self,cid,intent,bar):
        # Account feasibility uses observable OPEN, not own slippage-adjusted fill.
        self.reference_mark = bar.o
        try:
            return super().open_inventory(cid,intent,bar)
        finally:
            self.reference_mark = None

    def on_campaign_event(self,cid,event,as_of):
        if cid not in self.active_ids:
            return
        c = self.campaigns[cid]
        if event.symbol != self.symbol:
            raise ValueError('CROSS_SYMBOL_MANAGEMENT_EVENT')
        intents = self.manager.on_event(c,event,as_of,self.mark)
        for intent in intents:
            if intent.action == 'CANCEL_ADDS':
                self.pending = [(k,x,q) for k,x,q in self.pending
                                if k != cid or x.action not in ('ENTER','ADD','REENTER')]
            else:
                self.pending.append((cid,intent,0.0))

    def on_event(self,event,as_of):
        raise ValueError('EXPLICIT_CAMPAIGN_ROUTING_REQUIRED')

    def on_bar(self,bar):
        if self.last_close >= 0 and bar.open_at > self.last_close:
            for cid,intent,_ in self.pending:
                if intent.action in ('ENTER','ADD','REENTER'):
                    self.record(cid,'CANCEL_GAP',bar.open_at,event_id=intent.event_id)
            self.pending = [(k,x,q) for k,x,q in self.pending if x.action not in ('ENTER','ADD','REENTER')]
        return super().on_bar(bar)
