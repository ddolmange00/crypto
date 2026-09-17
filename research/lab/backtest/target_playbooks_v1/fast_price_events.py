"""Reference-equivalent fast PriceEvents: cached directed history, same state machine."""
from collections import deque
from .price_events import PriceEvents

class FastPriceEvents(PriceEvents):
    def __init__(self,*a,**kw):
        super().__init__(*a,**kw); self._d=deque(maxlen=self.cfg.window)
    def on_bar_facts(self,b,f):
        if self.symbol is not None and b.symbol!=self.symbol: raise ValueError('DETECTOR_SYMBOL_CHANGED')
        if self.last_close is not None and b.open_at<self.last_close: raise ValueError('DUPLICATE_OR_OUT_OF_ORDER')
        if self.last_close is not None and b.open_at!=self.last_close:
            self.history.clear(); self._d.clear(); self.track=None
        self.symbol,self.last_close=b.symbol,b.close_at
        out=[] if f is None else self.evaluate_facts(b,f.d,f.p,f.l,f.c,f.atr,f.fast,f.slow,f.lo,f.hi)
        # SharedMarketFacts owns rolling market history; retain only reference-compatible
        # Bar history for event geometry/contracts. _d belongs to the standalone path.
        self.history.append(b); self.count+=1
        return out
    def on_bar_compact(self,b,f):
        if self.symbol is not None and b.symbol!=self.symbol: raise ValueError('DETECTOR_SYMBOL_CHANGED')
        if self.last_close is not None and b.open_at<self.last_close: raise ValueError('DUPLICATE_OR_OUT_OF_ORDER')
        if self.last_close is not None and b.open_at!=self.last_close:
            self.history.clear(); self._d.clear(); self.track=None
        self.symbol,self.last_close=b.symbol,b.close_at
        out=[] if f is None else self.evaluate_compact(b,*f)
        self.history.append(b); self.count+=1
        return out
    def on_bar(self,b):
        if self.symbol is not None and b.symbol!=self.symbol: raise ValueError('DETECTOR_SYMBOL_CHANGED')
        if self.last_close is not None and b.open_at<self.last_close: raise ValueError('DUPLICATE_OR_OUT_OF_ORDER')
        if self.last_close is not None and b.open_at!=self.last_close:
            self.history.clear(); self._d.clear(); self.track=None
        self.symbol,self.last_close=b.symbol,b.close_at
        out=self.evaluate(b) if len(self._d)==self.cfg.window else []
        self.history.append(b); self._d.append(self.directed(b)); self.count+=1
        return out
    def evaluate(self,b):
        d=list(self._d); o,h,l,c=self.directed(b); p=d[-1]
        tr=[max(x[1]-x[2],abs(x[1]-d[i-1][3]),abs(x[2]-d[i-1][3])) for i,x in enumerate(d) if i]
        atr=sum(tr)/len(tr)
        if atr<=0:return []
        fast=sum(x[3] for x in d[-self.cfg.fast:])/self.cfg.fast; slow=sum(x[3] for x in d)/len(d)
        lo=min(x[2] for x in d); hi=max(x[1] for x in d)
        return self.evaluate_facts(b,d,p,l,c,atr,fast,slow,lo,hi)
    def evaluate_facts(self,b,d,p,l,c,atr,fast,slow,lo,hi):
        if atr<=0:return []
        eps,buf=abs(c)*self.cfg.epsilon_bps/10000,atr*self.cfg.buffer_atr
        return self._state(b,d,p,l,c,atr,fast,slow,lo,hi,eps,buf)
    def evaluate_compact(self,b,d3,fast_hi,l,c,atr,fast,slow,lo,hi):
        if atr<=0:return []
        eps,buf=abs(c)*self.cfg.epsilon_bps/10000,atr*self.cfg.buffer_atr
        return self._state_compact(b,d3,fast_hi,l,c,atr,fast,slow,lo,hi,eps,buf)
    def _state_compact(self,b,d3,fast_hi,l,c,atr,fast,slow,lo,hi,eps,buf):
        p=d3[-1]; sid=self.spec.id
        if self.track is None:
            starts={'PB01':fast>slow and c>slow,'PB02':hi-lo<=atr*self.cfg.compression_atr,
                    'A':hi-lo<=atr*self.cfg.compression_atr,'PB03':l<lo and c<lo,
                    'PB04':abs(fast-slow)<=atr*self.cfg.balance_atr,
                    'PB05':fast<slow and p[3]<=hi and c>hi+eps,'B':p[3]>=lo and c<lo-eps,
                    'E':slow-c>=atr*self.cfg.overheat_atr}
            if not starts[sid]: return []
            boundary=lo if sid in ('PB03','PB04','B') else hi
            if sid=='E': boundary=fast_hi
            self.track=dict(cursor=0,born=b.close_at,age=self.count,boundary=boundary,
                            stop=min(lo,l)-buf,target=(lo+hi)/2 if sid=='PB04' else hi if sid in ('PB03','B') else None,
                            pivot_low=l,resume=hi)
        t=self.track
        if self.count-t['age']>self.cfg.max_setup_bars or c<t['stop']:
            e=self.make_event(b,'INVALIDATE'); self.track=None; return [e]
        kind=self.spec.sequence[t['cursor']]; boundary=t['boundary']
        conditions={'TREND':True,'COMPRESSION':True,'SWEEP':True,'BALANCE':True,'OUTSIDE_BREAK':True,'OVERHEAT':True,
            'PULLBACK':c<p[3] and l>t['stop'],'LOW_CONFIRMED':d3[-2][2]<min(d3[-3][2],d3[-1][2],l),
            'RESUME':c>t['resume']+eps,'BREAK':p[3]<=boundary and c>boundary+eps,'ACCEPT':c>boundary+eps,
            'RETEST':l<=boundary+eps and c>boundary+eps,'FIRST_RETEST':l<=boundary+eps and c>boundary+eps,
            'RECLAIM':c>boundary+eps,'LOCAL_CONFIRM':c>p[1]+eps,'EDGE_TOUCH':l<=boundary+buf and c>=t['stop'],
            'OLD_BREAK':c>boundary+eps,'OPPOSITE_ACCEPT':c>boundary+eps,'BREAK_FAILED':c>boundary+eps,            'FAILED_RETEST':l<=boundary+eps and c>boundary+eps,'FIRST_BOUNCE':c<p[3] and c>boundary,
            'BOUNCE_FAILED':c>p[1]+eps}
        if kind=='FIRST_RETEST' and l<=boundary+eps and c<=boundary+eps:
            e=self.make_event(b,'INVALIDATE'); self.track=None; return [e]
        if not conditions[kind]: return []
        if kind=='LOW_CONFIRMED': t['resume']=max(d3[-2][1],d3[-1][1])
        e=self.make_event(b,kind); t['cursor']+=1
        if t['cursor']==len(self.spec.sequence): self.track=None
        return [e]

    def _state(self,b,d,p,l,c,atr,fast,slow,lo,hi,eps,buf):
        sid=self.spec.id
        if self.track is None:
            starts={'PB01':fast>slow and c>slow,'PB02':hi-lo<=atr*self.cfg.compression_atr,
                    'A':hi-lo<=atr*self.cfg.compression_atr,'PB03':l<lo and c<lo,
                    'PB04':abs(fast-slow)<=atr*self.cfg.balance_atr,
                    'PB05':fast<slow and p[3]<=hi and c>hi+eps,'B':p[3]>=lo and c<lo-eps,
                    'E':slow-c>=atr*self.cfg.overheat_atr}
            if not starts[sid]: return []
            boundary=lo if sid in ('PB03','PB04','B') else hi
            if sid=='E': boundary=max(x[1] for x in d[-self.cfg.fast:])
            self.track=dict(cursor=0,born=b.close_at,age=self.count,boundary=boundary,
                            stop=min(lo,l)-buf,target=(lo+hi)/2 if sid=='PB04' else hi if sid in ('PB03','B') else None,
                            pivot_low=l,resume=hi)
        t=self.track
        if self.count-t['age']>self.cfg.max_setup_bars or c<t['stop']:
            e=self.make_event(b,'INVALIDATE'); self.track=None; return [e]
        kind=self.spec.sequence[t['cursor']]; boundary=t['boundary']
        conditions={'TREND':True,'COMPRESSION':True,'SWEEP':True,'BALANCE':True,'OUTSIDE_BREAK':True,'OVERHEAT':True,
            'PULLBACK':c<p[3] and l>t['stop'],'LOW_CONFIRMED':d[-2][2]<min(d[-3][2],d[-1][2],l),
            'RESUME':c>t['resume']+eps,'BREAK':p[3]<=boundary and c>boundary+eps,'ACCEPT':c>boundary+eps,
            'RETEST':l<=boundary+eps and c>boundary+eps,'FIRST_RETEST':l<=boundary+eps and c>boundary+eps,
            'RECLAIM':c>boundary+eps,'LOCAL_CONFIRM':c>p[1]+eps,'EDGE_TOUCH':l<=boundary+buf and c>=t['stop'],
            'OLD_BREAK':c>boundary+eps,'OPPOSITE_ACCEPT':c>boundary+eps,'BREAK_FAILED':c>boundary+eps,
            'FAILED_RETEST':l<=boundary+eps and c>boundary+eps,'FIRST_BOUNCE':c<p[3] and c>boundary,
            'BOUNCE_FAILED':c>p[1]+eps}
        if kind=='FIRST_RETEST' and l<=boundary+eps and c<=boundary+eps:
            e=self.make_event(b,'INVALIDATE'); self.track=None; return [e]
        if not conditions[kind]: return []
        if kind=='LOW_CONFIRMED': t['resume']=max(d[-2][1],d[-1][1])
        e=self.make_event(b,kind); t['cursor']+=1
        if t['cursor']==len(self.spec.sequence): self.track=None
        return [e]
