"""O(1)-update market facts candidate; reference remains market_facts.py."""
from collections import deque
from .market_facts import Facts

class RollingMarketFacts:
    def __init__(self,window=32,fast=5):
        self.window,self.fast=window,fast
        self.d=deque(); self.close_sum=0.0; self.fast_q=deque(); self.fast_sum=0.0
        self.tr_q=deque(); self.tr_sum=0.0; self.hi_q=deque(); self.lo_q=deque()
        self.fast_hi_q=deque(); self.last_close=None; self.cache={}; self.compact_cache={}; self.seq=0
    @staticmethod
    def directed(b,side=1):
        return (side*b.o,b.h if side==1 else -b.l,b.l if side==1 else -b.h,side*b.c)
    def reset(self):
        self.d.clear(); self.fast_q.clear(); self.tr_q.clear(); self.hi_q.clear(); self.lo_q.clear(); self.fast_hi_q.clear()
        self.close_sum=self.fast_sum=self.tr_sum=0.0; self.last_close=None; self.cache.clear(); self.compact_cache.clear(); self.seq=0
    def _gap(self,b):
        if self.last_close is not None and b.open_at!=self.last_close:self.reset()
    def facts_before(self,b,side=1):
        self._gap(b); key=(b.symbol,b.open_at,side)
        if key in self.cache:return self.cache[key]
        if len(self.d)!=self.window:return None
        raw=tuple(self.d); d=tuple(self.directed(x,side) for x in raw); o,h,l,c=self.directed(b,side); p=d[-1]
        # True range is invariant under the LONG/SHORT directed price transform.
        atr=self.tr_sum/(self.window-1)
        # extrema come from raw monotonic queues; side projection swaps/negates for SHORT.
        if side==1: lo,hi=self.lo_q[0][1],self.hi_q[0][1]
        else: lo,hi=-self.hi_q[0][1],-self.lo_q[0][1]
        sign=1.0 if side==1 else -1.0
        fast=sign*self.fast_sum/self.fast; slow=sign*self.close_sum/self.window
        f=Facts(d,p,o,h,l,c,atr,fast,slow,lo,hi)
        self.cache[key]=f; return f
    def compact_before(self,b,side=1):
        self._gap(b); key=(b.symbol,b.open_at,side)
        if key in self.compact_cache:return self.compact_cache[key]
        if len(self.d)!=self.window:return None
        d3=tuple(self.directed(x,side) for x in list(self.d)[-3:])
        _,_,l,c=self.directed(b,side)
        atr=self.tr_sum/(self.window-1); sign=1.0 if side==1 else -1.0
        fast=sign*self.fast_sum/self.fast; slow=sign*self.close_sum/self.window
        if side==1:
            lo,hi=self.lo_q[0][1],self.hi_q[0][1]; fast_hi=self.fast_hi_q[0][1]
        else:
            lo,hi=-self.hi_q[0][1],-self.lo_q[0][1]
            fast_hi=max(-x.l for x in list(self.d)[-self.fast:])
        f=(d3,fast_hi,l,c,atr,fast,slow,lo,hi)
        self.compact_cache[key]=f; return f
    def commit(self,b):
        self._gap(b); self.seq+=1; self.d.append(b)
        # Keep rolling aggregates ready for phase 2 without changing facts arithmetic yet.
        self.close_sum += b.c; self.fast_q.append(b.c); self.fast_sum += b.c
        if len(self.fast_q)>self.fast:self.fast_sum -= self.fast_q.popleft()
        if len(self.d)>1:
            p=self.d[-2]; tr=max(b.h-b.l,abs(b.h-p.c),abs(b.l-p.c)); self.tr_q.append(tr); self.tr_sum+=tr
        while self.hi_q and self.hi_q[-1][1]<=b.h:self.hi_q.pop()
        while self.lo_q and self.lo_q[-1][1]>=b.l:self.lo_q.pop()
        self.hi_q.append((self.seq,b.h)); self.lo_q.append((self.seq,b.l))
        while self.fast_hi_q and self.fast_hi_q[-1][1]<=b.h:self.fast_hi_q.pop()
        self.fast_hi_q.append((self.seq,b.h))
        if len(self.d)>self.window:
            old=self.d.popleft(); self.close_sum-=old.c
            if self.tr_q:self.tr_sum-=self.tr_q.popleft()
        cutoff=self.seq-self.window+1
        while self.hi_q and self.hi_q[0][0]<cutoff:self.hi_q.popleft()
        while self.lo_q and self.lo_q[0][0]<cutoff:self.lo_q.popleft()
        fast_cutoff=self.seq-self.fast+1
        while self.fast_hi_q and self.fast_hi_q[0][0]<fast_cutoff:self.fast_hi_q.popleft()
        self.last_close=b.close_at; self.cache.clear(); self.compact_cache.clear()
