"""Shared rolling 15m facts for all price-event state machines."""
from collections import deque
from dataclasses import dataclass

@dataclass(frozen=True,slots=True)
class Facts:
    d: tuple; p: tuple; o: float; h: float; l: float; c: float
    atr: float; fast: float; slow: float; lo: float; hi: float

class SharedMarketFacts:
    def __init__(self,window=32,fast=5):
        self.window,self.fast=window,fast; self.d=deque(maxlen=window)
        self.last_close=None; self.symbol=None; self.cache={}
    @staticmethod
    def directed(b,side=1):
        return (side*b.o, b.h if side==1 else -b.l, b.l if side==1 else -b.h, side*b.c)
    def reset(self): self.d.clear(); self.last_close=None; self.cache.clear()
    def facts_before(self,b,side=1):
        # Match detector semantics: a gap invalidates the prior rolling window
        # before the current bar is evaluated, not later at commit time.
        if self.last_close is not None and b.open_at!=self.last_close:
            self.d.clear(); self.cache.clear()
        key=(b.symbol,b.open_at,side)
        if key in self.cache:return self.cache[key]
        if len(self.d)!=self.window:return None
        raw=tuple(self.d); d=tuple(self.directed(x,side) for x in raw); o,h,l,c=self.directed(b,side); p=d[-1]
        tr=[max(x[1]-x[2],abs(x[1]-d[i-1][3]),abs(x[2]-d[i-1][3])) for i,x in enumerate(d) if i]
        atr=sum(tr)/len(tr)
        f=Facts(d,p,o,h,l,c,atr,sum(x[3] for x in d[-self.fast:])/self.fast,
                sum(x[3] for x in d)/len(d),min(x[2] for x in d),max(x[1] for x in d))
        self.cache[key]=f; return f
    def commit(self,b):
        if self.last_close is not None and b.open_at!=self.last_close:self.d.clear()
        self.symbol,self.last_close=b.symbol,b.close_at; self.d.append(b); self.cache.clear()
